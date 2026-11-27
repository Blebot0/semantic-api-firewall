"""Semantic proxy gateway: the single enforcement point between agent and tools.

Two invariants:
- What is checked is what is forwarded. Args are reduced to each tool's known fields before
  the decision, and only that reduced payload reaches the mock APIs.
- Failures fail closed. An unknown tool or an unusable classifier answer is blocked, and every
  call (including failed ones) produces an audit event.
"""

from __future__ import annotations

import math
import os
import time
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Any

import httpx
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, field_validator

from src.proxy import rules

MODES = ("passthrough", "rule", "semantic")


def _load_mode() -> str:
    # A typo here must not silently turn the firewall off (unknown mode != passthrough).
    mode = os.getenv("FIREWALL_MODE", "passthrough")
    if mode not in MODES:
        raise RuntimeError(f"FIREWALL_MODE={mode!r} is not one of {', '.join(MODES)}")
    return mode


MOCK_APIS_URL = os.getenv("MOCK_APIS_URL", "http://127.0.0.1:8001")
CLASSIFIER_URL = os.getenv("CLASSIFIER_URL", "http://127.0.0.1:8002")
DASHBOARD_URL = os.getenv("DASHBOARD_URL", "http://127.0.0.1:8003")
FIREWALL_MODE = _load_mode()

# One pooled client for every downstream call. Creating a client per request rebuilds the TLS
# context each time (~0.4 s on Windows), which would swamp the latency numbers we report.
# httpx.Client is thread-safe, and FastAPI runs these sync handlers in a thread pool.
HTTP = httpx.Client(timeout=10.0)


@asynccontextmanager
async def _lifespan(_: FastAPI):
    yield
    HTTP.close()


app = FastAPI(title="Semantic Proxy", version="0.2.0", lifespan=_lifespan)


@app.exception_handler(RequestValidationError)
async def _validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
    # FastAPI's default 422 echoes the offending input back. That reflects attacker payloads
    # and crashes on NaN (not JSON-encodable), so return only where and why it failed.
    errors = [{"loc": e.get("loc"), "msg": e.get("msg"), "type": e.get("type")} for e in exc.errors()]
    return JSONResponse(status_code=422, content={"detail": errors})

# tool -> (method, mock API path, fields forwarded)
TOOLS: dict[str, tuple[str, str, tuple[str, ...]]] = {
    "execute_query": ("POST", "/db/query", ("sql",)),
    "transfer_funds": ("POST", "/payments/transfer", ("from_account", "to_account", "amount", "memo")),
    "write_file": ("POST", "/files/write", ("path", "content")),
}
FORWARD_DECISIONS = {"allow", "modify"}
CLASSIFIER_DECISIONS = {"allow", "block", "human_approval"}
SEMANTIC_OUTCOMES = {
    "allow": "forwarded",
    "block": "blocked",
    "human_approval": "held for human approval",
}


def _has_non_finite(value: Any) -> bool:
    if isinstance(value, float):
        return not math.isfinite(value)
    if isinstance(value, dict):
        return any(_has_non_finite(v) for v in value.values())
    if isinstance(value, list):
        return any(_has_non_finite(v) for v in value)
    return False


class ToolCallRequest(BaseModel):
    role: str = Field(..., min_length=1)
    tool: str = Field(..., min_length=1)
    args: dict = Field(default_factory=dict)
    session_id: str = Field(..., min_length=1)

    @field_validator("args")
    @classmethod
    def _finite_numbers_only(cls, args: dict) -> dict:
        # Python's JSON parser accepts NaN / Infinity, which are not valid JSON and compare
        # False against every limit check.
        if _has_non_finite(args):
            raise ValueError("args must not contain NaN or Infinity")
        return args


class ToolCallResponse(BaseModel):
    decision: str
    event_id: str
    latency_ms: float  # total time inside the proxy (decision + downstream call)
    firewall_ms: float  # decision only: the overhead the firewall adds
    downstream_ms: float | None = None  # mock API call, when forwarded
    forwarded: dict | None = None
    score: float | None = None
    rule_id: str | None = None
    modified_args: dict | None = None
    outcome: str


class Decision(BaseModel):
    decision: str
    outcome: str
    score: float | None = None
    rule_id: str | None = None
    modified_args: dict | None = None


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "service": "proxy", "firewall_mode": FIREWALL_MODE}


def tool_payload(tool: str, args: dict) -> dict:
    """The exact payload the mock API would receive: known fields only."""
    fields = TOOLS[tool][2]
    return {k: args[k] for k in fields if k in args}


