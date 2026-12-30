"""Statutory retention from sector packs (RBI, IRDAI): what another law makes you keep when someone asks for erasure.

A pack's `retention` rule names data categories, a period and the event that starts it ("5 years after the relationship
ended"). While a pack is on, the erasure planner keeps every asset a rule covers and erases the rest.

* The start dates come from your systems: POST /v1/retention/events. Without one the end date is unknown, so the data
  is kept: the period has not visibly started, let alone ended.
* Rules can overlap (KYC records of an insurer fall under two); the latest end date wins, and an unknown one beats all.
* Nothing is erased by the passing of time. GET /v1/retention/held shows what has become erasable; a person releases it.
"""
from __future__ import annotations

import json
import uuid
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Literal

from fastapi import APIRouter, Depends
from psycopg import Cursor
from pydantic import BaseModel, Field

from dpdp import regimes
from dpdp.core import audit, db
from dpdp.core.auth import Caller, require
from dpdp.core.errors import Problem
from dpdp.modules import identity

router = APIRouter(prefix="/v1/retention", tags=["retention-erasure"])
READ = require("lifecycle:admin", "audit:read")
WRITE = require("lifecycle:admin")
Event = Literal["relationship_ended", "last_transaction", "policies_ended", "claim_settled"]


# ------------------------------------------------------------------ rules
def rules(cur: Cursor, tid) -> list[dict]:
    """Retention rules of the enabled packs, with the tenant's own category names where it has set them."""
    own = {(r["regime"], r["rule_id"]): r["data_categories"] for r in cur.execute(
        "SELECT regime, rule_id, data_categories FROM lifecycle.statutory_categories WHERE tenant_id=%s", (tid,))}
    out = []
    for code in regimes.for_tenant(cur, tid):
        for r in regimes.get(code).get("retention", []):
            mine = own.get((code, r["id"]))
            out.append({**r, "regime": code, "categories": mine or r["categories"], "customised": mine is not None})
    return out


def events_of(cur: Cursor, tid, token: str) -> list[dict]:
    return cur.execute("""SELECT event_id, event, occurred_on, amount_inr, reference, recorded_by, recorded_at
                          FROM lifecycle.retention_events WHERE tenant_id=%s AND principal_token=%s AND voided_at IS NULL
                          ORDER BY occurred_on""", (tid, token)).fetchall()


def _years(rule: dict, amount: Decimal | None) -> int:
    if "bands" not in rule:
        return rule["years"]
    if amount is None:  # amount not recorded: the longest band
        return max(b["years"] for b in rule["bands"])
    return next(b["years"] for b in rule["bands"] if "below" not in b or amount < b["below"])


def keep_until(rule: dict, events: list[dict]) -> date | None:
    """Last day the record must be kept, or None when the event that starts the period is not on record."""
    if not any(e["event"] == rule["from"] for e in events):
        return None
    starts = {rule["from"], *rule.get("also", [])}
    return max(regimes.add_months(e["occurred_on"], 12 * _years(rule, e["amount_inr"])) for e in events if e["event"] in starts)


def exception_for(matched: list[dict], categories: set[str], events: list[dict]) -> dict:
    """The erasure task's exception: every rule that applies, and the date the last of them ends (None if unknown)."""
    applied = []
    for r in matched:
        until = keep_until(r, events)
        applied.append({"regime": r["regime"], "rule": r["id"], "ref": r["ref"], "retain_until": until and until.isoformat(),
                        "waiting_for": None if until else r["from"]})
    dates = [a["retain_until"] for a in applied]
    return {"type": "statutory_retention", "ref": "; ".join(f"{a['regime']}: {a['ref']}" for a in applied),
            "retain_until": None if None in dates else max(dates),
            "categories": sorted(categories & {c for r in matched for c in r["categories"]}), "rules": applied}


@router.get("/statutory")
def list_rules(caller: Caller = Depends(READ)):
    """Retention rules of the enabled sector packs, and how much of the data map each one covers."""
    with db.tx(caller.tenant_id, caller.actor) as cur:
        return coverage(cur, caller.tenant_id)


def coverage(cur: Cursor, tid) -> list[dict]:
    assets = {r["data_category"]: r["n"] for r in cur.execute(
        "SELECT data_category, count(*) AS n FROM inventory.data_assets WHERE tenant_id=%s GROUP BY 1", (tid,))}
    return [{**r, "assets": sum(assets.get(c, 0) for c in r["categories"])} for r in rules(cur, tid)]


class CategoriesIn(BaseModel):
    data_categories: list[str] = Field(min_length=1, description="Your data map's names for the records this rule covers; "
                                                                  "replaces the pack's names")


