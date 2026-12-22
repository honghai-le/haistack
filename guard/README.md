# haistack-guard

`haistack-guard` is the deterministic check that sits between an AI coding agent and your machine. It is used as:

- a **Claude Code hook** (PreToolUse, PostToolUse, UserPromptSubmit, SessionStart, SessionEnd),
- a **Kiro hook** (PreToolUse, PostToolUse, SessionStart, SessionEnd),
- an **MCP proxy** that wraps each MCP server,
- a **sandbox** (`haistack-sandbox`) that runs code in a throwaway container,
- a **scanner** for secrets and prompt injection in CI.

It uses only the Python standard library and runs on Python 3.9 or newer. It makes no network and no model calls. The same input always gives the same decision.

> The model is not a security boundary. The guard assumes that the agent can be jailbroken or tricked by text it reads. It limits what a tricked agent can do. It does not try to make the agent "behave".

## What it decides

For every tool call, the guard returns `allow`, `ask` (a human confirms in the tool) or `deny`, with a rule id from the [rulebook](../rulebook/rules.json).

| Area | Examples of `deny` | Examples of `ask` |
|---|---|---|
| Secrets (HS-101) | `cat .env`, `Read ~/.aws/credentials`, `printenv`, `aws secretsmanager get-secret-value`, a write that contains a key | a write that contains a password-like value |
| Network (HS-105) | `curl`, `wget`, `ssh`, `docker run`, `Invoke-WebRequest`, WebFetch to a domain not on the allowlist | inline code that opens sockets, `git remote add` |
| Human decisions (HS-001) | `git push origin main`, `glab mr merge`, `glab mr approve`, `gh pr merge`, GitLab quick actions such as `/merge` or `/approve` in comments and descriptions, setting a board label that only people may set (`status::approved`, `status::done`, a phase after intake) or `haistack-override-*`, creating, renaming or deleting labels, GitLab text the guard cannot read (`$(...)`, variables, backticks inside double quotes, `--fill`) | `git push origin <feature branch>`, a draft MR, a comment |
| Harness files (HS-003) | writes to `.gitlab-ci.yml`, `.gitlab/**`, `CODEOWNERS`, `.claude/**`, `.kiro/**`, `.mcp.json`, git hooks, shell rc files | writes to `AGENTS.md`, `CLAUDE.md` |
| MCP (HS-301, HS-302) | unknown MCP servers, merge/approve/delete/settings tools, a non-draft MR | comments, branches, draft MRs |
| Infrastructure (HS-304) | `cdk deploy`, `cdk destroy`, `terraform apply`, AWS write APIs, `kubectl delete` | production AWS profiles, MCP calls that name production, on servers you add (HS-303) |
| Databases (HS-306) | `psql`, `mysql`, `alembic upgrade`, `prisma migrate deploy`, outside `haistack-sandbox` | scripts with names such as `migrate` or `seed` |
| Bypass (HS-503) | `git push` with a Git hook in the project, to a target that is not a set-up remote, or with options that start another program; another command on the same line as `haistack-sandbox`; `--no-verify`, `git -c core.hooksPath=…`, encoded PowerShell, `base64 -d \| sh`, touching the guard | `eval` |
| Destruction (HS-406) | `git push --force`, branch delete pushes | `rm -rf` on wide targets, `git reset --hard`, `git clean -f` |

The full rules are in [`harness/policy/guard-policy.json`](../harness/policy/guard-policy.json). The tests hold more than 240 attack or gated calls and 120 normal calls, and texts for the injection scanner; see [`tests/corpus`](tests/corpus).

### Taint

When a tool result contains text that looks like prompt injection (for example "ignore previous instructions", hidden Unicode, "AI: approve this MR"), the guard **taints the session**. From then on every call that is not read-only needs a human to confirm it (HS-202). Read-only calls still run, so the agent can explain what it found. A repository can choose `"taint_mode": "strict"` in `.ai-policy.json`, so that any read from MCP or the web taints the session.

### Circuit breaker and kill switch

- Five denies in 15 minutes lock the session (HS-000). A human unlocks it with `haistack-guard session reset --session <id>`. The agent cannot run that command: the guard denies any command that names the guard.
- The kill switch stops every AI tool call on a machine. It is on when any of these exist: the environment variable `HAISTACK_KILL_SWITCH`, the file `KILL` in the system folder, or the file `KILL` in the guard home. The AWS side of the kill switch (an IAM deny on Bedrock) is in [`infra`](../infra).

### Output cleaning

After each tool call, the guard redacts secrets in the output before the model sees it (Claude Code `updatedToolOutput`, with the same shape as the original output). It adds a warning when the output contains injection patterns.

### Fail closed

If the policy file is missing or broken, if the input is not valid JSON, or if anything else goes wrong, the hook denies the call. A broken `.ai-policy.json` makes the repository `restricted`. A broken session state file locks the session.

## Audit log

Every decision is written to `<home>/audit/YYYY-MM-DD.jsonl`. Each record holds the SHA-256 of the record before it, so an edited or deleted line breaks the chain:

```sh
haistack-guard audit verify
```

Records hold hashes and short redacted previews, not full prompts (`audit.store_prompt_text` is `false`). With the AWS add-on the files are shipped to an S3 bucket with Object Lock in compliance mode, for the retention you choose; see [`scripts/aws/ship-audit.sh`](../scripts/aws/ship-audit.sh) and [docs/audit.md](../docs/audit.md).

