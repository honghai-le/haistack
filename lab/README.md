# haistack lab

The improvement loop: failure records with human feedback, a report, and decisions by the
harness owners. See `docs/improvement-loop.md` for the why.

| Path | What |
| --- | --- |
| `schema/failure-record.schema.json` | The record format |
| `records/<yyyy>/<yyyy-mm-dd>-<short-name>.json` | One file per failure, added by MR |
| `examples/` | A complete, valid example |
| `templates/lesson.md` | A knowledge page for a decided lesson |
| `classify_failures.py` | `--check` (CI gate) and `--report` |

```bash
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
