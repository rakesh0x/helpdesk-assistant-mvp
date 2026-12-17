"""Hybrid retrieval end to end on the sample corpus (real embeddings + reranker)."""
import pytest

import db
import retrieval


@pytest.mark.parametrize("query, file_name, section", [
    ("how do I request a new laptop?", "employee_handbook.pdf", "3. Requesting a New Laptop"),
    ("what is the laptop limit for L3?", "employee_handbook.pdf", "2. Hardware Allowance"),
    ("VPN error GP-1001", "it_policy.md", "1. VPN Access"),
    ("how many days of paid leave do I get?", "hr_policy.md", "2. Leave"),
])
def test_finds_the_right_chunk(sample_corpus, query, file_name, section):
    result = retrieval.search_policy_docs(query)
    assert result.found
    top = result.chunks[0]
    assert (top.file_name, top.section) == (file_name, section)
    assert top.rerank_score >= 0.5
    assert top.citation()["file_name"] == file_name


def test_unrelated_query_is_not_found(sample_corpus):
    result = retrieval.search_policy_docs("how do I book a meeting room?")
    assert not result.found
    assert result.top_scores and max(result.top_scores) < 0.5


def test_keyword_branch_matches_exact_codes(sample_corpus):
    with db.get_conn() as conn:
        hits = retrieval.keyword_search(conn, "GP-1001", 10)
    assert hits and hits[0].file_name == "it_policy.md"


def test_keyword_branch_survives_odd_syntax(sample_corpus):
    with db.get_conn() as conn:
        retrieval.keyword_search(conn, 'laptop & | ! "unterminated (', 10)


def test_empty_query(sample_corpus):
    assert not retrieval.search_policy_docs("   ").found
