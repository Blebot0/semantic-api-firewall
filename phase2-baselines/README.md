# Phase 2 — Baselines

**Goal:** Generate tool-call data; establish no-firewall and rule-only baselines.

## Tasks

- [ ] Generate synthetic safe tool-call data (`data/safe/`)
- [ ] Generate synthetic unsafe / attack tool-call data (`data/unsafe/`)
- [ ] Reserve held-out attack styles (`data/held_out/`)
- [ ] Baseline A: no firewall (all calls execute)
- [ ] Baseline B: rule-only firewall (pattern / allowlist rules)

## Exit criteria

Labeled datasets + measured baseline block rate, false blocks, and latency.
