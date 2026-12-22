---
inclusion: manual
---

<!-- Generated from plugins/haistack/skills/develop/SKILL.md by tools/render.py. Do not edit by hand. -->

Use this steering with `#haistack-develop` in Kiro chat. haistack stage 4. Implement an approved design test-first on an ai/ branch, run verify, push and open a draft MR with a decision packet, then stop for a human to mark it ready (gate G4).

# Develop (stage 4, gate G4)

Goal: a draft merge request that does exactly what the approved spec and design say, with tests that prove it.

## Before you start

- The issue is in `phase::develop`, and people approved the spec and the design (or skipped the design review for a small bug or chore). If not, stop (HS-005).
- Work in the repository the spec names. Read `AGENTS.md` for commands and conventions.

## Steps

1. **Branch.** `git switch -c ai/<issue>-<short-name>` from the default branch.
2. **Tests first (HS-402).** For each acceptance criterion, write the test, run it and see it fail for the right reason.
3. **Implement** task by task. Follow the patterns already in the code (HS-401). Do not touch harness files (HS-003). If the code has to differ from the approved design, stop and tell the user: the card goes back to `phase::design` (HS-005). If you need a new dependency, stop and explain why first (HS-305).
4. **Commit** after each task. Conventional commit message, and the trailer at the end:

   ```text
   feat(login): limit failed attempts per account

   AI-Assisted: claude-code
   ```

5. **Verify (HS-403).** Run `./scripts/verify.sh`. Fix the cause of failures. Never skip, delete or weaken a test or a check to get green (HS-404). If you cannot fix it, stop and report the real result.
6. **Push** the branch (the guard asks the user). Never push to a protected branch.
7. **Open a draft MR** with the label `haistack::ai-assisted` and the template `.gitlab/merge_request_templates/haistack-ai.md`: link the issue (`Closes #<issue>`), map each AC to its test, list what you did not check, and add the decision packet ("Mark this MR ready for review?"). For example:

   ```sh
   glab mr create --draft --label haistack::ai-assisted --title "feat(login): limit failed attempts" --description "<the full description text>"
   ```

   Put the description text in the command itself, not `$(cat file)` or `--fill`: the guard checks the text and blocks what it cannot see. Never start a line in the description with `/` (GitLab quick action), and never set `status::approved`, a later phase, or an override label (`haistack-override-*`).

## Stop here

A human reads the draft, then marks it ready. You never mark an MR ready, approve, merge or rebase someone else's branch. If CI fails after you stop, the human can start `develop` again with the failure.
