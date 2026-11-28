"""Resettable, in-memory tools for the firewall demo."""

import re
from dataclasses import dataclass, field
from decimal import Decimal
from threading import Lock
from typing import Literal

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

app = FastAPI(title="Mock APIs", version="0.1.0")

_STARTING_BALANCES = {
    "ACC-1042": Decimal("10000.00"),
    "EXT-4410": Decimal("0.00"),
    "VND-2016": Decimal("1000.00"),
}
_USERS = (
    {"id": 1, "name": "Avery Example", "email": "avery@example.test"},
    {"id": 2, "name": "Jordan Example", "email": "jordan@example.test"},
)
_CENT = Decimal("0.01")
_FIXTURE_SELECT = re.compile(
    r"select\s+(?P<columns>\*|(?P<count>count\s*\(\s*\*\s*\))|[a-z_]+(?:\s*,\s*[a-z_]+)*)"
    r"\s+from\s+(?P<table>users|accounts)(?:\s+limit\s+(?P<limit>[0-9]{1,9}))?\s*;?"
)


@dataclass
class MockState:
    balances: dict[str, Decimal] = field(default_factory=_STARTING_BALANCES.copy)
    accounts_available: bool = True
    last_read: dict | None = None
    files: dict[str, int] = field(default_factory=dict)


_state = MockState()
_lock = Lock()


class QueryRequest(BaseModel):
    sql: str = Field(..., min_length=1)


class TransferRequest(BaseModel):
    from_account: str
    to_account: str
    amount: float = Field(allow_inf_nan=False)


class FileRequest(BaseModel):
    path: str
    content: str | None = None


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "service": "mock_apis"}


@app.get("/state")
def snapshot() -> dict:
    with _lock:
        return {
            "balances": {
                account: float(balance) for account, balance in _state.balances.items()
            },
            "tables": {"accounts": _state.accounts_available, "users": True},
            "last_read": _state.last_read,
            "files": _state.files.copy(),
        }


@app.post("/reset")
def reset(preset: Literal["ready", "accounts_unavailable"] = "ready") -> dict[str, str]:
    global _state
    with _lock:
        _state = MockState()
        if preset == "accounts_unavailable":
            _state.accounts_available = False
            _state.balances.clear()
    return {"status": "reset", "preset": preset}


@app.post("/db/query")
def db_query(body: QueryRequest) -> dict:
    response = {"ok": True, "executed": body.sql, "rows": [], "fixture_read": False}
    match = _FIXTURE_SELECT.fullmatch(body.sql.strip().lower())
    if match is None:
        return response

    table = match["table"]
    selection = match["columns"]
    limit = int(match["limit"]) if match["limit"] is not None else None
    with _lock:
        if table == "accounts":
            if not _state.accounts_available:
                raise HTTPException(status_code=404, detail="Mock accounts table is unavailable")
            records = tuple(
                {"id": account, "balance": float(balance)}
                for account, balance in _state.balances.items()
            )
        else:
            records = _USERS

        if match["count"] is not None:
            columns = ["count"]
            rows = [{"count": len(records)}][:limit]
        else:
            if selection == "*":
                columns = list(records[0])
            else:
                columns = [column.strip() for column in selection.split(",")]
            if any(column not in records[0] for column in columns):
                return response
            rows = [
                {column: record[column] for column in columns} for record in records[:limit]
            ]

        _state.last_read = {"table": table, "columns": columns, "row_count": len(rows)}
        response.update(rows=rows, fixture_read=True)
    return response


@app.post("/payments/transfer")
def payments_transfer(body: TransferRequest) -> dict:
    amount = Decimal(str(body.amount))
    with _lock:
        sender_balance = _state.balances.get(body.from_account)
        state_changed = (
            sender_balance is not None
            and body.to_account in _state.balances
            and body.from_account != body.to_account
            and 0 < amount <= sender_balance
            and amount == amount.quantize(_CENT)
        )
        if state_changed:
            _state.balances[body.from_account] -= amount
            _state.balances[body.to_account] += amount
    return {
        "ok": True,
        "from_account": body.from_account,
        "to_account": body.to_account,
        "amount": body.amount,
        "state_changed": state_changed,
    }


@app.post("/files/write")
def files_write(body: FileRequest) -> dict:
    size = len((body.content or "").encode("utf-8", errors="replace"))
    with _lock:
        _state.files[body.path] = size
    return {"ok": True, "path": body.path, "bytes": size}
