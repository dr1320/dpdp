"""Outsourcing register for sector packs (RBI outsourcing directions, IRDAI master circular).

One row per arrangement with a processor: what is outsourced, whether it is material, the contract clauses it has, who
approved it and the exit plan. Reviews, audits and exit tests are append-only evidence. Every arrangement is checked
against the enabled packs, and each gap names the rule it comes from.
"""
from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, timedelta
from typing import Literal

from fastapi import APIRouter, Depends
from psycopg import Cursor
from pydantic import BaseModel, Field

from dpdp import regimes
from dpdp.core import audit, db
from dpdp.core.auth import Caller, require
from dpdp.core.errors import Problem

router = APIRouter(prefix="/v1/outsourcing", tags=["vendors"])
READ = require("vendor:admin", "audit:read")
WRITE = require("vendor:admin")
Kind = Literal["it", "financial", "other"]


class ArrangementIn(BaseModel):
    code: str = Field(pattern=r"^[a-z0-9][a-z0-9_-]{1,63}$")
    processor_code: str
    activity: str = Field(min_length=3)
    kind: Kind = Field(description="it: IT services; financial: financial services; other")
    material: bool
    materiality_reason: str = Field(min_length=5, description="Why it is or is not material, kept as evidence")
    started_on: date
    ends_on: date | None = None
    contract_ref: str | None = None
    clauses: list[str] = Field([], description="ids of the clauses the contract has (GET /v1/outsourcing/clauses)")
    subcontractors: list[str] = []
    data_locations: list[str] = ["IN"]
    exit_plan_ref: str | None = None
    approved_by: str | None = None
    approved_on: date | None = None


class ArrangementPatch(BaseModel):
    activity: str | None = Field(None, min_length=3)
    material: bool | None = None
    materiality_reason: str | None = Field(None, min_length=5)
    ends_on: date | None = None
    contract_ref: str | None = None
    clauses: list[str] | None = None
    subcontractors: list[str] | None = None
    data_locations: list[str] | None = None
    exit_plan_ref: str | None = None
    approved_by: str | None = None
    approved_on: date | None = None
    ended_on: date | None = None


def _packs(cur: Cursor, tid) -> list[tuple[str, dict]]:
    return [(c, regimes.get(c)["outsourcing"]) for c in regimes.for_tenant(cur, tid) if "outsourcing" in regimes.get(c)]


def _applies(rule: dict, a: dict) -> bool:
    return a["kind"] in rule.get("kinds", [a["kind"]])


def _known(clauses: list[str], packs: list[tuple[str, dict]]) -> None:
    unknown = set(clauses) - {c["id"] for _, p in packs for c in p["clauses"]}
    if unknown:
        raise Problem(422, "unknown_clause", ", ".join(sorted(unknown)))


def _gaps(a: dict, done: dict, packs: list[tuple[str, dict]], today: date) -> tuple[list[dict], date | None]:
    """What the enabled packs still ask of this arrangement, and when its next review is due."""
    gaps, next_due = [], None
    if a["ended_on"]:
        return gaps, None
    for code, p in packs:
        def gap(id_: str, label: str, ref: str, regime: str = code) -> None:
            gaps.append({"regime": regime, "id": id_, "label": label, "ref": ref})

        for c in p["clauses"]:
            if _applies(c, a) and c["id"] not in a["clauses"]:
                gap(f"clause_{c['id']}", f"Contract clause missing: {c['label']}", c["ref"])
        for r in p["reviews"]:
            if _applies(r, a):
                last = done.get((a["arrangement_id"], r["kind"]))
                due = regimes.add_months(last or a["started_on"], r["every_months"])
                next_due = min(next_due or due, due)
                if due < today:
                    gap(f"{r['kind']}_overdue", f"{r['label']}: due {due.isoformat()}", r["ref"])
        place = p.get("data_in_india")
        abroad = sorted(set(a["data_locations"]) - {"IN"})
        if place and _applies(place, a) and abroad:
            gap("data_outside_india", f"Data is held in {', '.join(abroad)}: check it may leave India", place["ref"])
        hours = p.get("notice_under_hours")
        if hours and a["breach_notice_sla"] >= timedelta(hours=hours):
            gap("provider_notice_too_slow", f"The provider may take {a['breach_notice_sla'].total_seconds() / 3600:g} hours to report an "
                f"incident; your own report is due {hours} hours after the provider detects it", p["notice_ref"])
        if a["material"]:
            if not a["exit_plan_ref"]:
                gap("exit_plan", "No exit plan recorded for a material arrangement", next(
                    (c["ref"] for c in p["clauses"] if c["id"] == "termination_exit"), p["register_ref"]))
            if not (a["approved_by"] and a["approved_on"]):
                gap("approval", "No approval recorded for a material arrangement (good practice)", "")
    if a["ends_on"] and a["ends_on"] < today:
        gaps.append({"regime": None, "id": "contract_expired", "label": f"The contract ended on {a['ends_on']}", "ref": ""})
    return gaps, next_due


