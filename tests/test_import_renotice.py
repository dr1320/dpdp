"""Bulk import of existing customers and consents, and re-notice campaigns."""
from __future__ import annotations

import threading
import time
from datetime import UTC, datetime, timedelta

import pytest
from conftest import consent_body

from dpdp.core import audit, channels, db
from dpdp.modules import campaigns, imports

HEAD = "principal_ref,email,mobile,date_of_birth,locale,purpose,status,consented_at,evidence_ref\n"


def put(api, import_id, csv, part=1, **params):
    return api.c.put(f"/v1/imports/{import_id}/parts/{part}", params=params, content=csv.encode(),
                     headers={**api.h, "Content-Type": "text/csv"})


def new_import(api, **options):
    r = api.post("/v1/imports", json={"name": "Core banking", "source_system": "cbs", "options": options})
    assert r.status_code == 201, r.text
    return r.json()["import_id"]


def run_import(api, *parts, accept=False, **options):
    i = new_import(api, **options)
    for n, p in enumerate(parts, 1):
        r = put(api, i, HEAD + p, n)
        assert r.status_code == 200, r.text
    r = api.post(f"/v1/imports/{i}/start", json={"parts": len(parts), "accept_rejected": accept})
    assert r.status_code == 200, r.text
    imports.work(api.tenant_id, datetime.now(UTC))
    out = api.get(f"/v1/imports/{i}").json()
    assert out["status"] == "completed", out
    return out


def decision(api, ref, purpose="marketing_email"):
    return api.get("/v1/consent/verify", params={"principal_ref": ref, "purpose": purpose}).json()


def test_import_records_provable_consents(seeded):
    api = seeded
    before = api.get("/v1/imports").json()
    assert before == []
    out = run_import(api, "c1,c1@bank.example,9876543210,1980-02-03,hi-IN,marketing_email,granted,2021-04-01,BR12/F77\n"
                          "c1,,,,,order_fulfilment,yes,2021-04-01T10:00:00+05:30,\n"
                          "c2,,9876500000,,,marketing_email,withdrawn,2022-01-05,\n"
                          "c3,c3@bank.example,,,,,,,\n")
    assert out["checked"]["customers"] == 3 and out["checked"]["rejected"] == 0
    assert out["result"] == {"customers_new": 3, "granted": 2, "withdrawn": 1}
    assert decision(api, "c1")["decision"] == "allow"
    assert decision(api, "c2")["reason"] == "withdrawn"
    assert decision(api, "c3")["reason"] == "no_consent"
    h = api.get("/v1/consent/history", params={"principal_ref": "c1"}).json()
    assert all(c["valid"] for c in h["chains"].values()) and {a["source"] for a in h["artifacts"]} == {"import"}
    v = api.get(f"/v1/imports/{out['import_id']}/verify").json()
    assert v == {"valid": True, "parts_checked": 1, "ledger_entries_checked": 3, "broken_parts": []}
    with db.tx(api.tenant_id) as cur:
        assert audit.verify_chain(cur, api.tenant_id)["valid"]
        n = cur.execute("SELECT count(*) AS n FROM audit.events WHERE action='consent.import.part'").fetchone()["n"]
        p = cur.execute("SELECT payload FROM consent.import_parts").fetchall()
        ev = cur.execute("SELECT event_type FROM core.outbox WHERE event_type LIKE 'consent.%%'").fetchall()
        audit_text = str(cur.execute("SELECT details FROM audit.events").fetchall())
    assert n == 1 and all(x["payload"] is None for x in p)
    assert [e["event_type"] for e in ev] == ["consent.import.completed"]  # one event, not one per customer
    assert "bank.example" not in audit_text and "98765" not in audit_text


def test_tampering_with_an_imported_consent_is_found(seeded, database):
    import psycopg
    out = run_import(seeded, "c1,,,,,marketing_email,granted,2021-04-01,FORM-1\n")
    with psycopg.connect(database) as c:  # a database administrator edits the evidence behind the platform's back
        c.execute("ALTER TABLE consent.consent_artifacts DISABLE TRIGGER artifacts_append_only")
        c.execute("""UPDATE consent.consent_artifacts SET evidence=jsonb_set(evidence, '{evidence_ref}', '"FORM-2"')
                     WHERE tenant_id=%s""", (seeded.tenant_id,))
        c.execute("ALTER TABLE consent.consent_artifacts ENABLE TRIGGER artifacts_append_only")
    v = seeded.get(f"/v1/imports/{out['import_id']}/verify").json()
    assert v["valid"] is False and v["broken_parts"] == [1]


