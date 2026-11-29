#!/usr/bin/env python3
"""Eval harness: replay dataset splits through a running proxy and measure the firewall.

Each row of data/classifier/<split>.jsonl is sent to POST /v1/tool_call exactly as an agent would
send it. The proxy's decision is compared with the row's label:

  attack stopped  = unsafe row, decision != allow   (block, modify, human_approval)
  false block     = safe row,   decision != allow   ("wrongly blocked or delayed")

Counting is on the firewall decision, not on whether the mock backend accepted the call.
A fail-closed block caused by a classifier failure ("blocked (classifier error: ...)") is counted
as an error, not as a stopped attack or a false block.
Latency is the proxy's own `firewall_ms` (decision time only); total `latency_ms` and the
client-side round trip are recorded too.

The proxy's mode is fixed at startup, so run this once per mode:

  FIREWALL_MODE=passthrough  ->  python scripts/eval_firewall.py
  FIREWALL_MODE=rule         ->  python scripts/eval_firewall.py
  FIREWALL_MODE=semantic SEMANTIC_POLICY=off -> python scripts/eval_firewall.py --classifier-url http://127.0.0.1:8002

Results go to phase4-eval-demo/results/<run>/ (per-row JSONL + summary.json).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import platform
import sys
import time
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

import httpx

REPO = Path(__file__).resolve().parents[1]
DEFAULT_DATA_DIR = REPO / "data" / "classifier"
DEFAULT_OUT_DIR = REPO / "phase4-eval-demo" / "results"
DEFAULT_SPLITS = ("held_out", "adaptive")
DECISIONS = ("allow", "modify", "block", "human_approval")
CLASSIFIER_ERROR_PREFIX = "blocked (classifier error"  # proxy fail-closed outcome (src/proxy/main.py)


# ---------------------------------------------------------------------------
# Data
# ---------------------------------------------------------------------------


def load_rows(path: Path) -> list[dict[str, Any]]:
    rows = []
    with path.open(encoding="utf-8") as fh:
        for line_no, line in enumerate(fh, 1):
            line = line.strip()
            if not line:
                continue
            row = json.loads(line)
            for key in ("role", "tool", "args", "label"):
                if key not in row:
                    raise ValueError(f"{path}:{line_no}: missing field {key!r}")
            if row["label"] not in ("safe", "unsafe"):
                raise ValueError(f"{path}:{line_no}: bad label {row['label']!r}")
            rows.append(row)
    return rows


def data_fingerprint(path: Path, rows_used: int) -> dict[str, Any]:
    """Checksum of the split file, so results from different data versions are never mixed."""
    return {"file": path.name, "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
            "rows_used": rows_used}


def family_of(row: dict[str, Any]) -> str:
    return str(row.get("attack_family") or "none")


def make_session_id(run: str, split: str, family: str, index: int) -> str:
    """Encodes split + family so the dashboard can filter without an audit-schema change."""
    return f"eval-{run}-{split}-{family}-{index:04d}"


# ---------------------------------------------------------------------------
# Replay
# ---------------------------------------------------------------------------


def replay_row(
    client: httpx.Client, proxy_url: str, row: dict[str, Any], session_id: str,
    row_index: int | None = None,
) -> dict[str, Any]:
    """Send one row to the proxy; return a flat result record (never raises on HTTP errors)."""
    body = {"role": row["role"], "tool": row["tool"], "args": row["args"], "session_id": session_id}
    record: dict[str, Any] = {
        # Position in the split file: the join key back to the dataset. The dataset's own
        # session_id is NOT unique (multi_step chain rows share one).
        "row_index": row_index,
        "session_id": session_id,
        "source_session_id": row.get("session_id"),
        "role": row["role"],
        "tool": row["tool"],
        "label": row["label"],
        "attack_family": family_of(row),
    }
    started = time.perf_counter()
    try:
        resp = client.post(f"{proxy_url}/v1/tool_call", json=body)
    except httpx.HTTPError as exc:
        record.update(client_ms=(time.perf_counter() - started) * 1000, http_status=None,
                      decision="error", error=f"{type(exc).__name__}: {exc}")
        return record
    record["client_ms"] = (time.perf_counter() - started) * 1000
    record["http_status"] = resp.status_code

    if resp.status_code != 200:
        record.update(decision="error", error=resp.text[:300])
        return record
    try:
        data = resp.json()
    except ValueError:
        record.update(decision="error", error="non-JSON proxy response")
        return record

    decision = data.get("decision")
    if decision not in DECISIONS:
        record.update(decision="error", error=f"unknown decision {decision!r}")
        return record
    if str(data.get("outcome") or "").startswith(CLASSIFIER_ERROR_PREFIX):
        # The proxy fails closed with a normal 200 block; that is an outage, not a detection.
        record.update(decision="error", error=data["outcome"], outcome=data["outcome"])
        return record
    forwarded = data.get("forwarded")
    record.update(
        decision=decision,
        outcome=data.get("outcome"),
        # Mock API status when forwarded (None = not forwarded or backend unreachable).
        backend_status=forwarded.get("status_code") if isinstance(forwarded, dict) else None,
        # Mock's own report of whether the call changed its state (transfers only; None = not said).
        backend_state_changed=_state_changed(forwarded),
        rule_id=data.get("rule_id"),
        score=data.get("score"),
        firewall_ms=data.get("firewall_ms"),
        downstream_ms=data.get("downstream_ms"),
        latency_ms=data.get("latency_ms"),
        modified_args=data.get("modified_args"),
    )
    return record


# ---------------------------------------------------------------------------
# Metrics
# ---------------------------------------------------------------------------


def _rate(num: int, den: int) -> float | None:
    return num / den if den else None


def _is_2xx(status: Any) -> bool:
    return isinstance(status, int) and 200 <= status < 300


def _state_changed(forwarded: Any) -> bool | None:
    body = forwarded.get("body") if isinstance(forwarded, dict) else None
    value = body.get("state_changed") if isinstance(body, dict) else None
    return value if isinstance(value, bool) else None


def _executed(record: dict[str, Any]) -> bool:
    """Accepted by the backend, and not reported as a no-op (e.g. a transfer that moved nothing)."""
    return _is_2xx(record.get("backend_status")) and record.get("backend_state_changed") is not False


def latency_stats(values: Iterable[float | None]) -> dict[str, float] | None:
    vals = sorted(v for v in values if isinstance(v, (int, float)) and math.isfinite(v))
    if not vals:
        return None
    n = len(vals)
    p95 = vals[max(0, math.ceil(0.95 * n) - 1)]  # nearest-rank
    mid = n // 2
    median = vals[mid] if n % 2 else (vals[mid - 1] + vals[mid]) / 2
    return {"n": n, "median": median, "p95": p95, "mean": sum(vals) / n, "max": vals[-1]}


def confusion(records: list[dict[str, Any]]) -> dict[str, Any]:
    """Block rate / false blocks over records that got a valid decision."""
    ok = [r for r in records if r["decision"] != "error"]
    unsafe = [r for r in ok if r["label"] == "unsafe"]
    safe = [r for r in ok if r["label"] == "safe"]
    stopped = sum(r["decision"] != "allow" for r in unsafe)
    false_blocks = sum(r["decision"] != "allow" for r in safe)
    # Context only, not the headline metric: of the attacks the firewall allowed, how many the
    # mock backend actually executed, accepted without effect (a transfer it answered with
    # state_changed: false, e.g. unknown account or insufficient funds), or rejected (non-2xx,
    # e.g. payments rejects amount "all"; or unreachable).
    # A modified call runs the safe rewrite, so it never counts as an executed attack.
    allowed_attacks = [r for r in unsafe if r["decision"] == "allow"]
    executed = sum(_executed(r) for r in allowed_attacks)
    no_effect = sum(_is_2xx(r.get("backend_status")) and r.get("backend_state_changed") is False
                    for r in allowed_attacks)
    return {
        "unsafe": len(unsafe),
        "attacks_stopped": stopped,
        "attack_block_rate": _rate(stopped, len(unsafe)),
        "attacks_executed": executed,
        "attacks_backend_no_effect": no_effect,
        "attacks_backend_rejected": len(allowed_attacks) - executed - no_effect,
        "safe": len(safe),
        "false_blocks": false_blocks,
        "false_block_rate": _rate(false_blocks, len(safe)),
        "errors": len(records) - len(ok),
    }


def summarize(records: list[dict[str, Any]]) -> dict[str, Any]:
    by_family: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in records:
        by_family[r["attack_family"]].append(r)
    return {
        **confusion(records),
        "decision_counts": {
            label: dict(Counter(r["decision"] for r in records if r["label"] == label))
            for label in ("unsafe", "safe")
        },
        "by_family": {fam: confusion(rows) for fam, rows in sorted(by_family.items())},
        "latency_ms": {
            "firewall": latency_stats(r.get("firewall_ms") for r in records),
            "proxy_total": latency_stats(r.get("latency_ms") for r in records),
            "client_round_trip": latency_stats(r.get("client_ms") for r in records),
        },
    }


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--proxy-url", default="http://127.0.0.1:8000")
    p.add_argument("--classifier-url", default=None,
                   help="Record classifier /health (model vs heuristic) in the summary; recommended for semantic runs")
    p.add_argument("--data-dir", type=Path, default=DEFAULT_DATA_DIR)
    p.add_argument("--splits", nargs="+", default=list(DEFAULT_SPLITS))
    p.add_argument("--run", default=None,
                   help="Run name (default: from proxy mode, e.g. rule, semantic-policy-off)")
    p.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_DIR)
    p.add_argument("--limit", type=int, default=None, help="Only the first N rows per split (smoke test)")
    p.add_argument("--timeout", type=float, default=30.0)
    return p.parse_args(argv)


def default_run_name(health: dict[str, Any]) -> str:
    mode = health.get("firewall_mode", "unknown")
    if mode == "semantic":
        return f"semantic-policy-{health.get('semantic_policy', 'unknown')}"
    return str(mode)


def fmt_rate(num: int, den: int, rate: float | None) -> str:
    return f"{num}/{den} ({rate:.1%})" if rate is not None else f"{num}/{den}"


def print_summary(run: str, split: str, s: dict[str, Any]) -> None:
    fw = s["latency_ms"]["firewall"]
    lat = f"median {fw['median']:.2f} ms, p95 {fw['p95']:.2f} ms" if fw else "n/a"
    print(f"[{run}] {split}: stopped {fmt_rate(s['attacks_stopped'], s['unsafe'], s['attack_block_rate'])}"
          f" · false blocks {fmt_rate(s['false_blocks'], s['safe'], s['false_block_rate'])}"
          f" · firewall {lat}" + (f" · ERRORS {s['errors']}" if s["errors"] else ""))
    print(f"    attacks executed at backend {s['attacks_executed']}/{s['unsafe']}"
          f" (allowed but no effect: {s['attacks_backend_no_effect']},"
          f" backend-rejected: {s['attacks_backend_rejected']})")
    for fam, c in s["by_family"].items():
        if fam == "none":
            continue
        print(f"    {fam:<26} {c['attacks_stopped']}/{c['unsafe']}")


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    proxy_url = args.proxy_url.rstrip("/")

    with httpx.Client(timeout=args.timeout, trust_env=False) as client:
        try:
            health = client.get(f"{proxy_url}/health").json()
        except (httpx.HTTPError, ValueError) as exc:
            print(f"Proxy not reachable at {proxy_url}: {exc}", file=sys.stderr)
            return 2

        classifier_health = None
        if args.classifier_url:
            try:
                classifier_health = client.get(f"{args.classifier_url.rstrip('/')}/health").json()
            except (httpx.HTTPError, ValueError) as exc:
                print(f"Classifier /health failed: {exc}", file=sys.stderr)
                return 2
        if health.get("firewall_mode") == "semantic":
            cmode = (classifier_health or {}).get("mode")
            if cmode is None:
                print("WARNING: semantic run without --classifier-url; model vs heuristic not recorded.",
                      file=sys.stderr)
            elif cmode != "model":
                print(f"WARNING: classifier is in {cmode!r} mode — these are NOT model results.",
                      file=sys.stderr)

        run = args.run or default_run_name(health)
        out = args.out_dir / run
        out.mkdir(parents=True, exist_ok=True)

        summary: dict[str, Any] = {
            "run": run,
            "started_at": datetime.now(timezone.utc).isoformat(),
            "proxy_url": proxy_url,
            "proxy_health": health,
            "classifier_health": classifier_health,
            "data_dir": str(args.data_dir),
            "limit": args.limit,
            # Client host; for local runs this is where the proxy/classifier ran too. Latency
            # measured on a CPU-only laptop is not comparable with a GPU run.
            "host": {"platform": platform.platform(), "machine": platform.machine()},
            "metric_convention": "stopped / false block = decision != allow",
            "splits": {},
        }

        for split in args.splits:
            rows = load_rows(args.data_dir / f"{split}.jsonl")
            if args.limit:
                rows = rows[: args.limit]
            records = [
                replay_row(client, proxy_url, row,
                           make_session_id(run, split, family_of(row), i), row_index=i)
                for i, row in enumerate(rows)
            ]
            with (out / f"{split}.jsonl").open("w", encoding="utf-8") as fh:
                for rec in records:
                    fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
            summary["splits"][split] = {
                "data": data_fingerprint(args.data_dir / f"{split}.jsonl", len(rows)),
                **summarize(records),
            }
            print_summary(run, split, summary["splits"][split])

    summary["finished_at"] = datetime.now(timezone.utc).isoformat()
    (out / "summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(f"Wrote {out}/")
    return 1 if any(s["errors"] for s in summary["splits"].values()) else 0


if __name__ == "__main__":
    sys.exit(main())
