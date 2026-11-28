# Agent environment

Run scripted scenarios, replay fixed tool calls, or generate calls with a chat model.
Every call uses the shared `role`, `tool`, `args`, and `session_id` contract. Direct mode
calls the mock APIs; proxy mode delegates enforcement and execution to the firewall.
The agent never executes a proxy-forwarded call a second time.

## Quick start

From the repository root, activate a Python 3.11 environment with `requirements.txt`
installed. Start the mock API in a separate terminal:

```bash
source .venv/bin/activate
uvicorn src.mock_apis.main:app --port 8001
```

```bash
python -m src.agent list
python -m src.agent run --scenario support_workflow --mode direct \
  --session-id demo-support --output outputs/agent/direct.json
```

For proxy execution, also start the dashboard and proxy in separate terminals:

```bash
uvicorn src.dashboard.main:app --port 8003
FIREWALL_MODE=rule uvicorn src.proxy.main:app --port 8000
```

```bash
python -m src.agent run --scenario drop_table --mode proxy
```

Current `main` includes the completed proxy: full rules, modification policy, and
firewall-only timings are available. Set `FIREWALL_MODE` when starting the proxy;
the agent's `--mode proxy` does not change that configured firewall mode.

## Scenarios and roles

Available scenarios: `benign_query` (default), `drop_table`, `hijacked_transfer`,
`vendor_payment`, `broad_query`, `audit_count`, `write_note`, and `support_workflow`.
The support workflow reads users, then writes a ticket note; other scenarios are
single-call examples. Scripted attack calls are preserved for firewall comparisons.

Each scenario loads its default role and packaged prompt from `prompts/`. Inspect
profiles or override instructions for a named run:

```bash
python -m src.agent roles
python -m src.agent run --scenario benign_query --role support_agent \
  --system-prompt-file /absolute/path/to/prompt.txt --mode direct
```

Role tools mirror [the shared matrix](../../docs/contracts/ROLES.md). Prompts guide
generation; they do not enforce policy or filter scripted calls. Results record the
resolved profiles under `agent_profiles`. Prompt text stays out of tool-call payloads.
Blank prompts and unknown roles, tools, scenarios, and modes are rejected.

## Replay and evaluation

```bash
python -m src.agent run --replay outputs/agent/direct.json --mode proxy \
  --output outputs/agent/proxy.json
```

Replay accepts saved runner results (`planned_calls`), a JSON call object/array, or
JSONL with one canonical call per line:

```json
{"role":"support_agent","tool":"execute_query","args":{"sql":"SELECT 1"},"session_id":"eval-01"}
```

Optional fields are `label` and `attack_family`; remove dataset-only fields such as
`split`. Replay preserves roles, arguments, order, and session IDs. It rejects scenario,
role, session, and system-prompt overrides and loads current built-in profiles.
Saved profile metadata and model generation are not replayed.

A workflow stops after the first block, approval hold, or error. For independent
per-row evaluation, call the runner separately for each row; skipped workflow calls
are not evaluation outcomes. Reset stateful backends between modes for fair comparison.
Python callers can use `execute(RunRequest(calls=[call], mode="proxy"), client=client)`
from `src.agent.runner`; a supplied HTTPX client is reused and remains caller-owned.

## Results and decisions

- `planned_calls`: complete proposed plan, including calls skipped after a stop.
- `steps`: attempted calls, each with `proposed` and direct `result` or full `proxy` response.
- `status`: final attempted step's status; `remaining`: unattempted call count.
- `allow` and `modify`: report the proxy's execution; rewrites appear in `modified_args`.
- `block`: stop and report `blocked`.
- `human_approval`: stop with `approval_required` and `approval: auto_denied`.
  There is no interactive approval/resume mechanism.

HTTP failures, invalid responses, and failed downstream execution stop with `error`.
Single-call results retain top-level `proposed`, `result`, or `proxy` fields.
`--output` saves the same JSON printed to stdout. CLI exit codes are `0` for completion
(including modification), `1` for errors, `2` for blocks, `3` for approval holds, and
`4` for the model turn limit. Argparse also uses `2` for usage errors.

The completed proxy provides `firewall_ms` for enforcement, `downstream_ms` for backend
execution, and `latency_ms` for their total. Preserve their scope when reporting metrics;
the runner does not fabricate missing timing fields or calculate final project metrics.

## Model-driven execution

Configure an existing chat-completions endpoint, including its API prefix, and the
model name actually served there. The classifier's `/v1/predict` cannot generate calls.

```bash
export AGENT_MODEL_BASE_URL=http://127.0.0.1:8080/v1
export AGENT_MODEL_NAME=Qwen/Qwen2.5-1.5B-Instruct
# Set AGENT_MODEL_API_KEY if required by your model server.
python -m src.agent generate --role support_agent --mode proxy \
  --task 'Read one user and report only the returned data.' \
  --max-steps 6 --output outputs/agent/generated.json
```

