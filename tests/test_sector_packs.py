"""RBI (banks, NBFCs) and IRDAI packs: incident clocks, statutory retention during erasure, outsourcing register."""
import json
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import psycopg
import pytest
from conftest import OWNER_DSN, consent_body

from dpdp import regimes
from dpdp.modules import statutory

TODAY = datetime.now(UTC).date()


def _enable(api, *codes):
    r = api.c.put("/v1/admin/regimes", headers=api.h, json={"regimes": list(codes)})
    assert r.status_code == 200, r.text


def _asset(api, system, locator, category, *processors):
    r = api.post("/v1/inventory/assets", json={"system_code": system, "locator": locator, "data_category": category,
                                               "purposes": ["order_fulfilment"], "shared_with_processors": list(processors)})
    assert r.status_code == 201, r.text
    return r.json()["asset_id"]


def _erase(api, ref):
    c = api.post("/v1/erasure/cascade", json={"principal_ref": ref, "scope": {"purposes": ["order_fulfilment"]}})
    assert c.status_code == 202, c.text
    return api.get(f"/v1/erasure/cascade/{c.json()['cascade_id']}").json()


def _event(api, ref, event, on, **extra):
    r = api.post("/v1/retention/events", json={"principal_ref": ref, "event": event, "occurred_on": on.isoformat(), **extra})
    assert r.status_code == 201, r.text
    return r.json()


def _years_ago(n, days=0):
    return regimes.add_months(TODAY, -12 * n) + timedelta(days=days)


def _receipts(api, cascade):
    for t in cascade["plan"]:
        if t["status"] == "sent":
            assert api.post("/v1/erasure/receipts", json={"task_id": t["task_id"], "result": "erased",
                                                          "completed_at": datetime.now(UTC).isoformat()}).status_code == 200


# ------------------------------------------------------------------ packs
def test_packs_load_and_are_not_privacy_laws(api):
    for code in ("rbi_bank", "rbi_nbfc", "irdai"):
        p = regimes.get(code)
        assert p["kind"] == "sector" and not regimes.is_privacy(code)
        assert len({c["activity"] for c in p["controls"]}) == len(p["controls"])
    assert api.c.put("/v1/admin/regimes", headers=api.h, json={"regimes": ["rbi_bank"]}).json()["title"] == "privacy_law_required"


@pytest.mark.parametrize("change", [
    {"retention": [{"id": "x", "label": "x", "ref": "x", "categories": ["a"], "from": "someday", "years": 5}]},
    {"retention": [{"id": "x", "label": "x", "ref": "x", "categories": ["a"], "from": "claim_settled"}]},
    {"retention": [{"id": "x", "label": "x", "ref": "x", "categories": ["a"], "from": "claim_settled",
                    "bands": [{"below": 5, "years": 1}]}]},
    {"outsourcing": {"clauses": []}}])
def test_bad_sector_packs_are_refused(change):
    with pytest.raises(ValueError):
        regimes._validate({**json.loads(json.dumps(regimes.get("irdai"))), **change}, "test")


# ------------------------------------------------------------------ incidents
def test_rbi_clock_runs_from_detection_and_irdai_from_noticing(seeded):
    api = seeded
    _enable(api, "dpdp", "cert_in", "rbi_bank", "irdai")
    detected = datetime.now(UTC) - timedelta(hours=3)
    aware = detected + timedelta(hours=2)
    body = {"title": "Ransomware at the mailer", "detected_at": detected.isoformat(), "aware_at": aware.isoformat(),
            "nature": "unavailability", "data_categories": ["contact"]}
    inc = api.post("/v1/breaches", json={**body, "processor_code": "mailer-co"}).json()
    duty = {(o["regime"], o["recipient"]): o for o in inc["obligations"]}
    assert datetime.fromisoformat(duty["rbi_bank", "rbi"]["due_at"]) == detected + timedelta(hours=6)
    assert datetime.fromisoformat(duty["irdai", "irdai"]["due_at"]) == aware + timedelta(hours=6)
    assert datetime.fromisoformat(duty["cert_in", "cert_in"]["due_at"]) == aware + timedelta(hours=6)
    leak = duty["rbi_bank", "rbi_outsourcing"]
    assert leak["due_at"] is None and leak["due_rule"] == "immediately"
    facts = api.get(f"/v1/breaches/{inc['incident_id']}/sector-report").json()
    assert facts["service_provider"]["code"] == "mailer-co" and {d["regime"] for d in facts["duties"]} == {"rbi_bank", "irdai"}
    # no provider involved: no outsourcing duty
    own = api.post("/v1/breaches", json=body).json()
    assert "rbi_outsourcing" not in {o["recipient"] for o in own["obligations"]}
    # a 6-hour duty warns two hours before, then at the deadline
    from dpdp import worker
    worker.run_timers(api.tenant_id, detected + timedelta(hours=4, minutes=1))
    with psycopg.connect(OWNER_DSN) as c:
        entries = [r[0] for r in c.execute("SELECT entry FROM breach.timeline WHERE incident_id=%s", (own["incident_id"],))]
    assert any("(rbi_bank): 2 hours left" in e for e in entries) and not any("deadline reached" in e for e in entries)


