#!/usr/bin/env python3
"""Export the record of human decisions in a GitLab group to JSON Lines.

GitLab is where people decide: they accept issues, approve specs, designs and MRs,
merge, add override labels and approve deployments. This script copies who
decided what, and when, into files that the CI job uploads to the haistack
audit bucket (S3 Object Lock, five years). So the decision record does not
depend on GitLab's own retention or tier.

    python3 export_decisions.py --group my-group [--since 2026-12-20T00:00:00Z]
                                [--until 2026-12-21T00:00:00Z] [--out decisions]

Default window: the previous full UTC day. Needs HAISTACK_EXPORT_TOKEN (a
group access token with ``read_api``) and CI_API_V4_URL. Only GET requests.
It keeps usernames, ids, labels, titles and times. It does not copy
descriptions, comments, code or e-mail addresses.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import sys
import urllib.error
import urllib.parse
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import board  # noqa: E402
from check_mr import Api, project_ref  # noqa: E402

DECISION_LABEL_PREFIXES = ("haistack::", board.OVERRIDE_PREFIX)


def user(obj: Any) -> Optional[str]:
    return (obj or {}).get("username") if isinstance(obj, dict) else None


def pick(obj: Dict[str, Any], keys: Iterable[str]) -> Dict[str, Any]:
    return {k: obj.get(k) for k in keys if k in obj}


def window(since: Optional[str], until: Optional[str], now: Optional[dt.datetime] = None) -> List[str]:
    now = now or dt.datetime.now(dt.timezone.utc)
    end = dt.datetime(now.year, now.month, now.day, tzinfo=dt.timezone.utc)
    start = end - dt.timedelta(days=1)
    fmt = "%Y-%m-%dT%H:%M:%SZ"
    return [since or start.strftime(fmt), until or end.strftime(fmt)]


class Exporter:
    def __init__(self, api: Api, group: str, since: str, until: str, kanban: Optional[board.Board] = None) -> None:
        self.api, self.group, self.since, self.until = api, group, since, until
        self.kanban = kanban or board.load()
        self.records: List[Dict[str, Any]] = []
        self.notes: List[str] = []

    def is_decision_label(self, name: str) -> bool:
        return name.startswith(DECISION_LABEL_PREFIXES) or self.kanban.is_board_label(name)

    def add(self, kind: str, data: Dict[str, Any]) -> None:
        self.records.append({"type": kind, "group": self.group, "data": data})

    def optional(self, path: str) -> Any:
        try:
            return self.api.get(path)
        except urllib.error.HTTPError as exc:
            if exc.code in (403, 404):
                self.notes.append("not available (%s): %s" % (exc.code, path.split("?")[0]))
                return None
            raise

    def q(self, **params: Any) -> str:
        base = {"updated_after": self.since, "updated_before": self.until, "per_page": 100}
        base.update(params)
        return urllib.parse.urlencode(base)

    def label_events(self, kind: str, pid: Any, iid: Any) -> None:
        events = self.api.get("projects/%s/%s/%s/resource_label_events?per_page=100" % (project_ref(pid), kind, iid)) or []
        for ev in events:
            name = ((ev.get("label") or {}).get("name") or "")
            when = str(ev.get("created_at") or "")
            if self.is_decision_label(name) and self.since <= when < self.until:
                self.add("label_event", {"target": kind[:-1], "project_id": pid, "iid": iid, "label": name,
                                         "action": ev.get("action"), "user": user(ev.get("user")), "at": when})

    def merge_requests(self) -> None:
        for mr in self.api.get("groups/%s/merge_requests?%s" % (project_ref(self.group), self.q(scope="all", state="all"))) or []:
            pid, iid = mr.get("project_id"), mr.get("iid")
            data = pick(mr, ["id", "iid", "project_id", "title", "state", "draft", "labels", "web_url", "sha",
                             "merge_commit_sha", "squash_commit_sha", "created_at", "merged_at", "closed_at",
                             "source_branch", "target_branch"])
            data.update({"author": user(mr.get("author")), "merged_by": user(mr.get("merge_user") or mr.get("merged_by")),
                         "closed_by": user(mr.get("closed_by")),
                         "ai_assisted": "haistack::ai-assisted" in (mr.get("labels") or [])})
            approvals = self.optional("projects/%s/merge_requests/%s/approvals" % (project_ref(pid), iid)) or {}
            data["approved_by"] = [user(a.get("user")) for a in approvals.get("approved_by") or []]
            self.add("merge_request", data)
            self.label_events("merge_requests", pid, iid)

    def issues(self) -> None:
        for issue in self.api.get("groups/%s/issues?%s" % (project_ref(self.group), self.q(scope="all", state="all"))) or []:
            labels = issue.get("labels") or []
            if not any(self.is_decision_label(l) for l in labels):
                continue
            pid, iid = issue.get("project_id"), issue.get("iid")
            data = pick(issue, ["id", "iid", "project_id", "title", "state", "labels", "web_url", "created_at", "closed_at"])
            data.update({"author": user(issue.get("author")), "closed_by": user(issue.get("closed_by"))})
            self.add("issue", data)
            self.label_events("issues", pid, iid)

    def deployments(self) -> None:
        projects = self.api.get("groups/%s/projects?include_subgroups=true&archived=false&per_page=100&simple=true"
                                % project_ref(self.group)) or []
        for project in projects:
            pid = project.get("id")
            path = "projects/%s/deployments?%s" % (project_ref(pid), self.q(order_by="updated_at"))
            for dep in self.optional(path) or []:
                data = pick(dep, ["id", "iid", "ref", "sha", "status", "created_at", "updated_at"])
                job = dep.get("deployable") or {}
                data.update({"project_id": pid, "project": project.get("path_with_namespace"),
                             "environment": (dep.get("environment") or {}).get("name"), "user": user(dep.get("user")),
                             "job_id": job.get("id"), "pipeline_id": (job.get("pipeline") or {}).get("id"),
                             "started_by": user(job.get("user"))})
                detail = self.optional("projects/%s/deployments/%s" % (project_ref(pid), dep.get("id"))) or {}
                data["approvals"] = [{"user": user(a.get("user")), "status": a.get("status"), "at": a.get("created_at")}
                                     for a in detail.get("approvals") or []]
                self.add("deployment", data)

    def audit_events(self) -> None:
        path = "groups/%s/audit_events?%s" % (project_ref(self.group), urllib.parse.urlencode(
            {"created_after": self.since, "created_before": self.until, "per_page": 100}))
        for ev in self.optional(path) or []:
            details = ev.get("details") or {}
            self.add("audit_event", {"id": ev.get("id"), "at": ev.get("created_at"), "entity_type": ev.get("entity_type"),
                                     "entity_id": ev.get("entity_id"), "author_id": ev.get("author_id"),
                                     "action": details.get("custom_message") or details.get("change") or details.get("action"),
                                     "target": details.get("target_details")})

    def run(self) -> List[Dict[str, Any]]:
        self.merge_requests()
        self.issues()
        self.deployments()
        self.audit_events()
        return self.records


def write(out_dir: str, group: str, since: str, until: str, records: List[Dict[str, Any]],
          notes: Sequence[str], exported_at: str) -> Dict[str, Any]:
    os.makedirs(out_dir, exist_ok=True)
    stem = "decisions-%s-%s" % (group.replace("/", "_"), since[:10])
    data_path = os.path.join(out_dir, stem + ".jsonl")
    with open(data_path, "w", encoding="utf-8", newline="\n") as f:
        for r in records:
            f.write(json.dumps(dict(r, exported_at=exported_at), sort_keys=True, ensure_ascii=False) + "\n")
    with open(data_path, "rb") as f:
        digest = hashlib.sha256(f.read()).hexdigest()
    manifest = {"schema": 1, "group": group, "since": since, "until": until, "exported_at": exported_at,
                "file": os.path.basename(data_path), "sha256": digest, "records": len(records),
                "counts": {k: sum(1 for r in records if r["type"] == k) for k in sorted({r["type"] for r in records})},
                "notes": list(notes)}
    with open(os.path.join(out_dir, stem + ".manifest.json"), "w", encoding="utf-8", newline="\n") as f:
        json.dump(manifest, f, indent=2, sort_keys=True)
    return manifest


def main(argv: Optional[Sequence[str]] = None, api_factory: Optional[Callable[[str, str], Api]] = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--group", required=True, help="group full path or id")
    p.add_argument("--since")
    p.add_argument("--until")
    p.add_argument("--out", default="decisions")
    p.add_argument("--labels", help="labels.json (default: the haistack board labels next to the rulebook)")
    args = p.parse_args(argv)
    token, base = os.environ.get("HAISTACK_EXPORT_TOKEN", ""), os.environ.get("CI_API_V4_URL", "")
    if not token or not base:
        print("export_decisions: set HAISTACK_EXPORT_TOKEN and CI_API_V4_URL", file=sys.stderr)
        return 2
    since, until = window(args.since, args.until)
    api = (api_factory or Api)(base, token)
    exporter = Exporter(api, args.group, since, until, board.load(args.labels))
    records = exporter.run()
    manifest = write(args.out, args.group, since, until, records, exporter.notes,
                     dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"))
    print(json.dumps({k: manifest[k] for k in ("file", "sha256", "records", "counts", "notes")}, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
