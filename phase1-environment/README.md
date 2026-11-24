# Phase 1 — Environment

**Goal:** Threat model, mock APIs, and agent environment.

## Tasks

- [ ] Write threat model (compromised / prompt-injected agent misusing tools)
- [ ] Implement mock vulnerable APIs: database, payments, files (`src/mock_apis/`)
- [ ] Stand up agent environment that proposes tool calls (`src/agent/`)
- [ ] Draft initial attack scenarios (injected instructions, over-privileged calls)

## Exit criteria

Threat model document + runnable mock APIs + agent that can propose tool calls against them.
