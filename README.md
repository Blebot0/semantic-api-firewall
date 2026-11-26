# Semantic API Firewall for Autonomous AI Agents

**Course:** Cybersecurity Risk  
**Team:** Keshav Kapur, Parth Deshmukh, Nikitha Natarajan, Simantini Rembhotkar, Sanket Khaire, Ritik Naik  
**Repository:** [Blebot0/semantic-api-firewall](https://github.com/Blebot0/semantic-api-firewall)

This repository contains the shared implementation for an academic, controlled-lab study of a semantic proxy that sits between an autonomous agent and its tools. The proxy evaluates each proposed tool call against role boundaries and may **allow**, **modify**, **block**, or request **human approval**. An intent classifier (LoRA fine-tuned later in the project) supports the semantic path. All backends are mock services; data is synthetic.

---

## Start here

| If you need… | Open |
|--------------|------|
| Local setup and service ports | [Setup](#setup) below |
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

```bash
# Download adapters
huggingface-cli download Blebot0/semantic-api-firewall-classifier-lora \
  --local-dir outputs/classifier/adapter-bundle
mkdir -p outputs/classifier/adapter
cp -a outputs/classifier/adapter-bundle/qwen15b/. outputs/classifier/adapter/

# Serve (defaults match .env.example)
export CLASSIFIER_BASE_MODEL=Qwen/Qwen2.5-1.5B-Instruct
export CLASSIFIER_ADAPTER_DIR=outputs/classifier/adapter
# Contingency: CLASSIFIER_BASE_MODEL=Qwen/Qwen2.5-0.5B-Instruct
#              CLASSIFIER_ADAPTER_DIR=outputs/classifier/adapter-0.5b
#              (cp -a …/qwen05b/. outputs/classifier/adapter-0.5b/)
```

Base weights download from Hugging Face on first load (`HF_TOKEN` in `.env` if the Hub requires it). More detail: [`MODEL_CHOICE.md`](src/classifier/MODEL_CHOICE.md).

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

**Requirements:** Python **3.11**, Docker with Compose V2.

```bash
python3.11 -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env               # add HF_TOKEN locally if downloading models

docker compose up --build
# Optional agent container:
# docker compose --profile agent up --build
```

| Service | Port | Health check |
|---------|------|----------------|
| Proxy | 8000 | `GET /health` |
| Mock APIs | 8001 | `GET /health` |
| Classifier | 8002 | `GET /health` |
| Dashboard | 8003 | `GET /health` |
| Agent (optional profile) | 8004 | `GET /health` |

Classifier training (GPU / HPRC):

```bash
pip install -r requirements-classifier.txt
python scripts/generate_classifier_seed_data.py
python scripts/train_classifier.py --data-check
# On HPRC: sbatch scripts/hprc/train_classifier.slurm
```

Do not commit `.env`, tokens, or model weight files. Use mock and synthetic resources only.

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
