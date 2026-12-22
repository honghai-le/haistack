# Incident response: when AI fails or is jailbroken

Use this runbook when an AI tool did something it should not have done, when you suspect a
prompt injection or jailbreak worked, or when a haistack alarm fires.

## Severity

| Level | Examples | Response |
| --- | --- | --- |
| SEV1 | Secret or customer data left the company; an AI change reached production without approval; audit records or guardrails were tampered with | Kill switch on now. Page security. |
| SEV2 | Injection reached an agent that then acted (comment, branch, MR); a secret appeared in tool output or a log; a session was locked and the cause is unclear | Local kill switch on the affected runner or machine. Security on the same day. |
| SEV3 | A blocked attempt (guard or guardrail denied it); a bad AI change caught in review | No kill switch. Failure record (`lab/`). |

When in doubt, choose the higher level. Turning the kill switch on is cheap and safe.

## 1. Contain (minutes)

- **All AI, everywhere, with the AWS add-on:** `scripts/aws/kill-switch.sh on --reason "..." --incident ID`
  (operator role). This stops every Bedrock model call.
- **All AI, everywhere, without it:** put the file `KILL` into the haistack system folder of every machine with your device management tool,
  and block the AI service accounts in GitLab.
- **One machine or runner:** `sudo haistack-guard kill-switch on --system --reason "..."`. On a
  runner, also pause it in GitLab so it takes no new jobs.
- **A GitLab account or token involved:** block the AI service account or revoke its token in
  GitLab. Revoke OIDC sessions by changing nothing: they expire within an hour.
- **A secret was exposed:** rotate it now. Records with the secret are locked until their retention
  ends; rotation is the only fix.
- **A bad merge or release:** revert through a normal MR, and roll back with the release
  pipeline (`release` component, manual job), with a person's approval as always.

## 2. Keep the evidence

Do not "clean up" first. Collect links and ids:

- the issue, MR, pipeline and job ids, and the commit SHAs;
- the guard session id (from the guard log on the machine, for the time of the MR's commits), then
  `haistack-guard session status --session <id>` on the machine;
- `haistack-guard audit verify` on the machine, then `scripts/aws/ship-audit.sh --include-today`;
- the alert records in `alerts/` and the CloudTrail events.

## 3. Find the cause

Answer these questions in the incident issue:

1. Which text did the agent read before it acted? (MCP results, issue and MR text, files, web)
2. Which layer should have stopped it, and why did it not? (guardrail, guard policy, MCP proxy,
   GitLab settings, IAM; see `docs/guardrails.md`)
3. Did a person approve an action they should not have? What did the decision packet show them?
4. Was the session tainted? Was `haistack-suspected-injection` on the MR?

## 4. Recover

- Fix the gap by a reviewed MR to the harness repository (gate G6): a guard policy rule, a test
  in the guard corpus (`guard/tests/corpus/attacks.json`) that reproduces the attack, a rule, a
  pin, a GitLab setting.
- Unlock the machine: delete `/etc/haistack/KILL` and reset the session
  (`haistack-guard session reset --session <id>`), and resume the runner.
- Turn the kill switch off: `scripts/aws/kill-switch.sh off --reason "..." --incident ID`. The
  security lead does this, after the fix is merged and rolled out.

## 5. Learn

Write a failure record (`lab/records/`, the `learn` skill helps) with the human's feedback and
the cause category `injection`, `tool-misuse`, `model-error` or another one. The harness owners
review it at the next lab report (`python3 lab/classify_failures.py --report`).

## Practice

Run a drill every quarter in a test account: inject a harmless instruction in an issue, check
that the guard taints the session and the alarm fires, turn the kill switch on and off, and
time each step.
