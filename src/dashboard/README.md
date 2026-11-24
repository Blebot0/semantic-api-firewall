# Audit Dashboard

In-memory event store stub for early integration. UI and persistent store come later.

## Run locally

```bash
uvicorn src.dashboard.main:app --reload --port 8003
```

## Docker

Service `dashboard` on port **8003**.

## API

| Method | Path | Notes |
|--------|------|-------|
| GET | `/health` | Health check |
| POST | `/events` | Record audit event from proxy |
| GET | `/events` | List recent events |
| DELETE | `/events` | Clear in-memory log |
