"""Bulk import of existing customers and the consents they gave before this platform was in place.

A file goes in as numbered CSV parts of up to 5,000 rows. Each part is checked on upload (nothing is written to the
ledger yet) and held encrypted. Once someone starts the import, the worker applies each part in one transaction.

Normal consent writes append one audit entry each, which limits a tenant to a few hundred a second. An import appends
one audit entry per part, carrying the Merkle root of the ledger entries that part wrote. Every imported consent is
still a hash-chained ledger entry of its own, and `verify` recomputes the roots, so nothing is less provable.

Rules that keep an import from doing harm:

* The latest decision wins, whatever order rows arrive in; on a tie the more restrictive one wins. Running the same
  file twice changes nothing.
* A refusal or withdrawal recorded on this platform is never turned back into consent by an import.
* Contact details already on file are never overwritten.
* A child's imported consent is not recorded: a verified guardian has to give it (Section 9).
* Imported consents carry no notice version, which is how re-notice campaigns find the people who are still owed a
  notice under Section 5(2).
"""
from __future__ import annotations

import csv
import io
import json
import logging
import re
import uuid
from collections import Counter
from datetime import UTC, date, datetime
from typing import Literal
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Body, Depends, Query
from fastapi.responses import PlainTextResponse
from psycopg import Cursor
from pydantic import BaseModel, Field, field_validator

from dpdp.config import REQUIRED_NOTICE_LOCALES
from dpdp.core import audit, crypto, db, events
from dpdp.core.auth import Caller, require
from dpdp.core.errors import Problem
from dpdp.modules import consent, identity

log = logging.getLogger("dpdp.imports")
router = APIRouter(prefix="/v1/imports", tags=["imports"])

FIELDS = ("principal_ref", "email", "mobile", "date_of_birth", "locale", "purpose", "status", "consented_at",
          "captured_via", "evidence_ref")
MAX_ROWS = 5000
MAX_BYTES = 8 * 1024 * 1024
MAX_ATTEMPTS = 5
STATUS_WORDS = {"granted": "granted", "yes": "granted", "y": "granted", "true": "granted", "1": "granted",
                "denied": "denied", "no": "denied", "n": "denied", "false": "denied", "0": "denied",
                "withdrawn": "withdrawn"}
DATE_FORMATS = {"iso": None, "dd/mm/yyyy": "%d/%m/%Y", "dd-mm-yyyy": "%d-%m-%Y"}
EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
IST = ZoneInfo("Asia/Kolkata")
EARLIEST = datetime(1950, 1, 1, tzinfo=UTC)


# ============================================================== reading rows
class Options(BaseModel):
    mapping: dict[str, str] = Field({}, description="your column name -> one of " + ", ".join(FIELDS))
    date_format: Literal["iso", "dd/mm/yyyy", "dd-mm-yyyy"] = "iso"
    default_consented_at: date | None = Field(None, description=(
        "used for rows with no consent date; those consents are marked as having an assumed date"))
    default_locale: str = "en-IN"

    @field_validator("mapping")
    @classmethod
    def _known(cls, v: dict[str, str]) -> dict[str, str]:
        unknown = sorted(set(v.values()) - set(FIELDS))
        if unknown:
            raise ValueError(f"unknown field(s) {unknown}; use {list(FIELDS)}")
        if len(set(v.values())) != len(v):
            raise ValueError("two columns are mapped to the same field")
        return v

    @field_validator("default_locale")
    @classmethod
    def _locale(cls, v: str) -> str:
        if v not in REQUIRED_NOTICE_LOCALES:
            raise ValueError("not a supported locale")
        return v


class RowError(Exception):
    def __init__(self, code: str, field: str | None = None):
        super().__init__(code)
        self.code, self.field = code, field


def _when(text: str, fmt: str, field: str) -> datetime:
    """Dates without a time zone are read as Indian time."""
    try:
        d = datetime.fromisoformat(text) if fmt == "iso" else None
    except ValueError:
        raise RowError("bad_date", field) from None
    if d is None:
        day, _, rest = text.partition(" ")
        try:
            d = datetime.strptime(day, DATE_FORMATS[fmt])  # noqa: DTZ007 - the zone is added below
            if rest:
                t = datetime.strptime(rest, "%H:%M:%S" if rest.count(":") == 2 else "%H:%M").time()  # noqa: DTZ007
                d = datetime.combine(d, t)
        except ValueError:
            raise RowError("bad_date", field) from None
    try:
        return (d if d.tzinfo else d.replace(tzinfo=IST)).astimezone(UTC)
    except OverflowError:
        raise RowError("bad_date", field) from None


