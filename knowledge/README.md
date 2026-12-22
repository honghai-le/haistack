# Knowledge base kit

Templates and a checker for the knowledge base that the `knowledge` MCP serves to AI tools.
Copy this folder into its own GitLab repository. See `docs/knowledge.md` for the why.

| Path | What |
| --- | --- |
| `import_knowledge.py` | Turns documents and tables you already have into pages. See `docs/knowledge.md` |
| `templates/service.md` | One page per service |
| `templates/process.md` | How we do something today: steps, who, how long, what it waits for |
| `templates/data.md` | What a table means. Never its rows |
| `templates/decision.md` | Architecture and business decisions |
| `templates/glossary.md` | Business words and their names in the code |
| `templates/runbook.md` | What to do when something goes wrong |
| `check_knowledge.py` | CI check: front matter, classification, review dates, no secrets or e-mail addresses |

Every page starts with:

```yaml
---
title: Billing service
type: service            # service | process | data | decision | glossary | runbook | lesson
owner: team-billing      # GitLab group or username
classification: internal # public | internal
review_by: 2027-06-30
---
```

Import what you have:

```bash
python3 import_knowledge.py ./company-documents ./knowledge-base --owner team-ops --classification internal --dry-run
```

`import_knowledge.py` needs the guard (`guard/haistack_guard`) next to this folder, to find secrets and hidden instructions. Run it from a copy of
haistack.

CI job for the knowledge repository:

```yaml
knowledge-check:
  stage: test
  script:
    - python3 check_knowledge.py .
```

Lessons from the lab use `lab/templates/lesson.md` and go in `lessons/`.
