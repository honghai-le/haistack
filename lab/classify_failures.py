#!/usr/bin/env python3
"""haistack lab: check failure records and report what the harness should learn.

    python3 lab/classify_failures.py --check            # CI gate: every record is valid
    python3 lab/classify_failures.py --report [--days 90] [--min-count 3]

--check validates every lab/records/**/*.json file against the schema in
lab/schema/failure-record.schema.json plus rules a schema cannot say:
* the file name matches the id and the date, and sits under its year folder;
* rule ids exist in rulebook/rules.json;
* a confirmed or closed record names the human who confirmed the category;
* a proposal other than "none" has evidence;
* accepted, rejected and done decisions name who decided and when;
* a closed record has a final decision (rejected or done);
* no secrets (the guard's scanner) and no e-mail addresses in the text.

--report prints Markdown for the harness owners: failures by category, stage, tool and
rule; open decisions; repeated causes that have no accepted change yet; and changes that
were done but did not work (the same category and rule came back afterwards).
The report proposes nothing by itself. People decide (gate G6).

Python 3.9+, standard library only.
"""
import argparse
import collections
import datetime
import json
import os
import re
import sys
from typing import Any, Dict, List, Optional, Tuple

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
SCHEMA = os.path.join(HERE, "schema", "failure-record.schema.json")
RECORDS = os.path.join(HERE, "records")
RULEBOOK = os.path.join(ROOT, "rulebook", "rules.json")

EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

try:  # Reuse the guard's secret patterns when the repository has them.
    sys.path.insert(0, os.path.join(ROOT, "guard"))
    from haistack_guard.secrets import find_secrets  # type: ignore
except ImportError:  # pragma: no cover - the lab copied without the guard
    _FALLBACK = [re.compile(p) for p in (r"AKIA[0-9A-Z]{16}", r"glpat-[0-9A-Za-z_-]{20,}", r"-----BEGIN [A-Z ]*PRIVATE KEY-----")]

    def find_secrets(text):  # type: ignore
        return [m for rx in _FALLBACK for m in rx.finditer(text)]


def load_json(path: str) -> Any:
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def validate(value: Any, schema: Dict[str, Any], where: str = "") -> List[str]:
    """A small JSON Schema subset: the keywords failure-record.schema.json uses."""
    errors: List[str] = []
    at = where or "record"
    if "const" in schema and value != schema["const"]:
        errors.append("%s must be %r" % (at, schema["const"]))
    if "enum" in schema and value not in schema["enum"]:
        errors.append("%s must be one of %s" % (at, ", ".join(map(str, schema["enum"]))))
    kind = schema.get("type")
    if kind == "object":
        if not isinstance(value, dict):
            return errors + ["%s must be an object" % at]
        for key in schema.get("required", []):
            if key not in value:
                errors.append("%s is missing %s" % (at, key))
        props = schema.get("properties", {})
        for key, item in value.items():
            if key in props:
                errors.extend(validate(item, props[key], "%s.%s" % (where, key) if where else key))
            elif schema.get("additionalProperties") is False:
                errors.append("%s has an unknown field %s" % (at, key))
    elif kind == "array":
        if not isinstance(value, list):
            return errors + ["%s must be a list" % at]
        if len(value) < schema.get("minItems", 0):
            errors.append("%s needs at least %d item(s)" % (at, schema["minItems"]))
        if schema.get("uniqueItems") and len(set(map(json.dumps, value))) != len(value):
            errors.append("%s has duplicates" % at)
        for i, item in enumerate(value):
            errors.extend(validate(item, schema.get("items", {}), "%s[%d]" % (at, i)))
    elif kind == "string":
        if not isinstance(value, str):
            return errors + ["%s must be text" % at]
        if len(value.strip()) < schema.get("minLength", 0):
            errors.append("%s is too short" % at)
        if "maxLength" in schema and len(value) > schema["maxLength"]:
            errors.append("%s is longer than %d characters" % (at, schema["maxLength"]))
        if "pattern" in schema and not re.search(schema["pattern"], value):
            errors.append("%s does not match %s" % (at, schema["pattern"]))
        if schema.get("format") == "date" and not _is_date(value):
            errors.append("%s must be a date like 2026-12-31" % at)
    return errors


