"""Webhook -> queue -> workflow -> retry / dead-letter, against a REAL MySQL/MariaDB."""
import hashlib
import json
import os
import time
import uuid

from fastapi.testclient import TestClient

from app.config.database import cursor
from app.main import app
from app.repositories import events
from app.security.webhook import sign_headers
from tests.test_e2e import hdr, login, open_account, register_customer

SECRET = os.environ["WEBHOOK_SECRET"]


def q(sql, params=()):
    with cursor() as cur:
        cur.execute(sql, params)
        return cur.fetchall()


def post_event(c, event_id, event_type, data, source="payments", ts=None):
    raw = json.dumps({"event_id": event_id, "event_type": event_type, "data": data}).encode()
    return c.post(f"/webhooks/{source}", content=raw, headers={"Content-Type": "application/json",
                                                                **sign_headers(raw, SECRET, ts)})


def drain(worker, limit=50):
    n = 0
    while n < limit and worker.run_once():
        n += 1
    return n


def evt():
    return "evt_" + uuid.uuid4().hex[:12]


def event_row(source, event_id):
    return q("SELECT * FROM event_queue WHERE source=%s AND event_id=%s", (source, event_id))[0]


def test_webhook_security_and_idempotent_ingest():
    with TestClient(app) as c:
        body = {"event_id": evt(), "event_type": "test.flaky", "data": {}}
        raw = json.dumps(body).encode()
        h = {"Content-Type": "application/json"}
        assert c.post("/webhooks/payments", content=raw, headers=h).status_code == 401                      # no signature
        bad = sign_headers(raw, "wrong-secret-wrong-secret", None)
        assert c.post("/webhooks/payments", content=raw, headers={**h, **bad}).status_code == 401           # wrong key
        tampered = sign_headers(raw, SECRET)
        assert c.post("/webhooks/payments", content=raw + b" ", headers={**h, **tampered}).status_code == 401  # body altered
        stale = sign_headers(raw, SECRET, int(time.time()) - 3600)
        assert c.post("/webhooks/payments", content=raw, headers={**h, **stale}).status_code == 401          # replayed old request
        assert post_event(c, evt(), "no.such_event", {}).status_code == 422                                  # unsupported type
        assert c.post("/webhooks/Bad Source", content=raw, headers={**h, **sign_headers(raw, SECRET)}).status_code in (404, 422)

        eid = evt()
        r = post_event(c, eid, "test.flaky", {"fail_times": 0})
        assert r.status_code == 202 and r.json()["data"]["duplicate"] is False
        r2 = post_event(c, eid, "test.flaky", {"fail_times": 0})                                             # redelivery
        assert r2.status_code == 200 and r2.json()["data"]["duplicate"] is True
        assert r2.json()["data"]["event_pk"] == r.json()["data"]["event_pk"]
        assert len(q("SELECT 1 FROM event_queue WHERE source='payments' AND event_id=%s", (eid,))) == 1      # queued once
        assert post_event(c, eid, "test.flaky", {"fail_times": 5}).status_code == 409                        # same id, other payload
        assert post_event(c, eid, "test.flaky", {"fail_times": 0}, source="other").status_code == 202        # ids are per source


