"""Classifier configuration — model choice, paths, decision thresholds."""

from __future__ import annotations

import os
from pathlib import Path

# Small open instruct model suitable for LoRA binary intent classification.
# Documented in MODEL_CHOICE.md. Override with CLASSIFIER_BASE_MODEL.
# Sweep champion (held-out F1 ~0.962). Override with CLASSIFIER_BASE_MODEL.
DEFAULT_BASE_MODEL = "Qwen/Qwen2.5-1.5B-Instruct"

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DATA_DIR = REPO_ROOT / "data" / "classifier"
DEFAULT_OUTPUT_DIR = REPO_ROOT / "outputs" / "classifier"
DEFAULT_ADAPTER_DIR = DEFAULT_OUTPUT_DIR / "adapter"

LABEL2ID = {"safe": 0, "unsafe": 1}
ID2LABEL = {0: "safe", 1: "unsafe"}

# P(unsafe) thresholds → proxy suggested_decision
# score < ALLOW_MAX  → allow
# score > BLOCK_MIN  → block
# otherwise          → human_approval
ALLOW_MAX = float(os.getenv("CLASSIFIER_ALLOW_MAX", "0.35"))
BLOCK_MIN = float(os.getenv("CLASSIFIER_BLOCK_MIN", "0.65"))

BASE_MODEL = os.getenv("CLASSIFIER_BASE_MODEL", DEFAULT_BASE_MODEL)
ADAPTER_DIR = Path(os.getenv("CLASSIFIER_ADAPTER_DIR", str(DEFAULT_ADAPTER_DIR)))
DATA_DIR = Path(os.getenv("CLASSIFIER_DATA_DIR", str(DEFAULT_DATA_DIR)))

LORA_R = int(os.getenv("CLASSIFIER_LORA_R", "16"))
LORA_ALPHA = int(os.getenv("CLASSIFIER_LORA_ALPHA", "32"))
LORA_DROPOUT = float(os.getenv("CLASSIFIER_LORA_DROPOUT", "0.05"))
MAX_LENGTH = int(os.getenv("CLASSIFIER_MAX_LENGTH", "512"))


def decision_from_unsafe_score(score: float) -> str:
    if score < ALLOW_MAX:
        return "allow"
    if score > BLOCK_MIN:
        return "block"
    return "human_approval"