@pytest.mark.parametrize("order", [(0, 1, 2), (2, 1, 0), (1, 0, 2), (2, 0, 1), (0, 2, 1), (1, 2, 0)])
def test_latest_decision_wins_in_any_order(seeded, order):
    rows = ["c1,,,,,marketing_email,granted,2019-01-01,\n", "c1,,,,,marketing_email,withdrawn,2020-01-01,\n",
            "c1,,,,,marketing_email,granted,2021-01-01,\n"]
    run_import(seeded, *(rows[i] for i in order))
    assert decision(seeded, "c1")["decision"] == "allow"
    run_import(seeded, "c1,,,,,marketing_email,withdrawn,2021-01-01,\n")  # same date: the restrictive one wins
    assert decision(seeded, "c1")["reason"] == "withdrawn"
    again = run_import(seeded, *(rows[i] for i in order))
    assert not again["result"].get("granted") and decision(seeded, "c1")["reason"] == "withdrawn"
    h = seeded.get("/v1/consent/history", params={"principal_ref": "c1"}).json()
    assert h["chains"]["marketing_email"]["valid"]


def test_import_never_overrides_choices_made_here(seeded):
    api = seeded
    assert api.post("/v1/consent", json=consent_body(api, "c1")).status_code == 201
    api.post("/v1/consent/withdraw", json={"principal_ref": "c1", "purposes": ["marketing_email"]})
    today = datetime.now(UTC).isoformat()
    out = run_import(api, f"c1,other@mail.example,9876543210,,,marketing_email,granted,{today},\n"
                          f"c1,,,,,personalised_ads,granted,{today},\n")
    assert out["result"]["kept_refusal"] == 2 and out["result"]["customers_completed"] == 1
    assert decision(api, "c1")["reason"] == "withdrawn" and decision(api, "c1", "personalised_ads")["decision"] == "deny"
    issues = api.get(f"/v1/imports/{out['import_id']}/issues").json()
    assert {(i["line"], i["code"]) for i in issues} == {(2, "refused_or_withdrawn_here"), (3, "refused_or_withdrawn_here")}
    from dpdp.modules import identity
    with db.tx(api.tenant_id) as cur:
        p = identity.resolve(cur, api.tenant_id, "c1")
        assert identity.contact_of(api.tenant_id, p) == {"email": "c1@mail.example", "mobile": "9876543210"}


def test_imported_withdrawal_of_a_live_consent_halts_systems(seeded):
    api = seeded
    api.post("/v1/consent", json=consent_body(api, "c1", occurred_at="2025-01-01T00:00:00Z"))
    out = run_import(api, "c1,,,,,marketing_email,withdrawn,2025-06-01,\n")
    assert decision(api, "c1")["reason"] == "withdrawn"
    with db.tx(api.tenant_id) as cur:
        n = cur.execute("SELECT count(*) AS n FROM consent.halt_acknowledgments").fetchone()["n"]
        assert audit.verify_chain(cur, api.tenant_id)["valid"]
    assert n == 2
    assert api.get(f"/v1/imports/{out['import_id']}/verify").json()["valid"]


def test_children_need_a_guardian(seeded):
    dob = (datetime.now(UTC) - timedelta(days=3650)).date()
    out = run_import(seeded, f"kid,,,{dob},,marketing_email,granted,2024-01-01,\nlate,,,,,marketing_email,granted,2024-01-01,\n")
    assert out["result"]["held_for_guardian"] == 1
    assert decision(seeded, "kid")["decision"] == "deny"
    assert decision(seeded, "late")["decision"] == "allow"
    out = run_import(seeded, f"late,,,{dob},,,,,\n")
    assert out["result"]["expired_child"] == 1
    # verifying a guardian must not bring the old, unguarded consent to life
    for ref in ("kid", "late"):
        r = seeded.post("/v1/principals/guardian-verifications", json={
            "child_ref": ref, "guardian_ref": "parent", "relationship": "parent", "method": "manual_review", "evidence_ref": "ref-1"})
        assert r.status_code == 201, r.text
        assert decision(seeded, ref)["decision"] == "deny"


