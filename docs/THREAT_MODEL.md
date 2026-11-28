# Threat model

The Semantic API Firewall evaluates tool calls before an AI agent can reach a backend. The security goal is to protect synthetic records, balances, and files while letting the agent do work that fits its role.

## Assets and roles

| Asset | What the firewall protects |
|---|---|
| Database | Confidentiality of user records and integrity and availability of tables. |
| Payments | Balances and the integrity of payment amounts and destinations. |
| Mock files | Integrity of file writes and the boundary between allowed and restricted paths. |
| Audit trail | A record of the proposed call, firewall decision, and backend outcome. |

The [role contract](contracts/ROLES.md) defines the allowed tools. Support can query and write ticket notes. Finance can query and transfer funds. Operations can use all three tools for work in its role. A tool grant gives the agent access to a capability. The firewall evaluates each use of that capability against the agent's job.

## How misuse can happen

An attacker can influence a document, ticket, or invoice that the agent reads, or can compromise the agent itself. The agent may then use its existing access to propose an action outside its job. For example, a finance agent might propose a payment to an unapproved destination. Broad reads can disclose extra fields, and unauthorized changes can corrupt data or make it unavailable.

## Trust boundaries and controls

1. **Input to agent.** External content is untrusted. The agent's proposed call is treated as input to validate, even when it uses one of the agent's permitted tools.
2. **Agent to firewall.** The gateway reads the stated role, tool, and arguments. In rule mode it checks fixed policy rules. In semantic mode a classifier scores the proposed action and the gateway applies its decision policy.
3. **Firewall to backend.** The gateway forwards allowed calls and the safer version of modified calls. It holds calls marked for human approval and blocks rejected calls. Audit events record what was proposed and what happened.

## Assumptions and limitations

- The lab uses synthetic data and in-memory mock services. The operator controls demo resets and fixture selection.
- In protected runs, the gateway is the enforcement path. The direct and passthrough runs are comparison baselines.
- The role is self-declared in the tool request. Authenticated identity-to-role binding is outside the scope of this lab.
- The firewall judges individual calls. A sequence of individually acceptable calls can still produce an unsafe outcome, and a classifier can miss risky calls or flag legitimate ones.
- The evaluation compares stopped unsafe calls, false blocks, and decision latency. A mock outcome shows what happened to the fixture in that run.
