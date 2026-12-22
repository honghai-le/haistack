import datetime as dt
import hashlib
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
import urllib.error
from typing import Any, Dict
from urllib.parse import parse_qsl, urlsplit

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import export_decisions  # noqa: E402

SINCE, UNTIL = "2026-12-20T00:00:00Z", "2026-12-21T00:00:00Z"


class FakeApi:
    def __init__(self, routes: Dict[str, Any]) -> None:
        self.routes = routes
        self.paths = []

    def get(self, path: str) -> Any:
        self.paths.append(path)
        key = path.split("?")[0]
        value = self.routes.get(key)
        if isinstance(value, Exception):
            raise value
        if value is None:
            raise urllib.error.HTTPError(path, 404, "not found", {}, io.BytesIO())  # type: ignore[arg-type]
        return value


def routes() -> Dict[str, Any]:
    return {
        "groups/acme/merge_requests": [{
            "id": 900, "iid": 7, "project_id": 42, "title": "Limit login attempts", "state": "merged",
            "labels": ["haistack::ai-assisted"], "author": {"username": "dev", "name": "Dev Person"},
            "merge_user": {"username": "lead"}, "merged_at": "2026-12-20T10:00:00Z",
            "description": "SECRET-LOOKING TEXT THAT MUST NOT BE COPIED", "web_url": "https://gitlab.example.com/acme/app/-/merge_requests/7"}],
        "projects/42/merge_requests/7/approvals": {"approved_by": [{"user": {"username": "lead"}},
                                                                   {"user": {"username": "qa"}}]},
        "projects/42/merge_requests/7/resource_label_events": [
            {"label": {"name": "haistack-override-HS-402"}, "action": "add", "user": {"username": "lead"},
             "created_at": "2026-12-20T09:00:00Z"},
            {"label": {"name": "bug"}, "action": "add", "user": {"username": "dev"}, "created_at": "2026-12-20T09:00:00Z"},
            {"label": {"name": "haistack::ai-assisted"}, "action": "add", "user": {"username": "dev"},
             "created_at": "2026-12-01T09:00:00Z"}],
        "groups/acme/issues": [
            {"id": 500, "iid": 5, "project_id": 42, "title": "Login abuse", "labels": ["phase::develop", "type::feature"],
             "author": {"username": "po"}},
            {"id": 501, "iid": 6, "project_id": 42, "title": "Unrelated", "labels": ["bug"], "author": {"username": "x"}}],
        "projects/42/issues/5/resource_label_events": [
            {"label": {"name": "status::approved"}, "action": "add", "user": {"username": "lead"},
             "created_at": "2026-12-20T08:00:00Z"},
            {"label": {"name": "phase::develop"}, "action": "add", "user": {"username": "lead"},
             "created_at": "2026-12-20T08:01:00Z"},
            {"label": {"name": "team::a"}, "action": "add", "user": {"username": "lead"},
             "created_at": "2026-12-20T08:02:00Z"}],
        "groups/acme/projects": [{"id": 42, "path_with_namespace": "acme/app"}],
        "projects/42/deployments": [{"id": 77, "iid": 3, "ref": "main", "sha": "abc", "status": "success",
                                     "environment": {"name": "production"}, "user": {"username": "lead"},
                                     "deployable": {"id": 1001, "user": {"username": "lead"}, "pipeline": {"id": 555}}}],
        "projects/42/deployments/77": {"approvals": [{"user": {"username": "approver"}, "status": "approved",
                                                       "created_at": "2026-12-20T11:00:00Z"}]},
        "groups/acme/audit_events": urllib.error.HTTPError("x", 403, "forbidden", {}, io.BytesIO()),  # type: ignore[arg-type]
    }


class ExportTest(unittest.TestCase):
    def setUp(self) -> None:
        self.dir = tempfile.mkdtemp(prefix="haistack-export-")

    def tearDown(self) -> None:
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_exports_decisions_only(self) -> None:
        api = FakeApi(routes())
        ex = export_decisions.Exporter(api, "acme", SINCE, UNTIL)  # type: ignore[arg-type]
        records = ex.run()
        kinds = [r["type"] for r in records]
        self.assertEqual(sorted(set(kinds)), ["deployment", "issue", "label_event", "merge_request"])
        mr = next(r["data"] for r in records if r["type"] == "merge_request")
        self.assertEqual(mr["approved_by"], ["lead", "qa"])
        self.assertEqual(mr["merged_by"], "lead")
        self.assertTrue(mr["ai_assisted"])
        labels = [r["data"]["label"] for r in records if r["type"] == "label_event"]
        self.assertCountEqual(labels, ["haistack-override-HS-402", "phase::develop", "status::approved"])
        dep = next(r["data"] for r in records if r["type"] == "deployment")
        self.assertEqual(dep["approvals"][0]["user"], "approver")
        self.assertEqual(dep["pipeline_id"], 555)
        self.assertEqual(len([r for r in records if r["type"] == "issue"]), 1)
        text = json.dumps(records)
        self.assertNotIn("SECRET-LOOKING", text)
        self.assertNotIn("Dev Person", text)
        self.assertTrue(any("audit_events" in n for n in ex.notes))
        for path in api.paths:
            self.assertNotIn("token", path.lower())

    def test_window_is_previous_utc_day(self) -> None:
        now = dt.datetime(2026, 12, 21, 3, 4, 5, tzinfo=dt.timezone.utc)
        self.assertEqual(export_decisions.window(None, None, now), [SINCE, UNTIL])

    def test_query_uses_window(self) -> None:
        api = FakeApi(routes())
        export_decisions.Exporter(api, "acme", SINCE, UNTIL).run()  # type: ignore[arg-type]
        q = dict(parse_qsl(urlsplit(api.paths[0]).query))
        self.assertEqual((q["updated_after"], q["updated_before"]), (SINCE, UNTIL))

    def test_write_manifest_checksum(self) -> None:
        records = [{"type": "issue", "group": "acme", "data": {"iid": 5}}]
        m = export_decisions.write(self.dir, "acme/sub", SINCE, UNTIL, records, [], "2026-12-21T01:00:00Z")
        with open(os.path.join(self.dir, m["file"]), "rb") as f:
            self.assertEqual(hashlib.sha256(f.read()).hexdigest(), m["sha256"])
        self.assertEqual(m["file"], "decisions-acme_sub-2026-12-20.jsonl")
        self.assertEqual(m["counts"], {"issue": 1})

    def test_other_api_errors_fail(self) -> None:
        r = routes()
        r["projects/42/deployments"] = urllib.error.HTTPError("x", 500, "boom", {}, io.BytesIO())  # type: ignore[arg-type]
        with self.assertRaises(urllib.error.HTTPError):
            export_decisions.Exporter(FakeApi(r), "acme", SINCE, UNTIL).run()  # type: ignore[arg-type]

    def test_main_needs_token(self) -> None:
        old = dict(os.environ)
        os.environ.pop("HAISTACK_EXPORT_TOKEN", None)
        try:
            self.assertEqual(export_decisions.main(["--group", "acme", "--out", self.dir]), 2)
        finally:
            os.environ.clear()
            os.environ.update(old)


if __name__ == "__main__":
    unittest.main()
