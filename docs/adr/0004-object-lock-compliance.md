# ADR 0004: Five-year records in S3 Object Lock, compliance mode

- Status: accepted
- Date: 2026-12-22

## Context

We must keep a record of AI actions and human decisions for five years, and be able to show that
nobody changed or removed records, including administrators and an attacker with admin rights.

## Decision

Audit and trail buckets use S3 Object Lock in **compliance** mode with a default retention of 1827
days, versioning, KMS encryption, TLS only and no public access. Writers may only put objects under
their own prefix. Governance mode is allowed only with `"trial": true`, for a test account.

## Consequences

- Nobody can delete a record early, not even to fix a mistake. A secret that reaches a record must
  be rotated. Costs of a mistake last five years.
- The buckets and the KMS key are kept when the stack is deleted (`RETAIN`), and the stack has
  termination protection.
- If the KMS key were disabled or deleted, records could no longer be read: key changes raise a
  tamper alert and turn the kill switch on, and key deletion has a 30-day waiting period.