def _row(raw: dict[str, str], opt: Options, purposes: dict[str, dict], now: datetime) -> dict:
    ref = raw.get("principal_ref", "")
    if not ref:
        raise RowError("missing_reference", "principal_ref")
    if len(ref) > 256:
        raise RowError("too_long", "principal_ref")
    out: dict = {"ref": ref, "contact": {}, "dob": None, "purpose": None}
    if raw.get("email"):
        if len(raw["email"]) > 254 or not EMAIL.match(raw["email"]):
            raise RowError("bad_email", "email")
        out["contact"]["email"] = raw["email"]
    if raw.get("mobile"):
        if not 10 <= sum(c.isdigit() for c in raw["mobile"]) <= 15 or len(raw["mobile"]) > 25:
            raise RowError("bad_mobile", "mobile")
        out["contact"]["mobile"] = raw["mobile"]
    if raw.get("date_of_birth"):
        dob = _when(raw["date_of_birth"], opt.date_format, "date_of_birth").astimezone(IST).date()
        if not 1880 <= dob.year or dob > now.astimezone(IST).date():
            raise RowError("bad_date", "date_of_birth")
        out["dob"] = dob
    out["locale_given"] = bool(raw.get("locale"))
    out["locale"] = raw.get("locale") or opt.default_locale
    if out["locale"] not in REQUIRED_NOTICE_LOCALES:
        raise RowError("unknown_locale", "locale")
    code, status = raw.get("purpose"), raw.get("status", "").lower()
    if not code:
        if status:
            raise RowError("missing_purpose", "purpose")
        return out  # a customer with no consent on record
    p = purposes.get(code)
    if not p:
        raise RowError("unknown_purpose", "purpose")
    if p["lawful_basis"] != "consent":
        raise RowError("not_a_consent_purpose", "purpose")
    if status not in STATUS_WORDS:
        raise RowError("bad_status" if status else "missing_status", "status")
    out["purpose"], out["status"], out["assumed"] = p, STATUS_WORDS[status], False
    if p["is_essential"] and out["status"] != "granted":
        raise RowError("essential_purpose", "status")
    if raw.get("consented_at"):
        out["at"] = _when(raw["consented_at"], opt.date_format, "consented_at")
    elif opt.default_consented_at:
        out["at"] = datetime.combine(opt.default_consented_at, datetime.min.time(), IST).astimezone(UTC)
        out["assumed"] = True
    else:
        raise RowError("missing_consent_date", "consented_at")
    if not EARLIEST <= out["at"] <= now:
        raise RowError("date_out_of_range", "consented_at")
    out["via"] = (raw.get("captured_via") or "legacy_import")[:64]
    out["evidence_ref"] = raw.get("evidence_ref") or None
    if out["evidence_ref"] and len(out["evidence_ref"]) > 200:
        raise RowError("too_long", "evidence_ref")
    return out


def read_part(data: bytes, opt: Options, purposes: dict[str, dict], first_line: int, now: datetime
              ) -> tuple[list[dict], list[tuple[int, str, str | None]]]:
    """Parse and check one part (header line included). Returns (rows, issues)."""
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise Problem(422, "not_utf8", "save the file as CSV UTF-8") from None
    if "\x00" in text:
        raise Problem(422, "not_csv", "the file contains binary data")
    reader = csv.reader(io.StringIO(text, newline=""), strict=True)
    rows, issues = [], []
    try:
        header = next(reader, None)
        if not header:
            raise Problem(422, "empty_part", "the part has no header line")
        # A mapped column wins; an unmapped column counts only if it already has one of our names.
        names = [opt.mapping.get(h.strip()) or (h.strip() if h.strip() in FIELDS and h.strip() not in opt.mapping.values()
                                                else None) for h in header]
        if "principal_ref" not in names:
            raise Problem(422, "missing_column", "no column is mapped to principal_ref", columns=[h.strip() for h in header])
        doubled = [n for n, c in Counter(n for n in names if n).items() if c > 1]
        if doubled:
            raise Problem(422, "duplicate_column", f"two columns give {', '.join(doubled)}")
        n = 0
        for cells in reader:
            # line_num is the last physical line of the record; quoted cells may span lines
            line = first_line + reader.line_num - 2
            if not any(c.strip() for c in cells):
                continue
            n += 1
            if n > MAX_ROWS:
                raise Problem(413, "too_many_rows", f"send at most {MAX_ROWS} rows in one part")
            if len(cells) != len(header):
                issues.append((line, "wrong_number_of_columns", None))
                continue
            try:
                r = _row({k: c.strip() for k, c in zip(names, cells, strict=True) if k}, opt, purposes, now)
                rows.append({**r, "line": line})
            except RowError as e:
                issues.append((line, e.code, e.field))
    except csv.Error as e:
        raise Problem(422, "not_csv", f"line {first_line + reader.line_num - 2}: {e}") from None
    return rows, issues


def _purposes(cur: Cursor, tid) -> dict[str, dict]:
    return {p["code"]: p for p in cur.execute("SELECT * FROM consent.purposes WHERE tenant_id=%s AND active", (tid,))}


