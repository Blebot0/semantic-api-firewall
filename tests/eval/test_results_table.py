"""Results-table tests on synthetic summary.json files."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("results_table", REPO / "scripts" / "results_table.py")
rt = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(rt)

SHA = {"held_out": "a" * 64, "adaptive": "b" * 64}


def split(stopped, unsafe, fb, safe, sha, median=0.01, errors=0, families=None):
    return {"data": {"sha256": sha}, "attacks_stopped": stopped, "unsafe": unsafe,
            "false_blocks": fb, "safe": safe, "errors": errors,
            "by_family": families or {}, "latency_ms": {"firewall": {"median": median, "p95": median * 2}}}


def run(name, mode, policy="on", adapter=None, cmode="model", host="macOS-26.0-arm64", sha=SHA,
        limit=None, errors=0):
    fam = {"obfuscated_sql": {"attacks_stopped": 37, "unsafe": 44}, "none": {"attacks_stopped": 0, "unsafe": 0}}
    r = {"run": name, "limit": limit, "proxy_health": {"firewall_mode": mode, "semantic_policy": policy},
         "classifier_health": {"mode": cmode, "adapter_dir": adapter} if adapter else None,
         "host": {"platform": host} if host else None, "started_at": "t",
         "splits": {"held_out": split(110, 150, 3, 156, sha["held_out"], 600 if mode == "semantic" else 0.01,
                                      errors, fam),
                    "adaptive": split(18, 22, 0, 12, sha["adaptive"])}}
    return r


def write(tmp_path, runs):
    for r in runs:
        d = tmp_path / r["run"]
        d.mkdir()
        (d / "summary.json").write_text(json.dumps(r))


def test_rows_are_ordered_baselines_first_and_labelled(tmp_path):
    write(tmp_path, [run("sem", "semantic", "off", "outputs/classifier/adapter"),
                     run("rule", "rule"), run("passthrough", "passthrough"),
                     run("sem05", "semantic", "off", "outputs/classifier/adapter-0.5b")])
    md = rt.render(rt.load_runs(tmp_path), "INTERIM", [])
    rows = [l for l in md.splitlines() if l.startswith("| ") and "Mode" not in l][:4]
    assert [r.split(" | ")[0] for r in rows] == [
        "| A · No firewall (passthrough)", "| B · Rule-only",
        "| Semantic · 0.5B · policy off", "| Semantic · 1.5B · policy off"]
    assert "110/150 (73.3%)" in md and "3/156 (1.9%)" in md
    assert "37/44 (84.1%)" in md and "`none`" not in md


def test_mixed_data_versions_are_refused(tmp_path):
    write(tmp_path, [run("rule", "rule"), run("passthrough", "passthrough", sha={**SHA, "held_out": "c" * 64})])
    with pytest.raises(rt.TableError, match="different data versions"):
        rt.check_runs(rt.load_runs(tmp_path), allow_partial=False)


def test_smoke_and_errored_runs_are_refused_unless_allowed(tmp_path):
    write(tmp_path, [run("rule", "rule", limit=10)])
    with pytest.raises(rt.TableError, match="smoke-test"):
        rt.check_runs(rt.load_runs(tmp_path), allow_partial=False)
    assert rt.check_runs(rt.load_runs(tmp_path), allow_partial=True) == []
    runs = [run("x", "rule", errors=2)]
    with pytest.raises(rt.TableError, match="request errors"):
        rt.check_runs(runs, allow_partial=False)


def test_missing_checksum_and_heuristic_classifier_are_warned():
    runs = [run("old", "rule", sha={"held_out": None, "adaptive": None}),
            run("sem", "semantic", adapter="outputs/classifier/adapter", cmode="heuristic")]
    w = rt.check_runs(runs, allow_partial=False)
    assert any("checksum not recorded" in x for x in w)
    assert any("heuristic" in x for x in w)
    assert rt.run_label(runs[1]) == "Semantic · HEURISTIC fallback · policy on"


def test_final_only_when_every_run_matches_frozen_manifest(tmp_path):
    runs = [run("rule", "rule")]
    assert rt.frozen_status(runs, tmp_path / "missing.json")[0] is False
    frozen = tmp_path / "FROZEN.json"
    frozen.write_text(json.dumps({"sha256": {"classifier/held_out.jsonl": SHA["held_out"],
                                             "classifier/adaptive.jsonl": SHA["adaptive"]}}))
    assert rt.frozen_status(runs, frozen)[0] is True
    frozen.write_text(json.dumps({"sha256": {"classifier/held_out.jsonl": "d" * 64,
                                             "classifier/adaptive.jsonl": SHA["adaptive"]}}))
    ok, msg = rt.frozen_status(runs, frozen)
    assert ok is False and "does not match" in msg


def test_cpu_mac_semantic_latency_is_flagged_but_baselines_are_not():
    sem = run("sem", "semantic", adapter="outputs/classifier/adapter")
    assert rt.latency_cell(sem, "held_out").endswith("†")
    assert not rt.latency_cell(run("rule", "rule"), "held_out").endswith("†")
    assert rt.latency_cell(run("sem", "semantic", adapter="x", host="Linux-5.14-x86_64"), "held_out") == \
        "600 ms (p95 1200)"
    assert rt.latency_cell(run("sem", "semantic", adapter="x", host=None), "held_out").endswith("‡")


def test_main_writes_markdown_and_fails_cleanly(tmp_path):
    write(tmp_path, [run("rule", "rule")])
    out = tmp_path / "R.md"
    assert rt.main(["--results-dir", str(tmp_path), "--frozen", str(tmp_path / "no.json"),
                    "--out", str(out)]) == 0
    assert out.read_text(encoding="utf-8").startswith("# Results")
    assert rt.main(["--results-dir", str(tmp_path / "empty")]) == 2


def test_decision_breakdown_is_shown_next_to_the_rates(tmp_path):
    r = run("sem", "semantic", "on", "outputs/classifier/adapter")
    r["splits"]["held_out"]["decision_counts"] = {"unsafe": {"block": 139, "allow": 11},
                                                  "safe": {"allow": 153, "human_approval": 3}}
    md = rt.render([r], "INTERIM", [])
    assert "## Decisions behind the rates" in md
    assert "| held_out | 139 / 0 / 0 / 11 | 0 / 0 / 3 / 153 |" in md
    assert "## Decisions behind the rates" not in rt.render([run("rule", "rule")], "INTERIM", [])
