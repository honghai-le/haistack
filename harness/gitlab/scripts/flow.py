#!/usr/bin/env python3
"""Keep the board moving, and show where work waits for people.

    python3 flow.py move   --group my-group --ai-account ai-bot --ai-account flow-bot
    python3 flow.py report --group my-group [--days 30] [--out slop2ship-flow.md]

``move`` saves people from dragging cards. It never decides anything:

* a person approved the phase the card is in  -> the card goes to the next phase;
* the merge request is ready, passed its checks or was merged -> the card follows it;
* the spec changed after the test cases were written -> the test cases go back to "todo".

It works only when its own account is listed as an AI account, so that no label it sets
can ever count as a person's approval (check_mr.py reads the label history again anyway).

``report`` only reads. It says what waits for a person now, what can start now next to the
main work (test cases, acceptance checks), in which phase the work waits
longest (the bottleneck), and gives one number for speed and one for quality.

Needs SLOP2SHIP_FLOW_TOKEN and CI_API_V4_URL. The token needs the Reporter role in the group,
with the scope ``read_api`` for the report and ``api`` to move cards. Standard library only.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from statistics import median
from typing import Any, Dict, Iterator, List, NamedTuple, Optional, Sequence, Set, Tuple

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import board  # noqa: E402
from board import parse_time  # noqa: E402
from check_mr import Api, issue_refs, project_ref, side_tasks  # noqa: E402


class WriteApi(Api):
    """The only GitLab write in the slop2ship scripts: change the labels of one issue."""

    def set_labels(self, project_id: Any, iid: Any, add: Sequence[str], remove: Sequence[str]) -> None:
        body = urllib.parse.urlencode({"add_labels": ",".join(add), "remove_labels": ",".join(remove)}).encode()
        req = urllib.request.Request("%s/projects/%s/issues/%s" % (self.base, project_ref(project_id), iid), data=body,
                                     method="PUT", headers={"PRIVATE-TOKEN": self.token})
        with self.opener(req):
            pass


class Span(NamedTuple):
    phase: str
    status: str
    start: datetime
    end: datetime

    @property
    def hours(self) -> float:
        return (self.end - self.start).total_seconds() / 3600


def name_of(issue: Dict[str, Any]) -> str:
    full = (issue.get("references") or {}).get("full")
    return full or "%s#%s" % (issue.get("project_id"), issue.get("iid"))


def issues(api: Api, group: str, **query: str) -> List[Dict[str, Any]]:
    params = urllib.parse.urlencode(dict({"scope": "all", "per_page": "100"}, **query))
    return api.get("groups/%s/issues?%s" % (project_ref(group), params)) or []


def label_events(api: Api, issue: Dict[str, Any]) -> List[Dict[str, Any]]:
    return api.get("projects/%s/issues/%s/resource_label_events?per_page=100"
                   % (project_ref(issue["project_id"]), issue["iid"])) or []


def current(names: Sequence[str], labels: Sequence[str]) -> Optional[str]:
    """The one label of this kind on the card. None when there is none, or more than one."""
    found = [n for n in names if n in labels]
    return found[0] if len(found) == 1 else None


# --------------------------------------------------------------------------- move

def merge_request_state(api: Api, issue: Dict[str, Any]) -> Optional[str]:
    """mr_ready, mr_passed or mr_merged, from the merge requests whose description names this issue."""
    project, _, iid = name_of(issue).rpartition("#")
    related = api.get("projects/%s/issues/%s/related_merge_requests?per_page=100"
                      % (project_ref(issue["project_id"]), issue["iid"])) or []
    linked = [m for m in related
              if (project, iid) in issue_refs(m.get("description") or "",
                                              ((m.get("references") or {}).get("full") or "").rpartition("!")[0])]
    still_open = [m for m in linked if m.get("state") == "opened"]
    if not still_open:
        return "mr_merged" if any(m.get("state") == "merged" for m in linked) else None
    if any(m.get("draft") for m in still_open):
        return None
    passed = all((m.get("head_pipeline") or m.get("pipeline") or {}).get("status") == "success" for m in still_open)
    return "mr_passed" if passed else "mr_ready"


def next_step(api: Api, kanban: board.Board, issue: Dict[str, Any], ai_accounts: Set[str]) -> Optional[Tuple[str, str, str]]:
    """(phase now, next phase, new status), or None when the card stays where it is."""
    labels = issue.get("labels") or []
    phase = current(kanban.phases, labels)
    if not phase:
        return None
    if any(g["phase"] == phase for g in kanban.gates):
        if kanban.approved not in labels or "approved" not in kanban.moves:
            return None
        history = kanban.replay(label_events(api, issue), ai_accounts)
        target = kanban.next_phase(history, labels, phase) if phase in history.approvals else None
        return (phase, target, kanban.moves["approved"]["status"]) if target else None
    state = merge_request_state(api, issue)
    move = kanban.moves.get(state or "")
    # Only forward: a card that a person moved back stays there until the merge request goes further.
    if not move or kanban.phases.index(move["phase"]) <= kanban.phases.index(phase):
        return None
    return phase, move["phase"], move["status"]


def task_is_old(api: Api, kanban: board.Board, issue: Dict[str, Any], cards: Dict[Tuple[Any, Any], Dict[str, Any]],
                ai_accounts: Set[str]) -> bool:
    """A side task that was written before the approval it needs. Its card must be open."""
    labels = issue.get("labels") or []
    name = current([t["name"] for t in kanban.tasks], labels)
    if not name or "task_old" not in kanban.moves or not kanban.written & set(labels):
        return False
    task = next(t for t in kanban.tasks if t["name"] == name)
    card = cards.get((issue["project_id"], kanban.card_of(task, issue.get("title") or "")))
    if not card:
        return False
    history = kanban.replay(label_events(api, card), ai_accounts)
    state = kanban.task_state(task, history, card.get("labels") or [], labels, label_events(api, issue))
    return state in (board.OLD, board.TOO_EARLY)


def move_cards(api: WriteApi, kanban: board.Board, group: str, ai_accounts: Set[str]) -> int:
    me = str(api.get("user").get("username") or "").lower()
    if me not in ai_accounts:
        print("slop2ship: add @%s to the AI accounts first. Otherwise the labels it sets could count as a person's decision."
              % me)
        return 1
    statuses = [entry["name"] for entry in kanban.data["statuses"]]
    failed = 0
    found = issues(api, group, state="opened")
    cards = {(issue["project_id"], issue["iid"]): issue for issue in found}
    for issue in found:
        try:
            step = next_step(api, kanban, issue, ai_accounts)
            if step:
                now, target, status = step
                old = [l for l in issue["labels"] if l == now or (l in statuses and l != status)]
                api.set_labels(issue["project_id"], issue["iid"], [target, status], old)
                print("moved %s: %s -> %s" % (name_of(issue), now, target))
            elif task_is_old(api, kanban, issue, cards, ai_accounts):
                status = kanban.moves["task_old"]["status"]
                api.set_labels(issue["project_id"], issue["iid"], [status], [l for l in issue["labels"] if l in statuses])
                print("old %s: written before the last approval of its card, so it is %s again" % (name_of(issue), status))
        except Exception as exc:  # noqa: BLE001 - one broken card must not stop the others
            failed += 1
            print("could not move %s: %s: %s" % (name_of(issue), type(exc).__name__, exc))
    return 1 if failed else 0


# --------------------------------------------------------------------------- report

def spans(kanban: board.Board, events: Sequence[Dict[str, Any]], end: datetime) -> Iterator[Span]:
    """How long the card was in each phase and status."""
    statuses = {entry["name"] for entry in kanban.data["statuses"]}
    phase = status = ""
    since: Optional[datetime] = None
    # At the same moment, look at "remove" before "add": GitLab writes both when a scoped label changes.
    for ev in sorted(events, key=lambda e: (str(e.get("created_at") or ""), e.get("action") == "add")):
        label = (ev.get("label") or {}).get("name") or ""
        if label not in statuses and label not in kanban.phases:
            continue
        when = parse_time(ev["created_at"])
        if phase and since and when > since:
            yield Span(phase, status, since, when)
        since = when
        value = label if ev.get("action") == "add" else ""
        if label in statuses:
            status = value if value or status == label else status
        else:
            phase = value if value or phase == label else phase
    if phase and since and end > since:
        yield Span(phase, status, since, end)


def can_start(api: Api, kanban: board.Board, issue: Dict[str, Any], events: Sequence[Dict[str, Any]],
              ai_accounts: Set[str]) -> List[str]:
    """Side tasks that somebody can do now, while the card is in another phase."""
    phase = current(kanban.phases, issue.get("labels") or [])
    if not phase:
        return []
    at = kanban.phases.index(phase)
    say = {board.MISSING: "not started", board.IN_PROGRESS: "not finished", board.OLD: "old: the spec has a newer approval"}
    return ["| %s | %s #%s%s | %s |" % (name_of(issue), task["title"], issue["iid"], number and " (%s)" % number, say[state])
            for task, state, number in side_tasks(api, kanban, issue["project_id"], issue, issue["iid"],
                                                  kanban.replay(events, ai_accounts))
            if state in say and kanban.phases.index(task["needs"]) < at <= kanban.phases.index(task["before"])]


def human(hours: float) -> str:
    return "%.0f h" % hours if hours < 48 else "%.1f days" % (hours / 24)


def report(api: Api, kanban: board.Board, group: str, days: int, ai_accounts: Set[str], now: datetime) -> str:
    since = now - timedelta(days=days)
    stamp = since.strftime("%Y-%m-%dT%H:%M:%SZ")
    cards = issues(api, group, state="opened") + issues(api, group, state="closed", updated_after=stamp)
    waiting: List[Tuple[float, str, str]] = []
    in_phase: Dict[str, List[float]] = {}
    for_people: Dict[str, List[float]] = {}
    lead_times: List[float] = []
    side: List[str] = []
    for issue in cards:
        closed = parse_time(issue["closed_at"]) if issue.get("closed_at") else None
        if not any(l in kanban.phases for l in issue.get("labels") or []) or (closed and closed < since):
            continue
        events = label_events(api, issue)
        history = list(spans(kanban, events, closed or now))
        for phase in {s.phase for s in history}:
            in_phase.setdefault(phase, []).append(sum(s.hours for s in history if s.phase == phase))
            for_people.setdefault(phase, []).append(
                sum(s.hours for s in history if s.phase == phase and s.status == kanban.waiting))
        if closed:
            accepted = [parse_time(e["created_at"]) for e in events if e.get("action") == "add"
                        and (e.get("label") or {}).get("name") == kanban.approved
                        and ((e.get("user") or {}).get("username") or "").lower() not in ai_accounts]
            if accepted and closed > min(accepted):
                lead_times.append((closed - min(accepted)).total_seconds() / 3600)
            continue
        if history and history[-1].status == kanban.waiting:
            waiting.append((history[-1].hours, name_of(issue), history[-1].phase))
        side += can_start(api, kanban, issue, events, ai_accounts)
    merged = [m for m in api.get("groups/%s/merge_requests?%s" % (project_ref(group), urllib.parse.urlencode(
        {"scope": "all", "state": "merged", "updated_after": stamp, "per_page": 100}))) or []
        if m.get("merged_at") and parse_time(m["merged_at"]) >= since]
    reverts = [m for m in merged if str(m.get("title") or "").startswith('Revert "')]

    out = ["# Flow report: %s, last %d days" % (group, days), "", "## Waiting for a person now", ""]
    if waiting:
        out += ["| Card | Phase | Waiting for |", "| --- | --- | --- |"]
        out += ["| %s | `%s` | %s |" % (card, phase, human(hours)) for hours, card, phase in sorted(waiting, reverse=True)]
    else:
        out.append("Nothing.")
    if side:
        out += ["", "## Can start now, next to the main work", "", "| Card | Task | State |", "| --- | --- | --- |"] + side
    out += ["", "## Where the time goes", "", "| Phase | Cards | Median time in the phase | Of that, waiting for a person |",
            "| --- | --- | --- | --- |"]
    for phase in kanban.phases:
        if phase in in_phase:
            out.append("| `%s` | %d | %s | %s |" % (phase, len(in_phase[phase]), human(median(in_phase[phase])),
                                                    human(median(for_people[phase]))))
    total = {phase: sum(hours) for phase, hours in for_people.items()}
    slowest = max(total, key=lambda p: total[p]) if total else ""
    if slowest and total[slowest] >= 1:  # less than an hour is not a bottleneck
        out += ["", "**Bottleneck:** `%s`. Cards waited there %s for a person, all together. Fix this one first."
                % (slowest, human(total[slowest]))]
    out += ["", "## Speed and quality", "",
            "- **Speed:** %s" % ("%s from accepted to closed (median of %d cards)" % (human(median(lead_times)), len(lead_times))
                                 if lead_times else "no accepted card was closed"),
            "- **Quality:** %s" % ("%d of %d merged merge requests were reverts (%.0f%%)"
                                   % (len(reverts), len(merged), 100 * len(reverts) / len(merged))
                                   if merged else "nothing was merged"), ""]
    return "\n".join(out)


def main(argv: Optional[Sequence[str]] = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("mode", choices=["move", "report"])
    p.add_argument("--group", required=True)
    p.add_argument("--days", type=int, default=30)
    p.add_argument("--labels", help="labels.json (default: the slop2ship board labels)")
    p.add_argument("--ai-account", action="append",
                   default=[a for a in os.environ.get("SLOP2SHIP_AI_ACCOUNTS", "").split(",") if a])
    p.add_argument("--out", default="slop2ship-flow.md")
    args = p.parse_args(argv)
    token, base = os.environ.get("SLOP2SHIP_FLOW_TOKEN", ""), os.environ.get("CI_API_V4_URL", "")
    if not token or not base:
        print("slop2ship: set SLOP2SHIP_FLOW_TOKEN and CI_API_V4_URL")
        return 1
    kanban = board.load(args.labels)
    ai_accounts = {a.strip().lower() for a in args.ai_account if a.strip()}
    if args.mode == "move":
        return move_cards(WriteApi(base, token), kanban, args.group, ai_accounts)
    text = report(Api(base, token), kanban, args.group, args.days, ai_accounts, datetime.now(timezone.utc))
    with open(args.out, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
