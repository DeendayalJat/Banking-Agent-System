import logging

from fastapi import APIRouter, Depends

from app.agents.base_transaction_agent import transaction_view
from app.config.database import cursor, named_lock
from app.graph import workflow
from app.graph.nodes import TXN_AGENTS, deletion_agent
from app.api.deps import CurrentUser, get_current_user, require_roles
from app.models.schemas import ApprovalRequest, ClosureApprovalRequest
from app.repositories import transactions
from app.utils.exceptions import Conflict, NotFound
from app.utils.helpers import api_response

router = APIRouter(prefix="/approvals", tags=["Approvals"])
logger = logging.getLogger(__name__)


def _approve_transaction(transaction_id: str, level: str, stage: str, body: ApprovalRequest, user: CurrentUser):
    with cursor() as cur:
        txn = transactions.get(cur, transaction_id)
    if not txn:
        raise NotFound("Transaction not found", "TRANSACTION_NOT_FOUND")
    if level == "CUSTOMER" and txn["customer_id"] != user.customer_id:
        raise NotFound("Transaction not found", "TRANSACTION_NOT_FOUND")   # don't reveal other customers' txns
    agent = TXN_AGENTS[txn["transaction_type"]]

    # One resume at a time per workflow (cross-process). Validate BEFORE resuming so an invalid request
    # can never disturb (or terminate) the paused workflow.
    with named_lock(f"approval:{transaction_id}"):
        agent.validate_decision(transaction_id, user.user_id, level, body.details_hash)
        out = workflow.resume_request(transaction_id, stage, {
            "approver_id": user.user_id, "approve": body.approve, "details_hash": body.details_hash,
            "remarks": body.remarks})
    out.raise_for_error()
    with cursor() as cur:
        final = transaction_view(transactions.get(cur, transaction_id), transactions.list_approvals(cur, transaction_id))
    if out.interrupted:
        msg = "Customer confirmation recorded; awaiting bank manager approval"
    else:
        msg = out.response["message"] if out.response else "Decision recorded"
    return api_response(True, msg, final)


@router.post("/customer/{transaction_id}")
def customer_approval(transaction_id: str, body: ApprovalRequest, user: CurrentUser = Depends(require_roles("CUSTOMER"))):
    return _approve_transaction(transaction_id, "CUSTOMER", "customer_approval", body, user)


@router.post("/manager/{transaction_id}")
def manager_approval(transaction_id: str, body: ApprovalRequest, user: CurrentUser = Depends(require_roles("MANAGER"))):
    return _approve_transaction(transaction_id, "MANAGER", "manager_approval", body, user)


@router.post("/closure/{closure_id}")
def closure_approval(closure_id: str, body: ClosureApprovalRequest, user: CurrentUser = Depends(require_roles("MANAGER"))):
    """Bank manager decision on an account-closure request (DELETE /accounts/{number})."""
    with named_lock(f"approval:{closure_id}"):
        deletion_agent.validate_manager_decision(closure_id, user.user_id)
        out = workflow.resume_request(closure_id, "manager_approval", {
            "approver_id": user.user_id, "approve": body.approve, "remarks": body.remarks})
    out.raise_for_error()
    return api_response(True, out.response["message"], out.response["data"])


@router.get("/pending")
def pending(user: CurrentUser = Depends(get_current_user)):
    """CUSTOMER: own transactions awaiting their confirmation.  MANAGER: customer-approved transactions and
    closure requests awaiting a manager.  ADMIN: read-only view of everything pending."""
    with cursor() as cur:
        if user.role == "CUSTOMER":
            if not user.customer_id:
                return api_response(True, "No pending approvals", {"transactions": [], "closures": []})
            txns = transactions.list_by_status_for_customer(cur, user.customer_id, "PENDING")
            closures = []
        elif user.role == "MANAGER":
            txns = transactions.list_by_status(cur, "CUSTOMER_APPROVED")
            closures = transactions.list_pending_closures(cur)
        else:
            txns = transactions.list_by_status(cur, "PENDING") + transactions.list_by_status(cur, "CUSTOMER_APPROVED")
            closures = transactions.list_pending_closures(cur)
    view = [transaction_view(t) for t in txns]
    closures = [{k: c[k] for k in ("closure_id", "account_number", "status", "reason", "created_at")} for c in closures]
    return api_response(True, "Pending approvals", {"transactions": view, "closures": closures})
