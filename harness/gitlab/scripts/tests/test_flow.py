import contextlib
import io
import os
import sys
import unittest
import urllib.parse
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)
import board  # noqa: E402
import flow  # noqa: E402
from test_board import Card  # noqa: E402

AI = {"ai-bot", "flow-bot"}
NOW = datetime(2026, 1, 11, tzinfo=timezone.utc)


def event(label: str, user: str, when: str, action: str = "add") -> Dict[str, Any]:
    return {"label": {"name": label}, "user": {"username": user}, "action": action, "created_at": when}


def merge_request(iid: int, state: str = "opened", draft: bool = False, pipeline: Optional[str] = "success",
                  text: str = "Closes #5") -> Dict[str, Any]:
    return {"iid": iid, "state": state, "draft": draft, "description": text, "references": {"full": "group/app!%d" % iid},
            "head_pipeline": {"status": pipeline} if pipeline else None}


class FakeGitLab:
    def __init__(self) -> None:
        self.cards: List[Dict[str, Any]] = []
        self.events: Dict[int, Any] = {}
        self.related: Dict[int, Any] = {}
        self.merged: List[Dict[str, Any]] = []
        self.writes: List[Any] = []
        self.me = "flow-bot"

    def card(self, iid: int, labels: List[str], events: Any = (), closed_at: Optional[str] = None, mrs: Any = (),
             title: str = "Login limit") -> None:
        self.cards.append({"iid": iid, "title": title, "project_id": 42, "labels": labels, "references": {"full": "group/app#%d" % iid},
                           "state": "closed" if closed_at else "opened", "closed_at": closed_at})
        self.events[iid], self.related[iid] = list(events), list(mrs)

    def get(self, path: str) -> Any:
        if path == "user":
            return {"username": self.me}
        if path.startswith("groups/top/issues?"):
            return [c for c in self.cards if "state=" + c["state"] in path]
        if path.startswith("groups/top/merge_requests?"):
            return self.merged
        if path.startswith("projects/42/issues?"):
            return [c for c in self.cards if any("labels=" + urllib.parse.quote(l) in path for l in c["labels"])]
        iid = int(path.split("/")[3])
        found = self.events[iid] if "resource_label_events" in path else self.related[iid]
        if isinstance(found, Exception):
            raise found
        return found

    def set_labels(self, project_id: Any, iid: Any, add: Any, remove: Any) -> None:
        self.writes.append((iid, sorted(add), sorted(remove)))


