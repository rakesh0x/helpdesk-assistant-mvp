"""Pure unit tests: no database, no models, no network."""
import pytest

import answer
import auth
import classifier
import ingest
import retrieval
from graph import RESET, merge_or_reset


# --------------------------------------------------------------------------- chunking

def test_table_is_one_chunk_with_heading():
    md = "# Handbook\n\n## Hardware\n\nIntro text.\n\n|Level|Limit|\n|---|---|\n|L1|60|\n|L3|100|\n\nAfter table."
    chunks = ingest.chunk_pages([(1, md)], size=1200, overlap=100)
    tables = [c for c in chunks if c.is_table]
    assert len(tables) == 1
    assert tables[0].content.startswith("## Hardware")
    assert "|L1|60|" in tables[0].content and "|L3|100|" in tables[0].content
    assert tables[0].section == "Hardware" and tables[0].page == 1


def test_table_never_split_even_when_larger_than_chunk_size():
    rows = "\n".join(f"|row{i}|value{i}|" for i in range(200))
    chunks = ingest.chunk_pages([(1, f"## Big\n\n|a|b|\n|---|---|\n{rows}")], size=200, overlap=20)
    tables = [c for c in chunks if c.is_table]
    assert len(tables) == 1 and "|row199|value199|" in tables[0].content


def test_prose_split_with_overlap_and_section_carried_across_pages():
    para = " ".join(f"Sentence number {i} about the VPN policy." for i in range(60))
    chunks = ingest.chunk_pages([(1, f"## VPN\n\n{para}"), (2, "More text on the next page.")], size=400, overlap=80)
    assert len(chunks) > 2
    assert all(c.section == "VPN" for c in chunks)
    assert all(len(c.content) <= 400 + len("## VPN\n\n") + 80 for c in chunks)
    # overlap: the start of chunk 2's body repeats the end of chunk 1
    first_body = chunks[0].content.split("\n\n", 1)[1]
    second_body = chunks[1].content.split("\n\n", 1)[1]
    assert second_body.split()[0] in first_body.split()[-20:]


def test_bold_markers_stripped_and_duplicates_removed():
    md = "## **Leave**\n\nSame paragraph.\n\n## **Leave**\n\nSame paragraph."
    chunks = ingest.chunk_pages([(None, md)], size=1200, overlap=0)
    assert len(chunks) == 1 and chunks[0].section == "Leave"


def test_normalize_text():
    assert ingest.normalize_text("a  b\r\n\r\n\r\n\r\nc\x00") == "a b\n\nc"


@pytest.mark.parametrize("name", ["../../etc/passwd.pdf", "report.exe", ""])
def test_safe_file_name_rejects_bad_names(name):
    if name.endswith(".pdf"):
        assert ingest.safe_file_name(name) == "passwd.pdf"  # path stripped
    else:
        with pytest.raises(ingest.IngestError):
            ingest.safe_file_name(name)


# --------------------------------------------------------------------------- retrieval stages

def _cand(i, **kw):
    return retrieval.Candidate(chunk_id=i, doc_id="d", file_name="f", section=None, page=None,
                               is_table=False, content=f"chunk {i}", **kw)


def test_rrf_rewards_chunks_found_by_both():
    dense = [_cand(1, dense_rank=1), _cand(2, dense_rank=2), _cand(3, dense_rank=3)]
    keyword = [_cand(3, keyword_rank=1), _cand(4, keyword_rank=2)]
    fused = retrieval.reciprocal_rank_fusion([dense, keyword], k=60)
    assert fused[0].chunk_id == 3                      # in both lists
    assert fused[0].dense_rank == 3 and fused[0].keyword_rank == 1
    assert [c.chunk_id for c in fused] == [3, 1, 2, 4]


def test_rerank_and_threshold():
    cands = [_cand(1), _cand(2), _cand(3)]
    ranked = retrieval.rerank("q", cands, scorer=lambda q, texts: [0.2, 0.9, 0.6])
    assert [c.chunk_id for c in ranked] == [2, 3, 1]
    assert [c.chunk_id for c in retrieval.apply_threshold(ranked, 0.5, 5)] == [2, 3]
    assert [c.chunk_id for c in retrieval.apply_threshold(ranked, 0.5, 1)] == [2]
    assert retrieval.apply_threshold(ranked, 0.95, 5) == []


