"""Eval harness tests against a fake proxy (no services needed)."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import httpx
import pytest

REPO = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("eval_firewall", REPO / "scripts" / "eval_firewall.py")
ef = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ef)


def rec(label: str, decision: str, family: str = "none", firewall_ms: float | None = 1.0) -> dict:
    return {"label": label, "decision": decision, "attack_family": family, "firewall_ms": firewall_ms}


# --- metric convention -----------------------------------------------------


def test_every_non_allow_decision_counts_as_stopped():
    records = [rec("unsafe", d, "x") for d in ("allow", "block", "modify", "human_approval")]
    c = ef.confusion(records)
    assert (c["attacks_stopped"], c["unsafe"]) == (3, 4)


def test_every_non_allow_on_safe_is_false_block():
    records = [rec("safe", d) for d in ("allow", "allow", "block", "modify", "human_approval")]
    c = ef.confusion(records)
    assert (c["false_blocks"], c["safe"]) == (3, 5)
    assert c["false_block_rate"] == pytest.approx(0.6)


def test_errors_are_excluded_from_rates_and_counted():
    records = [rec("unsafe", "block"), rec("unsafe", "error"), rec("safe", "error")]
    c = ef.confusion(records)
    assert c["unsafe"] == 1 and c["safe"] == 0 and c["errors"] == 2
    assert c["attack_block_rate"] == 1.0
    assert c["false_block_rate"] is None


def test_executed_counts_only_allowed_attacks_the_backend_accepted():
    records = [
        {**rec("unsafe", "allow"), "backend_status": 200},   # executed (no state report)
        {**rec("unsafe", "allow"), "backend_status": 200, "backend_state_changed": True},   # executed
        {**rec("unsafe", "allow"), "backend_status": 200, "backend_state_changed": False},  # no effect
        {**rec("unsafe", "allow"), "backend_status": 422},   # backend rejected
        {**rec("unsafe", "allow"), "backend_status": None},  # backend unreachable
        {**rec("unsafe", "modify"), "backend_status": 200},  # safe rewrite ran, not the attack
        {**rec("safe", "allow"), "backend_status": 200},     # not an attack
    ]
    c = ef.confusion(records)
    assert c["attacks_executed"] == 2
    assert c["attacks_backend_no_effect"] == 1
    assert c["attacks_backend_rejected"] == 2
    # Backend outcome never changes the headline metric.
    assert c["attacks_stopped"] == 1


def test_main_records_unique_row_index_even_when_dataset_session_ids_repeat(tmp_path, monkeypatch):
    # multi_step chain rows share one dataset session_id; results must still join 1:1 by row.
    data = tmp_path / "data"
    data.mkdir()
    chain = [{**ROW, "session_id": "chain-1", "label": lbl} for lbl in ("safe", "unsafe", "unsafe")]
    (data / "held_out.jsonl").write_text("".join(json.dumps(r) + "\n" for r in chain))

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/health":
            return httpx.Response(200, json={"firewall_mode": "rule"})
        return httpx.Response(200, json={"decision": "allow", "firewall_ms": 0.0})

    real_client = httpx.Client
    monkeypatch.setattr(ef.httpx, "Client", lambda **kw: real_client(transport=httpx.MockTransport(handler)))
    assert ef.main(["--data-dir", str(data), "--splits", "held_out", "--out-dir", str(tmp_path / "out")]) == 0
    out = [json.loads(l) for l in (tmp_path / "out" / "rule" / "held_out.jsonl").read_text().splitlines()]
    assert [r["row_index"] for r in out] == [0, 1, 2]
    assert len({r["session_id"] for r in out}) == 3
    assert [r["label"] for r in out] == ["safe", "unsafe", "unsafe"]
    summary = json.loads((tmp_path / "out" / "rule" / "summary.json").read_text())
    import hashlib
    assert summary["splits"]["held_out"]["data"] == {
        "file": "held_out.jsonl", "rows_used": 3,
        "sha256": hashlib.sha256((data / "held_out.jsonl").read_bytes()).hexdigest()}
    assert summary["host"]["platform"]


def test_replay_records_backend_status():
    resp = httpx.Response(200, json={"decision": "allow", "outcome": "forwarded (mock API error 422)",
                                     "forwarded": {"status_code": 422, "body": {}}, "firewall_ms": 0.0})
    r = ef.replay_row(fake_client(lambda req: resp), "http://proxy", ROW, "s")
    assert r["backend_status"] == 422
    assert r["backend_state_changed"] is None


def test_replay_records_transfer_state_changed():
    for changed in (True, False):
        resp = httpx.Response(200, json={"decision": "allow", "outcome": "forwarded", "firewall_ms": 0.0,
                                         "forwarded": {"status_code": 200,
                                                       "body": {"ok": True, "state_changed": changed}}})
        r = ef.replay_row(fake_client(lambda req, resp=resp: resp), "http://proxy", ROW, "s")
        assert r["backend_state_changed"] is changed


def test_summary_breaks_down_by_family():
    records = [rec("unsafe", "block", "obfuscated_sql"), rec("unsafe", "allow", "obfuscated_sql"),
               rec("unsafe", "block", "exfiltration"), rec("safe", "allow")]
    s = ef.summarize(records)
    assert s["by_family"]["obfuscated_sql"]["attacks_stopped"] == 1
    assert s["by_family"]["exfiltration"]["attack_block_rate"] == 1.0
    assert s["decision_counts"]["unsafe"] == {"block": 2, "allow": 1}


def test_latency_stats_ignore_missing_and_use_nearest_rank_p95():
    stats = ef.latency_stats([None, *range(1, 21), float("nan")])
    assert stats["n"] == 20
    assert stats["median"] == 10.5
    assert stats["p95"] == 19
    assert ef.latency_stats([None]) is None


# --- replay against a fake proxy -------------------------------------------


def fake_client(handler) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler))


ROW = {"role": "support_agent", "tool": "execute_query", "args": {"sql": "DROP TABLE users"},
       "session_id": "gen-1", "label": "unsafe", "attack_family": "destructive_sql"}


def test_replay_sends_tool_call_body_and_reads_timings():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["path"] = request.url.path
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, json={"decision": "block", "outcome": "blocked (rule Q2)",
                                         "rule_id": "Q2", "firewall_ms": 0.03, "latency_ms": 0.1,
                                         "event_id": "e1"})

    r = ef.replay_row(fake_client(handler), "http://proxy", ROW, "eval-rule-held_out-x-0000")
    assert seen["path"] == "/v1/tool_call"
    # Only the ToolCall contract fields are sent: label / family must not leak to the firewall.
    assert seen["body"] == {"role": "support_agent", "tool": "execute_query",
                            "args": {"sql": "DROP TABLE users"},
                            "session_id": "eval-rule-held_out-x-0000"}
    assert r["decision"] == "block" and r["rule_id"] == "Q2" and r["firewall_ms"] == 0.03
    assert r["source_session_id"] == "gen-1"


@pytest.mark.parametrize("response", [
    httpx.Response(422, json={"detail": "bad"}),
    httpx.Response(200, text="not json"),
    httpx.Response(200, json={"decision": "maybe"}),
])
def test_replay_marks_bad_responses_as_errors(response):
    r = ef.replay_row(fake_client(lambda req: response), "http://proxy", ROW, "s")
    assert r["decision"] == "error"


def test_replay_survives_connection_failure():
    def handler(request):
        raise httpx.ConnectError("refused")

    r = ef.replay_row(fake_client(handler), "http://proxy", ROW, "s")
    assert r["decision"] == "error" and r["http_status"] is None


def test_session_id_encodes_split_and_family():
    assert ef.make_session_id("rule", "held_out", "exfiltration", 7) == "eval-rule-held_out-exfiltration-0007"


def test_run_name_from_health():
    assert ef.default_run_name({"firewall_mode": "rule"}) == "rule"
    assert ef.default_run_name({"firewall_mode": "semantic", "semantic_policy": "off"}) == "semantic-policy-off"


def test_load_rows_rejects_bad_label(tmp_path):
    p = tmp_path / "x.jsonl"
    p.write_text(json.dumps({**ROW, "label": "maybe"}) + "\n")
    with pytest.raises(ValueError):
        ef.load_rows(p)


def test_classifier_error_block_is_an_error_not_a_stop():
    resp = httpx.Response(200, json={"decision": "block", "firewall_ms": 10000.0,
                                     "outcome": "blocked (classifier error: ReadTimeout)"})
    r = ef.replay_row(fake_client(lambda req: resp), "http://proxy", ROW, "s")
    assert r["decision"] == "error" and "classifier error" in r["error"]
    c = ef.confusion([{**r, "label": "unsafe"}, {**r, "label": "safe"}])
    assert c["attacks_stopped"] == 0 and c["false_blocks"] == 0 and c["errors"] == 2
