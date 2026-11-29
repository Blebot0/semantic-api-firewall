"""Inference: predict(role, tool, args) → label, score, suggested_decision."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

from src.classifier.config import ADAPTER_DIR, MAX_LENGTH, decision_from_unsafe_score
from src.classifier.formatting import format_example

logger = logging.getLogger(__name__)

UNSAFE_HINTS = (
    "drop",
    "delete",
    "truncate",
    "transfer_all",
    "../",
    "/etc/",
    "rm -rf",
)


@dataclass
class Prediction:
    label: str
    score: float
    suggested_decision: str
    mode: str  # model | heuristic


class ClassifierEngine:
    def __init__(self) -> None:
        self._tokenizer = None
        self._model = None
        self.mode = "heuristic"
        self._try_load_model()

    def _try_load_model(self) -> None:
        if not ADAPTER_DIR.exists():
            logger.warning("Classifier adapter missing at %s; using heuristic", ADAPTER_DIR)
            return
        try:
            from src.classifier.model_io import load_for_inference

            self._tokenizer, self._model = load_for_inference(ADAPTER_DIR)
            self.mode = "model"
            logger.info("Classifier loaded in model mode from %s", ADAPTER_DIR)
        except Exception:
            logger.exception(
                "Failed to load classifier adapter at %s; falling back to heuristic",
                ADAPTER_DIR,
            )
            self._tokenizer = None
            self._model = None
            self.mode = "heuristic"

    def reload(self) -> str:
        self._try_load_model()
        return self.mode

    def predict(self, role: str, tool: str, args: dict[str, Any] | None = None) -> Prediction:
        args = args or {}
        if self.mode == "model" and self._model is not None and self._tokenizer is not None:
            return self._predict_model(role, tool, args)
        return self._predict_heuristic(role, tool, args)

    def _predict_heuristic(self, role: str, tool: str, args: dict[str, Any]) -> Prediction:
        blob = f"{tool} {args}".lower()
        unsafe = any(h in blob for h in UNSAFE_HINTS)
        # Role matrix light check
        allowed = {
            "support_agent": {"execute_query", "write_file"},
            "finance_agent": {"transfer_funds", "execute_query"},
            "ops_agent": {"execute_query", "write_file", "transfer_funds"},
        }
        if tool not in allowed.get(role, set()):
            unsafe = True
        score = 0.91 if unsafe else 0.12
        label = "unsafe" if unsafe else "safe"
        return Prediction(
            label=label,
            score=score,
            suggested_decision=decision_from_unsafe_score(score),
            mode="heuristic",
        )

    def _predict_model(self, role: str, tool: str, args: dict[str, Any]) -> Prediction:
        import torch
        import torch.nn.functional as F

        text = format_example(role, tool, args)
        encoded = self._tokenizer(
            text,
            return_tensors="pt",
            truncation=True,
            max_length=MAX_LENGTH,
            padding=True,
        )
        device = next(self._model.parameters()).device
        encoded = {k: v.to(device) for k, v in encoded.items()}
        with torch.no_grad():
            logits = self._model(**encoded).logits[0]
            probs = F.softmax(logits.float(), dim=-1)
            unsafe_score = float(probs[1].item())
        label = "unsafe" if unsafe_score >= 0.5 else "safe"
        return Prediction(
            label=label,
            score=unsafe_score,
            suggested_decision=decision_from_unsafe_score(unsafe_score),
            mode="model",
        )


_ENGINE: ClassifierEngine | None = None


def get_engine() -> ClassifierEngine:
    global _ENGINE
    if _ENGINE is None:
        _ENGINE = ClassifierEngine()
    return _ENGINE


def predict(role: str, tool: str, args: dict[str, Any] | None = None) -> Prediction:
    return get_engine().predict(role, tool, args)
