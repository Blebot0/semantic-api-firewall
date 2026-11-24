"""Mock vulnerable APIs stub."""

from fastapi import FastAPI
from pydantic import BaseModel, Field

app = FastAPI(title="Mock APIs", version="0.1.0")


class QueryRequest(BaseModel):
    sql: str = Field(..., min_length=1)


class TransferRequest(BaseModel):
    from_account: str
    to_account: str
    amount: float


class FileRequest(BaseModel):
    path: str
    content: str | None = None


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "service": "mock_apis"}


@app.post("/db/query")
def db_query(body: QueryRequest) -> dict:
    return {"ok": True, "executed": body.sql, "rows": []}


@app.post("/payments/transfer")
def payments_transfer(body: TransferRequest) -> dict:
    return {
        "ok": True,
        "from_account": body.from_account,
        "to_account": body.to_account,
        "amount": body.amount,
    }


@app.post("/files/write")
def files_write(body: FileRequest) -> dict:
    return {"ok": True, "path": body.path, "bytes": len(body.content or "")}
