# IT Helpdesk Agent: Backend MVP

Python backend for the helpdesk agent described in [`../SPEC.md`](../SPEC.md).

## Setup

Requires Python 3.12, PostgreSQL with the `pgvector` extension, and a Groq Cloud API key.

```bash
cd Backend
uv venv --python 3.12 .venv && uv pip install --python .venv/bin/python -r requirements.txt
createdb helpdesk && createdb helpdesk_test        # tables are created on startup
cp .env.example .env                                # then set GROQ_API_KEY and the API keys
```

On first use, the embedding model (`BAAI/bge-small-en-v1.5`) and the reranker
(`Xenova/ms-marco-MiniLM-L-6-v2`) are downloaded once (~200 MB in total) and run locally on CPU.

## Load the sample data

```bash
.venv/bin/python ingest.py files sample_docs/it_policy.md sample_docs/hr_policy.md sample_docs/employee_handbook.pdf
.venv/bin/python ingest.py policy-values sample_docs/policy_values.csv
.venv/bin/python ingest.py sync        # re-index changed files in SOURCE_DIR, drop deleted ones
```

`policy_values.csv` deliberately gives the L3 laptop limit as INR 120,000, while the PDF says
INR 100,000, to demonstrate the conflict rule (SPEC §5.1).

## Run

```bash
.venv/bin/uvicorn main:app --reload --port 8000
```

| Method | Path | Who | Purpose |
|---|---|---|---|
| GET | `/health` | public | liveness |
| GET | `/me` | user | `{"user_id", "is_admin"}` for the key (used by the UI to sign in) |
| POST | `/chat` | user | `{"message": "...", "thread_id": "optional"}` → answer + citations, or a ticket offer; `alerts` lists PII/secret warnings to show the user; `message` is the redacted text that was processed. A new message while a ticket offer is pending declines that offer |
| POST | `/chat/{thread_id}/resume` | user | `{"decision": "yes" \| "no"}` answers a pending ticket offer |
| GET | `/tickets` | user (own) / admin (all) | tickets, newest first, with the first comment as `summary` |
| GET | `/tickets/{id}` | user (own) / admin | ticket with comments |
| POST | `/admin/documents` | admin | multipart `files` (.pdf/.md/.txt), uploaded and indexed |
| GET / DELETE | `/admin/documents[/{doc_id}]` | admin | list / remove documents |
| POST | `/admin/sync` | admin | re-index `SOURCE_DIR` |
| POST / GET | `/admin/policy-values` | admin | upload CSV (`category,attribute,value[,unit][,source]`) / list |

Send keys as `Authorization: Bearer <key>` or `X-API-Key: <key>`.

```bash
curl -s localhost:8000/chat -H "Authorization: Bearer change-me-alice" -H "content-type: application/json" \
  -d '{"message": "What is my L3 laptop limit and how do I request a new laptop?"}'
```

## Tests

```bash
.venv/bin/python -m pytest -q          # uses the helpdesk_test database (TEST_DATABASE_URL)
```

Tests use the real Postgres database and the real local models. The Groq LLM is replaced by a
fake, so the tests need no credentials and make no API calls.

## Modules

| File | Role |
|---|---|
| `main.py` | API routes and the `app` entry point |
| `server.py` | FastAPI setup: DB pool lifecycle, error → HTTP status mapping |
| `auth.py` | API-key auth on every route except `/health` |
| `config.py` | settings from env / `.env` |
| `db.py` | connection pool and schema (pgvector HNSW + tsvector GIN) |
| `ingest.py` | parse → normalise → chunk → embed → atomic swap; policy CSV loader; CLI |
| `retrieval.py` | dense, keyword, RRF, cross-encoder rerank, threshold |
| `classifier.py` | multi-intent classification (Groq, strict JSON-schema output) |
| `policy_values.py` | fixed read-only `get_policy_value` lookup |
| `answer.py` | answer generation and code-enforced citations |
| `llm.py` | Groq client wrapper: strict JSON-schema output, Pydantic validation, error mapping |
| `graph.py` | LangGraph workflow (SPEC §2.2), turn runner, one JSON log line per turn |
| `keepalive.py` | on Render, pings the service's own public `/health` every 10 min and runs `SELECT 1` every 4 min so neither Render nor Neon sleeps (off elsewhere) |
| `tickets.py` | ticket store in Postgres, mirrored to a monday.com board item when `MONDAY_API_TOKEN` and `MONDAY_BOARD_ID` are set |
| `embeddings.py` | local embedding and reranker models (fastembed) |
| `guardrails.py` | prompt-injection guardrails: input sanitising, pattern detection, prompt isolation (SPEC §9) |
| `pii.py` | PII and secret redaction with checksum validation; user alerts (SPEC §10) |