def _summary(rows: list[dict], issues: list) -> dict:
    people: dict[str, dict] = {}
    for r in rows:
        people.setdefault(r["ref"], {}).update(r["contact"])
    return {"rows": len(rows) + len(issues), "accepted": len(rows), "rejected": len(issues),
            "customers": len(people), "with_email": sum("email" in c for c in people.values()),
            "with_mobile": sum("mobile" in c for c in people.values()),
            "no_contact": sum(not c for c in people.values()),
            "assumed_dates": sum(bool(r["purpose"] and r["assumed"]) for r in rows),
            "reasons": dict(Counter(code for _, code, _ in issues))}


def _save_issues(cur: Cursor, tid, import_id, part_no: int, stage: str, issues: list) -> None:
    if issues:
        cur.execute("""INSERT INTO consent.import_issues (tenant_id, import_id, part_no, stage, line, code, field)
                       SELECT %s, %s, %s, %s, * FROM unnest(%s::int[], %s::text[], %s::text[])""",
                    (tid, import_id, part_no, stage, *(list(c) for c in zip(*issues, strict=True))))


# ============================================================== applying a part (worker)
def _rank(status: str) -> int:
    return 0 if status == "granted" else 1  # on the same date, a refusal or withdrawal beats a grant


def _leaf(a: dict) -> bytes:
    """What the Merkle root covers: the ledger entry's own hash plus the fields that hash leaves out."""
    return crypto.sha256(crypto.canonical_json({"artifact_id": str(a["artifact_id"]), "row_hash": bytes(a["row_hash"]).hex(),
                                                "captured_via": a["captured_via"], "evidence": a["evidence"]}))


def _root(arts: list[dict]) -> bytes:
    return crypto.merkle_root([_leaf(a) for a in sorted(arts, key=lambda a: str(a["artifact_id"]))])


def receipt_for(import_id, part_no: int) -> str:
    return f"imp_{import_id}_{part_no}"


def _upsert_people(cur: Cursor, tid, rows: list[dict]) -> tuple[dict[str, dict], Counter]:
    """Create the principals a part names, or lock and complete those already here. Returns them by reference."""
    want: dict[str, dict] = {}
    for r in rows:
        w = want.setdefault(r["ref"], {"contact": {}, "dob": None, "locale": r["locale"], "given": False})
        w["contact"].update(r["contact"])
        w["dob"] = w["dob"] or r["dob"]
        if r["locale_given"]:
            w["locale"], w["given"] = r["locale"], True
    key = identity._tenant_key(cur, tid)
    for ref, w in want.items():
        w["hash"] = crypto.lookup_hash(key, ref)
    by_hash = {w["hash"]: w for w in want.values()}  # refs that differ only in outer spaces were stripped already
    known = {bytes(r["ref_hash"]) for r in cur.execute(
        "SELECT ref_hash FROM identity.principals WHERE tenant_id=%s AND ref_hash = ANY(%s)", (tid, list(by_hash)))}
    new = sorted((w["hash"], ref) for ref, w in want.items() if w["hash"] not in known)
    counts: Counter = Counter()
    if new:
        cols: list[tuple] = []
        for h, ref in new:
            w = want[ref]
            eh, mh = identity.contact_hashes(cur, tid, w["contact"])
            minor = bool(w["dob"] and identity.age_on(w["dob"]) < 18)
            cols.append((crypto.new_token("pt"), h, crypto.encrypt(tid, ref.encode()),
                         crypto.encrypt_json(tid, w["contact"]) if w["contact"] else None, w["locale"], w["dob"], minor,
                         "pending" if minor else "not_required", eh, mh))
        # Sorted by hash, so two parts naming the same people always take row locks in the same order.
        counts["customers_new"] = cur.execute(
            """INSERT INTO identity.principals (tenant_id, principal_token, ref_hash, ref_ciphertext, contact_ciphertext,
                                                preferred_locale, date_of_birth, is_minor, guardian_state, email_hash, mobile_hash)
               SELECT %s, t.* FROM unnest(%s::text[], %s::bytea[], %s::bytea[], %s::bytea[], %s::text[], %s::date[],
                                          %s::boolean[], %s::text[], %s::bytea[], %s::bytea[])
                      AS t(tok, rh, rc, cc, loc, dob, minor, gs, eh, mh) ORDER BY t.rh
               ON CONFLICT (tenant_id, ref_hash) DO NOTHING""", (tid, *(list(c) for c in zip(*cols, strict=True)))).rowcount
        t = cur.execute("SELECT max_principals FROM core.tenants WHERE tenant_id=%s", (tid,)).fetchone()
        if t["max_principals"] and cur.execute(
                "SELECT count(*) AS n FROM identity.principals WHERE tenant_id=%s AND erased_at IS NULL",
                (tid,)).fetchone()["n"] > t["max_principals"]:
            raise Problem(429, "principal_quota_exceeded", "this tenant's plan allows no more Data Principals")
    people: dict[bytes, dict] = {bytes(p["ref_hash"]): p for p in cur.execute(
        """SELECT principal_token, ref_hash, contact_ciphertext, email_hash, mobile_hash, date_of_birth, is_minor,
                  disability_guardianship FROM identity.principals
            WHERE tenant_id=%s AND ref_hash = ANY(%s) AND erased_at IS NULL ORDER BY ref_hash FOR UPDATE""",
        (tid, list(by_hash)))}
    counts["customers_known"] = len(people) - counts["customers_new"]
    for h in known & people.keys():
        w, p = by_hash[h], people[h]
        have = identity.contact_of(tid, p) if w["contact"] and p["contact_ciphertext"] else {}
        added = {k: v for k, v in w["contact"].items() if not have.get(k)}
        dob = w["dob"] if not p["date_of_birth"] else None
        if not added and not dob:
            continue
        eh, mh = identity.contact_hashes(cur, tid, added)
        minor = bool(dob and identity.age_on(dob) < 18)
        cur.execute("""UPDATE identity.principals SET contact_ciphertext=coalesce(%s, contact_ciphertext),
                              email_hash=coalesce(email_hash, %s), mobile_hash=coalesce(mobile_hash, %s),
                              date_of_birth=coalesce(date_of_birth, %s), is_minor=is_minor OR %s,
                              guardian_state=CASE WHEN %s AND guardian_state='not_required' THEN 'pending' ELSE guardian_state END
                       WHERE tenant_id=%s AND principal_token=%s""",
                    (crypto.encrypt_json(tid, {**have, **added}) if added else None, eh, mh, dob, minor, minor, tid,
                     p["principal_token"]))
        p["became_minor"], p["is_minor"] = minor and not p["is_minor"], p["is_minor"] or minor
        counts["customers_completed"] += 1
    return {ref: people[w["hash"]] for ref, w in want.items() if w["hash"] in people}, counts