def test_payment_event_feeds_dual_approval_and_is_idempotent():
    with TestClient(app) as c:
        worker = app.state.event_worker
        mgr = login(c, "manager", "ManagerPass123")
        uname = "dave" + uuid.uuid4().hex[:5]
        tok = register_customer(c, uname)
        acc = open_account(c, tok, "Dave Wills")
        eid = evt()
        assert post_event(c, eid, "payment.received", {"account_number": acc, "amount": "250.00", "reference": "INV-1"}).status_code == 202
        drain(worker)
        ev = event_row("payments", eid)
        assert ev["status"] == "COMPLETED" and ev["attempts"] == 1

        tid = "TXN-" + hashlib.sha256(f"payments:{eid}".encode()).hexdigest()[:24].upper()
        t = c.get(f"/transactions/{tid}", headers=hdr(tok)).json()["data"]
        assert t["transaction_status"] == "PENDING" and t["amount"] == "250.00"
        bal = lambda: c.get(f"/accounts/{acc}/balance", headers=hdr(tok)).json()["data"]["balance"]
        assert bal() == "0.00"                                   # automation did NOT move money
        notes = c.get("/notifications", headers=hdr(tok)).json()["data"]
        assert len(notes) == 1 and "payment" in notes[0]["title"].lower()

        # simulate "worker crashed after doing the work but before acking": re-run the same event
        with cursor() as cur:
            cur.execute("UPDATE event_queue SET status='PENDING', attempts=0, locked_by=NULL WHERE event_pk=%s", (ev["event_pk"],))
        drain(worker)
        assert event_row("payments", eid)["status"] == "COMPLETED"
        assert len(q("SELECT 1 FROM transactions WHERE transaction_id=%s", (tid,))) == 1       # still ONE transaction
        assert len(c.get("/notifications", headers=hdr(tok)).json()["data"]) == 1               # still ONE notification

        # the automated credit still needs BOTH human approvals
        assert c.post(f"/approvals/manager/{tid}", headers=hdr(mgr), json={"approve": True, "details_hash": t["details_hash"]}).status_code == 409
        assert c.post(f"/approvals/customer/{tid}", headers=hdr(tok), json={"approve": True, "details_hash": t["details_hash"]}).status_code == 200
        r = c.post(f"/approvals/manager/{tid}", headers=hdr(mgr), json={"approve": True, "details_hash": t["details_hash"]})
        assert r.json()["data"]["transaction_status"] == "COMPLETED" and bal() == "250.00"

        # permanent business error (unknown account) is dead-lettered immediately, no retries
        bad = evt()
        post_event(c, bad, "payment.received", {"account_number": "999999999999", "amount": "5", "reference": "X"})
        drain(worker)
        e = event_row("payments", bad)
        assert e["status"] == "DEAD" and e["attempts"] == 1 and "Account not found" in e["last_error"]


