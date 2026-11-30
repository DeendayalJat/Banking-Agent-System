"""Agent 2 - Account Deletion (soft close: status -> CLOSED, records are never physically deleted)."""
import logging
from decimal import Decimal

from app.agents.common import assert_owner, require_role
from app.config.database import transaction, cursor
from app.repositories import accounts, audit, transactions, users
from app.utils.exceptions import AccessDenied, Conflict, NotFound, ValidationFailed
from app.utils.helpers import validate_account_number

logger = logging.getLogger(__name__)


class AccountDeletionAgent:
    # ---- step 1: customer requests closure -------------------------------------------------
    def request_closure(self, user: dict, payload: dict, closure_id: str) -> dict:
        require_role(user, "CUSTOMER")
        number = validate_account_number(payload.get("account_number"))
        reason = (payload.get("reason") or "")[:255] or None

        with transaction() as cur:
            account = assert_owner(user, accounts.get_by_number(cur, number, for_update=True))  # ownership
            if account["account_status"] != "ACTIVE":
                raise Conflict("Account is not active", "ACCOUNT_NOT_ACTIVE")
            if Decimal(account["balance"]) != 0:
                raise Conflict("Account has a non-zero balance. Withdraw or transfer funds before closing.",
                               "ACCOUNT_HAS_BALANCE")
            if transactions.count_open_for_account(cur, account["account_id"]) > 0:
                raise Conflict("Account has pending transactions", "PENDING_TRANSACTIONS")
            if transactions.open_closure_for_account(cur, account["account_id"]):
                raise Conflict("A closure request is already pending for this account", "CLOSURE_ALREADY_REQUESTED")
            transactions.create_closure(cur, closure_id, account["account_id"], user["user_id"], reason)
            audit.log(user["user_id"], "CLOSURE_REQUESTED", "ACCOUNT", number, {"closure_id": closure_id}, cur=cur)
        logger.info("Closure %s requested for account %s", closure_id, number)
        return self.describe(closure_id)

    # ---- step 2: manager decision ----------------------------------------------------------
    def validate_manager_decision(self, closure_id: str, approver_id: int) -> None:
        """Read-only eligibility check run BEFORE the paused workflow is resumed."""
        with cursor() as cur:
            manager = users.get_by_id(approver_id, cur=cur)
            if not manager or not manager["is_active"] or manager["role"] != "MANAGER":
                raise AccessDenied("Only an active bank manager can decide on account closure")
            closure = transactions.get_closure(cur, closure_id)
        if not closure:
            raise NotFound("Closure request not found", "CLOSURE_NOT_FOUND")
        if closure["status"] != "PENDING":
            raise Conflict(f"Closure request is already {closure['status']}", "CLOSURE_NOT_PENDING")

    def record_manager_decision(self, closure_id: str, approver_id: int, approve: bool, remarks: str | None) -> dict:
        with transaction() as cur:
            manager = users.get_by_id(approver_id, cur=cur)
            if not manager or not manager["is_active"] or manager["role"] != "MANAGER":
                raise AccessDenied("Only an active bank manager can decide on account closure")
            closure = transactions.get_closure(cur, closure_id, for_update=True)
            if not closure:
                raise NotFound("Closure request not found", "CLOSURE_NOT_FOUND")
            if closure["status"] != "PENDING":
                raise Conflict(f"Closure request is already {closure['status']}", "CLOSURE_NOT_PENDING")
            if not transactions.decide_closure(cur, closure_id, approver_id, approve, (remarks or "")[:255] or None):
                raise Conflict("Closure request was already decided", "CLOSURE_NOT_PENDING")
            audit.log(approver_id, "CLOSURE_APPROVED" if approve else "CLOSURE_REJECTED", "ACCOUNT",
                      closure["account_number"], {"closure_id": closure_id, "remarks": remarks}, cur=cur)
        return self.describe(closure_id)

    # ---- step 3: execute (re-checks every precondition under lock) --------------------------
    def execute_closure(self, closure_id: str) -> dict:
        failure: str | None = None
        with transaction() as cur:
            closure = transactions.get_closure(cur, closure_id, for_update=True)
            if not closure:
                raise NotFound("Closure request not found", "CLOSURE_NOT_FOUND")
            if closure["status"] == "COMPLETED":
                raise Conflict("Closure already executed", "ALREADY_EXECUTED")
            if closure["status"] != "APPROVED":
                raise AccessDenied("Manager approval is required before closing an account", "APPROVAL_REQUIRED")
            account = accounts.get_by_id(cur, closure["account_id"], for_update=True)
            if Decimal(account["balance"]) != 0:
                failure = "Account balance is no longer zero"
            elif transactions.count_open_for_account(cur, account["account_id"]) > 0:
                failure = "Account now has pending transactions"
            if failure:
                transactions.set_closure_status(cur, closure_id, "APPROVED", "FAILED")
                audit.log(None, "CLOSURE_FAILED", "ACCOUNT", account["account_number"], {"reason": failure}, cur=cur)
            else:
                if not accounts.close_account(cur, account["account_id"]):
                    raise Conflict("Account is not active", "ACCOUNT_NOT_ACTIVE")
                transactions.set_closure_status(cur, closure_id, "APPROVED", "COMPLETED")
                audit.log(closure["decided_by"], "ACCOUNT_CLOSED", "ACCOUNT", account["account_number"],
                          {"closure_id": closure_id}, cur=cur)
        if failure:
            raise Conflict(failure, "CLOSURE_PRECONDITION_FAILED")
        return self.describe(closure_id)

    def verify_closure(self, closure_id: str) -> dict:
        with cursor() as cur:
            c = transactions.get_closure(cur, closure_id)
            acc = accounts.get_by_id(cur, c["account_id"]) if c else None
        if not c or c["status"] != "COMPLETED" or not acc or acc["account_status"] != "CLOSED":
            raise ValidationFailed("Account closure could not be verified", "VERIFICATION_FAILED")
        return self.describe(closure_id)

    def describe(self, closure_id: str) -> dict:
        with cursor() as cur:
            c = transactions.get_closure(cur, closure_id)
        if not c:
            raise NotFound("Closure request not found", "CLOSURE_NOT_FOUND")
        return {"closure_id": c["closure_id"], "account_number": c["account_number"], "status": c["status"],
                "reason": c["reason"], "created_at": c["created_at"], "decided_at": c["decided_at"],
                "completed_at": c["completed_at"], "decision_remarks": c["decision_remarks"]}
