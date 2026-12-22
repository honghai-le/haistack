# Claude Code harness

Files that an administrator deploys to every developer machine and runner that uses Claude Code. Users cannot change or turn off managed settings.

| File | Install to (Linux and WSL) | Install to (macOS) | Install to (Windows) |
|---|---|---|---|
| `managed-settings.json` | `/etc/claude-code/managed-settings.json` | `/Library/Application Support/ClaudeCode/managed-settings.json` | `C:\Program Files\ClaudeCode\managed-settings.json` |
| `managed-settings.d/20-bedrock.json` (AWS add-on) | `/etc/claude-code/managed-settings.d/` | `/Library/Application Support/ClaudeCode/managed-settings.d/` | `C:\Program Files\ClaudeCode\managed-settings.d\` |
| `managed-mcp.json` | `/etc/claude-code/managed-mcp.json` | `/Library/Application Support/ClaudeCode/managed-mcp.json` | `C:\Program Files\ClaudeCode\managed-mcp.json` |
| guard policy | `/etc/slop2ship/guard-policy.json` | `/Library/Application Support/slop2ship/guard-policy.json` | `C:\ProgramData\slop2ship\guard-policy.json` |
| MCP pins | `/etc/slop2ship/mcp-pins.json` | same folder as the policy | same folder as the policy |

Make all of them owned by root (or Administrators) and not writable by users. Use your device management tool (for example Jamf, Intune or Ansible) so that a change is a reviewed merge request in your harness repository, not a manual edit.

On macOS and Windows, change the hook and proxy paths (`/opt/slop2ship/...`, `/etc/slop2ship/...`) to the install folders you use.

## What each control does

| Control | Setting | Why |
|---|---|---|
| No bypass mode | `permissions.disableBypassPermissionsMode: "disable"` | Nobody can start Claude Code with all permission checks off. |
| Only managed rules | `allowManagedPermissionRulesOnly: true` | User and project settings cannot add `allow` rules that open a hole. |
| Only managed hooks | `allowManagedHooksOnly: true` | Project files cannot add hooks that run code, and cannot remove the guard. |
| The guard | `hooks` | Every tool call, prompt and tool result goes through `ship-guard`. It denies, asks or allows, redacts secrets in results and writes the audit log. If the guard fails, the call is denied. |
| Deny and ask rules | `permissions.deny`, `permissions.ask` | A second layer for the most important rules, checked by Claude Code itself. |
| OS sandbox | `sandbox.enabled`, `failIfUnavailable: true` | Shell commands run with file and network limits. When the sandbox cannot run, Claude Code does not start. It works on macOS, Linux and WSL2, **not on native Windows**: use WSL2 there. |
| No asking to leave it | `allowUnsandboxedCommands: false`, `excludedCommands` | A command cannot ask to run outside the sandbox. Only two may: `ship-sandbox` (it needs the container engine and builds a stricter box) and `git push` (it needs the user's Git key, and the user confirms it). The guard checks both again. Do not add more: a script behind such a command is outside too. |
| One way out | `sandbox.network.allowedDomains`, `allowManagedDomainsOnly` | Only your package registry, and only with an address that cannot take uploads. GitLab is not on the list on purpose: agents reach it through the MCP proxy. |
| Keys stay outside | `sandbox.credentials` | Key files are hidden from commands, and variables such as `GITLAB_TOKEN`, `DATABASE_URL` and `SSH_AUTH_SOCK` are removed. Add the names that your company uses. The `Read(...)` deny rules do the same for Claude Code's own file tool. |
| Approved MCP servers only | `managed-mcp.json` | When this file exists, users cannot add other MCP servers. Each server runs behind the guard's MCP proxy. |
| Company account only | `forceLoginMethod`, `forceLoginOrgUUID`, `allowedProviders` | Claude Code starts only with an account of your Claude organization, and not with a private API key. `allowedProviders` needs Claude Code 2.1.285 or later. |
| AWS add-on: approved model endpoint | `env.CLAUDE_CODE_USE_BEDROCK` | All model traffic goes to your AWS account through Amazon Bedrock. |
| AWS add-on: Bedrock guardrail | `env.ANTHROPIC_CUSTOM_HEADERS` | Every request carries your guardrail id. An IAM condition in the slop2ship stack rejects requests without it. The guardrail blocks or masks AWS keys and other secrets in prompts and answers. |
| Less data leaves | `CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC` | Turns off telemetry, error reporting and other non-essential traffic. |
| Short local history | `cleanupPeriodDays: 30` | Local transcripts are removed after 30 days. The lasting record is the audit log ([docs/audit.md](../../docs/audit.md)), not the laptop. |

`autoAllowBashIfSandboxed` is `false`, so your permission rules still decide which commands ask. The documentation does not say whether a question from the guard's hook still appears when it is `true`. Test that on your version before you change it.

With the AWS add-on, `AWS_PROFILE` is a profile that can only call Bedrock (see `infra`). Claude Code itself uses it. Commands of the agent cannot: `~/.aws` is hidden in the sandbox. Commands that need AWS, such as `cdk diff`, run in the merge request pipeline.

How the boundaries work together is in [docs/containment.md](../../docs/containment.md).

## Fill in before you deploy

- `forceLoginOrgUUID`: the id of your Claude organization. Until you fill it in, nobody can sign in.
- `sandbox.network.allowedDomains`: your package registry, with an address that can only download.
- `sandbox.credentials`: other key files and variables that your company uses.
- With the AWS add-on, in `managed-settings.d/20-bedrock.json`: `AWS_REGION`, the model ids and the guardrail id and version. The model ids are Bedrock inference profiles that your AWS administrator approved. The guardrail values are outputs of the slop2ship CDK stack.
- The MCP server commands in `managed-mcp.json`. Install MCP clients and servers from your internal registry into `/opt/slop2ship/mcp` with a lockfile, never with `npx -y` at run time.

## MCP pins

The proxy only shows tools that a human reviewed. After you install or update an MCP server:

```sh
/opt/slop2ship/venv/bin/ship-guard mcp-pin --server gitlab -- /opt/slop2ship/mcp/node_modules/.bin/mcp-remote https://gitlab.example.com/api/v4/mcp > gitlab-pins.json
```

Read each tool's description and schema, merge the pins into `mcp-pins.json` in your harness repository, and roll it out through a merge request. A tool whose description changes later (a "rug pull") disappears until it is pinned again.

`--ask-as allow` in `managed-mcp.json` is right for Claude Code only: the PreToolUse hook already asked the user before the call reached the proxy. For any client without that hook, use the default `--ask-as deny`.

## The plugin

The skills for each lifecycle stage, and the `bottleneck` skill, are a Claude Code plugin in [`plugins/slop2ship`](../../plugins/slop2ship). Add this repository (or your fork) as a plugin marketplace and install `slop2ship`. The skills are guidance. The guard and GitLab enforce the rules whether or not a skill is used.
