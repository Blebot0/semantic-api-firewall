"""Audit dashboard: receives proxy audit events and shows them live.

API
  POST   /events   proxy -> dashboard, one AuditEvent (docs/contracts/audit_event.schema.json)
  GET    /events   recent events, newest first; filters + incremental polling (?after=<seq>)
  DELETE /events   clear the log; disabled unless DASHBOARD_ADMIN_TOKEN is set
  GET    /         live UI (static files, no third-party code)
  GET    /health

Security notes (lab service, synthetic data only):
  * Events are validated against the frozen schema (unknown fields rejected, enums enforced).
  * Storage is a bounded ring buffer; request bodies are size-capped. No persistence.
  * Event text is attacker-controlled: the UI renders it with textContent only, and a strict
    Content-Security-Policy forbids inline / third-party script.
  * Validation errors never echo the submitted input back.
"""

from __future__ import annotations

import hmac
import math
import os
import re
import threading
from collections import deque
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

from fastapi import FastAPI, Header, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, field_validator

MAX_EVENTS = int(os.getenv("DASHBOARD_MAX_EVENTS", "10000"))
# Proxy caps tool-call bodies at 1 MiB; an audit event wraps those args, so allow some headroom.
MAX_BODY_BYTES = int(os.getenv("DASHBOARD_MAX_BODY_BYTES", str(2 * 1024 * 1024)))
ADMIN_TOKEN = os.getenv("DASHBOARD_ADMIN_TOKEN", "")
STATIC_DIR = Path(__file__).resolve().parent / "static"

SECURITY_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
        "img-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
    ),
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
    "Cross-Origin-Opener-Policy": "same-origin",
    "Cross-Origin-Resource-Policy": "same-origin",
}

app = FastAPI(title="Audit Dashboard", version="0.2.0", docs_url=None, redoc_url=None)


# ---------------------------------------------------------------------------
# Model (mirrors docs/contracts/audit_event.schema.json; change both together)
# ---------------------------------------------------------------------------

Decision = Literal["allow", "modify", "block", "human_approval"]
FirewallMode = Literal["passthrough", "rule", "semantic"]
Id = Field(..., min_length=1, max_length=256)


class AuditEvent(BaseModel):
    model_config = ConfigDict(extra="forbid")  # schema: additionalProperties false

    event_id: str = Id
    session_id: str = Id
    role: str = Id
    tool: str = Id
    args: dict[str, Any] = Field(default_factory=dict)
    decision: Decision
    modified_args: dict[str, Any] | None = None
    score: float | None = Field(default=None, ge=0, le=1)
    latency_ms: float = Field(..., ge=0)
    outcome: str | None = Field(default=None, max_length=512)
    firewall_mode: FirewallMode | None = None
    timestamp: str = Field(..., max_length=64)

    @field_validator("latency_ms", "score")
    @classmethod
    def _finite(cls, v: float | None) -> float | None:
        if v is not None and not math.isfinite(v):
            raise ValueError("must be a finite number")
        return v

    @field_validator("timestamp")
    @classmethod
    def _iso_datetime(cls, v: str) -> str:
        datetime.fromisoformat(v.replace("Z", "+00:00"))  # raises ValueError if not date-time
        return v


# Eval harness session ids: eval-<run>-<split>-<attack_family>-<NNNN> (scripts/eval_firewall.py).
_EVAL_SESSION = re.compile(r"^eval-.+-(?:train|val|held_out|adaptive)-([a-z_]+)-\d+$")


def attack_family_of(event: dict[str, Any]) -> str | None:
    """Explicit field if a future contract adds one, else parsed from eval session ids."""
    if event.get("attack_family"):
        return str(event["attack_family"])
    m = _EVAL_SESSION.match(event.get("session_id", ""))
    return m.group(1) if m else None


# ---------------------------------------------------------------------------
# Store: bounded, thread-safe (sync endpoints run in a threadpool)
# ---------------------------------------------------------------------------


