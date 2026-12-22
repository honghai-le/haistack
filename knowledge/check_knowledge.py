#!/usr/bin/env python3
"""Check a haistack knowledge base before the knowledge MCP serves it to AI tools.

    python3 check_knowledge.py PATH [--today YYYY-MM-DD] [--warn-days 30]

Every Markdown page (except README.md and files under templates/) starts with front matter:

    ---
    title: Billing service
    type: service | process | data | decision | glossary | runbook | lesson
    owner: team-billing            # a GitLab group or username, never an e-mail address
    classification: internal       # public | internal  (confidential pages do not belong here)
    review_by: 2027-06-30          # the owner checks the page again by this date
    ---

The check fails when a page has no front matter, misses a field, has a classification
the AI tools may not read, is past its review date, or contains something that looks like
a secret or an e-mail address. It warns for pages that are due for review within
--warn-days. Old pages are worse than no pages: agents trust what they read.

Python 3.9+, standard library only.
"""
import argparse
import datetime
import os
import re
import sys
from typing import Dict, List, Optional, Tuple

HERE = os.path.dirname(os.path.abspath(__file__))
REQUIRED = ("title", "type", "owner", "classification", "review_by")
TYPES = {"service", "process", "data", "decision", "glossary", "runbook", "lesson"}
ALLOWED_CLASSES = {"public", "internal"}
EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")

try:
    sys.path.insert(0, os.path.join(os.path.dirname(HERE), "guard"))
    from haistack_guard.secrets import find_secrets  # type: ignore
except ImportError:  # pragma: no cover - the checker copied without the guard
    _FALLBACK = [re.compile(p) for p in (r"AKIA[0-9A-Z]{16}", r"glpat-[0-9A-Za-z_-]{20,}", r"-----BEGIN [A-Z ]*PRIVATE KEY-----")]

    def find_secrets(text):  # type: ignore
        return [m for rx in _FALLBACK for m in rx.finditer(text)]


def front_matter(text: str) -> Optional[Dict[str, str]]:
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return None
    fields: Dict[str, str] = {}
    for line in lines[1:]:
        if line.strip() == "---":
            return fields
        if ":" in line and not line.startswith((" ", "\t", "#")):
            key, value = line.split(":", 1)
            fields[key.strip()] = value.split(" #", 1)[0].strip().strip('"').strip("'")
    return None


def check_page(path: str, text: str, today: datetime.date, warn_days: int) -> Tuple[List[str], List[str]]:
    errors: List[str] = []
    warnings: List[str] = []
    fm = front_matter(text)
    if fm is None:
        return ["no front matter (see knowledge/README.md)"], []
    for key in REQUIRED:
        if not fm.get(key):
            errors.append("missing %s" % key)
    if fm.get("type") and fm["type"] not in TYPES:
        errors.append("type must be one of %s" % ", ".join(sorted(TYPES)))
    cls = fm.get("classification")
    if cls and cls not in ALLOWED_CLASSES:
        errors.append("classification %s: AI tools may read only public and internal pages; move this page out of the knowledge base" % cls)
    review = fm.get("review_by")
    if review:
        try:
            due = datetime.date.fromisoformat(review)
        except ValueError:
            errors.append("review_by must be a date like 2027-06-30")
        else:
            if due < today:
                errors.append("review date %s has passed; the owner (%s) must check the page and set a new date" % (due, fm.get("owner", "?")))
            elif due <= today + datetime.timedelta(days=warn_days):
                warnings.append("review due on %s" % due)
    if find_secrets(text):
        errors.append("contains something that looks like a secret")
    if EMAIL.search(text):
        errors.append("contains an e-mail address; use GitLab groups or usernames")
    return errors, warnings


def pages(root: str) -> List[str]:
    found = []
    for folder, dirs, files in os.walk(root):
        dirs[:] = sorted(d for d in dirs if d not in ("templates", ".git", "node_modules"))
        for name in sorted(files):
            if name.endswith(".md") and name != "README.md":
                found.append(os.path.join(folder, name))
    return found


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Check a haistack knowledge base.")
    parser.add_argument("path", help="knowledge base folder")
    parser.add_argument("--today", type=datetime.date.fromisoformat, default=datetime.datetime.now(datetime.timezone.utc).date())
    parser.add_argument("--warn-days", type=int, default=30)
    args = parser.parse_args(argv)
    failed = 0
    found = pages(args.path)
    for path in found:
        with open(path, encoding="utf-8") as f:
            errors, warnings = check_page(path, f.read(), args.today, args.warn_days)
        rel = os.path.relpath(path, args.path)
        for e in errors:
            print("FAIL %s: %s" % (rel, e))
        for w in warnings:
            print("WARN %s: %s" % (rel, w))
        failed += bool(errors)
    print("knowledge: %d page(s) checked, %d failed" % (len(found), failed))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