def _is_date(text: str) -> bool:
    if not DATE.match(text):
        return False
    try:
        datetime.date.fromisoformat(text)
        return True
    except ValueError:
        return False


def _strings(obj: Any) -> List[str]:
    if isinstance(obj, str):
        return [obj]
    if isinstance(obj, dict):
        return [s for v in obj.values() for s in _strings(v)]
    if isinstance(obj, list):
        return [s for v in obj for s in _strings(v)]
    return []


def check_record(path: str, record: Any, schema: Dict[str, Any], rule_ids: set) -> List[str]:
    errors = validate(record, schema)
    if not isinstance(record, dict):
        return errors
    name = os.path.basename(path)[:-len(".json")]
    rid = record.get("id")
    if rid != name:
        errors.append("id %r must match the file name %r" % (rid, name))
    date = record.get("date")
    if isinstance(rid, str) and isinstance(date, str) and not rid.startswith(date + "-"):
        errors.append("id must start with the date %s" % date)
    folder = os.path.basename(os.path.dirname(path))
    if isinstance(date, str) and folder != date[:4]:
        errors.append("file must be in the folder lab/records/%s/" % date[:4])
    for r in record.get("rule_ids", []) or []:
        if isinstance(r, str) and r not in rule_ids:
            errors.append("rule %s is not in rulebook/rules.json" % r)
    status = record.get("status")
    if status in ("confirmed", "closed") and not record.get("category_confirmed_by"):
        errors.append("a %s record needs category_confirmed_by: the human who confirmed the cause" % status)
    proposal = record.get("proposal") or {}
    if isinstance(proposal, dict) and proposal.get("type") not in (None, "none") and not (proposal.get("evidence") or "").strip():
        errors.append("proposal needs evidence: why the change would have prevented this failure")
    decision = record.get("decision") or {}
    if isinstance(decision, dict):
        state = decision.get("status")
        if state in ("accepted", "rejected", "done") and not (decision.get("decided_by") and decision.get("date")):
            errors.append("a %s decision needs decided_by and date" % state)
        if state == "done" and proposal.get("type") not in (None, "none") and not decision.get("merge_request"):
            errors.append("a done decision needs the merge_request that made the change")
        if status == "closed" and state not in ("rejected", "done"):
            errors.append("a closed record needs a final decision: rejected or done")
        if state in ("accepted", "done") and status == "draft":
            errors.append("a draft record cannot have an accepted decision; a human confirms the record first")
    text = "\n".join(_strings(record))
    if find_secrets(text):
        errors.append("the record contains something that looks like a secret; remove it")
    if EMAIL.search(text):
        errors.append("the record contains an e-mail address; use GitLab usernames")
    return errors


def load_records(root: str) -> Tuple[List[Tuple[str, Any]], List[str]]:
    records, errors = [], []
    for folder, dirs, files in os.walk(root):
        dirs.sort()
        for name in sorted(files):
            if not name.endswith(".json"):
                continue
            path = os.path.join(folder, name)
            try:
                records.append((path, load_json(path)))
            except (OSError, ValueError) as exc:
                errors.append("%s: not valid JSON: %s" % (os.path.relpath(path, ROOT), exc))
    return records, errors


def check(root: str = RECORDS) -> int:
    schema = load_json(SCHEMA)
    rule_ids = {r["id"] for r in load_json(RULEBOOK)["rules"]}
    records, problems = load_records(root)
    for path, record in records:
        for e in check_record(path, record, schema, rule_ids):
            problems.append("%s: %s" % (os.path.relpath(path, ROOT), e))
    for p in problems:
        print("FAIL " + p)
    print("lab: %d record(s) checked, %d problem(s)" % (len(records), len(problems)))
    return 1 if problems else 0