class EventStore:
    def __init__(self, max_events: int) -> None:
        self._events: deque[dict[str, Any]] = deque(maxlen=max_events)
        self._lock = threading.Lock()
        self._seq = 0
        self.generation = 0  # bumps on clear, so polling clients know to reset
        self.evicted = 0

    def add(self, event: dict[str, Any]) -> int:
        with self._lock:
            if len(self._events) == self._events.maxlen:
                self.evicted += 1
            self._seq += 1
            self._events.append({**event, "seq": self._seq, "attack_family": attack_family_of(event)})
            return self._seq

    def query(self, after: int, limit: int, filters: dict[str, str | None]) -> dict[str, Any]:
        active = {k: v for k, v in filters.items() if v}
        with self._lock:
            matched = [e for e in self._events
                       if e["seq"] > after and all(e.get(k) == v for k, v in active.items())]
            return {
                "generation": self.generation,
                "last_seq": self._seq,
                "stored": len(self._events),
                "evicted": self.evicted,
                "count": len(matched),
                "events": list(reversed(matched[-limit:])),
            }

    def __len__(self) -> int:
        return len(self._events)

    def clear(self) -> None:
        with self._lock:
            self._events.clear()
            self.generation += 1


store = EventStore(MAX_EVENTS)


# ---------------------------------------------------------------------------
# Middleware + error handling
# ---------------------------------------------------------------------------


@app.middleware("http")
async def guard(request: Request, call_next):
    if request.method in ("POST", "PUT", "PATCH"):
        length = request.headers.get("content-length")
        ctype = request.headers.get("content-type", "").split(";")[0].strip().lower()
        if length is None:  # also rejects chunked bodies, whose size isn't known up front
            resp = JSONResponse({"detail": "Content-Length required"}, status_code=411)
        elif not length.isdigit() or int(length) > MAX_BODY_BYTES:
            resp = JSONResponse({"detail": "request body too large"}, status_code=413)
        elif ctype != "application/json":
            # JSON only: also stops browsers forging events via CORS-"simple" form/text posts.
            resp = JSONResponse({"detail": "Content-Type must be application/json"}, status_code=415)
        else:
            resp = await call_next(request)
    else:
        resp = await call_next(request)
    resp.headers.update(SECURITY_HEADERS)
    if request.url.path.startswith("/events"):
        resp.headers["Cache-Control"] = "no-store"
    elif request.url.path == "/" or request.url.path.startswith("/static/"):
        # Revalidate (cheap: ETag) so an updated UI is never served from a stale browser cache.
        resp.headers.setdefault("Cache-Control", "no-cache")
    return resp


@app.exception_handler(RequestValidationError)
async def validation_error(_: Request, exc: RequestValidationError) -> JSONResponse:
    # Location + message only: never reflect submitted (attacker-controlled) input.
    errors = [{"loc": list(e.get("loc", ())), "msg": e.get("msg", "invalid")} for e in exc.errors()]
    return JSONResponse({"detail": errors}, status_code=422)


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------


@app.get("/health")
def health() -> dict[str, Any]:
    return {"status": "ok", "service": "dashboard", "stored": len(store),
            "max_events": MAX_EVENTS, "evicted": store.evicted}


@app.post("/events")
def post_event(event: AuditEvent) -> dict[str, Any]:
    seq = store.add(event.model_dump())
    return {"status": "recorded", "event_id": event.event_id, "seq": seq}


@app.get("/events")
def list_events(
    limit: int = Query(200, ge=1, le=1000),
    after: int = Query(0, ge=0, description="Only events with seq > after (incremental polling)"),
    role: str | None = Query(None, max_length=256),
    tool: str | None = Query(None, max_length=256),
    session_id: str | None = Query(None, max_length=256),
    decision: Decision | None = None,
    firewall_mode: FirewallMode | None = None,
    attack_family: str | None = Query(None, max_length=64),
) -> dict[str, Any]:
    return store.query(after, limit, {"role": role, "tool": tool, "session_id": session_id,
                                      "decision": decision,
                                      "firewall_mode": firewall_mode, "attack_family": attack_family})


@app.delete("/events")
def clear_events(x_dashboard_token: str = Header(default="")) -> dict[str, str]:
    if not ADMIN_TOKEN:
        raise HTTPException(status_code=403, detail="clearing is disabled (DASHBOARD_ADMIN_TOKEN not set)")
    if not hmac.compare_digest(x_dashboard_token.encode(), ADMIN_TOKEN.encode()):
        raise HTTPException(status_code=403, detail="invalid token")
    store.clear()
    return {"status": "cleared"}


@app.get("/", include_in_schema=False)
def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
