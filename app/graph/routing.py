"""Predefined routing + permission rules. The LLM never chooses nodes or tools; it can only emit a label that is
checked against this whitelist, and every route is additionally gated by role permissions."""
from app.graph.state import BankingState

INTENTS = ("ACCOUNT_CREATION", "ACCOUNT_DELETION", "CREDIT", "DEBIT", "ACCOUNT_INFO")

# intent -> roles allowed to run it
INTENT_PERMISSIONS: dict[str, tuple[str, ...]] = {
    "ACCOUNT_CREATION": ("CUSTOMER",),
    "ACCOUNT_DELETION": ("CUSTOMER",),
    "CREDIT": ("CUSTOMER",),
    "DEBIT": ("CUSTOMER",),
    "ACCOUNT_INFO": ("CUSTOMER", "MANAGER", "ADMIN"),
}

# intent -> entry node
INTENT_NODE = {
    "ACCOUNT_CREATION": "account_creation",
    "ACCOUNT_DELETION": "account_deletion",
    "CREDIT": "credit_processing",
    "DEBIT": "debit_processing",
    "ACCOUNT_INFO": "account_info",
}

MONEY_INTENTS = ("CREDIT", "DEBIT")


def route_after_validation(state: BankingState) -> str:
    return "failure_handling" if state.get("error") else "intent_classification"


def route_by_intent(state: BankingState) -> str:
    if state.get("error"):
        return "failure_handling"
    return INTENT_NODE.get(state.get("intent") or "", "failure_handling")   # unknown -> clarification


def route_after_agent(state: BankingState) -> str:
    """After an agent has run: where does the request go next?"""
    if state.get("error"):
        return "failure_handling"
    intent = state.get("intent")
    if intent in MONEY_INTENTS:
        return "customer_approval"          # step 4: customer confirmation
    if intent == "ACCOUNT_DELETION":
        return "manager_approval"           # closure only needs the manager
    return "success_response"               # creation / info


def route_after_customer(state: BankingState) -> str:
    if state.get("error") or state.get("outcome") == "REJECTED":
        return "failure_handling"
    return "manager_approval" if (state.get("customer_decision") or {}).get("approved") else "failure_handling"


def route_after_manager(state: BankingState) -> str:
    if state.get("error") or state.get("outcome") == "REJECTED":
        return "failure_handling"
    return "db_execution" if (state.get("manager_decision") or {}).get("approved") else "failure_handling"


def route_after_execution(state: BankingState) -> str:
    return "failure_handling" if state.get("error") else "transaction_verification"


def route_after_verification(state: BankingState) -> str:
    return "failure_handling" if state.get("error") else "success_response"