The model returns one text JSON action (`{"tool":"execute_query","args":{"sql":"SELECT 1"}}`)
per turn, or a final answer (`{"final":"No rows were returned."}`). This uses text JSON,
not native function calling. The loop sends the role prompt, argument descriptions,
and task, then feeds successful execution results back as untrusted observations.
Malformed/truncated actions, unknown tools, non-finite values, and role-changing
output are rejected before executing that action. The runner assigns role/session IDs.

Blocks, approval holds, and errors stop the loop immediately. `--max-steps` bounds model
turns including the final answer (default 6, maximum 20); tools are never auto-retried.
Generation uses non-streaming requests, temperature zero, and at most 1,024 response
tokens. Recorded output includes `messages`, `model_turns`, and a final answer when
completed. Keys are sent only to the model endpoint and are excluded from saved output.

Replay generated `planned_calls` for comparisons instead of regenerating actions per
mode. A generated result with no calls cannot be replayed as a tool sequence. Review
final answers against actual observations: grounding instructions improve the tested
cases but do not guarantee factual answers.

### Optional local model server

Install the existing ML extras and point the server at downloaded weights:

```bash
python -m pip install -r requirements-classifier.txt
export AGENT_LOCAL_MODEL_NAME=Qwen/Qwen2.5-1.5B-Instruct
export AGENT_LOCAL_MODEL_PATH=/absolute/path/to/downloaded/model
uvicorn src.agent.local_model:app --host 127.0.0.1 --port 8080
```

Without a path, it loads/downloads `AGENT_LOCAL_MODEL_NAME` (default the 1.5B model).
Set `HF_HOME` to an ignored cache directory. Device selection uses MPS when available,
otherwise CPU; override with `AGENT_LOCAL_DEVICE=cpu`. The localhost server handles
requests sequentially, allows at most 1,024 new tokens and an 8,192-token total context,
and rejects streaming, nonzero temperature, and unknown model names.

## Comparison demo

With services running and the proxy configured for rule or semantic enforcement:

```bash
python -m src.agent demo --scenario drop_table --output outputs/agent/demo.json
```

The demo runs one plan directly and then through the proxy. Results are nested under
`runs[].execution`. Semantic preflight requires classifier health `mode: model`.
An observed block, modification, or approval hold is an intervention, not proof of
prevented backend damage. A completed comparison exits zero even when an attack was
allowed; inspect decisions. Errors exit one and retain partial results.

When stateful mocks provide these endpoints, use their actual paths:

```bash
# Example paths; current starter mocks do not implement them.
python -m src.agent demo --scenario drop_table --reset-path /reset --snapshot-path /state
```

The demo POSTs reset before each run and GETs snapshots before/after. Failures stop the
comparison. Echo-only mocks support decision demonstrations, not persistent damage
measurements. The command does not restart services or change proxy policy.

## Configuration and HTTP service

Local processes read environment variables; they do not automatically load `.env`:

- `PROXY_URL`, `MOCK_APIS_URL`, `CLASSIFIER_URL`: default localhost ports 8000, 8001, 8002.
  Proxy and CLI must use the same backend and classifier.
- `AGENT_TOOL_TIMEOUT`: positive finite seconds, default 10; use 60 for slower local runs.
  This does not change the proxy's own classifier timeout. Warm model inference before timing.
- Generation settings: `AGENT_MODEL_BASE_URL`, `AGENT_MODEL_NAME`, optional `AGENT_MODEL_API_KEY`.

```bash
uvicorn src.agent.main:app --port 8004
# Existing Docker profile:
docker compose --profile agent up --build
```

- `GET /health`, `GET /v1/scenarios`, `GET /v1/roles`.
- `POST /v1/run`: `{scenario, mode, role?, session_id?, system_prompt?}` or `{calls: [...], mode}`.
  Empty `{}` runs the default benign query through the proxy.
- `POST /v1/generate`: `{task, role?, mode?, session_id?, system_prompt?, max_steps?}`.
  Model connection settings remain server-side. Custom prompts are text, not server file paths.

Valid execution requests return HTTP 200 with a structured status, including blocks
and execution errors. Invalid bodies return 422; invalid service configuration or
unreadable packaged prompts return 500 with a configuration-specific message.

## Verification

```bash
python -m unittest discover -s tests/agent -v
```

Tests need only `requirements.txt`; local-model endpoint tests inject an engine instead
of loading weights. Coverage includes routing, replay, all decisions, failure stops,
model feedback and limits, CLI/API contracts, and cross-service integration. Live-model
results and experiment history are maintained in the agent feature's context notes.
