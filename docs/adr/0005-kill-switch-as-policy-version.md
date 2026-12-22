# ADR 0005: The kill switch is an IAM policy version

- Status: accepted, for the AWS add-on (see [ADR 0009](0009-containment-and-optional-aws.md))
- Date: 2026-12-22

## Context

When AI is attacked or misbehaves, we need to stop all model calls at once, from one place, in a
way that a compromised machine cannot undo. Options: change each user's permissions, delete the
guardrail, disable the model in Bedrock, or flip a policy.

## Decision

A customer-managed policy, attached next to the invoke policy to everyone who uses AI. Its first
version denies nothing. "On" makes a new default version that denies all Bedrock model calls.
"Off" sets an older "off" version back as the default.

- The responder turns it on automatically for tampering. It cannot turn it off (no
  `SetDefaultPolicyVersion`).
- People use the operator role with `scripts/aws/kill-switch.sh`. "Off" needs an incident id, a
  typed confirmation and a written record first.
- Any other IAM change to slop2ship policies is itself tampering and turns the kill switch on.

## Consequences

- Takes effect in seconds, for every tool that uses Bedrock, everywhere.
- CloudFormation shows drift while the kill switch is on. The policy document must never change in
  a deployment, or the deployment would make a new default version and turn the kill switch off.
- IAM keeps at most five versions. The scripts delete old "on" versions first, so an "off" version
  always stays.
- Tools that do not use Bedrock are not stopped by it: use the guard's local kill switch too.
