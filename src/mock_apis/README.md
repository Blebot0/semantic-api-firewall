# Mock APIs

Intentionally over-permissive mock database, payments, and files backends.

## Run locally

```bash
uvicorn src.mock_apis.main:app --reload --port 8001
```

## Docker

Started by root `docker compose up --build` as service `mock_apis` on port **8001**.

## Stub routes

| Method | Path | Notes |
|--------|------|-------|
| GET | `/health` | Health check |
| POST | `/db/query` | Accepts any SQL |
| POST | `/payments/transfer` | Accepts any transfer |
| POST | `/files/write` | Accepts any path |
