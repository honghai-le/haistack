# Claude Code harness

Files that an administrator deploys to every developer machine and runner that uses Claude Code. Users cannot change or turn off managed settings.

| File | Install to (Linux and WSL) | Install to (macOS) | Install to (Windows) |
|---|---|---|---|
| `managed-settings.json` | `/etc/claude-code/managed-settings.json` | `/Library/Application Support/ClaudeCode/managed-settings.json` | `C:\Program Files\ClaudeCode\managed-settings.json` |
| `managed-mcp.json` | `/etc/claude-code/managed-mcp.json` | `/Library/Application Support/ClaudeCode/managed-mcp.json` | `C:\Program Files\ClaudeCode\managed-mcp.json` |
| guard policy | `/etc/haistack/guard-policy.json` | `/Library/Application Support/haistack/guard-policy.json` | `C:\ProgramData\haistack\guard-policy.json` |
| MCP pins | `/etc/haistack/mcp-pins.json` | same folder as the policy | same folder as the policy |

Make all of them owned by root (or Administrators) and not writable by users. Use your device management tool (for example Jamf, Intune or Ansible) so that a change is a reviewed merge request in your harness repository, not a manual edit.

On macOS and Windows, change the hook and proxy paths (`/opt/haistack/...`, `/etc/haistack/...`) to the install folders you use.

## What each control does

| Control | Setting | Why |
|---|---|---|
| No bypass mode | `permissions.disableBypassPermissionsMode: "disable"` | Nobody can start Claude Code with all permission checks off. |
| Only managed rules | `allowManagedPermissionRulesOnly: true` | User and project settings cannot add `allow` rules that open a hole. |
| Only managed hooks | `allowManagedHooksOnly: true` | Project files cannot add hooks that run code, and cannot remove the guard. |
| The guard | `hooks` | Every tool call, prompt and tool result goes through `haistack-guard`. It denies, asks or allows, redacts secrets in results and writes the audit log. If the guard fails, the call is denied. |
| Deny and ask rules | `permissions.deny`, `permissions.ask` | A second layer for the most important rules, checked by Claude Code itself. |
| OS sandbox | `sandbox` | Bash commands run with file system and network limits. `allowUnsandboxedCommands: false` stops a command from asking to run outside the sandbox. The sandbox works on macOS, Linux and WSL2, not on native Windows. Use WSL2 for repositories that are `confidential`. |
| Approved MCP servers only | `managed-mcp.json` | When this file exists, users cannot add other MCP servers. Each server runs behind the guard's MCP proxy. |
| Approved model endpoint | `env.CLAUDE_CODE_USE_BEDROCK` | All model traffic goes to your AWS account through Amazon Bedrock. Bedrock does not use your prompts to train models. |
| Bedrock guardrail | `env.ANTHROPIC_CUSTOM_HEADERS` | Every request carries your guardrail id. An IAM condition in the haistack stack rejects requests without it. The guardrail blocks or masks AWS keys and other secrets in prompts and answers. |
| Less data leaves | `CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC` | Turns off telemetry, error reporting and other non-essential traffic. |
| Short local history | `cleanupPeriodDays: 30` | Local transcripts are removed after 30 days. The five-year record is the audit log and the Bedrock invocation log in S3, not the laptop. |

The `AWS_PROFILE` in `env` is a profile that can only call Bedrock (see `infra`). Commands the agent runs with `aws` use the same profile, so by default they cannot read or change other AWS resources. A developer who needs read-only AWS data in a task passes `--profile <read-only profile>` and the guard checks the call.

## Fill in before you deploy

- `AWS_REGION`, the model ids and the guardrail id and version. The model ids are Bedrock inference profiles that your AWS administrator approved. The guardrail values are outputs of the haistack CDK stack.
- `sandbox.network.allowedDomains`: your GitLab host and your internal package registry.
- The MCP server commands in `managed-mcp.json`. Install MCP clients and servers from your internal registry into `/opt/haistack/mcp` with a lockfile, never with `npx -y` at run time.

## MCP pins

The proxy only shows tools that a human reviewed. After you install or update an MCP server:

```sh
/opt/haistack/venv/bin/haistack-guard mcp-pin --server gitlab -- /opt/haistack/mcp/node_modules/.bin/mcp-remote https://gitlab.example.com/api/v4/mcp > gitlab-pins.json
```

Read each tool's description and schema, merge the pins into `mcp-pins.json` in your harness repository, and roll it out through a merge request. A tool whose description changes later (a "rug pull") disappears until it is pinned again.

`--ask-as allow` in `managed-mcp.json` is right for Claude Code only: the PreToolUse hook already asked the user before the call reached the proxy. For any client without that hook, use the default `--ask-as deny`.

## The plugin

The skills for each lifecycle stage are a Claude Code plugin in [`plugins/haistack`](../../plugins/haistack). Add this repository (or your fork) as a plugin marketplace and install `haistack`. The skills are guidance. The guard and GitLab enforce the rules whether or not a skill is used.