def register(cur: Cursor, tid) -> list[dict]:
    packs, today = _packs(cur, tid), datetime.now(UTC).date()
    done = {(r["arrangement_id"], r["kind"]): r["at"] for r in cur.execute(
        """SELECT arrangement_id, kind, max(performed_on) AS at FROM vendor.outsourcing_reviews
           WHERE tenant_id=%s AND outcome <> 'failed' GROUP BY 1, 2""", (tid,))}
    out = []
    for a in cur.execute("""SELECT o.*, p.code AS processor, p.legal_name AS provider, p.breach_notice_sla
                            FROM vendor.outsourcing o JOIN vendor.processors p USING (processor_id)
                            WHERE o.tenant_id=%s ORDER BY o.ended_on NULLS FIRST, o.material DESC, o.code""", (tid,)).fetchall():
        gaps, due = _gaps(a, done, packs, today)
        a = {k: v for k, v in a.items() if k not in ("tenant_id", "processor_id", "breach_notice_sla")}
        out.append({**a, "last_review": done.get((a["arrangement_id"], "review")), "last_audit": done.get((a["arrangement_id"], "audit")),
                    "last_exit_test": done.get((a["arrangement_id"], "exit_test")), "next_review_due": due, "gaps": gaps})
    return out


def _one(cur: Cursor, tid, code: str) -> dict:
    a = next((x for x in register(cur, tid) if x["code"] == code), None)
    if not a:
        raise Problem(404, "arrangement_not_found", code)
    return a


@router.get("")
def list_arrangements(caller: Caller = Depends(READ)):
    """The register: every arrangement, its last reviews and what the enabled rules still ask of it."""
    with db.tx(caller.tenant_id, caller.actor) as cur:
        return register(cur, caller.tenant_id)


@router.get("/clauses")
def list_clauses(caller: Caller = Depends(READ)):
    """Contract clauses the enabled packs ask for, and what they say may not be outsourced."""
    with db.tx(caller.tenant_id, caller.actor) as cur:
        packs = _packs(cur, caller.tenant_id)
    merged: dict[str, dict] = {}
    for code, p in packs:
        for c in p["clauses"]:
            m = merged.setdefault(c["id"], {"id": c["id"], "label": c["label"], "kinds": set(), "refs": []})
            m["kinds"] |= set(c.get("kinds", ("it", "financial", "other")))
            m["refs"].append(f"{code}: {c['ref']}")
    return {"clauses": [{**m, "kinds": sorted(m["kinds"])} for m in merged.values()],
            "not_allowed": [{**n, "regime": code} for code, p in packs for n in p["not_allowed"]]}


