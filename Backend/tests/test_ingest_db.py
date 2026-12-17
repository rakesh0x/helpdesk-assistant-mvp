"""Ingestion against the real test database (pgvector + tsvector)."""
import pytest

import db
import embeddings
import ingest
from conftest import SAMPLE_DIR


def _chunks(file_name):
    with db.get_conn() as conn:
        return conn.execute(
            "SELECT c.* FROM chunks c JOIN documents d USING (doc_id) WHERE d.file_name=%s ORDER BY chunk_index",
            (file_name,),
        ).fetchall()


def test_ingest_multiple_documents(sample_corpus):
    assert {r.file_name for r in sample_corpus} == {"it_policy.md", "hr_policy.md", "employee_handbook.pdf"}
    docs = ingest.list_documents()
    assert len(docs) == 3 and all(d["num_chunks"] > 0 for d in docs)
    pdf_chunks = _chunks("employee_handbook.pdf")
    table = [c for c in pdf_chunks if c["is_table"]]
    assert len(table) == 1 and "|L3|INR 100,000|2|" in table[0]["content"]
    assert table[0]["page"] == 1 and table[0]["section"] == "2. Hardware Allowance"
    assert len(table[0]["embedding"].to_list()) == 384


def test_unchanged_file_is_skipped(sample_corpus, source_dir):
    result = ingest.ingest_file(source_dir / "it_policy.md")
    assert result.status == "unchanged"


def test_changed_file_replaces_all_old_chunks(sample_corpus, source_dir):
    path = source_dir / "it_policy.md"
    old_ids = {c["chunk_id"] for c in _chunks("it_policy.md")}
    path.write_text("# IT Policy\n\n## VPN\n\nThe VPN client is now Zscaler.\n")
    result = ingest.ingest_file(path)
    assert result.status == "updated"
    new = _chunks("it_policy.md")
    assert len(new) == 1 and "Zscaler" in new[0]["content"]
    assert not old_ids & {c["chunk_id"] for c in new}


def test_failed_embedding_keeps_previous_version(sample_corpus, source_dir, monkeypatch):
    path = source_dir / "it_policy.md"
    before = _chunks("it_policy.md")
    path.write_text("# IT Policy\n\nCompletely new content.\n")

    def boom(_texts):
        raise embeddings.ModelError("embedding service down")

    monkeypatch.setattr(ingest, "embed_passages", boom)
    results = ingest.ingest_files([path])
    assert results[0].status == "failed" and "embedding service down" in results[0].error
    assert [c["chunk_id"] for c in _chunks("it_policy.md")] == [c["chunk_id"] for c in before]
    # checksum not updated -> the next run retries
    monkeypatch.undo()
    assert ingest.ingest_file(path).status == "updated"


def test_one_bad_file_does_not_stop_others(clean_db, source_dir):
    good = source_dir / "good.md"
    good.write_text("# Good\n\nSome text about laptops.")
    empty_pdf = source_dir / "broken.pdf"
    empty_pdf.write_bytes(b"not really a pdf")
    results = {r.file_name: r for r in ingest.ingest_files([empty_pdf, good])}
    assert results["broken.pdf"].status == "failed"
    assert results["good.md"].status == "indexed"


def test_delete_and_sync(sample_corpus, source_dir):
    (source_dir / "hr_policy.md").unlink()
    (source_dir / "new.md").write_text("# New\n\nA brand new policy.")
    results = {r.file_name: r.status for r in ingest.sync_source_dir()}
    assert results["hr_policy.md"] == "deleted"
    assert results["new.md"] == "indexed"
    assert results["it_policy.md"] == "unchanged"
    assert _chunks("hr_policy.md") == []
    doc = next(d for d in ingest.list_documents() if d["file_name"] == "new.md")
    assert ingest.delete_document(doc["doc_id"]).status == "deleted"
    assert not (source_dir / "new.md").exists()
    assert ingest.delete_document("missing") is None


def test_save_upload_validates(clean_db):
    with pytest.raises(ingest.IngestError):
        ingest.save_upload("x.pdf", b"")
    with pytest.raises(ingest.IngestError):
        ingest.save_upload("x.docx", b"data")


def test_policy_values_csv(clean_db):
    assert ingest.load_policy_values_csv((SAMPLE_DIR / "policy_values.csv").read_text()) == 7
    from policy_values import get_policy_value, list_policy_keys

    value = get_policy_value("Expenses", "Refund Period")
    assert value.value == "30" and value.unit == "days"
    assert ("laptop_limit", "l3") in list_policy_keys()
    with pytest.raises(ingest.IngestError, match="missing columns"):
        ingest.load_policy_values_csv("category,value\nx,1\n")
    with pytest.raises(ingest.IngestError, match="more fields"):
        ingest.load_policy_values_csv("category,attribute,value\na,b,1,000\n")
