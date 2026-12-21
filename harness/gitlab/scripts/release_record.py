#!/usr/bin/env python3
"""Write the audit record of one deployment (runs in the GitLab deploy job).

    python3 release_record.py --status 0 --diff cdk-diff.txt --manifest cdk-out.sha256 \
        --stacks "--all" --out release-record.json

Prints the S3 key the job uploads the record to. The record says who ran the
deployment, which pipeline and commit, which environment, the hash of the
reviewed ``cdk diff`` and of the deployed cloud assembly, and the result.
Approvals of the protected environment are exported by export_decisions.py.
Standard library only.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import sys
from typing import Dict, Optional, Sequence

ENV_FIELDS = {
    "project": "CI_PROJECT_PATH", "project_id": "CI_PROJECT_ID", "pipeline_id": "CI_PIPELINE_ID",
    "pipeline_url": "CI_PIPELINE_URL", "job_id": "CI_JOB_ID", "job_url": "CI_JOB_URL", "commit": "CI_COMMIT_SHA",
    "ref": "CI_COMMIT_REF_NAME", "environment": "CI_ENVIRONMENT_NAME", "environment_tier": "CI_ENVIRONMENT_TIER",
    "run_by": "GITLAB_USER_LOGIN", "job_started_at": "CI_JOB_STARTED_AT", "runner": "CI_RUNNER_DESCRIPTION",
}


def sha256_file(path: str) -> Optional[str]:
    if not os.path.isfile(path):
        return None
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def build(env: Dict[str, str], status: int, diff: str, manifest: str, stacks: str, now: dt.datetime) -> Dict[str, object]:
    record: Dict[str, object] = {"schema": 1, "type": "deployment"}
    for key, var in ENV_FIELDS.items():
        record[key] = env.get(var)
    record.update({
        "result": "success" if status == 0 else "failed",
        "exit_code": status,
        "stacks": stacks,
        "cdk_diff_sha256": sha256_file(diff),
        "cloud_assembly_manifest_sha256": sha256_file(manifest),
        "finished_at": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
    })
    return record


def s3_key(prefix: str, record: Dict[str, object], now: dt.datetime) -> str:
    project = str(record.get("project") or "unknown").replace("/", "_")
    return "%s/%s/%s/%s-%s.json" % (prefix.strip("/"), project, now.strftime("%Y/%m/%d"),
                                    record.get("pipeline_id") or "0", record.get("job_id") or "0")


def main(argv: Optional[Sequence[str]] = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--status", type=int, required=True, help="exit code of cdk deploy")
    p.add_argument("--diff", default="cdk-diff.txt")
    p.add_argument("--manifest", default="cdk-out.sha256")
    p.add_argument("--stacks", default="--all")
    p.add_argument("--prefix", default="releases")
    p.add_argument("--out", default="release-record.json")
    args = p.parse_args(argv)
    now = dt.datetime.now(dt.timezone.utc)
    record = build(dict(os.environ), args.status, args.diff, args.manifest, args.stacks, now)
    with open(args.out, "w", encoding="utf-8", newline="\n") as f:
        json.dump(record, f, indent=2, sort_keys=True)
    print(s3_key(args.prefix, record, now))
    return 0


if __name__ == "__main__":
    sys.exit(main())