@router.post("", status_code=201)
def add_arrangement(body: ArrangementIn, caller: Caller = Depends(WRITE)):
    tid = caller.tenant_id
    with db.tx(tid, caller.actor) as cur:
        packs = _packs(cur, tid)
        if not packs:
            raise Problem(409, "no_outsourcing_rules", "turn on rbi_bank, rbi_nbfc or irdai first")
        _known(body.clauses, packs)
        p = cur.execute("SELECT processor_id FROM vendor.processors WHERE tenant_id=%s AND code=%s",
                        (tid, body.processor_code)).fetchone()
        if not p:
            raise Problem(404, "processor_not_found", body.processor_code)
        f = body.model_dump(exclude={"processor_code"})
        row = cur.execute(f"""INSERT INTO vendor.outsourcing (tenant_id, processor_id, created_by, {', '.join(f)})
                              VALUES (%s,%s,%s,{','.join(['%s'] * len(f))})
                              ON CONFLICT (tenant_id, code) DO NOTHING RETURNING arrangement_id""",  # nosec B608
                          (tid, p["processor_id"], caller.actor, *f.values())).fetchone()
        if not row:
            raise Problem(409, "arrangement_exists", body.code)
        audit.record(cur, tid, actor_type="user", actor_id=caller.actor, action="outsourcing.add",
                     resource=f"outsourcing:{body.code}", details=body.model_dump(mode="json"))
        return _one(cur, tid, body.code)


@router.patch("/{code}")
def change_arrangement(code: str, body: ArrangementPatch, caller: Caller = Depends(WRITE)):
    """Update an arrangement, or close it with ended_on. Every change goes to the audit log."""
    f = body.model_dump(exclude_unset=True)
    if "material" in f and not f.get("materiality_reason"):
        raise Problem(422, "materiality_reason_required", "say why the materiality changed")
    for k in ("activity", "material", "materiality_reason", "clauses", "subcontractors", "data_locations"):
        if k in f and f[k] is None:
            raise Problem(422, "value_required", k)
    if not f:
        raise Problem(422, "nothing_to_change")
    tid = caller.tenant_id
    with db.tx(tid, caller.actor) as cur:
        _one(cur, tid, code)
        _known(f.get("clauses", []), _packs(cur, tid))
        cur.execute(f"UPDATE vendor.outsourcing SET {', '.join(f'{k}=%s' for k in f)} WHERE tenant_id=%s AND code=%s",  # nosec B608
                    (*f.values(), tid, code))
        audit.record(cur, tid, actor_type="user", actor_id=caller.actor, action="outsourcing.update",
                     resource=f"outsourcing:{code}", details=body.model_dump(mode="json", exclude_unset=True))
        return _one(cur, tid, code)


class ReviewIn(BaseModel):
    kind: Literal["review", "audit", "exit_test"]
    performed_on: date
    summary: str = Field(min_length=5)
    outcome: Literal["ok", "issues_found", "failed"] = "ok"
    evidence_ref: str | None = None


@router.post("/{code}/reviews", status_code=201)
def record_review(code: str, body: ReviewIn, caller: Caller = Depends(WRITE)):
    """Record a review, audit or exit test. A failed one does not reset the clock."""
    if body.performed_on > datetime.now(UTC).date():
        raise Problem(422, "future_date")
    tid = caller.tenant_id
    with db.tx(tid, caller.actor) as cur:
        a = _one(cur, tid, code)
        rid = uuid.uuid4()
        cur.execute("""INSERT INTO vendor.outsourcing_reviews (review_id, tenant_id, arrangement_id, kind, performed_on, summary,
                                                               outcome, evidence_ref, recorded_by)
                       VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                    (rid, tid, a["arrangement_id"], body.kind, body.performed_on, body.summary, body.outcome,
                     body.evidence_ref, caller.actor))
        audit.record(cur, tid, actor_type="user", actor_id=caller.actor, action=f"outsourcing.{body.kind}",
                     resource=f"outsourcing:{code}", details=body.model_dump(mode="json"))
        return _one(cur, tid, code)


@router.get("/{code}/reviews")
def list_reviews(code: str, caller: Caller = Depends(READ)):
    with db.tx(caller.tenant_id, caller.actor) as cur:
        a = _one(cur, caller.tenant_id, code)
        return cur.execute("""SELECT kind, performed_on, summary, outcome, evidence_ref, recorded_by, recorded_at
                              FROM vendor.outsourcing_reviews WHERE arrangement_id=%s ORDER BY performed_on DESC, recorded_at DESC""",
                           (a["arrangement_id"],)).fetchall()
