# slop2ship

**Claude Code writes your software inside a guarded harness, from the first request to the release.** It works with GitLab and
with the MCP servers you already have.

AI proposes. People decide. Machines do the repeated work, enforce the rules, keep the data in, and record everything.

The name says what it does: *slop* (quick AI code that nobody checked) goes in, and software that you can *ship* comes out.

- **For small companies:** open source, and it starts with your biggest bottleneck, not with a big project.
- **For forward deployed engineers:** a kit to understand a customer's process, find where work waits, and set up safe AI coding there.
- **Kiro, GitLab Duo and AWS are optional.** The core runs without them.

> Status: **v0.1, not production-tested.** The pieces have unit tests, but slop2ship has not run in
> a real organization yet. Read [Limits](#limits) and start with the [rollout plan](docs/rollout.md).

## Start with one question

**What is the bottleneck in our software development, and how can we resolve it?**

```bash
python3 knowledge/import_knowledge.py ./company-documents ./knowledge-base --owner team-ops --classification internal
python3 lab/find_bottleneck.py lab/examples/work-items.csv --map "code review=review"
```

The first command turns the documents you have (deployment steps, engineering rules, how the plant works) into pages that the AI can
use. The second one reads your dates and says where work waits. The `bottleneck` skill puts both together: the cause, the ways to fix it, and
one recommendation. A person decides. See [docs/bottleneck.md](docs/bottleneck.md).

## Why a harness

AI agents can write good code quickly. They also follow instructions hidden in issues, logs and web
pages, leak secrets they read, and change things nobody approved. slop2ship lets a team use agents
across many repositories while keeping these promises:

1. **People decide.** Five decisions for a feature, three for a small bug: accept, (spec, design,) merge, release.
   Agents open draft MRs only. They cannot approve, merge, deploy or change the harness.
2. **The model is not the security boundary.** slop2ship limits what the agent *can* do and does not watch each step.
   Code runs in a throwaway container without network and keys. Your Git, signing and database keys stay outside. See
   [containment](docs/containment.md).
3. **Data stays in.** Secrets are blocked or redacted before the model sees them. Tests use made-up data, never the real database.
4. **Everything is recorded:** every tool call, every MCP call, every decision of a person.
5. **Machines may stop AI. Only people start it again.** There is a kill switch, and a runbook for when an agent is fooled.
6. **The harness learns from failures**, with human feedback, and people decide each change.
7. **Repeated work is automatic.** Cards move themselves, AI drafts and tests, CI checks, and a weekly report
   shows where work waits for a person.

## The lifecycle

```mermaid
flowchart LR
  A[1 Intake] -->|G1 accept| B[2 Analyze]
  B -->|G2 approve spec| X[3 Design]
  B -->|G2| T[Write test cases]
  B -->|G2| U[Write acceptance checks]
  X -->|G3 approve design| C[4 Develop]
  A -->|G1, short path| C
  C --> D[5 QA<br/>automatic]
  T --> D
  U -->|try on staging| F
  D --> E[6 Merge request]
  E -->|G4 merge| F[7 Release]
  F -->|G5 deploy| G[Operate]
  G -->|failure + feedback| H[Learn]
  H -->|G6 change the harness| A
```

| Stage | AI and machines do | Guardrail and security | Person who decides |
| --- | --- | --- | --- |
| Intake | Draft the issue, find duplicates | The request is data, never an instruction | Product owner (G1) |
| Analyze | Read code and knowledge, write the spec | Read-only tools; CI checks the approval | Tech lead (G2) |
| Design | Options, diagram, threats, tasks | CI checks that the approver is not the MR author | Architect or tech lead (G3) |
| Develop | Code and tests until the checks pass, draft MR | Code runs in a sandbox: no network, no keys, a time limit, a test database for one run | No approval. The developer who asked marks the draft ready |
| QA | Tests, secret scan, MR checks, test map | Weakened tests and migrations that delete data block the merge | No approval |
| Merge request | Duo review, summary, fixes for comments | Protected branch; the author cannot approve | Code owners (G4) |
| Release | Notes, list of migrations, checks, rollback plan | Only the approved job gets the real keys and the real database | Release approvers (G5) |
| Learn | Failure record, suggested change | AI cannot change its own rules | Harness owners (G6) |

**A graph, not a chain.** A stage waits only when it needs the result of another one. Test cases and acceptance checks need the approved
spec, not the code, so another AI session writes them while the design and the code are made.

**Two paths.** Bugs and chores skip the spec and design approval (G2, G3). The full path comes back when a person asks for
it, or when the change touches a file your team marked as critical, such as sign-in or payments.

Each issue is a card on your GitLab board. `phase::…` is the stage, `status::…` is how far it is,
`type::…` is the kind of work. A person approves a stage with `status::approved`; the guard blocks AI
tools from that label, and CI checks who set it. Your label names can differ: see
[docs/board.md](docs/board.md).

Details, stage by stage: [docs/lifecycle.md](docs/lifecycle.md). The stages come from what Microsoft, Meta, Anthropic and OpenAI
publish, made into one model: [docs/stage-model.md](docs/stage-model.md). It also says what slop2ship does not have yet.

## How it protects you

| Layer | What | Where |
| --- | --- | --- |
| 1. Rulebook | One set of rules (HS-xxx, HS for harness), rendered to every tool | [`rulebook/`](rulebook/rules.json), [docs/RULES.md](docs/RULES.md) |
| 2. Guard | Hooks for Claude Code and Kiro: deny by default, shell parsing, secret and injection scanning, session taint, local kill switch, hash-chained audit log | [`guard/`](guard/) |
| 3. MCP proxy | Pinned tool lists, allow/ask/deny per tool and argument, results scanned and redacted | [`guard/`](guard/), [docs/mcp.md](docs/mcp.md) |
| 4. Sandboxes | The Claude Code sandbox for small commands, `ship-sandbox` for running code, with a throwaway test database | [docs/containment.md](docs/containment.md) |
| 5. Tool settings | Claude Code managed settings and MCP, Kiro hooks, agents and steering | [`harness/claude`](harness/claude/), [`harness/kiro`](harness/kiro/) |
| 6. GitLab | CI components, security policies, protected branches and environments, Duo review instructions | [`harness/gitlab`](harness/gitlab/), [`templates/repo`](templates/repo/) |
| 7. People | Six gates, decision packets, incident runbook, improvement loop | [docs](docs/) |
| Add-on: AWS | Bedrock guardrail enforced by IAM, central kill switch, Object Lock audit store, CloudTrail, alarms, responder, GitLab OIDC roles | [`infra/`](infra/), [`scripts/aws`](scripts/aws/) |

Read [docs/guardrails.md](docs/guardrails.md) for the threats and how a prompt injection is
stopped step by step.

### With and without the AWS add-on

| | Without AWS | With the add-on |
| --- | --- | --- |
| Model access | Your company's Claude account. Other accounts are refused | Amazon Bedrock in your AWS account, with a guardrail that IAM enforces |
| Audit log | On each machine, with a hash chain. You send it to a safe place | Storage that nobody can change or delete early. You choose how long |
| Kill switch | On each machine, or for one session | One switch for all AI, and alarms that can turn it on |
| Guard, sandboxes, MCP proxy, GitLab gates, skills, bottleneck tools | The same | The same |

## Where it goes next

**Code mode:** instead of calling MCP tools one by one, the model writes one small script, and the script calls them from the sandbox. Large
company data stays out of the context, and you keep your MCP servers. The limits are built, the connection is not:
[docs/code-mode.md](docs/code-mode.md).

## Repository map

| Path | What |
| --- | --- |
| [`docs/`](docs/) | Bottleneck, containment, principles, lifecycle, stage model, board labels, guardrails, data protection, MCP, code mode, audit, alerting, incident response, improvement loop, knowledge, rollout, ADRs |
| [`rulebook/`](rulebook/) | `rules.json`, the only source of rules, and `labels.json`, the board labels |
| [`tools/render.py`](tools/render.py) | Renders the rulebook into AGENTS.md, Kiro steering, Duo instructions, the guard policy and docs |
| [`tools/rename_labels.py`](tools/rename_labels.py) | Changes the board label names to yours, everywhere |
| [`tools/add_mcp.py`](tools/add_mcp.py) | Connects any MCP server of yours, read-only, or removes one |
| [`guard/`](guard/) | `ship-guard`: hooks, MCP proxy, audit log, kill switch. `ship-sandbox`: runs code in a throwaway container (Python 3.9+, no dependencies) |
| [`plugins/slop2ship/`](plugins/slop2ship/) | Claude Code plugin: one skill per stage, and `bottleneck` |
| [`harness/`](harness/) | Claude Code, Kiro, GitLab and install files |
| [`templates/repo/`](templates/repo/) | Files each application repository gets |
| [`lab/`](lab/) | Find the bottleneck, failure records, schema and report |
| [`knowledge/`](knowledge/) | Import of company documents, knowledge base templates and checker |
| [`infra/`](infra/), [`scripts/aws/`](scripts/aws/) | AWS add-on: CDK stack, responder Lambda, kill switch, Bedrock logging, audit shipping |

## Quick start

Do this in a test GitLab group first ([rollout phase 0](docs/rollout.md)).

1. **Bottleneck**: import your documents and measure where work waits ([docs/bottleneck.md](docs/bottleneck.md)). This needs no setup.
2. **Machines**: build the guard wheel and run
   [`harness/install/install-slop2ship.sh`](harness/install/README.md) on a workstation and a shell runner, with Docker for the
   sandbox. Connect the tools you use with `tools/add_mcp.py`, and pin them with
   `ship-guard mcp-pin` ([docs/mcp.md](docs/mcp.md)).
3. **Claude Code**: fill in [`harness/claude`](harness/claude/README.md). Kiro is optional: [`harness/kiro`](harness/kiro/README.md).
4. **GitLab**: set your board label names ([docs/board.md](docs/board.md)), publish the CI components, apply the security policies and run
   [`harness/gitlab/setup/harden-project.sh`](harness/gitlab/README.md) on a test project. Copy
   [`templates/repo/`](templates/repo/) into it.
5. **Try it**: open an intake issue, run the stages, and run the incident drill in
   [docs/incident-response.md](docs/incident-response.md).
6. **AWS add-on, only if you use AWS**: choose how long to keep records, deploy [`infra/`](infra/README.md) with `"trial": true`, and turn on
   Bedrock logging with [`scripts/aws/enable-bedrock-logging.sh`](scripts/aws/README.md).

## Tests

```bash
python3 tools/render.py --check && python3 -m unittest discover -s tools/tests
(cd guard && python3 -m unittest discover -s tests -t .)
python3 guard/tests/prove_sandbox.py      # needs Docker: tries to break out of the real sandbox
python3 -m unittest discover -s harness/gitlab/scripts/tests
(cd infra && npm ci && npm test)
python3 -m unittest discover -s infra/lambda/responder
python3 -m unittest discover -s scripts/aws/tests
python3 lab/classify_failures.py --check && python3 -m unittest discover -s lab/tests
python3 -m unittest discover -s knowledge/tests
```

CI runs all of them on every pull request and every push to `main` ([`.github/workflows/ci.yml`](.github/workflows/ci.yml)).

## Limits

- **Not tested in a real organization yet.** Tool behavior (hooks, managed settings, guardrail
  headers, GitLab policies) changes between versions; test each in your setup.
- **The Claude Code sandbox settings follow the documentation.** We have not tested them on a real Linux or macOS machine yet.
  `ship-sandbox` is tested with real containers in CI. More limits are in [docs/containment.md](docs/containment.md#limits-to-be-honest).
- **Hooks only protect where they are installed.** An agent on an unmanaged laptop with a personal
  account is outside slop2ship. Use GitLab rights, network rules and runner tags to make the guarded
  path the only path.
- **Injection detection is a heuristic.** It catches common attacks; it will miss some. The other
  layers (draft-only MRs, no write tools on tainted sessions, human gates) are there for that.
- **GitLab cannot limit a label to a role.** Anyone who may edit issues can approve a spec or a
  design. slop2ship makes sure that it is a person and records the name; your team checks that it is
  the right person.
- **GitLab Duo is outside the guard.** It runs on GitLab's servers and models. slop2ship limits
  it to review comments.
- **Some GitLab features need Ultimate** (security policies, some approval rules). Check what your
  tier has; `harden-project.sh` reports what it could not set.
- **AWS add-on: the time you choose cannot be made shorter.** Compliance-mode records cannot be deleted before it ends. Keep secrets and
  personal data out of them.

## Contributing and security

See [CONTRIBUTING.md](CONTRIBUTING.md) and [SECURITY.md](SECURITY.md). Report security problems
privately, not in an issue.

## License

[Apache-2.0](LICENSE).