def _key(r: Dict[str, Any]) -> List[Tuple[str, str]]:
    return [(r.get("category", "unknown"), rule) for rule in (r.get("rule_ids") or ["(no rule)"])]


def report(root: str = RECORDS, days: int = 90, min_count: int = 3, today: Optional[datetime.date] = None) -> str:
    today = today or datetime.datetime.now(datetime.timezone.utc).date()
    since = today - datetime.timedelta(days=days)
    records, _ = load_records(root)
    rows = [r for _, r in records if isinstance(r, dict) and _is_date(str(r.get("date", "")))]
    recent = [r for r in rows if datetime.date.fromisoformat(r["date"]) >= since]
    out = ["# haistack lab report", "", "Window: %s to %s (%d days). Records in window: %d of %d." % (since, today, days, len(recent), len(rows)), ""]

    def table(title: str, counter: collections.Counter) -> None:
        out.extend(["## " + title, "", "| Value | Count |", "| --- | ---: |"])
        for value, count in counter.most_common():
            out.append("| %s | %d |" % (value, count))
        if not counter:
            out.append("| (none) | 0 |")
        out.append("")

    table("By cause category", collections.Counter(r.get("category", "unknown") for r in recent))
    table("By stage", collections.Counter(r.get("stage", "?") for r in recent))
    table("By tool", collections.Counter(r.get("tool", "?") for r in recent))
    table("By rule", collections.Counter(rule for r in recent for rule in (r.get("rule_ids") or ["(no rule)"])))

    out.extend(["## Waiting for a human decision", ""])
    waiting = [r for r in rows if (r.get("decision") or {}).get("status") == "open" or r.get("status") == "draft"]
    for r in sorted(waiting, key=lambda r: r["date"]):
        out.append("- %s (%s, %s): %s" % (r["id"], r.get("status"), r.get("category"), (r.get("proposal") or {}).get("description", "")))
    if not waiting:
        out.append("- none")
    out.append("")

    out.extend(["## Repeated causes without an accepted change", "",
                "Category and rule pairs seen at least %d times in the window, with no accepted or done change." % min_count, ""])
    handled = {k for r in rows if (r.get("decision") or {}).get("status") in ("accepted", "done") for k in _key(r)}
    repeated = collections.Counter(k for r in recent for k in _key(r))
    found = False
    for (category, rule), count in repeated.most_common():
        if count >= min_count and (category, rule) not in handled:
            found = True
            out.append("- %s / %s: %d failures" % (category, rule, count))
    if not found:
        out.append("- none")
    out.append("")

    out.extend(["## Changes that did not work", "",
                "Done changes where the same category and rule came back after the decision date.", ""])
    found = False
    for r in rows:
        d = r.get("decision") or {}
        if d.get("status") != "done" or not _is_date(str(d.get("date", ""))):
            continue
        after = [x for x in rows if x is not r and datetime.date.fromisoformat(x["date"]) > datetime.date.fromisoformat(d["date"])
                 and set(_key(x)) & set(_key(r))]
        if after:
            found = True
            out.append("- %s (done %s, %s): came back in %s" % (r["id"], d["date"], d.get("merge_request", ""), ", ".join(x["id"] for x in after)))
    if not found:
        out.append("- none")
    out.append("")
    return "\n".join(out)


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", action="store_true", help="validate every record (CI gate)")
    mode.add_argument("--report", action="store_true", help="print a Markdown report for the harness owners")
    parser.add_argument("--records", default=RECORDS, help="records folder (default lab/records)")
    parser.add_argument("--days", type=int, default=90)
    parser.add_argument("--min-count", type=int, default=3)
    args = parser.parse_args(argv)
    if args.check:
        return check(args.records)
    print(report(args.records, args.days, args.min_count))
    return 0


if __name__ == "__main__":
    sys.exit(main())
