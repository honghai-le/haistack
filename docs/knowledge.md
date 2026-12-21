# Knowledge: what the agents know about your business

Agents write better code when they know the business words, the service boundaries, the past
decisions and the traps. They write worse code when that knowledge is old. haistack keeps
knowledge in one place, owned and dated, and serves it read-only.

## Sources

| Source | What | How agents read it |
| --- | --- | --- |
| Code | The latest code on the default branch | The `code` MCP (search and graph), and the files in the checkout |
| Knowledge base | Service pages, decisions, glossary, runbooks, lessons | The `knowledge` MCP, read-only |
| Repository | `AGENTS.md` (rendered rules plus a short project section), `CLAUDE.md`, Kiro steering | Loaded by the tools at the start of a session |
| GitLab | Issues, MRs, pipelines | The `gitlab` MCP |
| Observability | Logs, metrics, traces, incidents | The `datadog` MCP, read-only, scoped |
| Operations | Jobs and schedules | The `senju` MCP, read-only |

## The knowledge base

A separate GitLab repository with Markdown pages. Templates are in `knowledge/templates/`:
service, decision, glossary, runbook; lessons come from `lab/templates/lesson.md`.

Rules:

- Every page has front matter: title, type, owner, classification, review date.
- Only `public` and `internal` pages. Confidential material stays out: the knowledge MCP serves
  every page to every AI session.
- No secrets, no e-mail addresses, no customer data.
- Changes by MR, reviewed by the page owner (CODEOWNERS).
- `python3 check_knowledge.py <path>` runs in the knowledge repository's CI. It fails when a
  review date has passed: an old page is worse than no page, because agents trust what they read.

## Keeping it current

- Owners get a warning 30 days before a page's review date (the check prints `WARN`).
- The `learn` skill proposes a knowledge page when a failure was caused by missing context.
- The `analyze` skill notes when a page disagrees with the code, so the owner can fix the page.
- Code facts (who calls what) come from the code MCP, not from pages, so they cannot go stale.

## Knowledge is untrusted text too

A page can be wrong, or someone can plant instructions in it. Pages go through review like
code, and the guard treats MCP results as untrusted (HS-201): text in a page that tries to give
the agent orders taints the session.
