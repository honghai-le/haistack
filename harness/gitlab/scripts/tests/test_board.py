import copy
import json
import os
import sys
import unittest
from typing import Any, Dict, List

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import board  # noqa: E402

AI = {"ai-bot"}
FEATURE = ["phase::develop", "status::in-progress", "type::feature"]


class Card:
    """Builds the label events GitLab would record. One edit() is one save in GitLab."""

    def __init__(self) -> None:
        self.events: List[Dict[str, Any]] = []

    def edit(self, who: str, *add: str, remove: tuple = ()) -> "Card":  # type: ignore[type-arg]
        when = "2026-01-01T00:%02d:00.000Z" % (len({e["created_at"] for e in self.events}) + 1)
        for action, names in (("add", add), ("remove", remove)):
            for name in names:
                self.events.append({"id": len(self.events) + 1, "action": action, "label": {"name": name},
                                    "user": {"username": who}, "created_at": when})
        return self

    def approve(self, who: str) -> "Card":
        return self.edit(who, "status::approved", remove=("status::in-review",))

    def move(self, who: str, old: str, new: str) -> "Card":
        return self.edit(who, new, "status::todo", remove=(old, "status::approved"))

    def analyzed(self, kind: str, who: str = "ai-bot") -> "Card":
        return (self.edit(who, "phase::intake", "status::in-review", kind).approve("po")
                .move("po", "phase::intake", "phase::analyze").approve("lead"))

    def to_design(self, kind: str = "type::feature") -> "Card":
        return self.analyzed(kind).move("lead", "phase::analyze", "phase::design")

    def to_develop(self) -> "Card":
        return self.to_design().approve("architect").move("architect", "phase::design", "phase::develop")


