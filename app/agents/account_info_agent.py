"""Agent 5 - Account Information (read-only, ownership-verified, every access audited)."""
import logging

from app.agents.base_transaction_agent import transaction_view
from app.agents.common import STAFF_ROLES, assert_owner
from app.config.database import cursor
from app.repositories import accounts, audit, transactions
from app.utils.exceptions import NotFound, ValidationFailed
from app.utils.helpers import validate_account_number

logger = logging.getLogger(__name__)
INFO_TYPES = ("DETAILS", "BALANCE", "TRANSACTIONS", "TRANSACTION", "ACCOUNTS")


class AccountInfoAgent:
    def _authorise(self, cur, user: dict, account: dict | None) -> dict:
        if user.get("role") in STAFF_ROLES:       # staff are authorised roles; every access is audited below
            if not account:
                raise NotFound("Account not found", "ACCOUNT_NOT_FOUND")
            return account
        try:
            return assert_owner(user, account)
        except NotFound:
            audit.log(user.get("user_id"), "UNAUTHORISED_ACCESS_ATTEMPT", "ACCOUNT",
                      account["account_number"] if account else None, None, cur=cur)
            raise

    def run(self, user: dict, payload: dict) -> dict:
        info_type = str(payload.get("info_type", "DETAILS")).upper()
        if info_type not in INFO_TYPES:
            raise ValidationFailed(f"info_type must be one of {INFO_TYPES}", "INVALID_INFO_TYPE")

        with cursor() as cur:
            if info_type == "ACCOUNTS":   # the caller's own accounts only (scoped by customer_id from the DB user)
                if user.get("role") != "CUSTOMER" or not user.get("customer_id"):
                    return {"accounts": []}
                cur.execute("SELECT account_number, account_type, account_status, balance FROM accounts "
                            "WHERE customer_id = %s ORDER BY account_id", (user["customer_id"],))
                return {"accounts": cur.fetchall()}
            if info_type == "TRANSACTION":
                txn = transactions.get(cur, str(payload.get("transaction_id", "")))
                account = self._authorise(cur, user, accounts.get_by_id(cur, txn["account_id"]) if txn else None)
                if not txn:
                    raise NotFound("Transaction not found", "TRANSACTION_NOT_FOUND")
                audit.log(user["user_id"], "TRANSACTION_VIEWED", "TRANSACTION", txn["transaction_id"], None, cur=cur)
                return transaction_view(txn, transactions.list_approvals(cur, txn["transaction_id"]))

            number = validate_account_number(payload.get("account_number"))
            account = self._authorise(cur, user, accounts.get_by_number(cur, number))
            audit.log(user["user_id"], f"ACCOUNT_{info_type}_VIEWED", "ACCOUNT", number, None, cur=cur)

            if info_type == "BALANCE":
                return {"account_number": number, "balance": account["balance"],
                        "account_status": account["account_status"]}
            if info_type == "TRANSACTIONS":
                limit = min(max(int(payload.get("limit", 50)), 1), 100)
                offset = max(int(payload.get("offset", 0)), 0)
                status = payload.get("status")
                rows = transactions.list_for_account(cur, account["account_id"], limit, offset, status)
                return {"account_number": number, "limit": limit, "offset": offset, "transactions": rows}
            customer = accounts.get_customer(cur, account["customer_id"])
            return {"account_number": number, "account_type": account["account_type"],
                    "account_status": account["account_status"], "balance": account["balance"],
                    "created_at": account["created_at"],
                    "customer": {"full_name": customer["full_name"], "email": customer["email"],
                                 "phone": customer["phone"]}}
