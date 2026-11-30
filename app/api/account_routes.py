import logging

from fastapi import APIRouter, Depends, Query

from app.api.deps import CurrentUser, get_current_user, require_roles
from app.graph import workflow
from app.models.schemas import AccountCreateRequest
from app.utils.helpers import api_response

router = APIRouter(prefix="/accounts", tags=["Accounts"])
logger = logging.getLogger(__name__)


@router.post("/create", status_code=201)
def create_account(body: AccountCreateRequest, user: CurrentUser = Depends(require_roles("CUSTOMER"))):
    out = workflow.start_request("ACCOUNT_CREATION", user.as_state(), body.model_dump()).raise_for_error()
    return api_response(True, out.response["message"], out.response["data"])


@router.get("/mine")
def my_accounts(user: CurrentUser = Depends(get_current_user)):
    out = workflow.start_request("ACCOUNT_INFO", user.as_state(), {"info_type": "ACCOUNTS"}).raise_for_error()
    return api_response(True, out.response["message"], out.response["data"])


@router.get("/{account_number}")
def get_account(account_number: str, user: CurrentUser = Depends(get_current_user)):
    out = workflow.start_request("ACCOUNT_INFO", user.as_state(),
                                 {"info_type": "DETAILS", "account_number": account_number}).raise_for_error()
    return api_response(True, out.response["message"], out.response["data"])


@router.get("/{account_number}/balance")
def get_balance(account_number: str, user: CurrentUser = Depends(get_current_user)):
    out = workflow.start_request("ACCOUNT_INFO", user.as_state(),
                                 {"info_type": "BALANCE", "account_number": account_number}).raise_for_error()
    return api_response(True, out.response["message"], out.response["data"])


@router.get("/{account_number}/transactions")
def get_history(account_number: str, limit: int = Query(50, ge=1, le=100), offset: int = Query(0, ge=0),
                status: str | None = Query(None, pattern="^(PENDING|CUSTOMER_APPROVED|MANAGER_APPROVED|COMPLETED|REJECTED|FAILED)$"),
                user: CurrentUser = Depends(get_current_user)):
    out = workflow.start_request("ACCOUNT_INFO", user.as_state(),
                                 {"info_type": "TRANSACTIONS", "account_number": account_number,
                                  "limit": limit, "offset": offset, "status": status}).raise_for_error()
    return api_response(True, out.response["message"], out.response["data"])


@router.delete("/{account_number}", status_code=202)
def request_account_closure(account_number: str, reason: str | None = Query(None, max_length=255),
                            user: CurrentUser = Depends(require_roles("CUSTOMER"))):
    """Starts the closure workflow. The account is only marked CLOSED after a bank manager approves
    (POST /approvals/closure/{closure_id}). Financial records are never physically deleted."""
    out = workflow.start_request("ACCOUNT_DELETION", user.as_state(),
                                 {"account_number": account_number, "reason": reason}).raise_for_error()
    return api_response(True, "Closure request submitted; awaiting bank manager approval", out.state.get("result"))