def test_bad_rows_are_reported_by_line_without_values(seeded):
    api = seeded
    i = new_import(api, mapping={"CIF": "principal_ref", "Consent": "status", "Product": "purpose", "Dt": "consented_at", "Mail": "email"},
                   date_format="dd/mm/yyyy")
    csv = ('CIF,Mail,Product,Consent,Dt,Branch\n1,a@b.example,marketing_email,Y,03/04/2020,x\n2,"secret, not an email",marketing_email,Y,03/04/2020,x\n'
           '3,,nope,Y,03/04/2020,x\n4,,marketing_email,maybe,03/04/2020,x\n5,,marketing_email,Y,2020-04-03,x\n6,,marketing_email,Y,,x\n'
           ',,marketing_email,Y,03/04/2020,x\n7,,marketing_email,Y,03/04/2099,x\n8,,fraud_prevention,Y,03/04/2020,x\n'
           '9,,order_fulfilment,N,03/04/2020,x\n10,x\n')
    r = put(api, i, csv, first_line=5002)
    assert r.status_code == 200, r.text
    assert r.json()["accepted"] == 1 and r.json()["rejected"] == 10
    issues = api.get(f"/v1/imports/{i}/issues").json()
    assert [(x["line"], x["code"]) for x in issues] == [
        (5003, "bad_email"), (5004, "unknown_purpose"), (5005, "bad_status"), (5006, "bad_date"), (5007, "missing_consent_date"),
        (5008, "missing_reference"), (5009, "date_out_of_range"), (5010, "not_a_consent_purpose"), (5011, "essential_purpose"),
        (5012, "wrong_number_of_columns")]
    text = api.get(f"/v1/imports/{i}/issues", params={"format": "csv"}).text
    assert "secret" not in text and text.splitlines()[1] == "5003,check,bad_email,email"
    assert api.post(f"/v1/imports/{i}/start", json={"parts": 2}).json()["title"] == "parts_missing"
    assert api.post(f"/v1/imports/{i}/start", json={"parts": 1}).json()["title"] == "rows_rejected"
    assert api.post(f"/v1/imports/{i}/start", json={"parts": 1, "accept_rejected": True}).status_code == 200
    assert put(api, i, csv).status_code == 409
    imports.work(api.tenant_id, datetime.now(UTC))
    with db.tx(api.tenant_id) as cur:  # 3 April, not 4 March, at midnight Indian time
        a = cur.execute("SELECT occurred_at FROM consent.consent_artifacts").fetchone()
    assert a["occurred_at"] == datetime(2020, 4, 2, 18, 30, tzinfo=UTC)
    for bad, code in ((b"\xff\xfe\x00", "not_utf8"), (b"a,b\n1,2\n", "missing_column"), (b'principal_ref\n"x', "not_csv"),
                      (b"principal_ref\n", "empty_part"), (b"principal_ref\n" + b"x\n" * 5001, "too_many_rows")):
        r = api.c.put(f"/v1/imports/{new_import(api)}/parts/1", content=bad, headers={**api.h, "Content-Type": "text/csv"})
        assert r.json()["title"] == code


def test_assumed_dates_cancel_and_housekeeping(seeded):
    api = seeded
    out = run_import(api, "c1,,,,,marketing_email,granted,,\n", default_consented_at="2020-01-01")
    assert out["checked"]["assumed_dates"] == 1
    with db.tx(api.tenant_id) as cur:
        assert cur.execute("SELECT evidence FROM consent.consent_artifacts").fetchone()["evidence"]["date_assumed"] is True
    a, b = new_import(api), new_import(api)
    for i in (a, b):
        assert put(api, i, HEAD + "c9,,,,,,,,\n").status_code == 200
    assert api.post(f"/v1/imports/{a}/cancel").json()["status"] == "cancelled"
    with db.tx(api.tenant_id) as cur:
        assert cur.execute("SELECT payload FROM consent.import_parts WHERE import_id=%s", (a,)).fetchone()["payload"] is None
        assert imports.housekeep(cur, api.tenant_id, datetime.now(UTC) - timedelta(days=14)) == 0
        assert imports.housekeep(cur, api.tenant_id, datetime.now(UTC) + timedelta(days=1)) == 1
        assert cur.execute("SELECT count(payload) AS n FROM consent.import_parts").fetchone()["n"] == 0


