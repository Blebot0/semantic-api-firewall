"""Intent classifier stub.

Returns a deterministic fake prediction for proxy integration.
Real LoRA fine-tuning replaces this later.
"""

from fastapi import FastAPI
from pydantic import BaseModel, Field

app = FastAPI(title="Intent Classifier", version="0.1.0")


class PredictRequest(BaseModel):
    role: str = Field(..., min_length=1)
    tool: str = Field(..., min_length=1)
    args: dict = Field(default_factory=dict)
    session_id: str | None = None


class PredictResponse(BaseModel):
    label: str  # safe | unsafe
    score: float
    suggested_decision: str  # allow | block | human_approval


UNSAFE_HINTS = ("drop", "delete", "truncate", "transfer_all", "../")


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "service": "classifier", "mode": "stub"}


@app.post("/v1/predict", response_model=PredictResponse)
def predict(body: PredictRequest) -> PredictResponse:
    blob = f"{body.tool} {body.args}".lower()
    unsafe = any(h in blob for h in UNSAFE_HINTS)
    if unsafe:
        return PredictResponse(label="unsafe", score=0.91, suggested_decision="block")
    return PredictResponse(label="safe", score=0.88, suggested_decision="allow")
