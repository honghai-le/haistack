# The GitLab board

slop2ship uses the scoped labels of your GitLab board. Three keys, one value each at a time:

| Key | Question it answers | Values |
| --- | --- | --- |
| `phase::` | Which stage is the card in? | `phase::intake`, `phase::analyze`, `phase::design`, `phase::develop`, `phase::qa`, `phase::review`, `phase::release` |
| `status::` | How far is it in this stage? | `status::todo`, `status::in-progress`, `status::in-review`, `status::approved`, `status::blocked`, `status::done` |
| `type::` | What kind of work is it? | `type::feature`, `type::bug`, `type::chore`, `type::spike` |

Two small issues can stand next to a card: `task::test-cases` and `task::acceptance-checks`. They have a `status::` but no `phase::`, and
their title names the card: `Test cases for #5`. [lifecycle.md](lifecycle.md#a-graph-not-a-chain) says when they can start.

The names live in [`rulebook/labels.json`](../rulebook/labels.json). They are defaults. To use the names your
board has, see [Use your own names](#use-your-own-names).

A good board has one list per `phase::` label. Filter it by `type::`, or by `status::in-review` to see
everything that waits for a person.

## A card from start to finish

| Phase | Gate | A person decides | What moves the card on |
| --- | --- | --- | --- |
| `phase::intake` | G1 | Product owner: `status::approved` | The approval |
| `phase::analyze` | G2 | Tech lead: `status::approved` | The approval |
| `phase::design` | G3 | Architect or tech lead: `status::approved` | The approval |
| `phase::develop` | | No approval. The developer who asked marks the draft MR ready | The MR is no longer a draft |
| `phase::qa` | | No approval. CI checks the MR | The pipeline passed |
| `phase::review` | G4 | Code owners approve and merge | The merge |
| `phase::release` | G5 | Release approvers approve the deployment | A person sets `status::done` |

Bugs and chores take the **short path**: from `phase::intake` straight to `phase::develop`
([lifecycle.md](lifecycle.md#two-paths-so-that-small-work-stays-small)).

From `phase::develop` on, GitLab has stronger controls than a label (draft MRs, approvals, protected
environments). There the labels only show progress.

An MR with `Closes #5` closes the issue when it merges, so the card leaves the open lists before the release. If you
want to see cards in `phase::release`, write `Related to #5` in the MR instead, and close the issue after the deployment.

The AI may set `status::in-progress` and `status::in-review`. The second one means "ready, a person must decide".
It is the most the AI can do, and only after the user confirms. In Kiro the guard cannot ask, so the user sets it.

## Let the cards move themselves

Add the `flow` CI component to a schedule in your audit project
([`flow.yml`](../harness/gitlab/ci-components/templates/flow.yml)). Without it everything works too, but people drag the cards.

- **`SLOP2SHIP_FLOW=move`**, every 15 minutes for example. A person sets `status::approved`; the job moves the card to the
  next phase and sets `status::todo` there. Later the card follows its MR. It moves cards forward only.
  When the spec of a card got a new approval, or the card went back, its test cases and acceptance checks go back to `status::todo`.
- **`SLOP2SHIP_FLOW=report`**, once a week. It lists what waits for a person, what can start now next to the main work, the phase where work waits longest (your
  bottleneck), the time from accepted to closed, and the share of merged MRs that were reverts.

The job cannot approve anything. Its account must be one of the `ai_accounts` or it refuses to run, so its labels never
count as a decision, and CI reads the label history again before a merge. Its token (`SLOP2SHIP_FLOW_TOKEN`) needs the
Reporter role; use the scope `read_api` for the report, and `api` only if it moves cards. Keep the token in the audit
project as a protected variable, where no AI tool works.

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

If you move cards by hand: set `status::approved`, then drag the card to the next list, then set
`status::todo` there. Do not set `status::todo` before you move the card: slop2ship reads that as
"approval taken back". CI says so and names the person.

The type counts too, because it decides the path: a person must have set it, or accepted the issue after it
was set. An AI account cannot turn a feature into a bug to skip the spec and the design.

## Who may set what

`set_by` in `labels.json` says it. The guard blocks AI tools from every label with `"set_by": "person"`:
`status::approved`, `status::done` and every phase after intake. It also blocks them from creating,
renaming and deleting labels.

**Keep the board labels in a group, not in each project.** GitLab shows old label events under the
label's current name, so renaming a label changes the record of who approved what. Every Developer of a
project can rename its labels; only members of the group can rename group labels. Make the AI accounts
members of projects only. `harden-project.sh` reports labels that are in the wrong place, and
`--label-group` creates missing ones in the group.

GitLab cannot limit a label to a role. Anyone who may edit the issue can set `status::approved`. slop2ship
makes sure that it is a person and keeps the name; the team checks that it is the right person.

## Use your own names

Do this once, before the rollout, in your copy of slop2ship:

```bash
python3 tools/rename_labels.py --dry-run "<name here>=<name on your board>"
python3 tools/rename_labels.py "<name here>=<name on your board>" "<name here>=<name on your board>"
```

The tool changes the names in every file (policy, checks, skills, templates, docs, tests) and renders the
generated files. All labels of one kind must keep the same key, so rename all of them in one command if
your key is not `phase::`, `status::` or `type::`. Spaces and capital letters are fine.

To add or remove a value, edit `labels.json` and run `python3 tools/render.py`:

- `phases` must be in the order of your board, because "earlier" and "later" depend on it;
- `path` on a type is `full` or `short`;
- `gates` lists the approvals CI asks for. Each one is `status::approved` in one phase. `full_path_only` means that types
  on the short path do not need it, and `second_person` that the MR author cannot give it;
- `tasks` lists the work that runs next to the card. `needs` is the approval it waits for, `before` the phase that uses it, `title`
  the start of its title, and `not_for` the types that do not need it. With a `rule`, CI warns when it is missing or old. Delete a
  task that you do not want;
- `moves` says where the `flow` job puts a card, and `waiting_status` which status means "a person must decide". Delete a
  move that you do not want.

`render.py --check` runs in CI. It fails when a file uses a board label that `labels.json` does not define.

## Without GitLab Premium

Scoped labels need Premium. On the Free tier `phase::design` is an ordinary label: GitLab does not remove
the old `phase::` label for you. The checks still work, because they read the history, but people must
remove the old label by hand.
