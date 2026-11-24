#!/usr/bin/env python3
"""LoRA fine-tune the intent classifier on JSONL data.

Examples:
  # Validate data + formatting only (no GPU download required for --data-check)
  python scripts/train_classifier.py --data-check

  # Short dry-run (downloads base model; use a GPU box / HPRC)
  python scripts/train_classifier.py --subset 32 --max-steps 5 --output-dir outputs/classifier-dryrun

  # Full train (HPRC)
  python scripts/train_classifier.py --output-dir outputs/classifier
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from src.classifier.config import (  # noqa: E402
    BASE_MODEL,
    DATA_DIR,
    DEFAULT_OUTPUT_DIR,
    LABEL2ID,
    MAX_LENGTH,
)
from src.classifier.data import balance_report, read_jsonl  # noqa: E402
from src.classifier.formatting import example_from_record  # noqa: E402


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--data-dir", type=Path, default=DATA_DIR)
    p.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    p.add_argument("--base-model", type=str, default=BASE_MODEL)
    p.add_argument("--subset", type=int, default=0, help="If >0, truncate train/val for dry-run")
    p.add_argument("--max-steps", type=int, default=0, help="If >0, cap trainer max_steps")
    p.add_argument("--epochs", type=float, default=3.0)
    p.add_argument("--batch-size", type=int, default=4)
    p.add_argument("--lr", type=float, default=2e-4)
    p.add_argument("--data-check", action="store_true", help="Only validate JSONL and exit")
    return p.parse_args()


def data_check(data_dir: Path) -> None:
    for name in ("train.jsonl", "val.jsonl"):
        path = data_dir / name
        if not path.exists():
            raise SystemExit(
                f"Missing {path}. Run: python scripts/generate_classifier_seed_data.py"
            )
        rows = read_jsonl(path)
        report = balance_report(rows)
        print(f"=== {name} ===")
        print(json.dumps(report, indent=2))
        print("sample text:", example_from_record(rows[0])[:200], "...")
    print("Data check OK.")


def main() -> None:
    args = parse_args()
    if args.data_check:
        data_check(args.data_dir)
        return

    import torch
    from datasets import Dataset
    from transformers import (
        AutoTokenizer,
        DataCollatorWithPadding,
        Trainer,
        TrainingArguments,
    )

    from src.classifier.metrics import binary_metrics
    from src.classifier.model_io import attach_lora, build_base_model, save_adapter

    train_rows = read_jsonl(args.data_dir / "train.jsonl")
    val_rows = read_jsonl(args.data_dir / "val.jsonl")
    if args.subset > 0:
        train_rows = train_rows[: args.subset]
        val_rows = val_rows[: max(8, args.subset // 4)]

    print("Train balance:", balance_report(train_rows))
    print("Val balance:", balance_report(val_rows))

    tokenizer, model = build_base_model(args.base_model)
    model = attach_lora(model)
    model.print_trainable_parameters()

    def to_hf(rows: list[dict]) -> Dataset:
        texts = [example_from_record(r) for r in rows]
        labels = [LABEL2ID[str(r["label"])] for r in rows]
        ds = Dataset.from_dict({"text": texts, "label": labels})

        def tok(batch):
            return tokenizer(
                batch["text"],
                truncation=True,
                max_length=MAX_LENGTH,
            )

        return ds.map(tok, batched=True, remove_columns=["text"])

    train_ds = to_hf(train_rows)
    val_ds = to_hf(val_rows)
    collator = DataCollatorWithPadding(tokenizer=tokenizer)

    out = args.output_dir
    out.mkdir(parents=True, exist_ok=True)
    # A100: prefer bf16. fp16 + LoRA hits GradScaler "unscale FP16 gradients".
    use_bf16 = torch.cuda.is_available() and torch.cuda.is_bf16_supported()
    targs = TrainingArguments(
        output_dir=str(out / "runs"),
        learning_rate=args.lr,
        per_device_train_batch_size=args.batch_size,
        per_device_eval_batch_size=args.batch_size,
        num_train_epochs=args.epochs,
        eval_strategy="epoch",
        save_strategy="epoch",
        logging_steps=10,
        load_best_model_at_end=True,
        metric_for_best_model="eval_loss",
        fp16=False,
        bf16=use_bf16,
        report_to=[],
        max_steps=args.max_steps if args.max_steps > 0 else -1,
    )

    def compute_metrics(eval_pred):
        logits, labels = eval_pred
        import numpy as np

        preds = np.argmax(logits, axis=-1)
        id2 = {0: "safe", 1: "unsafe"}
        y_true = [id2[int(x)] for x in labels]
        y_pred = [id2[int(x)] for x in preds]
        return binary_metrics(y_true, y_pred)

    trainer = Trainer(
        model=model,
        args=targs,
        train_dataset=train_ds,
        eval_dataset=val_ds,
        data_collator=collator,
        tokenizer=tokenizer,
        compute_metrics=compute_metrics,
    )
    trainer.train()
    metrics = trainer.evaluate()
    print("Eval:", json.dumps(metrics, indent=2))
    (out / "val_metrics.json").write_text(json.dumps(metrics, indent=2) + "\n", encoding="utf-8")

    adapter = save_adapter(model, tokenizer, out / "adapter")
    print(f"Saved adapter → {adapter}")


if __name__ == "__main__":
    main()
