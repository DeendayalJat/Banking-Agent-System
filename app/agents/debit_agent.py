"""Agent 4 - Debit (Withdrawal). Overdrafts are impossible: checked at initiation AND again under row lock."""
from decimal import Decimal

from app.agents.base_transaction_agent import BaseTransactionAgent
from app.utils.exceptions import InsufficientFunds


class DebitAgent(BaseTransactionAgent):
    txn_type = "DEBIT"

    def apply(self, balance: Decimal, amount: Decimal) -> Decimal:
        return balance - amount

    def precheck(self, account: dict, amount: Decimal) -> None:
        if Decimal(account["balance"]) < amount:
            raise InsufficientFunds("Insufficient balance for this withdrawal")
