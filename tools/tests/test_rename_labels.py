import io
import json
import os
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import rename_labels  # noqa: E402
import render  # noqa: E402

KNOWN = ["a::one", "a::one-more", "a::two", "b::ok"]


class RenameTest(unittest.TestCase):
    def test_replaces_whole_names_only(self) -> None:
        names = rename_labels.parse(["a::one=a::First Step"], KNOWN)
        text = "`a::one`, a::one-more, -l'a::one' and data::one"
        self.assertEqual(rename_labels.replace(text, names), "`a::First Step`, a::one-more, -l'a::First Step' and data::one")

    def test_swaps_names_in_one_pass(self) -> None:
        names = rename_labels.parse(["a::one=a::two", "a::two=a::one"], KNOWN)
        self.assertEqual(rename_labels.replace("a::one a::two", names), "a::two a::one")

    def test_bad_pairs_are_rejected(self) -> None:
        for pairs in (["a::one"], ["a::one="], ["a::nope=a::x"], ["a::one=plain"], ["a::one=a::x,y"], ["a::one=a::two"]):
            with self.subTest(pairs), self.assertRaises(ValueError):
                rename_labels.parse(pairs, KNOWN)

    def test_a_rename_that_breaks_the_board_changes_no_file(self) -> None:
        first = render.board.load().phases[0]
        with open(render.board.LABELS, encoding="utf-8") as f:
            before = f.read()
        err = io.StringIO()
        with redirect_stderr(err), redirect_stdout(io.StringIO()):
            code = rename_labels.main(["%s=other::%s" % (first, "x")])  # one phase with another key
        self.assertEqual(code, 1)
        self.assertIn("same key", err.getvalue())
        with open(render.board.LABELS, encoding="utf-8") as f:
            self.assertEqual(f.read(), before)


class RenderTest(unittest.TestCase):
    def setUp(self) -> None:
        self.board = render.board.load()

    def test_unknown_board_labels_are_found(self) -> None:
        good, key = self.board.names[0], self.board.scopes[0]
        text = "%s\n%stypo and %s-typo\n%s…\n" % (good, key, good, key)
        found = render.unknown_labels(self.board, iter([(os.path.join(render.ROOT, "x.md"), text)]))
        self.assertEqual(found, ["x.md:2: %stypo" % key, "x.md:2: %s-typo" % good])

    def test_guard_policy_blocks_every_person_only_label(self) -> None:
        with open(render.POLICY, encoding="utf-8") as f:
            policy = json.loads(render.render_policy(self.board, f.read()))
        self.assertIn(self.board.person_only_regex(), json.dumps(policy).encode().decode("unicode_escape"))
        self.assertIn(self.board.approved, self.board.person_only)

    def test_guard_policy_without_the_generated_rules_fails(self) -> None:
        with self.assertRaises(render.RulebookError):
            render.render_policy(self.board, "{}")


if __name__ == "__main__":
    unittest.main()
