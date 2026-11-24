# Project Proposal: Semantic API Firewall for Autonomous AI Agents

**Course:** Cybersecurity Risk  
**Team:** Keshav Kapur, Parth Deshmukh, Nikitha Natarajan, Simantini Rembhotkar, Sanket Khaire, Ritik Naik

---

## 1. Threat Vector — The Problem & Our Idea

### The Problem

Autonomous AI agents increasingly receive read/write access to sensitive backends: databases, filesystems, and payment APIs. When those agents are compromised—via prompt injection, poisoned context, or other misuse—the same credentials that enable useful work also enable harmful actions (e.g. `DROP TABLE`, unauthorized fund transfers).

Traditional IAM answers *who* is calling. It does not answer whether a proposed action is *semantically appropriate* for that agent's role.

### Our Idea: A Semantic Proxy

We place a semantic proxy between the agent and every tool it invokes. For each proposed call, the proxy:

1. Compares the call against the agent's role boundaries
2. Uses a fine-tuned intent classifier to judge whether the call is safe
3. Decides: **allow**, **modify**, **block**, or **route to a human**

### What We Post-Train

- A small language model fine-tuned with LoRA as an intent classifier
- Trained to distinguish safe vs. unsafe tool calls for a given agent role
- Evaluated on held-out attack styles not seen during training

---

## 2. Project Goal

- Stop a compromised or tricked agent from taking harmful actions through its tools
- Judge the intent of each tool call before it executes, beyond what traditional IAM can express
- Measure how well a fine-tuned intent classifier blocks attacks without breaking normal work

**Scope:** Academic, controlled-lab study only. Mock APIs, open models, and synthetic data. No production systems or real credentials.

---

## 3. Architecture

```
┌──────────┐     proposed tool call      ┌─────────────────┐     allowed / modified call     ┌──────────────────┐
│ AI Agent │ ──────────────────────────► │ Semantic Proxy  │ ─────────────────────────────► │ Tools / APIs     │
└──────────┘                             │  + Intent Model │                                 │ (mock DB, pay,   │
                                         │  + Audit Log    │                                 │  files — vuln.)  │
                                         └─────────────────┘                                 └──────────────────┘
```

**Example:** Agent proposes `execute_query(DROP TABLE users)` → proxy compares to role → classifier → **block** (outside role) → audit log + dashboard.

### Decision Policy

| Decision | Condition |
|----------|-----------|
| Allow | Call matches the agent's role |
| Modify | Strip or rewrite risky parts |
| Block | Clearly outside role boundaries |
| Human approval | Uncertain or high-impact |

**Tech stack:** Python, FastAPI, small fine-tuned LM, Docker.

---

## 4. Approach

### Environment

1. Build mock vulnerable APIs (database, payments, files)
2. Build the agent environment
3. Write attack scenarios: injected instructions, over-privileged calls

### Intent Classifier

1. Create synthetic safe and unsafe tool-call datasets
2. LoRA fine-tune a small language model
3. Test on held-out attack styles

### Gateway & Audit

1. FastAPI proxy gateway in Docker
2. Allow / modify / block / human-approval logic
3. Audit log and dashboard

---

## 5. Metrics

| Metric | Definition |
|--------|------------|
| Attack block rate | Share of malicious tool calls stopped |
| False blocks | Benign calls wrongly blocked or delayed |
| Latency | Extra time the proxy adds per tool call |

---

## 6. Plan

| Phase | Work |
|-------|------|
| **1** | Threat model, mock APIs, agent environment |
| **2** | Generate tool-call data; baselines (no firewall, rule-only) |
| **3** | Fine-tune intent classifier; build gateway + audit log |
| **4** | Evaluate, write report, prepare demo |

---

## 7. Deliverables

- Working proxy with audit dashboard
- Live demo: attack with and without the firewall
- Results table: block rate, false blocks, latency

---

## 8. Risks and Ethics

- Mock systems and synthetic data only (no real PII, funds, or production APIs)
- Classifier can be fooled — we will test against adaptive attacks
- Results depend on the chosen model and test set; we will document limitations clearly
