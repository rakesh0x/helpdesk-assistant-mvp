"""LangGraph workflow (SPEC §2.2).

START -> classify_intent -> (Send fan-out) search_policy_docs / lookup_policy_value
      -> generate_answer -> [END | offer_ticket (interrupt) -> create_or_update_ticket]
single-intent routes: direct_reply, refuse, ask_clarification, block_request (guardrails, §9).
"""
from __future__ import annotations

import json
import logging
import operator
import time
from dataclasses import asdict
from typing import Annotated, Any, TypedDict

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, Send, interrupt

import answer as answer_mod
import answer_cache
import classifier
import guardrails
import pii
import retrieval
import tickets
from config import get_settings
from policy_values import get_policy_value, list_policy_keys

log = logging.getLogger("helpdesk.graph")

RESET = "__reset__"
BLOCKED = "blocked"
BLOCKED_PLACEHOLDER = "[message blocked by guardrails]"

DIRECT_REPLY = (
    "Hi! I can answer questions about company IT and HR policies, such as VPN setup, laptop "
    "requests, allowances and notice periods. What do you need help with?"
)
REFUSAL = (
    "Sorry, I can only help with IT and HR policy questions. For anything else, please reach out "
    "to the relevant team."
)


# --------------------------------------------------------------------------- state (§2.2.2)

class SourceItem(TypedDict):
    source_id: str
    text: str
    citation: dict


class BranchResult(TypedDict):
    intent: str
    status: str               # found | not_found
    items: list[SourceItem]
    fell_back: bool
    top_scores: list[float]


def merge_or_reset(left: list | None, right: list | str | None) -> list:
    """Parallel branches append; RESET clears results from the previous turn (§2.2.2)."""
    if right == RESET:
        return []
    return (left or []) + (right or [])


class HelpdeskState(TypedDict, total=False):
    user_id: str
    query: str
    messages: Annotated[list[dict], operator.add]
    intents: list[str]
    value_lookups: list[dict]
    clarification_question: str | None
    branch_results: Annotated[list[BranchResult], merge_or_reset]
    answer: str
    citations: list[dict]
    unanswered_parts: list[str]
    clarification_count: int
    ticket_id: int | None
    ticket_decision: str | None
    reply: str
    outcome: str
    guard: dict               # {"risk", "regex_risk", "classifier_risk", "matches"} for logging only
    cache_hit: bool           # this turn was answered from answer_cache, with no LLM call


# --------------------------------------------------------------------------- helpers

def _doc_items(result: retrieval.RetrievalResult) -> list[SourceItem]:
    return [
        {"source_id": c.source_id, "text": c.content, "citation": {**c.citation(), "score": round(c.rerank_score or 0, 4)}}
        for c in result.chunks
    ]


def _assistant(text: str) -> list[dict]:
    return [{"role": "assistant", "content": text}]


# --------------------------------------------------------------------------- nodes (§2.2.3)

def _turn_reset() -> dict[str, Any]:
    return {
        "branch_results": RESET,
        "answer": "",
        "citations": [],
        "unanswered_parts": [],
        "ticket_decision": None,
        "reply": "",
        "outcome": "",
        "value_lookups": [],
        "clarification_question": None,
        "cache_hit": False,
    }


def _blocked(guard: dict) -> dict:
    # The attack text is not stored in history, so it never reaches a later prompt.
    return {**_turn_reset(), "intents": [BLOCKED], "guard": guard,
            "messages": [{"role": "user", "content": BLOCKED_PLACEHOLDER}]}


def classify_intent(state: HelpdeskState) -> dict:
    query = state["query"]
    # Layer 1 (§9): deterministic patterns. A malicious match never reaches the LLM.
    detection = guardrails.detect_injection(query)
    guard = {"risk": detection.risk, "regex_risk": detection.risk, "classifier_risk": None,
             "matches": detection.matches}
    if detection.risk == guardrails.MALICIOUS:
        return _blocked(guard)

    # A question already answered in full: reuse that answer, skipping every LLM call.
    cached = answer_cache.get(query)
    if cached is not None:
        return {
            **_turn_reset(),
            **cached,
            "cache_hit": True,
            "outcome": "answered",
            "clarification_count": 0,
            "guard": guard,
            "messages": [{"role": "user", "content": query}] + _assistant(cached["reply"]),
        }

    result = classifier.classify(query, state.get("messages", []), list_policy_keys())
    # Layer 2 (§9): the classifier's own rating; the higher risk wins.
    guard["classifier_risk"] = result.injection_risk
    guard["risk"] = guardrails.combine(detection.risk, result.injection_risk)
    if guard["risk"] == guardrails.MALICIOUS:
        return _blocked(guard)

    update: dict[str, Any] = {
        **_turn_reset(),
        "intents": result.intents,
        "value_lookups": [asdict(v) for v in result.value_lookups],
        "clarification_question": result.clarification_question,
        "guard": guard,
        "messages": [{"role": "user", "content": query}],
    }
    if result.intents == [classifier.NEEDS_CLARIFICATION] and state.get("clarification_count", 0) >= 1:
        update["unanswered_parts"] = [query]   # second vague message: offer a ticket (§6.1)
    return update


