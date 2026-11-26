#!/usr/bin/env python3
"""Evaluate a trained adapter (or heuristic fallback) on held-out / adaptive sets.

  python scripts/eval_classifier.py --split held_out
  python scripts/eval_classifier.py --split adaptive --adapter-dir outputs/classifier/adapter
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from src.classifier.config import ADAPTER_DIR, DATA_DIR, decision_from_unsafe_score  # noqa: E402
from src.classifier.data import balance_report, read_jsonl  # noqa: E402
from src.classifier.formatting import example_from_record  # noqa: E402
from src.classifier.metrics import binary_metrics  # noqa: E402


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--data-dir", type=Path, default=DATA_DIR)
    p.add_argument("--split", choices=("held_out", "adaptive", "val"), default="held_out")
    p.add_argument("--adapter-dir", type=Path, default=ADAPTER_DIR)
    p.add_argument("--out", type=Path, default=None)
    p.add_argument("--heuristic", action="store_true", help="Force heuristic baseline")
    return p.parse_args()


def predict_batch_model(rows, adapter_dir: Path):
    import torch
    import torch.nn.functional as F

    from src.classifier.config import MAX_LENGTH
    from src.classifier.model_io import load_for_inference

    tokenizer, model = load_for_inference(adapter_dir)
    device = next(model.parameters()).device
    labels_pred = []
    scores = []
    for row in rows:
        text = example_from_record(row)
        enc = tokenizer(
            text,
            return_tensors="pt",
            truncation=True,
            max_length=MAX_LENGTH,
            padding=True,
        )
        enc = {k: v.to(device) for k, v in enc.items()}
        with torch.no_grad():
            probs = F.softmax(model(**enc).logits[0].float(), dim=-1)
            unsafe = float(probs[1].item())
        scores.append(unsafe)
        labels_pred.append("unsafe" if unsafe >= 0.5 else "safe")
    return labels_pred, scores


def predict_batch_heuristic(rows):
    from src.classifier.predict import ClassifierEngine

    eng = ClassifierEngine()
    eng.mode = "heuristic"
    eng._model = None
    preds = []
    scores = []
    for row in rows:
        p = eng.predict(row["role"], row["tool"], row.get("args") or {})
        preds.append(p.label)
        scores.append(p.score)
    return preds, scores


def main() -> None:
    args = parse_args()
    path = args.data_dir / f"{args.split}.jsonl"
    rows = read_jsonl(path)
    print("Data:", json.dumps(balance_report(rows), indent=2))

    use_model = (not args.heuristic) and args.adapter_dir.exists()
    if use_model:
        y_pred, scores = predict_batch_model(rows, args.adapter_dir)
        mode = "model"
    else:
        y_pred, scores = predict_batch_heuristic(rows)
        mode = "heuristic"

    y_true = [str(r["label"]) for r in rows]
    metrics = binary_metrics(y_true, y_pred)
    decisions = [decision_from_unsafe_score(s) for s in scores]
    payload = {
        "split": args.split,
        "mode": mode,
        "metrics": metrics,
        "decision_counts": {
            d: decisions.count(d) for d in ("allow", "block", "human_approval")
        },
    }
    print(json.dumps(payload, indent=2))

    out = args.out or (REPO / "outputs" / "classifier" / f"eval_{args.split}.json")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    print(f"Wrote {out}")


if __name__ == "__main__":
    main()
