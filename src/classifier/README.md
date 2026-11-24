# Intent Classifier (LoRA)

## Current status

Stub service: `/v1/predict` returns a heuristic allow/block so the proxy can integrate. Real LoRA training comes later.

```bash
pip install -r requirements.txt
uvicorn src.classifier.main:app --reload --port 8002

# For training later
pip install -r requirements-classifier.txt
```

Set `HF_TOKEN` in `.env` when downloading models (see `.env.example`).

## Docker

Service `classifier` on port **8002**.

## Stub API

| Method | Path | Response |
|--------|------|----------|
| GET | `/health` | `{status, service, mode}` |
| POST | `/v1/predict` | `{label, score, suggested_decision}` |
