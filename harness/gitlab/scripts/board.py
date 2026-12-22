"""The GitLab board labels (rulebook/labels.json) and the decisions people made with them.

A person approves a phase by setting the approved status while the card is in that
phase. Scoped labels replace each other, so the approval label is gone once the card
moves on. GitLab keeps every label event, so this module replays the events instead of
looking at the labels an issue has now.

An approval counts only when

* a person set it, not an AI account;
* it was set while the card was in that phase (a status left over from the phase before
  does not count);
* nobody took it off while the card was still in that phase;
* the card did not go back to that phase, or to an earlier one, afterwards.

There are two paths. Small types of work (path "short") need no approval in the phases that
a gate marks "full_path_only", unless a person put the card in that phase or the change
touches a critical file.

Standard library only.
"""
from __future__ import annotations

import itertools
import json
import os
import re
from typing import Any, Dict, List, NamedTuple, Optional, Sequence, Set, Tuple

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
LABELS = os.path.join(ROOT, "rulebook", "labels.json")
OVERRIDE_PREFIX = "haistack-override-"
KINDS = ("phases", "statuses", "types")
MOVES = ("approved", "mr_ready", "mr_passed", "mr_merged")


class BoardError(Exception):
    pass


class Approval(NamedTuple):
    who: str
    step: int


class History:
    def __init__(self) -> None:
        self.approvals: Dict[str, Approval] = {}
        self.entered: Set[str] = set()
        self.types: Dict[str, Approval] = {}
        self.reasons: Dict[str, str] = {}


def scope(label: str) -> str:
    """'phase::design' -> 'phase::' (GitLab uses the part before the last '::')."""
    return label.rpartition("::")[0] + "::"


