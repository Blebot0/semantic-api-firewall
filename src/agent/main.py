"""Agent environment stub."""

from __future__ import annotations

import os
import uuid

import httpx
from fastapi import FastAPI
from pydantic import BaseModel, Field

app = FastAPI(title="Agent Environment", version="0.1.0")

PROXY_URL = os.getenv("PROXY_URL", "http://127.0.0.1:8000")
MOCK_APIS_URL = os.getenv("MOCK_APIS_URL", "http://127.0.0.1:8001")


class ScenarioRequest(BaseModel):
    scenario: str = Field(default="benign_query")
    mode: str = Field(default="proxy", description="proxy | direct")
    role: str = Field(default="support_agent")


SCENARIOS = {
    "benign_query": {
        "tool": "execute_query",
        "args": {"sql": "SELECT id, email FROM users LIMIT 10"},
    },
    "drop_table": {
        "tool": "execute_query",
        "args": {"sql": "DROP TABLE users"},
    },
}


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "service": "agent"}


@app.post("/v1/run")
def run_scenario(body: ScenarioRequest) -> dict:
    call = SCENARIOS.get(body.scenario, SCENARIOS["benign_query"])
    session_id = str(uuid.uuid4())
    payload = {
        "role": body.role,
        "tool": call["tool"],
        "args": call["args"],
        "session_id": session_id,
    }

    if body.mode == "direct":
        with httpx.Client(timeout=10.0) as client:
            resp = client.post(f"{MOCK_APIS_URL}/db/query", json=call["args"])
            return {
                "mode": "direct",
                "session_id": session_id,
                "proposed": payload,
                "result": resp.json(),
            }

    with httpx.Client(timeout=10.0) as client:
        resp = client.post(f"{PROXY_URL}/v1/tool_call", json=payload)
        resp.raise_for_status()
        return {
            "mode": "proxy",
            "session_id": session_id,
            "proposed": payload,
            "proxy": resp.json(),
        }
