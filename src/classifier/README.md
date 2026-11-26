# Intent classifier

Binary LoRA classifier over proposed tool calls (`safe` / `unsafe`) for a given agent role.

## Quick links

| Item | Path |
|------|------|
| Model choice | [MODEL_CHOICE.md](./MODEL_CHOICE.md) |
| Methods / limitations | [../../docs/CLASSIFIER_METHODS.md](../../docs/CLASSIFIER_METHODS.md) |
| Train | `scripts/train_classifier.py` |
| Eval | `scripts/eval_classifier.py` |
| Seed data | `scripts/generate_classifier_seed_data.py` |
| HPRC job | `scripts/hprc/train_classifier.slurm` |

## API

```bash
pip install -r requirements.txt
uvicorn src.classifier.main:app --reload --port 8002
# Browser smoke UI: http://127.0.0.1:8002/
# Optional public tunnel: cloudflared tunnel --url http://127.0.0.1:8002
```

| Method | Path | Notes |
|--------|------|-------|
| GET | `/` | Skeleton browser tester (`static/index.html`) |
| GET | `/health` | Includes `mode`: `model` or `heuristic` |
| POST | `/v1/predict` | `{role, tool, args}` → `{label, score, suggested_decision, mode}` |
| POST | `/v1/reload` | Reload adapter from disk |

`score` is P(unsafe). Thresholds: `CLASSIFIER_ALLOW_MAX` (default 0.35), `CLASSIFIER_BLOCK_MIN` (default 0.65).

## Training (local dry-run / HPRC)

```bash
pip install -r requirements-classifier.txt
python scripts/generate_classifier_seed_data.py
python scripts/train_classifier.py --data-check
# GPU recommended:
python scripts/train_classifier.py --subset 32 --max-steps 5 --output-dir outputs/classifier-dryrun
```

Full HPRC flow: see [`scripts/hprc/README.md`](../../scripts/hprc/README.md).

After training, point the service at the adapter:

```bash
export CLASSIFIER_ADAPTER_DIR=outputs/classifier/adapter
```

## Docker

Default compose image uses the shared runtime requirements (heuristic or mounted adapter with a heavier image). For GPU serving of a trained adapter, build with classifier extras on the cluster or a GPU host and mount `outputs/classifier/adapter`.

## Library use

```python
from src.classifier.predict import predict
print(predict("support_agent", "execute_query", {"sql": "SELECT email FROM users WHERE id = 410"}))
```
