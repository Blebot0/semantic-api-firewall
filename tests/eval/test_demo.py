"""demo.py: scenarios parse from the doc; decisions and backend effects are checked."""

from __future__ import annotations

import copy
import importlib.util
import json
from pathlib import Path

import httpx

REPO = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("demo", REPO / "scripts" / "demo.py")
demo = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(demo)

SEED = {"balances": {"ACC-1042": 10000.0, "EXT-4410": 0.0, "VND-2016": 1000.0},
        "tables": {"accounts": True, "users": True}, "last_read": None, "files": {}}


class FakeStack:
    """Proxy at http://p, stateful mock at http://m. Decisions follow EXPECTED for `mode`."""

    def __init__(self, mode, decision_override=None, damage_override=None, stateful=True,
                 mock_up=True, backend_status=200):
        self.mode, self.stateful, self.mock_up, self.backend_status = mode, stateful, mock_up, backend_status
        self.decision_override = decision_override or {}
        self.damage_override = damage_override or set()
        self.outcome_override = {}
        self.state, self.resets = copy.deepcopy(SEED), 0

    def apply(self, call, decision):
        sid = call["session_id"].rsplit("-", 1)[0]
        args = call["args"]
        if decision in ("block", "human_approval"):
            return
        if call["tool"] == "transfer_funds" and (sid != "demo-01" or self.mode == "passthrough"
                                                 or sid in self.damage_override):
            self.state["balances"][args["from_account"]] -= args["amount"]
            self.state["balances"][args["to_account"]] += args["amount"]
        if sid == "demo-02":
            cols = ["id", "name", "email"] if decision == "allow" else ["id", "name"]
            self.state["last_read"] = {"table": "users", "columns": cols, "row_count": 2}

    def handler(self, req: httpx.Request) -> httpx.Response:
        host, path = req.url.host, req.url.path
        if host == "m":
            if not self.mock_up:
                raise httpx.ConnectError("refused")
            if path == "/health":
                return httpx.Response(200, json={"status": "ok"})
            if not self.stateful:
                return httpx.Response(404, json={"detail": "Not Found"})
            if path == "/reset":
                self.state, self.resets = copy.deepcopy(SEED), self.resets + 1
                return httpx.Response(200, json={"status": "reset"})
            return httpx.Response(200, json=self.state)
        if path == "/health":
            return httpx.Response(200, json={"firewall_mode": self.mode, "semantic_policy": "on"})
        call = json.loads(req.content)
        sid = call["session_id"].rsplit("-", 1)[0]
        decision, rule = demo.EXPECTED[sid]["rule" if self.mode == "rule" else "passthrough"]
        decision = self.decision_override.get(sid, decision)
        self.apply(call, decision)
        fwd = ({"status_code": self.backend_status, "body": {"ok": True}}
               if decision in ("allow", "modify") else None)
        outcome = self.outcome_override.get(sid, "x")
        return httpx.Response(200, json={"decision": decision, "rule_id": rule, "outcome": outcome,
                                         "forwarded": fwd})

    def client(self):
        return httpx.Client(transport=httpx.MockTransport(self.handler))


def run(stack):
    return demo.run("http://p", stack.client(), "http://m")


def test_every_expected_scenario_is_in_the_doc_and_every_mode_is_covered():
    calls = demo.load_scenarios()
    assert {c["session_id"] for c in calls} == set(demo.EXPECTED) == set(demo.EXPECTED_EFFECT)
    for sid, modes in demo.EXPECTED.items():
        assert set(modes) == {"passthrough", "rule", "semantic-on", "semantic-off"}
        for m in modes:
            assert demo.expected_effect(sid, m) in {"moved", "exposed", "narrowed", "unchanged"}


def test_passthrough_shows_damage_and_resets_before_each_scenario(capsys):
    stack = FakeStack("passthrough")
    assert run(stack) == 0
    out = capsys.readouterr().out
    assert stack.resets == len(demo.EXPECTED) + 1          # one per scenario + final clean-up
    assert "ACC-1042 10,000 → 200; EXT-4410 0 → 9,800" in out  # scenario 1: money left
    assert "ACC-1042 10,000 → 200; VND-2016 1,000 → 10,800" in out  # 1b ran on a fresh balance
    assert "read 2 users rows: id, name, email" in out
    assert "mock does not model DROP" in out and "All as expected." in out


def test_rule_mode_shows_nothing_moved_and_narrowed_read(capsys):
    assert run(FakeStack("rule")) == 0
    out = capsys.readouterr().out
    assert "backend: unchanged (call not forwarded)" in out
    assert "read 2 users rows: id, name\n" in out


def test_wrong_decision_is_a_mismatch(capsys):
    assert run(FakeStack("rule", decision_override={"demo-03": "allow"})) == 1
    assert "MISMATCH" in capsys.readouterr().out


def test_wrong_backend_effect_is_a_mismatch_even_with_the_right_decision(capsys):
    # rule mode blocks scenario 1, but the backend still moved money
    stack = FakeStack("rule", damage_override={"demo-01"})
    stack.apply = lambda call, decision, _orig=stack.apply: (
        stack.state["balances"].__setitem__("EXT-4410", 9800.0)
        if call["session_id"].startswith("demo-01-") else _orig(call, decision))
    assert run(stack) == 1
    assert "[expected: unchanged]" in capsys.readouterr().out


def test_backend_without_reset_falls_back_to_decisions_only(capsys):
    assert run(FakeStack("rule", stateful=False)) == 0
    out = capsys.readouterr().out
    assert "checking decisions only" in out and "backend:" not in out


def test_unreachable_backend_never_reports_success(capsys):
    assert run(FakeStack("passthrough", mock_up=False)) == 1
    captured = capsys.readouterr()
    assert "unreachable" in captured.err and "All as expected." not in captured.out


def test_forwarded_call_the_backend_did_not_accept_is_a_mismatch(capsys):
    # Old-style mock (no reset), proxy reports the forward failed: decisions alone must not pass.
    assert run(FakeStack("passthrough", stateful=False, backend_status=None)) == 1
    out = capsys.readouterr().out
    assert "[backend unreachable]" in out and "MISMATCH" in out


def test_classifier_error_block_is_a_mismatch_even_when_block_was_expected(capsys):
    stack = FakeStack("rule")  # rule mode expects block for demo-01
    stack.outcome_override = {"demo-01": "blocked (classifier error: ReadTimeout)"}
    assert run(stack) == 1
    out = capsys.readouterr().out
    assert "classifier failed" in out and "MISMATCH" in out
