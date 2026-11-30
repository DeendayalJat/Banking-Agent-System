"""End-to-end test against a REAL MySQL/MariaDB (see README). Run:  python -m pytest tests -q   or   python tests/test_e2e.py"""
import os
import uuid

os.environ.setdefault("MYSQL_DATABASE", "banking_test_" + uuid.uuid4().hex[:6])
os.environ.setdefault("BOOTSTRAP_ADMIN_USERNAME", "admin")
os.environ.setdefault("BOOTSTRAP_ADMIN_PASSWORD", "AdminPass123")
os.environ.setdefault("BOOTSTRAP_MANAGER_USERNAME", "manager")
os.environ.setdefault("BOOTSTRAP_MANAGER_PASSWORD", "ManagerPass123")

from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402


def hdr(tok):
    return {"Authorization": f"Bearer {tok}"}


def login(c, u, p):
    r = c.post("/auth/login", json={"username": u, "password": p})
    assert r.status_code == 200, r.text
    return r.json()["data"]["access_token"]


def register_customer(c, name):
    r = c.post("/auth/register", json={"username": name, "password": "Passw0rdX1"})
    assert r.status_code == 201, r.text
    return login(c, name, "Passw0rdX1")


def open_account(c, tok, name, atype="SAVINGS"):
    r = c.post("/accounts/create", headers=hdr(tok), json={
        "full_name": name, "email": f"{name.lower().replace(' ', '.')}@example.com",
        "phone": "+9198" + str(uuid.uuid4().int)[:8], "account_type": atype})
    assert r.status_code == 201, r.text
    return r.json()["data"]["account_number"]