def apply_part(cur: Cursor, tid, imp: dict, part: dict, now: datetime) -> dict:
    """Write one part to the ledger in the caller's transaction."""
    opt = Options.model_validate(imp["options"])
    data = crypto.decrypt(tid, part["payload"])
    # Purposes may have changed since the upload, so rows are checked again.
    rows, issues = read_part(data, opt, _purposes(cur, tid), part["first_line"], now)
    receipt, actor = receipt_for(imp["import_id"], part["part_no"]), imp["started_by"]
    late: list[tuple[int, str, str | None]] = list(issues) if len(issues) != part["checked"]["rejected"] else []
    people, counts = _upsert_people(cur, tid, rows) if rows else ({}, Counter())

    # One decision per person and purpose: the latest in this part.
    best: dict[tuple, dict] = {}
    for r in rows:
        if not r["purpose"]:
            continue
        who = people[r["ref"]]
        if r["status"] == "granted" and (who["is_minor"] or who["disability_guardianship"]):
            counts["held_for_guardian"] += 1
            late.append((r["line"], "guardian_consent_needed", "status"))
            continue
        k = (who["principal_token"], r["purpose"]["purpose_id"])
        if k not in best or (r["at"], _rank(r["status"])) > (best[k]["at"], _rank(best[k]["status"])):
            counts["superseded_in_file"] += k in best
            best[k] = r
        else:
            counts["superseded_in_file"] += 1

    # Two single-table lookups on purpose. A join here was seen to go quadratic mid-import: the tables grow so fast that
    # the planner's statistics for one of them are always stale.
    states = {(s["principal_token"], s["purpose_id"]): s for s in cur.execute(
        "SELECT * FROM consent.consent_state WHERE tenant_id=%s AND principal_token = ANY(%s)", (tid, sorted({k[0] for k in best})))}
    current = {a["artifact_id"]: a for a in cur.execute(
        "SELECT artifact_id, source, occurred_at FROM consent.consent_artifacts WHERE artifact_id = ANY(%s)",
        ([s["artifact_id"] for k, s in states.items() if k in best],))}
    for k in states.keys() & best.keys():
        states[k].update(current[states[k]["artifact_id"]])
    cols, written, changes = [], [], []
    for (token, pid), r in best.items():
        st = states.get((token, pid))
        if st:
            if (r["at"], _rank(r["status"])) <= (st["occurred_at"], _rank(st["status"])):
                counts["already_current"] += 1
                continue
            if r["status"] == "granted" and st["status"] != "granted" and st["source"] != "import":
                counts["kept_refusal"] += 1
                late.append((r["line"], "refused_or_withdrawn_here", "status"))
                continue
            if r["status"] == st["status"] and st["source"] != "import":
                counts["already_current"] += 1  # a choice made here, against a notice, is the better record
                continue
        evidence = {"import_id": str(imp["import_id"]), "line": r["line"], "source_system": imp["source_system"]}
        if r["evidence_ref"]:
            evidence["evidence_ref"] = r["evidence_ref"]
        if r["assumed"]:
            evidence["date_assumed"] = True
        counts[r["status"]] += 1
        if st and st["status"] == "granted" and r["status"] != "granted":
            changes.append((token, r, evidence))  # systems relying on the consent have to be told: the normal path
            continue
        aid, seq = uuid.uuid4(), (st["consent_seq"] if st else 0) + 1
        prev = bytes(st["last_hash"]) if st else None
        row_hash = crypto.chain_hash(prev, {
            "artifact_id": str(aid), "tenant_id": str(tid), "principal_token": token, "purpose": r["purpose"]["code"],
            "consent_seq": seq, "status": r["status"], "locale": r["locale"], "source": "import", "notice_item_hash": None,
            "guardian_token": None, "occurred_at": r["at"].isoformat()})
        cols.append((aid, token, pid, seq, r["status"], r["locale"], r["via"], json.dumps(evidence), r["at"], prev, row_hash))
        written.append({"artifact_id": aid, "row_hash": row_hash, "captured_via": r["via"], "evidence": evidence})
    if cols:
        c = [list(x) for x in zip(*cols, strict=True)]
        cur.execute("""INSERT INTO consent.consent_artifacts (tenant_id, source, receipt_id, artifact_id, principal_token, purpose_id,
                              consent_seq, status, locale, captured_via, evidence, occurred_at, prev_hash, row_hash)
                       SELECT %s, 'import', %s, * FROM unnest(%s::uuid[], %s::text[], %s::uuid[], %s::bigint[],
                              %s::consent.artifact_status[], %s::text[], %s::text[], %s::jsonb[], %s::timestamptz[], %s::bytea[],
                              %s::bytea[])""", (tid, receipt, *c))
        cur.execute("""INSERT INTO consent.consent_state (tenant_id, updated_at, artifact_id, principal_token, purpose_id, consent_seq,
                                                          status, last_hash)
                       SELECT %s, now(), * FROM unnest(%s::uuid[], %s::text[], %s::uuid[], %s::bigint[],
                                                       %s::consent.artifact_status[], %s::bytea[])
                       ON CONFLICT (tenant_id, principal_token, purpose_id) DO UPDATE
                         SET status=EXCLUDED.status, consent_seq=EXCLUDED.consent_seq, artifact_id=EXCLUDED.artifact_id,
                             last_hash=EXCLUDED.last_hash, updated_at=now()""", (tid, *c[:5], c[10]))
    from dpdp.modules import lifecycle
    for token, r, evidence in changes:
        written.append(consent.append_artifact(
            cur, tid, principal_token=token, purpose=r["purpose"], status=r["status"], locale=r["locale"], source="import",
            captured_via=r["via"], occurred_at=r["at"], actor=actor, evidence=evidence, receipt_id=receipt))
        if r["status"] == "withdrawn":
            lifecycle.on_consent_withdrawn(cur, tid, token, r["purpose"], actor)
    # A date of birth that shows someone is a child also ends the consents recorded for them without a guardian.
    for token in {p["principal_token"] for p in people.values() if p.get("became_minor")}:
        for p in cur.execute("""SELECT p.* FROM consent.consent_state s JOIN consent.purposes p USING (purpose_id)
                                WHERE s.tenant_id=%s AND s.principal_token=%s AND s.status='granted'""", (tid, token)).fetchall():
            written.append(consent.append_artifact(
                cur, tid, principal_token=token, purpose=p, status="expired", locale="en-IN", source="import",
                captured_via="legacy_import", occurred_at=now, actor=actor, receipt_id=receipt,
                evidence={"import_id": str(imp["import_id"]), "reason": "date of birth shows a child"}))
            counts["expired_child"] += 1
    result = {k: v for k, v in sorted(counts.items()) if v}
    _save_issues(cur, tid, imp["import_id"], part["part_no"], "apply", late)
    root = _root(written)
    seq = audit.record(cur, tid, actor_type="service", actor_id=actor, action="consent.import.part",
                       resource=f"consent_import:{imp['import_id']}",
                       details={"part": part["part_no"], "source_sha256": bytes(part["sha256"]).hex(),
                                "artifacts": len(written), "merkle_root": root.hex(), "result": result})
    cur.execute("""UPDATE consent.import_parts SET status='applied', payload=NULL, result=%s, merkle_root=%s, audit_seq=%s,
                          applied_at=now(), error=NULL WHERE import_id=%s AND part_no=%s""",
                (json.dumps(result), root, seq, imp["import_id"], part["part_no"]))
    return result


