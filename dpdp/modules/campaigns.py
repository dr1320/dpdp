"""Re-notice campaigns (DPDP s.5(2)): tell people who consented before the Act applied what data is used and why, let
them keep or withdraw each consent from a personal link, and keep proof of who was told and when.

The worker does the sending: it fills the recipient list, queues messages within the hourly limit, tries the next
channel when one fails, sends reminders and closes the campaign. Each batch of delivered notices gets one audit entry
with a Merkle root over who was notified, when and with which notice.

Lock order everywhere in this module: recipient, then principal, then the audit chain.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
import uuid
from datetime import UTC, datetime, timedelta
from typing import Literal

from fastapi import APIRouter, Depends, Header, Query
from fastapi.responses import PlainTextResponse
from psycopg import Cursor
from pydantic import BaseModel, Field, field_validator

from dpdp.config import REQUIRED_NOTICE_LOCALES, settings
from dpdp.core import audit, crypto, db
from dpdp.core.auth import Caller, require
from dpdp.core.errors import Problem
from dpdp.modules import consent, identity

router = APIRouter(tags=["re-notice"])

BATCH = 500
MAX_WAITING = 2000            # messages queued at once, so a pause or cancel takes effect quickly
LINK_DAYS = 365

# The itemised part of each message comes from the published notice in the person's language. These are the sentences
# around it. Hindi should be reviewed by a professional translator before use, like the other Hindi texts.
TEXT = {
    "en-IN": {
        "subject": "{org}: how we use your personal data, and your choices",
        "reminder_subject": "Reminder from {org}: your personal data choices",
        "legacy": "You agreed to {org} using your personal data before India's Digital Personal Data Protection Act applied. "
                  "The Act asks us to tell you what data we use, why, and what you can do about it.",
        "updated": "We have updated the notice that explains how {org} uses your personal data.",
        "keep": "If you do nothing, your consent stays in place. You can withdraw it at any time.",
        "expire": "If we do not hear from you by {respond_by}, we will treat your consent as ended for these uses.",
        "body": "{intro}\n\n{items}\n\nRead the full notice, and keep or withdraw each consent, here:\n{link}\n\n{outcome}\n\n"
                "Your other rights: {rights_url}\nComplaints to the Data Protection Board of India: {board_url}\n"
                "Questions: {dpo_email}",
        "sms": "{org}: see how we use your personal data and keep or withdraw your consent: {link}",
        "data": "Data used",
    },
    "hi-IN": {
        "subject": "{org}: हम आपके व्यक्तिगत डेटा का उपयोग कैसे करते हैं, और आपके विकल्प",
        "reminder_subject": "{org} से अनुस्मारक: आपके व्यक्तिगत डेटा के विकल्प",
        "legacy": "भारत का डिजिटल व्यक्तिगत डेटा संरक्षण अधिनियम लागू होने से पहले आपने {org} को अपने व्यक्तिगत डेटा के उपयोग की सहमति दी थी। "
                  "अधिनियम के अनुसार हमें आपको बताना है कि हम कौन सा डेटा, क्यों उपयोग करते हैं और आप क्या कर सकते हैं।",
        "updated": "{org} आपके व्यक्तिगत डेटा का उपयोग कैसे करता है, यह बताने वाली सूचना हमने अपडेट की है।",
        "keep": "यदि आप कुछ नहीं करते हैं, तो आपकी सहमति बनी रहेगी। आप इसे कभी भी वापस ले सकते हैं।",
        "expire": "यदि हमें {respond_by} तक आपका उत्तर नहीं मिलता, तो हम इन उपयोगों के लिए आपकी सहमति समाप्त मानेंगे।",
        "body": "{intro}\n\n{items}\n\nपूरी सूचना पढ़ें और हर सहमति बनाए रखें या वापस लें:\n{link}\n\n{outcome}\n\n"
                "आपके अन्य अधिकार: {rights_url}\nभारतीय डेटा संरक्षण बोर्ड में शिकायत: {board_url}\nप्रश्न: {dpo_email}",
        "sms": "{org}: देखें कि हम आपके व्यक्तिगत डेटा का उपयोग कैसे करते हैं और अपनी सहमति बनाए रखें या वापस लें: {link}",
        "data": "उपयोग किया गया डेटा",
    },
}


def _fill(text: str, values: dict[str, str]) -> str:
    """Replace known {names} only; str.format would let campaign text reach into Python objects."""
    for k, v in values.items():
        text = text.replace("{" + k + "}", v)
    return text


# ============================================================== personal links
def _sig(cur: Cursor, tid, recipient_id: uuid.UUID) -> bytes:
    key = crypto.sha256(b"renotice-link-v1" + identity._tenant_key(cur, tid))
    return hmac.new(key, recipient_id.bytes, hashlib.sha256).digest()[:18]


def link_token(cur: Cursor, tid, recipient_id: uuid.UUID) -> str:
    return crypto.b64url(recipient_id.bytes + _sig(cur, tid, recipient_id))


def with_link(cur: Cursor, tid, recipient_id: uuid.UUID, rendered: dict) -> dict:
    # The secret follows a '#', which browsers never send, so it stays out of proxy and server access logs.
    slug = cur.execute("SELECT slug FROM core.tenants WHERE tenant_id=%s", (tid,)).fetchone()["slug"]
    url = f"{settings().public_base_url.rstrip('/')}/ui/notice/{slug}#{link_token(cur, tid, recipient_id)}"
    return {**rendered, "body": rendered["body"].replace("{link}", url)}


def _open_link(cur: Cursor, tid, token: str, lock: bool = False) -> tuple[dict, dict, dict]:
    try:
        raw = base64.urlsafe_b64decode(token + "=" * (-len(token) % 4))
        rid = uuid.UUID(bytes=raw[:16])
    except ValueError:
        raise Problem(404, "link_invalid_or_expired") from None
    if not hmac.compare_digest(raw[16:], _sig(cur, tid, rid)):
        raise Problem(404, "link_invalid_or_expired")
    r = cur.execute("SELECT * FROM consent.campaign_recipients WHERE tenant_id=%s AND recipient_id=%s"  # nosec B608
                    + (" FOR UPDATE" if lock else ""), (tid, rid)).fetchone()
    p = identity.by_token(cur, tid, r["principal_token"]) if r else None
    if not p or p["erased_at"] or not r["queued_at"] or r["queued_at"] < datetime.now(UTC) - timedelta(days=LINK_DAYS):
        raise Problem(404, "link_invalid_or_expired")
    return r, _get(cur, tid, r["campaign_id"]), p


# ============================================================== campaigns
class Wording(BaseModel):
    subject: str | None = Field(None, max_length=200)
    body: str | None = Field(None, max_length=10_000)
    sms: str | None = Field(None, max_length=600, description="the exact text registered on DLT, with {link} as its variable")

    @field_validator("body", "sms")
    @classmethod
    def _has_link(cls, v: str | None) -> str | None:
        if v is not None and "{link}" not in v:
            raise ValueError("must contain {link}")
        return v


class CampaignIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    notice_code: str
    purposes: list[str] = Field([], description="empty means every consent purpose in the notice")
    audience: Literal["without_notice", "older_notice", "all_granted"] = Field("without_notice", description=(
        "without_notice: consent on file but no notice was recorded (imported consents); older_notice: consent given "
        "against another version; all_granted: everyone with a current consent"))
    import_id: uuid.UUID | None = Field(None, description="only people whose current consent came from this import")
    channels: list[Literal["email", "sms"]] = Field(default=["email", "sms"], min_length=1, max_length=2)
    messages: dict[str, Wording] = Field({}, description=(
        "your own wording per locale. Placeholders: {org} {items} {link} {respond_by} {rights_url} {board_url} {dpo_email}"))
    no_response: Literal["keep", "expire"] = Field("keep", description=(
        "keep: consent continues unless withdrawn (Section 5(2)); expire: consent ends for people who don't answer"))
    respond_days: int = Field(30, ge=7, le=180)
    reminder_days: list[int] = Field([], max_length=5, description="days after the notice, e.g. [7, 21]")
    rate_per_hour: int = Field(20_000, ge=1, le=1_000_000)

    @field_validator("messages")
    @classmethod
    def _locales(cls, v: dict) -> dict:
        if bad := sorted(set(v) - set(REQUIRED_NOTICE_LOCALES)):
            raise ValueError(f"unknown locale(s) {bad}")
        return v


_GET = """SELECT c.*, v.notice_code, v.version AS notice_version, v.status AS notice_status, v.content_hash
            FROM consent.campaigns c JOIN consent.notice_versions v USING (notice_version_id)
           WHERE c.tenant_id=%s AND c.campaign_id=%s"""


def _get(cur: Cursor, tid, campaign_id, lock: bool = False) -> dict:
    row = cur.execute(_GET + (" FOR UPDATE OF c" if lock else ""), (tid, campaign_id)).fetchone()
    if not row:
        raise Problem(404, "campaign_not_found")
    return row


def _progress(cur: Cursor, campaign_id) -> dict:
    return cur.execute(
        """SELECT count(*) AS recipients, count(*) FILTER (WHERE status IN ('pending','queued')) AS to_send,
                  count(notified_at) AS notified, count(*) FILTER (WHERE notified_at IS NOT NULL AND channel='email') AS by_email,
                  count(*) FILTER (WHERE notified_at IS NOT NULL AND channel='sms') AS by_sms,
                  count(opened_at) AS opened, count(responded_at) AS responded,
                  count(*) FILTER (WHERE response='confirmed') AS confirmed,
                  count(*) FILTER (WHERE response='withdrawn') AS withdrawn,
                  count(*) FILTER (WHERE response='partly_withdrawn') AS partly_withdrawn,
                  count(lapsed_at) AS expired, coalesce(sum(reminders), 0)::int AS reminders,
                  count(*) FILTER (WHERE status='unreachable') AS unreachable,
                  count(*) FILTER (WHERE status='needs_guardian') AS needs_guardian
             FROM consent.campaign_recipients WHERE campaign_id=%s""", (campaign_id,)).fetchone()


def _view(cur: Cursor, c: dict) -> dict:
    codes = [r["code"] for r in cur.execute("SELECT code FROM consent.purposes WHERE purpose_id = ANY(%s) ORDER BY code",
                                            (c["purpose_ids"],))]
    out = {k: v for k, v in c.items() if k not in ("tenant_id", "purpose_ids", "notice_version_id", "content_hash", "notice_status")}
    return {**out, "purposes": codes, "progress": _progress(cur, c["campaign_id"])}


@router.post("/v1/renotice-campaigns", status_code=201)
def create_campaign(body: CampaignIn, caller: Caller = Depends(require("consent:admin"))):
    """Draft a campaign against the published version of a notice. Nothing is sent until it is launched."""
    tid = caller.tenant_id
    reminders = sorted(set(body.reminder_days))
    if reminders and not 1 <= reminders[0] <= reminders[-1] < body.respond_days:
        raise Problem(422, "bad_reminders", "reminders must fall after the notice and before the time to respond ends")
    with db.tx(tid, caller.actor) as cur:
        nv = cur.execute("""SELECT * FROM consent.notice_versions WHERE tenant_id=%s AND notice_code=%s AND status='published'""",
                         (tid, body.notice_code)).fetchone()
        if not nv:
            raise Problem(404, "notice_not_found", "publish the notice first")
        have = {p["code"]: p["purpose_id"] for p in cur.execute(
            """SELECT DISTINCT p.code, p.purpose_id FROM consent.notice_items i JOIN consent.purposes p USING (purpose_id)
               WHERE i.notice_version_id=%s AND p.active AND p.lawful_basis='consent'""", (nv["notice_version_id"],))}
        if missing := sorted(set(body.purposes) - set(have)):
            raise Problem(422, "purpose_not_in_notice", ", ".join(missing))
        ids = [have[c] for c in (body.purposes or have)]
        if not ids:
            raise Problem(422, "no_consent_purpose", "the notice has no purpose that relies on consent")
        if body.import_id and not cur.execute("SELECT 1 FROM consent.imports WHERE tenant_id=%s AND import_id=%s",
                                              (tid, body.import_id)).fetchone():
            raise Problem(404, "import_not_found")
        cid = cur.execute(
            """INSERT INTO consent.campaigns (tenant_id, name, notice_version_id, purpose_ids, audience, import_id, channels,
                                              messages, no_response, respond_days, reminder_days, rate_per_hour, created_by)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING campaign_id""",
            (tid, body.name, nv["notice_version_id"], ids, body.audience, body.import_id, list(dict.fromkeys(body.channels)),
             json.dumps({k: v.model_dump(exclude_none=True) for k, v in body.messages.items()}), body.no_response,
             body.respond_days, reminders, body.rate_per_hour, caller.actor)).fetchone()["campaign_id"]
        audit.record(cur, tid, actor_type="user", actor_id=caller.actor, action="renotice.create",
                     resource=f"campaign:{cid}", details={"name": body.name, "notice": f"{body.notice_code}:v{nv['version']}",
                                                          "audience": body.audience, "no_response": body.no_response})
        return _view(cur, _get(cur, tid, cid))


@router.get("/v1/renotice-campaigns")
def list_campaigns(caller: Caller = Depends(require("consent:admin", "audit:read"))):
    """The 50 newest campaigns with their progress."""
    with db.tx(caller.tenant_id, caller.actor) as cur:
        ids = cur.execute("SELECT campaign_id FROM consent.campaigns WHERE tenant_id=%s ORDER BY created_at DESC LIMIT 50",
                          (caller.tenant_id,)).fetchall()
        return [_view(cur, _get(cur, caller.tenant_id, r["campaign_id"])) for r in ids]


@router.get("/v1/renotice-campaigns/coverage")
def coverage(caller: Caller = Depends(require("consent:admin", "audit:read"))):
    """How many people have a consent on file with no notice behind it, and have not been sent one by a campaign."""
    with db.tx(caller.tenant_id, caller.actor) as cur:
        _read_whole_tables(cur)
        return cur.execute(
            """SELECT count(DISTINCT s.principal_token) AS without_notice,
                      count(DISTINCT s.principal_token) FILTER (WHERE told.pid IS NULL) AS still_owed
                 FROM consent.consent_state s JOIN consent.consent_artifacts a USING (artifact_id)
                 JOIN identity.principals p ON p.tenant_id=s.tenant_id AND p.principal_token=s.principal_token
                 LEFT JOIN (SELECT DISTINCT r.principal_token, pid FROM consent.campaigns c CROSS JOIN unnest(c.purpose_ids) AS pid
                              JOIN consent.campaign_recipients r ON r.campaign_id=c.campaign_id
                             WHERE r.tenant_id=%(t)s AND r.notified_at IS NOT NULL) told
                        ON told.principal_token=s.principal_token AND told.pid=s.purpose_id
                WHERE s.tenant_id=%(t)s AND s.status='granted' AND a.notice_version_id IS NULL
                  AND a.source <> 'consent_manager' AND p.erased_at IS NULL""", {"t": caller.tenant_id}).fetchone()


@router.get("/v1/renotice-campaigns/{campaign_id}")
def get_campaign(campaign_id: uuid.UUID, caller: Caller = Depends(require("consent:admin", "audit:read"))):
    """Settings and progress of one campaign."""
    with db.tx(caller.tenant_id, caller.actor) as cur:
        return _view(cur, _get(cur, caller.tenant_id, campaign_id))


def _read_whole_tables(cur: Cursor) -> None:
    """For queries over every customer. Straight after a large import the planner still believes the tables are small and
    picks nested loops that never finish; hash joins take a second or two whatever it believes."""
    cur.execute("SET LOCAL enable_nestloop = off")


_AUDIENCE = {
    "without_notice": "AND a.notice_version_id IS NULL AND a.source <> 'consent_manager'",
    "older_notice": "AND a.notice_version_id <> %(nv)s",
    "all_granted": "",
}


def _audience(c: dict) -> tuple[str, dict]:
    """SQL for the people a campaign is for: one row per person."""
    sql = """SELECT p.principal_token, p.preferred_locale, p.email_hash IS NOT NULL AS email, p.mobile_hash IS NOT NULL AS sms,
                    (p.is_minor OR p.disability_guardianship) AS guarded
               FROM identity.principals p
              WHERE p.tenant_id=%(tid)s AND p.erased_at IS NULL AND EXISTS (
                    SELECT 1 FROM consent.consent_state s JOIN consent.consent_artifacts a USING (artifact_id)
                     WHERE s.tenant_id=p.tenant_id AND s.principal_token=p.principal_token AND s.status='granted'
                       AND s.purpose_id = ANY(%(pids)s) """ + _AUDIENCE[c["audience"]]  # nosec B608 - fixed fragments
    if c["import_id"]:
        sql += """ AND a.receipt_id IN (SELECT 'imp_' || i.import_id || '_' || i.part_no FROM consent.import_parts i
                                        WHERE i.import_id=%(imp)s)"""
    return sql + ")", {"tid": c["tenant_id"], "pids": c["purpose_ids"], "nv": c["notice_version_id"], "imp": c["import_id"]}


@router.get("/v1/renotice-campaigns/{campaign_id}/preview")
def preview(campaign_id: uuid.UUID, locale: str = "en-IN", caller: Caller = Depends(require("consent:admin"))):
    """Who would be reached today, and the message as it would read. Sends nothing."""
    with db.tx(caller.tenant_id, caller.actor) as cur:
        c = _get(cur, caller.tenant_id, campaign_id)
        sql, args = _audience(c)
        _read_whole_tables(cur)
        rows = cur.execute("SELECT preferred_locale AS locale, email, sms, guarded, count(*) AS n FROM (" + sql  # nosec B608
                           + ") x GROUP BY 1, 2, 3, 4", args).fetchall()
        reach = [r for r in rows if not r["guarded"] and any(r[ch] for ch in c["channels"])]
        first = {ch: sum(r["n"] for r in reach if next(x for x in c["channels"] if r[x]) == ch) for ch in c["channels"]}
        by_locale: dict[str, int] = {}
        for r in reach:
            by_locale[r["locale"]] = by_locale.get(r["locale"], 0) + r["n"]
        writer = _Writer(cur, c)
        due = datetime.now(UTC) + timedelta(days=c["respond_days"])
        sample = {ch: writer.render(locale, ch, frozenset(c["purpose_ids"]), due, False) for ch in c["channels"]}
    return {"people": sum(r["n"] for r in rows), "reachable": sum(r["n"] for r in reach), "first_channel": first,
            "needs_guardian": sum(r["n"] for r in rows if r["guarded"]),
            "no_contact": sum(r["n"] for r in rows if not r["guarded"]) - sum(r["n"] for r in reach),
            "by_locale": by_locale, "sample": sample}


def _move(campaign_id, caller: Caller, action: str, allowed: tuple[str, ...], to: str) -> dict:
    with db.tx(caller.tenant_id, caller.actor) as cur:
        c = _get(cur, caller.tenant_id, campaign_id, lock=True)
        if c["status"] not in allowed:
            raise Problem(409, "campaign_state", f"the campaign is {c['status']}")
        if action == "launch":
            if c["notice_status"] != "published":
                raise Problem(409, "notice_retired", "a newer version of this notice is published; draft the campaign again")
            cur.execute("UPDATE consent.campaigns SET launched_at=now(), launched_by=%s WHERE campaign_id=%s",
                        (caller.actor, campaign_id))
        if to == "cancelled":
            cur.execute("UPDATE consent.campaigns SET finished_at=now() WHERE campaign_id=%s", (campaign_id,))
        if action == "resume" and not cur.execute("SELECT 1 FROM consent.campaign_recipients WHERE campaign_id=%s LIMIT 1",
                                                  (campaign_id,)).fetchone():
            to = "preparing"  # paused before the list was made
        cur.execute("UPDATE consent.campaigns SET status=%s WHERE campaign_id=%s", (to, campaign_id))
        audit.record(cur, caller.tenant_id, actor_type="user", actor_id=caller.actor, action=f"renotice.{action}",
                     resource=f"campaign:{campaign_id}")
        return _view(cur, _get(cur, caller.tenant_id, campaign_id))


@router.post("/v1/renotice-campaigns/{campaign_id}/launch")
def launch(campaign_id: uuid.UUID, caller: Caller = Depends(require("consent:admin"))):
    """Start sending. The recipient list is fixed at the worker's next pass."""
    return _move(campaign_id, caller, "launch", ("draft",), "preparing")


@router.post("/v1/renotice-campaigns/{campaign_id}/pause")
def pause(campaign_id: uuid.UUID, caller: Caller = Depends(require("consent:admin"))):
    """Stop sending. Up to 2,000 messages already queued still go out; people can still answer."""
    return _move(campaign_id, caller, "pause", ("preparing", "running"), "paused")


@router.post("/v1/renotice-campaigns/{campaign_id}/resume")
def resume(campaign_id: uuid.UUID, caller: Caller = Depends(require("consent:admin"))):
    """Carry on after a pause."""
    return _move(campaign_id, caller, "resume", ("paused",), "running")


@router.post("/v1/renotice-campaigns/{campaign_id}/cancel")
def cancel(campaign_id: uuid.UUID, caller: Caller = Depends(require("consent:admin"))):
    """End the campaign now. No consent expires because of it; links already sent keep working."""
    return _move(campaign_id, caller, "cancel", ("draft", "preparing", "running", "paused"), "cancelled")


@router.get("/v1/renotice-campaigns/{campaign_id}/unreachable")
def unreachable(campaign_id: uuid.UUID, limit: int = Query(10_000, ge=1, le=100_000), after: uuid.UUID | None = None,
                caller: Caller = Depends(require("consent:admin"))):
    """Your own references for the people no channel reached, as CSV, so they can be told by post or at a branch.
    For the next page, pass the last recipient_id as `after`."""
    tid = caller.tenant_id
    with db.tx(tid, caller.actor) as cur:
        _get(cur, tid, campaign_id)
        rows = cur.execute("""SELECT r.recipient_id, r.status, p.ref_ciphertext, p.preferred_locale FROM consent.campaign_recipients r
                              JOIN identity.principals p USING (tenant_id, principal_token)
                              WHERE r.tenant_id=%s AND r.campaign_id=%s AND r.status IN ('unreachable','needs_guardian')
                                AND p.erased_at IS NULL AND (%s::uuid IS NULL OR r.recipient_id > %s)
                              ORDER BY r.recipient_id LIMIT %s""", (tid, campaign_id, after, after, limit)).fetchall()
        audit.record(cur, tid, actor_type="user", actor_id=caller.actor, action="renotice.export_unreachable",
                     resource=f"campaign:{campaign_id}", details={"rows": len(rows)})
        import csv
        import io
        out = io.StringIO()
        w = csv.writer(out)
        w.writerow(["recipient_id", "principal_ref", "reason", "locale"])
        for r in rows:
            ref = crypto.decrypt(tid, r["ref_ciphertext"]).decode()
            # A leading quote stops spreadsheets running a reference such as =HYPERLINK(...) as a formula.
            w.writerow([r["recipient_id"], "'" + ref if ref[:1] in "=+-@\t" else ref, r["status"], r["preferred_locale"]])
    return PlainTextResponse(out.getvalue(), media_type="text/csv")


def _notice_leaf(r: dict, content_hash: bytes) -> bytes:
    return crypto.sha256(crypto.canonical_json({
        "recipient_id": str(r["recipient_id"]), "principal_token": r["principal_token"], "channel": r["channel"],
        "notified_at": r["notified_at"].astimezone(UTC).isoformat(), "notice": bytes(content_hash).hex()}))


@router.get("/v1/renotice-campaigns/{campaign_id}/verify")
def verify_campaign(campaign_id: uuid.UUID, caller: Caller = Depends(require("consent:admin", "audit:read"))):
    """Recompute the proof of who was notified and compare it with the audit log."""
    tid, bad, n = caller.tenant_id, [], 0
    with db.tx(tid, caller.actor) as cur:
        c = _get(cur, tid, campaign_id)
        batches = cur.execute("""SELECT seq, details FROM audit.events WHERE tenant_id=%s AND action='renotice.notified'
                                 AND resource=%s ORDER BY seq""", (tid, f"campaign:{campaign_id}")).fetchall()
        for b in batches:
            rows = cur.execute("""SELECT * FROM consent.campaign_recipients WHERE campaign_id=%s AND notice_seq=%s
                                  ORDER BY recipient_id""", (campaign_id, b["seq"])).fetchall()
            n += len(rows)
            if crypto.merkle_root([_notice_leaf(r, c["content_hash"]) for r in rows]).hex() != b["details"].get("merkle_root"):
                bad.append(b["seq"])
        loose = cur.execute("""SELECT count(*) AS n FROM consent.campaign_recipients WHERE campaign_id=%s AND notified_at IS NOT NULL
                               AND (notice_seq IS NULL OR notice_seq <> ALL(%s))""",
                            (campaign_id, [b["seq"] for b in batches])).fetchone()["n"]
    return {"valid": not bad and not loose, "notices_checked": n, "batches": len(batches), "broken_audit_entries": bad,
            "notices_without_proof": loose}


# ============================================================== messages
class _Writer:
    """Renders one campaign's messages; people with the same language and purposes share a rendering."""

    def __init__(self, cur: Cursor, c: dict):
        self.c, self.cache = c, {}
        t = cur.execute("SELECT legal_name, dpo_contact FROM core.tenants WHERE tenant_id=%s", (c["tenant_id"],)).fetchone()
        self.org, self.dpo = t["legal_name"], (t["dpo_contact"] or {}).get("email") or ""
        self.items: dict[tuple, dict] = {}
        for i in cur.execute("SELECT purpose_id, locale, body FROM consent.notice_items WHERE notice_version_id=%s",
                             (c["notice_version_id"],)):
            self.items[(i["purpose_id"], i["locale"])] = i["body"]

    def _item(self, pid, locale: str) -> dict:
        return (self.items.get((pid, locale)) or self.items.get((pid, "en-IN"))
                or next(b for (p, _), b in self.items.items() if p == pid))

    def render(self, locale: str, channel: str, pids: frozenset, respond_by: datetime, reminder: bool) -> dict:
        day = respond_by.astimezone(consent_tz()).strftime("%d-%m-%Y")
        k = (locale, channel, pids, day, reminder)
        if k in self.cache:
            return self.cache[k]
        own = self.c["messages"].get(locale) or {}
        base = TEXT.get(locale) or {**TEXT["en-IN"], **(self.c["messages"].get("en-IN") or {})}
        t = {**base, **own}
        bodies = [self._item(p, locale) for p in self.c["purpose_ids"] if p in pids]
        items = "\n".join(f"- {b['title']}: {b['description']} {t['data']}: {', '.join(b['data_items'])}." for b in bodies)
        intro = t["legacy" if self.c["audience"] == "without_notice" else "updated"]
        values = {"intro": intro, "outcome": t[self.c["no_response"]], "items": items, "org": self.org, "respond_by": day,
                  "rights_url": bodies[0]["rights_url"], "board_url": bodies[0]["board_complaint_url"], "dpo_email": self.dpo}
        out = {"subject": _fill(own.get("subject") or t["reminder_subject" if reminder else "subject"], values),
               "body": _fill(t["sms"] if channel == "sms" else t["body"], values)}
        self.cache[k] = out
        return out


def consent_tz():
    from dpdp.modules.imports import IST
    return IST


def _queue(cur: Cursor, tid, c: dict, rows: list[dict], reminder: bool, now: datetime) -> int:
    """Queue one message per recipient row (recipient_id, principal_token, channel, notified_at)."""
    if not rows:
        return 0
    held: dict[str, set] = {}
    for s in cur.execute("""SELECT principal_token, purpose_id FROM consent.consent_state WHERE tenant_id=%s
                            AND principal_token = ANY(%s) AND purpose_id = ANY(%s) AND status='granted'""",
                         (tid, [r["principal_token"] for r in rows], c["purpose_ids"])):
        held.setdefault(s["principal_token"], set()).add(s["purpose_id"])
    locales = {p["principal_token"]: p["preferred_locale"] for p in cur.execute(
        "SELECT principal_token, preferred_locale FROM identity.principals WHERE tenant_id=%s AND principal_token = ANY(%s)",
        (tid, [r["principal_token"] for r in rows]))}
    writer, cols = _Writer(cur, c), []
    for r in rows:
        loc = locales.get(r["principal_token"], "en-IN")
        msg = writer.render(loc, r["channel"], frozenset(held.get(r["principal_token"]) or c["purpose_ids"]),
                            (r["notified_at"] or now) + timedelta(days=c["respond_days"]), reminder)
        cols.append((uuid.uuid4(), r["principal_token"], loc, r["channel"], json.dumps(msg, ensure_ascii=False), r["recipient_id"]))
    u = [list(x) for x in zip(*cols, strict=True)]
    cur.execute("""INSERT INTO notify.messages (tenant_id, template, ref_type, next_attempt_at, message_id, principal_token, locale,
                                                channel, rendered, ref_id)
                   SELECT %s, %s, 'campaign_recipient', %s, * FROM unnest(%s::uuid[], %s::text[], %s::text[], %s::text[],
                                                                          %s::jsonb[], %s::uuid[])""",
                (tid, "renotice_reminder" if reminder else "renotice", now, *u))
    if reminder:
        cur.execute("""UPDATE consent.campaign_recipients SET reminders=reminders+1, queued_at=%s
                       WHERE recipient_id = ANY(%s)""", (now, u[5]))
    else:
        cur.execute("""UPDATE consent.campaign_recipients r SET status='queued', queued_at=%s, message_id=t.m, channel=t.ch
                       FROM unnest(%s::uuid[], %s::text[], %s::uuid[]) AS t(m, ch, rid) WHERE r.recipient_id=t.rid""",
                    (now, u[0], u[3], u[5]))
    return len(rows)


# ============================================================== worker
def _prepare(cur: Cursor, tid, c: dict) -> int:
    sql, args = _audience(c)
    _read_whole_tables(cur)
    n = cur.execute("INSERT INTO consent.campaign_recipients (tenant_id, campaign_id, principal_token, status) "  # nosec B608
                    "SELECT %(tid)s, %(cid)s, principal_token, CASE WHEN guarded THEN 'needs_guardian' ELSE 'pending' END FROM ("
                    + sql + ") x ON CONFLICT DO NOTHING", {**args, "cid": c["campaign_id"]}).rowcount
    cur.execute("UPDATE consent.campaigns SET status='running' WHERE campaign_id=%s", (c["campaign_id"],))
    audit.record(cur, tid, actor_type="system", actor_id="worker", action="renotice.audience_fixed",
                 resource=f"campaign:{c['campaign_id']}", details={"recipients": n})
    return n


def _collect(cur: Cursor, tid, c: dict, now: datetime) -> int:
    """Learn what became of queued notices. A failed channel is crossed off and the next one is tried."""
    rows = cur.execute("""SELECT r.*, m.status AS sent, m.sent_at FROM consent.campaign_recipients r
                          JOIN notify.messages m USING (message_id)
                          WHERE r.campaign_id=%s AND r.status='queued' AND m.status IN ('sent','dead','skipped')
                          ORDER BY r.recipient_id LIMIT %s FOR UPDATE OF r SKIP LOCKED""", (c["campaign_id"], 4 * BATCH)).fetchall()
    ok = [{**r, "notified_at": r["sent_at"]} for r in rows if r["sent"] == "sent"]
    lost = [r["recipient_id"] for r in rows if r["sent"] != "sent"]
    if lost:
        cur.execute("""UPDATE consent.campaign_recipients SET tried=tried || channel, status='pending', message_id=NULL
                       WHERE recipient_id = ANY(%s)""", (lost,))
    if ok:
        root = crypto.merkle_root([_notice_leaf(r, c["content_hash"]) for r in ok])
        seq = audit.record(cur, tid, actor_type="system", actor_id="worker", action="renotice.notified",
                           resource=f"campaign:{c['campaign_id']}",
                           details={"notices": len(ok), "merkle_root": root.hex(), "notice": bytes(c["content_hash"]).hex()})
        # Someone can answer in the moment between sending and this step; they are settled already.
        cur.execute("""UPDATE consent.campaign_recipients r SET notified_at=m.sent_at, notice_seq=%s,
                              status=CASE WHEN r.responded_at IS NULL THEN 'notified' ELSE 'settled' END
                       FROM notify.messages m WHERE m.message_id=r.message_id AND r.recipient_id = ANY(%s)""",
                    (seq, [r["recipient_id"] for r in ok]))
    return len(rows)


def _room(cur: Cursor, c: dict, now: datetime) -> int:
    n = cur.execute("""SELECT count(*) FILTER (WHERE queued_at > %s) AS hour, count(*) FILTER (WHERE status='queued') AS waiting
                       FROM consent.campaign_recipients WHERE campaign_id=%s AND (queued_at > %s OR status='queued')""",
                    (now - timedelta(hours=1), c["campaign_id"], now - timedelta(hours=1))).fetchone()
    return max(0, min(BATCH, c["rate_per_hour"] - n["hour"], MAX_WAITING - n["waiting"]))


def _dispatch(cur: Cursor, tid, c: dict, now: datetime) -> int:
    room = _room(cur, c, now)
    if not room:
        return 0
    rows = cur.execute("""SELECT r.recipient_id, r.principal_token, r.tried, r.notified_at, p.erased_at,
                                 p.email_hash IS NOT NULL AS email, p.mobile_hash IS NOT NULL AS sms
                          FROM consent.campaign_recipients r JOIN identity.principals p USING (tenant_id, principal_token)
                          WHERE r.campaign_id=%s AND r.status='pending' ORDER BY r.recipient_id LIMIT %s
                          FOR UPDATE OF r SKIP LOCKED""", (c["campaign_id"], room)).fetchall()
    send, lost, gone = [], [], []
    for r in rows:
        ch = next((x for x in c["channels"] if r[x] and x not in r["tried"]), None)
        (gone if r["erased_at"] else send if ch else lost).append({**r, "channel": ch})
    for group, status in ((lost, "unreachable"), (gone, "settled")):
        if group:
            cur.execute("UPDATE consent.campaign_recipients SET status=%s WHERE recipient_id = ANY(%s)",
                        (status, [r["recipient_id"] for r in group]))
    _queue(cur, tid, c, send, False, now)
    return len(rows)


# Consents a campaign is about that nobody has touched since it was launched. consent_state.updated_at is the moment
# its ledger entry was written, so the ledger itself (much larger) is not needed.
_UNTOUCHED = """SELECT s.purpose_id FROM consent.consent_state s
                 WHERE s.tenant_id=r.tenant_id AND s.principal_token=r.principal_token AND s.status='granted'
                   AND s.purpose_id = ANY(%(pids)s) AND s.updated_at < %(launched)s"""


def _remind(cur: Cursor, tid, c: dict, now: datetime) -> int:
    room = _room(cur, c, now)
    if not c["reminder_days"] or not room:
        return 0
    rows = cur.execute("SELECT r.recipient_id, r.principal_token, r.channel, r.notified_at, EXISTS (" + _UNTOUCHED  # nosec B608
                       + """) AS open FROM consent.campaign_recipients r WHERE r.campaign_id=%(cid)s AND r.status='notified'
                            AND r.reminders < %(n)s AND r.notified_at + make_interval(days => (%(days)s::int[])[r.reminders + 1]) <= %(now)s
                            ORDER BY r.recipient_id LIMIT %(room)s FOR UPDATE OF r SKIP LOCKED""",
                       {"pids": c["purpose_ids"], "launched": c["launched_at"], "cid": c["campaign_id"], "now": now, "room": room,
                        "days": c["reminder_days"], "n": len(c["reminder_days"])}).fetchall()
    done = [r["recipient_id"] for r in rows if not r["open"]]  # chose in the portal or an app instead
    if done:
        cur.execute("UPDATE consent.campaign_recipients SET status='settled' WHERE recipient_id = ANY(%s)", (done,))
    _queue(cur, tid, c, [r for r in rows if r["open"]], True, now)
    return len(rows)


def _close_due(cur: Cursor, tid, c: dict, now: datetime) -> int:
    """People whose time to respond is over: leave their consent, or end it when the campaign says so."""
    expire = c["no_response"] == "expire"
    rows = cur.execute("""SELECT recipient_id, principal_token FROM consent.campaign_recipients WHERE campaign_id=%s
                          AND status='notified' AND notified_at <= %s ORDER BY recipient_id LIMIT %s FOR UPDATE SKIP LOCKED""",
                       (c["campaign_id"], now - timedelta(days=c["respond_days"]), BATCH if expire else 20 * BATCH)).fetchall()
    ended = set()
    if expire and rows:
        by_token = {r["principal_token"]: r["recipient_id"] for r in rows}
        cur.execute("SELECT 1 FROM identity.principals WHERE tenant_id=%s AND principal_token = ANY(%s) ORDER BY ref_hash FOR UPDATE",
                    (tid, list(by_token)))
        for p in cur.execute("""SELECT s.principal_token, p.* FROM consent.consent_state s
                                JOIN consent.purposes p ON p.purpose_id=s.purpose_id
                                WHERE s.tenant_id=%s AND s.principal_token = ANY(%s) AND s.status='granted'
                                  AND s.purpose_id = ANY(%s) AND s.updated_at < %s AND NOT p.is_essential""",
                             (tid, list(by_token), c["purpose_ids"], c["launched_at"])).fetchall():
            consent.append_artifact(cur, tid, principal_token=p["principal_token"], purpose=p, status="expired", locale="en-IN",
                                    source="system", captured_via="renotice", occurred_at=now, actor="worker",
                                    evidence={"campaign_id": str(c["campaign_id"]), "reason": "no response to re-notice"})
            ended.add(by_token[p["principal_token"]])
    if rows:
        cur.execute("""UPDATE consent.campaign_recipients SET status='settled',
                              lapsed_at=CASE WHEN recipient_id = ANY(%s) THEN %s::timestamptz END WHERE recipient_id = ANY(%s)""",
                    (list(ended), now, [r["recipient_id"] for r in rows]))
    return len(rows)


def _finish(cur: Cursor, tid, c: dict) -> int:
    if cur.execute("""SELECT 1 FROM consent.campaign_recipients WHERE campaign_id=%s AND status IN ('pending','queued','notified')
                      LIMIT 1""", (c["campaign_id"],)).fetchone():
        return 0
    cur.execute("UPDATE consent.campaigns SET status='completed', finished_at=now() WHERE campaign_id=%s", (c["campaign_id"],))
    audit.record(cur, tid, actor_type="system", actor_id="worker", action="renotice.completed",
                 resource=f"campaign:{c['campaign_id']}", details=dict(_progress(cur, c["campaign_id"])))
    return 1


def work(tid, now: datetime, seconds: float = 20.0) -> dict:
    """Move every live campaign forward for up to `seconds`, one short transaction at a time."""
    stop, moved = time.monotonic() + seconds, 0
    with db.tx(tid, "worker") as cur:
        ids = [r["campaign_id"] for r in cur.execute(
            """SELECT campaign_id FROM consent.campaigns WHERE tenant_id=%s
               AND status IN ('preparing','running','paused','cancelled')
               AND (status <> 'cancelled' OR finished_at > %s) ORDER BY launched_at""", (tid, now - timedelta(days=2)))]
    for cid in ids:
        for step in (_prepare, _collect, _close_due, _dispatch, _remind, _finish):
            while time.monotonic() < stop:
                with db.tx(tid, "worker") as cur:
                    # Only one worker moves a campaign at a time; another campaign can go to another worker.
                    c = cur.execute("""SELECT c.*, v.content_hash FROM consent.campaigns c JOIN consent.notice_versions v
                                       USING (notice_version_id) WHERE c.campaign_id=%s FOR UPDATE OF c SKIP LOCKED""", (cid,)).fetchone()
                    if not c:
                        break
                    if step is _collect:  # what was already sent is recorded even when paused or cancelled
                        n = _collect(cur, tid, c, now)
                    elif c["status"] != ("preparing" if step is _prepare else "running"):
                        break
                    else:
                        n = step(cur, tid, c) if step in (_prepare, _finish) else step(cur, tid, c, now)
                    moved += n
                if not n or step in (_prepare, _finish):
                    break
    return {"renotice_steps": moved} if moved else {}


# ============================================================== the page behind the link
def _tenant(slug: str):
    with db.unscoped() as cur:
        tid = cur.execute("SELECT core.tenant_by_slug(%s) AS t", (slug,)).fetchone()["t"]
    if not tid:
        raise Problem(404, "link_invalid_or_expired")
    return tid


def _bearer(authorization: str | None = Header(default=None)) -> str:
    return (authorization or "").removeprefix("Bearer ").strip()


def _page(cur: Cursor, tid, r: dict, c: dict, p: dict, locale: str) -> dict:
    n = consent._render_notice(cur, tid, c["notice_code"], locale, c["notice_version"])
    have = {s["code"]: s["status"] for s in cur.execute(
        """SELECT p.code, s.status FROM consent.purposes p LEFT JOIN consent.consent_state s ON s.purpose_id=p.purpose_id
                  AND s.tenant_id=p.tenant_id AND s.principal_token=%s WHERE p.purpose_id = ANY(%s)""",
        (r["principal_token"], c["purpose_ids"]))}
    items = [{**i, "status": have[i["purpose"]]} for i in n["items"] if have.get(i["purpose"])]
    start = r["notified_at"] or r["queued_at"]
    return {"data_fiduciary": n["data_fiduciary"], "dpo_contact": n["dpo_contact"], "locale": locale, "direction": n["direction"],
            "preferred_locale": p["preferred_locale"], "legacy": c["audience"] == "without_notice", "items": items,
            "no_response": c["no_response"], "respond_by": start + timedelta(days=c["respond_days"]),
            "guardian_needed": bool(p["is_minor"] or p["disability_guardianship"]), "response": r["response"],
            "responded_at": r["responded_at"]}


@router.get("/v1/public/{tenant_slug}/renotice")
def open_notice(tenant_slug: str, locale: str | None = None, token: str = Depends(_bearer)):
    """The notice and choices behind a personal link. Send the part of the link after # as `Authorization: Bearer`.
    Reading it changes no consent."""
    tid = _tenant(tenant_slug)
    with db.tx(tid, "renotice") as cur:
        r, c, p = _open_link(cur, tid, token)
        cur.execute("UPDATE consent.campaign_recipients SET opened_at=now() WHERE recipient_id=%s AND opened_at IS NULL",
                    (r["recipient_id"],))
        return _page(cur, tid, r, c, p, locale if locale in REQUIRED_NOTICE_LOCALES else p["preferred_locale"])


class Choice(BaseModel):
    purpose: str
    status: Literal["granted", "withdrawn"]


class AnswerIn(BaseModel):
    decisions: list[Choice] = Field(min_length=1, max_length=200)
    locale: str = "en-IN"


@router.post("/v1/public/{tenant_slug}/renotice")
def answer_notice(tenant_slug: str, body: AnswerIn, token: str = Depends(_bearer)):
    """Keep or withdraw each consent. A consent that is kept is recorded afresh against the notice just shown."""
    tid = _tenant(tenant_slug)
    wanted = {d.purpose: d.status for d in body.decisions}
    locale = body.locale if body.locale in REQUIRED_NOTICE_LOCALES else "en-IN"
    with db.tx(tid, "renotice") as cur:
        r, c, p = _open_link(cur, tid, token, lock=True)
        actor, pt = f"principal:{r['principal_token']}", r["principal_token"]
        rows = {x["code"]: x for x in cur.execute(
            """SELECT p.*, s.status AS now, a.notice_version_id AS seen FROM consent.purposes p
               LEFT JOIN consent.consent_state s ON s.purpose_id=p.purpose_id AND s.tenant_id=p.tenant_id AND s.principal_token=%s
               LEFT JOIN consent.consent_artifacts a ON a.artifact_id=s.artifact_id WHERE p.purpose_id = ANY(%s)""",
            (pt, c["purpose_ids"]))}
        if unknown := sorted(set(wanted) - {k for k, x in rows.items() if x["now"]}):
            raise Problem(422, "purpose_not_in_notice", ", ".join(unknown))
        if undecided := sorted(k for k, x in rows.items() if x["now"] == "granted" and not x["is_essential"] and k not in wanted):
            raise Problem(422, "undecided", "choose keep or withdraw for each use", missing=undecided)
        stop = [k for k, v in wanted.items() if v == "withdrawn"]
        if essential := [k for k in stop if rows[k]["is_essential"]]:
            raise Problem(422, "essential_purpose", f"{essential[0]} is needed for the service; ask for erasure instead")
        keep = [k for k, v in wanted.items() if v == "granted"]
        if keep and (p["is_minor"] or p["disability_guardianship"]):
            raise Problem(403, "guardian_required", "a verified parent or guardian has to give this consent")
        cur.execute("SELECT 1 FROM identity.principals WHERE tenant_id=%s AND principal_token=%s FOR UPDATE", (tid, pt))
        receipt = crypto.new_token("rcpt")
        for code in keep:
            x = rows[code]
            if x["now"] == "granted" and x["seen"] == c["notice_version_id"]:
                continue  # already kept against this notice
            item = cur.execute("""SELECT item_hash FROM consent.notice_items WHERE notice_version_id=%s AND purpose_id=%s
                                  ORDER BY (locale=%s) DESC, (locale='en-IN') DESC LIMIT 1""",
                               (c["notice_version_id"], x["purpose_id"], locale)).fetchone()
            consent.append_artifact(cur, tid, principal_token=pt, purpose=x, status="granted", locale=locale, source="direct",
                                    captured_via="renotice_link", occurred_at=datetime.now(UTC), actor=actor,
                                    notice_version_id=c["notice_version_id"], notice_item_hash=bytes(item["item_hash"]),
                                    evidence={"campaign_id": str(c["campaign_id"])}, receipt_id=receipt)
        if stop:
            consent.withdraw_purposes(cur, tid, pt, stop, actor=actor, channel="renotice_link")
        identity.touch_activity(cur, tid, pt)
        response = "confirmed" if not stop else "withdrawn" if all(rows[k]["is_essential"] for k in keep) else "partly_withdrawn"
        r = cur.execute("""UPDATE consent.campaign_recipients SET responded_at=now(), response=%s, opened_at=coalesce(opened_at, now()),
                                  status=CASE WHEN status='notified' THEN 'settled' ELSE status END
                           WHERE recipient_id=%s RETURNING *""", (response, r["recipient_id"])).fetchone()
        return {**_page(cur, tid, r, c, p, locale), "receipt_id": receipt if keep else None}
