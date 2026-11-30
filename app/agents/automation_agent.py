"""Event Automation Agent: deterministic handlers for whitelisted event types.

SAFETY: automation never moves money. `payment.received` only *initiates* a CREDIT through the normal LangGraph
workflow, which still pauses for customer confirmation AND bank-manager approval.

IDEMPOTENCY: every side effect is keyed to the event, so a retry or replay can never duplicate it:
  * transaction id  = SHA-256(source:event_id)  -> a second attempt finds the existing transaction and skips
  * notifications   = UNIQUE(user_id, dedupe_key) with INSERT IGNORE"""
import hashlib
import logging

from app.config.database import cursor, transaction
from app.config.settings import get_settings
from app.graph import workflow
from app.repositories import accounts, audit, events, transactions
from app.utils.exceptions import BankingError, Conflict, NotFound, ValidationFailed
from app.utils.helpers import parse_amount, validate_account_number

logger = logging.getLogger(__name__)


def supported_types() -> tuple[str, ...]:
    base = ("payment.received", "fraud.alert")
    return base if get_settings().environment.lower() == "production" else base + ("test.flaky",)


def event_key(event: dict) -> str:
    return f"{event['source']}:{event['event_id']}"[:100]


def deterministic_txn_id(event: dict) -> str:
    return "TXN-" + hashlib.sha256(event_key(event).encode()).hexdigest()[:24].upper()


class AutomationAgent:
    # ---- payment.received: {"account_number","amount","reference"} -------------------------------------------
    def payment_received(self, event: dict) -> dict:
        data = event["payload"]
        number = validate_account_number(data.get("account_number"))
        amount = parse_amount(data.get("amount"))
        ref = str(data.get("reference", "")).strip()[:100]
        if not ref:
            raise ValidationFailed("reference is required", "INVALID_REFERENCE")

        with cursor() as cur:
            account = accounts.get_by_number(cur, number)
            if not account:
                raise NotFound("Account not found", "ACCOUNT_NOT_FOUND")
            if account["account_status"] != "ACTIVE":
                raise Conflict(f"Account is {account['account_status']}", "ACCOUNT_NOT_ACTIVE")
            cur.execute("SELECT user_id, username, role, customer_id FROM users "
                        "WHERE customer_id = %s AND role = 'CUSTOMER' AND is_active = 1", (account["customer_id"],))
            owner = cur.fetchone()
        if not owner:
            raise NotFound("No active login exists for this account's owner", "OWNER_NOT_FOUND")

        tid = deterministic_txn_id(event)
        with cursor() as cur:
            existing = transactions.get(cur, tid)
        if existing:   # retry/replay after a previous attempt already did the work
            if existing["transaction_status"] == "PENDING" and workflow.waiting_stage(tid) is None:
                raise BankingError("Transaction exists but its approval workflow is missing; manual review required",
                                   "INCONSISTENT_STATE", 409)
            created = False
        else:
            out = workflow.start_request("CREDIT", {**owner, "role": "CUSTOMER"},
                                         {"account_number": number, "amount": str(amount),
                                          "remarks": f"External payment {ref}"}, transaction_id=tid)
            out.raise_for_error()
            if not out.interrupted:
                raise BankingError("Credit did not enter the approval workflow", "WORKFLOW_ERROR", 500)
            created = True
            audit.log(None, "AUTOMATION_CREDIT_INITIATED", "TRANSACTION", tid,
                      {"event": event_key(event), "amount": str(amount)})

        with transaction() as cur:
            events.notify(cur, owner["user_id"], "Incoming payment awaiting your confirmation",
                          f"A payment of {amount} (ref {ref}) needs your confirmation, then bank manager approval. "
                          f"Transaction {tid}.", event_key(event))
        return {"transaction_id": tid, "created": created, "status": "PENDING_APPROVALS"}

    # ---- fraud.alert: {"account_number","reason"} ------------------------------------------------------------
    def fraud_alert(self, event: dict) -> dict:
        data = event["payload"]
        number = validate_account_number(data.get("account_number"))
        reason = str(data.get("reason", "")).strip()[:200]
        if not reason:
            raise ValidationFailed("reason is required", "INVALID_REASON")
        with transaction() as cur:
            if not accounts.get_by_number(cur, number):
                raise NotFound("Account not found", "ACCOUNT_NOT_FOUND")
            cur.execute("SELECT user_id FROM users WHERE role = 'MANAGER' AND is_active = 1")
            n = sum(events.notify(cur, m["user_id"], "Fraud alert", f"Account ending {number[-4:]}: {reason}",
                                  event_key(event)) for m in cur.fetchall())
            if not audit_exists(cur, event):
                audit.log(None, "AUTOMATION_FRAUD_ALERT", "ACCOUNT", number, {"event": event_key(event)}, cur=cur)
        return {"managers_notified": n}

    # ---- test.flaky (non-production only): exercises retry + dead-letter paths ---------------------------------
    def test_flaky(self, event: dict) -> dict:
        data = event["payload"]
        if data.get("permanent"):
            raise ValidationFailed("simulated permanent failure", "SIMULATED_PERMANENT")
        if event["attempts"] <= int(data.get("fail_times", 0)):
            raise RuntimeError(f"simulated transient failure (attempt {event['attempts']})")
        return {"ok": True, "attempts_needed": event["attempts"]}


def audit_exists(cur, event: dict) -> bool:
    cur.execute("SELECT 1 FROM audit_logs WHERE action = 'AUTOMATION_FRAUD_ALERT' AND "
                "JSON_UNQUOTE(JSON_EXTRACT(details, '$.event')) = %s LIMIT 1", (event_key(event),))
    return cur.fetchone() is not None