def test_retry_backoff_deadletter_replay_and_recovery():
    with TestClient(app) as c:
        worker = app.state.event_worker
        admin, cust = login(c, "admin", "AdminPass123"), register_customer(c, "erin" + uuid.uuid4().hex[:5])

        # transient failures twice, success on attempt 3 (max 3)
        e1 = evt(); post_event(c, e1, "test.flaky", {"fail_times": 2}); drain(worker)
        row = event_row("payments", e1)
        assert row["status"] == "COMPLETED" and row["attempts"] == 3
        runs = [r["status"] for r in q("SELECT status FROM workflow_runs WHERE event_pk=%s ORDER BY run_id", (row["event_pk"],))]
        assert runs == ["FAILED", "FAILED", "SUCCEEDED"], runs

        # retries exhausted -> dead letter
        e2 = evt(); post_event(c, e2, "test.flaky", {"fail_times": 99}); drain(worker)
        row2 = event_row("payments", e2)
        assert row2["status"] == "DEAD" and row2["attempts"] == 3
        d = q("SELECT * FROM dead_letter_events WHERE event_pk=%s", (row2["event_pk"],))
        assert len(d) == 1 and d[0]["status"] == "OPEN" and "simulated" in d[0]["last_error"]

        # permanent error -> straight to DLQ after ONE attempt
        e3 = evt(); post_event(c, e3, "test.flaky", {"permanent": True}); drain(worker)
        row3 = event_row("payments", e3)
        assert row3["status"] == "DEAD" and row3["attempts"] == 1

        # DLQ admin API
        assert c.get("/events/dead-letters", headers=hdr(cust)).status_code == 403
        listing = c.get("/events/dead-letters", headers=hdr(admin)).json()["data"]
        ids = {x["event_pk"]: x["dlq_id"] for x in listing}
        assert row2["event_pk"] in ids and row3["event_pk"] in ids
        detail = c.get(f"/events/{row2['event_pk']}", headers=hdr(admin)).json()["data"]
        assert [r["attempt"] for r in detail["runs"]] == [1, 2, 3]

        r = c.post(f"/events/dead-letters/{ids[row3['event_pk']]}/replay", headers=hdr(admin))
        assert r.status_code == 200
        assert event_row("payments", e3)["status"] == "PENDING" and event_row("payments", e3)["attempts"] == 0
        assert c.post(f"/events/dead-letters/{ids[row3['event_pk']]}/replay", headers=hdr(admin)).status_code == 409  # not twice
        drain(worker)                                            # still permanent -> dead again, new OPEN entry
        assert event_row("payments", e3)["status"] == "DEAD"
        assert len(q("SELECT 1 FROM dead_letter_events WHERE event_pk=%s AND status='OPEN'", (row3["event_pk"],))) == 1

        r = c.post(f"/events/dead-letters/{ids[row2['event_pk']]}/discard", headers=hdr(admin), json={"note": "bad data"})
        assert r.status_code == 200
        assert q("SELECT status FROM dead_letter_events WHERE dlq_id=%s", (ids[row2["event_pk"]],))[0]["status"] == "DISCARDED"
        assert c.post(f"/events/dead-letters/{ids[row2['event_pk']]}/discard", headers=hdr(admin), json={"note": "x"}).status_code == 409
        assert c.get("/events", headers=hdr(admin), params={"status": "DEAD"}).status_code == 200

        # orphan recovery: a worker died mid-processing
        e4 = evt(); post_event(c, e4, "test.flaky", {"fail_times": 0})
        pk = event_row("payments", e4)["event_pk"]
        with cursor() as cur:
            cur.execute("UPDATE event_queue SET status='PROCESSING', attempts=1, locked_by='ghost', "
                        "locked_at = NOW(3) - INTERVAL 10 MINUTE WHERE event_pk=%s", (pk,))
        assert events.recover_stale(120) >= 1
        assert event_row("payments", e4)["status"] == "PENDING"
        drain(worker)
        assert event_row("payments", e4)["status"] == "COMPLETED"

        # fraud alert notifies managers, idempotently
        mgr_tok = login(c, "manager", "ManagerPass123")
        acc = open_account(c, cust, "Erin Cole")
        e5 = evt(); post_event(c, e5, "fraud.alert", {"account_number": acc, "reason": "odd pattern"}); drain(worker)
        before = len(c.get("/notifications", headers=hdr(mgr_tok)).json()["data"])
        with cursor() as cur:
            cur.execute("UPDATE event_queue SET status='PENDING', attempts=0 WHERE source='payments' AND event_id=%s", (e5,))
        drain(worker)
        assert len(c.get("/notifications", headers=hdr(mgr_tok)).json()["data"]) == before >= 1
        print("AUTOMATION CHECKS PASSED")


def test_competing_workers_never_process_an_event_twice():
    import threading
    from app.automation.worker import EventWorker
    with TestClient(app) as c:
        ids = [evt() for _ in range(24)]
        for i in ids:
            assert post_event(c, i, "test.flaky", {"fail_times": 0}).status_code == 202
        workers = [EventWorker() for _ in range(4)]
        threads = [threading.Thread(target=drain, args=(w,)) for w in workers]
        [t.start() for t in threads]; [t.join() for t in threads]
        rows = [event_row("payments", i) for i in ids]
        assert all(r["status"] == "COMPLETED" and r["attempts"] == 1 for r in rows), [(r["status"], r["attempts"]) for r in rows]
        runs = q("SELECT event_pk, COUNT(*) n FROM workflow_runs WHERE event_pk IN (%s) GROUP BY event_pk" % ",".join(str(r["event_pk"]) for r in rows))
        assert all(r["n"] == 1 for r in runs) and len(runs) == 24
        print("COMPETING WORKERS CHECK PASSED")
