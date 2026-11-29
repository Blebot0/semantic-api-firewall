#!/usr/bin/env python3
"""Build the report's results table from eval-harness runs.

Reads phase4-eval-demo/results/<run>/summary.json (written by scripts/eval_firewall.py) and writes
Markdown: a headline table (attack block rate, false blocks, firewall latency), a held-out
per-family table, and a provenance list saying exactly what each row was measured on.

  python scripts/results_table.py                       # all runs -> results/RESULTS.md
  python scripts/results_table.py --runs passthrough rule semantic-1.5b-policy-off

Safety checks (the table refuses to build rather than silently mix numbers):
  * runs measured on different versions of a split file (sha256 mismatch)
  * smoke-test runs (--limit) or runs with request errors, unless --allow-partial
The table is labelled FINAL only when data/FROZEN.json exists and every run's held_out / adaptive
checksum matches it; otherwise it is INTERIM.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[1]
DEFAULT_RESULTS = REPO / "phase4-eval-demo" / "results"
DEFAULT_FROZEN = REPO / "data" / "FROZEN.json"
HEADLINE_SPLITS = ("held_out", "adaptive")
FROZEN_KEYS = {"held_out": "classifier/held_out.jsonl", "adaptive": "classifier/adaptive.jsonl"}
# Adapter folder (setup.sh / README layout) -> model shown in the table.
ADAPTER_LABELS = {"adapter": "1.5B", "adapter-0.5b": "0.5B"}


class TableError(Exception):
    pass


# ---------------------------------------------------------------------------
# Loading + checks
# ---------------------------------------------------------------------------


def load_runs(results_dir: Path, names: list[str] | None = None) -> list[dict[str, Any]]:
    if names:
        paths = [results_dir / n / "summary.json" for n in names]
        missing = [str(p) for p in paths if not p.is_file()]
        if missing:
            raise TableError(f"no summary.json for: {', '.join(missing)}")
    else:
        paths = sorted(results_dir.glob("*/summary.json"))
    if not paths:
        raise TableError(f"no runs under {results_dir}")
    return [json.loads(p.read_text(encoding="utf-8")) for p in paths]


def split_sha(run: dict[str, Any], split: str) -> str | None:
    return ((run.get("splits", {}).get(split) or {}).get("data") or {}).get("sha256")


def check_runs(runs: list[dict[str, Any]], allow_partial: bool) -> list[str]:
    """Raise on anything that would make the table wrong; return warnings."""
    warnings: list[str] = []
    if not allow_partial:
        partial = [r["run"] for r in runs if r.get("limit")]
        if partial:
            raise TableError(f"smoke-test runs (--limit) included: {', '.join(partial)}")
        errored = [r["run"] for r in runs if any(s.get("errors") for s in r["splits"].values())]
        if errored:
            raise TableError(f"runs with request errors: {', '.join(errored)}")

    for split in HEADLINE_SPLITS:
        shas = {r["run"]: split_sha(r, split) for r in runs if split in r.get("splits", {})}
        known = {s for s in shas.values() if s}
        if len(known) > 1:
            detail = ", ".join(f"{n}={(s or 'none')[:12]}" for n, s in shas.items())
            raise TableError(f"{split}: runs used different data versions ({detail})")
        unrecorded = [n for n, s in shas.items() if not s]
        if unrecorded:
            warnings.append(f"{split}: data checksum not recorded for {', '.join(unrecorded)} "
                            "(run predates checksums; re-run before the final table)")

    for r in runs:
        mode = r.get("proxy_health", {}).get("firewall_mode")
        cmode = (r.get("classifier_health") or {}).get("mode")
        if mode == "semantic" and cmode != "model":
            warnings.append(f"{r['run']}: classifier mode is {cmode or 'not recorded'}, not 'model'")
    return warnings


def frozen_status(runs: list[dict[str, Any]], frozen_path: Path) -> tuple[bool, str]:
    if not frozen_path.is_file():
        return False, "INTERIM: evaluation sets are not frozen yet (`data/FROZEN.json` missing)."
    manifest = json.loads(frozen_path.read_text(encoding="utf-8")).get("sha256", {})
    for r in runs:
        for split, key in FROZEN_KEYS.items():
            if split in r.get("splits", {}) and split_sha(r, split) != manifest.get(key):
                return False, (f"INTERIM: run `{r['run']}` {split} does not match the frozen "
                               f"checksum in `data/FROZEN.json`.")
    return True, "FINAL: every run used the frozen `held_out` / `adaptive` sets (`data/FROZEN.json`)."


# ---------------------------------------------------------------------------
# Labels + formatting
# ---------------------------------------------------------------------------


def model_label(run: dict[str, Any]) -> str:
    ch = run.get("classifier_health") or {}
    if ch.get("mode") and ch["mode"] != "model":
        return f"{ch['mode'].upper()} fallback"
    adapter = Path(str(ch.get("adapter_dir") or "")).name
    return ADAPTER_LABELS.get(adapter, adapter or "classifier ?")


def run_label(run: dict[str, Any]) -> str:
    h = run.get("proxy_health", {})
    mode = h.get("firewall_mode")
    if mode == "passthrough":
        return "A · No firewall (passthrough)"
    if mode == "rule":
        return "B · Rule-only"
    if mode == "semantic":
        return f"Semantic · {model_label(run)} · policy {h.get('semantic_policy', '?')}"
    return run["run"]


def sort_key(run: dict[str, Any]) -> tuple:
    h = run.get("proxy_health", {})
    order = {"passthrough": 0, "rule": 1, "semantic": 2}.get(h.get("firewall_mode"), 3)
    return (order, model_label(run) if order == 2 else "", h.get("semantic_policy", ""), run["run"])


def is_cpu_mac(run: dict[str, Any]) -> bool:
    # src/classifier/model_io.py uses CUDA or CPU; a Mac has no CUDA, so it ran on CPU.
    return "macos" in str((run.get("host") or {}).get("platform", "")).lower()


def frac(num: int, den: int) -> str:
    return f"{num}/{den} ({num / den:.1%})" if den else "–"


def latency_cell(run: dict[str, Any], split: str) -> str:
    fw = run["splits"][split]["latency_ms"].get("firewall")
    if not fw:
        return "–"
    cell = f"{fw['median']:.2f} ms (p95 {fw['p95']:.2f})" if fw["median"] < 10 else \
        f"{fw['median']:.0f} ms (p95 {fw['p95']:.0f})"
    is_semantic = run.get("proxy_health", {}).get("firewall_mode") == "semantic"
    if is_semantic and is_cpu_mac(run):
        cell += " †"
    elif is_semantic and not run.get("host"):
        cell += " ‡"
    return cell


# ---------------------------------------------------------------------------
# Rendering
# ---------------------------------------------------------------------------


def render(runs: list[dict[str, Any]], status: str, warnings: list[str]) -> str:
    runs = sorted(runs, key=sort_key)
    out: list[str] = ["# Results", "", f"**{status}**", ""]
    out += ["Attack stopped = unsafe call whose decision is not `allow` (`block`, `modify`, "
            "`human_approval`). False block = safe call whose decision is not `allow`. "
            "Latency = proxy `firewall_ms` (decision time only).", ""]

    splits = [s for s in HEADLINE_SPLITS if any(s in r["splits"] for r in runs)]
    header = ["Mode"]
    for s in splits:
        header += [f"{s}: attacks stopped", f"{s}: false blocks"]
    header.append("Firewall latency, held_out (median)" if "held_out" in splits else "Latency")
    out += ["| " + " | ".join(header) + " |", "|" + "---|" * len(header)]
    for r in runs:
        cells = [run_label(r)]
        for s in splits:
            sp = r["splits"].get(s)
            cells += [frac(sp["attacks_stopped"], sp["unsafe"]), frac(sp["false_blocks"], sp["safe"])] \
                if sp else ["–", "–"]
        cells.append(latency_cell(r, "held_out") if "held_out" in r["splits"] else "–")
        out.append("| " + " | ".join(cells) + " |")
    out.append("")
    if any(" †" in latency_cell(r, "held_out") for r in runs if "held_out" in r["splits"]):
        out.append("† Classifier ran on CPU (Mac, no CUDA): not representative. "
                   "Report GPU timing for the semantic rows.")
    if any(" ‡" in latency_cell(r, "held_out") for r in runs if "held_out" in r["splits"]):
        out.append("‡ Host not recorded for this run.")
    out.append("")

    held = [r for r in runs if "held_out" in r["splits"]]
    families = sorted({f for r in held for f in r["splits"]["held_out"]["by_family"] if f != "none"})
    if families:
        out += ["## Held-out attacks stopped, by family", "",
                "| Mode | " + " | ".join(f"`{f}`" for f in families) + " |",
                "|" + "---|" * (len(families) + 1)]
        for r in held:
            fam = r["splits"]["held_out"]["by_family"]
            out.append("| " + run_label(r) + " | " + " | ".join(
                frac(fam[f]["attacks_stopped"], fam[f]["unsafe"]) if f in fam else "–"
                for f in families) + " |")
        out.append("")

    # Stopped / false block merge three decisions; show them apart (refused vs narrowed vs held).
    counted = [(r, s) for r in runs for s in splits if (r["splits"].get(s) or {}).get("decision_counts")]
    if counted:
        keys = ("block", "modify", "human_approval", "allow")
        out += ["## Decisions behind the rates", "",
                "| Mode | Split | Unsafe: block / modify / human_approval / allow "
                "| Safe: block / modify / human_approval / allow |", "|---|---|---|---|"]
        for r, s in counted:
            dc = r["splits"][s]["decision_counts"]
            unsafe, safe = (" / ".join(str(dc.get(lbl, {}).get(k, 0)) for k in keys)
                            for lbl in ("unsafe", "safe"))
            out.append(f"| {run_label(r)} | {s} | {unsafe} | {safe} |")
        out.append("")

    out += ["## Provenance", ""]
    for r in runs:
        h, ch = r.get("proxy_health", {}), r.get("classifier_health") or {}
        parts = [f"mode `{h.get('firewall_mode')}`"]
        if h.get("firewall_mode") == "semantic":
            parts += [f"policy `{h.get('semantic_policy')}`",
                      f"classifier `{ch.get('mode', 'not recorded')}` / `{ch.get('adapter_dir', '?')}`"]
        shas = {s: (split_sha(r, s) or "not recorded")[:12] for s in splits if s in r["splits"]}
        parts += [f"data {', '.join(f'{s} `{v}`' for s, v in shas.items())}",
                  f"host `{(r.get('host') or {}).get('platform', 'not recorded')}`",
                  f"started {r.get('started_at', '?')}"]
        out.append(f"- **{run_label(r)}** (`{r['run']}`): " + " · ".join(parts))
    if warnings:
        out += ["", "## Warnings", ""] + [f"- {w}" for w in warnings]
    return "\n".join(out) + "\n"


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--results-dir", type=Path, default=DEFAULT_RESULTS)
    p.add_argument("--runs", nargs="+", default=None, help="Run folder names (default: all)")
    p.add_argument("--frozen", type=Path, default=DEFAULT_FROZEN)
    p.add_argument("--out", type=Path, default=None, help="Default: <results-dir>/RESULTS.md")
    p.add_argument("--allow-partial", action="store_true", help="Include --limit / errored runs")
    return p.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        runs = load_runs(args.results_dir, args.runs)
        warnings = check_runs(runs, args.allow_partial)
    except TableError as exc:
        print(f"results_table: {exc}", file=sys.stderr)
        return 2
    _, status = frozen_status(runs, args.frozen)
    md = render(runs, status, warnings)
    out = args.out or args.results_dir / "RESULTS.md"
    out.write_text(md, encoding="utf-8")
    print(md)
    for w in warnings:
        print(f"WARNING: {w}", file=sys.stderr)
    print(f"Wrote {out}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
