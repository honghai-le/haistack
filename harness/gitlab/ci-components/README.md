# slop2ship CI components

Four GitLab CI/CD components. Copy this folder into its own GitLab project (for example `your-group/slop2ship-ci`) so that `templates/` is at the project root, publish it in the CI/CD catalog, and tag releases.

| Component | Where it runs | What it does |
|---|---|---|
| `verify` | Every project, injected by the pipeline execution policy | MR checks (`check_mr.py`), secret scan, injection scan, and the repository's verify command |
| `release` | Each project that deploys with AWS CDK | `cdk diff` on MRs, then a plan and a manual deployment in a protected environment, with a release record in the audit bucket |
| `decision-export` | One audit project per group, on a daily schedule | Copies approvals, merges, board and slop2ship labels, overrides and deployment approvals to the audit bucket |
| `flow` | The same audit project, on schedules | Moves board cards after a person decided, and reports where work waits ([docs/board.md](../../../docs/board.md#let-the-cards-move-themselves)) |

```yaml
include:
  - component: $CI_SERVER_FQDN/your-group/slop2ship-ci/release@0.1.0
    inputs:
      cdk_dir: infra
      aws_region: eu-west-1
      plan_role_arn: arn:aws:iam::111111111111:role/slop2ship-app-plan
      deploy_role_arn: arn:aws:iam::111111111111:role/slop2ship-app-deploy
      audit_bucket: <AuditBucketName output>
```

Rules for using them:

- **Pin a version** (`@0.1.0`), never a branch. A change to a component is a harness change (G6): the harness owners review it and tag a new version.
- **Runners:** the jobs use shell runners tagged `slop2ship` with slop2ship installed in `/opt/slop2ship` (see [`harness/install`](../../install)). The deploy job uses a separate protected runner tagged `slop2ship-deploy`.
- **Fail closed:** a script error fails the job. Only a warning (exit code 3) lets the pipeline continue.
- **No secrets in inputs:** inputs are visible in the pipeline. Roles come from OIDC (`id_tokens`), not from stored keys.

Each job's exact behavior is described in the comment at the top of its template.
