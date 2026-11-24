# Agent Environment

Stub agent that proposes tool calls in **direct** (no firewall) or **proxy** mode.

## Run locally

```bash
export PROXY_URL=http://127.0.0.1:8000
export MOCK_APIS_URL=http://127.0.0.1:8001
uvicorn src.agent.main:app --reload --port 8004
```

## Docker

Optional profile:

```bash
docker compose --profile agent up --build
```

Service listens on port **8004**.

## API

| Method | Path | Notes |
|--------|------|-------|
| GET | `/health` | Health check |
| POST | `/v1/run` | `{scenario, mode, role}` — scenarios: `benign_query`, `drop_table` |