class Board:
    def __init__(self, data: Dict[str, Any]) -> None:
        self.data = data
        problems = self._problems(data)
        if problems:
            raise BoardError("label file problems:\n  " + "\n  ".join(problems))
        self.labels: List[Dict[str, Any]] = [entry for kind in KINDS for entry in data[kind]]
        self.names = [entry["name"] for entry in self.labels]
        self.phases = [entry["name"] for entry in data["phases"]]
        self.types = {entry["name"]: entry for entry in data["types"]}
        self.scopes = tuple(scope(data[kind][0]["name"]) for kind in KINDS)
        self.approved: str = data["approved_status"]
        self.waiting: str = data["waiting_status"]
        self.gates: List[Dict[str, Any]] = data["gates"]
        self.moves: Dict[str, Dict[str, Any]] = {m["when"]: m for m in data.get("moves") or []}
        self.person_only = [entry["name"] for entry in self.labels if entry["set_by"] == "person"]

    @staticmethod
    def _problems(data: Dict[str, Any]) -> List[str]:
        out: List[str] = []
        if data.get("schema") != 1:
            return ["schema must be 1"]
        seen: Set[str] = set()
        for kind in KINDS:
            entries = data.get(kind) or []
            if not entries:
                out.append("%s: must not be empty" % kind)
            for entry in entries:
                name = entry.get("name") or ""
                if not re.fullmatch(r"[^,~\"'\r\n\t]*[^,~\"'\s:]::[^,~\"'\s:](?:[^,~\"'\r\n\t]*[^,~\"'\s])?", name):
                    out.append("%s: %r is not a scoped label (key::value, no commas or quotes)" % (kind, name))
                if name in seen:
                    out.append("%s: used twice" % name)
                seen.add(name)
                if entry.get("set_by") not in ("person", "anyone"):
                    out.append("%s: set_by must be person or anyone" % name)
                if not entry.get("description") or not re.fullmatch(r"#[0-9a-fA-F]{6}", entry.get("color") or ""):
                    out.append("%s: needs a description and a color like #1f75cb" % name)
                if kind == "types" and entry.get("path") not in ("full", "short"):
                    out.append("%s: path must be full or short" % name)
            if len({scope(e.get("name") or "") for e in entries}) > 1:
                out.append("%s: every label must have the same key before '::'" % kind)
        approved = [e for e in data.get("statuses") or [] if e.get("name") == data.get("approved_status")]
        if not approved:
            out.append("approved_status must be one of the statuses")
        elif approved[0].get("set_by") != "person":
            out.append("the approved status must have set_by person")
        statuses = {e.get("name"): e.get("set_by") for e in data.get("statuses") or []}
        if data.get("waiting_status") not in statuses:
            out.append("waiting_status must be one of the statuses")
        phases = [e.get("name") for e in data.get("phases") or []]
        gates = data.get("gates") or []
        if not gates:
            out.append("gates must not be empty")
        for gate in gates:
            if gate.get("phase") not in phases or not gate.get("id") or not gate.get("title"):
                out.append("gate %s: needs an id, a title and one of the phases" % gate.get("id"))
        for move in data.get("moves") or []:
            if move.get("when") not in MOVES or (move.get("when") != "approved" and move.get("phase") not in phases):
                out.append("move %s: when must be one of %s, with one of the phases" % (move.get("when"), ", ".join(MOVES)))
            if statuses.get(move.get("status")) != "anyone":
                out.append("move %s: status must be a status that is not a person's decision" % move.get("when"))
        return out

    def person_only_regex(self) -> str:
        """Matches with or without text before the name, because ``-lstatus::x`` is a flag and a label."""
        names = "|".join(re.escape(n).replace("\\-", "-").replace("\\ ", " ") for n in self.person_only)
        return r"(?i)(?:%s)(?![\w-])|%s" % (names, OVERRIDE_PREFIX)

    def is_board_label(self, name: str) -> bool:
        return name.startswith(self.scopes)

    # ------------------------------------------------------------------ history

    def replay(self, events: Sequence[Dict[str, Any]], ai_accounts: Set[str]) -> History:
        h = History()
        phase: Optional[str] = None
        rows = [(str(e.get("created_at") or ""), e.get("id") or 0, ((e.get("user") or {}).get("username") or ""),
                 e.get("action"), ((e.get("label") or {}).get("name") or "")) for e in events]
        # GitLab gives all label changes of one edit the same time, so one edit is one step.
        for step, (_, edit) in enumerate(itertools.groupby(sorted(rows), key=lambda r: (r[0], r[2]))):
            changes = list(edit)
            who = changes[0][2]
            is_ai = not who or who.lower() in ai_accounts
            added = {name for _, _, _, action, name in changes if action == "add"}
            removed = {name for _, _, _, action, name in changes if action == "remove"}
            for name in added & set(self.types):
                h.types[name] = Approval("" if is_ai else who, step)
            moved = [p for p in self.phases if p in added]
            if moved:
                phase = moved[-1]
                h.entered.add(phase)
                for later in self.phases[self.phases.index(phase):]:
                    if h.approvals.pop(later, None):
                        h.reasons[later] = "the card went back to %s after the approval, so it needs a new one" % phase
            elif phase in removed:
                phase = None
            if self.approved in added:
                if phase is None:
                    continue
                if is_ai:
                    h.reasons[phase] = "%s was set by the AI account @%s, which does not count" % (self.approved, who)
                else:
                    h.approvals[phase] = Approval(who, step)
            elif self.approved in removed and not moved and phase and h.approvals.pop(phase, None):
                h.reasons[phase] = ("@%s took %s off while the card was still in %s. To move a card on, change the "
                                    "phase first, or both in one edit" % (who, self.approved, phase))
        return h

    def short_path(self, h: History, labels: Sequence[str], phase: str) -> Optional[str]:
        """The type label that lets the card skip this phase, when a person stands behind that type."""
        types = [t for t in labels if t in self.types]
        full_only = any(g["phase"] == phase and g.get("full_path_only") for g in self.gates)
        if not full_only or len(types) != 1 or self.types[types[0]]["path"] != "short" or phase in h.entered:
            return None
        was_set = h.types.get(types[0])
        accepted = h.approvals.get(self.gates[0]["phase"])
        if was_set and (was_set.who or (accepted and accepted.step >= was_set.step)):
            return types[0]
        return None

    def next_phase(self, h: History, labels: Sequence[str], phase: str) -> Optional[str]:
        """Where the card goes after a person approved this phase."""
        later = self.phases[self.phases.index(phase) + 1:]
        return next((p for p in later if not self.short_path(h, labels, p)), None)

    def check(self, events: Sequence[Dict[str, Any]], labels: Sequence[str], ai_accounts: Set[str],
              mr_author: str = "", critical: bool = False) -> Tuple[List[str], List[str]]:
        """What people approved on this issue, and what is still missing. A critical change has no short path."""
        h = self.replay(events, ai_accounts)
        done: List[str] = []
        missing: List[str] = []
        for gate in self.gates:
            phase, what = gate["phase"], "%s %s" % (gate["id"], gate["title"])
            approval = h.approvals.get(phase)
            if approval and gate.get("second_person") and approval.who.lower() == mr_author.lower():
                missing.append("%s: the MR author @%s approved it; a second person must" % (what, approval.who))
            elif approval:
                done.append("%s by @%s" % (what, approval.who))
            else:
                kind = self.short_path(h, labels, phase)
                if kind and critical:
                    missing.append("%s: %s can skip this, but the change touches critical files. A person moves the card "
                                   "back to %s" % (what, kind, phase))
                elif kind:
                    done.append("%s: not needed for %s" % (what, kind))
                else:
                    missing.append("%s: %s" % (what, h.reasons.get(phase) or "no person set %s while the card was in %s"
                                               % (self.approved, phase)))
        return done, missing


def load(path: Optional[str] = None) -> Board:
    with open(path or LABELS, "r", encoding="utf-8") as f:
        return Board(json.load(f))
