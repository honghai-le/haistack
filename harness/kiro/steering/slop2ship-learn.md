---
inclusion: manual
---

<!-- Generated from plugins/slop2ship/skills/learn/SKILL.md by tools/render.py. Do not edit by hand. -->

Use this steering with `#slop2ship-learn` in Kiro chat. slop2ship improvement loop. When a human reports that AI-assisted work failed (rejected MR, failed pipeline, revert, incident), write a failure record with their feedback and propose a harness change with evidence, for the harness owners to decide (gate G6).

# Learn from failure (gate G6)

Goal: every AI failure makes the harness better, and humans decide every change to the harness.

## When to use

A human tells you that AI-assisted work failed: an MR was rejected or reverted, a pipeline failed in a pilot, a release was rolled back, an incident was linked to an AI change, or a guard rule blocked good work (a false positive).

## Steps

1. **Collect the facts** with links: issue, MR, pipeline, review comments, incident. Do not copy secrets, personal data or production records (HS-104, HS-502).
2. **Write down the human's feedback in their words.** Ask them if it is missing. Their judgment is the ground truth.
3. **Suggest a cause category** from `lab/schema/failure-record.schema.json` (for example `spec-gap`, `design-gap`, `context-missing`, `test-gap`, `rule-missing`, `rule-too-strict`, `tool-misuse`, `injection`, `model-error`) and explain why. The human confirms or changes it.
4. **Propose a change** only with evidence: a rule, a steering or skill text, a guard policy entry, a test in the guard corpus, a knowledge page, or "no change". Say how you would know that the change worked.
5. **Create the record** as a JSON file in `lab/records/<yyyy>/<yyyy-mm-dd>-<short-name>.json` in the harness repository, on a branch, with a draft MR, after the user confirms. Run `python3 lab/classify_failures.py --check` before you push.

## Stop here

The harness owners review the MR. They decide whether the proposed change happens. Changes to rules, the guard policy or skills go through a normal reviewed MR in the harness repository (HS-003). You never change the harness in the same session in which it blocked you.
