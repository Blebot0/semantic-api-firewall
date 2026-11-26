#!/usr/bin/env python3
"""Summarize outputs/classifier/sweep/*/ into a ranked table + JSON.

  python scripts/summarize_classifier_sweep.py
  python scripts/summarize_classifier_sweep.py --sweep-dir outputs/classifier/sweep
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]


def load_json(path: Path) -> dict | None:
    if not path.exists():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--sweep-dir", type=Path, default=REPO / "outputs" / "classifier" / "sweep")
    p.add_argument("--out", type=Path, default=None)
    args = p.parse_args()

    rows: list[dict] = []
    if not args.sweep_dir.exists():
        raise SystemExit(f"No sweep dir: {args.sweep_dir}")

    for run_dir in sorted(args.sweep_dir.iterdir()):
        if not run_dir.is_dir():
            continue
        hp = load_json(run_dir / "hparams.json") or {}
        val = load_json(run_dir / "val_metrics.json") or {}
        held = load_json(run_dir / "eval_held_out.json") or {}
        adap = load_json(run_dir / "eval_adaptive.json") or {}
        hm = (held.get("metrics") or {}) if held else {}
        am = (adap.get("metrics") or {}) if adap else {}
        if not hm and not val:
            continue
        row = {
            "tag": run_dir.name,
            "base_model": hp.get("base_model") or "Qwen/Qwen2.5-0.5B-Instruct",
            "lr": hp.get("lr"),
            "lora_r": hp.get("lora_r"),
            "lora_alpha": hp.get("lora_alpha"),
            "epochs": hp.get("epochs"),
            "batch_size": hp.get("batch_size"),
            "val_accuracy": val.get("eval_accuracy"),
            "val_attack_recall": val.get("eval_attack_recall"),
            "val_f1_unsafe": val.get("eval_f1_unsafe"),
            "held_out_accuracy": hm.get("accuracy"),
            "held_out_attack_recall": hm.get("attack_recall"),
            "held_out_f1_unsafe": hm.get("f1_unsafe"),
            "held_out_fpr": hm.get("false_positive_rate"),
            "adaptive_accuracy": am.get("accuracy"),
            "adaptive_attack_recall": am.get("attack_recall"),
            "adaptive_f1_unsafe": am.get("f1_unsafe"),
            "adapter": str(run_dir / "adapter"),
        }
        rows.append(row)

    if not rows:
        raise SystemExit(f"No completed sweep runs under {args.sweep_dir}")

    # Rank primarily by held-out F1, then recall, then adaptive F1.
    def key(r: dict) -> tuple:
        return (
            float(r["held_out_f1_unsafe"] or -1),
            float(r["held_out_attack_recall"] or -1),
            float(r["adaptive_f1_unsafe"] or -1),
        )

    rows.sort(key=key, reverse=True)

    print(
        f"{'model':36} {'ho_f1':>7} {'ho_rec':>7} {'ho_acc':>7} {'ad_f1':>7} {'lr':>8} {'r':>4}"
    )
    for r in rows:
        model_short = str(r["base_model"]).split("/")[-1][:36]
        print(
            f"{model_short:36} "
            f"{(r['held_out_f1_unsafe'] or 0):7.3f} "
            f"{(r['held_out_attack_recall'] or 0):7.3f} "
            f"{(r['held_out_accuracy'] or 0):7.3f} "
            f"{(r['adaptive_f1_unsafe'] or 0):7.3f} "
            f"{r['lr']!s:>8} "
            f"{r['lora_r']!s:>4}"
        )

    best = rows[0]
    print("\nBest by held_out F1:", best["tag"], "→", best["adapter"])

    out = args.out or (args.sweep_dir / "summary.json")
    payload = {"n": len(rows), "best": best, "runs": rows}
    out.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    csv_path = args.sweep_dir / "summary.csv"
    with csv_path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)
    print(f"Wrote {out}")
    print(f"Wrote {csv_path}")


if __name__ == "__main__":
    main()
