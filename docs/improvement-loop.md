# Improvement loop: learning from failures

Every failed AI change is a free lesson, if someone writes it down and someone decides what to
change. slop2ship makes both steps cheap and keeps people in charge of the second.

```mermaid
flowchart LR
  F[Failure<br/>rejected MR, failed pilot,<br/>rollback, incident,<br/>false positive] --> R[Failure record<br/>human feedback,<br/>cause, proposal]
  R --> P[Lab report<br/>repeats, open decisions,<br/>changes that did not work]
  P --> D{Harness owners<br/>decide - G6}
  D -->|accept| C[Change by MR<br/>rule, skill, policy,<br/>guard test, knowledge]
  D -->|reject| X[Closed with reason]
  C --> M[Measure<br/>did the cause come back?]
  M --> P
```

This page is about work that **failed**. For work that is only slow, see [bottleneck.md](bottleneck.md).

## 1. Capture

When a person reports a failure, they (or the `learn` skill, with them) write a failure record:
`lab/records/<yyyy>/<yyyy-mm-dd>-<short-name>.json`. The format is
`lab/schema/failure-record.schema.json`. The most important field is `human_feedback`: the
person's judgment, in their words. It is the ground truth.

Failures worth a record:

- an AI MR rejected or reverted, a pilot pipeline that failed, a release rolled back;
- an incident linked to an AI change;
- a review that missed a problem;
- a guard false positive (good work blocked) or a guard miss (bad work allowed);
- an injection attempt.

## 2. Classify

The AI suggests a cause category; a person confirms it (`category_confirmed_by`):

| Category | Means | Usual fix |
| --- | --- | --- |
| `spec-gap` | The spec did not say what was needed | Analyze skill, spec template |
| `design-gap` | The design was wrong or missed a case, and the review did not catch it | Design skill, design template and review checklist |
| `context-missing` | The agent did not know something the team knows | Knowledge page, AGENTS.md |
| `test-gap` | Tests did not catch it | QA skill, verify.sh, coverage |
| `rule-missing` | No rule covered it | New rule in the rulebook |
| `rule-too-strict` | A rule blocked good work | Narrower rule or policy entry |
| `tool-misuse` | The agent used a tool wrongly | Guard policy, skill text |
| `injection` | Untrusted text steered the agent | Guard corpus test, policy, MCP pin |
| `model-error` | The model was simply wrong | Usually "no change"; watch for repeats |
| `human-process` | A person skipped a step or approved too fast | Process, decision packet |

## 3. Report

```bash
python3 lab/classify_failures.py --report --days 90 --min-count 3
```

The report shows failures by category, stage, tool and rule; records waiting for a decision;
**repeated causes** with no accepted change; and **changes that did not work**, where the same
category and rule came back after the change was done. It computes; it does not decide.

## 4. Decide and change

The harness owners review the report every two weeks (more often in a pilot). For each proposal
they accept, reject, or ask for more evidence, and record it in `decision`. An accepted change goes
through a normal MR to the harness repository, with a test where possible:

- a guard false positive or miss becomes a case in `guard/tests/corpus/`;
- a rule change goes into `rulebook/rules.json` and is rendered to every tool;
- a lesson becomes a knowledge page from `lab/templates/lesson.md`.

## 5. Measure

Each proposal has a `success_measure`, for example "no new spec-gap record for HS-302 in 90
days". The report's "changes that did not work" section checks this automatically.

## Why not let the AI improve the harness by itself?

Systems such as Google's Harness² show that an agent harness can improve itself by proposing
changes and testing them against benchmarks. slop2ship borrows the loop (records, proposals,
measurement) but not the autonomy: a harness that changes its own rules is exactly what an
attacker wants. Here the AI may propose, with evidence; people decide (HS-003, G6).
