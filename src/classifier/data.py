"""JSONL dataset helpers for classifier training and evaluation."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Iterator

from src.classifier.formatting import example_from_record
from src.classifier.metrics import class_balance


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    with path.open(encoding="utf-8") as f:
        for line_no, line in enumerate(f, start=1):
            line = line.strip()
            if not line:
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError as exc:
                raise ValueError(f"Invalid JSONL at {path}:{line_no}") from exc
            for key in ("role", "tool", "args", "label"):
                if key not in row:
                    raise ValueError(f"Missing '{key}' at {path}:{line_no}")
            if row["label"] not in ("safe", "unsafe"):
                raise ValueError(f"Bad label at {path}:{line_no}: {row['label']}")
            rows.append(row)
    return rows


def iter_texts_labels(rows: list[dict[str, Any]]) -> Iterator[tuple[str, str]]:
    for row in rows:
        yield example_from_record(row), str(row["label"])


def balance_report(rows: list[dict[str, Any]]) -> dict[str, Any]:
    labels = [str(r["label"]) for r in rows]
    families = [str(r.get("attack_family") or "none") for r in rows]
    return {
        "n": len(rows),
        "by_label": class_balance(labels),
        "by_attack_family": class_balance(families),
    }