@router.put("/statutory/{regime}/{rule_id}")
def set_categories(regime: str, rule_id: str, body: CategoriesIn, caller: Caller = Depends(WRITE)):
    """Tell a rule which of your data categories it covers."""
    if not any(r["id"] == rule_id for r in regimes.get(regime).get("retention", [])):
        raise Problem(404, "retention_rule_not_found", f"{regime}/{rule_id}")
    tid = caller.tenant_id
    with db.tx(tid, caller.actor) as cur:
        before = next((r["categories"] for r in rules(cur, tid) if (r["regime"], r["id"]) == (regime, rule_id)), None)
        if before is None:
            raise Problem(409, "regime_not_enabled", regime)
        cur.execute("""INSERT INTO lifecycle.statutory_categories (tenant_id, regime, rule_id, data_categories, updated_by)
                       VALUES (%s,%s,%s,%s,%s) ON CONFLICT (tenant_id, regime, rule_id) DO UPDATE
                       SET data_categories=EXCLUDED.data_categories, updated_by=EXCLUDED.updated_by, updated_at=now()""",
                    (tid, regime, rule_id, sorted(set(body.data_categories)), caller.actor))
        audit.record(cur, tid, actor_type="user", actor_id=caller.actor, action="retention.statutory.categories",
                     resource=f"retention_rule:{regime}/{rule_id}", details={"before": before, "after": body.data_categories})
        return next(r for r in coverage(cur, tid) if (r["regime"], r["id"]) == (regime, rule_id))


# ------------------------------------------------------------------ events
class EventIn(BaseModel):
    principal_ref: str
    event: Event = Field(description="relationship_ended and policies_ended mean the person's last account or policy, not one of several")
    occurred_on: date
    amount_inr: Decimal | None = Field(None, ge=0, description="claim_settled only: the claim amount, which decides the period")
    reference: str | None = Field(None, description="e.g. the claim or account number in your system")


@router.post("/events", status_code=201)
def add_event(body: EventIn, caller: Caller = Depends(WRITE)):
    """Record the date a statutory retention period starts."""
    if body.occurred_on > datetime.now(UTC).date():
        raise Problem(422, "future_date")
    if body.amount_inr is not None and body.event != "claim_settled":
        raise Problem(422, "amount_not_applicable", "only claim_settled has an amount")
    tid = caller.tenant_id
    with db.tx(tid, caller.actor) as cur:
        p = identity.resolve(cur, tid, body.principal_ref)
        if not p:
            raise Problem(404, "principal_not_found")
        row = cur.execute("""INSERT INTO lifecycle.retention_events (tenant_id, principal_token, event, occurred_on, amount_inr,
                                                                     reference, recorded_by)
                             VALUES (%s,%s,%s,%s,%s,%s,%s) RETURNING event_id, event, occurred_on, amount_inr, reference""",
                          (tid, p["principal_token"], body.event, body.occurred_on, body.amount_inr, body.reference,
                           caller.actor)).fetchone()
        audit.record(cur, tid, actor_type="user", actor_id=caller.actor, action="retention.event.record",
                     resource=f"retention_event:{row['event_id']}",
                     details={"principal_token": p["principal_token"], "event": body.event, "occurred_on": body.occurred_on})
    return row


class VoidIn(BaseModel):
    reason: str = Field(min_length=5, description="e.g. wrong date, or the customer came back")


@router.post("/events/{event_id}/void")
def void_event(event_id: uuid.UUID, body: VoidIn, caller: Caller = Depends(WRITE)):
    """Withdraw a wrong date, or one that no longer holds because the customer came back."""
    tid = caller.tenant_id
    with db.tx(tid, caller.actor) as cur:
        n = cur.execute("""UPDATE lifecycle.retention_events SET voided_at=now(), voided_by=%s, void_reason=%s
                           WHERE tenant_id=%s AND event_id=%s AND voided_at IS NULL""",
                        (caller.actor, body.reason, tid, event_id)).rowcount
        if not n:
            raise Problem(404, "retention_event_not_found")
        audit.record(cur, tid, actor_type="user", actor_id=caller.actor, action="retention.event.void",
                     resource=f"retention_event:{event_id}", details={"reason": body.reason})
    return {"event_id": str(event_id), "voided": True}


@router.get("/events")
def list_events(principal_ref: str, caller: Caller = Depends(READ)):
    """Events recorded for one person. The reference is part of the URL here; the POST form keeps it out."""
    with db.tx(caller.tenant_id, caller.actor) as cur:
        p = identity.resolve(cur, caller.tenant_id, principal_ref)
        if not p:
            raise Problem(404, "principal_not_found")
        return events_of(cur, caller.tenant_id, p["principal_token"])


