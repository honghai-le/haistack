# Install haistack

`install-haistack.sh` installs the guard, the rulebook, the CI scripts and the guard policy on a Linux or macOS machine. Use it for:

- **CI shell runners** (tags `haistack` and `haistack-deploy`), where the CI components expect `/opt/haistack`;
- **developer workstations**, with `--claude` to also install the Claude Code managed settings.

```sh
# Build the wheel once in CI from a tagged release, then install it without network access:
python3 -m pip wheel ./guard --no-deps -w dist
sudo harness/install/install-haistack.sh --wheel dist/haistack_guard-0.1.0-py3-none-any.whl --claude
```

| Path | Contents | Owner |
|---|---|---|
| `/opt/haistack/venv` | Python virtual environment with `haistack-guard` | root, read-only for others |
| `/opt/haistack/share` | `rulebook/` and `harness/` (CI scripts, Kiro files, policies) | root, read-only for others |
| `/etc/haistack/guard-policy.json` | The guard policy | root, read-only for others |
| `/etc/haistack/mcp-pins.json` | Reviewed MCP tool pins. Not created by the installer: until an admin pins the tools, the MCP proxy hides them all. | root |
| `/etc/claude-code/` (Linux) or `/Library/Application Support/ClaudeCode/` (macOS) | `managed-settings.json`, `managed-mcp.json` (with `--claude`) | root |

The script ends by asking the installed guard to check a call that reads `.env`, and fails if the guard does not block it.

## Windows workstations

Use WSL2 for repositories that are `internal` or `confidential`: the Claude Code sandbox does not run on native Windows. Inside WSL, install as on Linux. For native Windows, install the guard with `py -m pip install --no-index haistack_guard-0.1.0-py3-none-any.whl` into a folder under `C:\Program Files\haistack` that only administrators can write, and change the paths in the managed files (see [`harness/claude/README.md`](../claude/README.md)).

## Shell runner rules

- Register separate runners for MR pipelines (`haistack`) and deployments (`haistack-deploy`). Mark the deploy runner **protected**.
- The `gitlab-runner` user must not be able to write to `/opt/haistack` or `/etc/haistack`, and must not have `~/.aws/credentials`, SSH keys or tokens in its home.
- The runner needs network access only to GitLab, AWS STS and CloudFormation endpoints, and your package mirror.
- Update haistack the same way it was installed, from a reviewed release tag. A change here is a harness change (G6).
