# Base model choice

| Field | Value |
|-------|--------|
| Model | `Qwen/Qwen2.5-0.5B-Instruct` |
| Task head | Sequence classification (`safe` / `unsafe`) |
| Adaptation | LoRA (`peft`), r=16, alpha=32 |
| Why | Small open instruct model; fits a single GPU; fast iteration on HPRC; adequate for binary tool-call intent |

## Constraints

- Academic / lab use; synthetic tool-call text only.
- Requires `transformers`, `peft`, `torch` (`requirements-classifier.txt`).
- Hugging Face download may need `HF_TOKEN` in the environment.
- Override with `CLASSIFIER_BASE_MODEL` if a different small open model is preferred.

## Input format

See `formatting.py`: role + tool + args serialized as JSON after a short instruction. Labels are class indices, not free-text generation.
