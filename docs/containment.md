# Containment: limit what the agent can do

We do not try to watch every action of the agent. We build a box around it, and decide what is in the box. Inside, the
agent works fast and may make mistakes. A mistake, or an attack, cannot reach anything that matters.

This follows Anthropic's article [How we contain Claude across products](https://www.anthropic.com/engineering/how-we-contain-claude)
(May 2026). Three points from it shaped this page:

- **Watching does not scale.** Their users approved about 93% of the permission questions. A question that always gets
  "yes" protects nobody. So haistack asks only for decisions, and a boundary does the rest.
- **Files and network belong together.** If the agent can read a key *and* reach the internet, one hidden instruction is
  enough to send the key out. Each limit alone is not enough.
- **A key that is never in the sandbox cannot be stolen from it.**

What is our own: the database rules, the gates, and where each key lives in a GitLab setup.

## Two boxes

```mermaid
flowchart LR
  subgraph H[Your machine or runner]
    K[Keys: Git, signing, GitLab, MCP]
    subgraph O[Box 1: Claude Code sandbox]
      A[Agent's shell commands]
    end
    subgraph C[Box 2: haistack-sandbox, one container for each run]
      T[Tests, scripts, migrations]
      D[(Test database<br/>seed data only)]
      T --- D
    end
    A -->|haistack-sandbox -- COMMAND| C
    P[MCP proxy] --- K
  end
  A -. only the package registry .-> R[Registry]
  P --> S[Your MCP servers]
  G[GitLab pipeline<br/>after a person approves] --> DB[(Staging and<br/>production database)]
```

| | Box 1: Claude Code sandbox | Box 2: `haistack-sandbox` |
| --- | --- | --- |
| For | The small commands: search, edit, build | Running code: tests, scripts, migrations |
| Files | Writes only in the project and temporary folders. Files with keys are hidden | A **copy** of the project. Nothing the code writes comes back. No home folder |
| Network | Only the hosts in `allowedDomains`: your package registry | None. With a test database, the two share one closed network and nothing else is in it, not even this machine |
| Keys | Removed from the environment and hidden on disk | None. Secret files and the Git settings of the project are replaced by empty files |
| Limits | | Time, memory, processes, output |
| Set in | [`managed-settings.json`](../harness/claude/managed-settings.json), users cannot change it | `sandbox` in the [guard policy](../harness/policy/guard-policy.json) (the most a project can get) and in the project's `.ai-policy.json` |

If box 1 cannot start, Claude Code does not start (`failIfUnavailable`). If box 2 cannot start, the command does not run.

Two commands run outside box 1, because they need something that is not in it. The guard still checks both:

- `haistack-sandbox` needs the container engine. It must be alone on its line, and agents cannot call Docker or Podman directly.
- `git push` needs the user's Git key. The user confirms it. The guard refuses it when the target is not a remote that is
  set up in the project, when a Git hook would run with that key, or when an option could start another program.

## Where each key lives

| Key | Where it is | Who can use it |
| --- | --- | --- |
| Git login (SSH key, token) | The user's own key store, outside both boxes | `git push`, after the user confirms |
| Git signing key | The user's own key store | People. The agent's commits have no signature; the person who merges signs |
| GitLab and other MCP keys | The process of the MCP server, behind the haistack proxy | Only the calls that the policy allows. The model never sees the key |
| Real database logins | GitLab variables: protected, and limited to one environment | Only the approved job on the protected runner. `harden-project.sh` reports a login that other jobs can read |
| Cloud logins | Not on the machine. The pipeline gets one for a short time | The approved deployment job |
| Package registry | No key. Use a registry address that can only download | Both boxes: box 2 gets its packages inside the image |

An allowed host is a way out, whatever its name is. In one incident in Anthropic's article, data left through a host that
was on the list. So `allowedDomains` holds one address that cannot take uploads. GitLab is **not** on it: the agent reaches
GitLab through the MCP proxy.

## Database work

1. **The agent writes the migration and its backout step.** Both are files in the merge request.
2. **It tests them on a throwaway database.** `haistack-sandbox -- ./scripts/verify.sh` starts a new, empty PostgreSQL, runs
   the project's `prepare` commands (migrations, seed data) and then the command. Everything is deleted after the run.
3. **The user of the test database has no drop rights.** `prepare` runs as `migrator`. The agent's command runs as `agent`:
   it can read and change rows, but it cannot drop, change or empty a table.
4. **CI stops a migration that deletes data** (HS-604) until a person who is not the author accepts it.
5. **Only the pipeline touches staging and production.** The job `haistack-migrate-<environment>` waits for the release
   approver (G5). It is the only job that gets the real login.

Turn it on in the project's `.ai-policy.json`:

```json
"sandbox": {
  "image": "registry.example.com/your-group/build:1",
  "database": "postgres:16-alpine",
  "prepare": ["./scripts/migrate.sh", "./scripts/seed.sh"],
  "minutes": 15
}
```

Seed data is made up. Never copy production rows into it (HS-104). An administrator downloads the images once; the sandbox
never does. Only PostgreSQL works today.

## A gate at each stage

| Stage | The boundary (always on, no person needed) | The gate (a person decides) |
| --- | --- | --- |
| Intake | The request is data. An agent cannot accept an issue | **G1** accept |
| Analyze, design | Read-only MCP calls. No approved spec, no merge: CI checks who approved it and when | **G2** spec and **G3** design, before code. A small bug starts from the accepted issue |
| Develop | Both boxes. Read-only keys for data. A time limit for each run | None. The developer who asked reads the draft |
| Test and merge | Tests, secret scan, injection scan, migration check. An agent cannot approve or merge | **G4** merge |
| Release | Real keys exist only in the approved job | **G5** migrations and deployment |
| Always | An audit log of every tool call, MCP call and sandbox run, and a kill switch | **G6** changes to these rules |

"Before code" has two parts. The `develop` skill stops when the approval is missing. That is advice. The hard part is in CI:
code without an approved spec cannot be merged.

## The audit log

The guard writes one line for each tool call, each MCP call and each sandbox run: who, what, which rule, allowed or not. Each
line contains the hash of the line before it, so `haistack-guard audit verify` finds a changed or missing line. The log starts
on the machine. Send it to a place where the user cannot change it ([audit.md](audit.md)).

## Limits, to be honest

- **The settings of box 1 follow the documentation of Claude Code.** We have not tested them on a real Linux or macOS machine
  yet. Test them on yours: ask the agent to read `~/.ssh` and to open a website. Both must fail.
- **Box 1 alone is not enough.** The [Claude Code documentation](https://code.claude.com/docs/en/sandboxing) says that "Bash sandboxing isn't a security boundary":
  who can choose the commands can get around it. Hooks and local MCP servers run outside it. That is why code runs in box 2, and why the logins of the real
  database and the cloud are never on that machine.
- **Box 1 does not exist on native Windows.** Use WSL2. Claude Code does not start with these settings otherwise.
- **Kiro has no box 1 that we can set.** There the guard checks each command, and running code belongs in `haistack-sandbox`.
- **Box 2 is a container, not a virtual machine.** It shares the kernel with the machine. For code that you believe is hostile, use
  a machine that you can throw away. It needs Docker; use Docker's rootless mode where you can.
- **HS-604 looks for patterns** such as `DROP TABLE`. A clever or unusual migration gets past it. The reviewer is the real check.
- **The log shows that a script ran, not what the script did inside.** With no network and no keys, the script can only change its own copy.
- **A `git fetch` from a private repository** needs the Git key too, and it is not on the short list. The user runs it.
