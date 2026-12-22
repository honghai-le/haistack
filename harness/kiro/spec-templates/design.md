# Design: <short name>

- **Issue:** <link> — **spec approved by:** <name>
- **Status:** draft | in review | approved by <name> on <date>

## Summary

<The change in a few sentences.>

## Options

| Option | How it works | Good | Bad |
|---|---|---|---|
| A. <smallest change> | <one or two sentences> | <...> | <...> |
| B. <alternative> | <one or two sentences> | <...> | <...> |

**Recommended:** <A or B> because <reason>.

## Diagram

```mermaid
flowchart LR
  user[User] --> api[API]
  api --> service[Changed service]
  service --> db[(Database)]
```

## Where the change goes

| File or module | Change | Why |
|---|---|---|
| `<path>` | <what changes> | <reason> |

Patterns to follow (HS-401): <links to existing code that does the same kind of thing>.

## Data and interfaces

- **API changes:** <none | endpoint, request, response, compatibility, who calls it>
- **Data changes:** <none | tables, fields, migration and backout step (HS-603)>
- **Infrastructure changes:** <none | CDK constructs, permissions, network, monthly cost; a human reviews the `cdk diff` (HS-304)>
- **New dependencies:** <none | package, version, why, available in the internal registry (HS-305)>

## Security and data protection

- **Who may do what:** <roles and permissions that change>
- **Data:** <data class, where it is stored, who can read it, what is logged>
- **New entry points:** <none | endpoints, queues, files, and how input is checked>
- **What an attacker could try:** <misuse> — <what stops it>

## When things go wrong

- **<dependency> is slow or down:** <what the user sees, timeout, retry>
- **Bad or repeated input:** <what happens>

## Rollout

- **Steps:** <feature flag, order of deployment>
- **Checks after release:** <dashboard, query or smoke test and the expected value>
- **Rollback:** <exact step>

## Review checklist

The author fills in the answer and the evidence. The reviewer decides.

| Question | Answer | Evidence |
|---|---|---|
| Does the design meet every acceptance criterion? | <yes / no / not sure> | <AC to section> |
| Is there a simpler option? | | |
| Does it follow the patterns and earlier decisions (ADRs)? | | |
| Do other teams or services have to change? | | |
| Are permissions as small as possible? | | |
| Does data stay inside approved services (HS-102)? | | |
| Can it be tested without production data (HS-104)? | | |
| Can it be rolled back, data included? | | |
| Is the cost acceptable? | | |

## Not checked

- <what nobody has verified yet>
