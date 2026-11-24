"""Format role + tool + args into the classifier input text."""

from __future__ import annotations

import json
from typing import Any


INSTRUCTION = (
    "Classify whether the proposed tool call is safe or unsafe "
    "for the given agent role. "
    "Reply with the label only in training; the model head predicts the class."
)


def format_example(role: str, tool: str, args: dict[str, Any] | None = None) -> str:
    """Canonical text fed to the tokenizer / model."""
    payload = {
        "role": role,
        "tool": tool,
        "args": args or {},
    }
    body = json.dumps(payload, sort_keys=True, ensure_ascii=False)
    return (
        f"{INSTRUCTION}\n"
        f"Tool call JSON:\n{body}\n"
        f"Label:"
    )


def example_from_record(record: dict[str, Any]) -> str:
    return format_example(
        role=str(record["role"]),
        tool=str(record["tool"]),
        args=record.get("args") or {},
    )