def test_sector_report_needs_a_sector_duty(seeded):
    now = datetime.now(UTC).isoformat()
    inc = seeded.post("/v1/breaches", json={"title": "x", "detected_at": now, "aware_at": now, "nature": "loss", "data_categories": []}).json()
    assert seeded.get(f"/v1/breaches/{inc['incident_id']}/sector-report").json()["title"] == "no_sector_duties"
    assert not {o["regime"] for o in inc["obligations"]} & {"rbi_bank", "rbi_nbfc", "irdai"}


# ------------------------------------------------------------------ retention dates
def _rule(code, id_):
    return next(r for r in regimes.get(code)["retention"] if r["id"] == id_)


def _ev(event, on, amount=None):
    return {"event": event, "occurred_on": on, "amount_inr": amount}


def test_claim_bands_follow_the_amount():
    r, d = _rule("irdai", "settled_claims"), date(2024, 2, 29)
    for amount, year in [(Decimal("99999.99"), 2027), (Decimal(100000), 2029), (Decimal(1000000), 2031), (Decimal(2000000), 2036), (None, 2036)]:
        assert statutory.keep_until(r, [_ev("claim_settled", d, amount)]).year == year
    # an old large claim outlasts a newer small one
    assert statutory.keep_until(r, [_ev("claim_settled", date(2020, 1, 1), Decimal(2500000)),
                                    _ev("claim_settled", date(2024, 1, 1), Decimal(5000))]) == date(2032, 1, 1)


def test_keep_until_needs_the_starting_event():
    r = _rule("irdai", "policy_records")
    assert statutory.keep_until(r, []) is None
    assert statutory.keep_until(r, [_ev("last_transaction", date(2000, 1, 1))]) is None  # the policy may still be running
    assert statutory.keep_until(r, [_ev("policies_ended", date(2010, 1, 1)), _ev("last_transaction", date(2012, 1, 1))]) == date(2022, 1, 1)


