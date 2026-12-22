"""Tests for lab/find_bottleneck.py. Run: python3 -m unittest discover -s lab/tests"""
import datetime
import io
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout

LAB = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, LAB)
import find_bottleneck as fb  # noqa: E402

EXAMPLE = os.path.join(LAB, "examples", "work-items.csv")
MAPS = ["--map", "build=develop", "--map", "Code Review=review", "--map", "test=qa", "--map", "deploy=release"]
NOW = datetime.datetime(2026, 1, 31)


class BottleneckTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = os.path.join(folder.name, "items.csv")

    def table(self, text, encoding="utf-8"):
        with open(self.path, "w", encoding=encoding, newline="") as f:
            f.write(text)
        return self.path

    def run_tool(self, *args):
        out = io.StringIO()
        with redirect_stdout(out):
            code = fb.main(list(args))
        return code, out.getvalue()

    def test_the_example_answers_both_questions(self):
        code, text = self.run_tool(EXAMPLE, *MAPS)
        self.assertEqual(code, 0)
        self.assertIn("**The bottleneck is `code review`.** 42% of all time is spent there.", text)
        self.assertIn("91% of that is waiting", text)
        self.assertIn("Only one or two people may approve", text)
        self.assertNotIn("Weak evidence", text)

    def test_time_is_counted_per_step(self):
        self.table("item,develop,waiting for review,review,done\nA,2026-01-01,2026-01-02,2026-01-05,2026-01-05T12:00\n")
        _, stays, used, problems = fb.read_items(self.path, NOW)
        self.assertEqual((used, problems), (1, []))
        self.assertEqual([(s.step.name, s.step.waiting, s.days) for s in stays],
                         [("develop", False, 1.0), ("review", True, 3.0), ("review", False, 0.5)])

    def test_skipped_steps_and_open_work(self):
        self.table("item,analyze,develop,review,done\nA,,2026-01-01,2026-01-03,2026-01-04\nB,2026-01-29,2026-01-30,,\n")
        _, stays, used, _ = fb.read_items(self.path, NOW)
        self.assertEqual(used, 2)
        self.assertEqual([(s.item, s.step.name, s.days, s.left) for s in stays],
                         [("A", "develop", 2.0, True), ("A", "review", 1.0, True),
                          ("B", "analyze", 1.0, True), ("B", "develop", 1.0, False)])

    def test_weak_and_unknown_are_said(self):
        self.table("item,sign-off,develop,done\nA,2026-01-01,2026-01-09,2026-01-10\n")
        code, text = self.run_tool(self.path)
        self.assertEqual(code, 0)
        self.assertIn("**Weak evidence:** only 1 pieces of work", text)
        self.assertIn("slop2ship does not know the step `sign-off`", text)
        self.assertIn("does not say how much of it is waiting", text)

    def test_two_steps_that_are_close(self):
        self.table("item,develop,review,done\nA,2026-01-01,2026-01-11,2026-01-20\n")
        self.assertIn("It is close: `review` takes almost as long", self.run_tool(self.path)[1])

    def test_rows_that_cannot_be_used_are_named(self):
        self.table("item,develop,review,done\nA,2026-01-05,2026-01-01,2026-01-06\nB,,,\nC,2026-01-01,2026-01-02,2026-01-03\n")
        text = self.run_tool(self.path)[1]
        self.assertIn("Not used: A goes back in time", text)
        self.assertIn("Not used: B has no dates", text)

    def test_other_table_formats(self):
        self.table("\ufeffitem;develop;review;done\nA;2026-01-01T10:00+02:00;2026-01-02T08:00Z;2026-01-03T08:00Z\n")
        _, stays, _, _ = fb.read_items(self.path, NOW)
        self.assertEqual([s.days for s in stays], [1.0, 1.0])

    def test_text_from_the_table_cannot_format_the_report(self):
        self.table("item,develop,`x` | <b>[a](http://b)</b>,done\n![x](http://e),2026-01-02,2026-01-01,2026-01-01\n"
                   "B,2026-01-01,2026-01-02,2026-01-05\n")
        text = self.run_tool(self.path)[1]
        for bad in ("](", "<b>", "![", "`x`", "x |"):
            self.assertNotIn(bad, text)

    def test_errors_are_readable(self):
        for text, message in (("", "first line"), ("item,develop,review\nA,2026-01-01,2026-01-02\n", '"done"'),
                              ("item,develop,done\nA,soon,\n", "not a date"), ("item,develop,develop,done\n", "same name"),
                              ("item,develop,done\nA,2026-01-01,2026-01-02,x,y,z\n", "more cells"),
                              ("item,develop,done\n", "no row")):
            with self.subTest(message):
                code, out = self.run_tool(self.table(text))
                self.assertEqual(code, 1)
                self.assertIn(message, out)
        code, out = self.run_tool(EXAMPLE, "--map", "nothing=review")
        self.assertEqual(code, 1)
        self.assertIn("use a step from the table", out)
        with self.assertRaises(SystemExit), redirect_stderr(io.StringIO()):
            fb.main([])

    def test_playbook_covers_every_stage(self):
        stages = fb.load_playbook()
        self.assertEqual(list(stages), ["intake", "analyze", "design", "develop", "qa", "review", "release"])
        for stage, entries in stages.items():
            with self.subTest(stage):
                self.assertTrue(entries)
                for entry in entries:
                    self.assertEqual(set(entry), {"cause", "check", "fix", "uses"})
                    self.assertFalse([v for v in entry.values() if "|" in v or not v.strip()])
                self.assertIn(entries[0]["fix"], self.run_tool("--stage", stage)[1])


if __name__ == "__main__":
    unittest.main()
