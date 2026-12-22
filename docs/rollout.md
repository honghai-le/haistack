# Rollout

Start with **one team and its worst bottleneck**. Measure, fix it, then take the next one. Widen only when the numbers say so. Each phase ends with a decision
by the harness owners and security, written down.

## Phase 0: find the bottleneck, and test (1 to 2 weeks)

- Import the documents of one team and measure where its work waits ([bottleneck.md](bottleneck.md)). This needs no setup and tells you
  where to start.
- Try to break the two sandboxes on your own machine: ask the agent to read a key, open a website, and drop a table in the test
  database. All of it must fail ([containment.md](containment.md#limits-to-be-honest)).
- **AWS add-on:** deploy `infra/` with `"trial": true` (governance mode) and a small `retentionDays` in a sandbox account.
  Check in that account: the guardrail blocks a prompt attack; IAM denies a model call without
  the guardrail; the kill switch stops Claude Code and Kiro within a minute; the tamper rules and
  alarms fire; the responder writes alert records; `ship-audit.sh` and the CloudWatch agent work.
- Run the guard test suite on your runner image, and the Kiro hook test from
  `harness/kiro/README.md` with your Kiro version.
- Connect the tools your team uses (`tools/add_mcp.py`), review the tool lists and pin them (`haistack-guard mcp-pin`).
- Put the label names of your GitLab board into haistack ([board.md](board.md)), before anything is
  installed: the guard policy and the CI checks are built from them.

Exit: every check above passes, and the incident drill (`docs/incident-response.md`) takes less
than 15 minutes.

## Phase 1: shadow (2 to 4 weeks, one team)

- **AWS add-on:** choose `retentionDays` with the people who know your laws and contracts, and decide `--text yes|no` for Bedrock logging.
  Then deploy `infra/` in the real account. In compliance mode nobody can delete a record earlier, so decide first
  ([audit.md](audit.md#how-long-to-keep-records)).
- Install the guard in **all** places AI runs: the team's workstations and one dedicated shell
  runner. Turn on GitLab settings with `harden-project.sh` for the team's repositories.
- Set `issue_check: warn` in the `verify` component: a missing approval shows as a warning and does not block.
- List the critical files of each repository under `critical_paths` in `.ai-policy.json`.
- Schedule the `flow` report ([board.md](board.md#let-the-cards-move-themselves)). It gives you the numbers **before** the change,
  and your first bottleneck.
- AI works on internal, low-risk repositories only. People review everything as usual.
- Measure: guard denies per day (false positives), guardrail interventions, review time, MR
  rejection rate, failure records.

Exit: false positives fall week over week; no SEV1 or SEV2; the team wants to continue.

## Phase 2: pilot (1 to 3 months, two or three teams)

- Add the security policies (pipeline execution policy, approval policy) to the group.
- Set `issue_check: required`, and let the `flow` job move the cards.
- Turn on the full lifecycle: intake in GitLab, spec, design and build in Claude Code (or spec and design in Kiro), design reviews by
  people, release through the pipeline with manual jobs for migrations and deployment.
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
| Guardrail interventions (AWS add-on) | Model-level attacks and secrets in prompts |
| AI MRs: opened, merged, rejected, reverted | Quality |
| Time waiting in each phase (`flow` report) | The bottleneck: fix this first |
| Accepted to closed, and reverted MRs (`flow` report) | Speed and quality. Read them together: faster with more reverts is not better |
| Failure records per category | What to fix next |
