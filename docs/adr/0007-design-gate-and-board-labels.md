# ADR 0007: A design gate, and approvals on the team's own board labels

- Status: accepted. [ADR 0008](0008-fewer-gates-two-paths.md) changed the gate numbers and point 5.
- Date: 2026-12-22

## Context

The first version had one gate between the request and the code: a tech lead approved a spec that held
both the requirements and the design. Reviewers had to check "is this the right problem?" and "is this
the right solution?" at once, and design mistakes showed up in the merge request.

It also used its own labels (one for "accepted", one for "spec approved"). Teams already run a GitLab
board with `phase::`, `status::` and `type::` labels, so people had to keep two systems in step.

## Decision

1. **A design stage** between analyze and develop, with a human design review (gate G3). The later
   gates move up by one; the harness gate is now G8.
2. **The board labels are the decision record.** A person approves a phase by setting
   `status::approved` while the card is in it. The labels that slop2ship had for this are gone.
3. **CI replays the label history** (`harness/gitlab/scripts/board.py`). Scoped labels replace each other,
   so the current labels do not show earlier approvals; the events do, with names.
4. **One file for the names**, `rulebook/labels.json`. The guard policy is generated from it.
5. **Bugs and chores may skip the design review**, unless a person moves the card to `phase::design`.

## Alternatives

- **One approval label per gate** (for example one for the spec and one for the design). Easy to check,
  but it is a second system next to the board, and old approvals stay on the card after the design
  changes.
- **The design as its own merge request.** Real approvals and line comments, but two MRs for every
  feature. A team that wants it can still keep `design.md` on a branch and review it there.
- **Read only the current labels.** Simple, but it breaks as soon as the card moves on, and a status left
  over from the phase before would count as an approval.

## Consequences

- One action on the board is one decision, and the decision export keeps every board move.
- The order of clicks matters: move the phase first, or both in one edit. CI explains a wrong order.
- Whoever can rename a label can change the history. Board labels belong in a group where AI accounts
  have no role, and the guard blocks label changes.
- When the AI account opens the merge request, CI cannot know which person asked for the work, so
  "not the author" is checked only against the account that opened it.