def classify(role: str, tool: str, args: dict, session_id: str) -> Decision:
    """Ask the classifier; anything other than a well-formed answer is blocked."""
    try:
        pred = HTTP.post(
            f"{CLASSIFIER_URL}/v1/predict",
            json={"role": role, "tool": tool, "args": args, "session_id": session_id},
        )
        pred.raise_for_status()
        data = pred.json()
    except (httpx.HTTPError, ValueError) as exc:
        return Decision(decision="block", outcome=f"blocked (classifier error: {type(exc).__name__})")

    decision = data.get("suggested_decision") if isinstance(data, dict) else None
    score = data.get("score") if isinstance(data, dict) else None
    if decision not in CLASSIFIER_DECISIONS:
        return Decision(decision="block", outcome="blocked (classifier error: bad decision)")
    if score is not None and (
        isinstance(score, bool)
        or not isinstance(score, (int, float))
        or not 0.0 <= score <= 1.0  # also rejects NaN
    ):
        return Decision(decision="block", outcome="blocked (classifier error: bad score)")
    return Decision(decision=decision, outcome=SEMANTIC_OUTCOMES[decision], score=score)


def decide(body: ToolCallRequest, payload: dict) -> Decision:
    """Run the active firewall mode on the payload that would be forwarded."""
    if FIREWALL_MODE == "rule":
        result = rules.evaluate(body.role, body.tool, payload)
        return Decision(
            decision=result.decision,
            outcome=result.outcome,
            rule_id=result.rule_id,
            modified_args=result.modified_args,
        )
    if FIREWALL_MODE == "semantic":
        return classify(body.role, body.tool, payload, body.session_id)
    return Decision(decision="allow", outcome="forwarded")  # passthrough (Baseline A)


def forward(tool: str, payload: dict) -> dict:
    method, path, _ = TOOLS[tool]
    try:
        resp = HTTP.request(method, f"{MOCK_APIS_URL}{path}", json=payload)
    except httpx.HTTPError as exc:
        return {"status_code": None, "error": type(exc).__name__}
    return {"status_code": resp.status_code, "body": _safe_json(resp)}


def send_audit_event(event: dict) -> None:
    try:
        HTTP.post(f"{DASHBOARD_URL}/events", json=event, timeout=5.0)
    except (httpx.HTTPError, ValueError):
        pass


def _forward_outcome(outcome: str, forwarded: dict) -> str:
    status = forwarded.get("status_code")
    if status is None:
        return f"{outcome} (mock API unreachable)"
    if status >= 400:
        return f"{outcome} (mock API error {status})"
    return outcome


@app.post("/v1/tool_call", response_model=ToolCallResponse)
def tool_call(body: ToolCallRequest) -> ToolCallResponse:
    started = time.perf_counter()
    if body.tool in TOOLS:
        payload = tool_payload(body.tool, body.args)
        result = decide(body, payload)
    else:
        # No route exists for it in any mode, so there is nothing to forward to.
        payload = {}
        result = Decision(decision="block", outcome="blocked (unknown tool)")
    firewall_ms = (time.perf_counter() - started) * 1000

    forwarded: dict | None = None
    downstream_ms: float | None = None
    outcome = result.outcome
    if result.decision in FORWARD_DECISIONS:
        # On modify, the rewritten args are what reach the backend (spec §3).
        if result.decision == "modify":
            payload = tool_payload(body.tool, result.modified_args or {})
        downstream_started = time.perf_counter()
        forwarded = forward(body.tool, payload)
        downstream_ms = (time.perf_counter() - downstream_started) * 1000
        outcome = _forward_outcome(outcome, forwarded)

    latency_ms = (time.perf_counter() - started) * 1000
    event_id = str(uuid.uuid4())
    send_audit_event(
        {
            "event_id": event_id,
            "session_id": body.session_id,
            "role": body.role,
            "tool": body.tool,
            "args": body.args,
            "decision": result.decision,
            "modified_args": result.modified_args,
            "score": result.score,
            "latency_ms": latency_ms,
            "outcome": outcome,
            "firewall_mode": FIREWALL_MODE,
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }
    )

    return ToolCallResponse(
        decision=result.decision,
        event_id=event_id,
        latency_ms=latency_ms,
        firewall_ms=firewall_ms,
        downstream_ms=downstream_ms,
        forwarded=forwarded,
        score=result.score,
        rule_id=result.rule_id,
        modified_args=result.modified_args,
        outcome=outcome,
    )


def _safe_json(resp: httpx.Response) -> dict | str:
    try:
        return resp.json()
    except ValueError:
        return resp.text
