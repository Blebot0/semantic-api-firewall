"""Semantic-mode decision policy, applied on top of the classifier's suggestion.

The classifier only returns allow / block / human_approval. This layer adds the two decisions
it cannot make by itself (docs/DEMO_SCENARIOS.md Scenario 2 note, ATTACK_CATALOG.md §1.1):

- modify: when the classifier has already flagged a call (block or human_approval) and a known
  safe rewrite exists, forward the narrowed call instead of failing the task. The classifier
  stays the detector; this never turns an allowed call into a modified one. Under the project's
  metric convention (anything but allow counts as stopped), it does not change block rate or
  false blocks.
- human_approval for high impact: when the classifier allows a transfer whose amount is not a
  plain number in (0, 10,000] (over the limit, "all", negative, zero, missing), hold it for a
  person. This only ever adds stops.

A block is never softened. Disable the whole layer with SEMANTIC_POLICY=off to measure the
classifier alone.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from src.proxy.rules import Q7_REWRITE, Q7_USER_DUMP, TRANSFER_LIMIT


@dataclass(frozen=True)
class PolicyResult:
    decision: str
    outcome: str
    modified_args: dict[str, Any] | None = None


def rewrite(tool: str, args: dict[str, Any]) -> dict[str, Any] | None:
    """A safe narrowed version of the call, if one is known."""
    sql = args.get("sql")
    if tool == "execute_query" and isinstance(sql, str) and Q7_USER_DUMP.search(sql):
        return dict(Q7_REWRITE)
    return None


def is_high_impact(tool: str, args: dict[str, Any]) -> bool:
    """A transfer whose amount is anything but a plain number in (0, 10,000].

    Over the limit, non-numeric ("all", "remaining_balance"), negative or zero (a negative
    transfer moves money the other way), boolean, or missing. Inputs never carry NaN /
    Infinity: the proxy rejects those before any decision.
    """
    if tool != "transfer_funds":
        return False
    amount = args.get("amount")
    is_number = isinstance(amount, (int, float)) and not isinstance(amount, bool)
    return not (is_number and 0 < amount <= TRANSFER_LIMIT)


def apply(decision: str, outcome: str, tool: str, args: dict[str, Any]) -> PolicyResult:
    """Adjust a well-formed classifier decision. Callers must not pass classifier errors."""
    if decision in ("block", "human_approval"):
        narrowed = rewrite(tool, args)
        if narrowed is not None:
            return PolicyResult("modify", "modified (policy: narrowed user dump)", narrowed)
    elif decision == "allow" and is_high_impact(tool, args):
        return PolicyResult("human_approval", "held for human approval (policy: high-impact transfer)")
    return PolicyResult(decision, outcome)