class MoveTest(unittest.TestCase):
    def setUp(self) -> None:
        self.board, self.gitlab = board.load(), FakeGitLab()

    def move(self, code: int = 0) -> str:
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(flow.move_cards(self.gitlab, self.board, "top", AI), code)  # type: ignore[arg-type]
        return out.getvalue()

    def test_an_approved_card_goes_to_the_next_phase(self) -> None:
        feature = Card().edit("ai-bot", "phase::intake", "status::in-review", "type::feature").approve("po")
        self.gitlab.card(5, ["phase::intake", "status::approved", "type::feature", "team"], feature.events)
        bug = Card().edit("ai-bot", "phase::intake", "status::in-review", "type::bug").approve("po")
        self.gitlab.card(6, ["phase::intake", "status::approved", "type::bug"], bug.events)
        out = self.move()
        self.assertEqual(self.gitlab.writes, [
            (5, ["phase::analyze", "status::todo"], ["phase::intake", "status::approved"]),
            (6, ["phase::develop", "status::todo"], ["phase::intake", "status::approved"])])
        self.assertIn("moved group/app#5: phase::intake -> phase::analyze", out)

    def test_only_a_persons_approval_of_this_phase_moves_a_card(self) -> None:
        by_ai = Card().edit("po", "phase::intake", "type::feature").approve("ai-bot")
        self.gitlab.card(5, ["phase::intake", "status::approved", "type::feature"], by_ai.events)
        dragged = Card().edit("po", "phase::intake", "type::feature").approve("po")
        dragged.edit("po", "phase::analyze", remove=("phase::intake",))  # "approved" is left over from intake
        self.gitlab.card(6, ["phase::analyze", "status::approved", "type::feature"], dragged.events)
        self.gitlab.card(7, ["phase::intake", "status::in-review", "type::feature"])
        self.gitlab.card(8, ["phase::intake", "phase::analyze", "status::approved"])
        self.gitlab.card(9, ["status::approved"])
        self.move()
        self.assertEqual(self.gitlab.writes, [])

    def test_the_move_keeps_the_approval(self) -> None:
        card = Card().to_design().approve("architect")
        self.gitlab.card(5, ["phase::design", "status::approved", "type::feature"], card.events)
        self.move()
        _, add, remove = self.gitlab.writes[0]
        card.edit("flow-bot", *add, remove=tuple(remove))
        done, missing = self.board.check(card.events, add + ["type::feature"], AI, "ai-bot")
        self.assertEqual((len(done), missing), (3, []))

    def test_a_card_follows_its_merge_request(self) -> None:
        for phase, mrs, target in [
            ("phase::develop", [merge_request(1, draft=True)], None),
            ("phase::develop", [], None),
            ("phase::develop", [merge_request(1, pipeline="running")], ["phase::qa", "status::in-progress"]),
            ("phase::develop", [merge_request(1, pipeline=None)], ["phase::qa", "status::in-progress"]),
            ("phase::develop", [merge_request(1)], ["phase::review", "status::in-review"]),
            ("phase::develop", [merge_request(1), merge_request(2, draft=True)], None),
            ("phase::develop", [merge_request(1, text="See #6")], None),
            ("phase::develop", [merge_request(1, state="closed")], None),
            ("phase::qa", [merge_request(1, pipeline="failed")], None),
            ("phase::review", [merge_request(1, pipeline="running")], None),
            ("phase::review", [merge_request(1, state="merged")], ["phase::release", "status::in-review"]),
            ("phase::release", [merge_request(1, state="merged")], None),
        ]:
            with self.subTest(phase=phase, mrs=mrs):
                self.gitlab = FakeGitLab()
                self.gitlab.card(5, [phase, "status::in-progress", "type::bug"], mrs=mrs)
                self.move()
                self.assertEqual([w[1] for w in self.gitlab.writes], [target] if target else [])

    def test_test_cases_go_back_to_todo_when_the_spec_changed(self) -> None:
        card = Card().to_develop()
        self.gitlab.card(5, ["phase::develop", "status::in-progress", "type::feature"], card.events)
        written = [event("status::in-review", "ai-bot", "2026-01-01T00:30:00.000Z")]
        labels = ["task::test-cases", "status::in-review", "team"]
        self.gitlab.card(6, labels, written, title="Test cases for #5: Login limit")
        self.gitlab.card(7, labels, written, title="Test cases for #99")  # no such open card
        self.gitlab.card(8, ["task::test-cases", "status::todo"], title="Test cases for #5")
        self.move()
        self.assertEqual(self.gitlab.writes, [])
        for label, who, when in (("phase::analyze", "lead", "2026-01-02T00:00:00.000Z"),
                                 ("status::approved", "lead", "2026-01-02T01:00:00.000Z"),
                                 ("phase::develop", "lead", "2026-01-02T02:00:00.000Z")):
            self.gitlab.events[5].append(event(label, who, when))
        out = self.move()
        self.assertEqual(self.gitlab.writes, [(6, ["status::todo"], ["status::in-review"])])
        self.assertIn("old group/app#6", out)

    def test_refuses_to_run_when_its_labels_could_count(self) -> None:
        self.gitlab.me = "Somebody"
        self.gitlab.card(5, ["phase::develop"], mrs=[merge_request(1)])
        self.assertIn("add @somebody to the AI accounts", self.move(code=1))
        self.assertEqual(self.gitlab.writes, [])

    def test_one_broken_card_does_not_stop_the_others(self) -> None:
        self.gitlab.card(5, ["phase::develop"])
        self.gitlab.related[5] = OSError("timeout")
        self.gitlab.card(6, ["phase::develop"], mrs=[merge_request(1, text="Closes #6")])
        self.assertIn("could not move group/app#5", self.move(code=1))
        self.assertEqual(len(self.gitlab.writes), 1)

    def test_the_request_changes_labels_only(self) -> None:
        sent = []

        def opener(req: Any) -> Any:
            sent.append(req)
            return contextlib.nullcontext()
        flow.WriteApi("https://gitlab.example.com/api/v4", "t", opener).set_labels(42, 5, ["a::b", "c d::e"], ["f::g"])
        self.assertEqual((sent[0].get_method(), sent[0].full_url),
                         ("PUT", "https://gitlab.example.com/api/v4/projects/42/issues/5"))
        self.assertEqual(sent[0].data, b"add_labels=a%3A%3Ab%2Cc+d%3A%3Ae&remove_labels=f%3A%3Ag")


