# Contributing

For project orientation and local setup, start with the root [README.md](../README.md).

## Branches and pull requests

- Create a feature branch from `main` and open a pull request into `main`.
- Prefer small changes scoped to a single module when possible.
- Shared interfaces live under [`contracts/`](./contracts/). Update those documents in the same pull request if behavior changes, and notify the team.

## Where to work

| Area | Path | Notes |
|------|------|--------|
| Mock APIs | `src/mock_apis/` | Database, payments, files stubs |
| Agent | `src/agent/` | Scenarios; direct vs proxy modes |
| Datasets and attack labels | `data/` | `safe/`, `unsafe/`, `held_out/` |
| Intent classifier | `src/classifier/` | Predict API; training later |
| Semantic proxy | `src/proxy/` | `/v1/tool_call`; firewall modes |
| Audit dashboard | `src/dashboard/` | Event intake and listing |
| Eval / demo helpers | `scripts/`, `phase4-eval-demo/` | Metrics and demonstration |
| Phase working notes | `phase1-environment/` … `phase4-eval-demo/` | Checklists and status |

Each `src/*/README.md` describes how to run that service locally.

## Contracts

Schemas, decision vocabulary, firewall modes, and the role-to-tool matrix are documented in [`contracts/`](./contracts/) and are frozen for kickoff. Treat renames of tools, roles, or field names as breaking changes.

## Environment and safety

- Python 3.11; Docker image `python:3.11-slim` (see root README).
- Copy `.env.example` to `.env` for local secrets. Do not commit `.env`, API tokens, or model weights.
- Use mock APIs and synthetic data only. Do not connect to production systems or real credentials.
