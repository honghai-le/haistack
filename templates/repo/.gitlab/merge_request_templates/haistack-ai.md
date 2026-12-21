Closes #<!-- issue number -->

## What changed and why

<!-- Two to five sentences in plain words. -->

## Acceptance criteria and tests

| AC | Test | Result |
|---|---|---|
| AC-1 | `<test file and name>` | <!-- pass / fail --> |
| AC-2 | `<test file and name>` | |

## Verify

`./scripts/verify.sh`: <!-- the real result, for example "pass" or "fail: 2 lint errors in src/x.ts" -->

## Dependencies, infrastructure and data

- **New dependencies (HS-305):** <!-- none, or package@version and why -->
- **Infrastructure (HS-304):** <!-- none, or what changes; the cdk diff job shows the details -->
- **Migrations (HS-603):** <!-- none, or owner and backout step -->

## Not checked

-

## Decision packet: MR ready

**Decision needed:** Mark this MR ready for review?
**Who decides:** the developer who asked for this work, then the code owners
**Recommendation:** <!-- one sentence --> (confidence: <!-- high / medium / low -->)

### Risks

-

### Suspicious input

<!-- "None found." or the quoted text, where it was found, and why it looks like an instruction to an AI tool (HS-203) -->

<sub>Prepared with AI assistance (label haistack::ai-assisted). A human decides.</sub>

<!--
Write every line as text: a line that starts with a slash runs as a GitLab quick action.
Reviewers: GitLab Duo review comments start with the haistack rule id.
To accept a blocking haistack CI finding, a reviewer who is not the MR author adds the label
haistack-override-<rule id>. GitLab records who added it.
-->
