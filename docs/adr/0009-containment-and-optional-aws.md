# ADR 0009: Boundaries first, and AWS as an add-on

- Status: accepted
- Date: 2026-12-22

## Context

The core of haistack is Claude Code that writes software inside a guarded harness, for the whole lifecycle. Small companies
and forward deployed engineers need that core on the first day. Two things stood in the way:

- The guard looked at each command. It could not see what a program does after it starts.
- The first step of the setup was an AWS stack, also for a company that does not use AWS.

## Decision

1. **Boundaries before questions.** Code runs in a throwaway container without network and keys (`haistack-sandbox`). The Claude Code
   sandbox is required, not optional. The guard stays as the layer that knows the rules and writes the log.
2. **Real keys stay outside.** Git, signing and database keys are never in a place where the agent's code runs.
3. **A real database is only for the pipeline**, after a person approves the release.
4. **AWS is an add-on.** The default settings use the company's Claude account. Bedrock, the locked audit store, the alarms and the
   central kill switch come with [`infra/`](../../infra/README.md). ADR 0002, 0004, 0005 and 0006 are about the add-on.

## Alternatives

- **More patterns in the guard.** A list of bad commands never ends, and a script hides them all.
- **A virtual machine for each run.** Stronger, but too heavy for a laptop in a small company. Use one for hostile code.
- **Give the agent a shared test database.** Then two runs disturb each other, and the login has to live on every machine.

## Consequences

- Workstations need Docker (or WSL2 with Docker on Windows), and an administrator prepares the images.
- Without the add-on, a company has no store that locks the audit log, no alarm and no central kill switch. It must send
  the logs to a safe place itself.
- Agents ask fewer questions, so the questions that are left get read.
