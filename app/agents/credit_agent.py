"""Agent 3 - Credit (Deposit)."""
from decimal import Decimal

from app.agents.base_transaction_agent import BaseTransactionAgent


class CreditAgent(BaseTransactionAgent):
    txn_type = "CREDIT"

    def apply(self, balance: Decimal, amount: Decimal) -> Decimal:
        return balance + amount
