# haistack

**A guarded software development lifecycle for AI agents.** From an intake issue to a merge request
or a release, with GitLab, Claude Code, Kiro, GitLab Duo, AWS CDK and MCP.

AI proposes. People decide. Machines enforce the rules, keep the data in, and record everything for
five years.

> Status: **v0.1, not production-tested.** The pieces have unit tests, but haistack has not run in
> a real organization yet. Read [Limits](#limits) and start with the [rollout plan](docs/rollout.md).

## Why

AI agents can write good code quickly. They also follow instructions hidden in issues, logs and web
pages, leak secrets they read, and change things nobody approved. haistack lets a team use agents
across many repositories while keeping these promises:

1. **People decide.** Eight human gates, from accepting an issue to approving a deployment.
   Agents open draft MRs only. They cannot approve, merge, deploy or change the harness.
2. **The model is not the security boundary.** Every rule that matters has a check outside the
   model: hooks, an MCP proxy, GitLab settings, CI, IAM. See [principles](docs/principles.md).
3. **Data stays in.** Models run through Amazon Bedrock in your AWS account, with a guardrail that
   IAM enforces. Secrets are blocked or redacted at three layers.
4. **Everything is recorded for five years**, in storage that nobody can change or delete early.
5. **Machines may stop AI. Only people start it again.** Alarms, an automatic kill switch, and a
   runbook for when an agent is fooled.
6. **The harness learns from failures**, with human feedback, and people decide each change.

## The lifecycle

```mermaid
flowchart LR
  A[Intake] -->|G1 accept| B[Analyze]
  B -->|G2 approve spec| X[Design<br/>options, diagram]
  X -->|G3 design review| C[Develop<br/>draft MR]
  C -->|G4 ready| D[QA]
  D -->|G5 evidence| E[MR manager<br/>Duo review]
  E -->|G6 merge| F[Release<br/>cdk diff]
  F -->|G7 deploy| G[Operate]
  G -->|failure + feedback| H[Learn]
  H -->|G8 harness change| A
```

| Stage | Main tool | Person who decides |
| --- | --- | --- |
| Intake | GitLab issue (template + intake skill) | Product owner (G1) |
| Analyze | Kiro spec: what must be true | Tech lead (G2) |
| Design | Kiro design: options, diagram, security, rollout | Architect or tech lead, never the MR author (G3) |
| Develop | Claude Code or Kiro, guarded | Requesting developer (G4) |
| QA | GitLab CI `verify` component | Reviewer (G5) |
| MR manager | GitLab Duo, decision packet | Code owners (G6) |
| Release | GitLab CI `release` component, AWS CDK | Release approvers (G7) |
| Learn | `lab/` failure records | Harness owners (G8) |

Each issue is a card on your GitLab board. `phase::…` is the stage, `status::…` is how far it is,
`type::…` is the kind of work. A person approves a stage with `status::approved`; the guard blocks AI
tools from that label, and CI checks who set it. Your label names can differ: see
[docs/board.md](docs/board.md).

Details: [docs/lifecycle.md](docs/lifecycle.md).

## How it protects you

| Layer | What | Where |
| --- | --- | --- |
| 1. Rulebook | One set of rules (HS-xxx), rendered to every tool | [`rulebook/`](rulebook/rules.json), [docs/RULES.md](docs/RULES.md) |
| 2. Guard | Hooks for Claude Code and Kiro: deny by default, shell parsing, secret and injection scanning, session taint, local kill switch, hash-chained audit log | [`guard/`](guard/) |
| 3. MCP proxy | Pinned tool lists, allow/ask/deny per tool and argument, results scanned and redacted | [`guard/`](guard/), [docs/mcp.md](docs/mcp.md) |
| 4. Tool settings | Claude Code managed settings and MCP, Kiro hooks, agents and steering | [`harness/claude`](harness/claude/), [`harness/kiro`](harness/kiro/) |
| 5. GitLab | CI components, security policies, protected branches and environments, Duo review instructions | [`harness/gitlab`](harness/gitlab/), [`templates/repo`](templates/repo/) |
| 6. AWS | Bedrock guardrail enforced by IAM, kill switch, Object Lock audit store, CloudTrail, alarms, responder, GitLab OIDC roles | [`infra/`](infra/), [`scripts/aws`](scripts/aws/) |
| 7. People | Eight gates, decision packets, incident runbook, improvement loop | [docs](docs/) |

Read [docs/guardrails.md](docs/guardrails.md) for the threats and how a prompt injection is
stopped step by step.

## Repository map

| Path | What |
| --- | --- |
| [`docs/`](docs/) | Principles, lifecycle, board labels, guardrails, data protection, MCP, audit, alerting, incident response, improvement loop, knowledge, rollout, ADRs |
| [`rulebook/`](rulebook/) | `rules.json`, the only source of rules, and `labels.json`, the board labels |
| [`tools/render.py`](tools/render.py) | Renders the rulebook into AGENTS.md, Kiro steering, Duo instructions, the guard policy and docs |
| [`tools/rename_labels.py`](tools/rename_labels.py) | Changes the board label names to yours, everywhere |
| [`guard/`](guard/) | `haistack-guard`: hooks, MCP proxy, audit log, kill switch (Python 3.9+, no dependencies) |
| [`plugins/haistack/`](plugins/haistack/) | Claude Code plugin: one skill per stage |
| [`harness/`](harness/) | Claude Code, Kiro, GitLab and install files |
| [`templates/repo/`](templates/repo/) | Files each application repository gets |
| [`infra/`](infra/) | AWS CDK stack (TypeScript) and the responder Lambda |
| [`scripts/aws/`](scripts/aws/) | Kill switch, Bedrock logging, audit shipping |
| [`lab/`](lab/) | Failure records, schema and report |
| [`knowledge/`](knowledge/) | Knowledge base templates and checker |

## Quick start

Do this in a test account and a test GitLab group first ([rollout phase 0](docs/rollout.md)).

1. **AWS**: configure and deploy [`infra/`](infra/README.md) with `"trial": true`. Turn on Bedrock
   logging with [`scripts/aws/enable-bedrock-logging.sh`](scripts/aws/README.md).
2. **Machines**: build the guard wheel and run
   [`harness/install/install-haistack.sh`](harness/install/README.md) on a shell runner and a
   workstation. Pin your MCP servers with `haistack-guard mcp-pin`.
3. **Claude Code and Kiro**: put the stack outputs into
   [`harness/claude`](harness/claude/README.md) and [`harness/kiro`](harness/kiro/README.md).
4. **GitLab**: set your board label names ([docs/board.md](docs/board.md)), publish the CI components, apply the security policies and run
   [`harness/gitlab/setup/harden-project.sh`](harness/gitlab/README.md) on a test project. Copy
   [`templates/repo/`](templates/repo/) into it.
5. **Try it**: open an intake issue, run the stages, and run the incident drill in
   [docs/incident-response.md](docs/incident-response.md).

## Tests

```bash
python3 tools/render.py --check && python3 -m unittest discover -s tools/tests
(cd guard && python3 -m unittest discover -s tests -t .)
python3 -m unittest discover -s harness/gitlab/scripts/tests
(cd infra && npm ci && npm test)
python3 -m unittest discover -s infra/lambda/responder
python3 -m unittest discover -s scripts/aws/tests
python3 lab/classify_failures.py --check && python3 -m unittest discover -s lab/tests
python3 -m unittest discover -s knowledge/tests
```

CI runs all of them on every push ([`.github/workflows/ci.yml`](.github/workflows/ci.yml)).

## Limits

- **Not tested in a real organization yet.** Tool behavior (hooks, managed settings, guardrail
  headers, GitLab policies) changes between versions; test each in your setup.
- **Hooks only protect where they are installed.** An agent on an unmanaged laptop with a personal
  API key is outside haistack. Use IAM, network rules and GitLab runner tags to make the guarded
  path the only path.
- **Injection detection is a heuristic.** It catches common attacks; it will miss some. The other
  layers (draft-only MRs, no write tools on tainted sessions, human gates) are there for that.
- **GitLab cannot limit a label to a role.** Anyone who may edit issues can approve a spec or a
  design. haistack makes sure that it is a person and records the name; your team checks that it is
  the right person.
- **GitLab Duo is not behind the Bedrock guardrail.** It runs on GitLab's models. haistack limits
  it to review comments.
- **Some GitLab features need Ultimate** (security policies, some approval rules). Check what your
  tier has; `harden-project.sh` reports what it could not set.
- **Five years cannot be undone.** Compliance-mode records cannot be deleted. Keep secrets and
  personal data out of them.

## Contributing and security

See [CONTRIBUTING.md](CONTRIBUTING.md) and [SECURITY.md](SECURITY.md). Report security problems
privately, not in an issue.

## License

[Apache-2.0](LICENSE).
