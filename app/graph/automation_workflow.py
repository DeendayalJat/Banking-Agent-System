"""LangGraph workflow that executes an event. Routing is a fixed whitelist: event_type -> node.
Nodes let exceptions propagate on purpose: the worker classifies them (retry vs dead-letter)."""
from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph

from app.agents.automation_agent import AutomationAgent, supported_types
from app.utils.exceptions import ValidationFailed

agent = AutomationAgent()
EVENT_NODES = {"payment.received": "payment_received", "fraud.alert": "fraud_alert", "test.flaky": "test_flaky"}


class EventState(TypedDict, total=False):
    event: dict[str, Any]
    result: dict[str, Any]


def validate_event(state: EventState) -> dict:
    ev = state["event"]
    if not isinstance(ev.get("payload"), dict) or not ev.get("event_id") or not ev.get("source"):
        raise ValidationFailed("Malformed event", "MALFORMED_EVENT")
    return {}


def payment_received(state: EventState) -> dict:
    return {"result": agent.payment_received(state["event"])}


def fraud_alert(state: EventState) -> dict:
    return {"result": agent.fraud_alert(state["event"])}


def test_flaky(state: EventState) -> dict:
    return {"result": agent.test_flaky(state["event"])}


def reject_unsupported(state: EventState) -> dict:
    raise ValidationFailed(f"Unsupported event type {state['event'].get('event_type')!r}", "UNSUPPORTED_EVENT_TYPE")


def route_event(state: EventState) -> str:
    t = state["event"].get("event_type")
    return EVENT_NODES[t] if t in supported_types() and t in EVENT_NODES else "reject_unsupported"


def build():
    g = StateGraph(EventState)
    for n in ("validate_event", "payment_received", "fraud_alert", "test_flaky", "reject_unsupported"):
        g.add_node(n, globals()[n])
    g.add_edge(START, "validate_event")
    g.add_conditional_edges("validate_event", route_event, [*EVENT_NODES.values(), "reject_unsupported"])
    for n in (*EVENT_NODES.values(), "reject_unsupported"):
        g.add_edge(n, END)
    return g.compile()    # no checkpointer: the MySQL queue is the durable state


_graph = None


def run(event: dict) -> dict:
    global _graph
    if _graph is None:
        _graph = build()
    return _graph.invoke({"event": event}).get("result") or {}
