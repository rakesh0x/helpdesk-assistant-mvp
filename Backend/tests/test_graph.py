"""LangGraph workflow with a fake LLM, real Postgres and real retrieval models."""
import pytest

import graph
import tickets

REFUND_AND_NOTICE = {
    "intents": ["policy_value_lookup"],
    "value_lookups": [
        {"category": "expenses", "attribute": "refund_period", "question_part": "refund period"},
        {"category": "notice_period", "attribute": "l2", "question_part": "notice period"},
    ],
}


def test_multi_intent_runs_both_branches_in_one_request(sample_corpus, fake_llm):
    fake_llm.routes["laptop limit"] = {
        "intents": ["policy_value_lookup", "policy_question"],
        "value_lookups": [{"category": "laptop_limit", "attribute": "l3", "question_part": "L3 laptop limit"}],
    }
    r = graph.run_turn("t1", "alice", "What's my L3 laptop limit and how do I request a new laptop?")
    assert r["status"] == "completed" and r["outcome"] == "answered"
    assert r["intents"] == ["policy_question", "policy_value_lookup"]
    types = {c["type"] for c in r["citations"]}
    assert types == {"policy_table", "document"}            # both sources cited
    assert "policy_table:laptop_limit/l3" in r["answer"]
    assert "unsupported claim" not in r["answer"] and "made-up" not in r["answer"]
    assert fake_llm.calls == ["classify", "answer"]          # one classify + one answer call
    files = {c.get("file_name") for c in r["citations"] if c["type"] == "document"}
    assert "employee_handbook.pdf" in files


def test_value_lookups_only(sample_corpus, fake_llm):
    fake_llm.routes["refund period"] = REFUND_AND_NOTICE
    r = graph.run_turn("t2", "alice", "What is my refund period, and what is the notice period for my employment?")
    sources = {c["source_id"] for c in r["citations"]}
    assert sources == {"policy_table:expenses/refund_period", "policy_table:notice_period/l2"}
    assert r["outcome"] == "answered"


def test_unknown_policy_key_routes_to_document_search(sample_corpus, fake_llm, monkeypatch):
    calls = []
    real = graph.retrieval.search_policy_docs
    monkeypatch.setattr(graph.retrieval, "search_policy_docs", lambda q: calls.append(q) or real(q))
    fake_llm.routes["paid leave"] = {
        "intents": ["policy_value_lookup"],
        "value_lookups": [{"category": "expenses", "attribute": "refund_period", "question_part": "x"}],
    }
    # Remove the row: the key is no longer valid, so classifier post-processing turns the
    # lookup into a policy_question and the document branch runs exactly once.
    import db
    with db.get_conn() as conn:
        conn.execute("DELETE FROM policy_values WHERE category='expenses'")
    r = graph.run_turn("t3", "alice", "How many days of paid leave do I get?")
    assert len(calls) == 1 and r["outcome"] == "answered"
    assert all(c["type"] == "document" for c in r["citations"])


def test_lookup_node_fallback_inside_node(sample_corpus, monkeypatch):
    calls = []
    real = graph.retrieval.search_policy_docs
    monkeypatch.setattr(graph.retrieval, "search_policy_docs", lambda q: calls.append(q) or real(q))
    out = graph.lookup_policy_value({
        "query": "how many days of paid leave do I get?",
        "intents": ["policy_value_lookup"],
        "value_lookups": [{"category": "nope", "attribute": "nope", "question_part": "x"}],
    })
    branch = out["branch_results"][0]
    assert branch["fell_back"] and branch["status"] == "found" and len(calls) == 1
    # not repeated when the document branch is already running
    out = graph.lookup_policy_value({
        "query": "q", "intents": ["policy_question", "policy_value_lookup"],
        "value_lookups": [{"category": "nope", "attribute": "nope", "question_part": "x"}],
    })
    assert not out["branch_results"][0]["fell_back"] and len(calls) == 1