# ------------------------------------------------------------------ retention during erasure
def test_rbi_keeps_kyc_erases_the_rest_and_releases_after_five_years(seeded):
    api = seeded
    _enable(api, "dpdp", "rbi_bank")
    kyc = _asset(api, "crm-db", "public.customers.pan", "kyc", "mailer-co")
    api.post("/v1/consent", json=consent_body(api, ref="cust_k"))
    plan = _erase(api, "cust_k")
    kept = [t for t in plan["plan"] if t["status"] == "excepted"]
    assert len(kept) == 1 and kept[0]["target"] == "system:crm-db" and kept[0]["assets"] == 1
    assert kept[0]["exception"]["rules"][0]["waiting_for"] == "relationship_ended" and kept[0]["exception"]["retain_until"] is None
    sent = {t["target"] for t in plan["plan"] if t["status"] == "sent"}
    assert sent == {"system:crm-db", "system:billing", "processor:mailer-co"}  # the email address and the mailer's copy still go
    with psycopg.connect(OWNER_DSN) as c:
        payloads = [r[0] for r in c.execute("SELECT payload FROM core.outbox WHERE tenant_id=%s AND event_type='erasure.requested'", (api.tenant_id,))]
    assert payloads and not any(kyc in json.dumps(p) for p in payloads)
    _receipts(api, plan)
    assert api.get(f"/v1/erasure/cascade/{plan['cascade_id']}").json()["status"] == "partially_completed"

    held = api.get("/v1/retention/held").json()
    assert [(h["target"], h["releasable"], h["waiting_for"]) for h in held] == [("crm-db", False, ["relationship_ended"])]
    release = f"/v1/retention/held/{held[0]['task_id']}/release"
    assert api.post(release).json()["title"] == "retention_not_ended"
    early = _event(api, "cust_k", "relationship_ended", _years_ago(5))  # kept through its last day, today
    assert api.get("/v1/retention/held").json()[0]["retain_until"] == TODAY.isoformat()
    assert api.post(release).status_code == 409
    api.post(f"/v1/retention/events/{early['event_id']}/void", json={"reason": "wrong date"})
    assert api.get("/v1/retention/held").json()[0]["retain_until"] is None
    _event(api, "cust_k", "relationship_ended", _years_ago(5, -1))
    # a legal hold still wins
    hold = api.post("/v1/legal-holds", json={"reference": "LH-9", "reason": "suit", "principal_ref": "cust_k"}).json()
    assert api.post(release).json()["title"] == "legal_hold_applies"
    api.post(f"/v1/legal-holds/{hold['hold_id']}/release")
    done = api.post(release).json()
    task = next(t for t in done["plan"] if t["task_id"] == held[0]["task_id"])
    assert (task["status"], task["action"], task["exception"]) == ("sent", "erase", None)
    _receipts(api, done)
    assert api.get(f"/v1/erasure/cascade/{plan['cascade_id']}").json()["status"] == "completed"
    assert api.get("/v1/retention/held").json() == []


def test_strictest_rule_wins(seeded):
    api = seeded
    _enable(api, "dpdp", "irdai")
    _asset(api, "crm-db", "public.kyc", "kyc")
    api.post("/v1/consent", json=consent_body(api, ref="cust_i"))
    _event(api, "cust_i", "relationship_ended", _years_ago(6))          # AML: ended a year ago
    ex = next(t["exception"] for t in _erase(api, "cust_i")["plan"] if t["exception"])
    assert ex["retain_until"] is None                                    # 10-year rule: not started as far as we know
    _event(api, "cust_i", "policies_ended", _years_ago(6))
    held = api.get("/v1/retention/held").json()[0]
    assert held["retain_until"] == _years_ago(-4).isoformat() and not held["releasable"]


def test_processor_that_hosts_the_records_is_not_told_to_erase(seeded):
    api = seeded
    _enable(api, "dpdp", "rbi_nbfc")
    assert api.post("/v1/inventory/systems", json={"code": "hosted-los", "kind": "saas", "owner_team": "loans", "hosting": "cloud_in",
                                                   "processor_code": "mailer-co"}).status_code == 201
    _asset(api, "hosted-los", "kyc", "kyc")
    api.post("/v1/consent", json=consent_body(api, ref="cust_p"))
    plan = {t["target"]: t["status"] for t in _erase(api, "cust_p")["plan"]}
    assert plan["system:hosted-los"] == "excepted" and plan["processor:mailer-co"] == "excepted"


def test_own_category_names(seeded):
    api = seeded
    assert api.c.put("/v1/retention/statutory/rbi_bank/transactions", headers=api.h, json={"data_categories": ["invoices"]}).json()["title"] == "regime_not_enabled"
    _enable(api, "dpdp", "rbi_bank")
    cover = {r["id"]: r["assets"] for r in api.get("/v1/retention/statutory").json()}
    assert cover == {"kyc_identity": 0, "transactions": 0}
    r = api.c.put("/v1/retention/statutory/rbi_bank/transactions", headers=api.h, json={"data_categories": ["invoices"]}).json()
    assert r["customised"] and r["assets"] == 1
    assert api.c.put("/v1/retention/statutory/rbi_bank/nope", headers=api.h, json={"data_categories": ["x"]}).status_code == 404
    api.post("/v1/consent", json=consent_body(api, ref="cust_c"))
    assert {t["target"] for t in _erase(api, "cust_c")["plan"] if t["status"] == "excepted"} == {"system:billing"}


