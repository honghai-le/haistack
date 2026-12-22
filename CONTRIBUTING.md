# Contributing

Thank you for helping. slop2ship protects code and data, so changes get careful review.

## Before you start

- Open an issue for anything larger than a small fix, so we can agree on the approach.
- Security bypasses go to [SECURITY.md](SECURITY.md), not to issues.

## Rules for changes

- **Rules live in `rulebook/rules.json` only.** Run `python3 tools/render.py` after a change and
  commit the rendered files. CI fails when they drift.
- **Board label names live in `rulebook/labels.json` only.** Use full names from that file in docs,
  skills and tests, so `tools/rename_labels.py` can find them.
- **Every block needs a test.** A new guard rule needs attack cases and benign cases in
  `guard/tests/corpus/`. A bug fix needs the input that showed the bug.
- **No new runtime dependencies in the guard.** It runs on Python 3.9+ with the standard library,
  so it can be installed offline.
- **Fail closed.** If something cannot be checked, deny and say why.
- **No real data.** No real secrets, hostnames, e-mail addresses, customer or company names in code,
  tests or docs. Build test secrets from parts at runtime.
- **Plain English** in docs and messages: short sentences, simple words. Many readers are not native
  speakers.

## Commits and pull requests

- Commit messages use the conventional format: `type(scope): subject`, for example
  `fix(guard): deny git push with a refspec to a protected branch`.
- One topic per pull request. Fill in what changed, why, and how you tested it.
- Run the test commands in the [README](README.md#tests) before you push.

## Using AI to contribute

You may. Mark AI-assisted commits with the trailer `AI-Assisted: <tool>`. You are responsible for
every line, and you must have read it.
