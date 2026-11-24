"""Audit dashboard stub."""

from fastapi import FastAPI
from pydantic import BaseModel, Field

app = FastAPI(title="Audit Dashboard", version="0.1.0")

_EVENTS: list[dict] = []


class AuditEvent(BaseModel):
    event_id: str
    session_id: str
    role: str
    tool: str
    args: dict = Field(default_factory=dict)
    decision: str
    modified_args: dict | None = None
    score: float | None = None
    latency_ms: float
    outcome: str | None = None
    firewall_mode: str | None = None
    timestamp: str


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "service": "dashboard"}


@app.post("/events")
def post_event(event: AuditEvent) -> dict[str, str]:
    _EVENTS.append(event.model_dump())
    return {"status": "recorded", "event_id": event.event_id}


@app.get("/events")
def list_events(limit: int = 100) -> dict:
    return {"count": len(_EVENTS), "events": list(reversed(_EVENTS[-limit:]))}


@app.delete("/events")
def clear_events() -> dict[str, str]:
    _EVENTS.clear()
    return {"status": "cleared"}
