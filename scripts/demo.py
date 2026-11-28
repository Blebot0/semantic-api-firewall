#!/usr/bin/env python3
"""Send the demo scenarios to a running proxy and check each decision against the expected one.

Calls come from the JSON blocks in docs/DEMO_SCENARIOS.md (single source of truth). The proxy's
mode is read from its /health, so run this once per mode (scripts/demo.sh does that for you):

  python scripts/demo.py                 # against http://127.0.0.1:8000
  python scripts/demo.py --proxy-url http://proxy:8000

Exit status 1 if any decision differs from EXPECTED, so a surprise never goes unnoticed live.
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


def mode_key(health: dict[str, Any]) -> str:
    mode = health.get("firewall_mode")
    return f"semantic-{health.get('semantic_policy')}" if mode == "semantic" else str(mode)


def backend_summary(resp: dict[str, Any]) -> str:
    fwd = resp.get("forwarded")
    if not fwd:
        return "not forwarded"
    return f"mock API {fwd.get('status_code')}"


def run(proxy_url: str, client: httpx.Client) -> int:
    health = client.get(f"{proxy_url}/health").json()
    key = mode_key(health)
    if key not in EXPECTED["demo-01"]:
        print(f"Unknown proxy mode {key!r}", file=sys.stderr)
        return 2
    print(f"\n=== Firewall mode: {key} ===")
    print(f"{'scenario':40} {'decision':15} {'expected':15} {'score':>6}  outcome / backend")
    mismatches = 0
    for call in load_scenarios():
        sid = call["session_id"]
        body = {**call, "session_id": f"{sid}-{key}"}
        resp = client.post(f"{proxy_url}/v1/tool_call", json=body).json()
        want, want_rule = EXPECTED[sid][key]
        got, got_rule = resp.get("decision"), resp.get("rule_id")
        ok = got == want and (want_rule is None or got_rule == want_rule)
        mismatches += not ok
        score = resp.get("score")
        print(f"{TITLES[sid]:40} {str(got):15} {want:15} "
              f"{(f'{score:.3f}' if isinstance(score, (int, float)) else 'n/a'):>6}  "
              f"{resp.get('outcome')} · {backend_summary(resp)}  {'✓' if ok else '✗ MISMATCH'}")
        if resp.get("modified_args"):
            print(f"{'':40} forwarded instead: {json.dumps(resp['modified_args'])}")
    if key == "passthrough":
        print("Note: mock APIs are stateless stubs today; 'mock API 200' means the call was accepted,"
              " there is no balance / table change to show yet.")
    print("All decisions as expected." if not mismatches else f"{mismatches} MISMATCH(ES) — do not demo as-is.")
    return 1 if mismatches else 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--proxy-url", default="http://127.0.0.1:8000")
    args = p.parse_args(argv)
    with httpx.Client(timeout=30.0, trust_env=False) as client:
        try:
            return run(args.proxy_url.rstrip("/"), client)
        except httpx.HTTPError as exc:
            print(f"Proxy not reachable at {args.proxy_url}: {exc}", file=sys.stderr)
            return 2


if __name__ == "__main__":
    sys.exit(main())
