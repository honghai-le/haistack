# Principles

These nine principles decide every design question in haistack. When a rule, a tool or a
shortcut conflicts with one of them, the principle wins.

## 1. Humans decide. AI proposes.

AI tools collect facts, write drafts, run checks and prepare a **decision packet**: what changed,
the evidence, the risks, what was not checked, and the options. A person makes every decision that
matters: accept the work (G1), approve the spec (G2), approve the design (G3), merge (G4), deploy (G5) and change
the harness (G6).

Enforced by: GitLab permissions (agents cannot approve, merge or deploy), decision labels that only
people may set, `check_mr.py`, protected branches and environments, and the guard (HS-001).

## 2. The model is not a security boundary.

A model can be tricked by text it reads. So no protection in haistack depends on the model
following its instructions. Instructions (AGENTS.md, steering, skills) make good behavior
likely; deterministic checks make bad behavior impossible or visible: hooks, the MCP proxy,
GitLab settings, CI and IAM.

## 3. One rulebook, rendered to every tool.

`rulebook/rules.json` is the only source of the rules. `tools/render.py` turns it into
`docs/RULES.md`, the repository `AGENTS.md`, the Kiro steering file and the GitLab Duo review
instructions. CI fails when a rendered file drifts. Claude Code, Kiro and GitLab Duo therefore
follow the same rules with the same ids (HS-xxx), and every log entry names the rule it applied.

## 4. Deterministic checks first.

If a script can check it, a script checks it: secrets, protected paths, quick actions, draft-only
MRs, labels, test evidence, infrastructure diffs. AI review (GitLab Duo) comes after, and it can
only comment.

## 5. Deny by default, fail closed.

Unknown tools, unknown MCP servers, unpinned MCP tools, a missing policy file, a broken hook, an
unreadable file: each of these blocks the action. A blocked action costs minutes; a wrong action
can cost the company.

## 6. Break the lethal trifecta.

An agent that can (a) read private data, (b) read untrusted text and (c) send data out can be
turned against you by prompt injection. haistack breaks the third leg: agents have no open
network access (HS-105), MCP servers are read-only by default (HS-302), and after an agent reads
suspicious text every further action needs a person's approval (HS-202, taint mode).

## 7. Everything is recorded.

Every tool decision, model call, MR decision and release is written to storage that nobody can
change, or delete before the time you choose, not even an administrator (S3 Object Lock in compliance mode).
Records hold no secrets (HS-502).

## 8. Machines may stop AI. Only people start it again.

The responder can stop all model calls on its own when it sees tampering (the kill switch).
Only a person, after an incident review, can turn it off. The same goes for the guard's local
kill switch and locked sessions.

## 9. Remove the waiting, not the people.

A person's time goes to decisions, never to moving cards, copying evidence or running a script again. If a step
repeats and needs no judgment, a machine does it. If work waits in one place, fix that place before you add
anything new. A new rule, gate or tool must remove more work than it adds.
