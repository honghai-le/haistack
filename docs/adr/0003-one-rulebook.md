# ADR 0003: One rulebook, rendered to every tool

- Status: accepted
- Date: 2026-12-22

## Context

We use Claude Code, Kiro and GitLab Duo. Each has its own instruction format: `CLAUDE.md` and
skills, steering files, and review instructions. Rules written by hand in three places drift.

## Decision

`rulebook/rules.json` is the only source. Each rule has an id (HS-xxx), a level (`block` or
`warn`), what enforces it, and the instruction text for agents. `tools/render.py` writes
`docs/RULES.md`, the repository `AGENTS.md`, the Kiro steering file and the GitLab Duo review
instructions. CI runs `render.py --check` and fails on drift. The guard policy refers to the same
rule ids, and tests check that every id it uses exists.

## Consequences

- A rule change is one MR, reviewed once (gate G6).
- Every audit record and every block message names the rule, so people can look it up.
- Tool-specific details (hook formats, MCP settings) stay in `harness/<tool>/`.
