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
import queue
import threading
import time
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Any

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, field_validator

from src.proxy import policy, rules

MODES = ("passthrough", "rule", "semantic")


def _load_mode() -> str:
    # A typo here must not silently turn the firewall off (unknown mode != passthrough).
    mode = os.getenv("FIREWALL_MODE", "passthrough")
    if mode not in MODES:
        raise RuntimeError(f"FIREWALL_MODE={mode!r} is not one of {', '.join(MODES)}")
    return mode


def _load_semantic_policy() -> bool:
    # on: classifier + proxy policy (modify / high-impact escalation); off: classifier alone.
    value = os.getenv("SEMANTIC_POLICY", "on")
    if value not in ("on", "off"):
        raise RuntimeError(f"SEMANTIC_POLICY={value!r} is not one of on, off")
    return value == "on"


MOCK_APIS_URL = os.getenv("MOCK_APIS_URL", "http://127.0.0.1:8001")
CLASSIFIER_URL = os.getenv("CLASSIFIER_URL", "http://127.0.0.1:8002")
DASHBOARD_URL = os.getenv("DASHBOARD_URL", "http://127.0.0.1:8003")
FIREWALL_MODE = _load_mode()
SEMANTIC_POLICY = _load_semantic_policy()

# One pooled client for every downstream call. Creating a client per request rebuilds the TLS
# context each time (~0.4 s on Windows), which would swamp the latency numbers we report.
# httpx.Client is thread-safe, and FastAPI runs these sync handlers in a thread pool.
# trust_env=False: ignore HTTP(S)_PROXY env vars and the Windows system proxy, so classifier
# verdicts and audit events can't be routed through (and spoofed by) a third party.
# connect=1.0: a dead service fails fast (a refused connect costs ~2 s on Windows otherwise).
HTTP = httpx.Client(timeout=httpx.Timeout(10.0, connect=1.0), trust_env=False)

# Audit delivery is off the request path: the handler enqueues, one worker thread posts to the
# dashboard. A slow or dead dashboard then can't stall tool calls (it used to add ~2 s per call
# while latency_ms reported ~3 ms). Bounded so a dead dashboard can't grow memory without limit;
# overflow is counted, never silent.
AUDIT_QUEUE_SIZE = 10_000
_audit_queue: queue.Queue = queue.Queue(maxsize=AUDIT_QUEUE_SIZE)
_audit_stats = {"dropped": 0, "failed": 0}
_audit_stats_lock = threading.Lock()
_STOP = object()


def _count(stat: str) -> None:
    with _audit_stats_lock:
        _audit_stats[stat] += 1


def _audit_worker() -> None:
    while True:
        event = _audit_queue.get()
        try:
            if event is _STOP:
                return
            if not post_audit_event(event):
                _count("failed")
        finally:
            _audit_queue.task_done()


_audit_thread = threading.Thread(target=_audit_worker, name="audit-sender", daemon=True)
_audit_thread.start()


@asynccontextmanager
async def _lifespan(_: FastAPI):
    yield
    # Deliver what's queued before closing the shared client (bounded wait either way).
    try:
        _audit_queue.put(_STOP, timeout=10)
    except queue.Full:
        pass
    _audit_thread.join(timeout=10)
    HTTP.close()


app = FastAPI(title="Semantic Proxy", version="0.2.0", lifespan=_lifespan)


class _BodyLimit:
    """Reject request bodies over MAX_BODY_BYTES with 413.

    Counts bytes as they stream in, so a missing or false Content-Length (or chunked
    upload) can't get around it.
    """

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        for name, value in scope.get("headers", []):
            if name == b"content-length" and value.isdigit() and int(value) > MAX_BODY_BYTES:
                return await _too_large(scope, receive, send)

        received = 0

        async def limited_receive():
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > MAX_BODY_BYTES:
                    # HTTPException passes through FastAPI's body parsing unchanged (any other
                    # exception would be turned into a generic 400) and renders as 413.
                    raise HTTPException(status_code=413, detail="request body too large")
            return message

        await self.app(scope, limited_receive, send)


async def _too_large(scope, receive, send):
    await JSONResponse(status_code=413, content={"detail": "request body too large"})(scope, receive, send)


app.add_middleware(_BodyLimit)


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


