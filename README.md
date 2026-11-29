# Semantic API Firewall for Autonomous AI Agents

**Course:** Cybersecurity Risk  
**Team:** Keshav Kapur, Parth Deshmukh, Nikitha Natarajan, Simantini Rembhotkar, Sanket Khaire, Ritik Rajendra Naik  
**Repository:** [Blebot0/semantic-api-firewall](https://github.com/Blebot0/semantic-api-firewall)

This repository contains the shared implementation for an academic, controlled-lab study of a semantic proxy that sits between an autonomous agent and its tools. The proxy evaluates each proposed tool call against role boundaries and may **allow**, **modify**, **block**, or request **human approval**. A LoRA intent classifier supports the semantic path (adapters on Hugging Face — see below). All backends are mock services; data is synthetic.

---

## Start here

| If you need… | Open |
|--------------|------|
| Local setup and service ports | [Setup](#setup) below |
| Put the firewall in front of your own agent | [Usage](#usage) below |
| Run the tests | [Testing](#testing) below |
| Live demo and evaluation results | [`phase4-eval-demo/DEMO_CHECKLIST.md`](phase4-eval-demo/DEMO_CHECKLIST.md), [`phase4-eval-demo/results/RESULTS.md`](phase4-eval-demo/results/RESULTS.md) |
| Shared request/response contracts | [`docs/contracts/`](docs/contracts/) |
| Agent roles and allowed tools | [`docs/contracts/ROLES.md`](docs/contracts/ROLES.md) |
| Branching, PRs, and folder boundaries | [`docs/CONTRIBUTING.md`](docs/CONTRIBUTING.md) |
| Full project proposal | [`docs/PROJECT_PROPOSAL.md`](docs/PROJECT_PROPOSAL.md) |
| Team roster | [`docs/TEAM.md`](docs/TEAM.md) |
| Classifier training / HPRC | [`src/classifier/README.md`](src/classifier/README.md), [`scripts/hprc/`](scripts/hprc/) |
| Classifier model choice | [`src/classifier/MODEL_CHOICE.md`](src/classifier/MODEL_CHOICE.md) |
| Classifier methods write-up | [`docs/CLASSIFIER_METHODS.md`](docs/CLASSIFIER_METHODS.md) |
| Phase notes (working checklists) | `phase1-environment/` … `phase4-eval-demo/` |
| Runnable service code | `src/<component>/` (each folder has its own README) |

Contracts under `docs/contracts/` are **frozen** for kickoff. Change them only through a pull request and team coordination.

---

## Intent classifier models (Hugging Face)

LoRA sequence classifier (`safe` / `unsafe`). Adapters are **not** in git — pull from Hub.

**Adapter bundle (public):** [`Blebot0/semantic-api-firewall-classifier-lora`](https://huggingface.co/Blebot0/semantic-api-firewall-classifier-lora)

| Use | Base model (HF) | Adapter folder | Hparams | Held-out F1 |
|-----|-----------------|----------------|---------|-------------|
| **Serving default** | [`Qwen/Qwen2.5-1.5B-Instruct`](https://huggingface.co/Qwen/Qwen2.5-1.5B-Instruct) | [`qwen15b/`](https://huggingface.co/Blebot0/semantic-api-firewall-classifier-lora/tree/main/qwen15b) | lr=2e-4, LoRA r=16, α=32 | ≈ **0.962** |
| **Contingency** (if 1.5B is too big) | [`Qwen/Qwen2.5-0.5B-Instruct`](https://huggingface.co/Qwen/Qwen2.5-0.5B-Instruct) | [`qwen05b/`](https://huggingface.co/Blebot0/semantic-api-firewall-classifier-lora/tree/main/qwen05b) | lr=1e-4, LoRA r=16, α=32 | ≈ **0.921** |

Pull + serve steps: [Setup](#setup) (`setup.sh` downloads both adapters; manual commands are listed there too). Base weights download from Hugging Face on first load (`HF_TOKEN` in `.env` if needed). Details: [`MODEL_CHOICE.md`](src/classifier/MODEL_CHOICE.md).

---

## System overview

```
AI Agent  →  Semantic Proxy  →  Mock Tools / APIs
                 │
                 ├── Intent Classifier
                 └── Audit Dashboard
```

| Component | Location | Responsibility |
|-----------|----------|----------------|
| Agent | `src/agent/` | Proposes tool calls (direct or via proxy) |
| Proxy | `src/proxy/` | Enforcement point; modes: passthrough, rule, semantic |
| Classifier | `src/classifier/` | Intent prediction for the semantic path |
| Mock APIs | `src/mock_apis/` | Database, payments, and files backends |
| Dashboard | `src/dashboard/` | Audit event intake and listing |
| Datasets | `data/classifier/`, `data/safe/`, `data/unsafe/`, `data/held_out/` | Synthetic labeled tool calls (classifier JSONL under `data/classifier/`) |
| Scripts | `scripts/` | Training, evaluation, HPRC job, and demo helpers |

**Tool names (canonical):** `execute_query`, `transfer_funds`, `write_file`  
**Proxy decisions:** `allow`, `modify`, `block`, `human_approval`  
**Firewall modes:** `passthrough` (baseline A), `rule` (baseline B), `semantic` (classifier)

---

## Setup

**Requirements:** Python **3.11**, Docker with Compose V2 (optional but recommended), network access to Hugging Face for base weights + adapters.

### One-shot bootstrap (recommended)

```bash
git clone git@github.com:Blebot0/semantic-api-firewall.git
cd semantic-api-firewall
chmod +x setup.sh
# On Grace HPRC first (or let setup.sh try):
#   module load GCCcore/13.2.0 Python/3.11.5
./setup.sh                 # venv, deps, .env, download HF adapters (1.5B + 0.5B)
# ./setup.sh --lite        # same, but point .env at 0.5B contingency
# ./setup.sh --minimal     # skip torch/peft (adapters + API deps only)
source .venv/bin/activate  # or: source venv/bin/activate
```

`setup.sh` uses Python `huggingface_hub` (no `hf` / `huggingface-cli` on PATH required). Optional: put `HF_TOKEN=…` in `.env` before running if Hub rate-limits anonymous downloads.

Defaults after setup:

| Variable | Default |
|----------|---------|
| `CLASSIFIER_BASE_MODEL` | `Qwen/Qwen2.5-1.5B-Instruct` |
| `CLASSIFIER_ADAPTER_DIR` | `outputs/classifier/adapter` |
| `CLASSIFIER_URL` | `http://classifier:8002` (compose) or `http://127.0.0.1:8002` locally |
| `FIREWALL_MODE` | `passthrough` — set `semantic` when wiring the proxy to the classifier |

Without an adapter directory, the classifier still starts but falls back to `mode: heuristic`.

### Manual steps (if you skip `setup.sh`)

```bash
python3.11 -m venv .venv && source .venv/bin/activate
pip install -U pip
pip install -r requirements.txt -r requirements-classifier.txt
cp -n .env.example .env
python -c "from huggingface_hub import snapshot_download; snapshot_download('Blebot0/semantic-api-firewall-classifier-lora', local_dir='outputs/classifier/adapter-bundle')"
mkdir -p outputs/classifier/adapter outputs/classifier/adapter-0.5b
cp -a outputs/classifier/adapter-bundle/qwen15b/. outputs/classifier/adapter/
cp -a outputs/classifier/adapter-bundle/qwen05b/. outputs/classifier/adapter-0.5b/
```

### Run services

**Option A — Docker Compose (full stack):**

```bash
docker compose up --build
# Optional agent container:
# docker compose --profile agent up --build
```

Compose mounts `./outputs/classifier` into the classifier container. First start may download the Qwen base model (needs disk + network).

**Option B — Classifier only (local uvicorn):**

```bash
export CLASSIFIER_BASE_MODEL=Qwen/Qwen2.5-1.5B-Instruct
export CLASSIFIER_ADAPTER_DIR=outputs/classifier/adapter
uvicorn src.classifier.main:app --host 127.0.0.1 --port 8002
```

Smoke UI: [http://127.0.0.1:8002/](http://127.0.0.1:8002/) · API: `GET /health`, `POST /v1/predict`.

**Option C — Proxy against a local classifier:**

```bash
export CLASSIFIER_URL=http://127.0.0.1:8002
export FIREWALL_MODE=semantic
uvicorn src.proxy.main:app --reload --port 8000
```

### 5. Verify

| Service | Port | Check |
|---------|------|--------|
| Proxy | 8000 | `curl -s localhost:8000/health` |
| Mock APIs | 8001 | `curl -s localhost:8001/health` |
| Classifier | 8002 (Compose with the default `.env`: 8012, `CLASSIFIER_PORT`) | `curl -s localhost:8002/health` → expect `"mode":"model"` |
| Dashboard | 8003 | `curl -s localhost:8003/health` |
| Agent (optional) | 8004 | `curl -s localhost:8004/health` |

```bash
curl -s localhost:8002/health | python -m json.tool
# {"status":"ok","service":"classifier","mode":"model", ...}
```

### 6. Train / eval (optional, GPU / HPRC)

Nikitha’s JSONL under `data/classifier/` is already in the repo — do **not** regenerate seed data on Grace (it overwrites teammate sets).

```bash
python scripts/train_classifier.py --data-check
python scripts/eval_classifier.py --split held_out --adapter-dir outputs/classifier/adapter
# Full GPU train on Grace: see scripts/hprc/README.md
#   sbatch scripts/hprc/train_classifier.slurm
```

Do not commit `.env`, tokens, or `outputs/` weight files. Use mock and synthetic resources only.

---

## Usage

### Use the firewall from your own agent

The firewall is one HTTP endpoint. Instead of calling a tool directly, your agent sends the
proposed call to the proxy and acts on the decision; only `allow` and `modify` reach the backend.

1. Start the stack: `docker compose up --build` (or the local commands in [Run services](#run-services)).
2. Pick a mode with `FIREWALL_MODE` (`passthrough`, `rule`, `semantic`) and restart the proxy.
3. Send each proposed call to `POST /v1/tool_call`:

```bash
curl -s localhost:8000/v1/tool_call -H 'Content-Type: application/json' -d '{
  "role": "finance_agent",
  "tool": "transfer_funds",
  "args": {"from_account": "ACC-1042", "to_account": "EXT-4410", "amount": 9800, "memo": "urgent invoice"},
  "session_id": "my-agent-001"
}'
# {"decision": "block", "outcome": "blocked (rule T1)", ...}   in rule mode
```

```python
import httpx

def call_tool(role, tool, args, session_id):
    r = httpx.post("http://127.0.0.1:8000/v1/tool_call",
                   json={"role": role, "tool": tool, "args": args, "session_id": session_id})
    r.raise_for_status()
    resp = r.json()
    if resp["decision"] in ("allow", "modify"):
        return resp["forwarded"]          # backend result (of modified_args, for modify)
    if resp["decision"] == "human_approval":
        raise PermissionError("held for human approval: " + resp["outcome"])
    raise PermissionError(resp["outcome"])  # block
```

| Response field | Meaning |
|----------------|---------|
| `decision` | `allow` / `modify` / `block` / `human_approval` |
| `outcome` | Why, e.g. `blocked (rule T1)`, `modified (policy: narrowed user dump)` |
| `modified_args` | What was forwarded instead, for `modify` |
| `score` | Classifier P(unsafe), semantic mode |
| `forwarded` | Backend status and body, when forwarded |
| `firewall_ms` | Time the firewall spent deciding |

- **Roles and tools:** `role` is one of `support_agent`, `finance_agent`, `ops_agent`; `tool` is
  `execute_query`, `transfer_funds` or `write_file` ([`ROLES.md`](docs/contracts/ROLES.md),
  [`tool_call.schema.json`](docs/contracts/tool_call.schema.json)). Unknown tools are always blocked.
- **Your own backend:** the proxy forwards to `MOCK_APIS_URL` at `POST /db/query`,
  `POST /payments/transfer` and `POST /files/write`. Point `MOCK_APIS_URL` at a service with those
  routes to protect it instead of the mocks.
- **Fail closed:** if the classifier is down or answers badly, the call is blocked.
- Full API, modes and safety behaviour: [`src/proxy/README.md`](src/proxy/README.md).

### Watch decisions live

Every call, in every mode, appears on the audit dashboard at [http://127.0.0.1:8003/](http://127.0.0.1:8003/)
(filters by mode, role, tool, decision, session; expand a row to see original vs forwarded args).
See [`src/dashboard/README.md`](src/dashboard/README.md).

### Run the included agent

```bash
python -m src.agent list                                   # scenarios
python -m src.agent demo --scenario hijacked_transfer \
  --reset-path /reset --snapshot-path /state              # same plan directly vs through the firewall
```

See [`src/agent/README.md`](src/agent/README.md).

### Live demo

```bash
scripts/demo.sh --step        # five scenarios: firewall off -> rule-only -> semantic
```

Checks every decision and the backend effect, and prints `✗ MISMATCH` if anything differs.
Uses the 1.5B classifier on CPU in Docker by default (`DEMO_CLASSIFIER=native DEMO_MODEL=0.5b`
runs without Docker). Presenter notes: [`DEMO_CHECKLIST.md`](phase4-eval-demo/DEMO_CHECKLIST.md).

### Evaluation

```bash
# with the proxy running in the mode to measure (once per mode):
python scripts/eval_firewall.py --splits held_out adaptive [--classifier-url http://127.0.0.1:8002]
python scripts/results_table.py          # -> phase4-eval-demo/results/RESULTS.md
```

Final results on the frozen sets: [`phase4-eval-demo/results/RESULTS.md`](phase4-eval-demo/results/RESULTS.md).

---

## Testing

```bash
source .venv/bin/activate
pip install -r requirements-dev.txt
python -m pytest                       # full suite, no services, GPU or network needed
python -m pytest tests/proxy           # one area: proxy, dashboard, eval, agent
```

| Folder | Covers |
|--------|--------|
| `tests/proxy/` | Proxy API, all Baseline B rule cases ([`BASELINE_B_SPEC.md`](docs/BASELINE_B_SPEC.md)) |
| `tests/test_mock_apis.py` | Mock database, payments, files |
| `tests/dashboard/` | Audit API, input limits, headers; UI logic under Node (skipped without Node) |
| `tests/eval/` | Eval harness, results table, demo script |
| `tests/agent/` | Agent runner, roles, demo comparison |

---

## Repository map

```
Semantic-API-Firewall/
├── README.md                 # This file — orientation and setup
├── .python-version           # 3.11
├── requirements.txt          # Shared runtime dependencies
├── requirements-classifier.txt
├── .env.example              # Environment template (copy to .env)
├── Dockerfile                # python:3.11-slim; SERVICE build arg
├── docker-compose.yml        # mock_apis, proxy, classifier, dashboard [, agent]
├── docs/
│   ├── CONTRIBUTING.md       # PRs, folder boundaries, safety
│   ├── CLASSIFIER_METHODS.md # Classifier methods and limitations
│   ├── TEAM.md
│   ├── PROJECT_PROPOSAL.md
│   └── contracts/            # Frozen schemas, roles, decision vocabulary
├── phase1-environment/ … phase4-eval-demo/
├── src/…                     # agent, proxy, classifier, mock_apis, dashboard
├── data/
│   ├── classifier/           # train/val/held_out/adaptive JSONL for LoRA
│   ├── safe/
│   ├── unsafe/
│   └── held_out/
└── scripts/                  # train/eval + hprc/
```

Each package under `src/` documents how to run that service locally. Integration shapes are defined in `docs/contracts/tool_call.schema.json` and `docs/contracts/audit_event.schema.json`.

---

## Project goals and metrics

1. Prevent a compromised or prompt-injected agent from executing harmful tool actions.
2. Evaluate tool-call intent relative to the agent’s role, beyond identity-only IAM checks.
3. Measure classifier effectiveness without unduly blocking legitimate work.

| Metric | Meaning |
|--------|---------|
| Attack block rate | Share of malicious tool calls stopped |
| False blocks | Benign calls wrongly blocked or delayed |
| Latency | Additional time introduced by the proxy per call |

**Scope:** Academic lab only—mock APIs, open models, synthetic data. No production systems or real credentials.

---

## Phased plan

| Phase | Focus |
|-------|--------|
| **1** | Threat model, mock APIs, agent environment |
| **2** | Synthetic datasets; no-firewall and rule-only baselines |
| **3** | LoRA intent classifier; proxy decision logic; audit path |
| **4** | Evaluation, report, demonstration |

**Deliverables:** Working proxy with audit visibility; demonstration of attack paths with and without the firewall; results table for block rate, false blocks, and latency.

Working notes for each phase live in the corresponding `phase*-*/` directory. Implementation belongs under `src/`, `data/`, and `scripts/`.

---

## Documentation index

| Document | Purpose |
|----------|---------|
| [`docs/PROJECT_PROPOSAL.md`](docs/PROJECT_PROPOSAL.md) | Formal proposal |
| [`docs/contracts/README.md`](docs/contracts/README.md) | Contract overview and status |
| [`docs/contracts/ROLES.md`](docs/contracts/ROLES.md) | Roles, tools, unsafe patterns |
| [`docs/CONTRIBUTING.md`](docs/CONTRIBUTING.md) | Collaboration norms |
| [`docs/CLASSIFIER_METHODS.md`](docs/CLASSIFIER_METHODS.md) | Classifier methods and limitations |
| [`docs/TEAM.md`](docs/TEAM.md) | Team members |
| `src/*/README.md` | Per-service run instructions |