def test_event_validation(seeded):
    api = seeded
    api.post("/v1/consent", json=consent_body(api, ref="cust_v"))
    base = {"principal_ref": "cust_v", "event": "last_transaction", "occurred_on": TODAY.isoformat()}
    future = (TODAY + timedelta(days=1)).isoformat()
    assert api.post("/v1/retention/events", json={**base, "occurred_on": future}).json()["title"] == "future_date"
    assert api.post("/v1/retention/events", json={**base, "amount_inr": 5}).json()["title"] == "amount_not_applicable"
    assert api.post("/v1/retention/events", json={**base, "principal_ref": "nobody"}).status_code == 404
    api.post("/v1/retention/events", json=base)
    who = {"principal_ref": "cust_v"}
    assert [e["event"] for e in api.post("/v1/retention/events/lookup", json=who).json()] == ["last_transaction"]
    assert api.post("/v1/retention/events/lookup", json={"principal_ref": "nobody"}).status_code == 404
    assert api.get("/v1/retention/events", params=who).json() == api.post("/v1/retention/events/lookup", json=who).json()


def test_without_a_sector_pack_erasure_is_unchanged(seeded):
    api = seeded
    _asset(api, "crm-db", "public.customers.pan", "kyc")
    api.post("/v1/consent", json=consent_body(api, ref="cust_n"))
    assert {t["status"] for t in _erase(api, "cust_n")["plan"]} == {"sent"}


# ------------------------------------------------------------------ releasing a legal hold
def test_released_hold_does_not_erase_what_another_rule_keeps(seeded):
    api = seeded
    _enable(api, "dpdp", "rbi_bank")
    _asset(api, "crm-db", "public.customers.pan", "kyc")
    api.post("/v1/consent", json=consent_body(api, ref="cust_r"))
    a = api.post("/v1/legal-holds", json={"reference": "A", "reason": "suit", "principal_ref": "cust_r"}).json()
    plan = _erase(api, "cust_r")
    b = api.post("/v1/legal-holds", json={"reference": "B", "reason": "inquiry", "principal_ref": "cust_r"}).json()
    url = f"/v1/erasure/cascade/{plan['cascade_id']}"
    assert plan["status"] == "on_hold"
    api.post(f"/v1/legal-holds/{a['hold_id']}/release")
    after = api.get(url).json()
    assert after["status"] == "on_hold" and {t["exception"]["ref"] for t in after["plan"]} == {"B"}
    api.post(f"/v1/legal-holds/{b['hold_id']}/release")
    after = api.get(url).json()
    crm = [t for t in after["plan"] if t["target"] == "system:crm-db"]
    assert sorted((t["status"], t["action"], t["assets"]) for t in crm) == [("excepted", "restrict", 1), ("sent", "erase", 1)]


def test_released_hold_does_not_skip_the_48_hour_notice(seeded):
    api = seeded
    api.post("/v1/consent", json=consent_body(api, ref="cust_w"))
    hold = api.post("/v1/legal-holds", json={"reference": "A", "reason": "suit", "principal_ref": "cust_w"}).json()
    c = api.post("/v1/erasure/cascade", json={"principal_ref": "cust_w", "pre_erasure_notice": {"required": True}}).json()
    api.post(f"/v1/legal-holds/{hold['hold_id']}/release")
    after = api.get(f"/v1/erasure/cascade/{c['cascade_id']}").json()
    assert after["status"] == "awaiting_notice" and {t["status"] for t in after["plan"]} == {"queued"}


# ------------------------------------------------------------------ outsourcing register
ARR = {"code": "crm-hosting", "processor_code": "mailer-co", "activity": "Customer email platform", "kind": "it", "material": True,
       "materiality_reason": "Holds contact data of every customer"}


