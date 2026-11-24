# Semantic API Firewall for Autonomous AI Agents

**Course:** Cybersecurity Risk  
**Team:** Keshav Kapur, Parth Deshmukh, Nikitha Natarajan, Simantini Rembhotkar, Sanket Khaire, Ritik Naik

---

## Threat Vector

### The Problem

- Agents get read/write access to databases, files, and payment APIs
- Prompt injection or a compromised agent can misuse that access
- IAM checks *who* is calling, not whether the action makes sense

### Our Idea: A Semantic Proxy

- Sits between the agent and every tool it invokes
- Compares each proposed call to the agent's role boundaries
- Decides: **allow**, **modify**, **block**, or **route to a human**

### What We Post-Train

- A small language model fine-tuned (LoRA) as the intent classifier
- Learns safe vs. unsafe tool calls for a given agent role
- Evaluated on held-out attack styles

---

## Project Goal

1. Stop a compromised or tricked agent from taking harmful actions through its tools (e.g. dropping a database, moving funds)
2. Judge the **intent** of each tool call before it executes, beyond what traditional IAM permissions can express
3. Show, with measurements, how well a fine-tuned intent classifier blocks attacks without breaking normal work

**Scope:** Academic, controlled-lab study. Mock APIs, open models, and synthetic data only.

---

## Architecture

```
AI Agent  →  Semantic Proxy  →  Tools / APIs
                 │
                 ▼
         Intent Classifier
```

| Component | Role |
|-----------|------|
| **AI agent** | Proposes a tool call, e.g. `execute_query(DROP TABLE users)` |
| **Semantic proxy** | Compares the call to the agent's role boundaries using the intent classifier |
| **Tools / APIs** | Mock databases, payments, and file APIs (vulnerable on purpose) |

### Decision for Each Call

| Decision | When |
|----------|------|
| **Allow** | Call matches the agent's role |
| **Modify** | Strip or rewrite risky parts |
| **Block** | Clearly outside role boundaries |
| **Human approval** | Uncertain or high impact |

Every decision is written to an audit log and shown in a dashboard.

**Tech stack:** Python **3.12**, FastAPI, small fine-tuned language model, Docker (`python:3.12-slim`).

---

## Setup

```bash
# Python 3.12 (see .python-version)
python3.12 -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt

# Env (HF token for classifier downloads; never commit .env)
cp .env.example .env

# Stub stack
docker compose up --build
# Optional agent service:
# docker compose --profile agent up --build
```

| Service | Port | Health |
|---------|------|--------|
| Proxy | 8000 | `/health` |
| Mock APIs | 8001 | `/health` |
| Classifier | 8002 | `/health` |
| Dashboard | 8003 | `/health` |

Classifier training extras: `pip install -r requirements-classifier.txt`.  
Contracts: [`docs/contracts/`](docs/contracts/).

---

## Approach

### Environment

- Build mock vulnerable APIs (database, payments, files)
- Build the agent environment
- Write attack scenarios: injected instructions, over-privileged calls

### Intent Classifier

- Create safe and unsafe tool-call data (synthetic)
- LoRA fine-tune a small language model
- Test on held-out attack styles

### Gateway & Audit

- FastAPI proxy gateway in Docker
- Allow / modify / block / human-approval logic
- Audit log and dashboard

---

## Metrics

| Metric | Description |
|--------|-------------|
| **Attack block rate** | Share of malicious tool calls stopped |
| **False blocks** | Benign calls wrongly blocked or delayed |
| **Latency** | Extra time the proxy adds per tool call |

---

## Plan & Expected Outcomes

| Phase | Focus |
|-------|--------|
| **Phase 1** | Threat model, mock APIs and agent environment |
| **Phase 2** | Generate tool-call data; baseline: no firewall, rule-only firewall |
| **Phase 3** | Fine-tune the intent classifier; build the gateway and audit log |
| **Phase 4** | Evaluate, write report, prepare demo |

### Deliverables

- Working proxy with audit dashboard
- Live demo: attack with and without the firewall
- Results table: block rate, false blocks, latency

### Risks and Ethics

- Mock systems and synthetic data only
- Classifier can be fooled: test against adaptive attacks
- Results depend on the chosen model and test set

---

## Repository Layout

```
Semantic-API-Firewall/
├── README.md
├── .python-version               # 3.12
├── requirements.txt
├── requirements-classifier.txt
├── .env.example
├── Dockerfile                    # python:3.12-slim
├── docker-compose.yml
├── docs/
│   ├── contracts/                # tool_call + audit_event schemas
│   ├── PROJECT_PROPOSAL.md
│   └── TEAM.md
├── phase1-environment/ … phase4-eval-demo/
├── src/
│   ├── agent/                    # Agent environment
│   ├── proxy/                    # FastAPI semantic proxy gateway
│   ├── classifier/               # Intent classifier (LoRA)
│   ├── mock_apis/                # Mock DB / payments / files APIs
│   └── dashboard/                # Audit log dashboard
├── data/
│   ├── safe/                     # Benign tool-call examples
│   ├── unsafe/                   # Malicious / out-of-role examples
│   └── held_out/                 # Held-out attack styles for eval
└── scripts/                      # Training, eval, demo helpers
```