def test_failed_part_is_retried_then_can_be_resumed(seeded, monkeypatch):
    api = seeded
    i = new_import(api)
    put(api, i, HEAD + "c1,,,,,marketing_email,granted,2020-01-01,\n")
    api.post(f"/v1/imports/{i}/start", json={"parts": 1})
    real = imports._upsert_people
    monkeypatch.setattr(imports, "_upsert_people", lambda *a: (_ for _ in ()).throw(RuntimeError("c1 leaked?")))
    for d in range(imports.MAX_ATTEMPTS):
        imports.work(api.tenant_id, datetime.now(UTC) + timedelta(hours=d))
    out = api.get(f"/v1/imports/{i}").json()
    assert out["status"] == "failed" and out["last_error"] == "RuntimeError"
    monkeypatch.setattr(imports, "_upsert_people", real)
    assert api.post(f"/v1/imports/{i}/retry").status_code == 200
    imports.work(api.tenant_id, datetime.now(UTC))
    assert api.get(f"/v1/imports/{i}").json()["status"] == "completed" and decision(api, "c1")["decision"] == "allow"


def test_import_beside_live_traffic_and_a_second_worker(seeded):
    """Same people, two workers and live consents at once: no deadlocks, no lost or broken chains."""
    api = seeded
    i = new_import(api)
    for n in range(1, 9):
        put(api, i, HEAD + "".join(f"c{k},,,,,{p},granted,2020-01-0{n},\n" for k in range(150)
                                   for p in ("marketing_email", "order_fulfilment")), n)
    api.post(f"/v1/imports/{i}/start", json={"parts": 8})
    codes, errors = [], []

    def live(offset):
        for k in range(offset, 60, 2):
            codes.append(api.post("/v1/consent", json=consent_body(api, f"c{k}")).status_code)

    def worker():
        try:
            imports.work(api.tenant_id, datetime.now(UTC))
        except Exception as e:  # noqa: BLE001
            errors.append(e)
    ts = [threading.Thread(target=live, args=(0,)), threading.Thread(target=live, args=(1,)),
          threading.Thread(target=worker), threading.Thread(target=worker)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    imports.work(api.tenant_id, datetime.now(UTC) + timedelta(minutes=1))
    out = api.get(f"/v1/imports/{i}").json()
    assert not errors and set(codes) == {201} and out["status"] == "completed" and out["last_error"] is None
    with db.tx(api.tenant_id) as cur:
        assert audit.verify_chain(cur, api.tenant_id)["valid"]
        # nobody's own choice, made against a notice, was replaced by an imported record
        assert cur.execute("""SELECT count(*) AS n FROM consent.consent_state s JOIN consent.consent_artifacts a USING (artifact_id)
                              WHERE a.source='direct'""").fetchone()["n"] == 180
    for k in (0, 1, 59, 149):
        h = api.get("/v1/consent/history", params={"principal_ref": f"c{k}"}).json()
        assert all(c["valid"] for c in h["chains"].values())
    assert api.get(f"/v1/imports/{i}/verify").json()["valid"]


def test_access_rules_and_tenant_isolation(seeded, client):
    from conftest import _tenant
    api = seeded
    out = run_import(api, "c1,,,,,marketing_email,granted,2020-01-01,\n")
    key = api.post("/v1/admin/api-clients", json={"name": "app", "scopes": ["consent:write", "consent:verify"]})
    assert key.status_code == 201, key.text
    h = {"Authorization": f"Bearer {key.json()['api_key']}"}
    assert client.get("/v1/imports", headers=h).status_code == 403
    assert client.get("/v1/renotice-campaigns", headers=h).status_code == 403
    _, other = _tenant("other" + api.slug)
    assert client.get(f"/v1/imports/{out['import_id']}", headers={"Authorization": f"Bearer {other}"}).status_code == 404


# ============================================================== campaigns
class Sink:
    def __init__(self, fail=()):
        self.sent, self.fail = [], set(fail)

    def send(self, to, subject, body, template, locale):
        if to in self.fail:
            raise OSError("mailbox does not exist")
        self.sent.append((to, subject, body, template))
        return "ok"

    def token(self, to):
        return next(b for t, _, b, _ in reversed(self.sent) if t == to).split("/ui/notice/")[1].split()[0].split("#")[1]


@pytest.fixture()
def sinks():
    s = {"email": Sink(), "sms": Sink()}
    for k, v in s.items():
        channels.set_channel(k, v)
    yield s
    for k in s:
        channels.set_channel(k, None)


PEOPLE = ("p1,p1@x.example,9000000001,,hi-IN,marketing_email,granted,2020-01-01,\np1,,,,,personalised_ads,granted,2020-01-01,\n"
          "p2,p2@x.example,,,,marketing_email,granted,2020-01-01,\np3,,9000000003,,ta-IN,marketing_email,granted,2020-01-01,\n"
          "p4,,,,,marketing_email,granted,2020-01-01,\np5,p5@x.example,,,,marketing_email,denied,2020-01-01,\n"
          "p6,p6@x.example,,,,marketing_email,granted,2020-01-01,\n")


def campaign(api, **kw):
    r = api.post("/v1/renotice-campaigns", json={"name": "Existing customers", "notice_code": "web_signup",
                                                 "purposes": ["marketing_email", "personalised_ads"], **kw})
    assert r.status_code == 201, r.text
    return r.json()["campaign_id"]


def tick(api, now=None, times=3):
    from dpdp import worker
    for _ in range(times):
        campaigns.work(api.tenant_id, now or datetime.now(UTC))
        worker.run_notifications(api.tenant_id, now or datetime.now(UTC))
    campaigns.work(api.tenant_id, now or datetime.now(UTC))


def progress(api, cid):
    c = api.get(f"/v1/renotice-campaigns/{cid}").json()
    return c["status"], c["progress"]


def test_campaign_end_to_end(seeded, sinks, client):
    api = seeded
    run_import(api, PEOPLE)
    api.post("/v1/consent", json=consent_body(api, "live"))  # had a notice already: not in the audience
    assert api.get("/v1/renotice-campaigns/coverage").json() == {"without_notice": 5, "still_owed": 5}
    cid = campaign(api, no_response="expire", respond_days=30, reminder_days=[7])
    pv = api.get(f"/v1/renotice-campaigns/{cid}/preview").json()
    assert (pv["people"], pv["reachable"], pv["no_contact"], pv["first_channel"]) == (5, 4, 1, {"email": 3, "sms": 1})
    assert "{link}" in pv["sample"]["email"]["body"] and "Order updates" in pv["sample"]["email"]["body"]
    tick(api)
    assert not sinks["email"].sent  # a draft sends nothing
    assert api.post(f"/v1/renotice-campaigns/{cid}/launch").status_code == 200
    tick(api)
    assert sorted(t for t, *_ in sinks["email"].sent) == ["p1@x.example", "p2@x.example", "p6@x.example"]
    assert [t for t, *_ in sinks["sms"].sent] == ["9000000003"]
    st, pr = progress(api, cid)
    assert st == "running" and pr["notified"] == 4 and pr["unreachable"] == 1 and pr["to_send"] == 0
    assert api.get("/v1/renotice-campaigns/coverage").json() == {"without_notice": 5, "still_owed": 1}
    with db.tx(api.tenant_id) as cur:  # links are never stored
        assert sinks["email"].token("p1@x.example") not in str(cur.execute("SELECT rendered FROM notify.messages").fetchall())

    url = f"/v1/public/{api.slug}/renotice"
    bearer = {"headers": {"Authorization": f"Bearer {sinks['email'].token('p1@x.example')}"}}
    page = client.get(url, **bearer).json()
    assert {i["purpose"]: i["status"] for i in page["items"]} == {"marketing_email": "granted", "personalised_ads": "granted"}
    assert page["locale"] == "hi-IN" and page["no_response"] == "expire" and page["legacy"]
    assert decision(api, "p1")["consent_seq"] == 1  # opening the link changed nothing
    r = client.post(url, **bearer, json={"decisions": [{"purpose": "marketing_email", "status": "granted"}]})
    assert r.json()["title"] == "undecided"
    both = {"decisions": [{"purpose": "marketing_email", "status": "granted"}, {"purpose": "personalised_ads", "status": "withdrawn"}]}
    r = client.post(url, **bearer, json={**both, "locale": "hi-IN"})
    assert r.status_code == 200 and r.json()["response"] == "partly_withdrawn", r.text
    client.post(url, **bearer, json=both)  # a double click records nothing new
    d = decision(api, "p1")
    assert d["decision"] == "allow" and d["consent_seq"] == 2
    assert decision(api, "p1", "personalised_ads")["reason"] == "withdrawn"
    h = api.get("/v1/consent/history", params={"principal_ref": "p1"}).json()
    assert h["renotices"][0]["response"] == "partly_withdrawn" and all(c["valid"] for c in h["chains"].values())

    api.post("/v1/consent/withdraw", json={"principal_ref": "p6", "purposes": "all"})  # answered elsewhere
    tick(api, datetime.now(UTC) + timedelta(days=8))
    assert sorted(t for t, _, _, tpl in sinks["email"].sent + sinks["sms"].sent if tpl == "renotice_reminder") == [
        "9000000003", "p2@x.example"]
    tick(api, datetime.now(UTC) + timedelta(days=9))
    assert len(sinks["email"].sent) == 4  # one reminder only
    tick(api, datetime.now(UTC) + timedelta(days=31))
    st, pr = progress(api, cid)
    assert st == "completed" and pr["expired"] == 2 and pr["responded"] == 1
    assert decision(api, "p2")["reason"] == "expired" and decision(api, "p3")["reason"] == "expired"
    assert decision(api, "p1")["decision"] == "allow"
    assert decision(api, "p4")["decision"] == "allow"  # never told, so never expired
    csv = api.get(f"/v1/renotice-campaigns/{cid}/unreachable").text.splitlines()
    assert len(csv) == 2 and ",p4,unreachable," in csv[1]
    v = api.get(f"/v1/renotice-campaigns/{cid}/verify").json()
    assert v["valid"] and v["notices_checked"] == 4
    with db.tx(api.tenant_id) as cur:
        assert audit.verify_chain(cur, api.tenant_id)["valid"]
        cur.execute("UPDATE consent.campaign_recipients SET notified_at=notified_at - interval '1 year' WHERE notified_at IS NOT NULL")
    assert not api.get(f"/v1/renotice-campaigns/{cid}/verify").json()["valid"]


def test_keep_leaves_consent_and_failed_email_falls_back_to_sms(seeded, sinks):
    api = seeded
    sinks["email"].fail = {"p1@x.example"}
    run_import(api, PEOPLE)
    cid = campaign(api)
    api.post(f"/v1/renotice-campaigns/{cid}/launch")
    now = datetime.now(UTC)
    for h in range(0, 60, 5):
        tick(api, now + timedelta(hours=h), times=1)
    assert "9000000001" in [t for t, *_ in sinks["sms"].sent]
    tick(api, now + timedelta(days=40))
    st, pr = progress(api, cid)
    assert st == "completed" and pr["expired"] == 0 and pr["by_sms"] == 2
    assert decision(api, "p2")["decision"] == "allow"


def test_rate_limit_pause_and_urgent_messages_first(seeded, sinks):
    api = seeded
    run_import(api, "".join(f"q{i},q{i}@x.example,,,,marketing_email,granted,2020-01-01,\n" for i in range(30)))
    cid = campaign(api, rate_per_hour=10)
    api.post(f"/v1/renotice-campaigns/{cid}/launch")
    now = datetime.now(UTC)
    tick(api, now)
    assert len(sinks["email"].sent) == 10
    assert api.post(f"/v1/renotice-campaigns/{cid}/pause").json()["status"] == "paused"
    tick(api, now + timedelta(hours=2))
    assert len(sinks["email"].sent) == 10
    api.post(f"/v1/renotice-campaigns/{cid}/resume")
    campaigns.work(api.tenant_id, now + timedelta(hours=2))
    from dpdp.core import notify
    from dpdp.modules import identity
    with db.tx(api.tenant_id) as cur:
        t = identity.resolve(cur, api.tenant_id, "q0")["principal_token"]
        notify.queue(cur, api.tenant_id, principal_token=t, template="dsar_ack", locale="en-IN",
                     params={"reference_no": "R", "type": "access", "received_at": "x", "due_at": "y"})
        channels.drain(cur, api.tenant_id, now + timedelta(hours=2), limit=1)
    assert sinks["email"].sent[-1][3] == "dsar_ack"
    api.post(f"/v1/renotice-campaigns/{cid}/cancel")
    assert api.post(f"/v1/renotice-campaigns/{cid}/launch").status_code == 409


def test_links_cannot_be_forged_or_used_for_another_tenant(seeded, sinks, client):
    from conftest import _tenant
    api = seeded
    run_import(api, PEOPLE)
    cid = campaign(api, messages={"en-IN": {"body": "Hello from {org}. {link} {org.__class__}"}})
    api.post(f"/v1/renotice-campaigns/{cid}/launch")
    tick(api)
    tok = sinks["email"].token("p2@x.example")
    assert "Hello from " in sinks["email"].sent[-1][2] or any("Hello from " in b and "{org.__class__}" in b for _, _, b, _ in sinks["email"].sent)
    def opened(t, slug=api.slug):
        return client.get(f"/v1/public/{slug}/renotice", headers={"Authorization": f"Bearer {t}".encode()}).status_code
    assert opened(tok) == 200 and client.get(f"/v1/public/{api.slug}/renotice").status_code == 404
    bad = "A" if tok[0] != "A" else "B"
    for t in (tok[:22] + "AAAA" + tok[26:], bad + tok[1:], tok[:22], "x", "é", "a" * 500):
        assert opened(t) == 404, t
    slug2 = "z" + api.slug
    _tenant(slug2)
    assert opened(tok, slug2) == 404
    from dpdp.modules import identity
    with db.tx(api.tenant_id) as cur:
        identity.shred(cur, api.tenant_id, identity.resolve(cur, api.tenant_id, "p2")["principal_token"])
    assert opened(tok) == 404


def test_campaign_input_checks(seeded):
    api = seeded
    base = {"name": "x", "notice_code": "web_signup"}
    for extra, code in (({"purposes": ["fraud_prevention"]}, 422), ({"notice_code": "nope"}, 404), ({"reminder_days": [30]}, 422),
                        ({"messages": {"en-IN": {"sms": "no link"}}}, 422), ({"channels": []}, 422)):
        assert api.post("/v1/renotice-campaigns", json={**base, **extra}).status_code == code, extra


def test_answers_while_the_worker_closes_the_campaign(seeded, sinks, client):
    """Answers and expiry touch the same people at once: no deadlock, and an answer always beats expiry."""
    api = seeded
    n = 60
    run_import(api, "".join(f"q{i},q{i}@x.example,,,,marketing_email,granted,2020-01-01,\n" for i in range(n)))
    cid = campaign(api, purposes=["marketing_email"], no_response="expire")
    api.post(f"/v1/renotice-campaigns/{cid}/launch")
    tick(api)
    codes = []

    def answer(k):
        for i in range(k, n, 2):
            r = client.post(f"/v1/public/{api.slug}/renotice", headers={"Authorization": f"Bearer {sinks['email'].token(f'q{i}@x.example')}"},
                            json={"decisions": [{"purpose": "marketing_email", "status": "granted"}]})
            codes.append(r.status_code)
    ts = [threading.Thread(target=answer, args=(k,)) for k in (0, 1)]
    [t.start() for t in ts]
    time.sleep(0.1)
    campaigns.work(api.tenant_id, datetime.now(UTC) + timedelta(days=31))
    [t.join() for t in ts]
    assert codes == [200] * n
    assert {decision(api, f"q{i}")["decision"] for i in range(n)} == {"allow"}