def test_normalize_query():
    assert retrieval.normalize_query("  VPN\n\terror\x00  ") == "VPN error"


# --------------------------------------------------------------------------- classifier rules

@pytest.mark.parametrize("raw, expected", [
    (["policy_value_lookup", "policy_question"], ["policy_question", "policy_value_lookup"]),
    (["no_retrieval", "policy_question"], ["policy_question"]),          # solo intent dropped
    (["out_of_scope", "no_retrieval"], ["out_of_scope"]),
    ([], ["needs_clarification"]),
    (["bogus"], ["needs_clarification"]),
])
def test_normalize_intents(raw, expected):
    assert classifier.normalize_intents(raw) == expected


def test_postprocess_drops_unknown_keys_and_falls_back_to_docs():
    out = classifier.ClassifierOut(
        intents=["policy_value_lookup"],
        value_lookups=[classifier.ValueLookupOut(category="made_up", attribute="x", question_part="?")],
        clarification_question=None,
        injection_risk="none",
    )
    result = classifier.postprocess(out, keys=[("expenses", "refund_period")])
    assert result.intents == ["policy_question"] and result.value_lookups == []


def test_postprocess_keeps_valid_lookups():
    out = classifier.ClassifierOut(
        intents=["policy_value_lookup", "policy_question"],
        value_lookups=[classifier.ValueLookupOut(category="Expenses", attribute="refund_period", question_part="refund")],
        clarification_question="ignored",
        injection_risk="suspicious",
    )
    result = classifier.postprocess(out, keys=[("expenses", "refund_period")])
    assert result.intents == ["policy_question", "policy_value_lookup"]
    assert [(v.category, v.attribute) for v in result.value_lookups] == [("expenses", "refund_period")]
    assert result.clarification_question is None
    assert result.injection_risk == "suspicious"


# --------------------------------------------------------------------------- citation enforcement

def test_enforce_citations_drops_uncited_and_unknown_sources():
    sources = [answer.Source("chunk:1", "text", {"source_id": "chunk:1", "file_name": "a.md"}),
               answer.Source("policy_table:x/y", "v", {"source_id": "policy_table:x/y"})]
    out = answer.AnswerOut(sentences=[
        answer.SentenceOut(text="Supported.", source_id="chunk:1"),
        answer.SentenceOut(text="No source.", source_id=None),
        answer.SentenceOut(text="Invented source.", source_id="chunk:42"),
        answer.SentenceOut(text="Table fact.", source_id="policy_table:x/y"),
        answer.SentenceOut(text="Same doc again.", source_id="chunk:1"),
    ], unanswered_parts=[])
    result = answer.enforce_citations(out, sources, "q")
    assert result.text == "Supported. [1] Table fact. [2] Same doc again. [1]"
    assert result.removed_sentences == 2
    assert [c["ref"] for c in result.citations] == [1, 2]
    assert result.unanswered_parts == []


def test_enforce_citations_nothing_left_means_unanswered():
    out = answer.AnswerOut(sentences=[answer.SentenceOut(text="x", source_id=None)], unanswered_parts=[])
    result = answer.enforce_citations(out, [], "how do I book a room?")
    assert not result.answered_anything and result.unanswered_parts == ["how do I book a room?"]


# --------------------------------------------------------------------------- graph reducer

def test_merge_or_reset():
    assert merge_or_reset([1], [2]) == [1, 2]
    assert merge_or_reset([1, 2], RESET) == []
    assert merge_or_reset(None, [3]) == [3]


# --------------------------------------------------------------------------- auth

def test_parse_keys_ignores_malformed_entries():
    assert auth.parse_keys("alice:k1, bob:k2 ,broken,:nokey,nouser:,") == {"k1": "alice", "k2": "bob"}


def test_normalize_query_drops_pii_placeholders():
    assert retrieval.normalize_query("my phone is [REDACTED_PHONE], how do I request a laptop?") == \
        "my phone is , how do I request a laptop?"