def work(tid, now: datetime, seconds: float = 20.0) -> dict:
    """Apply waiting parts for up to `seconds`. Several workers can share one import; row locks keep them apart."""
    import time
    stop, applied, failed = time.monotonic() + seconds, 0, 0
    while time.monotonic() < stop:
        part = None
        try:
            with db.tx(tid, "worker") as cur:
                part = cur.execute(
                    """SELECT p.* FROM consent.import_parts p JOIN consent.imports i USING (import_id)
                        WHERE p.tenant_id=%s AND p.status='uploaded' AND i.status='running' AND p.next_attempt_at <= %s
                        ORDER BY i.started_at, p.part_no LIMIT 1 FOR UPDATE OF p SKIP LOCKED""", (tid, now)).fetchone()
                if part:
                    imp = cur.execute("SELECT * FROM consent.imports WHERE import_id=%s", (part["import_id"],)).fetchone()
                    apply_part(cur, tid, imp, part, now)
                    applied += 1
        except Exception as e:  # noqa: BLE001
            if part is None:
                raise
            log.exception("import %s part %s failed", part["import_id"], part["part_no"])
            failed += 1
            why = f"{e.code}: {e.detail}" if isinstance(e, Problem) else type(e).__name__  # never row contents
            with db.tx(tid, "worker") as cur:
                cur.execute("""UPDATE consent.import_parts SET attempts=attempts+1, error=%s, next_attempt_at=%s,
                                      status=CASE WHEN attempts+1 >= %s THEN 'failed' ELSE status END
                               WHERE import_id=%s AND part_no=%s AND status='uploaded'""",
                            (why[:300], now + events.backoff(part["attempts"] + 1), MAX_ATTEMPTS, part["import_id"], part["part_no"]))
        if part is None:
            break
    finished = _finish(tid)
    return {"import_parts": applied, "import_parts_failed": failed, "imports_finished": finished} if applied or failed or finished else {}


