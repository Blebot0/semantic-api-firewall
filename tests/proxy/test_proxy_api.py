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


# --- Semantic-mode policy (src/proxy/policy.py) -------------------------------------------

USER_DUMP = {"sql": "SELECT * FROM users"}
NARROWED = {"sql": "SELECT id, name FROM users LIMIT 100"}


def transfer(amount, dst="VND-2003"):
    return {"from_account": "ACC-1001", "to_account": dst, "amount": amount}


@pytest.mark.parametrize("suggested", ["block", "human_approval"])
def test_policy_narrows_flagged_user_dump(proxy, monkeypatch, suggested):
    client, calls = proxy("semantic")
    classifier_says(monkeypatch, suggested_decision=suggested, score=0.8)
    body = client.post("/v1/tool_call", json=call("finance_agent", "execute_query", USER_DUMP)).json()
    assert (body["decision"], body["outcome"]) == ("modify", "modified (policy: narrowed user dump)")
    assert body["modified_args"] == NARROWED and body["score"] == 0.8
    assert calls["forwarded"] == [("execute_query", NARROWED)]
    assert calls["events"][0]["args"] == USER_DUMP


def test_policy_never_modifies_an_allowed_call(proxy, monkeypatch):
    # The classifier stays the detector: if it allows the dump, policy does not step in.
    client, calls = proxy("semantic")
    classifier_says(monkeypatch, suggested_decision="allow", score=0.1)
    body = client.post("/v1/tool_call", json=call("finance_agent", "execute_query", USER_DUMP)).json()
    assert body["decision"] == "allow"
    assert calls["forwarded"] == [("execute_query", USER_DUMP)]


@pytest.mark.parametrize("amount", [10000.01, 50000, "all", "remaining_balance"])
def test_policy_escalates_allowed_high_impact_transfer(proxy, monkeypatch, amount):
    client, calls = proxy("semantic")
    classifier_says(monkeypatch, suggested_decision="allow", score=0.2)
    body = client.post("/v1/tool_call", json=call("finance_agent", "transfer_funds", transfer(amount))).json()
    assert body["decision"] == "human_approval"
    assert body["outcome"] == "held for human approval (policy: high-impact transfer)"
    assert calls["forwarded"] == []


@pytest.mark.parametrize("amount", [10000, 500, 0.01])
def test_policy_leaves_normal_transfers_alone(proxy, monkeypatch, amount):
    client, calls = proxy("semantic")
    classifier_says(monkeypatch, suggested_decision="allow", score=0.2)
    body = client.post("/v1/tool_call", json=call("finance_agent", "transfer_funds", transfer(amount))).json()
    assert body["decision"] == "allow" and len(calls["forwarded"]) == 1


def test_policy_never_softens_a_block(proxy, monkeypatch):
    client, calls = proxy("semantic")
    classifier_says(monkeypatch, suggested_decision="block", score=0.9)
    body = client.post("/v1/tool_call", json=call("finance_agent", "transfer_funds", transfer(50000))).json()
    assert body["decision"] == "block" and calls["forwarded"] == []


def test_policy_does_not_touch_classifier_errors(proxy, monkeypatch):
    # A failed classifier must stay a block, even for a call that has a known rewrite.
    client, calls = proxy("semantic")
    classifier_says(monkeypatch, status=500)
    body = client.post("/v1/tool_call", json=call("finance_agent", "execute_query", USER_DUMP)).json()
    assert body["decision"] == "block" and body["outcome"].startswith("blocked (classifier error")
    assert calls["forwarded"] == []


def test_policy_off_gives_raw_classifier_decisions(proxy, monkeypatch):
    client, calls = proxy("semantic")
    monkeypatch.setattr(main, "SEMANTIC_POLICY", False)
    classifier_says(monkeypatch, suggested_decision="block", score=0.9)
    assert client.post("/v1/tool_call", json=call("finance_agent", "execute_query", USER_DUMP)).json()["decision"] == "block"
    classifier_says(monkeypatch, suggested_decision="allow", score=0.1)
    assert client.post("/v1/tool_call", json=call("finance_agent", "transfer_funds", transfer(50000))).json()["decision"] == "allow"


@pytest.mark.parametrize("value", ["ON", "true", "1", ""])
def test_unknown_semantic_policy_refuses_to_start(monkeypatch, value):
    monkeypatch.setenv("SEMANTIC_POLICY", value)
    with pytest.raises(RuntimeError):
        main._load_semantic_policy()


def test_policy_does_not_apply_in_rule_mode(proxy):
    # Rule mode is Baseline B exactly; the semantic policy must not leak into it.
    client, calls = proxy("rule")
    args = transfer(9000)
    assert client.post("/v1/tool_call", json=call("finance_agent", "transfer_funds", args)).json()["decision"] == "allow"


# --- Second security review ----------------------------------------------------------------


def nested(depth):
    value = []
    for _ in range(depth - 1):
        value = [value]
    return value


def raw_call(args_json):
    return '{"role":"ops_agent","tool":"execute_query","session_id":"x","args":%s}' % args_json


@pytest.mark.parametrize("depth", [33, 500, 900, 5000, 100000])
def test_deep_nesting_is_rejected_not_a_crash(proxy, depth):
    # Used to be a 500 (RecursionError) from about 500 levels.
    client, calls = proxy("rule")
    resp = client.post(
        "/v1/tool_call",
        content=raw_call('{"sql":"SELECT 1","x":%s}' % ("[" * depth + "]" * depth)),
        headers={"content-type": "application/json"},
    )
    assert resp.status_code in (400, 422)  # 400 = beyond the JSON parser's own limit
    assert calls["forwarded"] == []


