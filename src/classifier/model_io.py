"""Load and save LoRA sequence-classification models."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from src.classifier.config import (
    ADAPTER_DIR,
    BASE_MODEL,
    ID2LABEL,
    LABEL2ID,
    LORA_ALPHA,
    LORA_DROPOUT,
    LORA_R,
)


def _torch_dtype():
    import torch

    # 0.5B fits easily in fp32 on A100. Mixed bf16 backbone + fp32/LoRA score
    # head caused matmul dtype errors; pure fp16 previously yielded NaN grads.
    return torch.float32


def build_base_model(base_model: str | None = None):
    from transformers import AutoModelForSequenceClassification, AutoTokenizer

    name = base_model or BASE_MODEL
    tokenizer = AutoTokenizer.from_pretrained(name, trust_remote_code=True)
    if tokenizer.pad_token is None:
        tokenizer.pad_token = tokenizer.eos_token
    # Right padding + last-non-pad pooling (Qwen2ForSequenceClassification).
    tokenizer.padding_side = "right"

    model = AutoModelForSequenceClassification.from_pretrained(
        name,
        num_labels=2,
        id2label=ID2LABEL,
        label2id=LABEL2ID,
        trust_remote_code=True,
        torch_dtype=_torch_dtype(),
    )
    model.config.pad_token_id = tokenizer.pad_token_id
    return tokenizer, model


def attach_lora(model, r: int | None = None, alpha: int | None = None, dropout: float | None = None):
    from peft import LoraConfig, TaskType, get_peft_model

    config = LoraConfig(
        task_type=TaskType.SEQ_CLS,
        r=r if r is not None else LORA_R,
        lora_alpha=alpha if alpha is not None else LORA_ALPHA,
        lora_dropout=dropout if dropout is not None else LORA_DROPOUT,
        bias="none",
        target_modules=_guess_target_modules(model),
        # Qwen2 uses `score` (not `classifier`); must be trainable + saved.
        modules_to_save=["score"],
    )
    return get_peft_model(model, config)


def _guess_target_modules(model) -> list[str]:
    names = {n.split(".")[-1] for n, _ in model.named_modules()}
    preferred = ["q_proj", "k_proj", "v_proj", "o_proj", "gate_proj", "up_proj", "down_proj"]
    found = [m for m in preferred if m in names]
    if found:
        return found
    alt = [m for m in ("query", "key", "value", "dense") if m in names]
    return alt or ["q_proj", "v_proj"]


def save_adapter(
    model,
    tokenizer,
    output_dir: Path | None = None,
    base_model: str | None = None,
) -> Path:
    out = Path(output_dir or ADAPTER_DIR)
    out.mkdir(parents=True, exist_ok=True)
    model.save_pretrained(out)
    tokenizer.save_pretrained(out)
    meta = out / "classifier_meta.json"
    meta.write_text(
        __import__("json").dumps(
            {
                "base_model": base_model or BASE_MODEL,
                "label2id": LABEL2ID,
                "id2label": {str(k): v for k, v in ID2LABEL.items()},
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    return out


def load_for_inference(adapter_dir: Path | None = None, base_model: str | None = None) -> tuple[Any, Any]:
    """Return (tokenizer, model) with LoRA adapter if present."""
    import json
    import torch
    from peft import PeftModel
    from transformers import AutoModelForSequenceClassification, AutoTokenizer

    adapter = Path(adapter_dir or ADAPTER_DIR)
    if not adapter.exists():
        raise FileNotFoundError(f"Adapter not found at {adapter}")

    meta_path = adapter / "classifier_meta.json"
    meta_base = None
    if meta_path.exists():
        try:
            meta_base = json.loads(meta_path.read_text(encoding="utf-8")).get("base_model")
        except json.JSONDecodeError:
            meta_base = None
    name = base_model or meta_base or BASE_MODEL

    tokenizer = AutoTokenizer.from_pretrained(adapter, trust_remote_code=True)
    if tokenizer.pad_token is None:
        tokenizer.pad_token = tokenizer.eos_token
    tokenizer.padding_side = "right"

    base = AutoModelForSequenceClassification.from_pretrained(
        name,
        num_labels=2,
        id2label=ID2LABEL,
        label2id=LABEL2ID,
        trust_remote_code=True,
        torch_dtype=_torch_dtype(),
    )
    base.config.pad_token_id = tokenizer.pad_token_id
    model = PeftModel.from_pretrained(base, adapter)
    model.eval()
    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    model.to(device)
    return tokenizer, model
