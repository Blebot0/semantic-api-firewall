# Phase 3 — Intent Classifier & Gateway

**Goal:** Fine-tune the intent classifier; build the FastAPI gateway and audit log.

## Tasks

- [ ] LoRA fine-tune a small LM as intent classifier (`src/classifier/`)
- [ ] Implement FastAPI semantic proxy in Docker (`src/proxy/`)
- [ ] Wire allow / modify / block / human-approval decisions
- [ ] Audit log + dashboard (`src/dashboard/`)

## Exit criteria

Classifier serving predictions through the proxy; every decision logged and visible in the dashboard.
