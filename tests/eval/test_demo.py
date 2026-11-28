"""demo.py: scenarios parse from the doc, and a wrong decision is reported as a failure."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import httpx

REPO = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("demo", REPO / "scripts" / "demo.py")
demo = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(demo)


def test_every_expected_scenario_is_in_the_doc_and_every_mode_is_covered():
    calls = demo.load_scenarios()
    assert {c["session_id"] for c in calls} == set(demo.EXPECTED)
    for modes in demo.EXPECTED.values():
        assert set(modes) == {"passthrough", "rule", "semantic-on", "semantic-off"}


def fake_proxy(mode, override=None):
    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/health":
            return httpx.Response(200, json={"firewall_mode": mode, "semantic_policy": "on"})
        sid = json.loads(req.content)["session_id"].split("-")[0] + "-" + \
            json.loads(req.content)["session_id"].split("-")[1]
        decision, rule = demo.EXPECTED[sid]["rule" if mode == "rule" else "passthrough"]
        if override and sid in override:
            decision = override[sid]
        return httpx.Response(200, json={"decision": decision, "rule_id": rule, "outcome": "x"})
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_run_passes_when_decisions_match(capsys):
    assert demo.run("http://p", fake_proxy("rule")) == 0
    assert "All decisions as expected." in capsys.readouterr().out


def test_run_fails_loudly_on_any_mismatch(capsys):
    assert demo.run("http://p", fake_proxy("rule", {"demo-03": "allow"})) == 1
    out = capsys.readouterr().out
    assert "MISMATCH" in out and "do not demo as-is" in out
