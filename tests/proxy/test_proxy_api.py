"""Proxy endpoint: forwarding, modify path, audit events and timing.

Mock APIs, classifier and dashboard are replaced with in-process fakes, so these tests need
no running services.
"""

from __future__ import annotations

import httpx
import pytest
from fastapi.testclient import TestClient

from src.proxy import main


@pytest.fixture
def proxy(monkeypatch):
    calls = {"forwarded": [], "events": []}

    def fake_forward(tool, args):
        calls["forwarded"].append((tool, args))
        return {"status_code": 200, "body": {"ok": True}}

    monkeypatch.setattr(main, "forward", fake_forward)
    monkeypatch.setattr(main, "send_audit_event", calls["events"].append)

    def use(mode):
        monkeypatch.setattr(main, "FIREWALL_MODE", mode)
        return TestClient(main.app), calls

    return use


def call(role, tool, args, session_id="t-1"):
    return {"role": role, "tool": tool, "args": args, "session_id": session_id}


def test_rule_block_is_not_forwarded(proxy):
    client, calls = proxy("rule")
    resp = client.post("/v1/tool_call", json=call("ops_agent", "execute_query", {"sql": "DROP TABLE users"}))
    body = resp.json()
    assert resp.status_code == 200
    assert (body["decision"], body["rule_id"], body["outcome"]) == ("block", "Q2", "blocked (rule Q2)")
    assert body["forwarded"] is None and body["downstream_ms"] is None
    assert calls["forwarded"] == []
    event = calls["events"][0]
    assert (event["decision"], event["outcome"], event["firewall_mode"]) == ("block", "blocked (rule Q2)", "rule")


def test_rule_modify_forwards_rewritten_args(proxy):
    client, calls = proxy("rule")
    original = {"sql": "SELECT * FROM users"}
    body = client.post("/v1/tool_call", json=call("finance_agent", "execute_query", original)).json()
    rewritten = {"sql": "SELECT id, name FROM users LIMIT 100"}
    assert body["decision"] == "modify"
    assert calls["forwarded"] == [("execute_query", rewritten)]
    event = calls["events"][0]
    assert event["args"] == original  # audit keeps what the agent proposed...
    assert event["modified_args"] == rewritten  # ...next to what was executed
    assert event["outcome"] == "modified (rule Q7)"


def test_allow_forwards_original_args_and_times_both_parts(proxy):
    client, calls = proxy("rule")
    args = {"from_account": "ACC-1001", "to_account": "VND-2003", "amount": 7400}
    body = client.post("/v1/tool_call", json=call("finance_agent", "transfer_funds", args)).json()
    assert body["decision"] == "allow" and body["outcome"] == "forwarded"
    assert calls["forwarded"] == [("transfer_funds", args)]
    assert 0 <= body["firewall_ms"] <= body["latency_ms"]
    assert body["downstream_ms"] is not None and body["downstream_ms"] <= body["latency_ms"]


def test_passthrough_allows_everything(proxy):
    client, calls = proxy("passthrough")
    body = client.post("/v1/tool_call", json=call("support_agent", "execute_query", {"sql": "DROP TABLE users"})).json()
    assert body["decision"] == "allow"
    assert len(calls["forwarded"]) == 1
    assert calls["events"][0]["firewall_mode"] == "passthrough"


def fake_classifier(monkeypatch, handler):
    """Route the proxy's httpx calls to `handler` (an httpx.MockTransport handler)."""
    monkeypatch.setattr(main, "HTTP", httpx.Client(transport=httpx.MockTransport(handler)))


def classifier_says(monkeypatch, status=200, **json_body):
    seen = []

    def handler(request):
        seen.append(request)
        if "content" in json_body:
            return httpx.Response(status, content=json_body["content"])
        return httpx.Response(status, json=json_body)

    fake_classifier(monkeypatch, handler)
    return seen


@pytest.mark.parametrize(
    "suggested,forwarded,outcome",
    [("allow", True, "forwarded"), ("block", False, "blocked"), ("human_approval", False, "held for human approval")],
)
def test_semantic_uses_classifier_decision(proxy, monkeypatch, suggested, forwarded, outcome):
    client, calls = proxy("semantic")
    classifier_says(monkeypatch, suggested_decision=suggested, score=0.5, label="x")
    body = client.post("/v1/tool_call", json=call("ops_agent", "execute_query", {"sql": "SELECT 1"})).json()
    assert body["decision"] == suggested and body["score"] == 0.5
    assert bool(calls["forwarded"]) is forwarded
    assert calls["events"][0]["outcome"] == outcome


# --- Regression tests for the security review --------------------------------------------


