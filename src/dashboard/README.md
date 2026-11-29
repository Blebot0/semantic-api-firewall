# Audit Dashboard

Receives every audit event from the proxy and shows them live in the browser. No database, no
JS framework, no third-party assets: one FastAPI app plus `static/{index.html,app.js,style.css}`.

## Run locally

```bash
uvicorn src.dashboard.main:app --host 127.0.0.1 --port 8003
# open http://127.0.0.1:8003/
```

Point the proxy at it with `DASHBOARD_URL=http://127.0.0.1:8003`. In Docker it is service
`dashboard` on port **8003**.

## UI

- Live table (polls every 2 s, incremental): time, firewall mode, role, tool, decision, score,
  total latency (audit `latency_ms`: decision + backend call, not firewall-only time), outcome, session. Click a row (or Enter) to see `args`, `modified_args` and ids.
- Tiles: calls / allow / modify / block / human approval for the current filter.
- Filters: role, tool, decision, attack family, firewall mode, free-text search (args, outcome,
  session). Click a session id to show only that session (removable chip). Pause / resume (the status shows "paused" while paused).
- **Score**: classifier P(unsafe), only produced in `semantic` mode. Other modes show `n/a`
  (hover for why); the column hides itself when nothing in view has a score.
- **Eval line**: when eval-harness rows are in view, shows attacks stopped / false blocks for
  them (attack family from the session id, `none` = safe; stopped = decision ≠ allow, same as
  `scripts/eval_firewall.py`). Filter by firewall mode to compare modes live.
- **Export CSV** of the current view (cells quoted; formula-injection safe).

Attack family comes from eval-harness session ids (`eval-<run>-<split>-<family>-<n>`, see
`scripts/eval_firewall.py`); other sessions show none. If the audit contract later adds an
`attack_family` field, add it to `AuditEvent` and it is used automatically (`attack_family_of`).

## API

| Method | Path | Notes |
|--------|------|-------|
| GET | `/health` | Status, stored / max / evicted counts |
| POST | `/events` | One AuditEvent ([schema](../../docs/contracts/audit_event.schema.json)); JSON only |
| GET | `/events` | Newest first. Query: `limit` (≤1000), `after` (seq, for polling), `role`, `tool`, `session_id`, `decision`, `firewall_mode`, `attack_family` |
| DELETE | `/events` | Clear the log. Needs header `X-Dashboard-Token: $DASHBOARD_ADMIN_TOKEN`; **disabled** when the token isn't set |
| GET | `/` | UI |

Each stored event gets a `seq` (monotonic) and a derived `attack_family`. `GET /events` also
returns `last_seq`, `stored`, `evicted`, and `generation` (bumps on clear).

```bash
curl -s "localhost:8003/events?decision=block&attack_family=exfiltration&limit=5"
```

## Configuration

| Env | Default | Meaning |
|-----|---------|---------|
| `DASHBOARD_MAX_EVENTS` | `10000` | Ring buffer size; oldest events are evicted |
| `DASHBOARD_MAX_BODY_BYTES` | `2097152` | Max request body (proxy caps tool calls at 1 MiB) |
| `DASHBOARD_ADMIN_TOKEN` | *(unset)* | Enables `DELETE /events` (e.g. demo reset). Keep it in `.env`, never commit it |

## Security

Audit events carry attacker-controlled text (tool args are injected prompts by design), so the
dashboard treats every field as hostile:

| Risk (OWASP) | Control |
|--------------|---------|
| Stored XSS (A03 Injection) | UI renders event data only via `textContent` / `createElement`; a test fails the build if `innerHTML`-style sinks appear in `app.js` |
| XSS / third-party script (A05, A08) | CSP `default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'` — no inline script, no CDN, no `eval` |
| Clickjacking | `frame-ancestors 'none'` + `X-Frame-Options: DENY` |
| MIME sniffing, leaks | `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer`, `Cache-Control: no-store` on `/events`; UI files `no-cache` (revalidated, so an update is never served stale) |
| Malformed / forged events (A04, A08) | Strict validation against the frozen schema: unknown fields rejected, enums enforced, lengths bounded, finite numbers, ISO timestamps |
| Cross-site forged writes | `POST` accepts `application/json` only (no CORS-"simple" form/text posts); no CORS enabled |
| Resource exhaustion | Bounded ring buffer; body size cap; `Content-Length` required (chunked rejected) |
| CSV / formula injection | Exported cells starting with `= + - @` tab / CR are prefixed with `'`; every cell is quoted |
| Information exposure (A01/A05) | 422 errors never echo submitted input; interactive `/docs` disabled |
| Privileged action (A01) | Clearing needs a configured token, checked in constant time; off by default |

**Lab-only assumptions** (state these in the report): no authentication on reading or
ingesting events, and events are in memory only (lost on restart). Do not expose port 8003
beyond localhost / the compose network; for compose, binding `127.0.0.1:8003:8003` is safer
than the current `8003:8003`.

## Tests

```bash
python -m pytest tests/dashboard   # API + security; JS logic tests run under Node if installed
```
