# ADR 0002: Models through Amazon Bedrock with an enforced guardrail

- Status: accepted, for the AWS add-on (see [ADR 0009](0009-containment-and-optional-aws.md))
- Date: 2026-12-22

## Context

Claude Code and Kiro can call models through vendor APIs or through Amazon Bedrock. We need the
model calls to stay in our AWS account and region, to be logged, to pass a
guardrail that the user cannot skip, and to stop when we say stop.

## Decision

AI tools call models through Bedrock with IAM credentials from the company's identity center.
The invoke policy allows `InvokeModel` only with the slop2ship guardrail
(`bedrock:GuardrailIdentifier`), and denies every call without it. A kill-switch policy, attached
next to it, can deny every call within seconds. Invocation logging goes to a KMS-encrypted log
group, kept as long as the other records (ADR 0004).

## Consequences

- One place to stop all AI: the kill switch.
- Model choice is limited to what Bedrock offers in the region (`bedrock.modelIdPatterns`).
- The tools must send the guardrail headers. For Claude Code: `ANTHROPIC_CUSTOM_HEADERS` in
  managed settings. This must be tested with each tool version.
- Tools that cannot use Bedrock (for example a SaaS feature that calls its own model) are outside
  this control. GitLab Duo is one: it is limited to reviewing and commenting.