def test_full_flow():
    with TestClient(app) as c:
        assert c.get("/health").status_code == 200
        admin, mgr = login(c, "admin", "AdminPass123"), login(c, "manager", "ManagerPass123")

        # --- auth rules
        assert c.post("/auth/register", json={"username": "evil", "password": "Passw0rdX1", "role": "ADMIN"}).status_code == 403
        assert c.post("/auth/login", json={"username": "admin", "password": "wrong"}).status_code == 401
        assert c.get("/accounts/123456789012/balance").status_code == 401
        r = c.post("/auth/register", headers=hdr(admin), json={"username": "mgr2", "password": "Passw0rdX1", "role": "MANAGER"})
        assert r.status_code == 201

        alice, bob = register_customer(c, "alice"), register_customer(c, "bob")
        acc = open_account(c, alice, "Alice Smith")
        bob_acc = open_account(c, bob, "Bob Jones")
        assert len(acc) == 12
        # duplicate account / duplicate customer
        r = c.post("/accounts/create", headers=hdr(alice), json={"full_name": "Alice Smith", "email": "x@example.com", "phone": "+919800000001", "account_type": "SAVINGS"})
        assert r.status_code == 409 and r.json()["error"]["code"] == "ACCOUNT_EXISTS", r.text
        # validation
        r = c.post("/accounts/create", headers=hdr(bob), json={"full_name": "B", "email": "nope", "phone": "1", "account_type": "GOLD"})
        assert r.status_code == 422 and r.json()["success"] is False

        # --- CREDIT: dual approval
        r = c.post("/transactions/credit", headers=hdr(alice), json={"account_number": acc, "amount": "500.00"})
        assert r.status_code == 202, r.text
        t = r.json()["data"]; tid, dh = t["transaction_id"], t["details_hash"]
        assert t["transaction_status"] == "PENDING" and t["previous_balance"] is None
        bal = lambda: c.get(f"/accounts/{acc}/balance", headers=hdr(alice)).json()["data"]["balance"]
        assert bal() == "0.00"                                   # nothing moved yet

        # manager cannot approve before customer; customer cannot use manager endpoint; bob cannot approve alice's
        assert c.post(f"/approvals/manager/{tid}", headers=hdr(mgr), json={"approve": True, "details_hash": dh}).status_code == 409
        assert c.post(f"/approvals/manager/{tid}", headers=hdr(alice), json={"approve": True, "details_hash": dh}).status_code == 403
        assert c.post(f"/approvals/customer/{tid}", headers=hdr(bob), json={"approve": True, "details_hash": dh}).status_code == 404
        # wrong details hash is refused and does NOT kill the workflow
        r = c.post(f"/approvals/customer/{tid}", headers=hdr(alice), json={"approve": True, "details_hash": "0" * 64})
        assert r.status_code == 422 and r.json()["error"]["code"] == "DETAILS_MISMATCH"
        # pending list
        assert any(x["transaction_id"] == tid for x in c.get("/approvals/pending", headers=hdr(alice)).json()["data"]["transactions"])

        r = c.post(f"/approvals/customer/{tid}", headers=hdr(alice), json={"approve": True, "details_hash": dh})
        assert r.status_code == 200 and r.json()["data"]["transaction_status"] == "CUSTOMER_APPROVED", r.text
        assert bal() == "0.00"                                   # still nothing moved (manager pending)
        # replay of customer approval is refused
        assert c.post(f"/approvals/customer/{tid}", headers=hdr(alice), json={"approve": True, "details_hash": dh}).status_code == 409
        assert any(x["transaction_id"] == tid for x in c.get("/approvals/pending", headers=hdr(mgr)).json()["data"]["transactions"])

        r = c.post(f"/approvals/manager/{tid}", headers=hdr(mgr), json={"approve": True, "details_hash": dh, "remarks": "ok"})
        assert r.status_code == 200, r.text
        d = r.json()["data"]
        assert d["transaction_status"] == "COMPLETED" and d["previous_balance"] == "0.00" and d["new_balance"] == "500.00"
        assert [a["approver_role"] for a in d["approvals"]] == ["CUSTOMER", "MANAGER"] and all(a["approved_at"] for a in d["approvals"])
        assert bal() == "500.00"
        # never twice
        assert c.post(f"/approvals/manager/{tid}", headers=hdr(mgr), json={"approve": True, "details_hash": dh}).status_code == 409
        assert bal() == "500.00"

        # --- DEBIT: overdraft prevented, manager rejection stops execution
        r = c.post("/transactions/debit", headers=hdr(alice), json={"account_number": acc, "amount": "500.01"})
        assert r.status_code == 422 and r.json()["error"]["code"] == "INSUFFICIENT_FUNDS", r.text
        r = c.post("/transactions/debit", headers=hdr(alice), json={"account_number": acc, "amount": "200.50"})
        assert r.status_code == 202; t2 = r.json()["data"]; tid2, dh2 = t2["transaction_id"], t2["details_hash"]
        c.post(f"/approvals/customer/{tid2}", headers=hdr(alice), json={"approve": True, "details_hash": dh2})
        r = c.post(f"/approvals/manager/{tid2}", headers=hdr(mgr), json={"approve": False, "details_hash": dh2, "remarks": "suspicious"})
        assert r.status_code == 200 and r.json()["data"]["transaction_status"] == "REJECTED", r.text
        assert bal() == "500.00"

        # --- customer rejection
        r = c.post("/transactions/debit", headers=hdr(alice), json={"account_number": acc, "amount": "10"})
        tid3, dh3 = r.json()["data"]["transaction_id"], r.json()["data"]["details_hash"]
        r = c.post(f"/approvals/customer/{tid3}", headers=hdr(alice), json={"approve": False, "details_hash": dh3})
        assert r.json()["data"]["transaction_status"] == "REJECTED"
        assert c.post(f"/approvals/manager/{tid3}", headers=hdr(mgr), json={"approve": True, "details_hash": dh3}).status_code == 409

        # --- successful debit
        r = c.post("/transactions/debit", headers=hdr(alice), json={"account_number": acc, "amount": "200.50"})
        tid4, dh4 = r.json()["data"]["transaction_id"], r.json()["data"]["details_hash"]
        c.post(f"/approvals/customer/{tid4}", headers=hdr(alice), json={"approve": True, "details_hash": dh4})
        r = c.post(f"/approvals/manager/{tid4}", headers=hdr(mgr), json={"approve": True, "details_hash": dh4})
        assert r.json()["data"]["new_balance"] == "299.50" and bal() == "299.50", r.text

        # --- input validation
        for bad in ("0", "-5", "abc", "1.234", "99999999999"):
            assert c.post("/transactions/credit", headers=hdr(alice), json={"account_number": acc, "amount": bad}).status_code in (422,), bad

        # --- information agent: ownership & privacy
        assert c.get(f"/accounts/{acc}", headers=hdr(bob)).status_code == 404
        assert c.get(f"/accounts/{acc}/balance", headers=hdr(bob)).status_code == 404
        assert c.get(f"/accounts/{acc}/transactions", headers=hdr(bob)).status_code == 404
        assert c.get(f"/transactions/{tid}", headers=hdr(bob)).status_code == 404
        assert c.get(f"/accounts/{acc}", headers=hdr(alice)).json()["data"]["customer"]["email"]
        hist = c.get(f"/accounts/{acc}/transactions", headers=hdr(alice)).json()["data"]["transactions"]
        assert len(hist) == 4
        assert c.get(f"/transactions/{tid}", headers=hdr(mgr)).status_code == 200
        assert c.post("/transactions/debit", headers=hdr(bob), json={"account_number": acc, "amount": "1"}).status_code == 404
        assert c.post("/transactions/credit", headers=hdr(mgr), json={"account_number": acc, "amount": "1"}).status_code == 403

        # --- account closure
        r = c.delete(f"/accounts/{acc}", headers=hdr(alice))
        assert r.status_code == 409 and r.json()["error"]["code"] == "ACCOUNT_HAS_BALANCE"
        r = c.delete(f"/accounts/{bob_acc}", headers=hdr(bob), params={"reason": "moving abroad"})
        assert r.status_code == 202, r.text
        cid = r.json()["data"]["closure_id"]
        assert c.post(f"/approvals/closure/{cid}", headers=hdr(bob), json={"approve": True}).status_code == 403
        assert any(x["closure_id"] == cid for x in c.get("/approvals/pending", headers=hdr(mgr)).json()["data"]["closures"])
        r = c.post(f"/approvals/closure/{cid}", headers=hdr(mgr), json={"approve": True, "remarks": "verified"})
        assert r.status_code == 200 and r.json()["data"]["status"] == "COMPLETED", r.text
        assert c.get(f"/accounts/{bob_acc}", headers=hdr(bob)).json()["data"]["account_status"] == "CLOSED"
        r = c.post("/transactions/credit", headers=hdr(bob), json={"account_number": bob_acc, "amount": "5"})
        assert r.status_code == 409 and r.json()["error"]["code"] == "ACCOUNT_NOT_ACTIVE"
        assert c.post(f"/approvals/closure/{cid}", headers=hdr(mgr), json={"approve": True}).status_code == 409

        # --- frontend support
        mine = c.get("/accounts/mine", headers=hdr(alice)).json()["data"]["accounts"]
        assert [a["account_number"] for a in mine] == [acc]                      # only my own accounts
        assert c.get("/accounts/mine", headers=hdr(mgr)).json()["data"]["accounts"] == []
        assert c.get("/ui/").status_code == 200 and c.get("/ui/app.js").status_code == 200

        # --- admin logs
        assert c.get("/logs", headers=hdr(alice)).status_code == 403
        logs = c.get("/logs", headers=hdr(admin), params={"limit": 200}).json()["data"]
        actions = {l["action"] for l in logs}
        assert {"CREDIT_INITIATED", "CUSTOMER_APPROVED", "MANAGER_APPROVED", "CREDIT_EXECUTED", "ACCOUNT_CLOSED",
                "UNAUTHORISED_ACCESS_ATTEMPT"} <= actions, actions
        assert c.get("/logs", headers=hdr(admin), params={"source": "app"}).status_code == 200

        # --- intent classification without an API key degrades gracefully
        r = c.post("/agent/classify", headers=hdr(alice), json={"message": "I want to deposit money"})
        assert r.status_code == 200 and r.json()["data"]["intent"] in ("UNKNOWN", "CREDIT")
        print("ALL E2E CHECKS PASSED")


