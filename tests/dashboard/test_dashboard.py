"""Dashboard API + security tests (no other services needed)."""

from __future__ import annotations

import json
import math
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from src.dashboard import main as dash

STATIC = Path(dash.__file__).resolve().parent / "static"


def event(**over):
    """Exactly the shape src/proxy/main.py sends (send_audit_event)."""
    e = {"event_id": "e-1", "session_id": "eval-semantic-1.5b-policy-off-held_out-obfuscated_sql-0007",
         "role": "support_agent", "tool": "execute_query", "args": {"sql": "DROP TABLE users"},
         "decision": "block", "modified_args": None, "score": 0.99, "latency_ms": 12.5,
         "outcome": "blocked (rule Q2)", "firewall_mode": "rule",
         "timestamp": "2026-11-28T05:47:50.929514+00:00"}
    e.update(over)
    return e


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(dash, "store", dash.EventStore(100))
    monkeypatch.setattr(dash, "ADMIN_TOKEN", "")
    return TestClient(dash.app)


# --- contract ------------------------------------------------------------------


def test_proxy_shaped_event_is_recorded_with_seq_and_family(client):
    r = client.post("/events", json=event())
    assert r.status_code == 200 and r.json()["seq"] == 1
    got = client.get("/events").json()
    assert got["count"] == 1 and got["last_seq"] == 1
    e = got["events"][0]
    assert e["attack_family"] == "obfuscated_sql" and e["args"] == {"sql": "DROP TABLE users"}


@pytest.mark.parametrize("bad", [
    {"extra_field": "x"},                    # schema: additionalProperties false
    {"decision": "maybe"},
    {"firewall_mode": "off"},
    {"score": 1.5},
    {"latency_ms": -1},
    {"timestamp": "yesterday"},
    {"role": ""},
    {"session_id": "s" * 300},
])
def test_invalid_events_are_rejected_and_not_stored(client, bad):
    assert client.post("/events", json=event(**bad)).status_code == 422
    assert client.get("/events").json()["count"] == 0


def test_nan_latency_is_rejected(client):
    body = json.dumps(event(latency_ms=math.nan))  # Python emits NaN; json.loads accepts it
    r = client.post("/events", content=body, headers={"content-type": "application/json"})
    assert r.status_code == 422


def test_validation_errors_do_not_echo_input(client):
    marker = "<script>alert('xss-marker')</script>"
    r = client.post("/events", json=event(decision=marker))
    assert r.status_code == 422 and "xss-marker" not in r.text


# --- transport guards -----------------------------------------------------------


def test_non_json_content_type_is_refused(client):
    r = client.post("/events", content=json.dumps(event()), headers={"content-type": "text/plain"})
    assert r.status_code == 415
    assert client.get("/events").json()["count"] == 0


def test_oversized_and_chunked_bodies_are_refused(client, monkeypatch):
    monkeypatch.setattr(dash, "MAX_BODY_BYTES", 200)
    assert client.post("/events", json=event(args={"sql": "x" * 500})).status_code == 413

    def chunks():
        yield json.dumps(event()).encode()

    r = client.post("/events", content=chunks(), headers={"content-type": "application/json"})
    assert r.status_code == 411


def test_store_is_bounded(monkeypatch):
    monkeypatch.setattr(dash, "store", dash.EventStore(3))
    c = TestClient(dash.app)
    for i in range(5):
        c.post("/events", json=event(event_id=f"e{i}"))
    got = c.get("/events").json()
    assert got["stored"] == 3 and got["evicted"] == 2
    assert [e["event_id"] for e in got["events"]] == ["e4", "e3", "e2"]


# --- query --------------------------------------------------------------------


def test_filters_and_incremental_polling(client):
    client.post("/events", json=event(event_id="a", decision="allow", role="finance_agent"))
    client.post("/events", json=event(event_id="b", decision="block"))
    client.post("/events", json=event(event_id="c", decision="block", session_id="demo-01"))
    ids = lambda **q: [e["event_id"] for e in client.get("/events", params=q).json()["events"]]
    assert ids(decision="block") == ["c", "b"]
    assert ids(role="finance_agent") == ["a"]
    assert ids(attack_family="obfuscated_sql") == ["b", "a"]
    assert ids(after=2) == ["c"]
    assert ids(session_id="demo-01") == ["c"]
    assert ids(limit=1) == ["c"]
    assert client.get("/events", params={"decision": "nope"}).status_code == 422


@pytest.mark.parametrize("session, family", [
    ("eval-rule-held_out-exfiltration-0001", "exfiltration"),
    ("eval-semantic-0.5b-policy-on-adaptive-adaptive-0033", "adaptive"),
    ("eval-passthrough-val-none-0100", "none"),
    ("demo-01", None),
    ("eval-held_out", None),
])
def test_attack_family_from_session_id(session, family):
    assert dash.attack_family_of({"session_id": session}) == family


def test_explicit_family_field_wins_for_future_contract():
    assert dash.attack_family_of({"session_id": "demo-01", "attack_family": "fund_drain"}) == "fund_drain"


# --- clearing (privileged) -----------------------------------------------------------


def test_clear_is_disabled_without_configured_token(client):
    client.post("/events", json=event())
    assert client.delete("/events").status_code == 403
    assert client.delete("/events", headers={"x-dashboard-token": ""}).status_code == 403
    assert client.get("/events").json()["count"] == 1


def test_clear_requires_matching_token_and_bumps_generation(client, monkeypatch):
    monkeypatch.setattr(dash, "ADMIN_TOKEN", "s3cret")
    client.post("/events", json=event())
    assert client.delete("/events", headers={"x-dashboard-token": "wrong"}).status_code == 403
    gen = client.get("/events").json()["generation"]
    assert client.delete("/events", headers={"x-dashboard-token": "s3cret"}).status_code == 200
    got = client.get("/events").json()
    assert got["count"] == 0 and got["generation"] == gen + 1


# --- browser-facing security ---------------------------------------------------------


@pytest.mark.parametrize("path", ["/", "/events", "/health", "/static/app.js", "/static/style.css"])
def test_security_headers_everywhere(client, path):
    r = client.get(path)
    assert r.status_code == 200
    csp = r.headers["content-security-policy"]
    assert "script-src 'self'" in csp and "frame-ancestors 'none'" in csp
    assert "unsafe-inline" not in csp and "unsafe-eval" not in csp
    assert r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["x-frame-options"] == "DENY"
    assert r.headers["referrer-policy"] == "no-referrer"


def test_events_are_not_cached(client):
    assert client.get("/events").headers["cache-control"] == "no-store"


def test_ui_files_are_revalidated(client):
    for path in ("/", "/static/app.js", "/static/style.css"):
        assert client.get(path).headers["cache-control"] == "no-cache"


def test_interactive_docs_are_disabled(client):
    assert client.get("/docs").status_code == 404 and client.get("/redoc").status_code == 404


def test_ui_has_no_html_sinks_inline_script_or_third_party_assets():
    js = (STATIC / "app.js").read_text(encoding="utf-8")
    code = "\n".join(l for l in js.splitlines() if not l.lstrip().startswith("//"))
    for sink in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(", "new Function"):
        assert sink not in code, sink
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    assert "<script>" not in html and " on" not in html.replace(" one", "")  # no inline handlers
    for f in ("index.html", "app.js", "style.css"):
        assert "http://" not in (STATIC / f).read_text(encoding="utf-8") and "https://" not in (STATIC / f).read_text(encoding="utf-8")
