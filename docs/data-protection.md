# Data protection

Goal: AI tools make the team faster without the code base, secrets or customer data leaving
the places the company approved.

## Where data goes

| Data | Where it may go | How |
| --- | --- | --- |
| Source code and issues | The model, and nothing else. By default through your company's Claude account; with the AWS add-on through Amazon Bedrock in your AWS account and region | Claude Code refuses other accounts and providers (`forceLoginOrgUUID`, `allowedProviders`). With the add-on, IAM allows model calls only with the slop2ship guardrail. |
| Secrets (keys, tokens, passwords, `.env`) | Nowhere | The guard blocks reads of secret files and environment dumps; it redacts secrets in tool output; the MCP proxy redacts results. Code runs where the keys are not ([containment.md](containment.md)). With the add-on, the Bedrock guardrail masks or blocks credentials. |
| Customer and production data | Nowhere, except scoped read-only observability queries | Production MCP access is read-only, and `env:prod` queries need a person's confirmation (HS-303). Tests use made-up data (HS-104) in a database that lives for one run (HS-306). |
| Company documents you import | Your knowledge repository | Only `public` and `internal`. Secrets are refused, e-mail addresses taken out, and tables are described without their rows ([knowledge.md](knowledge.md#import-what-you-already-have)). |
| Prompts and responses (AWS add-on) | Your CloudWatch Logs, encrypted with your KMS key, if you turn on text logging | `scripts/aws/enable-bedrock-logging.sh --text yes|no`. People decide; see below. |
| Tool decisions | The guard's log on the machine, and your audit bucket with the add-on | The guard writes a hash-chained log with previews that are redacted and cut to 400 characters; prompt text is not stored (`store_prompt_text: false`). |

Check what your contract says about training and storage: the terms of your Claude plan, or the AWS terms for Bedrock. Use a company
plan, not personal accounts. At the time of writing AWS says that Bedrock does not use your prompts or responses to train models and does not
share them with model providers.

## Data classes per repository

Each repository has `.ai-policy.json` with a class:

| Class | AI work |
| --- | --- |
| `public`, `internal` | Allowed with the tools listed in the file |
| `confidential` | Only the engines and MCP servers the file allows; reviewers check data handling |
| `restricted` | No AI work. The guard denies every tool call in the repository (HS-103). |

A missing or broken `.ai-policy.json` is treated as `restricted`: fail closed.

## Logging prompt text (AWS add-on): a decision for people

Logging prompt and response text helps you investigate a jailbreak or a leak. It also means a
copy of the code the agents read sits in CloudWatch Logs for as long as you keep records. slop2ship makes no
default: the data owner and security choose `--text yes` or `--text no`. With `no`, you still
keep who called which model, when, and the token counts. Either way, the log group is
encrypted with the slop2ship key, and you should allow only the security team to read it.

## Records nobody can delete early, so no secrets in them

With the AWS add-on, audit records cannot be deleted before the retention you choose ends (S3 Object Lock, compliance
mode). A secret that leaks into a record stays there. Therefore:

- The guard redacts secrets before it writes a record, and keeps only short previews.
- Release records and decision exports carry links, hashes and decisions, not content.
- Failure records and knowledge pages are checked for secrets and e-mail addresses in CI.
- If a secret still reaches a record, rotate the secret. You cannot delete the record.

## Personal data

Records name GitLab usernames and IAM roles, because the audit must say who decided. They
should not contain e-mail addresses, customer names or other personal data. Check your local
law (for example GDPR) for how long you may keep activity logs of employees before you choose
`retentionDays`, and tell your people what is recorded.
