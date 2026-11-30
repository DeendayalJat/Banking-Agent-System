import logging

from fastapi import APIRouter, Depends

from app.api.deps import CurrentUser, get_current_user, require_roles
from app.graph import workflow
from app.models.schemas import TransactionRequest
from app.utils.exceptions import BankingError
from app.utils.helpers import api_response

router = APIRouter(prefix="/transactions", tags=["Transactions"])
logger = logging.getLogger(__name__)


def _start(intent: str, body: TransactionRequest, user: CurrentUser) -> dict:
    out = workflow.start_request(intent, user.as_state(),
                                 {"account_number": body.account_number, "amount": str(body.amount),
                                  "remarks": body.remarks}).raise_for_error()
    if not out.interrupted:   # should be impossible: money flows always pause for approval
        raise BankingError("Transaction did not enter the approval workflow", "WORKFLOW_ERROR", 500)
    return api_response(True, f"{intent.title()} initiated. Awaiting customer confirmation "
                              f"(POST /approvals/customer/{out.thread_id}), then bank manager approval.",
                        out.state.get("result"))


@router.post("/credit", status_code=202)
def credit(body: TransactionRequest, user: CurrentUser = Depends(require_roles("CUSTOMER"))):
    return _start("CREDIT", body, user)


@router.post("/debit", status_code=202)
def debit(body: TransactionRequest, user: CurrentUser = Depends(require_roles("CUSTOMER"))):
    return _start("DEBIT", body, user)


@router.get("/{transaction_id}")
def get_transaction(transaction_id: str, user: CurrentUser = Depends(get_current_user)):
    out = workflow.start_request("ACCOUNT_INFO", user.as_state(),
                                 {"info_type": "TRANSACTION", "transaction_id": transaction_id}).raise_for_error()
    return api_response(True, "Transaction retrieved", out.response["data"])
