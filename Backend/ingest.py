"""Document ingestion (SPEC §3).

parse (.pdf via table-aware pymupdf4llm, .md/.txt as-is) -> normalise -> chunk (tables kept
whole, section heading attached) -> embed -> atomic swap into Postgres/PGVector.

Also loads the structured policy table (`policy_values`, SPEC §5) from CSV.

CLI:
    python ingest.py sync                       # index new/changed files in SOURCE_DIR, drop deleted ones
    python ingest.py files a.pdf b.md           # copy files into SOURCE_DIR and index them
    python ingest.py policy-values values.csv   # upsert rows into policy_values
"""
from __future__ import annotations

import csv
import functools
import hashlib
import io
import json
import logging
import re
import shutil
import sys
import unicodedata
import uuid
from dataclasses import dataclass, field
from pathlib import Path

import psycopg

from config import get_settings
from db import DatabaseError, get_conn
from embeddings import ModelError, embed_passages
import answer_cache
import pii
from guardrails import MALICIOUS, NONE, detect_injection

log = logging.getLogger(__name__)

SUPPORTED_EXTENSIONS = {".pdf", ".md", ".markdown", ".txt"}
_SAFE_NAME = re.compile(r"[^A-Za-z0-9._-]+")
_HEADING = re.compile(r"^(#{1,6})\s+(.*\S)\s*$")
_TABLE_LINE = re.compile(r"^\s*\|")


class IngestError(RuntimeError):
    """A single file could not be ingested (bad type, no text, model/DB failure)."""


@dataclass
class Chunk:
    content: str
    section: str | None
    page: int | None
    is_table: bool
    chunk_hash: str = ""


@dataclass
class IngestResult:
    file_name: str
    status: str                 # indexed | updated | unchanged | deleted | failed
    doc_id: str | None = None
    num_chunks: int = 0
    error: str | None = None
    warnings: list[str] = field(default_factory=list)


@dataclass
class _Section:
    title: str | None = None
    paragraphs: list[str] = field(default_factory=list)


# --------------------------------------------------------------------------- files