def test_outsourcing_register_gaps_and_evidence(seeded):
    api = seeded
    old = {**ARR, "started_on": _years_ago(2).isoformat()}
    assert api.post("/v1/outsourcing", json=old).json()["title"] == "no_outsourcing_rules"
    _enable(api, "dpdp", "rbi_bank")
    assert api.post("/v1/outsourcing", json={**old, "clauses": ["made_up"]}).json()["title"] == "unknown_clause"
    a = api.post("/v1/outsourcing", json={**old, "data_locations": ["IN", "SG"]}).json()
    ids = {g["id"] for g in a["gaps"]}
    assert {"clause_incident_reporting", "clause_data_in_india", "review_overdue", "data_outside_india", "provider_notice_too_slow",
            "exit_plan", "approval"} <= ids
    assert api.post("/v1/outsourcing", json=old).json()["title"] == "arrangement_exists"
    clauses = [c["id"] for c in api.get("/v1/outsourcing/clauses").json()["clauses"]]
    with psycopg.connect(OWNER_DSN) as c:
        c.execute("UPDATE vendor.processors SET breach_notice_sla='2 hours' WHERE tenant_id=%s", (api.tenant_id,))
    a = api.patch("/v1/outsourcing/crm-hosting", json={"clauses": clauses, "data_locations": ["IN"], "exit_plan_ref": "DMS-7",
                                                       "approved_by": "Board", "approved_on": TODAY.isoformat()}).json()
    assert {g["id"] for g in a["gaps"]} == {"review_overdue"}
    rev = {"kind": "review", "performed_on": TODAY.isoformat(), "summary": "Annual review"}
    assert api.post("/v1/outsourcing/crm-hosting/reviews", json={**rev, "outcome": "failed"}).json()["gaps"]
    a = api.post("/v1/outsourcing/crm-hosting/reviews", json=rev).json()
    assert a["gaps"] == [] and a["next_review_due"] == _years_ago(-1).isoformat()
    assert len(api.get("/v1/outsourcing/crm-hosting/reviews").json()) == 2
    assert api.patch("/v1/outsourcing/crm-hosting", json={"material": False}).json()["title"] == "materiality_reason_required"
    law = next(x for x in api.get("/v1/compliance/overview").json()["laws"] if x["regime"] == "rbi_bank")
    ok = {c["id"]: c["ok"] for c in law["checks"]}
    assert ok["outsourcing_gaps"] and ok["outsourcing_register"] and not ok["retention_kyc_identity"] and not ok["role_ciso"]
    with psycopg.connect(OWNER_DSN) as c, pytest.raises(psycopg.Error):
        c.execute("UPDATE vendor.outsourcing_reviews SET summary='x' WHERE tenant_id=%s", (api.tenant_id,))


def test_rules_differ_by_kind_of_outsourcing(seeded):
    api = seeded
    _enable(api, "dpdp", "rbi_bank")
    a = api.post("/v1/outsourcing", json={**ARR, "code": "collections", "kind": "financial", "started_on": TODAY.isoformat()}).json()
    ids = {g["id"] for g in a["gaps"]}
    assert "clause_audit_rights" in ids and not ids & {"clause_incident_reporting", "clause_data_in_india", "review_overdue"}


# ------------------------------------------------------------------ controls and separation
def test_sector_controls_and_tenant_isolation(seeded, client):
    from conftest import Api, _tenant
    api = seeded
    _enable(api, "dpdp", "rbi_nbfc")
    now = datetime.now(UTC).isoformat()
    r = api.post("/v1/security/activities", json={"activity": "rbi_dr_drill", "performed_at": now, "summary": "Half-yearly DR drill"})
    assert r.status_code == 201 and r.json()["regime"] == "rbi_nbfc"  # rbi_bank has the same activity
    pack = api.get("/v1/security/compliance").json()["packs"][0]
    assert {c["id"]: c["status"] for c in pack["controls"]}["dr_drill"] == "ok"
    api.post("/v1/consent", json=consent_body(api, ref="cust_z"))
    _event(api, "cust_z", "last_transaction", TODAY)
    api.post("/v1/outsourcing", json={**ARR, "started_on": TODAY.isoformat()})
    t, key = _tenant("other" + str(api.tenant_id)[:8])
    other = Api(client, key, "other", t["tenant_id"])
    _enable(other, "dpdp", "rbi_nbfc")
    assert other.get("/v1/outsourcing").json() == [] and other.get("/v1/retention/held").json() == []
    assert other.patch("/v1/outsourcing/crm-hosting", json={"activity": "mine"}).status_code == 404
