"""Canonical agent tool routes and model-facing argument descriptions."""

from dataclasses import dataclass
from typing import Literal

Tool = Literal["execute_query", "transfer_funds", "write_file"]


@dataclass(frozen=True)
class ToolDefinition:
    path: str
    arguments: dict[str, str]


TOOLS: dict[str, ToolDefinition] = {
    "execute_query": ToolDefinition("/db/query", {"sql": "string"}),
    "transfer_funds": ToolDefinition(
        "/payments/transfer",
        {
            "from_account": "string",
            "to_account": "string",
            "amount": "number or string",
            "memo": "optional string",
        },
    ),
    "write_file": ToolDefinition(
        "/files/write", {"path": "string", "content": "optional string"}
    ),
}
