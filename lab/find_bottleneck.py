#!/usr/bin/env python3
"""What is the bottleneck in our software development, and how can we resolve it?

    python3 lab/find_bottleneck.py work-items.csv [--map "Code review=review"] [--out bottleneck.md]
    python3 lab/find_bottleneck.py --stage review      # you know the stage already, for example from the flow report

work-items.csv has one row for each piece of work, and one column for each step, in order. In a cell is the
date when the work ENTERED that step (2026-01-31, or 2026-01-31T14:00). Leave the cell empty when the step
was skipped or not reached yet. The first column is a name or number, the last column is "done":

    item,intake,develop,waiting for review,review,release,done
    A-1,2026-01-05,2026-01-07,2026-01-09,2026-01-16,2026-01-16,2026-01-19

Take the dates from any tool that keeps them, or write ten rows from memory. Give the steps your own names
and say with --map which slop2ship stage they are: intake, analyze, design, develop, qa, review, release.
A column "waiting for X" counts for step X, as time in which nobody worked.

The numbers come from your dates. The causes and fixes come from lab/bottlenecks.json: they are questions to
check, not findings. The "bottleneck" skill checks them against your own knowledge pages. People decide.

Python 3.9+, standard library only.
"""
import argparse
import csv
import datetime
import json
import os
import re
import sys
from statistics import median
from typing import Any, Dict, List, NamedTuple, Optional, Sequence, Tuple

PLAYBOOK = os.path.join(os.path.dirname(os.path.abspath(__file__)), "bottlenecks.json")
FEW = 10


class InputError(Exception):
    """The table cannot be used. The message says what to change."""


class Step(NamedTuple):
    name: str      # the company's own word
    waiting: bool


class Stay(NamedTuple):
    """One piece of work in one step."""
    item: str
    step: Step
    days: float
    left: bool


def load_playbook(path: str = PLAYBOOK) -> Dict[str, List[Dict[str, str]]]:
    with open(path, encoding="utf-8") as f:
        stages: Dict[str, List[Dict[str, str]]] = json.load(f)["stages"]
    return stages


def clean(text: str) -> str:
    """Names come from a file that other people wrote: no Markdown, one line, short."""
    return re.sub(r"[^\w.,/#&()+-]+", " ", text).strip()[:60] or "?"


def parse_date(text: str, where: str) -> Optional[datetime.datetime]:
    if not text.strip():
        return None
    try:
        when = datetime.datetime.fromisoformat(text.strip().replace("Z", "+00:00"))
    except ValueError:
        raise InputError("%s: %r is not a date like 2026-01-31" % (where, clean(text)))
    return when.astimezone(datetime.timezone.utc).replace(tzinfo=None) if when.tzinfo else when


def read_items(path: str, now: datetime.datetime) -> Tuple[List[Step], List[Stay], int, List[str]]:
    """(steps in order, stays, number of items used, problems)"""
    with open(path, encoding="utf-8-sig", newline="") as f:
        head = f.readline()
        f.seek(0)
        rows = [r for r in csv.reader(f, delimiter=max(",;\t", key=head.count)) if any(c.strip() for c in r)]
    if not rows or len(rows[0]) < 3 or rows[0][-1].strip().lower() != "done":
        raise InputError('the first line must be: a name for the work, your steps in order, and "done" at the end')
    steps = []
    for title in rows[0][1:-1]:
        waiting = re.match(r"(?i)\s*waiting for\s+(.+)", title)
        steps.append(Step(clean(waiting.group(1) if waiting else title), bool(waiting)))
    if len(set(steps)) != len(steps):
        raise InputError("two columns have the same name")
    stays: List[Stay] = []
    problems: List[str] = []
    used = 0
    for number, row in enumerate(rows[1:], 2):
        item = clean(row[0])
        cells = (row[1:] + [""] * len(steps))[:len(steps) + 1] if len(row) <= len(steps) + 2 else None
        if cells is None:
            raise InputError("line %d has more cells than the first line" % number)
        dates = [parse_date(c, "line %d" % number) for c in cells]
        entered = [(step, d) for step, d in zip(steps, dates) if d]
        done = dates[-1]
        times = [d for _, d in entered] + [done or now]
        if not entered:
            problems.append("%s has no dates" % item)
            continue
        if any(a > b for a, b in zip(times, times[1:])):
            problems.append("%s goes back in time. One row can show each step only once" % item)
            continue
        used += 1
        for i, (step, start) in enumerate(entered):
            last = i == len(entered) - 1
            stays.append(Stay(item, step, (times[i + 1] - start).total_seconds() / 86400, bool(done) or not last))
    return steps, stays, used, problems


def days(value: float) -> str:
    return "%.0f h" % (value * 24) if value < 1 else "%.1f days" % value


def fixes(stage: str, playbook: Dict[str, List[Dict[str, str]]]) -> List[str]:
    out = ["| Possible cause | How to check it | What helps | Uses |", "| --- | --- | --- | --- |"]
    out += ["| %(cause)s | %(check)s | %(fix)s | %(uses)s |" % entry for entry in playbook[stage]]
    return out + ["", "These are questions to check, not findings. Look for each one in your own process pages, or ask the people who do "
                      "the work. The `bottleneck` skill does the first round for you.", "",
                  "Never fix a bottleneck by taking away the person who decides. Take away the waiting before the decision."]


