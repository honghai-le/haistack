# Install haistack

`install-haistack.sh` installs the guard, the rulebook, the CI scripts and the guard policy on a Linux or macOS machine. Use it for:

- **CI shell runners** (tags `haistack` and `haistack-deploy`), where the CI components expect `/opt/haistack`;
- **developer workstations**, with `--claude` to also install the Claude Code managed settings. Add `--bedrock` if you use the AWS add-on.

```sh
# Build the wheel once in CI from a tagged release, then install it without network access:
python3 -m pip wheel ./guard --no-deps -w dist
sudo harness/install/install-haistack.sh --wheel dist/haistack_guard-0.1.0-py3-none-any.whl --claude
```

| Path | Contents | Owner |
|---|---|---|
| `/opt/haistack/venv` | Python virtual environment with `haistack-guard` | root, read-only for others |
| `/usr/local/bin/haistack-sandbox` | A link to the sandbox program in the virtual environment | root |
| `/opt/haistack/share` | `rulebook/` and `harness/` (CI scripts, Kiro files, policies) | root, read-only for others |
| `/etc/haistack/guard-policy.json` | The guard policy | root, read-only for others |
| `/etc/haistack/mcp-pins.json` | Reviewed MCP tool pins. Not created by the installer: until an admin pins the tools, the MCP proxy hides them all. | root |
| `/etc/claude-code/` (Linux) or `/Library/Application Support/ClaudeCode/` (macOS) | `managed-settings.json`, `managed-mcp.json` (with `--claude`), `managed-settings.d/20-bedrock.json` (with `--bedrock`) | root |

The script ends by asking the installed guard to check a call that reads `.env`, and fails if the guard does not block it.

## The sandbox needs a container engine

`haistack-sandbox` runs code in Docker. An administrator does this once:

1. Install Docker. Prefer its rootless mode: a user who can call a normal Docker can become root on that machine.
2. Build one image for each kind of project, with its tools and packages, and pull it: `docker pull registry.example.com/your-group/build:1`.
   For database tests also pull `postgres:16-alpine`. The sandbox never downloads an image itself.
3. Write the image name into `sandbox` in the project's `.ai-policy.json` ([docs/containment.md](../../docs/containment.md#database-work)).

The copy of the project lives in memory, so the memory limit in the guard policy must be larger than the project. If the sandbox itself is
killed, its container stays until the next run removes it.

## Windows workstations

Use WSL2, and install inside it as on Linux. The Claude Code sandbox does not run on native Windows, and with these settings Claude Code then does not start.

## Shell runner rules

- Register separate runners for MR pipelines (`haistack`) and deployments (`haistack-deploy`). Mark the deploy runner **protected**.
- The `gitlab-runner` user must not be able to write to `/opt/haistack` or `/etc/haistack`, and must not have `~/.aws/credentials`, SSH keys or tokens in its home.
- The runner needs network access only to GitLab and your package mirror. The deploy runner also needs the systems it deploys to.
- Update haistack the same way it was installed, from a reviewed release tag. A change here is a harness change (G6).