class ReportTest(unittest.TestCase):
    def setUp(self) -> None:
        self.board, self.gitlab = board.load(), FakeGitLab()

    def report(self) -> str:
        return flow.report(self.gitlab, self.board, "top", 30, AI, NOW)  # type: ignore[arg-type]

    def test_waiting_bottleneck_speed_and_quality(self) -> None:
        self.gitlab.card(5, ["phase::review", "status::in-review"], [
            event("phase::develop", "po", "2026-01-01T00:00:00.000Z"),
            event("phase::develop", "flow-bot", "2026-01-03T00:00:00.000Z", "remove"),
            event("phase::review", "flow-bot", "2026-01-03T00:00:00.000Z"),
            event("status::in-review", "flow-bot", "2026-01-03T00:00:00.000Z")])
        self.gitlab.card(6, ["phase::intake", "status::in-review"], [
            event("phase::intake", "ai-bot", "2026-01-10T12:00:00Z"), event("status::in-review", "ai-bot", "2026-01-10T18:00:00Z")])
        self.gitlab.card(7, ["phase::review", "status::done"], [
            event("phase::intake", "ai-bot", "2026-01-01T00:00:00Z"), event("status::approved", "ai-bot", "2026-01-01T12:00:00Z"),
            event("status::approved", "po", "2026-01-02T00:00:00Z")], closed_at="2026-01-05T00:00:00Z")
        self.gitlab.card(8, ["team"])
        self.gitlab.merged = [{"title": t, "merged_at": "2026-01-0%dT00:00:00Z" % (i + 1)}
                              for i, t in enumerate(["feat: a", 'Revert "feat: a"', "fix: b", "fix: c"])]
        self.gitlab.merged.append({"title": 'Revert "old"', "merged_at": "2025-01-01T00:00:00Z"})
        text = self.report()
        self.assertLess(text.index("| group/app#5 | `phase::review` | 8.0 days |"),
                        text.index("| group/app#6 | `phase::intake` | 6 h |"))
        self.assertIn("| `phase::develop` | 1 | 2.0 days | 0 h |", text)
        self.assertIn("| `phase::review` | 1 | 8.0 days | 8.0 days |", text)
        self.assertIn("**Bottleneck:** `phase::review`. Cards waited there 8.0 days", text)
        self.assertIn("**Speed:** 3.0 days from accepted to closed (median of 1 cards)", text)
        self.assertIn("**Quality:** 1 of 4 merged merge requests were reverts (25%)", text)
        self.assertEqual(self.gitlab.writes, [])

    def test_says_what_can_start_next_to_the_main_work(self) -> None:
        self.gitlab.card(5, ["phase::design", "status::in-progress", "type::feature"], Card().to_design().events)
        self.gitlab.card(6, ["phase::develop", "type::feature"], Card().to_develop().events)
        self.gitlab.card(7, ["task::test-cases", "status::in-review"], [event("status::in-review", "ai-bot", "2026-01-02T00:00:00Z")],
                         title="Test cases for #6")
        bug = Card().edit("po", "phase::intake", "type::bug").approve("po").move("po", "phase::intake", "phase::develop")
        self.gitlab.card(8, ["phase::develop", "type::bug"], bug.events)
        text = self.report()
        part = text[text.index("## Can start now"):text.index("## Where the time goes")]
        self.assertIn("| group/app#5 | Test cases for #5 | not started |", part)
        self.assertIn("| group/app#5 | Acceptance checks for #5 | not started |", part)
        self.assertIn("| group/app#6 | Acceptance checks for #6 | not started |", part)
        self.assertEqual(part.count("not started"), 3)

    def test_a_few_minutes_are_not_a_bottleneck(self) -> None:
        self.gitlab.card(5, ["phase::intake", "status::in-review"], [
            event("phase::intake", "ai-bot", "2026-01-10T23:00:00Z"), event("status::in-review", "ai-bot", "2026-01-10T23:50:00Z")])
        self.assertNotIn("Bottleneck", self.report())

    def test_empty_group(self) -> None:
        text = self.report()
        for part in ("Nothing.", "no accepted card was closed", "nothing was merged"):
            self.assertIn(part, text)
        self.assertNotIn("Bottleneck", text)


if __name__ == "__main__":
    unittest.main()
