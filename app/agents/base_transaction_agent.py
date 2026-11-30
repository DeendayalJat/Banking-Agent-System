"""Shared engine for the Credit and Debit agents.

Lifecycle: PENDING -> (customer) CUSTOMER_APPROVED -> (manager) MANAGER_APPROVED -> COMPLETED
           any approval step may end in REJECTED; an execution-time failure ends in FAILED.
The balance is touched ONLY inside execute(), only when status == MANAGER_APPROVED, and only once
(compare-and-set on the status column under a row lock)."""
import hmac
import logging
from decimal import Decimal

from app.agents.common import assert_owner, require_role
from app.config.database import cursor, transaction
from app.repositories import accounts, audit, transactions, users
from app.utils.exceptions import (AccessDenied, Conflict, InsufficientFunds, NotFound, ValidationFailed)
from app.utils.helpers import compute_details_hash, parse_amount, validate_account_number, TWO_PLACES

logger = logging.getLogger(__name__)


class BaseTransactionAgent:
    txn_type: str = ""

    # ----- subclass hooks
    def apply(self, balance: Decimal, amount: Decimal) -> Decimal:  # pragma: no cover
        raise NotImplementedError

    def precheck(self, account: dict, amount: Decimal) -> None:
        """Business pre-validation (e.g. overdraft). Re-run under lock at execution time."""

    # ----- step 1: initiate
    def initiate(self, user: dict, payload: dict, transaction_id: str) -> dict:
        require_role(user, "CUSTOMER")
        number = validate_account_number(payload.get("account_number"))
        amount = parse_amount(payload.get("amount"))
        remarks = (payload.get("remarks") or "")[:255] or None

        with transaction() as cur:
            account = assert_owner(user, accounts.get_by_number(cur, number))
            if account["account_status"] != "ACTIVE":
                raise Conflict(f"Account is {account['account_status']}", "ACCOUNT_NOT_ACTIVE")
            self.precheck(account, amount)
            dh = compute_details_hash(transaction_id, number, self.txn_type, amount)
            transactions.create(cur, transaction_id, account["account_id"], self.txn_type, amount, dh,
                                user["user_id"], remarks)
            audit.log(user["user_id"], f"{self.txn_type}_INITIATED", "TRANSACTION", transaction_id,
                      {"account_number": number, "amount": str(amount)}, cur=cur)
        logger.info("%s %s initiated on %s for %s", self.txn_type, transaction_id, number, amount)
        return self.describe(transaction_id)

    # ----- steps 2 & 3: customer / manager decisions
    def _check_decision(self, cur, txn: dict | None, approver: dict | None, level: str, details_hash: str) -> None:
        """All eligibility rules for an approval. Used read-only by validate_decision() BEFORE the paused
        workflow is resumed, and again (under row lock) by record_decision()."""
        expected_status = "PENDING" if level == "CUSTOMER" else "CUSTOMER_APPROVED"
        if not approver or not approver["is_active"] or approver["role"] != level:   # role is read from the DB
            raise AccessDenied(f"Only an active {level.lower()} can perform this approval")
        if not txn or txn["transaction_type"] != self.txn_type:
            raise NotFound("Transaction not found", "TRANSACTION_NOT_FOUND")
        if txn["transaction_status"] != expected_status:
            raise Conflict(f"Transaction is {txn['transaction_status']}; expected {expected_status}",
                           "INVALID_TRANSACTION_STATE")
        if level == "CUSTOMER" and (approver["customer_id"] is None or approver["customer_id"] != txn["customer_id"]):
            raise AccessDenied("Only the account owner can confirm this transaction")
        if level == "MANAGER" and approver["user_id"] == txn["initiated_by"]:
            raise AccessDenied("The initiator cannot approve their own transaction")
        if not hmac.compare_digest(str(details_hash or ""), txn["details_hash"]):
            raise ValidationFailed("Approval does not match the exact transaction details", "DETAILS_MISMATCH")

    def validate_decision(self, transaction_id: str, approver_id: int, level: str, details_hash: str) -> None:
        with cursor() as cur:
            self._check_decision(cur, transactions.get(cur, transaction_id), users.get_by_id(approver_id, cur=cur),
                                 level, details_hash)

    def record_decision(self, transaction_id: str, approver_id: int, level: str, approve: bool,
                        details_hash: str, remarks: str | None) -> dict:
        assert level in ("CUSTOMER", "MANAGER")
        expected_status = "PENDING" if level == "CUSTOMER" else "CUSTOMER_APPROVED"
        approved_status = "CUSTOMER_APPROVED" if level == "CUSTOMER" else "MANAGER_APPROVED"
        remarks = (remarks or "")[:255] or None

        with transaction() as cur:
            approver = users.get_by_id(approver_id, cur=cur)
            txn = transactions.get(cur, transaction_id, for_update=True)
            self._check_decision(cur, txn, approver, level, details_hash)
            transactions.insert_approval(cur, transaction_id, approver_id, level,
                                         "APPROVED" if approve else "REJECTED", txn["details_hash"], remarks)
            new_status = approved_status if approve else "REJECTED"
            if not transactions.transition(cur, transaction_id, expected_status, new_status, completed=not approve):
                raise Conflict("Transaction state changed concurrently", "CONCURRENT_UPDATE")
            audit.log(approver_id, f"{level}_{'APPROVED' if approve else 'REJECTED'}", "TRANSACTION",
                      transaction_id, {"remarks": remarks}, cur=cur)
        logger.info("%s decision on %s: %s", level, transaction_id, "APPROVED" if approve else "REJECTED")
        return self.describe(transaction_id)

    # ----- step 4: execute (the ONLY place a balance changes)
    def execute(self, transaction_id: str) -> dict:
        failure: str | None = None
        failure_exc: Exception | None = None
        with transaction() as cur:
            txn = transactions.get(cur, transaction_id, for_update=True)
            if not txn or txn["transaction_type"] != self.txn_type:
                raise NotFound("Transaction not found", "TRANSACTION_NOT_FOUND")
            if txn["transaction_status"] == "COMPLETED":
                raise Conflict("Transaction has already been executed", "ALREADY_EXECUTED")
            if txn["transaction_status"] != "MANAGER_APPROVED":
                raise AccessDenied("Both approvals are required before execution", "APPROVALS_REQUIRED")

            # independent proof that BOTH approvals exist, are positive, and bind to these exact details
            levels = {a["approver_role"]: a for a in transactions.list_approvals(cur, transaction_id)}
            for lvl in ("CUSTOMER", "MANAGER"):
                a = levels.get(lvl)
                if not a or a["approval_status"] != "APPROVED" or a["details_hash"] != txn["details_hash"]:
                    raise AccessDenied(f"Missing or invalid {lvl.lower()} approval", "APPROVALS_REQUIRED")
            expected = compute_details_hash(transaction_id, txn["account_number"], txn["transaction_type"],
                                            txn["amount"])
            if expected != txn["details_hash"]:
                raise ValidationFailed("Transaction details were altered after approval", "DETAILS_MISMATCH")

            account = accounts.get_by_id(cur, txn["account_id"], for_update=True)
            amount = Decimal(txn["amount"])
            try:
                if account["account_status"] != "ACTIVE":
                    raise Conflict(f"Account is {account['account_status']}", "ACCOUNT_NOT_ACTIVE")
                self.precheck(account, amount)
            except (Conflict, InsufficientFunds) as exc:
                failure, failure_exc = str(exc), exc
                transactions.mark_failed(cur, transaction_id)
                audit.log(None, f"{self.txn_type}_FAILED", "TRANSACTION", transaction_id, {"reason": failure}, cur=cur)
            else:
                previous = Decimal(account["balance"])
                new = self.apply(previous, amount).quantize(TWO_PLACES)
                accounts.set_balance(cur, account["account_id"], new)
                if not transactions.complete(cur, transaction_id, previous, new):   # compare-and-set => exactly once
                    raise Conflict("Transaction has already been executed", "ALREADY_EXECUTED")
                audit.log(txn["initiated_by"], f"{self.txn_type}_EXECUTED", "TRANSACTION", transaction_id,
                          {"previous_balance": str(previous), "new_balance": str(new)}, cur=cur)
        if failure_exc:
            raise failure_exc   # raised AFTER commit so the FAILED status is persisted
        logger.info("%s %s executed", self.txn_type, transaction_id)
        return self.describe(transaction_id)

    # ----- step 5: verify ledger consistency
    def verify(self, transaction_id: str) -> dict:
        with cursor() as cur:
            t = transactions.get(cur, transaction_id)
            approvals = transactions.list_approvals(cur, transaction_id) if t else []
        ok = bool(t) and t["transaction_status"] == "COMPLETED" and t["completed_at"] is not None \
            and t["previous_balance"] is not None and t["new_balance"] is not None
        if ok:
            ok = self.apply(Decimal(t["previous_balance"]), Decimal(t["amount"])).quantize(TWO_PLACES) \
                == Decimal(t["new_balance"]) and {a["approver_role"] for a in approvals if
                                                 a["approval_status"] == "APPROVED"} == {"CUSTOMER", "MANAGER"}
        if not ok:
            logger.critical("Verification FAILED for transaction %s", transaction_id)
            raise ValidationFailed("Transaction verification failed", "VERIFICATION_FAILED")
        return self.describe(transaction_id)

    # ----- helpers
    def describe(self, transaction_id: str) -> dict:
        with cursor() as cur:
            t = transactions.get(cur, transaction_id)
            approvals = transactions.list_approvals(cur, transaction_id) if t else []
        if not t:
            raise NotFound("Transaction not found", "TRANSACTION_NOT_FOUND")
        return transaction_view(t, approvals)


def transaction_view(t: dict, approvals: list[dict] | None = None) -> dict:
    view = {k: t[k] for k in ("transaction_id", "account_number", "transaction_type", "amount", "previous_balance",
                              "new_balance", "transaction_status", "details_hash", "remarks", "created_at",
                              "completed_at")}
    if approvals is not None:
        view["approvals"] = [{"approver_role": a["approver_role"], "approval_status": a["approval_status"],
                              "approver_id": a["approver_id"], "remarks": a["remarks"],
                              "approved_at": a["approved_at"]} for a in approvals]
    return view