def _finish(tid) -> int:
    with db.tx(tid, "worker") as cur:
        done = cur.execute("""UPDATE consent.imports i SET finished_at=now(),
                                     status=CASE WHEN EXISTS (SELECT 1 FROM consent.import_parts p WHERE p.import_id=i.import_id
                                                                AND p.status='failed') THEN 'failed' ELSE 'completed' END
                              WHERE i.tenant_id=%s AND i.status='running' AND NOT EXISTS
                                (SELECT 1 FROM consent.import_parts p WHERE p.import_id=i.import_id AND p.status='uploaded')
                              RETURNING *""", (tid,)).fetchall()
        for i in done:
            totals = _totals(cur, i["import_id"])["result"]
            audit.record(cur, tid, actor_type="system", actor_id="worker", action=f"consent.import.{i['status']}",
                         resource=f"consent_import:{i['import_id']}", outcome="success" if i["status"] == "completed" else "error",
                         details=totals)
            events.emit(cur, tid, "consent.v1", f"consent.import.{i['status']}", str(i["import_id"]),
                        {"import_id": str(i["import_id"]), "name": i["name"], "source_system": i["source_system"], "result": totals})
    return len(done)


def housekeep(cur: Cursor, tid, before: datetime) -> int:
    """Uploaded customer data must not sit here because someone forgot about it."""
    rows = cur.execute("""UPDATE consent.imports SET status='cancelled', finished_at=now() WHERE tenant_id=%s
                          AND ((status='open' AND created_at < %s) OR (status='failed' AND finished_at < %s)) RETURNING import_id""",
                       (tid, before, before)).fetchall()
    for r in rows:
        cur.execute("UPDATE consent.import_parts SET payload=NULL WHERE import_id=%s", (r["import_id"],))
        audit.record(cur, tid, actor_type="system", actor_id="worker", action="consent.import.expired",
                     resource=f"consent_import:{r['import_id']}")
    return len(rows)


# ============================================================== API
class ImportIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    source_system: str = Field(min_length=1, max_length=120, description="where the records come from, e.g. core banking")
    options: Options = Options()


def _get(cur: Cursor, tid, import_id, lock: bool = False) -> dict:
    row = cur.execute("SELECT * FROM consent.imports WHERE tenant_id=%s AND import_id=%s"  # nosec B608
                      + (" FOR UPDATE" if lock else ""),
                      (tid, import_id)).fetchone()
    if not row:
        raise Problem(404, "import_not_found")
    return row


def _sum(dicts) -> dict:
    out: dict = {}
    for d in dicts:
        for k, v in (d or {}).items():
            out[k] = _sum([out.get(k, {}), v]) if isinstance(v, dict) else out.get(k, 0) + v
    return out


def _totals(cur: Cursor, import_id) -> dict:
    parts = cur.execute("SELECT status, checked, result, error FROM consent.import_parts WHERE import_id=%s ORDER BY part_no",
                        (import_id,)).fetchall()
    return {"parts": {"total": len(parts), **{s: sum(p["status"] == s for p in parts) for s in ("uploaded", "applied", "failed")}},
            "checked": _sum(p["checked"] for p in parts), "result": _sum(p["result"] for p in parts),
            "last_error": next((p["error"] for p in parts if p["error"]), None)}


def _view(cur: Cursor, row: dict) -> dict:
    return {**{k: v for k, v in row.items() if k != "tenant_id"}, **_totals(cur, row["import_id"])}


