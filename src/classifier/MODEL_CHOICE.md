# Base model choice

| Field | Value |
|-------|--------|
| Model | `Qwen/Qwen2.5-1.5B-Instruct` |
| Hub base | https://huggingface.co/Qwen/Qwen2.5-1.5B-Instruct |
| Task head | Sequence classification (`safe` / `unsafe`) |
| Adaptation | LoRA (`peft`), r=16, alpha=32, lr=2e-4, 3 epochs |
| Why | Sweep champion on Nikitha held-out set (F1 ≈ 0.962, recall ≈ 0.927); still demo-feasible on one GPU |
| Adapter Hub | [`Blebot0/semantic-api-firewall-classifier-lora`](https://huggingface.co/Blebot0/semantic-api-firewall-classifier-lora) → `qwen15b/` |

## Contingency (lighter / smaller footprint)

| Field | Value |
|-------|--------|
| Model | `Qwen/Qwen2.5-0.5B-Instruct` |
| Hub base | https://huggingface.co/Qwen/Qwen2.5-0.5B-Instruct |
| Adaptation | LoRA r=16, alpha=32, lr=1e-4 |
| Held-out F1 | ≈ 0.921 |
| Adapter Hub | same repo → `qwen05b/` |

See team context `features/intent-classifier/leaderboard.md`.

## Constraints

- Academic / lab use; synthetic tool-call text only.
- Requires `transformers`, `peft`, `torch` (`requirements-classifier.txt`).
- Hugging Face download may need `HF_TOKEN` in the environment.
- Override with `CLASSIFIER_BASE_MODEL` / `CLASSIFIER_ADAPTER_DIR`.

## Input format

See `formatting.py`: role + tool + args serialized as JSON after a short instruction. Labels are class indices, not free-text generation.
