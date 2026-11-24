# Semantic Proxy Gateway

FastAPI gateway between the agent and tools.

## Run locally

```bash
export MOCK_APIS_URL=http://127.0.0.1:8001
export CLASSIFIER_URL=http://127.0.0.1:8002
export DASHBOARD_URL=http://127.0.0.1:8003
export FIREWALL_MODE=passthrough
uvicorn src.proxy.main:app --reload --port 8000
```

## Docker

Service `proxy` on port **8000**. Depends on healthy `mock_apis`, `classifier`, and `dashboard`.

## Modes (`FIREWALL_MODE`)

| Mode | Behavior |
|------|----------|
| `passthrough` | Allow all (default stub) |
| `rule` | Block DROP / `..` heuristics |
| `semantic` | Call classifier `/v1/predict` |

## API

| Method | Path |
|--------|------|
| GET | `/health` |
| POST | `/v1/tool_call` |
