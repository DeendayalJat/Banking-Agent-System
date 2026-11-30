"""Graph state. Kept JSON/msgpack-serialisable (money as strings, no Decimal/datetime) so it checkpoints cleanly."""
from typing import Any, Literal, TypedDict

Intent = Literal["ACCOUNT_CREATION", "ACCOUNT_DELETION", "CREDIT", "DEBIT", "ACCOUNT_INFO", "UNKNOWN"]


class BankingState(TypedDict, total=False):
    request_id: str
    message: str | None            # optional free text -> LLM intent classification
    intent: str | None
    user: dict[str, Any]           # {user_id, username, role, customer_id} from the authenticated JWT user
    payload: dict[str, Any]        # structured, already schema-validated request data
    transaction_id: str | None     # also the LangGraph thread_id for CREDIT / DEBIT
    closure_id: str | None         # also the thread_id for ACCOUNT_DELETION
    status: str | None
    customer_decision: dict | None
    manager_decision: dict | None
    result: dict | None            # business payload for the caller
    outcome: str | None            # SUCCESS | REJECTED | FAILED
    error: dict | None             # {code, message, http_status}
    response: dict | None          # final, structured response built by success/failure nodes
