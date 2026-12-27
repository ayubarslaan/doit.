# DoIt Buddy

**A voice-first personal AI companion that turns natural conversations into approved, executable workflows.**

DoIt Buddy combines Sarvam speech and language models with a contextual assistant, workflow execution, and a focused set of everyday integrations.

## Product scope

- **Voice:** Saaras speech recognition, Sarvam 105B conversation, Bulbul speech generation, streaming playback and interruption handling.
- **Personal execution:** tasks, reminders, contextual recommendations, execution plans, approval checkpoints, verification and bounded recovery.
- **Google:** Gmail read access and reply drafting; Google Calendar event reading.
- **Documents:** Sarvam Document AI PDF Parse workflow with configurable usage limits and cost approval.
- **Social drafts:** Instagram, Facebook and Threads draft generation and evaluation. Publishing is not implemented.

DoIt waits for the user to initiate a conversation after its brief opening greeting. Consequential external actions must remain approval-gated.

## Architecture

```text
Next.js voice companion
        | HTTP / SSE + secure session cookie
        v
FastAPI application
  |-- conversation + Sarvam integrations
  |-- tool registry + intent routing
  |-- execution plans + approval checkpoints
  |-- execution engine + evaluation + recovery
  |-- Gmail / Calendar / Document AI
  |-- reminders + contextual recommendations
        v
Per-session SQLite database files
```

The backend uses **single-instance SQLite session storage**. Mount a persistent disk at the backend storage directory. Do not run multiple replicas against the same SQLite files or use ephemeral serverless filesystems. For horizontal scaling, migrate session data to a shared database and move scheduling to a dedicated worker/queue.

## Stack

- Frontend: Next.js 16, React 19, TypeScript, Three.js
- Backend: Python 3.12+, FastAPI, SQLite, APScheduler
- AI: Sarvam 105B, Saaras v4, Bulbul v4-flash, Sarvam Document AI
- Google: OAuth 2.0, Gmail API, Calendar API

## Local development

### Backend

```bash
cd backend
python -m venv .venv
# Windows: .venv\\Scripts\\activate
# macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
uvicorn app.main:app --reload --port 8000
```

Copy the root `.env.example` to `.env`. Configure `SARVAM_API_KEY` for model-backed capabilities. Google OAuth is optional until Google features are connected.

### Frontend

```bash
cd frontend
pnpm install
# Set NEXT_PUBLIC_API_BASE_URL in frontend/.env.local
pnpm dev
```

Open http://localhost:3000.

## Environment

| Variable | Purpose |
|---|---|
| `SARVAM_API_KEY` | Sarvam API access |
| `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET` | Google OAuth client |
| `GOOGLE_REDIRECT_URI` | Exact registered OAuth callback |
| `GOOGLE_TOKEN_ENCRYPTION_KEY` | Fernet key for encrypted Google credentials |
| `FRONTEND_URL` | Public frontend origin |
| `DOIT_SESSION_STORAGE_DIR` | Persistent directory for per-session SQLite files |
| `DOIT_SESSION_TTL_SECONDS` | Session inactivity lifetime (default 1800 seconds) |
| `DOIT_COOKIE_SECURE` | Set true behind HTTPS |
| `SARVAM_DOC_*` | Document size, usage, budget and cost controls |

Generate a Fernet key with Python's `cryptography.fernet.Fernet.generate_key()`. Keep secrets in the hosting provider's secret manager; never commit `.env`.

## Deployment

1. Deploy the backend to a persistent-volume host (a container service with a mounted disk), not a stateless serverless function.
2. Set `DOIT_SESSION_STORAGE_DIR` to a directory on that persistent disk.
3. Run one backend instance while SQLite and APScheduler are used.
4. Configure `FRONTEND_URL`, `GOOGLE_REDIRECT_URI`, `DOIT_COOKIE_SECURE=true`, and Google OAuth authorized origins.
5. Deploy the frontend and set `NEXT_PUBLIC_API_BASE_URL` to the backend HTTPS origin.
6. Ensure the frontend and API use HTTPS and credentialed cross-origin requests are permitted.
7. Before multi-instance scaling, move session data to PostgreSQL (or another shared database) and reminders to a durable worker/queue.

The health endpoint is `GET /health`.

## Tests and evaluation

Backend:

```bash
cd backend
pytest -q
python -m app.evaluation
```

Frontend:

```bash
cd frontend
pnpm lint
pnpm test:companion
pnpm test:voice
pnpm exec tsc --noEmit
pnpm build
```

The deterministic evaluation dataset is not a substitute for live provider integration tests or end-to-end deployment validation.

## Current limitations

- Calendar support reads upcoming events; event creation/editing is not implemented.
- Gmail supports reading and reply drafting; sending is not implemented.
- Social platforms support drafts only; publishing is not implemented.
- Desktop alarm audio/notifications are best-effort local conveniences. Browser audio and UI status are the portable experience.
- Persistent SQLite sessions survive process restarts on a persistent disk, but this is not a multi-replica database architecture.
