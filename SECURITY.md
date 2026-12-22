# Security policy

haistack is a security tool, so a bypass is a serious bug.

## Report a problem

Please report privately with
[GitHub private vulnerability reporting](https://github.com/honghai-le/haistack/security/advisories/new).
Do not open a public issue for a bypass.

Include the haistack version or commit, the tool and version (Claude Code, Kiro, GitLab), the steps
or the input that gets past a control, and what it lets an agent do.

We aim to answer within 7 days. This is a small project: there is no bug bounty.

## What counts

- A tool call, shell command or MCP call that the guard policy should deny but allows.
- A way for an agent to change its own rules, the guard, the policy or the audit log.
- Secret text that reaches the model or a record without redaction.
- Code in `haistack-sandbox` that reaches the network, a key, a file outside its copy of the project, or a right to drop a table.
- An injection that makes the guard miss a decision label, merge, approval or deploy action.
- An IAM or CDK gap that lets a role do more than its documented job, or lets someone delete or
  change audit records.

Known limits are listed in the [README](README.md#limits) and in
[docs/guardrails.md](docs/guardrails.md). Reports that make these limits worse are still welcome.

## When you add a fix

Add the attack to `guard/tests/corpus/attacks.json` (or a unit test), so it stays fixed.
Do not put real secrets in tests: build test secrets from parts at runtime, like the existing tests.
