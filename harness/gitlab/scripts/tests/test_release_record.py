import datetime as dt
import hashlib
import os
import shutil
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import release_record  # noqa: E402


class ReleaseRecordTest(unittest.TestCase):
    def setUp(self) -> None:
        self.dir = tempfile.mkdtemp(prefix="slop2ship-rel-")
        self.diff = os.path.join(self.dir, "cdk-diff.txt")
        with open(self.diff, "wb") as f:
            f.write(b"Stack App\nResources\n[~] AWS::Lambda::Function Fn\n")

    def tearDown(self) -> None:
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_record_and_key(self) -> None:
        env = {"CI_PROJECT_PATH": "acme/app", "CI_PIPELINE_ID": "555", "CI_JOB_ID": "1001",
               "GITLAB_USER_LOGIN": "lead", "CI_ENVIRONMENT_NAME": "production", "CI_COMMIT_SHA": "abc",
               "SLOP2SHIP_AWS_ID_TOKEN": "must-not-appear"}
        now = dt.datetime(2026, 12, 21, 10, 0, 0, tzinfo=dt.timezone.utc)
        rec = release_record.build(env, 1, self.diff, os.path.join(self.dir, "missing"), "--all", now)
        self.assertEqual(rec["result"], "failed")
        self.assertEqual(rec["run_by"], "lead")
        with open(self.diff, "rb") as f:
            self.assertEqual(rec["cdk_diff_sha256"], hashlib.sha256(f.read()).hexdigest())
        self.assertIsNone(rec["cloud_assembly_manifest_sha256"])
        self.assertNotIn("must-not-appear", repr(rec))
        self.assertEqual(release_record.s3_key("releases/", rec, now), "releases/acme_app/2026/12/21/555-1001.json")


if __name__ == "__main__":
    unittest.main()
