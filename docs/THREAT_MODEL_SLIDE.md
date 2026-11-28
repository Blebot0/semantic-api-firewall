# Threat model

**What we protect** · User records, payment balances and destinations, and file writes.

**How misuse starts** · A poisoned ticket or invoice, or a compromised agent, can turn ordinary tool access into an unsafe action.

**Where we intervene** · The firewall evaluates each proposed call using the agent's stated role and arguments. It can allow, narrow, block, or hold the call for review, and records its decision.

**What the demo assumes** · All data and services are synthetic. The role comes from the request. The gateway evaluates one call at a time.
