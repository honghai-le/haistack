# MCP servers

Agents reach company systems only through approved MCP servers, and every server runs behind
the haistack MCP proxy. The list is in `harness/claude/managed-mcp.json` (Claude Code, managed:
users cannot add servers) and `harness/kiro/settings/mcp.json` (Kiro). The policy for each server
is in the `mcp` section of `harness/policy/guard-policy.json`.

| Server | Purpose | Allowed | Needs a person | Denied |
| --- | --- | --- | --- | --- |
| `gitlab` | Issues, MRs, pipelines, code | `get_*`, `list_*`, search | Comments, branches, issues, **draft** MRs | Merge, approve, delete, settings, members, tokens, variables, deploy, pipelines, updates; non-draft MRs; quick actions and decision labels in any text |
| `datadog` | Logs, metrics, traces, monitors, incidents | Search, get, list, query | Queries on `env:prod` (the scope must be confirmed) | Anything that writes, mutes, resolves or runs |
| `senju` | Job and operations system | Get, list, search, describe | | Run, rerun, start, stop, hold, cancel, kill, force, change |
| `code` | Code search and graph | Graph and search queries | | |
| `knowledge` | Business and service knowledge (`knowledge/`) | Read | | |

Everything not listed is denied (`"default": "deny"`). Results from every server are treated as
untrusted text: a suspicious result taints the session (HS-201, HS-202).

## Pins: no tool changes without review

A tool's name, description and input schema are pinned by hash in `/etc/haistack/mcp-pins.json`.
With `require_pins: true`, the proxy hides every tool that has no pin, and every tool whose
definition changed since it was pinned. A missing pins file hides all tools (fail closed).

To pin a server after you review its tools:

```bash
haistack-guard mcp-pin --server gitlab -- <command that starts the server>
```

The command prints the pins. Review the tool list, add the pins to the pins file in the
configuration repository by MR (gate G8), and roll the file out with the installer.

## Rules for MCP servers

- Use service accounts with the smallest scope: read-only tokens where the server allows it.
  The GitLab MCP runs as the user, so GitLab permissions apply on top of the proxy.
- Wrap write-capable servers in read-only wrappers where you can (as for Senju).
- Never give an MCP server production write access. Production data is read-only and scoped (HS-303).
- A new server, a new tool or a wider permission is a harness change (G8).

## Senju

haistack assumes the Senju MCP is a read-only wrapper over the job and operations system. If
your Senju MCP can run, hold or change jobs, keep those tools denied (they are, by name pattern)
and ask the vendor or your platform team for a read-only token.
