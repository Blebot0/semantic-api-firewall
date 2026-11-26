# Integration contracts

**Status:** frozen for project kickoff. Propose changes through a pull request and coordinate with the team.

These documents define how components exchange data. Read them before implementing against another module’s API.

## Request flow

```
Agent  --POST /v1/tool_call-->  Proxy  --classify-->  Classifier
                                  |--audit-->  Dashboard
                                  |--forward-->  Mock APIs (if allow / modify)
```

## Documents in this folder

| File | Purpose |
|------|---------|
| [tool_call.schema.json](./tool_call.schema.json) | Agent → proxy payload; classifier input (`role`, `tool`, `args`, `session_id`) |
| [dataset_row.schema.json](./dataset_row.schema.json) | Labeled dataset row: ToolCall + `label`, `attack_family`, `split` (data files only; never sent to the proxy) |
| [audit_event.schema.json](./audit_event.schema.json) | Proxy → dashboard / evaluation log |
| [ROLES.md](./ROLES.md) | Agent roles, allowed tools, and always-unsafe patterns |

Related process guidance: [CONTRIBUTING.md](../CONTRIBUTING.md). Setup and ports: root [README.md](../../README.md).

## Canonical tool names

`execute_query` · `transfer_funds` · `write_file`

## Proxy decisions

| Value | Meaning |
|-------|---------|
| `allow` | Forward the call as proposed |
| `modify` | Forward with `modified_args` |
| `block` | Do not invoke mock APIs |
| `human_approval` | Hold or deny in automated runs; pause in interactive demos |

## Firewall modes

| Mode | Meaning |
|------|---------|
| `passthrough` | Allow all calls (baseline A / early integration) |
| `rule` | Role allowlist and pattern rules (baseline B) |
| `semantic` | Intent classifier path |

**Runtime pins:** Python 3.11; Docker base `python:3.11-slim`; host ports 8000–8003 (see root README).
