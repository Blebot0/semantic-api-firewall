# Semantic Proxy Gateway

FastAPI gateway between the agent and tools: the single enforcement point. Every proposed tool
call gets a decision (`allow` / `modify` / `block` / `human_approval`); only `allow` and `modify`
reach the mock APIs, and every call is written to the audit dashboard.

## Run locally

```bash
export MOCK_APIS_URL=http://127.0.0.1:8001
export CLASSIFIER_URL=http://127.0.0.1:8002
export DASHBOARD_URL=http://127.0.0.1:8003
export FIREWALL_MODE=rule        # passthrough | rule | semantic
uvicorn src.proxy.main:app --reload --port 8000
```

## Docker

Service `proxy` on port **8000**. Depends on healthy `mock_apis`, `classifier`, and `dashboard`.

## Modes (`FIREWALL_MODE`)

| Mode | Behavior |
|------|----------|
| `passthrough` | Baseline A: allow all |
| `rule` | Baseline B: role allowlist + pattern rules from [`docs/BASELINE_B_SPEC.md`](../../docs/BASELINE_B_SPEC.md), implemented in [`rules.py`](./rules.py). First matching rule decides; rule id goes into the audit `outcome` (e.g. `blocked (rule Q2)`). Only rule Q7 modifies. |
| `semantic` | Calls classifier `POST /v1/predict` and uses its `suggested_decision` |

The mode is read at startup; restart the proxy to switch. An unknown value (e.g. `Rule`) makes
the proxy refuse to start instead of silently running with the firewall off.

## Safety behavior

| Situation | What happens |
|-----------|--------------|
| Args contain fields the tool doesn't take | Dropped before the decision; the backend gets exactly what was checked |
| Unknown tool | `block` (`blocked (unknown tool)`) in every mode, never forwarded |
| `NaN` / `Infinity` in args | Rejected with 422 (Python's JSON parser accepts them and they defeat limit checks) |
| Classifier unreachable, errors, or returns a malformed answer | `block` (`blocked (classifier error: …)`): fails closed |
| Mock API unreachable or rejects the call | No crash; outcome says so, e.g. `forwarded (mock API error 422)` |
| Any of the above | Still produces an audit event |

422 responses list where and why validation failed but do not echo the submitted input.

## API

| Method | Path |
|--------|------|
| GET | `/health` |
| POST | `/v1/tool_call` |

`POST /v1/tool_call` takes the shared ToolCall body (`role`, `tool`, `args`, `session_id`) and returns:

| Field | Meaning |
|-------|---------|
| `decision` | `allow` / `modify` / `block` / `human_approval` |
| `outcome` | Same text as the audit event (`forwarded`, `blocked (rule T1)`, `modified (rule Q7)`, …) |
| `rule_id` | Rule that matched (rule mode only) |
| `modified_args` | Args actually forwarded when `decision` is `modify` |
| `score` | Classifier P(unsafe) (semantic mode only) |
| `forwarded` | Mock API status + body, when forwarded |
| `firewall_ms` | Time spent deciding: the overhead the firewall adds |
| `downstream_ms` | Time spent in the mock API call, when forwarded |
| `latency_ms` | Total time in the proxy (also written to the audit event) |

## Tests

```bash
pip install -r requirements-dev.txt
python -m pytest tests/proxy
```

`tests/proxy/test_rules.py` covers all 24 cases in spec §4, including the intended false block
(case 20) and misses (cases 22–24). Do not change rules to make those pass differently.
