# Failure records

One JSON file per failure: `lab/records/<yyyy>/<yyyy-mm-dd>-<short-name>.json`.
The format is `lab/schema/failure-record.schema.json`; see `lab/examples/` for a full example.

Records arrive by merge request only, and `python3 lab/classify_failures.py --check` runs in CI.
Write GitLab usernames, never e-mail addresses. Never paste secrets, personal data or production records:
link to the issue, MR or incident instead.
