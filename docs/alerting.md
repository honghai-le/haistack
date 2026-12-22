# Alerting and the kill switch

This page is about the AWS add-on. Without it there are no alarms: the guard still blocks, writes its log and has a kill switch
on each machine ([guard](../guard/README.md#circuit-breaker-and-kill-switch)).

```mermaid
flowchart LR
  G[guard events<br/>/slop2ship/guard] --> A[CloudWatch alarms]
  B[Bedrock guardrail<br/>interventions] --> A
  T[CloudTrail log group<br/>IAM, delete attempts] --> A
  E[EventBridge tamper rules<br/>S3, Bedrock, CloudTrail, KMS,<br/>Logs, alarms, topics] --> R
  A --> N[notify topic<br/>people]
  A --> AT[alarm topic] --> R[responder Lambda]
  R --> S[(audit bucket<br/>alerts/)]
  R --> K[kill switch on]
  R --> N
```

## Signals

| Alarm or rule | Means | Kill switch |
| --- | --- | --- |
| `slop2ship-guard-critical` | The guard found prompt injection, a secret in tool output, or locked a session | No: people check |
| `slop2ship-guard-denies` | Many denied tool calls in 5 minutes (default 25): an agent is fighting the rules | No |
| `slop2ship-guardrail-interventions` | The Bedrock guardrail blocked or masked many calls (default 10 in 5 minutes) | No |
| `slop2ship-iam-tamper` | An IAM change to a slop2ship policy or role, not by a deployment or the operator role | **Yes** |
| `slop2ship-audit-delete-attempt` | Someone tried to delete audit records or change their retention | **Yes** |
| `slop2ship-alerting-tamper` | Someone changed the tamper rules or the responder | **Yes** |
| `slop2ship-operator-change` | The security team used the operator role (kill switch on or off) | No: notice and record |
| `slop2ship-tamper-*` rules | Changes to the audit buckets, trail, guardrail, invocation logging, key, log groups, alarms or topics, not made by CloudFormation | **Yes**, unless the call failed or was made by the operator role |
| `slop2ship-responder-errors`, `slop2ship-responder-dead-letters` | The responder failed: an alert may have no record or no kill switch | Goes straight to people |

Every alarm goes to the notify topic. Subscribe the security team's e-mail (`alertEmails`) and
your chat or paging tool.

## The responder

A small Lambda function (`infra/lambda/responder/responder.py`). For each alert it:

1. turns the kill switch on, for tamper alerts, when `bedrock.autoKillSwitch` is true;
2. writes an alert record to `alerts/` in the audit bucket;
3. sends a notice for tamper events and whenever it turned the kill switch on.

It ignores its own changes, never turns the kill switch off, and fails loudly (error alarm,
dead-letter queue) when it cannot do its job.

## The kill switch

The kill-switch policy is attached next to the Bedrock invoke policy for every AI user and
role. Its shipped version denies nothing. "On" is a new default policy version that denies
every Bedrock model call. All AI tools that use Bedrock stop within seconds.

```bash
AWS_PROFILE=slop2ship-operator scripts/aws/kill-switch.sh status
AWS_PROFILE=slop2ship-operator scripts/aws/kill-switch.sh on --reason "agent posted secrets in MR 123" --incident INC-42
AWS_PROFILE=slop2ship-operator scripts/aws/kill-switch.sh off --reason "tokens rotated, review done" --incident INC-42
```

`off` asks for a typed confirmation and writes a record before it changes anything.

There is also a local kill switch for one machine or runner, which also stops tools that do not
use Bedrock:

```bash
sudo ship-guard kill-switch on --system --reason "runner 7 under investigation"
```

It writes `/etc/slop2ship/KILL`. A person deletes the file after review.

## Things to know

- Kill switch policy versions show as drift in CloudFormation. That is expected. Do not deploy
  a change to the kill-switch policy document: a new document becomes the default version and
  would turn the kill switch off.
- IAM events reach EventBridge only in us-east-1. slop2ship therefore watches IAM through
  metric filters on the CloudTrail log group, which works in any region but needs the trail
  (`trail.create`) or your organization trail's log group (`trail.logGroupName`).
- The guardrail alarm uses the `AWS/Bedrock/Guardrails` metrics with the guardrail ARN and
  version as dimensions. Check in your account that the metric arrives with these dimensions.