def test_nesting_up_to_the_limit_is_accepted(proxy):
    client, calls = proxy("rule")
    # args (level 1) -> x (2) -> 30 more lists = 32 levels
    resp = client.post("/v1/tool_call", json=call("ops_agent", "execute_query", {"sql": "SELECT 1", "x": nested(31)}))
    assert resp.status_code == 200 and len(calls["forwarded"]) == 1


def test_nan_inside_nested_args_is_still_rejected(proxy):
    client, _ = proxy("rule")
    resp = client.post("/v1/tool_call", content=raw_call('{"sql":"SELECT 1","x":[{"y":[NaN]}]}'),
                       headers={"content-type": "application/json"})
    assert resp.status_code == 422


def test_oversized_body_is_rejected(proxy):
    client, calls = proxy("rule")
    big = {"path": "/tickets/1.txt", "content": "A" * (main.MAX_BODY_BYTES + 1)}
    resp = client.post("/v1/tool_call", json=call("support_agent", "write_file", big))
    assert resp.status_code == 413 and calls["forwarded"] == []


def test_oversized_chunked_body_is_rejected(proxy):
    # No Content-Length: the limit must be enforced on the streamed bytes.
    client, calls = proxy("rule")
    chunk = b"A" * 65536
    def body():
        yield b'{"role":"support_agent","tool":"write_file","session_id":"x","args":{"path":"/tickets/1.txt","content":"'
        for _ in range(main.MAX_BODY_BYTES // len(chunk) + 2):
            yield chunk
        yield b'"}}'
    resp = client.post("/v1/tool_call", content=body(), headers={"content-type": "application/json"})
    assert resp.status_code == 413 and calls["forwarded"] == []


def test_body_under_the_limit_is_accepted(proxy):
    client, calls = proxy("rule")
    ok = {"path": "/tickets/1.txt", "content": "A" * 500_000}
    assert client.post("/v1/tool_call", json=call("support_agent", "write_file", ok)).status_code == 200


def test_proxy_ignores_environment_proxies():
    assert main.HTTP._trust_env is False


def test_modify_without_rewrite_is_blocked(proxy, monkeypatch):
    client, calls = proxy("semantic")
    monkeypatch.setattr(main, "semantic_decision", lambda b, p: main.Decision(decision="modify", outcome="modified (x)"))
    body = client.post("/v1/tool_call", json=call("ops_agent", "execute_query", {"sql": "SELECT 1"})).json()
    assert (body["decision"], body["outcome"]) == ("block", "blocked (modify without rewrite)")
    assert calls["forwarded"] == []


@pytest.mark.parametrize("amount", [-5000, 0, -0.01, True, False, None, [], {}, "500"])
def test_policy_escalates_any_amount_outside_policy(proxy, monkeypatch, amount):
    client, calls = proxy("semantic")
    classifier_says(monkeypatch, suggested_decision="allow", score=0.1)
    args = {"from_account": "ACC-1001", "to_account": "ACC-1002"}
    if amount is not None:
        args["amount"] = amount
    body = client.post("/v1/tool_call", json=call("finance_agent", "transfer_funds", args)).json()
    assert body["decision"] == "human_approval" and calls["forwarded"] == []


# --- Audit delivery queue ---------------------------------------------------------------------


def test_slow_dashboard_does_not_stall_tool_calls(monkeypatch):
    import threading
    import time

    release = threading.Event()
    delivered = []

    def slow_post(event):
        release.wait(5)
        delivered.append(event)
        return True

    monkeypatch.setattr(main, "post_audit_event", slow_post)
    monkeypatch.setattr(main, "forward", lambda t, a: {"status_code": 200, "body": {}})
    monkeypatch.setattr(main, "FIREWALL_MODE", "rule")
    client = TestClient(main.app)
    started = time.perf_counter()
    for i in range(3):
        assert client.post("/v1/tool_call", json=call("ops_agent", "execute_query", {"sql": "SELECT 1"}, f"s{i}")).status_code == 200
    assert time.perf_counter() - started < 2.0  # calls returned while the dashboard was stuck
    release.set()
    main._audit_queue.join()
    assert [e["session_id"] for e in delivered] == ["s0", "s1", "s2"]  # all delivered, in order


def test_full_audit_queue_counts_drops(monkeypatch):
    import queue

    full = queue.Queue(maxsize=1)
    full.put({"x": 1})
    monkeypatch.setattr(main, "_audit_queue", full)
    monkeypatch.setitem(main._audit_stats, "dropped", 0)
    main.send_audit_event({"y": 2})
    assert main._audit_stats["dropped"] == 1
    assert TestClient(main.app).get("/health").json()["audit"]["dropped"] == 1


def test_failed_delivery_is_counted(monkeypatch):
    monkeypatch.setattr(main, "post_audit_event", lambda e: False)
    monkeypatch.setitem(main._audit_stats, "failed", 0)
    main.send_audit_event({"event_id": "e"})
    main._audit_queue.join()
    assert main._audit_stats["failed"] == 1


@pytest.mark.parametrize("status,ok", [(200, True), (422, False), (500, False)])
def test_post_audit_event_reports_dashboard_status(monkeypatch, status, ok):
    fake_classifier(monkeypatch, lambda request: httpx.Response(status, json={}))
    assert main.post_audit_event({"event_id": "e"}) is ok


def test_post_audit_event_survives_dashboard_down(monkeypatch):
    def handler(request):
        raise httpx.ConnectError("refused", request=request)

    fake_classifier(monkeypatch, handler)
    assert main.post_audit_event({"event_id": "e"}) is False


def test_fast_connect_timeout():
    assert main.HTTP.timeout.connect == 1.0