class EventsLookup(BaseModel):
    principal_ref: str = Field(min_length=1, max_length=256)


@router.post("/events/lookup")
def lookup_events(body: EventsLookup, caller: Caller = Depends(READ)):
    """The same list as the GET form, with the person's reference in the body so that no access log records it."""
    return list_events(body.principal_ref, caller)


# ------------------------------------------------------------------ data kept past an erasure
_HELD = """SELECT t.*, c.principal_token, c.mode, c.trigger_ref, s.code AS system, p.code AS processor
           FROM lifecycle.erasure_tasks t JOIN lifecycle.erasure_cascades c USING (cascade_id)
           LEFT JOIN inventory.systems s ON s.system_id=t.system_id
           LEFT JOIN vendor.processors p ON p.processor_id=t.processor_id
           WHERE t.tenant_id=%s AND t.status='excepted' AND t.exception->>'type'='statutory_retention'
             AND t.exception ? 'rules' AND c.status NOT IN ('awaiting_notice','cancelled')"""


def _now_excepted(cur: Cursor, tid, t: dict) -> dict | None:
    """The task's exception under today's rules and dates, or None if no enabled rule covers its data any more."""
    cats = {r["data_category"] for r in cur.execute(
        "SELECT DISTINCT data_category FROM inventory.data_assets WHERE tenant_id=%s AND asset_id = ANY(%s)",
        (tid, t["asset_ids"]))} or set(t["exception"]["categories"])
    matched = [r for r in rules(cur, tid) if cats & set(r["categories"])]
    return exception_for(matched, cats, events_of(cur, tid, t["principal_token"])) if matched else None


@router.get("/held")
def list_held(caller: Caller = Depends(READ)):
    """Data kept after an erasure because a sector rule requires it, recalculated from the dates now on record."""
    tid, today = caller.tenant_id, datetime.now(UTC).date().isoformat()
    out = []
    with db.tx(tid, caller.actor) as cur:
        for t in cur.execute(_HELD + " ORDER BY t.updated_at LIMIT 500", (tid,)).fetchall():
            ex = _now_excepted(cur, tid, t)
            until = ex and ex["retain_until"]
            out.append({"task_id": t["task_id"], "cascade_id": t["cascade_id"], "principal_token": t["principal_token"],
                        "request": t["trigger_ref"], "target": t["system"] or t["processor"],
                        "categories": (ex or t["exception"])["categories"],
                        "retain_until": until, "rules": ex["rules"] if ex else [],
                        "waiting_for": sorted({r["waiting_for"] for r in ex["rules"] if r["waiting_for"]}) if ex else [],
                        "releasable": ex is None or bool(until and until < today)})
    return out


@router.post("/held/{task_id}/release")
def release_held(task_id: uuid.UUID, caller: Caller = Depends(WRITE)):
    """Erase data whose statutory period has ended. Refused while any rule or legal hold still applies."""
    from dpdp.modules import lifecycle
    tid = caller.tenant_id
    with db.tx(tid, caller.actor) as cur:
        t = cur.execute(_HELD + " AND t.task_id=%s FOR UPDATE OF t", (tid, task_id)).fetchone()
        if not t:
            raise Problem(404, "held_task_not_found")
        ex = _now_excepted(cur, tid, t)
        if ex and not (ex["retain_until"] and ex["retain_until"] < datetime.now(UTC).date().isoformat()):
            raise Problem(409, "retention_not_ended", ex["ref"], retain_until=ex["retain_until"], rules=ex["rules"])
        cats = set((ex or t["exception"])["categories"])
        hold = next((h for h in lifecycle._holds_for(cur, tid, t["principal_token"])
                     if h["system_id"] in (None, t["system_id"])
                     and (not h["data_categories"] or cats & set(h["data_categories"]))), None)
        if hold:
            raise Problem(409, "legal_hold_applies", hold["reference"])
        cur.execute("""UPDATE lifecycle.erasure_tasks SET status='queued', action=%s, exception=NULL, updated_at=now()
                       WHERE task_id=%s""", (t["mode"], task_id))
        cur.execute("UPDATE lifecycle.erasure_cascades SET status='running', completed_at=NULL WHERE cascade_id=%s",
                    (t["cascade_id"],))
        audit.record(cur, tid, actor_type="user", actor_id=caller.actor, action="retention.held.release",
                     resource=f"erasure_task:{task_id}", details=json.loads(json.dumps(ex or t["exception"], default=str)))
        lifecycle.dispatch(cur, tid, t["cascade_id"])
        return lifecycle.cascade_view(cur, t["cascade_id"])