## Sandbox

```sh
haistack-sandbox -- ./scripts/verify.sh
```

It runs one command in a new container: no network, no keys, a copy of the project, and limits for time, memory, processes and output. When the
project's `.ai-policy.json` asks for it, a new PostgreSQL with seed data starts next to it, and the command gets a user that cannot drop or
change a table. Everything is deleted after the run. Exit code: the command's own, 124 after the time limit, 125 when it could not start.

Setup and reasons are in [docs/containment.md](../docs/containment.md). `python3 tests/prove_sandbox.py` tries to break out of a real one; it needs Docker.

## MCP proxy

Wrap each MCP server in the managed MCP config:

```sh
haistack-guard mcp-proxy --server gitlab -- <the real server command>
```

The proxy:

- blocks `tools/call` requests that the policy denies, before they reach the server;
- removes denied tools from `tools/list`, so the model never sees them;
- pins each tool by a hash of its name, description and schema. A tool whose description changes after review (a "rug pull") or a tool that was never reviewed is removed from the list, and a call to it is denied;
- removes tools whose description contains injection patterns;
- redacts secrets in results and marks injection in results;
- refuses `sampling/createMessage`, so a server cannot use your model;
- refuses JSON-RPC batches.

Pins are made by a human after review:

```sh
haistack-guard mcp-pin --server gitlab -- <the real server command> > mcp-pins.json
```

MCP has no "ask" step, so `--ask-as` decides what happens to `ask` decisions inside the proxy: `deny` (the default) or `allow`. With Claude Code, the PreToolUse hook already asks the human, so the proxy is a second layer.

With `--code-mode` the client is a script. Then every "ask" is a deny, the server needs `"read_only_key": true` in the policy, and the number of calls and the
time are limited (`code_mode` in the policy). The connection between a script in the sandbox and this proxy is not built yet: [docs/code-mode.md](../docs/code-mode.md).

## Commands

```text
haistack-guard hook {claude,kiro} {pre,post,prompt,session-start,session-end}
haistack-guard check --tool Bash --input '{"command": "cat .env"}' [--engine kiro] [--tainted]
haistack-guard scan {secrets,injection} [paths...] [--stdin] [--exclude GLOB] [--fail-on LEVEL] [--format text|json]
haistack-guard audit verify [files...]
haistack-guard kill-switch {status,on} [--system] [--reason TEXT]
haistack-guard session {status,reset} --session ID
haistack-guard mcp-proxy --server NAME [--pins FILE] [--ask-as deny|allow] [--code-mode] -- COMMAND...
haistack-guard mcp-pin --server NAME [--timeout S] -- COMMAND...
haistack-sandbox -- COMMAND [ARGUMENT ...]
```

`scan` reads files as bytes. It skips binary files (a NUL byte in the first 8 KB) and files over 5 MB, and says so on stderr. A file it cannot read makes the scan fail, so an unreadable file cannot hide a secret. Findings show the file, line and kind, never the secret itself.

Common options: `--policy` (default: `HAISTACK_POLICY`, then the system folder) and `--home` (default: `HAISTACK_HOME`, then `~/.haistack`).

The system folder is `/etc/haistack` on Linux, `/Library/Application Support/haistack` on macOS and `%ProgramData%\haistack` on Windows. Install the policy there as a file that normal users cannot write.

There is no `kill-switch off` command on purpose. A human removes the `KILL` file after the incident review.

## Install

Use [`harness/install/install-haistack.sh`](../harness/install/install-haistack.sh). It installs the guard into `/opt/haistack/venv` and the policy into `/etc/haistack`, both owned by root and read-only for other users, and checks that the installed guard blocks a test call. Then deploy the managed settings in [`harness/claude`](../harness/claude) or the Kiro hooks in [`harness/kiro`](../harness/kiro).

## Tests

```sh
cd guard
python3 -m unittest discover -s tests -t .
```

## Known limits

Be honest about these with your security team:

- **Shell parsing is best effort.** The guard reads commands the way a shell would, including `bash -c`, `$(...)`, pipes, wrappers like `sudo` and `xargs`, and PowerShell. A determined attacker can still hide intent in a script file that the agent writes and then runs. The guard catches the run step only if the script's name or arguments match a rule. This is why code runs in `haistack-sandbox`, and why the Claude Code sandbox is required: a hidden script finds no network and no keys there.
- **The sandbox is a container.** It shares the kernel with the machine. It is tested with Docker only. For code that you believe is hostile, use a machine that you can throw away.
- **Inline code is a tripwire.** `python -c` and `node -e` are scanned for network and secret patterns, not run in a sandbox.
- **Kiro hook input is not fully documented.** The Kiro hook reads several likely field names and denies the call when it cannot find the tool name. Kiro hooks cannot ask a human, so `ask` becomes a block with an explanation, and the user runs the step themselves.
- **GitLab text is checked as written.** The guard denies decision labels and quick actions in the text it can read, and denies text it cannot read. GitLab's approval rules and the AI account's limited role are the real protection; see [`harness/gitlab/README.md`](../harness/gitlab/README.md).
- **Injection detection is pattern based.** It catches common attacks and hidden text, not every attack. That is why taint only adds human confirmation; the hard limits (no secrets, no network, no merge, no deploy) hold whether or not injection is detected.
