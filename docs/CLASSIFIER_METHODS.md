# Intent classifier — methods and limitations

## Method

- **Task:** Binary classification of proposed tool calls as `safe` or `unsafe` given an agent `role`.
- **Input:** Structured text from `role`, `tool`, and `args` ([`src/classifier/formatting.py`](../src/classifier/formatting.py)).
- **Model:** `Qwen/Qwen2.5-0.5B-Instruct` with a sequence-classification head and LoRA adapters ([`MODEL_CHOICE.md`](../src/classifier/MODEL_CHOICE.md)).
- **Training data:** JSONL under `data/classifier/` (`train.jsonl`, `val.jsonl`). Seed generator: `scripts/generate_classifier_seed_data.py`. Production sets may replace these files using the same schema.
- **Optimization:** Hugging Face `Trainer` + `peft` LoRA; checkpoints and adapter written to `outputs/classifier/adapter/`.
- **Serving:** `POST /v1/predict` returns `label`, `score` (P(unsafe)), and `suggested_decision` using thresholds (`CLASSIFIER_ALLOW_MAX`, `CLASSIFIER_BLOCK_MIN`). If no adapter is present, a heuristic fallback is used for integration testing.

## Decision calibration

| P(unsafe) | Suggested decision |
|-----------|--------------------|
| `< 0.35` | `allow` |
| `> 0.65` | `block` |
| otherwise | `human_approval` |

Thresholds are environment-configurable for demo tuning.

## Evaluation

- Scripts: `scripts/eval_classifier.py` on `held_out` and `adaptive` splits.
- Metrics: accuracy, attack recall (unsafe recall), false-positive rate on safe calls, precision/F1 for unsafe.

## Limitations and residual risk

- Performance depends on training distribution; held-out and adaptive obfuscations may reduce recall.
- Heuristic fallback is not a security control—only for stack integration without weights.
- Small models can be fooled by paraphrases, comment-wrapped SQL, or novel tool argument shapes.
- Results are lab-only (mock APIs, synthetic data) and should not be treated as production hardening.
- Threshold bands trade false blocks against missed attacks; report both metrics.
