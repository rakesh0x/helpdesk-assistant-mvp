# IT & HR helpdesk assistant

A policy helpdesk chatbot. It answers from company documents with citations, and offers to raise a ticket when it can't.

- `Backend/`: FastAPI + LangGraph. Hybrid retrieval (pgvector + Postgres full-text, RRF, cross-encoder rerank), exact policy-value lookup, Groq `gpt-oss-120b`, prompt-injection guardrails, PII/secret redaction, tickets. See `Backend/README.md`.
- `Frontend/`: Next.js chat UI built with [assistant-ui](https://github.com/assistant-ui/assistant-ui). See `Frontend/README.md`.
- `SPEC.md`: the design spec.

## Quick start

```bash
# backend
cd Backend
python3.12 -m venv .venv && .venv/bin/pip install -r requirements.txt
cp .env.example .env          # set GROQ_API_KEY and USER_API_KEYS
.venv/bin/python ingest.py files sample_docs/*.md sample_docs/*.pdf
.venv/bin/python ingest.py policy-values sample_docs/policy_values.csv
.venv/bin/uvicorn main:app --port 8000 --reload

# frontend (new terminal)
cd Frontend
npm install
cp .env.example .env.local    # HELPDESK_API_KEY = the key part of a USER_API_KEYS entry
npm run dev                   # http://localhost:3000
```

Requires PostgreSQL with the `pgvector` extension, and a `helpdesk` database.
