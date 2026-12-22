# ADR 0001: The model is not a security boundary

- Status: accepted
- Date: 2026-12-22

## Context

AI coding tools follow instructions from AGENTS.md, steering files and skills. They also read
untrusted text: issues, MR comments, logs, web pages and MCP results. Research and practice show
that prompt injection and jailbreaks work some of the time against every model.

## Decision

No protection in slop2ship depends on the model obeying. Every rule that matters for security has
a deterministic control outside the model: guard hooks, the MCP proxy, managed settings, GitLab
permissions and settings, CI checks, and IAM. Instructions to the model are there to make good
behavior likely and to explain blocks, not to enforce.

## Consequences

- Rules need code: each `block` rule in the rulebook names what enforces it (`enforced_by`).
- Some rules cannot be fully enforced (for example "use synthetic data"); they are `warn` rules,
  checked in review.
- The guard must be installed everywhere AI runs. Machines without it may not use the AI service
  roles (IAM) or the AI runners (GitLab tags).
