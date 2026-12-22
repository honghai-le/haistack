# ADR 0004: Records in S3 Object Lock, for a time the user chooses

- Status: accepted, for the AWS add-on (see [ADR 0009](0009-containment-and-optional-aws.md))
- Date: 2026-12-22

## Context

We must keep a record of AI actions and human decisions, and be able to show that nobody changed or
removed records, including administrators and an attacker with admin rights. How long depends on who
uses slop2ship: laws, contracts and budgets differ. The first version fixed the time at five years,
which is too long for some and maybe too short for others.

## Decision

Audit and trail buckets use S3 Object Lock in **compliance** mode, versioning, KMS encryption, TLS only
and no public access. Writers may only put objects under their own prefix.

The time is one setting, `retentionDays`. It has **no default**: the stack does not build until somebody
chooses. A hidden default would be a decision nobody made, and compliance mode does not let you undo it.

Governance mode, where some users can delete records, is used only with `"trial": true`, for a test account.

## Consequences

- Nobody can delete a record early, not even to fix a mistake. A secret that reaches a record must be
  rotated.
- A longer time later is easy, but it applies to new records only. A shorter time never applies to
  records that already exist.
- The buckets and the KMS key are kept when the stack is deleted (`RETAIN`), and the stack has
  termination protection.
- If the KMS key were disabled or deleted, records could no longer be read: key changes raise a
  tamper alert and turn the kill switch on, and key deletion has a 30-day waiting period.
