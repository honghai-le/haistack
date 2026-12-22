# ADR 0008: Fewer gates, two paths, and cards that move themselves

- Status: accepted
- Date: 2026-12-22

## Context

slop2ship had eight gates, and most of them were the same for a typo and for a new payment service. AI makes the coding
faster, so the work then waits at the gates. People also did work that needs no judgment: move the card, reset its
status, collect test evidence, ask who has to do what.

Anthropic's articles on an AI-native SDLC say the same: the bottleneck moves to review and release, so review by risk and
strengthen the checks before you reduce approvals ([sources](../lifecycle.md#how-this-compares-with-anthropics-ai-native-sdlc)).

## Decision

1. **Five decisions for a change, one for the harness:** accept (G1), spec (G2), design (G3), merge (G4), release (G5), and
   harness change (G6). Two old gates are gone:
   - *"MR ready"* was a handover, not a decision. The developer who asked still marks the draft ready.
   - *"QA sign-off"* asked a person to confirm what CI had already checked. The code owners now see the evidence and
     decide once, at the merge.
2. **Two paths.** Types with `"path": "short"` (bugs and chores) skip G2 and G3. The short path ends when a person moves
   the card to one of these phases, or when the change touches a file under `critical_paths` in the repository's `.ai-policy.json`.
   CI reads that list from the target branch.
3. **A bot moves the cards** (`flow.py move`) after a person approved, and later with the state of the merge request. It
   cannot approve, and it refuses to run if its own labels could count as a decision.
4. **A report shows the bottleneck** (`flow.py report`), with one number for speed and one for quality.

## Alternatives

- **Let AI judge the risk of each change.** A hidden instruction in an issue could then lower the risk. A type that a
  person set and a list of files are simple, and an attacker cannot argue with them.
- **Merge small changes without a person.** Anthropic describes this for low-risk work with strong checks. We do not: here a
  person decides about every merge and every deployment.
- **Move cards with GitLab's own automation.** It depends on the tier and the version, and it cannot check who approved.

## Consequences

- A small bug needs three decisions instead of six, and a feature five instead of seven.
- The code owners carry more: tests, findings and code in one review. The QA report has to be good, or they ask for more.
- `critical_paths` is as good as the team keeps it. The harness owners review it like a rule (CODEOWNERS).
- The mover needs a token that can edit issues. It stays in the audit project as a protected variable, where no AI
  tool works.
