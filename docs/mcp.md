# MCP servers

**You choose the tools.** haistack comes with GitLab, a code search and a knowledge base. You add your own: logs, metrics,
jobs, documents. Each one gets the same protection, whatever vendor it is from.

Agents reach company systems only through approved MCP servers, and every server runs behind
the haistack MCP proxy. The list is in `harness/claude/managed-mcp.json` (Claude Code, managed:
users cannot add servers) and `harness/kiro/settings/mcp.json` (Kiro). The policy for each server
is in the `mcp` section of `harness/policy/guard-policy.json`.

| Server | Purpose | Allowed | Needs a person | Denied |
| --- | --- | --- | --- | --- |
| `gitlab` (required) | Issues, MRs, pipelines, code | `get_*`, `list_*`, search | Comments, branches, issues, **draft** MRs | Merge, approve, delete, settings, members, tokens, variables, deploy, pipelines, updates; non-draft MRs; quick actions and decision labels in any text |
| `code` (example) | Code search and graph | Graph and search queries | | |
| `knowledge` (example) | Business and service knowledge (`knowledge/`) | Read | | |
| **Your own** | What your team needs | Names that say they read: `get*`, `list*`, `search*`, `find*`, `read*`, `describe*` | `query*`, and any call that names production | Names with create, update, delete or write in them |

Everything not listed is denied (`"default": "deny"`). Results from every server are treated as
untrusted text: a suspicious result taints the session (HS-201, HS-202).

## Add your own server

```bash
python3 tools/add_mcp.py logs https://mcp.example.com/logs              # a remote server
python3 tools/add_mcp.py docs /opt/haistack/mcp/bin/docs-mcp            # an installed program
python3 tools/add_mcp.py --remove code                                  # one you do not use
```

The command changes the four files that must agree: the guard policy, the Claude Code and Kiro settings, and the
template of `.ai-policy.json`. Then:

1. Read the new entry under `mcp.servers` in `guard-policy.json`. The names only show what a tool says it does, so open
   the server's tool list and check. Deny what you do not need.
2. Pin the tools (next section). Until then every tool of the new server stays hidden.
3. Open an MR. The harness owners decide (gate G6).
4. Add the server to `mcp_servers` in the `.ai-policy.json` of each repository that may use it.

Remote servers must use `https`, and programs need a full path: `npx` and `uvx` download new code at every start, and
nobody has reviewed that code.

## Pins: no tool changes without review

A tool's name, description and input schema are pinned by hash in `/etc/haistack/mcp-pins.json`.
With `require_pins: true`, the proxy hides every tool that has no pin, and every tool whose
definition changed since it was pinned. It checks again at **every call**, so a client that knows the name of a hidden tool cannot use it.
A missing pins file hides all tools (fail closed).

To pin a server after you review its tools:

```bash
haistack-guard mcp-pin --server gitlab -- <command that starts the server>
```

The command prints the pins. Review the tool list, add the pins to the pins file in the
configuration repository by MR (gate G6), and roll the file out with the installer.

## Rules for MCP servers

- Use service accounts with the smallest scope: read-only tokens where the server allows it.
  The GitLab MCP runs as the user, so GitLab permissions apply on top of the proxy.
- If a server can also write, use its read-only mode or a read-only token. Do not rely on the tool names alone. When you have checked
  that the token cannot write, set `"read_only_key": true` for the server in the guard policy. Without it, no script can use the server.
- For questions about large data there is a plan to let a script make the calls: [code-mode.md](code-mode.md).
- Never give an MCP server production write access. Production data is read-only and scoped (HS-303).
- A new server, a new tool or a wider permission is a harness change (G6).
