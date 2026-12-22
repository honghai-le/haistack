# Rollout

Start small, measure, and widen only when the numbers say so. Each phase ends with a decision
by the harness owners and security, written down.

## Phase 0: test account (1 to 2 weeks)

- Deploy `infra/` with `"trial": true` (governance mode, short retention) in a sandbox account.
- Check in that account: the guardrail blocks a prompt attack; IAM denies a model call without
  the guardrail; the kill switch stops Claude Code and Kiro within a minute; the tamper rules and
  alarms fire; the responder writes alert records; `ship-audit.sh` and the CloudWatch agent work.
- Run the guard test suite on your runner image, and the Kiro hook test from
  `harness/kiro/README.md` with your Kiro version.
- Pin your MCP servers (`haistack-guard mcp-pin`) and review the tool lists.
- Put the label names of your GitLab board into haistack ([board.md](board.md)), before anything is
  installed: the guard policy and the CI checks are built from them.

Exit: every check above passes, and the incident drill (`docs/incident-response.md`) takes less
than 15 minutes.

## Phase 1: shadow (2 to 4 weeks, one team)

- Deploy `infra/` in the real account with compliance mode. From now on records are kept for
  five years: decide `--text yes|no` for Bedrock logging first.
- Install the guard in **all** places AI runs: the team's workstations and one dedicated shell
  runner. Turn on GitLab settings with `harden-project.sh` for the team's repositories.
- AI works on internal, low-risk repositories only. People review everything as usual.
- Measure: guard denies per day (false positives), guardrail interventions, review time, MR
  rejection rate, failure records.

Exit: false positives fall week over week; no SEV1 or SEV2; the team wants to continue.

## Phase 2: pilot (1 to 3 months, two or three teams)

- Add the security policies (pipeline execution policy, approval policy) to the group.
- Turn on the full lifecycle: intake in GitLab, specs and designs in Kiro, design reviews by people,
  build in Claude Code, Duo review, release through the pipeline with `cdk diff` and manual deploy.
- Hold the lab review every two weeks. Expect most changes to be guard policy tuning, skill text
  and knowledge pages.
- Measure: lead time from accepted issue to merge, change failure rate of AI MRs vs others,
  rework, the share of AI MRs merged without changes, and the lab report.

Exit: the change failure rate of AI MRs is not worse than the team's baseline; the incident drill
works with the pilot teams; the cost per merged MR is acceptable.

## Phase 3: expand

- Add teams in waves. Each new repository gets `.ai-policy.json`, the templates and
  `harden-project.sh`. Restricted repositories stay out.
- Review the rulebook and the lab report every quarter. Rotate the knowledge page owners' review dates.

## What to measure from day one

| Measure | Why |
| --- | --- |
| Guard decisions (allow, ask, deny) per rule | Tuning and false positives |
| Injection detections and tainted sessions | Attack pressure |
| Guardrail interventions | Model-level attacks and secrets in prompts |
| AI MRs: opened, merged, rejected, reverted | Quality |
| Time in each gate | Where people wait |
| Failure records per category | What to fix next |
