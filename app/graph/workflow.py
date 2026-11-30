"""Builds the LangGraph state machine and exposes start / resume helpers."""
import logging
from dataclasses import dataclass, field
from typing import Any

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command

from app.graph import nodes, routing
from app.graph.state import BankingState
from app.utils.exceptions import BankingError, Conflict
from app.utils.helpers import new_closure_id, new_request_id, new_transaction_id

logger = logging.getLogger(__name__)
_graph = None


def build_graph(checkpointer: BaseCheckpointSaver):
    g = StateGraph(BankingState)
    for name in ("input_validation", "intent_classification", "account_creation", "account_deletion",
                 "credit_processing", "debit_processing", "account_info", "customer_approval", "manager_approval",
                 "db_execution", "transaction_verification", "success_response", "failure_handling"):
        g.add_node(name, getattr(nodes, name))

    g.add_edge(START, "input_validation")
    g.add_conditional_edges("input_validation", routing.route_after_validation,
                            ["intent_classification", "failure_handling"])
    g.add_conditional_edges("intent_classification", routing.route_by_intent,
                            [*routing.INTENT_NODE.values(), "failure_handling"])
    after_agent_targets = ["customer_approval", "manager_approval", "success_response", "failure_handling"]
    for agent_node in ("account_creation", "account_deletion", "credit_processing", "debit_processing",
                       "account_info"):
        g.add_conditional_edges(agent_node, routing.route_after_agent, after_agent_targets)
    g.add_conditional_edges("customer_approval", routing.route_after_customer,
                            ["manager_approval", "failure_handling"])
    g.add_conditional_edges("manager_approval", routing.route_after_manager, ["db_execution", "failure_handling"])
    g.add_conditional_edges("db_execution", routing.route_after_execution,
                            ["transaction_verification", "failure_handling"])
    g.add_conditional_edges("transaction_verification", routing.route_after_verification,
                            ["success_response", "failure_handling"])
    g.add_edge("success_response", END)
    g.add_edge("failure_handling", END)
    return g.compile(checkpointer=checkpointer)


def init_graph(checkpointer: BaseCheckpointSaver):
    global _graph
    _graph = build_graph(checkpointer)
    return _graph


def get_graph():
    if _graph is None:
        raise RuntimeError("Workflow graph not initialised")
    return _graph


@dataclass
class Outcome:
    thread_id: str
    interrupted: bool
    state: dict[str, Any] = field(default_factory=dict)

    @property
    def response(self) -> dict | None:
        return self.state.get("response")

    def raise_for_error(self) -> "Outcome":
        err = self.state.get("error")
        if err:
            raise BankingError(err["message"], err["code"], err.get("http_status", 400))
        return self


def _wrap(out: dict, thread_id: str) -> Outcome:
    interrupted = bool(out.get("__interrupt__"))
    return Outcome(thread_id, interrupted, {k: v for k, v in out.items() if k != "__interrupt__"})


def start_request(intent: str | None, user: dict, payload: dict | None = None, message: str | None = None,
                  transaction_id: str | None = None) -> Outcome:
    """Run a new request. For CREDIT/DEBIT/ACCOUNT_DELETION the thread id equals the transaction/closure id,
    so approvers can later resume the exact paused workflow."""
    intent = intent.upper() if intent else None
    request_id = new_request_id()
    init: dict[str, Any] = {"request_id": request_id, "intent": intent, "message": message, "user": user,
                            "payload": payload or {}}
    thread_id = request_id
    if intent in ("CREDIT", "DEBIT"):
        thread_id = init["transaction_id"] = transaction_id or new_transaction_id()   # caller may pin the id (idempotent automation)
    elif intent == "ACCOUNT_DELETION":
        thread_id = init["closure_id"] = new_closure_id()
    out = get_graph().invoke(init, config={"configurable": {"thread_id": thread_id}})
    return _wrap(out, thread_id)


def waiting_stage(thread_id: str) -> str | None:
    """Which node is this workflow paused at (customer_approval / manager_approval) - or None."""
    snap = get_graph().get_state({"configurable": {"thread_id": thread_id}})
    return snap.next[0] if snap and snap.next else None


def resume_request(thread_id: str, expected_stage: str, decision: dict) -> Outcome:
    if waiting_stage(thread_id) != expected_stage:
        raise Conflict("This request is not currently awaiting that approval", "NOT_AWAITING_APPROVAL")
    out = get_graph().invoke(Command(resume=decision), config={"configurable": {"thread_id": thread_id}})
    return _wrap(out, thread_id)