@router.post("", status_code=201)
def create_import(body: ImportIn, caller: Caller = Depends(require("consent:admin"))):
    """Open an import. Upload its parts next, then start it."""
    with db.tx(caller.tenant_id, caller.actor) as cur:
        row = cur.execute("""INSERT INTO consent.imports (tenant_id, name, source_system, options, created_by)
                             VALUES (%s,%s,%s,%s,%s) RETURNING *""",
                          (caller.tenant_id, body.name, body.source_system, body.options.model_dump_json(), caller.actor)).fetchone()
        audit.record(cur, caller.tenant_id, actor_type="user", actor_id=caller.actor, action="consent.import.create",
                     resource=f"consent_import:{row['import_id']}",
                     details={"name": body.name, "source_system": body.source_system})
        return _view(cur, row)


@router.get("")
def list_imports(caller: Caller = Depends(require("consent:admin", "audit:read"))):
    """The 100 newest imports with their counts."""
    with db.tx(caller.tenant_id, caller.actor) as cur:
        rows = cur.execute("SELECT * FROM consent.imports WHERE tenant_id=%s ORDER BY created_at DESC LIMIT 100",
                           (caller.tenant_id,)).fetchall()
        return [_view(cur, r) for r in rows]


@router.get("/{import_id}")
def get_import(import_id: uuid.UUID, caller: Caller = Depends(require("consent:admin", "audit:read"))):
    """Progress and counts of one import."""
    with db.tx(caller.tenant_id, caller.actor) as cur:
        return _view(cur, _get(cur, caller.tenant_id, import_id))


@router.put("/{import_id}/parts/{part_no}")
def upload_part(import_id: uuid.UUID, part_no: int, data: bytes = Body(media_type="text/csv"),
                first_line: int = Query(2, ge=2, description="line of the source file this part's first row came from"),
                caller: Caller = Depends(require("consent:admin"))):
    """Upload and check one CSV part: a header line and up to 5,000 rows. Nothing reaches the ledger until the import is
    started. Sending the same part number again replaces it."""
    if not 1 <= part_no <= 100_000:
        raise Problem(422, "bad_part_number", "number the parts from 1")
    if len(data) > MAX_BYTES:
        raise Problem(413, "part_too_large", "send at most 8 MB in one part")
    tid = caller.tenant_id
    with db.tx(tid, caller.actor) as cur:
        imp = _get(cur, tid, import_id)
        rows, issues = read_part(data, Options.model_validate(imp["options"]), _purposes(cur, tid), first_line, datetime.now(UTC))
        if not rows and not issues:
            raise Problem(422, "empty_part", "the part has no rows")
        summary, blob = _summary(rows, issues), crypto.encrypt(tid, data)
        # The share lock keeps the import from being started while this part is being saved.
        if cur.execute("SELECT status FROM consent.imports WHERE import_id=%s FOR SHARE", (import_id,)).fetchone()["status"] != "open":
            raise Problem(409, "import_not_open", "parts can only be added before the import is started")
        cur.execute("""INSERT INTO consent.import_parts (tenant_id, import_id, part_no, first_line, sha256, payload, checked)
                       VALUES (%s,%s,%s,%s,%s,%s,%s) ON CONFLICT (import_id, part_no) DO UPDATE
                         SET first_line=EXCLUDED.first_line, sha256=EXCLUDED.sha256, payload=EXCLUDED.payload,
                             checked=EXCLUDED.checked""",
                    (tid, import_id, part_no, first_line, crypto.sha256(data), blob, json.dumps(summary)))
        cur.execute("DELETE FROM consent.import_issues WHERE import_id=%s AND part_no=%s", (import_id, part_no))
        _save_issues(cur, tid, import_id, part_no, "check", issues)
    return {"part_no": part_no, "sha256": crypto.sha256(data).hex(), **summary}


class StartIn(BaseModel):
    parts: int = Field(ge=1, description="how many parts you uploaded, so a missing one is noticed")
    accept_rejected: bool = Field(False, description="start although some rows were rejected; they are left out")


@router.post("/{import_id}/start")
def start_import(import_id: uuid.UUID, body: StartIn, caller: Caller = Depends(require("consent:admin"))):
    """Hand the import to the worker. The ledger is append-only, so an import can't be undone, only superseded."""
    with db.tx(caller.tenant_id, caller.actor) as cur:
        imp = _get(cur, caller.tenant_id, import_id, lock=True)
        if imp["status"] != "open":
            raise Problem(409, "import_not_open", imp["status"])
        n = cur.execute("SELECT count(*) AS n, coalesce(max(part_no), 0) AS top FROM consent.import_parts WHERE import_id=%s",
                        (import_id,)).fetchone()
        if n["n"] != body.parts or n["top"] != body.parts:
            raise Problem(409, "parts_missing", f"{n['n']} parts are here, {body.parts} expected")
        t = _totals(cur, import_id)["checked"]
        if not t["accepted"]:
            raise Problem(422, "nothing_to_import", "every row was rejected")
        if t["rejected"] and not body.accept_rejected:
            raise Problem(409, "rows_rejected", f"{t['rejected']} rows were rejected; fix them or accept leaving them out",
                          reasons=t["reasons"])
        row = cur.execute("""UPDATE consent.imports SET status='running', started_by=%s, started_at=now() WHERE import_id=%s
                             RETURNING *""", (caller.actor, import_id)).fetchone()
        audit.record(cur, caller.tenant_id, actor_type="user", actor_id=caller.actor, action="consent.import.start",
                     resource=f"consent_import:{import_id}", details={"parts": body.parts, **t})
        return _view(cur, row)


