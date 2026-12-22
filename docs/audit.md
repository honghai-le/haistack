# Audit: five years of records

Every AI action and every human decision leaves a record that nobody can change or delete
for five years (1827 days), not even an AWS administrator.

## What is recorded where

| Record | Written by | Where | Kept |
| --- | --- | --- | --- |
| Every tool call decision (allow, ask, deny), injection and secret findings, locked sessions | `haistack-guard` on each machine | `~/.haistack/audit/<yyyy-mm-dd>.jsonl` (hash chain), then `s3://<audit bucket>/guard/<aws user id>/<host>/` by `scripts/aws/ship-audit.sh`; live copy in the `/haistack/guard` log group | S3: 5 years, locked. Log group: 1 year (for alarms and search). |
| Every model call | Amazon Bedrock invocation logging | `/haistack/bedrock-invocations` log group | 5 years |
| MR, issue and deployment decisions: who approved, merged, moved which card, set which label, approved which deployment, when | `decision-export` CI component (daily pipeline schedule) | `s3://<audit bucket>/decisions/<group>/` | 5 years, locked |
| Releases: commit, pipeline, job, who started the deploy job, `cdk diff` and cloud assembly hashes, result | `release` CI component | `s3://<audit bucket>/releases/<project>/<yyyy>/<mm>/<dd>/` | 5 years, locked |
| Alerts and kill switch changes | Responder Lambda, `kill-switch.sh` | `s3://<audit bucket>/alerts/` | 5 years, locked |
| Every AWS API call, including reads and writes of the audit bucket | CloudTrail (multi-region, file validation on) | Trail bucket (locked) and `/haistack/cloudtrail` log group | Bucket: 5 years. Log group: 1 year. |
| Failure records and harness decisions | People, by MR | `lab/records/` in the harness repository (Git history) | Forever, plus the decision export |

## Why records cannot be changed

- The audit and trail buckets use **S3 Object Lock in compliance mode** with a default retention
  of 1827 days. In compliance mode no user, including the root user, can shorten the retention
  or delete a locked object version before it expires.
- Versioning is on, so an overwrite makes a new version; the old version stays locked.
- Each machine may write only under its own AWS user id (`guard/${aws:userid}/*`), and cannot
  read or delete.
- The guard's local files are hash-chained. `haistack-guard audit verify` finds a changed or
  removed record. `ship-audit.sh` ships a broken chain anyway, as evidence, and fails.
- CloudTrail log file validation lets you prove that trail files were not changed.
- Delete attempts and retention changes raise the `haistack-audit-delete-attempt` alarm, which
  turns the kill switch on.

A **trial** setting (`"trial": true`, governance mode, short retention) exists for a first test
account only. Governance mode can be bypassed by a privileged user, so it is not an audit store.

## Costs

Objects move to S3 Glacier Instant Retrieval after 90 days and to Glacier Deep Archive after
365 days. Locked objects cannot be deleted early, so a mistake (for example a debug loop that
writes millions of records) costs money for five years. Watch the bucket size in the first weeks.

## Questions people will ask

**Who approved the release of commit X?** Look in `releases/<project>/...` for the record with that
commit: it names the pipeline, the deploy job, who started it, and the diff hash. The deployment
approvals for that job are in the decision export (`decisions/<group>/`, type `deployment`).

**What did the agent do in MR 123?** Take the branch and the time window from the MR, then search
the guard records of the runner or workstation for that window in the `/haistack/guard` log group
(last year) or in the S3 files (older). Each record has the host, user, session and tool.

**Can we prove nothing was deleted?** Compare the hash chains (`haistack-guard audit verify` on
the downloaded files), the CloudTrail digest files (`aws cloudtrail validate-logs`), and the
alert records for delete attempts.
