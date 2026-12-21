---
inclusion: manual
---

<!-- Generated from plugins/haistack/skills/release/SKILL.md by tools/render.py. Do not edit by hand. -->

Use this steering with `#haistack-release` in Kiro chat. haistack stage 6. Prepare release notes, a risk summary, the cdk diff summary, post-deploy checks and a rollback plan, so a human can approve the deployment in a GitLab protected environment (gate G6).

# Release (stage 6, gate G6)

Goal: a release packet that lets an approver say yes or no to a deployment with confidence. The deployment itself is a manual GitLab job in a protected environment. Only a human approver can run it. You never deploy (HS-304, HS-601).

## Steps

1. **List what is in the release.** Merged MRs since the last release tag, with their issues. Mark which ones are AI-assisted.
2. **Read the release pipeline.** Open the `haistack-release-plan` job and its `cdk diff` artifact. The deploy job uses exactly the cloud assembly that this job made, so the diff is what will be deployed.
3. **Summarize the infrastructure change** from the diff in plain words: resources added, changed, replaced or deleted. Call out replacements and deletions of data stores, IAM changes, security group changes and anything that causes downtime.
4. **Write the release notes** (HS-602): user-facing changes, risk, how to check that the release works, and the rollback step.
5. **Post-deploy checks:** the dashboards, Datadog queries and smoke tests that show the release works, with the expected values.
6. **Rollback plan:** the exact steps, for example "run the deploy job of pipeline <id> again" for code, and the backout for each migration (HS-603). Say if a step cannot be undone.
7. **Post the release packet** on the release issue or MR after the user confirms, with the decision "Approve deployment to <environment>?".

## Stop here

The approvers of the protected environment approve the deployment in GitLab, then a human runs the manual deploy job. GitLab records who approved and who ran it, and the job writes a release record to the audit bucket.
