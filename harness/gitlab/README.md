# GitLab harness

GitLab is where people make the decisions, so it holds the hard boundaries: protected branches, approvals, protected environments, and CI jobs that projects cannot remove. Agents prepare work; these settings make sure a person decides.

| Folder | What it is |
|---|---|
| [`ci-components/`](ci-components) | The `verify`, `migrate`, `flow`, `release` (AWS CDK) and `decision-export` (AWS audit bucket) CI components |
| [`scripts/`](scripts) | The Python scripts the components run: `check_mr.py`, `board.py`, `release_record.py`, `export_decisions.py`, `flow.py`, with tests |
| [`security-policies/`](security-policies) | A pipeline execution policy that injects the verify jobs into every pipeline, and an approval policy (Ultimate) |
| [`setup/harden-project.sh`](setup/harden-project.sh) | Sets and checks one project's settings. A person with the Owner role runs it. |
| [`duo/`](duo) | GitLab Duo review instructions, generated from the rulebook |

## Set up a group

1. **Service account for AI work.** Create one GitLab service account (or bot user) per AI tool, for example `ai-claude-code`. AI tools push and comment with that account's token, never with a person's token. Give it the Developer role on the projects where AI works, and no role in the group. Put the usernames in the `ai_accounts` input of the verify component: labels added by these accounts never count as human decisions.
2. **Component project.** Copy `ci-components/` into `your-group/slop2ship-ci` and tag `0.1.0`.
3. **Security policy project.** Copy `security-policies/policy.yml` to `.gitlab/security-policies/policy.yml` in a security policy project, put `policy-ci.yml` next to it, fill in the values, and link the project to your top group. Without Ultimate, include the verify component in each project's `.gitlab-ci.yml` and protect that file with CODEOWNERS; this is weaker, because a maintainer can remove it.
4. **Each project.** Copy [`templates/repo`](../../templates/repo) into the project, fill in `AGENTS.md`, `CODEOWNERS` and `scripts/verify.sh`, then run `setup/harden-project.sh` for it. Pass `--label-group` with the group that holds your board labels, so that project members, AI accounts included, cannot rename them.
5. **Tokens.** Add these CI/CD variables to the group:

   | Variable | Settings | Used by | Token |
   |---|---|---|---|
   | `SLOP2SHIP_READ_API_TOKEN` | masked and hidden, **not** protected | `check_mr.py` reads label events and the linked issue | A bot with the Reporter role and only the `read_api` scope. It must be readable in MR pipelines, which run on unprotected branches, so give it nothing that writes. |
   | `SLOP2SHIP_EXPORT_TOKEN` | masked, hidden, protected | `export_decisions.py` in the audit project | A group access token with the Reporter role and the `read_api` scope. Audit events need the Owner role; without it the export records that they were skipped. |
   | `SLOP2SHIP_FLOW_TOKEN` | masked, hidden, protected | `flow.py` in the audit project | A group access token with the Reporter role. Scope `read_api` for the report; `api` if it also moves cards. Add its username to `ai_accounts`. |

   **Database logins** are variables of the project: protected, masked, and limited to one environment (for example `production`). Then only the approved job for that environment can read them. `harden-project.sh` reports a database variable that is set up in another way.

   AWS access uses OIDC roles from the slop2ship stack. Do not store AWS keys in CI variables; `harden-project.sh` reports them.

## Decisions and who makes them

| Gate | Decision | Who | How GitLab enforces it |
|---|---|---|---|
| G1 intake | Accept an issue for AI work | Product owner | `status::approved` in `phase::intake`; agents are blocked from setting it |
| G2 spec | Approve the spec | Tech lead | `status::approved` in `phase::analyze`; `check_mr.py` checks who set it |
| G3 design | Approve the design | Architect or tech lead, not the MR author | `status::approved` in `phase::design`; `check_mr.py` checks who set it |
| G4 merge | Approve and merge | Code owners | Protected branch, code owner approval, approval policy, no approval by author or committers |
| G5 release | Approve the migrations and the deployment | Release approvers | Protected environment with approval rules; the jobs `slop2ship-migrate-<environment>` and deploy are manual, migrations first |
| G6 harness | Change rules, CI, policies | Harness owners | CODEOWNERS, `check_mr.py` HS-003 |

G2 and G3 are for the full path. Bugs and chores skip them, unless a person moved the card there or the MR changes a file under `critical_paths` in `.ai-policy.json`. Between G3 and G4 nobody has to approve anything: agents may only open drafts, the developer who asked marks the MR ready, and CI checks it. A failed check can be accepted only with a `ship-override-<rule>` label from a person who is not the author.

For G1 to G3 the decision is the board label `status::approved`, set by a person while the card is in that phase. `check_mr.py` reads the label history of the linked issue ([`scripts/board.py`](scripts/board.py)), so the approval still counts after the card moves on. The rules, and how to use your own label names, are in [docs/board.md](../../docs/board.md).

## Quick actions

A line that starts with `/` in an issue, MR description or comment runs as a quick action (for example `/merge`, `/approve`, `/label`) with the rights of the account that posts it. This is why:

- the AI account has only the Developer role and is never a code owner or deployment approver, so `/approve` and `/merge` from it cannot satisfy a gate;
- the guard blocks agent text that adds decision labels or that it cannot read (`$(...)`, variables, `--fill`);
- the rules tell agents never to start a line with `/`.

The approval and merge settings are the real protection; the guard and the rules lower the noise.

## Shell runners

The components run on shell runners. A shell runner runs every job as the same local user, so a job can read what an earlier job left on the machine. Use these rules:

- Separate runners for MR pipelines and for deployments. Register the deploy runner as **protected**, so only protected branches use it, and tag it `slop2ship-deploy`.
- `/opt/slop2ship` and `/etc/slop2ship` belong to root and are not writable by the runner user, so a job cannot change the guard or the scripts other jobs run.
- No AWS keys, `~/.aws/credentials`, SSH keys or GitLab tokens in the runner user's home. Jobs get short-lived AWS credentials from OIDC.
- Turn on `ci_separated_caches` (the setup script does) so unprotected branches cannot poison caches used by protected ones.
- If you can use Docker or Kubernetes executors later, do; the components work there with the same commands.

## Limits

- MR pipelines run branch code. The `cdk diff` job runs `cdk synth` on that code with the plan role, which can only read CloudFormation and the bootstrap version. Keep it that way.
- Approval policies cannot match file paths. Harness file changes rely on CODEOWNERS with code owner approval required, plus `check_mr.py` HS-003 for AI-assisted MRs.
- The check for migrations that delete data (HS-604) looks for patterns such as `DROP TABLE` in added lines. It skips the backout part. Something unusual gets past it, so a reviewer reads every migration.
- `CI_MERGE_REQUEST_DESCRIPTION` is cut at 2700 characters. `check_mr.py` reads the full description from the API when a token is set.
