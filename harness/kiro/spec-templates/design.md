# Design: <short name>

## Summary

<The change in a few sentences.>

## Where the change goes

| File or module | Change | Why |
|---|---|---|
| `<path>` | <what changes> | <reason> |

Patterns to follow (HS-401): <links to existing code that does the same kind of thing>.

## Data and interfaces

- **API changes:** <none | endpoint, request, response, compatibility>
- **Data changes:** <none | tables, fields, migration and backout step (HS-603)>
- **Infrastructure changes:** <none | CDK constructs; a human reviews the `cdk diff` (HS-304)>
- **New dependencies:** <none | package, version, why, available in the internal registry (HS-305)>

## Alternatives

- <alternative> — rejected because <reason>

## Risks and rollout

- **Risk:** <what can go wrong> — **mitigation:** <feature flag, limit, monitor>
- **Rollback:** <exact step>
- **Checks after release:** <dashboard, query or smoke test and the expected value>
