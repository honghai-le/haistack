# slop2ship AWS infrastructure (CDK)

**This is an add-on.** slop2ship works without AWS ([what you get with and without it](../README.md#with-and-without-the-aws-add-on)).

One CDK stack, `Slop2Ship`, with:

| Part | File | What |
| --- | --- | --- |
| Audit store | `lib/audit-store.ts` | Audit bucket and trail bucket with S3 Object Lock (compliance mode, for the time you choose), KMS, TLS only; a multi-region CloudTrail with file validation; log groups for guard events and Bedrock invocations; the guard writer policy |
| Model access | `lib/model-access.ts` | Bedrock guardrail (prompt attacks, credentials); invoke policy that allows model calls only with the guardrail; kill-switch policy; operator role |
| Alerting | `lib/alerting.ts`, `lambda/responder/` | Topics, tamper rules, metric filters, alarms, the responder Lambda |
| GitLab OIDC | `lib/gitlab-oidc.ts` | OIDC provider; per application a read-only plan role (`cdk diff`, any branch) and a deploy role (protected branch only); the decision-export role |
| Configuration | `lib/config.ts`, `cdk.json` | The `slop2ship` context, validated with clear errors |

See `docs/audit.md`, `docs/alerting.md` and `docs/adr/` for the reasons.

## Configure

Edit the `slop2ship` object in `cdk.json`. **You must choose `retentionDays`**: `cdk synth` fails until you do.
Ask the people who know your laws, contracts and budget (see [docs/audit.md](../docs/audit.md#how-long-to-keep-records)).


| Field | Default | Notes |
| --- | --- | --- |
| `name` | `slop2ship` | Prefix for every resource name |
| `retentionDays` | none, you choose | Nobody can delete a record before this many days |
| `trial` | `false` | `true` only for a test account: records can still be removed by people with the right permission (governance mode) |
| `deleteAfterDays` | `0` | Delete records after this many days, at least `retentionDays`. `0`: never delete them automatically |
| `alertEmails` | `[]` | Each address must confirm the SNS subscription |
| `trail.create` | `true` | Set `false` and `trail.logGroupName` to use your organization trail's log group |
| `gitlab.url` | | Your GitLab, https, for example `https://gitlab.example.com` |
| `gitlab.existingProviderArn` | | Reuse an IAM OIDC provider for GitLab that already exists |
| `gitlab.apps[]` | | `name`, `project`, `branch` (the only branch that may deploy, default `main`), `stackPattern` (the CloudFormation stacks the plan role may read, for `cdk diff`), `cdkQualifier` (default `hnb659fds`) |
| `gitlab.auditProject`, `auditBranch`, `exportGroups` | `main` | The project and branch that run the decision export, and the groups it exports |
| `bedrock.modelIdPatterns` | `["anthropic.*"]` | Models the invoke policy allows |
| `bedrock.autoKillSwitch` | `true` | The responder turns the kill switch on for tampering |
| `bedrock.interventionThreshold` | `10` | Guardrail interventions in 5 minutes before the alarm |
| `guard.denyThreshold` | `25` | Guard denies in 5 minutes before the alarm |

## Build, test, deploy

```bash
npm ci
npm test                      # compile and run the stack tests (no AWS access needed)
python3 -m unittest discover -s lambda/responder
npx cdk synth                 # needs CDK_DEFAULT_ACCOUNT and CDK_DEFAULT_REGION, or AWS credentials
```

Deploy like any other infrastructure: by MR, with `cdk diff` in the MR and a manual, approved deploy
job (the `release` component in `harness/gitlab/ci-components`). The first deploy is done by a
person with administrator rights in the account:

```bash
npx cdk bootstrap
npx cdk diff
npx cdk deploy                # review the IAM changes it shows before you confirm
```

After the first deploy:

1. Confirm the SNS e-mail subscriptions.
2. Decide on prompt text logging, then run `scripts/aws/enable-bedrock-logging.sh --text yes|no`
   with the operator role.
3. Attach `BedrockInvokePolicyArn` **and** `KillSwitchPolicyArn` to the permission set people use
   for AI tools, and `GuardWriterPolicyArn` to the runner and workstation roles that ship guard logs.
4. Allow only the security team to assume `OperatorRoleArn`.
5. Put `GuardrailArn` and `GuardrailVersion` into the Claude Code settings for Bedrock
   (`harness/claude/managed-settings.d/20-bedrock.json`, installed with `--claude --bedrock`) and the Kiro configuration.
6. Put the plan and deploy role ARNs into each application's `.gitlab-ci.yml` (release component
   inputs), and the audit bucket name into the release and decision-export components.

## Things to test in your account

These depend on AWS behavior that unit tests cannot show:

- A model call without the guardrail headers is denied; one with them works. The value AWS compares
  with `bedrock:GuardrailIdentifier` is the guardrail ARN plus the version; check it in your region.
- The guardrail's masking of credentials in the input behaves as you expect.
- The guardrail alarm receives the `AWS/Bedrock/Guardrails` metric with the ARN and version dimensions.
- CloudTrail and the CloudWatch agent can write to the locked buckets and the encrypted log groups.
- Turning the kill switch on stops Claude Code and Kiro within a minute.

## Things to know

- The stack has termination protection. Buckets, the key and log groups are kept if it is deleted.
- The kill switch shows as drift in CloudFormation when it is on. Never change the kill-switch policy
  document in a deployment; see `docs/adr/0005-kill-switch-as-policy-version.md`.
- The plan role can read CloudFormation and the bootstrap version, but cannot assume the CDK lookup
  role. Applications whose `cdk diff` needs context lookups must commit `cdk.context.json`.
- The deploy role assumes the CDK bootstrap roles of its qualifier, so it can do whatever the
  bootstrap's CloudFormation execution policy allows: by default, administrator access. Bootstrap
  each application with its own qualifier and a narrow policy
  (`cdk bootstrap --qualifier <q> --cloudformation-execution-policies <policy ARN>`). The protected
  environment, the approval and the protected branch are what stop a bad deploy; keep them on.
