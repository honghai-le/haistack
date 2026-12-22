# Lifecycle: from intake to release

```mermaid
flowchart LR
  A[Intake<br/>GitLab issue] -->|G1 accept| B[Analyze<br/>Kiro spec]
  B -->|G2 approve spec| X[Design<br/>options, diagram,<br/>security, rollout]
  X -->|G3 design review| C[Develop<br/>Claude Code or Kiro<br/>draft MR]
  X -.->|wrong problem| B
  C -->|G4 mark ready| D[QA<br/>verify.sh, tests, evidence]
  D -->|G5 accept evidence| E[MR manager<br/>checks, Duo review,<br/>decision packet]
  E -->|G6 approve and merge| F[Release<br/>cdk diff, manual deploy]
  F -->|G7 approve deploy| G[Operate]
  G -->|failure + human feedback| H[Learn<br/>failure record]
  H -->|G8 harness change| A
```

Each stage has one skill (Claude Code plugin `plugins/haistack`) and one steering file
(`harness/kiro/steering`) with the same text. The skills cannot start on their own
(`disable-model-invocation: true`): a person starts each stage.

## Stages

| Stage | AI does | A person decides | Tools | Output |
| --- | --- | --- | --- | --- |
| Intake | Turns a request into an issue with a clear problem, acceptance criteria, data class and risk. Flags missing facts. | **G1**: a product owner checks the type and accepts the issue. | GitLab issue template `haistack-intake`, GitLab MCP, knowledge MCP | An accepted issue |
| Analyze | Reads the code and knowledge, writes the spec: requirements (EARS: "When ..., the system shall ..."), impact, risks, open questions. Says whether a design review is needed. | **G2**: a tech lead approves the spec. | Kiro specs (`harness/kiro/spec-templates`), code MCP | An approved spec: **what** must be true |
| Design | Compares at least two options, draws the data flow, writes down security, data, infrastructure, failure cases, rollout and rollback, plans the tasks and tests, fills in the review checklist. | **G3**: an architect or tech lead reviews and approves the design. Not the MR author. Security joins for high risk, `confidential` data, permissions or network changes. | Kiro specs, code and knowledge MCP, `cdk synth` and `cdk diff` (read-only) | An approved design: **how** it will work |
| Develop | Works on a branch `ai/<issue>-<name>`, in small commits with the trailer `AI-Assisted: <tool>`, runs `scripts/verify.sh`, opens a **draft** MR. | **G4**: the developer who asked for the work marks it ready. | Claude Code (build and run), Kiro, the guard | A draft MR with evidence |
| QA | Maps every acceptance criterion to a test, runs the tests, reports what was not tested. | **G5**: a reviewer accepts the evidence. A failed check can be overridden only with a `haistack-override-<rule>` label from a person who is not the author. | GitLab CI `verify` component, `check_mr.py` | Test evidence in the MR |
| MR manager | Writes the decision packet: summary, AC table, risks, what was not checked, suspicious input. GitLab Duo reviews against the rulebook. | **G6**: code owners approve and merge. The author and the committers cannot approve. | GitLab Duo, approval policy, protected branch | A merged change |
| Release | Shows `cdk diff` on the MR, writes the release record, drafts the rollback plan. | **G7**: a release approver approves the manual deploy job in a protected environment. | GitLab CI `release` component, AWS CDK, GitLab OIDC roles | A deployed release and a release record |
| Learn | Writes a failure record with the human's feedback; suggests a cause and a harness change with evidence. | **G8**: the harness owners decide on the change, by MR to the harness repository. | `lab/`, `knowledge/` | A better harness |

## Gates

| Gate | Decision | Who | How GitLab enforces it |
| --- | --- | --- | --- |
| G1 | Accept an issue for AI work | Product owner | `status::approved` in `phase::intake` |
| G2 | Approve the spec | Tech lead | `status::approved` in `phase::analyze` |
| G3 | Approve the design | Architect or tech lead, not the MR author | `status::approved` in `phase::design` |
| G4 | Mark the MR ready | The developer who asked for the work | Agents may only open drafts |
| G5 | Accept the test evidence | Reviewer | CI jobs; override labels from a person who is not the author |
| G6 | Approve and merge | Code owners | Protected branch, code owner approval, approval policy |
| G7 | Approve the deployment | Release approvers | Protected environment with approval rules; manual deploy job |
| G8 | Change rules, CI or policies | Harness owners | CODEOWNERS on the harness repository; HS-003 |

For G1 to G3, the guard and the MCP proxy block agents from the label, and `check_mr.py` reads the
issue's label history in CI: an AI-assisted MR cannot merge while one of these approvals is missing
(HS-005). [board.md](board.md) explains the labels and the exact rules.

`haistack::ai-assisted` marks AI work on MRs. The plain label `haistack-suspected-injection` can sit
next to any other label.

## The design review

The design review exists because a wrong design costs an hour to fix in a document and a week to fix
in code. The AI writes the design and fills in the checklist; people question it.

| Outcome | What the reviewer does on the board |
| --- | --- |
| Approved | Sets `status::approved`, then moves the card to `phase::develop` |
| Changes needed | Comments and sets `status::in-progress` |
| Wrong problem | Moves the card back to `phase::analyze`; the spec needs a new approval too |

- **Features and spikes** always need a design review.
- **Bugs and chores** can skip it: the tech lead moves the card from `phase::analyze` straight to
  `phase::develop`. If anyone puts the card in `phase::design`, the review is needed.
- **The design changes later:** a person moves the card back to `phase::design`. The old approval no
  longer counts, so the new design gets its own review.
- **Emergency:** a reviewer who is not the MR author can add `haistack-override-HS-005` to the MR.
  The name is recorded, and the design review follows after the incident.

## Where each tool fits

- **GitLab** is the system of record: issues, MRs, approvals, pipelines, environments.
- **Kiro** is for intake, analysis and design: specs with requirements, design and tasks.
- **Claude Code** is for building and running code: it edits, runs tests and opens draft MRs.
- **GitLab Duo** reviews MRs against the rulebook after the deterministic checks.
- **AWS CDK** describes all infrastructure, including haistack's own. Changes reach AWS only
  through CloudFormation in a pipeline that a person approves.

## What "done" means

A change is done when it is merged with approvals, deployed through the pipeline with a human
approval, recorded (release record and decision export in the audit bucket), and when the issue
links all of it. A change that failed is done when its failure record is closed.