def file_checksum(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def safe_file_name(name: str) -> str:
    base = Path(name).name.strip()
    cleaned = _SAFE_NAME.sub("_", base).strip("._")
    if not cleaned:
        raise IngestError(f"Invalid file name: {name!r}")
    if Path(cleaned).suffix.lower() not in SUPPORTED_EXTENSIONS:
        raise IngestError(
            f"Unsupported file type for {name!r}; allowed: {', '.join(sorted(SUPPORTED_EXTENSIONS))}"
        )
    return cleaned


def save_upload(name: str, data: bytes) -> Path:
    """Store an uploaded file in SOURCE_DIR (overwriting a previous version of the same name)."""
    settings = get_settings()
    file_name = safe_file_name(name)
    if not data:
        raise IngestError(f"{file_name} is empty")
    if len(data) > settings.max_upload_mb * 1024 * 1024:
        raise IngestError(f"{file_name} exceeds the {settings.max_upload_mb} MB limit")
    settings.source_dir.mkdir(parents=True, exist_ok=True)
    target = settings.source_dir / file_name
    tmp = target.with_suffix(target.suffix + ".part")
    tmp.write_bytes(data)
    tmp.replace(target)
    return target


# --------------------------------------------------------------------------- parsing

def parse_file(path: Path) -> list[tuple[int | None, str]]:
    """Return [(page_number, markdown_text)]. PDFs keep tables as Markdown tables (§3.2.1)."""
    suffix = path.suffix.lower()
    if suffix not in SUPPORTED_EXTENSIONS:
        raise IngestError(f"Unsupported file type: {path.name}")
    if suffix == ".pdf":
        try:
            import pymupdf4llm

            pages = pymupdf4llm.to_markdown(str(path), page_chunks=True, show_progress=False)
        except Exception as exc:
            raise IngestError(f"Could not parse PDF {path.name}: {exc}") from exc
        return [(p.get("metadata", {}).get("page_number"), p.get("text", "")) for p in pages]
    try:
        return [(None, path.read_text(encoding="utf-8", errors="replace"))]
    except OSError as exc:
        raise IngestError(f"Could not read {path.name}: {exc}") from exc


def normalize_text(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).replace("\x00", "")
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    lines = [re.sub(r"[ \t]+", " ", line).strip() for line in text.split("\n")]
    text = "\n".join(lines)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def _strip_emphasis(text: str) -> str:
    return re.sub(r"(\*\*|__)(.*?)\1", r"\2", text).strip()


def _hash(content: str) -> str:
    canonical = re.sub(r"\s+", " ", content).strip().lower()
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


# --------------------------------------------------------------------------- chunking

def _with_heading(section: str | None, body: str) -> str:
    return f"## {section}\n\n{body}" if section else body


def _split_long(text: str, size: int) -> list[str]:
    """Split one oversized paragraph on sentence, then word, boundaries."""
    sentences = re.split(r"(?<=[.!?])\s+", text)
    parts, current = [], ""
    for sentence in sentences:
        while len(sentence) > size:  # a single huge "sentence": cut on words
            cut = sentence.rfind(" ", 0, size)
            cut = cut if cut > 0 else size
            parts.append(sentence[:cut].strip())
            sentence = sentence[cut:].strip()
        if current and len(current) + 1 + len(sentence) > size:
            parts.append(current)
            current = sentence
        else:
            current = f"{current} {sentence}".strip()
    if current:
        parts.append(current)
    return parts


def _overlap_tail(text: str, overlap: int) -> str:
    if overlap <= 0 or len(text) <= overlap:
        return ""
    tail = text[-overlap:]
    space = tail.find(" ")
    return tail[space + 1:] if space != -1 else tail


def chunk_pages(pages: list[tuple[int | None, str]], size: int, overlap: int) -> list[Chunk]:
    """Heading-aware chunking. Tables are never split and carry their section heading (§3.2.2)."""
    chunks: list[Chunk] = []
    section: str | None = None
    buffer: list[str] = []
    buffer_page: int | None = None

    def flush_prose() -> None:
        nonlocal buffer, buffer_page
        if not buffer:
            return
        pieces: list[str] = []
        for para in buffer:
            pieces.extend(_split_long(para, size) if len(para) > size else [para])
        current = ""
        for piece in pieces:
            if current and len(current) + 2 + len(piece) > size:
                chunks.append(Chunk(_with_heading(section, current), section, buffer_page, False))
                tail = _overlap_tail(current, overlap)
                current = f"{tail} {piece}".strip() if tail else piece
            else:
                current = f"{current}\n\n{piece}" if current else piece
        if current:
            chunks.append(Chunk(_with_heading(section, current), section, buffer_page, False))
        buffer, buffer_page = [], None

    for page_no, raw in pages:
        lines = normalize_text(raw).split("\n")
        i, paragraph = 0, []
        while i < len(lines):
            line = lines[i]
            heading = _HEADING.match(line)
            if heading:
                if paragraph:
                    buffer.append(" ".join(paragraph))
                    paragraph = []
                flush_prose()
                section = _strip_emphasis(heading.group(2)) or section
                i += 1
                continue
            if _TABLE_LINE.match(line):
                if paragraph:
                    buffer.append(" ".join(paragraph))
                    paragraph = []
                flush_prose()
                table_lines = []
                while i < len(lines) and _TABLE_LINE.match(lines[i]):
                    table_lines.append(_strip_emphasis(lines[i]))
                    i += 1
                table = "\n".join(table_lines)
                chunks.append(Chunk(_with_heading(section, table), section, page_no, True))
                continue
            if not line:
                if paragraph:
                    buffer.append(" ".join(paragraph))
                    paragraph = []
            else:
                if buffer_page is None:
                    buffer_page = page_no
                paragraph.append(_strip_emphasis(line))
            i += 1
        if paragraph:
            buffer.append(" ".join(paragraph))
    flush_prose()

    # Dedup within the document (§3.5): identical chunks are stored once.
    seen: set[str] = set()
    unique: list[Chunk] = []
    for chunk in chunks:
        chunk.chunk_hash = _hash(chunk.content)
        if chunk.chunk_hash not in seen:
            seen.add(chunk.chunk_hash)
            unique.append(chunk)
    return unique


# --------------------------------------------------------------------------- indexing

def _clears_answer_cache(fn):
    """Cached answers were built from the old sources, so drop them whenever the sources change."""
    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        finally:
            answer_cache.clear()
    return wrapper


@_clears_answer_cache
def ingest_file(path: Path, source: str = "upload") -> IngestResult:
    """Index one file. Phase 1 (parse/chunk/embed) touches no DB rows; phase 2 is one transaction."""
    file_name = path.name
    if not path.is_file():
        raise IngestError(f"File not found: {path}")
    checksum = file_checksum(path)

    with get_conn() as conn:
        existing = conn.execute(
            "SELECT doc_id, file_checksum FROM documents WHERE file_name = %s", (file_name,)
        ).fetchone()
    if existing and existing["file_checksum"] == checksum:
        return IngestResult(file_name, "unchanged", existing["doc_id"])

    # ---- Phase 1: prepare in memory (§3.4) ----
    chunks = chunk_pages(parse_file(path), get_settings().chunk_size_chars, get_settings().chunk_overlap_chars)
    if not chunks:
        raise IngestError(f"No extractable text in {file_name} (scanned PDFs need OCR, not supported yet)")
    warnings = scan_chunks_for_injection(file_name, chunks) + scan_chunks_for_pii(file_name, chunks)
    try:
        vectors = embed_passages([c.content for c in chunks])
    except ModelError as exc:
        raise IngestError(str(exc)) from exc

    # ---- Phase 2: swap in one short transaction (§3.4) ----
    doc_id = existing["doc_id"] if existing else uuid.uuid4().hex
    try:
        with get_conn() as conn, conn.transaction():
            conn.execute(
                """
                INSERT INTO documents (doc_id, file_name, source, file_checksum, num_chunks)
                VALUES (%s, %s, %s, %s, %s)
                ON CONFLICT (file_name) DO UPDATE
                   SET file_checksum = EXCLUDED.file_checksum,
                       num_chunks    = EXCLUDED.num_chunks,
                       source        = EXCLUDED.source,
                       indexed_at    = now()
                """,
                (doc_id, file_name, source, checksum, len(chunks)),
            )
            conn.execute("DELETE FROM chunks WHERE doc_id = %s", (doc_id,))
            with conn.cursor() as cur:
                cur.executemany(
                    """
                    INSERT INTO chunks (doc_id, chunk_index, section, page, is_table, content, chunk_hash, embedding)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s::vector)
                    """,
                    [
                        (doc_id, i, c.section, c.page, c.is_table, c.content, c.chunk_hash, vec)
                        for i, (c, vec) in enumerate(zip(chunks, vectors))
                    ],
                )
    except (psycopg.Error, DatabaseError) as exc:
        raise IngestError(f"Database write failed for {file_name}; previous version kept: {exc}") from exc

    status = "updated" if existing else "indexed"
    log.info("ingest %s: %s (%d chunks)", file_name, status, len(chunks))
    return IngestResult(file_name, status, doc_id, len(chunks), warnings=warnings)


def scan_chunks_for_injection(file_name: str, chunks: list[Chunk]) -> list[str]:
    """Guardrails (§9): flag document text that looks like prompt injection. The document is still
    indexed (prompt isolation keeps it inert in the answer prompt) but the admin is warned."""
    warnings = []
    for chunk in chunks:
        detection = detect_injection(chunk.content)
        if detection.risk != NONE:
            where = f"page {chunk.page}" if chunk.page else f"section {chunk.section or '?'}"
            level = "possible prompt injection" if detection.risk == MALICIOUS else "suspicious instruction-like text"
            warnings.append(f"{level} in {where}: {detection.matches[0]!r}")
    if warnings:
        log.warning(json.dumps({"event": "ingest_injection_warning", "file": file_name, "warnings": warnings}))
    return warnings


def scan_chunks_for_pii(file_name: str, chunks: list[Chunk]) -> list[str]:
    """PII (§10): report personal data / secrets found in a document. Content is not changed;
    secrets and high-risk identifiers are redacted from answers at query time."""
    combined = pii.redact("\n".join(c.content for c in chunks))
    if not combined.found:
        return []
    log.warning(json.dumps({"event": "ingest_pii_warning", "file": file_name, "counts": combined.counts}))
    secrets = [k for k in combined.counts if pii.KINDS[k].category == pii.SECRET]
    level = "contains secrets/credentials" if secrets else "contains personal data"
    return [f"{level}: {pii.summarize(combined)}"]


def ingest_files(paths: list[Path], source: str = "upload") -> list[IngestResult]:
    """Index several files; one failing file does not stop the others."""
    results = []
    for path in paths:
        try:
            results.append(ingest_file(path, source))
        except (IngestError, DatabaseError) as exc:
            log.warning("ingest failed for %s: %s", path.name, exc)
            results.append(IngestResult(path.name, "failed", error=str(exc)))
    return results


@_clears_answer_cache
def delete_document(doc_id: str, remove_source_file: bool = True) -> IngestResult | None:
    with get_conn() as conn:
        row = conn.execute(
            "DELETE FROM documents WHERE doc_id = %s RETURNING file_name", (doc_id,)
        ).fetchone()
    if row is None:
        return None
    if remove_source_file:
        (get_settings().source_dir / row["file_name"]).unlink(missing_ok=True)
    return IngestResult(row["file_name"], "deleted", doc_id)


def list_documents() -> list[dict]:
    with get_conn() as conn:
        return conn.execute(
            "SELECT doc_id, file_name, source, num_chunks, created_at, indexed_at "
            "FROM documents ORDER BY file_name"
        ).fetchall()


def sync_source_dir() -> list[IngestResult]:
    """Index new/changed files in SOURCE_DIR and remove documents whose file is gone (§3.3)."""
    source_dir = get_settings().source_dir
    source_dir.mkdir(parents=True, exist_ok=True)
    files = sorted(p for p in source_dir.iterdir() if p.is_file() and p.suffix.lower() in SUPPORTED_EXTENSIONS)
    results = ingest_files(files, source="sync")
    present = {p.name for p in files}
    for doc in list_documents():
        if doc["file_name"] not in present:
            deleted = delete_document(doc["doc_id"], remove_source_file=False)
            if deleted:
                results.append(deleted)
    return results


# --------------------------------------------------------------------------- policy values (§5)

POLICY_CSV_COLUMNS = ("category", "attribute", "value")


def _norm_key(text: str) -> str:
    return re.sub(r"\s+", "_", text.strip().lower())


@_clears_answer_cache
def load_policy_values_csv(text: str) -> int:
    """Upsert rows from CSV with header: category,attribute,value[,unit][,source]. Returns row count."""
    reader = csv.DictReader(io.StringIO(text))
    header = {h.strip().lower() for h in (reader.fieldnames or [])}
    missing = [c for c in POLICY_CSV_COLUMNS if c not in header]
    if missing:
        raise IngestError(f"policy values CSV is missing columns: {', '.join(missing)}")
    rows = []
    for n, raw in enumerate(reader, start=2):
        if None in raw:  # DictReader puts surplus fields under the key None
            raise IngestError(f"policy values CSV line {n} has more fields than the header (quote values containing commas)")
        row = {(k or "").strip().lower(): (v or "").strip() for k, v in raw.items()}
        if not all(row.get(c) for c in POLICY_CSV_COLUMNS):
            raise IngestError(f"policy values CSV line {n}: category, attribute and value are required")
        rows.append((_norm_key(row["category"]), _norm_key(row["attribute"]), row["value"],
                     row.get("unit") or None, row.get("source") or None))
    if not rows:
        raise IngestError("policy values CSV has no rows")
    with get_conn() as conn, conn.transaction(), conn.cursor() as cur:
        cur.executemany(
            """
            INSERT INTO policy_values (category, attribute, value, unit, source)
            VALUES (%s, %s, %s, %s, %s)
            ON CONFLICT (category, attribute) DO UPDATE
               SET value = EXCLUDED.value, unit = EXCLUDED.unit,
                   source = EXCLUDED.source, updated_at = now()
            """,
            rows,
        )
    return len(rows)


# --------------------------------------------------------------------------- CLI

def _main(argv: list[str]) -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    if not argv:
        print(__doc__)
        return 2
    command, args = argv[0], argv[1:]
    if command == "sync":
        results = sync_source_dir()
    elif command == "files" and args:
        source_dir = get_settings().source_dir
        source_dir.mkdir(parents=True, exist_ok=True)
        targets = []
        for arg in args:
            src = Path(arg)
            dest = source_dir / safe_file_name(src.name)
            if src.resolve() != dest.resolve():
                shutil.copyfile(src, dest)
            targets.append(dest)
        results = ingest_files(targets, source="cli")
    elif command == "policy-values" and len(args) == 1:
        count = load_policy_values_csv(Path(args[0]).read_text(encoding="utf-8"))
        print(f"upserted {count} policy values")
        return 0
    else:
        print(__doc__)
        return 2
    for r in results:
        print(f"{r.status:10} {r.file_name}  chunks={r.num_chunks}" + (f"  error={r.error}" if r.error else ""))
    return 1 if any(r.status == "failed" for r in results) else 0


if __name__ == "__main__":
    sys.exit(_main(sys.argv[1:]))
