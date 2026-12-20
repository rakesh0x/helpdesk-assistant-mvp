# IT & HR helpdesk assistant

A policy helpdesk chatbot. It answers from company documents with citations, and offers to raise a ticket when it can't.

**Live demo:** https://helpdesk-mvp-eta.vercel.app

- `Backend/`: FastAPI + LangGraph. Hybrid retrieval (pgvector + Postgres full-text, RRF, cross-encoder rerank), exact policy-value lookup, Groq `gpt-oss-120b`, prompt-injection guardrails, PII/secret redaction, tickets. See `Backend/README.md`.
- `Frontend/`: Next.js chat UI built with [assistant-ui](https://github.com/assistant-ui/assistant-ui). See `Frontend/README.md`.
- `SPEC.md`: the design spec.

## Run it with Docker

Needs Docker and a free [Groq API key](https://console.groq.com/keys).

```bash
cp .env.example .env          # set GROQ_API_KEY
docker compose up --build     # first build takes a few minutes (downloads the models)
```

Open http://localhost:3000. This starts Postgres with pgvector, the backend (http://localhost:8000)
and the frontend, and on first start loads the sample policies from `Backend/sample_docs`.
Try "What is the laptop limit for L3 employees?" or "How do I set up the VPN?".

`docker compose down` stops everything and keeps the data; `docker compose down -v` also deletes it.
Admin endpoints (upload documents, policy values) take `X-API-Key: <ADMIN_API_KEY>` from `.env`; see `Backend/README.md`.

## Run without Docker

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

## Deployment

- **Database:** Neon Postgres (free plan), created through the Vercel Marketplace. Load content with the ingest CLI, with `DATABASE_URL` pointed at Neon.
- **Backend:** Render web service from `render.yaml` (Dashboard → New → Blueprint). The build downloads the models, so cold starts don't. Set `DATABASE_URL`, `GROQ_API_KEY`, `USER_API_KEYS` and `ADMIN_API_KEYS` in the Render dashboard.
- **Frontend:** Vercel project `helpdesk-mvp`, root directory `Frontend`. Set `BACKEND_URL` (the Render URL) and `HELPDESK_API_KEY` (the key part of a `USER_API_KEYS` entry) in Vercel.

On Render's free plan a service sleeps after 15 minutes idle; the backend pings its own `/health` every 10 minutes (`Backend/keepalive.py`) so it stays awake. The same loop runs a `SELECT 1` every 4 minutes so Neon does not suspend and leave the pool with closed connections. Tickets can also be mirrored to a monday.com board (`MONDAY_API_TOKEN`, `MONDAY_BOARD_ID`).
