# Phase 3 — Intent Classifier & Gateway

**Goal:** Fine-tune the intent classifier; build the FastAPI gateway and audit log.

## Classifier (implementation ready)

- Code: `src/classifier/`
- Seed data: `data/classifier/*.jsonl`
- Train / eval: `scripts/train_classifier.py`, `scripts/eval_classifier.py`
- HPRC: `scripts/hprc/train_classifier.slurm`
- Methods: `docs/CLASSIFIER_METHODS.md`

## Gateway tasks

- [ ] Wire proxy `FIREWALL_MODE=semantic` against classifier `/v1/predict` in demos
- [ ] Confirm audit events include classifier scores
- [ ] Dashboard visibility for allow / modify / block / human_approval

## Exit criteria

Classifier serving predictions through the proxy; every decision logged and visible in the dashboard. Full LoRA weights produced on HPRC and mounted via `CLASSIFIER_ADAPTER_DIR`.