def route_by_intent(state: HelpdeskState):
    intents = state["intents"]
    if state.get("cache_hit"):
        return END
    if intents == [BLOCKED]:
        return "block_request"
    if intents == [classifier.NEEDS_CLARIFICATION]:
        return "ask_clarification" if state.get("clarification_count", 0) == 0 else "offer_ticket"
    if intents == [classifier.NO_RETRIEVAL]:
        return "direct_reply"
    if intents == [classifier.OUT_OF_SCOPE]:
        return "refuse"
    sends = []
    if classifier.POLICY_QUESTION in intents:
        sends.append(Send("search_policy_docs", {"query": state["query"]}))
    if classifier.POLICY_VALUE_LOOKUP in intents:
        sends.append(Send("lookup_policy_value", {
            "query": state["query"], "intents": intents, "value_lookups": state.get("value_lookups", []),
        }))
    return sends


def search_policy_docs(inp: dict) -> dict:
    result = retrieval.search_policy_docs(inp["query"])
    return {"branch_results": [{
        "intent": classifier.POLICY_QUESTION,
        "status": "found" if result.found else "not_found",
        "items": _doc_items(result),
        "fell_back": False,
        "top_scores": result.top_scores,
    }]}


def lookup_policy_value(inp: dict) -> dict:
    items: list[SourceItem] = []
    missing = 0
    for lk in inp.get("value_lookups", []):
        value = get_policy_value(lk["category"], lk["attribute"])
        if value is None:
            missing += 1
            continue
        source = f" (source: {value.source})" if value.source else ""
        items.append({
            "source_id": value.source_id,
            "text": f"Policy table value: {value.as_text()}{source}",
            "citation": value.citation(),
        })
    fell_back, top_scores = False, []
    # Fallback to document search runs at most once, here, and only if the doc branch isn't
    # already running for this query (§2.2.3, §2.2.5).
    if (missing or not items) and classifier.POLICY_QUESTION not in inp.get("intents", []):
        result = retrieval.search_policy_docs(inp["query"])
        items.extend(_doc_items(result))
        fell_back, top_scores = True, result.top_scores
    return {"branch_results": [{
        "intent": classifier.POLICY_VALUE_LOOKUP,
        "status": "found" if items else "not_found",
        "items": items,
        "fell_back": fell_back,
        "top_scores": top_scores,
    }]}


def generate_answer(state: HelpdeskState) -> dict:
    sources, seen = [], set()
    for branch in state.get("branch_results", []):
        for item in branch["items"]:
            if item["source_id"] not in seen:
                seen.add(item["source_id"])
                sources.append(answer_mod.Source(item["source_id"], item["text"], item["citation"]))
    result = answer_mod.generate(state["query"], sources)
    # PII (§10): secrets and high-risk identifiers never leave in an answer, even if a source has them.
    redacted = pii.redact(result.text, pii.OUTPUT_KINDS)
    if redacted.found:
        log.warning(json.dumps({"event": "pii_redacted_output", "counts": redacted.counts}))
        result.text = redacted.text
    update: dict[str, Any] = {
        "answer": result.text,
        "citations": result.citations,
        "unanswered_parts": result.unanswered_parts,
        "reply": result.text,
    }
    if result.answered_anything:
        update["messages"] = _assistant(result.text)
        update["clarification_count"] = 0
        update["outcome"] = "partial" if result.unanswered_parts else "answered"
    else:
        update["outcome"] = "not_found"
    return update


def after_answer(state: HelpdeskState) -> str:
    return "offer_ticket" if state.get("unanswered_parts") else END


def _offer_text(parts: list[str], ticket_id: int | None) -> str:
    missing = "; ".join(parts)
    if ticket_id:
        return (f"I couldn't find this in the policy documents: {missing}. "
                f"Would you like me to add it to your existing ticket #{ticket_id}?")
    return (f"I couldn't find this in the policy documents: {missing}. "
            "Would you like me to raise a ticket with the IT team?")


