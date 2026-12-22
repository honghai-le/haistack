# ADR 0006: One operator role for planned security changes

- Status: accepted, for the AWS add-on (see [ADR 0009](0009-containment-and-optional-aws.md))
- Date: 2026-12-22

## Context

The tamper rules turn the kill switch on when someone changes Bedrock logging, slop2ship IAM
policies, the audit buckets, the trail or the alerting outside CloudFormation. Some of those changes
are planned: turning on invocation logging after the first deploy, or turning the kill switch on and
off. Without an exception, the security team's own setup step would stop all AI.

## Decision

A role, `<name>-operator`, for the security team. It can only:

- read and change the kill-switch policy versions;
- set Bedrock invocation logging to the slop2ship log group (and pass the logging role to Bedrock);
- write manual records under `alerts/manual/` and read the stack outputs.

Changes made through this role do not turn the kill switch on. They raise the
`slop2ship-operator-change` alarm and the responder writes an alert record, so every use is seen and
kept with the other records. The role's trust is the account; who may assume it is set in IAM Identity
Center or with an IAM policy, for the security team only. Sessions last at most one hour.

## Consequences

- Planned changes do not need the kill switch to be turned off, and do not hide among false alarms.
- The operator role is a valuable target. Use it only through Identity Center with MFA, and review
  the `operator-change` notices.
- Every other change to protected resources is still tampering, including by administrators.