@router.post("/{import_id}/cancel")
def cancel_import(import_id: uuid.UUID, caller: Caller = Depends(require("consent:admin"))):
    """Stop an import and delete the uploaded rows not applied yet. Parts already applied stay in the ledger."""
    with db.tx(caller.tenant_id, caller.actor) as cur:
        imp = _get(cur, caller.tenant_id, import_id, lock=True)
        if imp["status"] in ("completed", "cancelled"):
            raise Problem(409, "import_finished", imp["status"])
        row = cur.execute("UPDATE consent.imports SET status='cancelled', finished_at=now() WHERE import_id=%s RETURNING *",
                          (import_id,)).fetchone()
        cur.execute("UPDATE consent.import_parts SET payload=NULL WHERE import_id=%s AND status <> 'applied'", (import_id,))
        out = _view(cur, row)
        audit.record(cur, caller.tenant_id, actor_type="user", actor_id=caller.actor, action="consent.import.cancel",
                     resource=f"consent_import:{import_id}", details=out["parts"])
        return out


@router.post("/{import_id}/retry")
def retry_import(import_id: uuid.UUID, caller: Caller = Depends(require("consent:admin"))):
    """Try the failed parts of an import again."""
    with db.tx(caller.tenant_id, caller.actor) as cur:
        if _get(cur, caller.tenant_id, import_id, lock=True)["status"] != "failed":
            raise Problem(409, "import_not_failed")
        cur.execute("""UPDATE consent.import_parts SET status='uploaded', attempts=0, next_attempt_at=now()
                       WHERE import_id=%s AND status='failed'""", (import_id,))
        row = cur.execute("UPDATE consent.imports SET status='running', finished_at=NULL WHERE import_id=%s RETURNING *",
                          (import_id,)).fetchone()
        audit.record(cur, caller.tenant_id, actor_type="user", actor_id=caller.actor, action="consent.import.retry",
                     resource=f"consent_import:{import_id}")
        return _view(cur, row)


@router.get("/{import_id}/issues")
def import_issues(import_id: uuid.UUID, format: Literal["json", "csv"] = "json", limit: int = Query(1000, ge=1, le=100_000),
                  caller: Caller = Depends(require("consent:admin", "audit:read"))):
    """Rows that were rejected or need attention, by line number. The values themselves are never repeated."""
    with db.tx(caller.tenant_id, caller.actor) as cur:
        _get(cur, caller.tenant_id, import_id)
        rows = cur.execute("""SELECT line, stage, code, field FROM consent.import_issues WHERE tenant_id=%s AND import_id=%s
                              ORDER BY line LIMIT %s""", (caller.tenant_id, import_id, limit)).fetchall()
    if format == "json":
        return rows
    return PlainTextResponse("line,stage,reason,field\n" + "".join(
        f"{r['line']},{r['stage']},{r['code']},{r['field'] or ''}\n" for r in rows), media_type="text/csv")


@router.get("/{import_id}/verify")
def verify_import(import_id: uuid.UUID, caller: Caller = Depends(require("consent:admin", "audit:read"))):
    """Recompute each part's Merkle root from the ledger and compare it with the one fixed in the audit log."""
    bad, checked, tid = [], 0, caller.tenant_id
    with db.tx(tid, caller.actor) as cur:
        _get(cur, tid, import_id)
        parts = cur.execute("""SELECT p.part_no, e.details FROM consent.import_parts p
                               LEFT JOIN audit.events e ON e.tenant_id=p.tenant_id AND e.seq=p.audit_seq
                                    AND e.action='consent.import.part'
                               WHERE p.tenant_id=%s AND p.import_id=%s AND p.status='applied' ORDER BY p.part_no""",
                            (tid, import_id)).fetchall()
        for p in parts:
            arts = cur.execute("""SELECT a.*, p.code AS purpose FROM consent.consent_artifacts a JOIN consent.purposes p USING (purpose_id)
                                  WHERE a.tenant_id=%s AND a.receipt_id=%s""", (tid, receipt_for(import_id, p["part_no"]))).fetchall()
            checked += len(arts)
            intact = all(consent.entry_hash(a) == bytes(a["row_hash"]) for a in arts)
            if not intact or not p["details"] or p["details"].get("merkle_root") != _root(arts).hex():
                bad.append(p["part_no"])
    return {"valid": not bad, "parts_checked": len(parts), "ledger_entries_checked": checked, "broken_parts": bad}

