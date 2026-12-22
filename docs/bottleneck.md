# Find the bottleneck, then fix it

**What is the bottleneck in our software development, and how can we resolve it?** Start with this question, before you install
anything big. slop2ship answers it from two things that a company already has: its dates, and its own documents.

It works for a small company that wants to know where to begin, and for a forward deployed engineer who has to understand a new
customer in the first days.

```mermaid
flowchart LR
  I[1 Import<br/>your documents] --> K[(Knowledge pages)]
  M[2 Measure<br/>your dates] --> F[3 Find the cause<br/>numbers + pages]
  K --> F
  F -->|a person decides| R[4 Fix one thing]
  R --> M
```

## 1. Import what the company already knows

```bash
python3 knowledge/import_knowledge.py ./company-documents ./knowledge-base --owner team-ops --classification internal --dry-run
```

It reads Word, HTML, Markdown, text and CSV files and writes one knowledge page for each. Take away `--dry-run` when the list looks right.

| Company | Bring |
| --- | --- |
| IT or software company | Deployment steps, engineering rules, runbooks, release checklists, notes from incidents |
| Manufacturing company that starts to build software | How the plant works, shift handover, what the machines report, tables with downtime or orders |

- **Tables stay at home.** From a CSV file only the shape goes into the page: column names, kind of value, number of rows. Never a row.
- **A file with a password or a key is refused.** So is a text that gives orders to an AI tool, until a person has read it.
- **E-mail addresses are taken out.** Names of people are not. Read the pages for them.
- **Confidential documents do not belong here.** Every AI session can read these pages.

The pages are a proposal. The owner reads them, corrects them and brings them in with a merge request. Then the agents use
them in every stage, not only here. More in [knowledge.md](knowledge.md).

## 2. Measure where the time goes

Make a table with one row for each piece of work and the date when it **entered** each step. Use your own names for the steps.
Ten rows are enough to begin.

```text
item,intake,build,waiting for code review,code review,test,deploy,done
A-1,2026-09-01,2026-09-02,2026-09-04,2026-09-10,2026-09-10,2026-09-11,2026-09-14
```

```bash
python3 lab/find_bottleneck.py lab/examples/work-items.csv --map "code review=review" --map "build=develop" \
  --map "test=qa" --map "deploy=release"
```

The answer for this example with made-up data:

> **The bottleneck is `code review`.** 42% of all time is spent there. 91% of that is waiting: nobody works on it.

Below it are the time for each step and a list of possible causes with a way to check each one. No dates? The tool also works
with `--stage review` alone, when you know the place already.

If the team uses the slop2ship board, you do not need a table: the weekly `flow` report measures the same thing
([board.md](board.md#let-the-cards-move-themselves)).

## 3. Find the cause

Start the skill in Claude Code: `/slop2ship:bottleneck`. It takes the numbers from step 2, looks for each possible cause in the pages
from step 1, and answers on one page: the bottleneck, the cause with its source, two or three ways to fix it, and one recommendation.
What it cannot prove, it calls a guess.

## 4. Fix one thing, and measure again

A person chooses. Write down the number to beat, try it with one team, and measure again after a few weeks. The bottleneck moves
when you fix it. When coding gets faster, it often moves to the review, so look at the whole table again.

| Often the bottleneck | What helps | In slop2ship |
| --- | --- | --- |
| Unclear requests | AI drafts the acceptance criteria, one person accepts | `intake` skill, G1 |
| Knowledge in one head | Import documents, write the answers down once | `import_knowledge.py`, `analyze` skill |
| Tests by hand | One command that checks everything. AI runs it until it passes | `verify.sh`, `ship-sandbox`, `qa` skill |
| Waiting for a reviewer | Small changes, facts ready, a short path for small bugs | `mr-manager` skill, [two paths](lifecycle.md#two-paths-so-that-small-work-stays-small) |
| Releases by hand | Turn the document into a pipeline job. A person still approves | `release` skill, G5 |

The full list is in [`lab/bottlenecks.json`](../lab/bottlenecks.json). Add what you learn.

## Limits

- **The numbers show where work waits, not why.** The causes are questions to check with the people who do the work.
- **Dates are only as good as the people who set them.** A card that nobody moved looks like work that waits.
- **The table counts calendar days**, so weekends and holidays are in it.
- **Measure steps, never people.** The table has no column for names, on purpose.
- PDF and Excel files are not read. Save them as Word, text or CSV first.