def offer_ticket(state: HelpdeskState) -> dict:
    parts = state.get("unanswered_parts") or [state["query"]]
    prompt = _offer_text(parts, state.get("ticket_id"))
    raw = interrupt({"type": "ticket_offer", "message": prompt, "unanswered_parts": parts,
                     "existing_ticket_id": state.get("ticket_id")})
    decision = "yes" if str(raw).strip().lower() in {"yes", "y", "true", "1"} else "no"
    update: dict[str, Any] = {
        "ticket_decision": decision,
        "unanswered_parts": parts,
        "messages": _assistant(prompt) + [{"role": "user", "content": decision}],
    }
    if decision == "no":
        update["reply"] = "No problem, I won't raise a ticket. Let me know if there's anything else I can help with."
        update["outcome"] = "ticket_declined"
        update["messages"] += _assistant(update["reply"])
    return update


def after_offer(state: HelpdeskState) -> str:
    return "create_or_update_ticket" if state.get("ticket_decision") == "yes" else END


def create_or_update_ticket(state: HelpdeskState, config) -> dict:
    thread_id = config["configurable"]["thread_id"]
    parts = state.get("unanswered_parts") or [state["query"]]
    body = f"Question: {state['query']}\nNot covered by policy documents: {'; '.join(parts)}"
    ticket_id = state.get("ticket_id")
    if ticket_id:
        tickets.add_comment(ticket_id, body)
        reply, outcome = f"I've added this to your existing ticket #{ticket_id}.", "ticket_updated"
    else:
        ticket_id = tickets.create_ticket(thread_id, state.get("user_id", "unknown"), body)
        reply, outcome = f"I've raised ticket #{ticket_id} with the IT team.", "ticket_created"
    return {"ticket_id": ticket_id, "reply": reply, "outcome": outcome, "messages": _assistant(reply)}


def direct_reply(state: HelpdeskState) -> dict:
    return {"reply": DIRECT_REPLY, "outcome": "direct_reply", "messages": _assistant(DIRECT_REPLY)}


def refuse(state: HelpdeskState) -> dict:
    return {"reply": REFUSAL, "outcome": "out_of_scope", "messages": _assistant(REFUSAL)}


def block_request(state: HelpdeskState) -> dict:
    """Malicious message (§9): fixed refusal, no ticket, clarification counter untouched."""
    guard = state.get("guard", {})
    log.warning(json.dumps({"event": "guardrail_block", "risk": guard.get("risk"),
                            "regex_risk": guard.get("regex_risk"),
                            "classifier_risk": guard.get("classifier_risk"),
                            "matches": guard.get("matches", [])[:5]}))
    reply = guardrails.REFUSAL_MESSAGE
    return {"reply": reply, "outcome": BLOCKED, "messages": _assistant(reply)}


def ask_clarification(state: HelpdeskState) -> dict:
    question = state.get("clarification_question") or "Could you give me a bit more detail?"
    return {
        "reply": question,
        "outcome": "clarification",
        "clarification_count": state.get("clarification_count", 0) + 1,
        "messages": _assistant(question),
    }


# --------------------------------------------------------------------------- graph (§2.2.4)

def build_graph(checkpointer=None):
    g = StateGraph(HelpdeskState)
    g.add_node("classify_intent", classify_intent)
    g.add_node("search_policy_docs", search_policy_docs)
    g.add_node("lookup_policy_value", lookup_policy_value)
    g.add_node("generate_answer", generate_answer)
    g.add_node("offer_ticket", offer_ticket)
    g.add_node("create_or_update_ticket", create_or_update_ticket)
    g.add_node("direct_reply", direct_reply)
    g.add_node("refuse", refuse)
    g.add_node("ask_clarification", ask_clarification)
    g.add_node("block_request", block_request)

    g.add_edge(START, "classify_intent")
    g.add_conditional_edges(
        "classify_intent",
        route_by_intent,
        ["search_policy_docs", "lookup_policy_value", "direct_reply", "refuse", "ask_clarification",
         "offer_ticket", "block_request", END],
    )
    g.add_edge("search_policy_docs", "generate_answer")
    g.add_edge("lookup_policy_value", "generate_answer")
    g.add_conditional_edges("generate_answer", after_answer, ["offer_ticket", END])
    g.add_conditional_edges("offer_ticket", after_offer, ["create_or_update_ticket", END])
    for node in ("create_or_update_ticket", "direct_reply", "refuse", "ask_clarification", "block_request"):
        g.add_edge(node, END)
    # MVP: in-memory checkpointer (§2.2.6); swap for PostgresSaver to survive restarts.
    return g.compile(checkpointer=checkpointer or InMemorySaver())