class BoardTest(unittest.TestCase):
    def setUp(self) -> None:
        self.board = board.load()

    def check(self, card: Card, labels: List[str] = FEATURE, author: str = "ai-bot"):  # type: ignore[no-untyped-def]
        return self.board.check(card.events, labels, AI, author)

    def test_approvals_survive_later_moves(self) -> None:
        card = Card().to_develop().edit("dev", "phase::qa", remove=("phase::develop",))
        done, missing = self.check(card)
        self.assertEqual(missing, [])
        self.assertEqual(done, ["G1 issue accepted by @po", "G2 spec approved by @lead", "G3 design approved by @architect"])

    def test_event_order_from_the_api_does_not_matter(self) -> None:
        card = Card().to_develop()
        card.events.reverse()
        self.assertEqual(self.check(card)[1], [])

    def test_design_without_approval_is_missing(self) -> None:
        done, missing = self.check(Card().to_design().move("lead", "phase::design", "phase::develop"))
        self.assertEqual(len(done), 2)
        self.assertEqual(len(missing), 1)
        self.assertIn("G3 design approved: no person set status::approved while the card was in phase::design", missing[0])

    def test_status_left_over_from_the_phase_before_does_not_count(self) -> None:
        # Dragging a card on the board changes the phase only: "approved" stays on the card.
        card = Card().edit("po", "phase::intake", "type::feature").approve("po")
        card.edit("po", "phase::analyze", remove=("phase::intake",)).edit("po", "phase::design", remove=("phase::analyze",))
        done, missing = self.check(card)
        self.assertEqual(done, ["G1 issue accepted by @po"])
        self.assertEqual([m[:2] for m in missing], ["G2", "G3"])

    def test_ai_account_cannot_approve(self) -> None:
        _, missing = self.check(Card().to_design().approve("AI-Bot").move("lead", "phase::design", "phase::develop"))
        self.assertIn("AI account @AI-Bot", missing[0])

    def test_event_without_a_user_cannot_approve(self) -> None:
        card = Card().to_design().approve("x")
        for e in card.events[-2:]:
            e["user"] = None
        self.assertEqual(len(self.check(card)[1]), 1)

    def test_mr_author_cannot_approve_the_design(self) -> None:
        _, missing = self.check(Card().to_develop(), author="Architect")
        self.assertIn("a second person must", missing[0])

    def test_withdrawn_approval(self) -> None:
        card = Card().to_design().approve("architect").edit("architect", "status::in-progress", remove=("status::approved",))
        card.edit("dev", "phase::develop", remove=("phase::design",))
        _, missing = self.check(card)
        self.assertIn("@architect took status::approved off", missing[0])

    def test_going_back_cancels_this_and_later_approvals(self) -> None:
        card = Card().to_develop().edit("lead", "phase::analyze", remove=("phase::develop",))
        done, missing = self.check(card)
        self.assertEqual(done, ["G1 issue accepted by @po"])
        self.assertEqual([m[:2] for m in missing], ["G2", "G3"])
        self.assertIn("went back to phase::analyze", missing[1])

    def test_accepted_bug_needs_no_design_review(self) -> None:
        card = Card().analyzed("type::bug")
        done, missing = self.check(card, ["type::bug"])
        self.assertEqual(missing, [])
        self.assertIn("G3 design approved: not needed for type::bug", done)

    def test_a_person_can_ask_for_a_design_review_of_a_bug(self) -> None:
        self.assertEqual([m[:2] for m in self.check(Card().to_design("type::bug"), ["type::bug"])[1]], ["G3"])

    def test_ai_cannot_skip_the_design_by_changing_the_type(self) -> None:
        card = Card().analyzed("type::feature")
        card.edit("ai-bot", "type::bug", remove=("type::feature",))
        self.assertEqual([m[:2] for m in self.check(card, ["type::bug"])[1]], ["G3"])
        card.edit("lead", remove=("type::bug",)).edit("lead", "type::bug")
        self.assertEqual(self.check(card, ["type::bug"])[1], [])

    def test_bug_on_the_short_path_needs_only_the_accepted_issue(self) -> None:
        card = Card().edit("ai-bot", "phase::intake", "type::bug").approve("po").move("po", "phase::intake", "phase::develop")
        done, missing = self.check(card, ["type::bug"])
        self.assertEqual(missing, [])
        self.assertEqual(done, ["G1 issue accepted by @po", "G2 spec approved: not needed for type::bug",
                                "G3 design approved: not needed for type::bug"])
        self.assertEqual(len(self.check(card, FEATURE)[1]), 2)

    def test_a_critical_change_has_no_short_path(self) -> None:
        card = Card().edit("po", "phase::intake", "type::bug").approve("po").move("po", "phase::intake", "phase::develop")
        done, missing = self.board.check(card.events, ["type::bug"], AI, "ai-bot", critical=True)
        self.assertEqual(done, ["G1 issue accepted by @po"])
        self.assertEqual([m[:2] for m in missing], ["G2", "G3"])
        self.assertIn("touches critical files", missing[0])
        full = Card().to_develop()
        self.assertEqual(self.board.check(full.events, FEATURE, AI, "ai-bot", critical=True)[1], [])

    def test_next_phase_depends_on_the_path(self) -> None:
        def after(card: Card, kind: str, phase: str):  # type: ignore[no-untyped-def]
            return self.board.next_phase(self.board.replay(card.events, AI), [kind], phase)
        for kind, target in (("type::feature", "phase::analyze"), ("type::bug", "phase::develop")):
            card = Card().edit("ai-bot", "phase::intake", kind).approve("po")
            self.assertEqual(after(card, kind, "phase::intake"), target)
        self.assertEqual(after(Card().analyzed("type::bug"), "type::bug", "phase::analyze"), "phase::develop")
        self.assertEqual(after(Card().analyzed("type::feature"), "type::feature", "phase::analyze"), "phase::design")
        self.assertIsNone(after(Card(), "type::bug", "phase::release"))

    def test_type_must_be_clear(self) -> None:
        card = Card().analyzed("type::bug", "po")
        for labels in ([], ["type::bug", "type::feature"]):
            self.assertEqual([m[:2] for m in self.check(card, labels)[1]], ["G3"])

    def test_deleted_labels_are_ignored(self) -> None:
        card = Card().to_develop()
        card.edit("po", "to-be-deleted").events[-1]["label"] = None
        self.assertEqual(self.check(card)[1], [])


