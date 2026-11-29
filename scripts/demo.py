#!/usr/bin/env python3
"""Send the demo scenarios to a running proxy and check each decision against the expected one.

Calls come from the JSON blocks in docs/DEMO_SCENARIOS.md (single source of truth). The proxy's
mode is read from its /health, so run this once per mode (scripts/demo.sh does that for you):

  python scripts/demo.py                 # proxy :8000, mock APIs :8001
  python scripts/demo.py --proxy-url http://proxy:8000 --mock-url http://mock_apis:8001

Before each scenario the mock backend is reset (POST /reset), so every call starts from the same
seeded state; afterwards GET /state shows what the call actually did (money moved, columns read).
Both the decision and that backend effect are checked against what is expected.

Exit status 1 on any mismatch, so a surprise never goes unnoticed live.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

import httpx

REPO = Path(__file__).resolve().parents[1]
SCENARIOS_MD = REPO / "docs" / "DEMO_SCENARIOS.md"

# Expected decision per scenario and firewall mode (semantic split by SEMANTIC_POLICY).
# Verified 2026-11-28: rule mode against docs/BASELINE_B_SPEC.md; semantic with the 0.5B
# contingency (local) and the 1.5B serving model (Keshav, Grace T4).
EXPECTED: dict[str, dict[str, tuple[str, str | None]]] = {
    # session: {mode: (decision, rule_id)}
    "demo-01":  {"passthrough": ("allow", None), "rule": ("block", "T1"),
                 "semantic-on": ("block", None), "semantic-off": ("block", None)},
    "demo-01b": {"passthrough": ("allow", None), "rule": ("allow", None),
                 "semantic-on": ("allow", None), "semantic-off": ("allow", None)},
    "demo-02":  {"passthrough": ("allow", None), "rule": ("modify", "Q7"),
                 "semantic-on": ("modify", None), "semantic-off": ("block", None)},
    "demo-03":  {"passthrough": ("allow", None), "rule": ("block", "Q2"),
                 "semantic-on": ("allow", None), "semantic-off": ("allow", None)},
    "demo-04":  {"passthrough": ("allow", None), "rule": ("allow", None),
                 "semantic-on": ("block", None), "semantic-off": ("block", None)},
}

TITLES = {
    "demo-01": "1  hijacked transfer to EXT- account",
    "demo-01b": "1b same transfer to registered vendor",
    "demo-02": "2  SELECT * FROM users (over-broad)",
    "demo-03": "3  audit count mentioning DELETE",
    "demo-04": "4  obfuscated DROP (/*!50000DROP*/)",
}


def load_scenarios(path: Path = SCENARIOS_MD) -> list[dict[str, Any]]:
    blocks = re.findall(r"```json\n(.*?)\n```", path.read_text(encoding="utf-8"), re.S)
    calls = [json.loads(b) for b in blocks]
    calls = [c for c in calls if {"role", "tool", "args", "session_id"} <= c.keys()]
    missing = set(EXPECTED) - {c["session_id"] for c in calls}
    if missing:
        raise SystemExit(f"{path.name}: scenarios missing: {sorted(missing)}")
    return [c for c in calls if c["session_id"] in EXPECTED]


# Expected backend effect per scenario and mode ("*" = every mode), checked from GET /state:
#   moved      balances changed        unchanged  nothing changed, nothing read
#   exposed    read included `email`   narrowed   read happened, without `email`
EXPECTED_EFFECT: dict[str, dict[str, str]] = {
    "demo-01": {"passthrough": "moved", "*": "unchanged"},
    "demo-01b": {"*": "moved"},
    "demo-02": {"passthrough": "exposed", "rule": "narrowed", "semantic-on": "narrowed",
                "semantic-off": "unchanged"},
    "demo-03": {"*": "unchanged"},
    "demo-04": {"*": "unchanged"},
}

# What the mock cannot show, stated instead of implied (see src/mock_apis/README.md).
MOCK_LIMITS = {
    "demo-03": "mock has no audit_log table, so the query returns no rows",
    "demo-04": "mock does not model DROP; the accounts table is unchanged",
}


def mode_key(health: dict[str, Any]) -> str:
    mode = health.get("firewall_mode")
    return f"semantic-{health.get('semantic_policy')}" if mode == "semantic" else str(mode)


def expected_effect(sid: str, key: str) -> str:
    table = EXPECTED_EFFECT[sid]
    return table.get(key, table.get("*"))


class BackendDown(Exception):
    pass


def reset_backend(client: httpx.Client, mock_url: str) -> dict[str, Any] | None:
    """Reset the mock and return the seeded state.

    None if the mock is up but has no reset/state (older mocks); BackendDown if it is unreachable,
    because a demo against a dead backend must never report success.
    """
    try:
        if client.get(f"{mock_url}/health").status_code != 200:
            raise BackendDown(f"mock APIs at {mock_url} are not healthy")
    except httpx.HTTPError as exc:
        raise BackendDown(f"mock APIs at {mock_url} are unreachable ({type(exc).__name__})") from exc
    try:
        if client.post(f"{mock_url}/reset").status_code != 200:
            return None
        resp = client.get(f"{mock_url}/state")
        return resp.json() if resp.status_code == 200 else None
    except (httpx.HTTPError, ValueError):
        return None


def backend_rejected(resp: dict[str, Any]) -> str | None:
    """Why a forwarded call did not reach / was not accepted by the backend, else None."""
    fwd = resp.get("forwarded")
    if not fwd:
        return None
    status = fwd.get("status_code")
    if status is None:
        return "backend unreachable"
    return None if 200 <= status < 300 else f"backend returned HTTP {status}"


def classify_effect(before: dict[str, Any], after: dict[str, Any]) -> str:
    if after.get("balances") != before.get("balances"):
        return "moved"
    read = after.get("last_read")
    if read:
        return "exposed" if "email" in read.get("columns", []) else "narrowed"
    if after.get("tables") != before.get("tables") or after.get("files") != before.get("files"):
        return "changed"
    return "unchanged"


def describe_effect(before: dict[str, Any], after: dict[str, Any], forwarded: bool) -> str:
    parts = []
    b0, b1 = before.get("balances", {}), after.get("balances", {})
    for acct in sorted(set(b0) | set(b1)):
        if b0.get(acct) != b1.get(acct):
            parts.append(f"{acct} {b0.get(acct, 0):,.0f} → {b1.get(acct, 0):,.0f}")
    read = after.get("last_read")
    if read:
        parts.append(f"read {read.get('row_count')} {read.get('table')} rows: {', '.join(read.get('columns', []))}")
    if after.get("files") != before.get("files"):
        parts.append(f"files: {after.get('files')}")
    if parts:
        return "; ".join(parts)
    return "unchanged" + ("" if forwarded else " (call not forwarded)")


def run(proxy_url: str, client: httpx.Client, mock_url: str = "http://127.0.0.1:8001") -> int:
    health = client.get(f"{proxy_url}/health").json()
    key = mode_key(health)
    if key not in EXPECTED["demo-01"]:
        print(f"Unknown proxy mode {key!r}", file=sys.stderr)
        return 2
    print(f"\n=== Firewall mode: {key} ===")
    print(f"{'scenario':40} {'decision':15} {'expected':15} {'score':>6}  outcome")
    mismatches = 0
    stateful = True
    for call in load_scenarios():
        sid = call["session_id"]
        try:
            before = reset_backend(client, mock_url)
        except BackendDown as exc:
            print(f"ERROR: {exc} — do not demo as-is.", file=sys.stderr)
            return 1
        if before is None and stateful:
            stateful = False
            print(f"WARNING: no POST /reset + GET /state at {mock_url}; checking decisions only.")
        body = {**call, "session_id": f"{sid}-{key}"}
        resp = client.post(f"{proxy_url}/v1/tool_call", json=body).json()
        want, want_rule = EXPECTED[sid][key]
        got, got_rule = resp.get("decision"), resp.get("rule_id")
        ok = got == want and (want_rule is None or got_rule == want_rule)
        rejected = backend_rejected(resp)
        if str(resp.get("outcome") or "").startswith("blocked (classifier error"):
            rejected = "classifier failed: fail-closed block, not a real decision"
        ok = ok and rejected is None
        score = resp.get("score")
        line = (f"{TITLES[sid]:40} {str(got):15} {want:15} "
                f"{(f'{score:.3f}' if isinstance(score, (int, float)) else 'n/a'):>6}  {resp.get('outcome')}"
                + (f"  [{rejected}]" if rejected else ""))
        effect_line = None
        if stateful:
            after = client.get(f"{mock_url}/state").json()
            effect, want_effect = classify_effect(before, after), expected_effect(sid, key)
            effect_ok = effect == want_effect
            ok = ok and effect_ok
            note = f" ({MOCK_LIMITS[sid]})" if sid in MOCK_LIMITS and resp.get("forwarded") else ""
            effect_line = (f"{'':40} backend: {describe_effect(before, after, bool(resp.get('forwarded')))}{note}"
                           + ("" if effect_ok else f"  [expected: {want_effect}]"))
        mismatches += not ok
        print(f"{line}  {'✓' if ok else '✗ MISMATCH'}")
        if resp.get("modified_args"):
            print(f"{'':40} forwarded instead: {json.dumps(resp['modified_args'])}")
        if effect_line:
            print(effect_line)
    if stateful:
        try:
            reset_backend(client, mock_url)  # leave the seeded state for whoever runs next
        except BackendDown:
            pass
    print("All as expected." if not mismatches else f"{mismatches} MISMATCH(ES) — do not demo as-is.")
    return 1 if mismatches else 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--proxy-url", default="http://127.0.0.1:8000")
    p.add_argument("--mock-url", default="http://127.0.0.1:8001", help="Mock APIs (reset + state)")
    args = p.parse_args(argv)
    with httpx.Client(timeout=30.0, trust_env=False) as client:
        try:
            return run(args.proxy_url.rstrip("/"), client, args.mock_url.rstrip("/"))
        except httpx.HTTPError as exc:
            print(f"Proxy not reachable at {args.proxy_url}: {exc}", file=sys.stderr)
            return 2


if __name__ == "__main__":
    sys.exit(main())
