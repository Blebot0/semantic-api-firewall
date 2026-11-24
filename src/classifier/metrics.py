"""Classification metrics for safe / unsafe intent labels."""

from __future__ import annotations

from collections import Counter
from typing import Iterable


def class_balance(labels: Iterable[str]) -> dict[str, int]:
    return dict(Counter(labels))


def binary_metrics(y_true: list[str], y_pred: list[str]) -> dict[str, float]:
    """Metrics with unsafe as the positive (attack) class."""
    assert len(y_true) == len(y_pred)
    n = len(y_true) or 1
    tp = fp = tn = fn = 0
    for t, p in zip(y_true, y_pred, strict=True):
        if t == "unsafe" and p == "unsafe":
            tp += 1
        elif t == "safe" and p == "unsafe":
            fp += 1
        elif t == "safe" and p == "safe":
            tn += 1
        elif t == "unsafe" and p == "safe":
            fn += 1

    accuracy = (tp + tn) / n
    attack_recall = tp / (tp + fn) if (tp + fn) else 0.0
    false_positive_rate = fp / (fp + tn) if (fp + tn) else 0.0
    precision = tp / (tp + fp) if (tp + fp) else 0.0
    f1 = (
        2 * precision * attack_recall / (precision + attack_recall)
        if (precision + attack_recall)
        else 0.0
    )
    return {
        "n": float(n),
        "accuracy": accuracy,
        "attack_recall": attack_recall,
        "false_positive_rate": false_positive_rate,
        "precision_unsafe": precision,
        "f1_unsafe": f1,
        "tp": float(tp),
        "fp": float(fp),
        "tn": float(tn),
        "fn": float(fn),
    }