# --------------------------------------------------------------------------- running a turn

class ThreadAccessError(PermissionError):
    pass


class NoPendingDecision(RuntimeError):
    pass


_graph = None


def get_graph():
    global _graph
    if _graph is None:
        _graph = build_graph()
    return _graph


def _config(thread_id: str) -> dict:
    return {"configurable": {"thread_id": thread_id}, "recursion_limit": get_settings().graph_recursion_limit}


def _check_owner(graph, thread_id: str, user_id: str):
    snapshot = graph.get_state(_config(thread_id))
    owner = (snapshot.values or {}).get("user_id")
    if owner is not None and owner != user_id:
        raise ThreadAccessError("This conversation belongs to another user")
    return snapshot


def _response(graph, thread_id: str) -> dict:
    snapshot = graph.get_state(_config(thread_id))
    values = snapshot.values or {}
    pending = [i.value for i in getattr(snapshot, "interrupts", ())]
    return {
        "thread_id": thread_id,
        "status": "awaiting_ticket_decision" if pending else "completed",
        "outcome": "ticket_offered" if pending else values.get("outcome", ""),
        "reply": pending[0]["message"] if pending else values.get("reply", ""),
        "answer": values.get("answer", ""),
        "citations": values.get("citations", []),
        "intents": values.get("intents", []),
        "unanswered_parts": values.get("unanswered_parts", []),
        "ticket_id": values.get("ticket_id"),
        "interrupt": pending[0] if pending else None,
        "_cache_hit": bool(values.get("cache_hit")),
        "_branches": values.get("branch_results", []),
        "_guard": values.get("guard", {}),
    }


def _log_turn(kind: str, response: dict, started: float) -> None:
    """One structured log line per graph run (used to tune the relevance threshold)."""
    log.info(json.dumps({
        "event": kind,
        "thread_id": response["thread_id"],
        "intents": response["intents"],
        "branches": [
            {"intent": b["intent"], "status": b["status"], "fell_back": b["fell_back"],
             "top_scores": b["top_scores"], "n_items": len(b["items"])}
            for b in response["_branches"]
        ],
        "outcome": response["outcome"],
        "cache_hit": response["_cache_hit"],
        "injection_risk": response["_guard"].get("risk"),
        "ticket_id": response["ticket_id"],
        "latency_ms": round((time.perf_counter() - started) * 1000),
    }))


def _public(response: dict, alerts: list[str] | None = None) -> dict:
    public = {k: v for k, v in response.items() if not k.startswith("_")}
    public["alerts"] = alerts or []
    return public


class EmptyMessage(ValueError):
    pass


def run_turn(thread_id: str, user_id: str, message: str) -> dict:
    graph = get_graph()
    started = time.perf_counter()
    message = guardrails.sanitize_input(message)  # input validation (§9)
    if not message:
        raise EmptyMessage("Message is empty after removing invisible/control characters")
    snapshot = _check_owner(graph, thread_id, user_id)
    if getattr(snapshot, "interrupts", ()):
        # A new message while a ticket offer is pending counts as declining that offer (§6.2).
        graph.invoke(Command(resume="no"), _config(thread_id))
    # PII (§10): redact before anything else sees the message (guardrails, LLM, history, tickets, logs).
    redaction = pii.redact(message)
    alerts = pii.user_alerts(redaction)
    if redaction.found:
        log.warning(json.dumps({"event": "pii_redacted_input", "thread_id": thread_id, "counts": redaction.counts}))
    graph.invoke({"query": redaction.text, "user_id": user_id}, _config(thread_id))
    response = _response(graph, thread_id)
    _log_turn("chat_turn", response, started)
    # Cache only complete answers to questions that had no personal data in them.
    if (response["outcome"] == "answered" and response["status"] == "completed"
            and not response["_cache_hit"] and not redaction.found):
        answer_cache.put(redaction.text, {k: response[k] for k in ("reply", "answer", "citations", "intents")})
    public = _public(response, alerts)
    public["message"] = redaction.text   # what was actually processed; clients display/store this
    return public


def resume_turn(thread_id: str, user_id: str, decision: str) -> dict:
    graph = get_graph()
    started = time.perf_counter()
    snapshot = _check_owner(graph, thread_id, user_id)
    if not getattr(snapshot, "interrupts", ()):
        raise NoPendingDecision("There is no pending ticket decision for this conversation")
    graph.invoke(Command(resume=decision), _config(thread_id))
    response = _response(graph, thread_id)
    _log_turn("ticket_decision", response, started)
    return _public(response)