def report(steps: Sequence[Step], stays: Sequence[Stay], used: int, problems: Sequence[str], mapping: Dict[str, str],
           playbook: Dict[str, List[Dict[str, str]]]) -> str:
    names = list(dict.fromkeys(s.name for s in steps))
    total = sum(s.days for s in stays)
    if not used or total <= 0:
        raise InputError("no row with usable dates")
    spent = {n: sum(s.days for s in stays if s.step.name == n) for n in names}
    waited = {n: sum(s.days for s in stays if s.step.name == n and s.step.waiting) for n in names}
    ranked = sorted(names, key=lambda n: spent[n], reverse=True)
    top = ranked[0]
    close = [n for n in ranked[1:] if spent[n] >= 0.8 * spent[top]]
    measured_waiting = {s.name for s in steps if s.waiting}

    out = ["# What is the bottleneck, and how can we resolve it?", "", "## Answer", "",
           "**The bottleneck is `%s`.** %.0f%% of all time is spent there." % (top, 100 * spent[top] / total)]
    if top in measured_waiting:
        out.append("%.0f%% of that is waiting: nobody works on it." % (100 * waited[top] / spent[top]))
    else:
        out.append("Your table does not say how much of it is waiting. Add a column `waiting for %s` to see that." % top)
    if close:
        out.append("It is close: %s takes almost as long. Look at both." % " and ".join("`%s`" % n for n in close))
    if used < FEW:
        out.append("**Weak evidence:** only %d pieces of work. Ask the team if this fits what they see." % used)
    out += ["", "## Where the time goes", "", "| Step | Stage | Work items | Median time | Share of all time | Of that, waiting | In it now |",
            "| --- | --- | --- | --- | --- | --- | --- |"]
    for n in names:
        per_item: Dict[str, float] = {}
        for i, s in enumerate(stays):
            if s.step.name == n:
                per_item[s.item] = per_item.get(s.item, 0) + s.days
        out.append("| %s | %s | %d | %s | %.0f%% | %s | %d |" % (
            n, mapping.get(n, "not mapped"), len(per_item), days(median(per_item.values())) if per_item else "-", 100 * spent[n] / total,
            "%.0f%%" % (100 * waited[n] / spent[n]) if n in measured_waiting and spent[n] else "not measured",
            len({s.item for s in stays if s.step.name == n and not s.left})))
    out += ["", "%d pieces of work. Calendar days, so weekends count." % used]
    out += ["- Not used: %s" % p for p in problems[:10]]
    if len(problems) > 10:
        out.append("- And %d more rows that could not be used" % (len(problems) - 10))
    out += ["", "## How to resolve it", ""]
    if top in mapping:
        out += fixes(mapping[top], playbook)
    else:
        out.append("slop2ship does not know the step `%s`. Run again with `--map \"%s=STAGE\"`, where STAGE is one of: %s."
                   % (top, top, ", ".join(playbook)))
    out += ["", "## Next", "", "1. Choose **one** cause and one fix. A person decides, and writes down the number to beat: %s now takes a median of %s."
            % (top, days(median([sum(s.days for s in stays if s.step.name == top and s.item == item)
                                 for item in dict.fromkeys(s.item for s in stays if s.step.name == top)]))),
            "2. Try it with one team.", "3. Measure again with new work items. The bottleneck moves when you fix it, so look at the whole table again.", ""]
    return "\n".join(out)


def main(argv: Optional[Sequence[str]] = None) -> int:
    playbook = load_playbook()
    p = argparse.ArgumentParser(description="Find the bottleneck in your software development, and what can resolve it.")
    p.add_argument("table", nargs="?", help="CSV file: one row for each piece of work, one date column for each step")
    p.add_argument("--map", action="append", default=[], metavar="STEP=STAGE", help="your step name and the slop2ship stage it is")
    p.add_argument("--stage", choices=list(playbook), help="only show causes and fixes for this stage")
    p.add_argument("--out", help="also write the report to this file")
    args = p.parse_args(argv)
    if bool(args.table) == bool(args.stage):
        p.error("give a table, or --stage")
    if args.stage:
        text = "\n".join(["# How to resolve a bottleneck in `%s`" % args.stage, ""] + fixes(args.stage, playbook) + [""])
    else:
        try:
            steps, stays, used, problems = read_items(args.table, datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None))
            names = {s.name.lower(): s.name for s in steps}
            mapping = {names[stage]: stage for stage in playbook if stage in names}
            for entry in args.map:
                step, _, stage = entry.rpartition("=")
                if clean(step).lower() not in names or stage.strip().lower() not in playbook:
                    raise InputError("--map %r: use a step from the table (%s) and a stage (%s)"
                                     % (entry, ", ".join(names.values()), ", ".join(playbook)))
                mapping[names[clean(step).lower()]] = stage.strip().lower()
            text = report(steps, stays, used, problems, mapping, playbook)
        except (InputError, OSError, UnicodeDecodeError) as exc:
            print("slop2ship: %s" % exc)
            return 1
    if args.out:
        with open(args.out, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
    print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