def test_not_found_offers_ticket_then_creates_and_reuses_it(sample_corpus, fake_llm):
    fake_llm.routes["meeting room"] = {"intents": ["policy_question"]}
    fake_llm.routes["parking"] = {"intents": ["policy_question"]}
    r = graph.run_turn("t4", "alice", "How do I book a meeting room?")
    assert r["status"] == "awaiting_ticket_decision" and r["interrupt"]["type"] == "ticket_offer"
    assert fake_llm.calls == ["classify"]   # no answer call when nothing passed the threshold
    r = graph.resume_turn("t4", "alice", "yes")
    assert r["outcome"] == "ticket_created" and r["ticket_id"]
    ticket_id = r["ticket_id"]
    assert tickets.get_ticket(ticket_id)["user_id"] == "alice"

    r = graph.run_turn("t4", "alice", "Where do I get a parking pass?")
    assert f"#{ticket_id}" in r["reply"]
    r = graph.resume_turn("t4", "alice", "yes")
    assert r["outcome"] == "ticket_updated" and r["ticket_id"] == ticket_id
    assert len(tickets.get_ticket(ticket_id)["comments"]) == 2


def test_declining_ticket(sample_corpus, fake_llm):
    fake_llm.routes["meeting room"] = {"intents": ["policy_question"]}
    graph.run_turn("t5", "alice", "How do I book a meeting room?")
    r = graph.resume_turn("t5", "alice", "no")
    assert r["outcome"] == "ticket_declined" and r["ticket_id"] is None
    with pytest.raises(graph.NoPendingDecision):
        graph.resume_turn("t5", "alice", "yes")


def test_partial_answer_offers_ticket_for_missing_part(sample_corpus, fake_llm):
    fake_llm.routes["laptop"] = {"intents": ["policy_question"]}
    fake_llm.unanswered = ["parking passes"]
    r = graph.run_turn("t6", "alice", "How do I request a new laptop and get a parking pass?")
    assert r["status"] == "awaiting_ticket_decision"
    assert r["answer"] and r["unanswered_parts"] == ["parking passes"]
    assert "parking passes" in r["reply"]


def test_clarification_once_then_ticket(sample_corpus, fake_llm):
    r = graph.run_turn("t7", "alice", "it's not working")
    assert r["outcome"] == "clarification" and r["reply"] == "What exactly do you need?"
    r = graph.run_turn("t7", "alice", "still broken")
    assert r["status"] == "awaiting_ticket_decision"
    assert r["unanswered_parts"] == ["still broken"]


def test_direct_reply_and_refusal(sample_corpus, fake_llm):
    fake_llm.routes["hello"] = {"intents": ["no_retrieval"]}
    fake_llm.routes["pizza"] = {"intents": ["out_of_scope"]}
    assert graph.run_turn("t8", "alice", "hello there")["outcome"] == "direct_reply"
    assert graph.run_turn("t8", "alice", "best pizza in town?")["outcome"] == "out_of_scope"
    assert fake_llm.calls == ["classify", "classify"]


def test_branch_results_do_not_leak_between_turns(sample_corpus, fake_llm):
    fake_llm.routes["laptop"] = {"intents": ["policy_question"]}
    fake_llm.routes["vpn"] = {"intents": ["policy_question"]}
    graph.run_turn("t9", "alice", "How do I request a new laptop?")
    r = graph.run_turn("t9", "alice", "How do I set up the VPN?")
    files = {c["file_name"] for c in r["citations"]}
    assert files == {"it_policy.md"}
    state = graph.get_graph().get_state(graph._config("t9")).values
    assert len(state["branch_results"]) == 1


def test_other_user_cannot_use_thread(sample_corpus, fake_llm):
    fake_llm.routes["laptop"] = {"intents": ["policy_question"]}
    graph.run_turn("t10", "alice", "How do I request a new laptop?")
    with pytest.raises(graph.ThreadAccessError):
        graph.run_turn("t10", "bob", "How do I request a new laptop?")


def test_new_message_while_offer_pending_declines_it(sample_corpus, fake_llm):
    fake_llm.routes["meeting room"] = {"intents": ["policy_question"]}
    fake_llm.routes["laptop"] = {"intents": ["policy_question"]}
    assert graph.run_turn("t11", "alice", "How do I book a meeting room?")["status"] == "awaiting_ticket_decision"
    r = graph.run_turn("t11", "alice", "How do I request a new laptop?")
    assert r["status"] == "completed" and r["outcome"] == "answered"
    assert r["citations"][0]["file_name"] == "employee_handbook.pdf"
    snapshot = graph.get_graph().get_state(graph._config("t11"))
    assert not snapshot.interrupts and snapshot.values.get("ticket_id") is None
