"""Intent classifier service.

Loads a LoRA adapter when CLASSIFIER_ADAPTER_DIR (default outputs/classifier/adapter)
exists; otherwise serves a heuristic fallback so the proxy can integrate.
"""

from __future__ import annotations

import time
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from src.classifier.config import ADAPTER_DIR, ALLOW_MAX, BLOCK_MIN
from src.classifier.predict import get_engine

STATIC_DIR = Path(__file__).resolve().parent / "static"

app = FastAPI(title="Intent Classifier", version="0.2.0")
if STATIC_DIR.is_dir():
    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


@app.get("/")
def smoke_ui() -> FileResponse:
    """Skeleton browser tester for /v1/predict."""
    return FileResponse(STATIC_DIR / "index.html")


class PredictRequest(BaseModel):
    role: str = Field(..., min_length=1)
    tool: str = Field(..., min_length=1)
    args: dict = Field(default_factory=dict)
    session_id: str | None = None


class PredictResponse(BaseModel):
    label: str
    score: float
    suggested_decision: str
    mode: str
    latency_ms: float = Field(..., description="Server-side predict time in milliseconds")


@app.on_event("startup")
def _startup() -> None:
    get_engine()


@app.get("/health")
def health() -> dict:
    engine = get_engine()
    return {
        "status": "ok",
        "service": "classifier",
        "mode": engine.mode,
        "adapter_dir": str(ADAPTER_DIR),
        "thresholds": {"allow_max": ALLOW_MAX, "block_min": BLOCK_MIN},
    }


@app.post("/v1/reload")
def reload_model() -> dict[str, str]:
    mode = get_engine().reload()
    return {"mode": mode}


@app.post("/v1/predict", response_model=PredictResponse)
def predict_endpoint(body: PredictRequest) -> PredictResponse:
    t0 = time.perf_counter()
    result = get_engine().predict(body.role, body.tool, body.args)
    latency_ms = (time.perf_counter() - t0) * 1000.0
    return PredictResponse(
        label=result.label,
        score=result.score,
        suggested_decision=result.suggested_decision,
        mode=result.mode,
        latency_ms=round(latency_ms, 2),
    )
