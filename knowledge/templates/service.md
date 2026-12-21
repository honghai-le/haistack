---
title: <Service name>
type: service
owner: <gitlab-group>
classification: internal
review_by: <yyyy-mm-dd, at most 6 months ahead>
---

# <Service name>

## What it does

<Two or three sentences in business words: who uses it and for what.>

## Code and owners

- Repositories: <group/project>, <group/project>
- Owners (CODEOWNERS): <gitlab-group>
- On-call: <rotation name, not a phone number>

## How it fits

- Calls: <service> (<why>), <service> (<why>)
- Called by: <service>, <service>
- Data it keeps: <kinds of data and their classification; never real records>

## Rules an AI change must follow here

- <For example: "Money amounts are integers in cents. Never use floats.">
- <For example: "Every new endpoint needs the tenant check from lib/tenant.ts.">

## Tests and release

- Verify: `scripts/verify.sh` (what it runs here, and how long it takes)
- Release: <environments, who approves the deploy, how to roll back>

## Known traps

- <Things that surprised people before, with a link to the failure record or incident.>
