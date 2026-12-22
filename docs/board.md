# The GitLab board

haistack uses the scoped labels of your GitLab board. Three keys, one value each at a time:

| Key | Question it answers | Values |
| --- | --- | --- |
| `phase::` | Which stage is the card in? | `phase::intake`, `phase::analyze`, `phase::design`, `phase::develop`, `phase::qa`, `phase::review`, `phase::release` |
| `status::` | How far is it in this stage? | `status::todo`, `status::in-progress`, `status::in-review`, `status::approved`, `status::blocked`, `status::done` |
| `type::` | What kind of work is it? | `type::feature`, `type::bug`, `type::chore`, `type::spike` |

The names live in [`rulebook/labels.json`](../rulebook/labels.json). They are defaults. To use the names your
board has, see [Use your own names](#use-your-own-names).

A good board has one list per `phase::` label. Filter it by `type::`, or by `status::in-review` to see
everything that waits for a person.

## A card from start to finish

| Phase | Gate | The AI may set | A person decides |
| --- | --- | --- | --- |
| `phase::intake` | G1 | `status::in-progress`, `status::in-review` | Product owner: `status::approved` |
| `phase::analyze` | G2 | the same | Tech lead: `status::approved` |
| `phase::design` | G3 | the same | Architect or tech lead: `status::approved` |
| `phase::develop` | G4 | the same | Requesting developer marks the draft MR ready |
| `phase::qa` | G5 | the same | Reviewer accepts the test evidence in the MR |
| `phase::review` | G6 | the same | Code owners approve and merge |
| `phase::release` | G7 | the same | Release approvers approve the deployment, then `status::done` |

From `phase::develop` on, GitLab has stronger controls than a label (draft MRs, approvals, protected
environments). There the labels only show progress.

`status::in-review` means "ready, a person must decide". It is the most the AI can do, and only after
the user confirms. In Kiro the guard cannot ask, so the user sets it.

## When does an approval count?

CI (`check_mr.py`) reads the label history of the linked issue, not only the labels it has now. The
history shows who set each label and when, so an approval still counts after the card moves on. It
counts only when:

1. **a person set it.** Labels from the accounts in `ai_accounts` never count;
2. **the card was in that phase.** Dragging a card changes only `phase::`. If `status::approved` is
   still there from the phase before, it does not approve the new phase;
3. **nobody took it back** while the card was still in that phase;
4. **the card did not go back.** Moving a card back cancels the approval of that phase and of every
   later phase;
5. **for the design, the person is not the MR author.**

So move a card like this: set `status::approved`, then drag it to the next list, then set
`status::todo` there. Do not set `status::todo` before you move the card: haistack reads that as
"approval taken back". CI says so and names the person.

The type counts too, because it decides whether a design review is needed: a person must have set it,
or accepted the issue after it was set. An AI account cannot turn a feature into a bug to skip the
review.

## Who may set what

`set_by` in `labels.json` says it. The guard blocks AI tools from every label with `"set_by": "person"`:
`status::approved`, `status::done` and every phase after intake. It also blocks them from creating,
renaming and deleting labels.

**Keep the board labels in a group, not in each project.** GitLab shows old label events under the
label's current name, so renaming a label changes the record of who approved what. Every Developer of a
project can rename its labels; only members of the group can rename group labels. Make the AI accounts
members of projects only. `harden-project.sh` reports labels that are in the wrong place, and
`--label-group` creates missing ones in the group.

GitLab cannot limit a label to a role. Anyone who may edit the issue can set `status::approved`. haistack
makes sure that it is a person and keeps the name; the team checks that it is the right person.

## Use your own names

Do this once, before the rollout, in your copy of haistack:

```bash
python3 tools/rename_labels.py --dry-run "<name here>=<name on your board>"
python3 tools/rename_labels.py "<name here>=<name on your board>" "<name here>=<name on your board>"
```

The tool changes the names in every file (policy, checks, skills, templates, docs, tests) and renders the
generated files. All labels of one kind must keep the same key, so rename all of them in one command if
your key is not `phase::`, `status::` or `type::`. Spaces and capital letters are fine.

To add or remove a value, edit `labels.json` and run `python3 tools/render.py`:

- `phases` must be in the order of your board, because "earlier" and "later" depend on it;
- `design_review` on a type is `required` or `optional`;
- `gates` lists the approvals CI asks for. Each one is `status::approved` in one phase.

`render.py --check` runs in CI. It fails when a file uses a board label that `labels.json` does not define.

## Without GitLab Premium

Scoped labels need Premium. On the Free tier `phase::design` is an ordinary label: GitLab does not remove
the old `phase::` label for you. The checks still work, because they read the history, but people must
remove the old label by hand.
