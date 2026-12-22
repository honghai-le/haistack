# slop2ship lab

Two tools that show what to improve. People decide.

- **What is slow?** `find_bottleneck.py` finds the step where work waits, and shows causes to check and what helps. See `docs/bottleneck.md`.
- **What fails?** Failure records with human feedback, a report, and decisions by the harness owners. See `docs/improvement-loop.md`.

| Path | What |
| --- | --- |
| `find_bottleneck.py` | Reads a table with dates and names the bottleneck |
| `bottlenecks.json` | Causes, checks and fixes for each stage. Add your own by MR |
| `examples/work-items.csv` | An example table with made-up data |
| `schema/failure-record.schema.json` | The record format |
| `records/<yyyy>/<yyyy-mm-dd>-<short-name>.json` | One file per failure, added by MR |
| `examples/2026/` | A complete, valid failure record |
| `templates/lesson.md` | A knowledge page for a decided lesson |
| `classify_failures.py` | `--check` (CI gate) and `--report` |

```bash
python3 lab/find_bottleneck.py lab/examples/work-items.csv --map "code review=review"
python3 lab/classify_failures.py --check
python3 lab/classify_failures.py --report --days 90 --min-count 3
python3 -m unittest discover -s lab/tests
```

## Rules `--check` enforces beyond the schema

- The file name matches the id, the id starts with the date, and the file is in its year folder.
- Rule ids exist in `rulebook/rules.json`.
- A `confirmed` or `closed` record names the person who confirmed the cause (`category_confirmed_by`).
- A proposal other than `none` has `evidence`.
- `accepted`, `rejected` and `done` decisions name who decided and when; `done` links the MR.
- A `closed` record has a final decision; a `draft` record cannot be accepted.
- No secrets and no e-mail addresses anywhere in the record.

## Record lifecycle

1. `draft`: the AI (the `learn` skill) or a person wrote it.
2. `confirmed`: a person checked the facts and the cause.
3. `closed`: the harness owners decided (`rejected`, or `done` with the MR).
