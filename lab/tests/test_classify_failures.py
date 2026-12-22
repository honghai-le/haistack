"""Tests for lab/classify_failures.py. Run: python3 -m unittest discover -s lab/tests"""
import copy
import datetime
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
from contextlib import redirect_stdout

LAB = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, LAB)
import classify_failures as cf  # noqa: E402

EXAMPLE = os.path.join(LAB, "examples", "2026", "2026-12-01-missing-null-check.json")


def example():
    with open(EXAMPLE, encoding="utf-8") as f:
        return json.load(f)


class LabTest(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.root, True)

    def write(self, record, name=None, year=None):
        name = name or record["id"]
        folder = os.path.join(self.root, year or record["date"][:4])
        os.makedirs(folder, exist_ok=True)
        with open(os.path.join(folder, name + ".json"), "w", encoding="utf-8") as f:
            json.dump(record, f)

    def problems(self, record, **kw):
        self.write(record, **kw)
        out = io.StringIO()
        with redirect_stdout(out):
            code = cf.check(self.root)
        return code, out.getvalue()

    def assertProblem(self, record, text, **kw):
        code, out = self.problems(record, **kw)
        self.assertEqual(code, 1, out)
        self.assertIn(text, out)

    def test_example_and_repository_records_are_valid(self):
        with redirect_stdout(io.StringIO()):
            self.assertEqual(cf.check(os.path.join(LAB, "examples")), 0)
            self.assertEqual(cf.check(cf.RECORDS), 0)

    def test_file_name_date_and_folder(self):
        self.assertProblem(example(), "must match the file name", name="2026-12-01-other")
        r = example()
        r["date"] = "2026-12-02"
        self.assertProblem(r, "must start with the date")

    def test_wrong_year_folder(self):
        self.assertProblem(example(), "lab/records/2026/", year="2025")

    def test_schema_enums_unknown_fields_and_links(self):
        r = example()
        r["category"] = "bad-luck"
        r["extra"] = 1
        r["links"] = [{"type": "issue", "url": "http://gitlab.example.com/x"}]
        code, out = self.problems(r)
        self.assertEqual(code, 1)
        self.assertIn("category must be one of", out)
        self.assertIn("unknown field extra", out)
        self.assertIn("links[0].url does not match", out)

    def test_unknown_rule(self):
        r = example()
        r["rule_ids"] = ["HS-999"]
        self.assertProblem(r, "HS-999 is not in rulebook")

    def test_confirmed_needs_human(self):
        r = example()
        del r["category_confirmed_by"]
        self.assertProblem(r, "category_confirmed_by")

    def test_proposal_needs_evidence(self):
        r = example()
        r["proposal"]["evidence"] = " "
        self.assertProblem(r, "proposal needs evidence")

    def test_decisions_need_people_dates_and_mr(self):
        r = example()
        del r["decision"]["decided_by"]
        self.assertProblem(r, "needs decided_by and date")
        r = example()
        del r["decision"]["merge_request"]
        self.assertProblem(r, "needs the merge_request")

    def test_closed_needs_final_decision_and_draft_cannot_be_accepted(self):
        r = example()
        r["decision"] = {"status": "open"}
        self.assertProblem(r, "closed record needs a final decision")
        r = example()
        r["status"] = "draft"
        self.assertProblem(r, "draft record cannot have an accepted decision")

    def test_no_secrets_or_email(self):
        r = example()
        r["summary"] += " Token: glpat-" + "a1B2c3D4e5F6g7H8i9J0k"
        self.assertProblem(r, "looks like a secret")
        r = example()
        r["human_feedback"] = "Ask " + "someone" + "@" + "example.com about it."
        self.assertProblem(r, "e-mail address")

    def test_bad_json(self):
        os.makedirs(os.path.join(self.root, "2026"))
        with open(os.path.join(self.root, "2026", "2026-12-01-x.json"), "w") as f:
            f.write("{")
        with redirect_stdout(io.StringIO()) as out:
            self.assertEqual(cf.check(self.root), 1)
        self.assertIn("not valid JSON", out.getvalue())

    def test_report_finds_repeats_open_decisions_and_changes_that_did_not_work(self):
        done = example()
        self.write(done)
        for day in (10, 11, 12):
            r = copy.deepcopy(example())
            r["id"] = "2026-12-%02d-again" % day
            r["date"] = "2026-12-%02d" % day
            r["status"] = "confirmed"
            r["decision"] = {"status": "open"}
            self.write(r)
        for day in (13, 14, 15):
            r = copy.deepcopy(example())
            r["id"] = "2026-12-%02d-ci" % day
            r["date"] = "2026-12-%02d" % day
            r["category"] = "test-gap"
            r["rule_ids"] = ["HS-401"]
            r["status"] = "confirmed"
            r["decision"] = {"status": "rejected", "decided_by": "owner", "date": "2026-12-16"}
            self.write(r)
        text = cf.report(self.root, days=90, min_count=3, today=datetime.date(2026, 12, 20))
        self.assertIn("| spec-gap | 4 |", text)
        self.assertIn("2026-12-10-again (confirmed, spec-gap)", text)
        self.assertIn("- test-gap / HS-401: 3 failures", text)
        self.assertNotIn("- spec-gap / HS-302", text.split("## Changes that did not work")[0].split("## Repeated causes")[1])
        self.assertIn("2026-12-01-missing-null-check (done 2026-12-05", text)
        self.assertIn("came back in 2026-12-10-again", text)

    def test_cli(self):
        with redirect_stdout(io.StringIO()) as out:
            self.assertEqual(cf.main(["--report", "--records", os.path.join(LAB, "examples")]), 0)
        self.assertIn("# slop2ship lab report", out.getvalue())


if __name__ == "__main__":
    unittest.main()
