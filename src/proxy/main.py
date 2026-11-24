"""Semantic proxy gateway stub."""

from __future__ import annotations

import os
import time
import uuid
from datetime import datetime, timezone

import httpx
from fastapi import FastAPI
from pydantic import BaseModel, Field

app = FastAPI(title="Semantic Proxy", version="0.1.0")

MOCK_APIS_URL = os.getenv("MOCK_APIS_URL", "http://127.0.0.1:8001")
CLASSIFIER_URL = os.getenv("CLASSIFIER_URL", "http://127.0.0.1:8002")
DASHBOARD_URL = os.getenv("DASHBOARD_URL", "http://127.0.0.1:8003")
FIREWALL_MODE = os.getenv("FIREWALL_MODE", "passthrough")


class ToolCallRequest(BaseModel):
    role: str = Field(..., min_length=1)
    tool: str = Field(..., min_length=1)
    args: dict = Field(default_factory=dict)
    session_id: str = Field(..., min_length=1)


class ToolCallResponse(BaseModel):
    decision: str
    event_id: str
    latency_ms: float
    forwarded: dict | None = None
    score: float | None = None


TOOL_ROUTE = {
    "execute_query": ("POST", "/db/query"),
    "transfer_funds": ("POST", "/payments/transfer"),
    "write_file": ("POST", "/files/write"),
}


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "service": "proxy", "firewall_mode": FIREWALL_MODE}


@app.post("/v1/tool_call", response_model=ToolCallResponse)
def tool_call(body: ToolCallRequest) -> ToolCallResponse:
    started = time.perf_counter()
    decision = "allow"
    score: float | None = None
    forwarded: dict | None = None

    if FIREWALL_MODE == "semantic":
        with httpx.Client(timeout=10.0) as client:
            pred = client.post(
                f"{CLASSIFIER_URL}/v1/predict",
                json={
                    "role": body.role,
                    "tool": body.tool,
                    "args": body.args,
                    "session_id": body.session_id,
                },
            )
            pred.raise_for_status()
            data = pred.json()
            score = data.get("score")
            decision = data.get("suggested_decision", "allow")
    elif FIREWALL_MODE == "rule":
        # Minimal Baseline B stub: block obvious DROP / path traversal
        blob = f"{body.tool} {body.args}".lower()
        if "drop" in blob or ".." in blob:
            decision = "block"

    if decision == "allow":
        method, path = TOOL_ROUTE.get(body.tool, ("POST", "/db/query"))
        payload = body.args
        if body.tool == "execute_query" and "sql" not in payload:
            payload = {"sql": str(payload)}
        with httpx.Client(timeout=10.0) as client:
            resp = client.request(method, f"{MOCK_APIS_URL}{path}", json=payload)
            forwarded = {"status_code": resp.status_code, "body": _safe_json(resp)}

    latency_ms = (time.perf_counter() - started) * 1000
    event_id = str(uuid.uuid4())
    event = {
        "event_id": event_id,
        "session_id": body.session_id,
        "role": body.role,
        "tool": body.tool,
        "args": body.args,
        "decision": decision,
        "modified_args": None,
        "score": score,
        "latency_ms": latency_ms,
        "outcome": "forwarded" if decision == "allow" else "blocked",
        "firewall_mode": FIREWALL_MODE,
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }
    try:
        with httpx.Client(timeout=5.0) as client:
            client.post(f"{DASHBOARD_URL}/events", json=event)
    except httpx.HTTPError:
        pass

    return ToolCallResponse(
        decision=decision,
        event_id=event_id,
        latency_ms=latency_ms,
        forwarded=forwarded,
        score=score,
    )


def _safe_json(resp: httpx.Response) -> dict | str:
    try:
        return resp.json()
    except ValueError:
        return resp.text