class SideTaskTest(unittest.TestCase):
    """Test cases need the approved spec, not the design and not the code."""

    def setUp(self) -> None:
        self.board = board.load()
        self.task = self.board.tasks[0]

    def state(self, card: Card, task_labels: Any = None, written: str = "", labels: Any = FEATURE) -> str:
        events = [{"action": "add", "label": {"name": l}, "created_at": written} for l in task_labels or []]
        return self.board.task_state(self.task, self.board.replay(card.events, AI), labels, task_labels, events)

    def after(self, card: Card, seconds: int = 30) -> str:
        return "%s:%02d.000Z" % (card.events[-1]["created_at"][:16], seconds)

    def test_can_start_when_the_spec_is_approved_and_not_before(self) -> None:
        card = Card().edit("ai-bot", "phase::intake", "type::feature").approve("po").move("po", "phase::intake", "phase::analyze")
        self.assertEqual(self.state(card), board.TOO_EARLY)
        self.assertEqual(self.state(card.approve("ai-bot")), board.TOO_EARLY)  # an AI account cannot open the way
        self.assertEqual(self.state(Card().analyzed("type::feature")), board.MISSING)
        self.assertEqual(self.state(Card().to_design()), board.MISSING)  # the design is not approved yet

    def test_written_after_the_approval_is_ready(self) -> None:
        card = Card().to_design()
        self.assertEqual(self.state(card, ["status::in-progress"], self.after(card)), board.IN_PROGRESS)
        for status in ("status::in-review", "status::approved", "status::done"):
            self.assertEqual(self.state(card, [status], self.after(card)), board.READY, status)

    def test_a_new_spec_makes_the_test_cases_old_and_a_new_design_does_not(self) -> None:
        card = Card().to_develop()
        written = self.after(card)
        card.move("lead", "phase::develop", "phase::design").approve("architect").move("lead", "phase::design", "phase::develop")
        self.assertEqual(self.state(card, ["status::in-review"], written), board.READY)
        card.move("lead", "phase::develop", "phase::analyze")
        self.assertEqual(self.state(card, ["status::in-review"], written), board.TOO_EARLY)
        card.approve("lead")
        self.assertEqual(self.state(card, ["status::in-review"], written), board.OLD)
        self.assertEqual(self.state(card, ["status::in-review"], self.after(card)), board.READY)

    def test_times_in_another_time_zone_are_compared_correctly(self) -> None:
        card = Card().to_design()  # approved at 00:04 UTC
        self.assertEqual(self.state(card, ["status::in-review"], "2026-01-01T07:30:00.000+07:00"), board.READY)
        self.assertEqual(self.state(card, ["status::in-review"], "2026-01-01T07:01:00.000+07:00"), board.OLD)

    def test_small_work_and_research_need_no_side_task(self) -> None:
        bug = Card().edit("po", "phase::intake", "type::bug").approve("po").move("po", "phase::intake", "phase::develop")
        self.assertEqual(self.state(bug, labels=["type::bug"]), board.NOT_NEEDED)
        self.assertEqual(self.state(Card().analyzed("type::spike"), labels=["type::spike"]), board.NOT_NEEDED)

    def test_the_title_names_the_card(self) -> None:
        for title, card in (("Test cases for #5", 5), ("test cases  for #12: Login limit", 12), ("Test cases for #5a", None),
                            ("Fix: test cases for #5", None), ("Acceptance checks for #5", None), ("", None)):
            self.assertEqual(self.board.card_of(self.task, title), card, title)


class LabelFileTest(unittest.TestCase):
    def setUp(self) -> None:
        with open(board.LABELS, encoding="utf-8") as f:
            self.data = json.load(f)

    def problem(self, change) -> str:  # type: ignore[no-untyped-def]
        data = copy.deepcopy(self.data)
        change(data)
        with self.assertRaises(board.BoardError) as err:
            board.Board(data)
        return str(err.exception)

    def test_bad_label_files_are_rejected(self) -> None:
        self.assertIn("scoped label", self.problem(lambda d: d["statuses"][0].update(name="to-do")))
        self.assertIn("scoped label", self.problem(lambda d: d["statuses"][0].update(name=d["approved_status"] + ",b")))
        self.assertIn("same key", self.problem(lambda d: d["phases"][0].update(name="other-key::intake")))
        self.assertIn("used twice", self.problem(lambda d: d["types"][0].update(name="type::bug")))
        self.assertIn("one of the statuses", self.problem(lambda d: d.update(approved_status="other-key::ok")))
        self.assertIn("set_by person", self.problem(lambda d: d["statuses"][3].update(set_by="anyone")))
        self.assertIn("one of the phases", self.problem(lambda d: d["gates"][2].update(phase="other-key::x")))
        self.assertIn("gates must not be empty", self.problem(lambda d: d.update(gates=[])))
        self.assertIn("full or short", self.problem(lambda d: d["types"][0].update(path="none")))
        self.assertIn("waiting_status", self.problem(lambda d: d.update(waiting_status="other-key::x")))
        self.assertIn("move x", self.problem(lambda d: d["moves"][1].update(when="x")))
        self.assertIn("move mr_ready", self.problem(lambda d: d["moves"][1].update(phase="other-key::x")))
        self.assertIn("needs a title", self.problem(lambda d: d["tasks"][0].update(title=" ")))
        self.assertIn("needs must be a phase that a person approves",
                      self.problem(lambda d: d["tasks"][0].update(needs="phase::develop")))
        self.assertIn("before must be a phase after", self.problem(lambda d: d["tasks"][0].update(before="phase::intake")))
        self.assertIn("names of types", self.problem(lambda d: d["tasks"][0].update(not_for=["other-key::x"])))
        self.assertIn("not a person's decision", self.problem(lambda d: d["moves"][0].update(status=d["approved_status"])))

    def test_a_board_without_side_tasks_works(self) -> None:
        del self.data["tasks"]
        b = board.Board(self.data)
        self.assertEqual((b.tasks, len(b.scopes)), ([], 3))

    def test_names_with_spaces_and_capitals_work(self) -> None:
        text = json.dumps(self.data).replace(self.data["approved_status"], board.scope(self.data["approved_status"]) + "Design OK")
        b = board.Board(json.loads(text.replace(board.scope(self.data["approved_status"]), "Status::")))
        self.assertRegex("glab issue update 5 -l '%s'" % b.approved.lower(), b.person_only_regex())
        self.assertTrue(b.is_board_label("Status::" + "x"))
        self.assertFalse(b.is_board_label("team::a"))


if __name__ == "__main__":
    unittest.main()
