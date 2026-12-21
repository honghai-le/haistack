# Lifecycle: from intake to release

```mermaid
flowchart LR
  A[Intake<br/>GitLab issue] -->|G1 accept| B[Analyze<br/>Kiro spec]
  B -->|G2 approve spec| C[Develop<br/>Claude Code or Kiro<br/>draft MR]
  C -->|G3 mark ready| D[QA<br/>verify.sh, tests, evidence]
  D -->|G4 accept evidence| E[MR manager<br/>checks, Duo review,<br/>decision packet]
  E -->|G5 approve and merge| F[Release<br/>cdk diff, manual deploy]
  F -->|G6 approve deploy| G[Operate]
  G -->|failure + human feedback| H[Learn<br/>failure record]
  H -->|G7 harness change| A
```

Each stage has one skill (Claude Code plugin `plugins/haistack`) and one steering file
(`harness/kiro/steering`) with the same text. The skills cannot start on their own
(`disable-model-invocation: true`): a person starts each stage.

## Stages

| Stage | AI does | A person decides | Tools | Output |
| --- | --- | --- | --- | --- |
| Intake | Turns a request into an issue with a clear problem, acceptance criteria, data class and risk. Flags missing facts. | **G1**: a product owner accepts the issue with the label `haistack::accepted`. | GitLab issue template `haistack-intake`, GitLab MCP, knowledge MCP | An accepted issue |
| Analyze | Reads the code and knowledge, writes the spec: requirements (EARS: "When ..., the system shall ..."), design, tasks, risks, test plan. | **G2**: a tech lead approves with `haistack::spec-approved`. | Kiro specs (`harness/kiro/spec-templates`), code MCP | An approved spec |
| Develop | Works on a branch `ai/<issue>-<name>`, in small commits with the trailer `AI-Assisted: <tool>`, runs `scripts/verify.sh`, opens a **draft** MR. | **G3**: the developer who asked for the work marks it ready. | Claude Code (build and run), Kiro, the guard | A draft MR with evidence |
| QA | Maps every acceptance criterion to a test, runs the tests, reports what was not tested. | **G4**: a reviewer accepts the evidence. A failed check can be overridden only with a `haistack-override-<rule>` label from a person who is not the author. | GitLab CI `verify` component, `check_mr.py` | Test evidence in the MR |
| MR manager | Writes the decision packet: summary, AC table, risks, what was not checked, suspicious input. GitLab Duo reviews against the rulebook. | **G5**: code owners approve and merge. The author and the committers cannot approve. | GitLab Duo, approval policy, protected branch | A merged change |
| Release | Shows `cdk diff` on the MR, writes the release record, drafts the rollback plan. | **G6**: a release approver approves the manual deploy job in a protected environment. | GitLab CI `release` component, AWS CDK, GitLab OIDC roles | A deployed release and a release record |
| Learn | Writes a failure record with the human's feedback; suggests a cause and a harness change with evidence. | **G7**: the harness owners decide on the change, by MR to the harness repository. | `lab/`, `knowledge/` | A better harness |

## Gates

| Gate | Decision | Who | How GitLab enforces it |
| --- | --- | --- | --- |
| G1 | Accept an issue for AI work | Product owner | Label `haistack::accepted`; the guard and the MCP proxy block agents from adding it |
| G2 | Approve the spec | Tech lead | Label `haistack::spec-approved`; `check_mr.py` checks who added it |
| G3 | Mark the MR ready | The developer who asked for the work | Agents may only open drafts |
| G4 | Accept the test evidence | Reviewer | CI jobs; override labels from a person who is not the author |
| G5 | Approve and merge | Code owners | Protected branch, code owner approval, approval policy |
| G6 | Approve the deployment | Release approvers | Protected environment with approval rules; manual deploy job |
| G7 | Change rules, CI or policies | Harness owners | CODEOWNERS on the harness repository; HS-003 |

`haistack::accepted` and `haistack::spec-approved` are a scoped label pair on purpose: an issue is
in one state at a time. `haistack::ai-assisted` marks AI work on MRs. The plain label
`haistack-suspected-injection` can sit next to it.

## Where each tool fits

- **GitLab** is the system of record: issues, MRs, approvals, pipelines, environments.
- **Kiro** is for intake and analysis: specs with requirements, design and tasks.
- **Claude Code** is for building and running code: it edits, runs tests and opens draft MRs.
- **GitLab Duo** reviews MRs against the rulebook after the deterministic checks.
- **AWS CDK** describes all infrastructure, including haistack's own. Changes reach AWS only
  through CloudFormation in a pipeline that a person approves.

## What "done" means

A change is done when it is merged with approvals, deployed through the pipeline with a human
approval, recorded (release record and decision export in the audit bucket), and when the issue
links all of it. A change that failed is done when its failure record is closed.