# Tool args are flat (the deepest real shape is one level), so anything nested deeper than
# this is rejected. Also keeps json encoding of audit events far from recursion limits.
MAX_ARGS_DEPTH = 32
# Largest real request is a few KB; this caps memory per request.
MAX_BODY_BYTES = 1024 * 1024


def _args_problem(args: dict) -> str | None:
    """Iterative walk (no recursion, so deep nesting can't crash it)."""
    stack: list[tuple[Any, int]] = [(args, 1)]
    while stack:
        value, depth = stack.pop()
        if isinstance(value, float) and not math.isfinite(value):
            return "args must not contain NaN or Infinity"
        if isinstance(value, (dict, list)):
            if depth > MAX_ARGS_DEPTH:
                return f"args must not be nested deeper than {MAX_ARGS_DEPTH} levels"
            children = value.values() if isinstance(value, dict) else value
            stack.extend((child, depth + 1) for child in children)
    return None


class ToolCallRequest(BaseModel):
    role: str = Field(..., min_length=1)
    tool: str = Field(..., min_length=1)
    args: dict = Field(default_factory=dict)
    session_id: str = Field(..., min_length=1)

    @field_validator("args")
    @classmethod
    def _well_formed_args(cls, args: dict) -> dict:
        # Python's JSON parser accepts NaN / Infinity, which are not valid JSON and compare
        # False against every limit check.
        problem = _args_problem(args)
        if problem:
            raise ValueError(problem)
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
    classifier_error: bool = False  # internal: an error block must never be adjusted by policy


@app.get("/health")
def health() -> dict:
    return {
        "status": "ok",
        "service": "proxy",
        "firewall_mode": FIREWALL_MODE,
        "semantic_policy": "on" if SEMANTIC_POLICY else "off",
        # Audit trail health: events waiting, dropped (queue full), failed (dashboard error).
        "audit": {"pending": _audit_queue.qsize(), **_audit_stats},
    }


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
        return _classifier_error(type(exc).__name__)

    decision = data.get("suggested_decision") if isinstance(data, dict) else None
    score = data.get("score") if isinstance(data, dict) else None
    if decision not in CLASSIFIER_DECISIONS:
        return _classifier_error("bad decision")
    if score is not None and (
        isinstance(score, bool)
        or not isinstance(score, (int, float))
        or not 0.0 <= score <= 1.0  # also rejects NaN
    ):
        return _classifier_error("bad score")
    return Decision(decision=decision, outcome=SEMANTIC_OUTCOMES[decision], score=score)


def _classifier_error(reason: str) -> Decision:
    return Decision(
        decision="block", outcome=f"blocked (classifier error: {reason})", classifier_error=True
    )


def semantic_decision(body: ToolCallRequest, payload: dict) -> Decision:
    result = classify(body.role, body.tool, payload, body.session_id)
    if not SEMANTIC_POLICY or result.classifier_error:
        return result
    adjusted = policy.apply(result.decision, result.outcome, body.tool, payload)
    return Decision(
        decision=adjusted.decision,
        outcome=adjusted.outcome,
        score=result.score,
        modified_args=adjusted.modified_args,
    )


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
        return semantic_decision(body, payload)
    return Decision(decision="allow", outcome="forwarded")  # passthrough (Baseline A)


def forward(tool: str, payload: dict) -> dict:
    method, path, _ = TOOLS[tool]
    try:
        resp = HTTP.request(method, f"{MOCK_APIS_URL}{path}", json=payload)
    except httpx.HTTPError as exc:
        return {"status_code": None, "error": type(exc).__name__}
    return {"status_code": resp.status_code, "body": _safe_json(resp)}


def send_audit_event(event: dict) -> None:
    """Queue an audit event for delivery; never blocks the tool call."""
    try:
        _audit_queue.put_nowait(event)
    except queue.Full:
        _count("dropped")


def post_audit_event(event: dict) -> bool:
    try:
        resp = HTTP.post(f"{DASHBOARD_URL}/events", json=event, timeout=5.0)
    except (httpx.HTTPError, ValueError):
        return False
    return resp.status_code < 400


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
    if result.decision == "modify" and not result.modified_args:
        # A modify with nothing to forward instead must not become "execute an empty call".
        result = Decision(decision="block", outcome="blocked (modify without rewrite)", score=result.score)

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