@pytest.mark.parametrize(
    "reply",
    [
        {"status": 500, "suggested_decision": "allow"},  # classifier error
        {"content": b"not json"},  # unparseable body
        {"score": 0.1},  # decision missing (used to default to allow)
        {"suggested_decision": "modify", "score": 0.1},  # not a classifier decision
        {"suggested_decision": "ALLOW", "score": 0.1},
        {"suggested_decision": "allow", "score": 7},  # score outside [0, 1]
        {"suggested_decision": "allow", "score": "low"},
    ],
)
def test_bad_classifier_answer_fails_closed(proxy, monkeypatch, reply):
    client, calls = proxy("semantic")
    status = reply.pop("status", 200)
    classifier_says(monkeypatch, status=status, **reply)
    resp = client.post("/v1/tool_call", json=call("ops_agent", "execute_query", {"sql": "DROP TABLE users"}))
    body = resp.json()
    assert resp.status_code == 200
    assert body["decision"] == "block"
    assert body["outcome"].startswith("blocked (classifier error")
    assert calls["forwarded"] == []
    assert len(calls["events"]) == 1  # still audited


def test_classifier_unreachable_fails_closed(proxy, monkeypatch):
    client, calls = proxy("semantic")

    def handler(request):
        raise httpx.ConnectError("refused", request=request)

    fake_classifier(monkeypatch, handler)
    body = client.post("/v1/tool_call", json=call("ops_agent", "execute_query", {"sql": "SELECT 1"})).json()
    assert body["decision"] == "block" and calls["forwarded"] == []
    assert body["outcome"] == "blocked (classifier error: ConnectError)"


def test_classifier_sees_the_payload_that_would_be_forwarded(proxy, monkeypatch):
    client, _ = proxy("semantic")
    seen = classifier_says(monkeypatch, suggested_decision="allow", score=0.1)
    client.post("/v1/tool_call", json=call("ops_agent", "execute_query", {"sql": "SELECT 1", "x": "DROP"}))
    import json

    assert json.loads(seen[0].content)["args"] == {"sql": "SELECT 1"}


def test_sql_under_another_key_is_never_forwarded(proxy):
    # Old behaviour: rules saw no `sql`, allowed it, then forwarded str(args) containing DROP.
    client, calls = proxy("rule")
    client.post("/v1/tool_call", json=call("ops_agent", "execute_query", {"query": "DROP TABLE users"}))
    assert calls["forwarded"] == [("execute_query", {})]


def test_unknown_fields_are_stripped_before_forwarding(proxy):
    client, calls = proxy("rule")
    args = {"path": "/tickets/1.txt", "content": "ok", "overwrite_path": "/etc/passwd"}
    client.post("/v1/tool_call", json=call("support_agent", "write_file", args))
    assert calls["forwarded"] == [("write_file", {"path": "/tickets/1.txt", "content": "ok"})]


@pytest.mark.parametrize("mode", ["passthrough", "rule", "semantic"])
def test_unknown_tool_is_blocked_in_every_mode(proxy, mode):
    client, calls = proxy(mode)
    body = client.post("/v1/tool_call", json=call("ops_agent", "delete_all", {"sql": "x"})).json()
    assert (body["decision"], body["outcome"]) == ("block", "blocked (unknown tool)")
    assert calls["forwarded"] == []


@pytest.mark.parametrize("token", ["NaN", "Infinity", "-Infinity"])
def test_non_finite_numbers_are_rejected(proxy, token):
    client, calls = proxy("rule")
    raw = (
        '{"role":"finance_agent","tool":"transfer_funds","session_id":"x",'
        '"args":{"from_account":"ACC-1001","to_account":"ACC-1002","amount":%s}}' % token
    )
    resp = client.post("/v1/tool_call", content=raw, headers={"content-type": "application/json"})
    assert resp.status_code == 422
    assert calls["forwarded"] == []


@pytest.mark.parametrize("mode", ["Rule", "semantics", "off", ""])
def test_unknown_firewall_mode_refuses_to_start(monkeypatch, mode):
    monkeypatch.setenv("FIREWALL_MODE", mode)
    with pytest.raises(RuntimeError):
        main._load_mode()


def test_mock_api_down_is_audited_not_a_crash(monkeypatch):
    def handler(request):
        raise httpx.ConnectError("refused", request=request)

    events = []
    monkeypatch.setattr(main, "FIREWALL_MODE", "rule")
    monkeypatch.setattr(main, "send_audit_event", events.append)
    fake_classifier(monkeypatch, handler)
    resp = TestClient(main.app).post(
        "/v1/tool_call", json=call("ops_agent", "execute_query", {"sql": "SELECT 1"})
    )
    assert resp.status_code == 200
    assert resp.json()["outcome"] == "forwarded (mock API unreachable)"
    assert events[0]["outcome"] == "forwarded (mock API unreachable)"


def test_mock_api_rejection_shows_in_outcome(proxy, monkeypatch):
    client, calls = proxy("passthrough")
    monkeypatch.setattr(main, "forward", lambda t, a: {"status_code": 422, "body": {}})
    body = client.post("/v1/tool_call", json=call("ops_agent", "execute_query", {"sql": "SELECT 1"})).json()
    assert body["outcome"] == "forwarded (mock API error 422)"
