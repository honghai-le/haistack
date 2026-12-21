"""Tests for knowledge/check_knowledge.py. Run: python3 -m unittest discover -s knowledge/tests"""
import datetime
import io
import os
import shutil
import sys
import tempfile
import unittest
from contextlib import redirect_stdout

KNOWLEDGE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, KNOWLEDGE)
import check_knowledge as ck  # noqa: E402

TODAY = datetime.date(2026, 12, 22)
GOOD = """---
title: Billing service
type: service
owner: team-billing
classification: internal   # who may read it
review_by: 2027-06-30
---

# Billing service
"""


class KnowledgeTest(unittest.TestCase):
    def check(self, text):
        return ck.check_page("p.md", text, TODAY, 30)

    def test_good_page(self):
        self.assertEqual(self.check(GOOD), ([], []))

    def test_missing_front_matter_and_fields(self):
        self.assertEqual(self.check("# no front matter")[0], ["no front matter (see knowledge/README.md)"])
        errors, _ = self.check(GOOD.replace("owner: team-billing\n", ""))
        self.assertIn("missing owner", errors)

    def test_classification_and_type(self):
        errors, _ = self.check(GOOD.replace("classification: internal", "classification: confidential"))
        self.assertTrue(any("may read only public and internal" in e for e in errors))
        errors, _ = self.check(GOOD.replace("type: service", "type: rumor"))
        self.assertTrue(any(e.startswith("type must be") for e in errors))

    def test_review_dates(self):
        errors, _ = self.check(GOOD.replace("2027-06-30", "2026-12-01"))
        self.assertTrue(any("has passed" in e and "team-billing" in e for e in errors))
        errors, warnings = self.check(GOOD.replace("2027-06-30", "2027-01-10"))
        self.assertEqual(errors, [])
        self.assertEqual(warnings, ["review due on 2027-01-10"])
        errors, _ = self.check(GOOD.replace("2027-06-30", "soon"))
        self.assertIn("review_by must be a date like 2027-06-30", errors)

    def test_secrets_and_email(self):
        errors, _ = self.check(GOOD + "key AKIA" + "ABCDEFGHIJKLMNOP\n")
        self.assertIn("contains something that looks like a secret", errors)
        errors, _ = self.check(GOOD + "ask " + "ops" + "@" + "example.com\n")
        self.assertTrue(any("e-mail" in e for e in errors))

    def test_cli_skips_readme_and_templates(self):
        root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, root, True)
        os.makedirs(os.path.join(root, "services"))
        os.makedirs(os.path.join(root, "templates"))
        with open(os.path.join(root, "README.md"), "w") as f:
            f.write("# no front matter here\n")
        with open(os.path.join(root, "templates", "x.md"), "w") as f:
            f.write("# template\n")
        with open(os.path.join(root, "services", "billing.md"), "w") as f:
            f.write(GOOD)
        with redirect_stdout(io.StringIO()) as out:
            self.assertEqual(ck.main([root, "--today", "2026-12-22"]), 0)
        self.assertIn("1 page(s) checked, 0 failed", out.getvalue())
        with open(os.path.join(root, "services", "old.md"), "w") as f:
            f.write(GOOD.replace("2027-06-30", "2026-01-01"))
        with redirect_stdout(io.StringIO()):
            self.assertEqual(ck.main([root, "--today", "2026-12-22"]), 1)

    def test_templates_have_all_fields(self):
        for name in os.listdir(os.path.join(KNOWLEDGE, "templates")):
            with open(os.path.join(KNOWLEDGE, "templates", name), encoding="utf-8") as f:
                fm = ck.front_matter(f.read())
            self.assertIsNotNone(fm, name)
            for key in ck.REQUIRED:
                self.assertIn(key, fm, "%s misses %s" % (name, key))


if __name__ == "__main__":
    unittest.main()