if __name__ == "__main__":
    test_full_flow()


def test_restart_durability_and_concurrency():
    """A paused workflow must survive an API restart (MySQL checkpoints) and a racing double-approval must
    execute exactly once."""
    import threading
    from tests.test_e2e import hdr, login, register_customer, open_account  # noqa: F401  (same module)
    uname = "carol" + uuid.uuid4().hex[:4]
    with TestClient(app) as c:
        mgr = login(c, "manager", "ManagerPass123")
        tok = register_customer(c, uname)
        acc = open_account(c, tok, "Carol Dane")
        r = c.post("/transactions/credit", headers=hdr(tok), json={"account_number": acc, "amount": "1000"})
        tid, dh = r.json()["data"]["transaction_id"], r.json()["data"]["details_hash"]
        assert c.post(f"/approvals/customer/{tid}", headers=hdr(tok), json={"approve": True, "details_hash": dh}).status_code == 200

    # ---- "server restart": brand-new lifespan, brand-new graph object, same MySQL
    with TestClient(app) as c:
        mgr = login(c, "manager", "ManagerPass123")
        results = []

        def approve():
            r = c.post(f"/approvals/manager/{tid}", headers=hdr(mgr), json={"approve": True, "details_hash": dh})
            results.append(r.status_code)

        threads = [threading.Thread(target=approve) for _ in range(5)]
        [t.start() for t in threads]; [t.join() for t in threads]
        assert sorted(results) == [200, 409, 409, 409, 409], results       # exactly one execution
        tok = login(c, uname, "Passw0rdX1")
        assert c.get(f"/accounts/{acc}/balance", headers=hdr(tok)).json()["data"]["balance"] == "1000.00"
        print("RESTART + CONCURRENCY CHECKS PASSED")


if __name__ == "__main__":
    test_restart_durability_and_concurrency()
