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
    p.add_argument("--lora-r", type=int, default=None, help="LoRA rank (default: config/env)")
    p.add_argument("--lora-alpha", type=int, default=None, help="LoRA alpha (default: 2*r or config)")
    p.add_argument("--lora-dropout", type=float, default=None, help="LoRA dropout")
    p.add_argument("--data-check", action="store_true", help="Only validate JSONL and exit")
    return p.parse_args()


def data_check(data_dir: Path) -> None:
    for name in ("train.jsonl", "val.jsonl"):
        path = data_dir / name
        if not path.exists():
            raise SystemExit(
                f"Missing {path}. Ensure Nikitha datasets are present under data/classifier/."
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
    lora_r = args.lora_r
    lora_alpha = args.lora_alpha if args.lora_alpha is not None else (2 * lora_r if lora_r else None)
    model = attach_lora(model, r=lora_r, alpha=lora_alpha, dropout=args.lora_dropout)
    model.print_trainable_parameters()
    print(
        json.dumps(
            {
                "hparams": {
                    "base_model": args.base_model,
                    "lr": args.lr,
                    "epochs": args.epochs,
                    "batch_size": args.batch_size,
                    "lora_r": lora_r,
                    "lora_alpha": lora_alpha,
                    "lora_dropout": args.lora_dropout,
                    "output_dir": str(args.output_dir),
                }
            }
        )
    )

    # Trainer expects the key `labels` (plural). `label` alone is dropped by the
    # default padding collator, which yields NaN/zero loss and a dead score head.
    def to_hf(rows: list[dict]) -> Dataset:
        texts = [example_from_record(r) for r in rows]
        labels = [LABEL2ID[str(r["label"])] for r in rows]
        ds = Dataset.from_dict({"text": texts, "labels": labels})

        def tok(batch):
            enc = tokenizer(
                batch["text"],
                truncation=True,
                max_length=MAX_LENGTH,
            )
            enc["labels"] = batch["labels"]
            return enc

        return ds.map(tok, batched=True, remove_columns=["text"])

    train_ds = to_hf(train_rows)
    val_ds = to_hf(val_rows)

    # tokenizer.pad drops non-tokenizer keys; keep labels explicitly.
    pad_collator = DataCollatorWithPadding(tokenizer=tokenizer)

    def collator(features: list[dict]):
        labels = [int(f.pop("labels")) for f in features]
        batch = pad_collator(features)
        batch["labels"] = torch.tensor(labels, dtype=torch.long)
        return batch

    # Sanity: one forward with labels must return a finite loss before Trainer.
    sample = collator([dict(train_ds[i]) for i in range(min(2, len(train_ds)))])
    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    model.to(device)
    sample = {k: v.to(device) for k, v in sample.items()}
    probe = model(**sample)
    probe_loss = float(probe.loss.detach().float().cpu()) if probe.loss is not None else None
    print(f"Probe batch loss (must be finite): {probe_loss}")
    if probe_loss is None or probe_loss != probe_loss:  # NaN check
        raise SystemExit("Probe loss is missing/NaN — refusing to train.")
    print("Probe logits:", probe.logits.detach().float().cpu().tolist())

    out = args.output_dir
    out.mkdir(parents=True, exist_ok=True)
    # Full fp32 — model is small; avoids bf16/fp16 score-head NaNs and dtype mismatches.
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
        metric_for_best_model="eval_f1_unsafe",
        greater_is_better=True,
        fp16=False,
        bf16=False,
        max_grad_norm=1.0,
        report_to=[],
        remove_unused_columns=False,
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
        processing_class=tokenizer,
        compute_metrics=compute_metrics,
    )
    trainer.train()
    metrics = trainer.evaluate()
    print("Eval:", json.dumps(metrics, indent=2))
    (out / "val_metrics.json").write_text(json.dumps(metrics, indent=2) + "\n", encoding="utf-8")

    adapter = save_adapter(model, tokenizer, out / "adapter", base_model=args.base_model)
    print(f"Saved adapter → {adapter}")


if __name__ == "__main__":
    main()
