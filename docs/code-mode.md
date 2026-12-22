# Code mode (direction)

> **Status:** the limits are built, the bridge is not. haistack can run a script in a sandbox, and the MCP proxy can hold a script to
> read-only calls. The part that lets the script *in* the sandbox call your MCP servers does not exist yet. Until then the model
> calls MCP tools one by one ([mcp.md](mcp.md)).

## The idea

Today every tool result goes into the model's context. To find 5 late orders in 10,000, the model reads 10,000.

In code mode the model does not call the tools itself. It gets the same MCP servers as a small code library, writes one
script, and a sandbox runs it. The script reads the 10,000 orders, keeps the 5, and only those 5 come back.

```mermaid
flowchart LR
  M[Model] -->|1 script| R[haistack-sandbox<br/>no network, no keys, time limit]
  R -->|2 each call| P[MCP proxy, code mode<br/>policy, pins, limits, log]
  P -->|3 read-only calls| S[Your MCP servers<br/>unchanged]
  S -->|4 full result| P
  P -->|5| R
  R -->|6 short answer: cleaned and limited in size| M
```

- **Companies keep their MCP servers.** Nothing changes on the server. haistack makes the library from the tool list that a
  person already reviewed and pinned.
- **Large company data stays out of the context.** It stays in the sandbox and is deleted with it.
- **Fewer tokens.** Anthropic gives one example that went from 150,000 to 2,000 tokens. That is their example, not a
  promise. We will measure our own.

## The catch: a script can chain calls that nobody reviewed

With single calls, a person can look at each one. A script can make 500 calls in a loop, and use the answer of one call as
the input of the next. So **"read-only" must be true because the sandbox makes it true**, not because the prompt asks for
it. The script is written by a model that may have read a hidden instruction. We treat it as hostile code.

| What a script could try | What stops it, outside the model | Built? |
| --- | --- | --- |
| Call a tool that writes | The proxy checks **every** call against the policy, not once for each script | Yes |
| Call a tool that asks a person first | Denied in code mode. Nobody can review a loop. The script returns a proposal, and the model makes one normal call that a person confirms | Yes |
| Call a tool that nobody reviewed, or one that changed | The proxy checks the pin on every call | Yes |
| Use a tool that sounds read-only but writes, such as `get_or_create_user` | A name is not proof. Code mode starts only for a server with `"read_only_key": true`: a person checked that its key cannot write, so the server refuses too | Yes. The check of the key is a person's work |
| Use the internet, or read files and keys on the machine | `haistack-sandbox`: no network, no home folder, no keys ([containment.md](containment.md)) | Yes |
| Run forever, or make thousands of calls | Time limit for the sandbox, limit for time and number of calls in the proxy | Yes |
| Return everything to the model | The size of the output is limited. The guard removes secrets and looks for hidden instructions, as for every tool result | Yes |
| Hide what it did | The audit log has every sandbox run and every MCP call. The kill switch stops both | Yes. The text of the script is not kept yet |
| Send data from one server out through another, for example inside a search text | A script names its servers before it starts. Servers with company data and servers outside the company never run in the same script | **No.** The policy has no field for this yet |

**The Bash sandbox of Claude Code is not enough for this.** Its documentation says it "isn't a security boundary", and that
local MCP servers run outside it. That is why scripts get their own container, thrown away afterwards.

## Try the limits today

```bash
haistack-sandbox -- python3 scripts/late_orders.py            # a script on files in the project, without MCP
haistack-guard mcp-proxy --server orders --code-mode -- /opt/haistack/mcp/bin/orders-mcp
```

The second command is the proxy as a script would see it: only read-only calls, at most `max_calls` and `max_seconds`
(`code_mode` in the guard policy).

## Next steps

Each step ends with a decision by the harness owners (G6). We stop if a step does not show its result.

| Step | What | Go on when |
| --- | --- | --- |
| 1 | The bridge: one socket from the sandbox to the proxy, and the code library made from the pinned tool list. **One** server, test data | A hostile script cannot reach the network, a file outside its folder, a key or a write |
| 2 | Mark each server as "company data" or "outside the company". Keep the script text in the audit log | A script that wants both kinds is refused |
| 3 | Try it on one real question with large data, next to the normal way | Fewer tokens **and** the same answer. If not, keep single calls |
| 4 | More servers, one at a time | Every server has a read-only key and an owner |

## When not to use it

A few calls with small answers do not need a script. Single calls are easier to read, and a person can confirm each one.
Everything that writes stays a single call with a person who confirms it.

## Open questions

- Python or TypeScript for the library? haistack needs Python already. The two articles below use TypeScript.
- Should names and e-mail addresses be replaced by placeholders before the answer goes to the model?

## Sources

- Anthropic, [Code execution with MCP](https://www.anthropic.com/engineering/code-execution-with-mcp) (2025): the idea, the
  token example, and the need for a sandbox, limits and monitoring.
- Cloudflare, [Code Mode: the better way to use MCP](https://blog.cloudflare.com/code-mode/) (2025): no internet in the
  sandbox, and the keys stay with the part that forwards the calls.
- Claude Code, [Sandboxing](https://code.claude.com/docs/en/sandboxing): what its Bash sandbox covers.

Neither article says how to keep scripts read-only. The table above is our own design.
