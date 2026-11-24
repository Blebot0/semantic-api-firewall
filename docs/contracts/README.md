# Integration contracts

Freeze these early so modules compose.

## Flow

```
Agent  --POST /v1/tool_call-->  Proxy  --classify-->  Classifier
                                  |--audit-->  Dashboard
                                  |--forward-->  Mock APIs (if allow / modify)
```

## Schemas

| File | Use |
|------|-----|
| [tool_call.schema.json](./tool_call.schema.json) | Agent → proxy request; classifier input; dataset rows |
| [audit_event.schema.json](./audit_event.schema.json) | Proxy → dashboard / eval log |

## Decisions

| Decision | Meaning |
|----------|---------|
| `allow` | Forward call as proposed |
| `modify` | Forward with `modified_args` |
| `block` | Do not call mock APIs |
| `human_approval` | Hold / deny in CI; pause in interactive demos |

## Firewall modes

| Mode | Behavior |
|------|----------|
| `passthrough` | Allow all (Baseline A / early integration) |
| `rule` | Role allowlist + pattern rules (Baseline B) |
| `semantic` | LoRA intent classifier |
