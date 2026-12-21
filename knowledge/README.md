# Knowledge base kit

Templates and a checker for the knowledge base that the `knowledge` MCP serves to AI tools.
Copy this folder into its own GitLab repository. See `docs/knowledge.md` for the why.

| Path | What |
| --- | --- |
| `templates/service.md` | One page per service |
| `templates/decision.md` | Architecture and business decisions |
| `templates/glossary.md` | Business words and their names in the code |
| `templates/runbook.md` | What to do when something goes wrong |
| `check_knowledge.py` | CI check: front matter, classification, review dates, no secrets or e-mail addresses |

Every page starts with:

```yaml
---
title: Billing service
type: service            # service | decision | glossary | runbook | lesson
owner: team-billing      # GitLab group or username
classification: internal # public | internal
review_by: 2027-06-30
---
```

CI job for the knowledge repository:

```yaml
knowledge-check:
  stage: test
  script:
    - python3 check_knowledge.py .
```

Lessons from the lab use `lab/templates/lesson.md` and go in `lessons/`.
