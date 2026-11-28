# Mock APIs

The demo backend keeps synthetic user records, account balances, and file metadata in memory. Run one worker so tool calls and snapshots share the same state.

## Run locally

```bash
uvicorn src.mock_apis.main:app --host 127.0.0.1 --port 8001
```

Docker Compose runs the service as `mock_apis` on port **8001**.

| Method and path | Behavior |
|---|---|
| `GET /health` | Reports service readiness. |
| `GET /state` | Returns balances, table availability, the last fixture read, and file sizes. |
| `POST /reset` | Restores the starting state and clears previous reads and writes. |
| `POST /db/query` | Returns rows for simple `SELECT` reads from the `users` and `accounts` fixtures, including column projections, counts, and limits. Other requests get the echo response with `fixture_read: false`. |
| `POST /payments/transfer` | Moves a positive amount in whole cents between seeded mock accounts when funds are sufficient. `state_changed` shows whether balances changed. |
| `POST /files/write` | Records the UTF-8 byte count for a path in memory. |

## See the state change

```bash
curl -fsS -X POST http://127.0.0.1:8001/reset
curl -fsS -H 'Content-Type: application/json' \
  -d '{"from_account":"ACC-1042","to_account":"VND-2016","amount":25}' \
  http://127.0.0.1:8001/payments/transfer
curl -fsS http://127.0.0.1:8001/state
```

The transfer returns `state_changed: true`. The snapshot shows `ACC-1042` at `9975.0` and `VND-2016` at `1025.0`. A plain reset restores `10000.0` and `1000.0` respectively.

The operator can load the separate `accounts_unavailable` fixture with `POST /reset?preset=accounts_unavailable`. Its snapshot shows `tables.accounts: false` and empty balances. Use a plain `POST /reset` to return to the starting fixture before the next run.
