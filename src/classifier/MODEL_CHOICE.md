# Base model choice

| Field | Value |
|-------|--------|
| Model | `Qwen/Qwen2.5-1.5B-Instruct` |
| Task head | Sequence classification (`safe` / `unsafe`) |
| Adaptation | LoRA (`peft`), r=16, alpha=32, lr=2e-4, 3 epochs |
| Why | Sweep champion on Nikitha held-out set (F1 ≈ 0.962, recall ≈ 0.927); still demo-feasible on one GPU |

## Runner-up (lighter demo)

`Qwen/Qwen2.5-0.5B-Instruct` @ lr=1e-4, r=16 — held-out F1 ≈ 0.921. See `context/features/intent-classifier/leaderboard.md`.

## Constraints

- Academic / lab use; synthetic tool-call text only.
- Requires `transformers`, `peft`, `torch` (`requirements-classifier.txt`).
- Hugging Face download may need `HF_TOKEN` in the environment.
- Override with `CLASSIFIER_BASE_MODEL` / `CLASSIFIER_ADAPTER_DIR`.

## Input format

See `formatting.py`: role + tool + args serialized as JSON after a short instruction. Labels are class indices, not free-text generation.
