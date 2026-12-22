#!/usr/bin/env python3
"""Change the board label names to the ones your GitLab board uses.

    python3 tools/rename_labels.py "status::in-review=status::review" "phase::qa=phase::testing"
    python3 tools/rename_labels.py --dry-run "type::chore=type::task"

It changes every file of the repository that uses a name (rulebook/labels.json, skills,
templates, docs, tests) and then renders the guard policy and the other generated files.
Run it before the rollout. It does not touch GitLab.

To add or remove a label, edit rulebook/labels.json and run tools/render.py.
Standard library only.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from typing import Dict, List

import render


def parse(pairs: List[str], known: List[str]) -> Dict[str, str]:
    names: Dict[str, str] = {}
    for pair in pairs:
        old, sep, new = pair.partition("=")
        old, new = old.strip(), new.strip()
        if not sep or not new:
            raise ValueError("%r: write OLD=NEW" % pair)
        if old not in known:
            raise ValueError("%r is not in rulebook/labels.json. Known labels: %s" % (old, ", ".join(known)))
        if not re.fullmatch(r"[A-Za-z0-9][\w -]*(?:::[A-Za-z0-9][\w -]*)+", new) or new != " ".join(new.split()):
            raise ValueError("%r is not a scoped label such as status::review" % new)
        names[old] = new
    after = [names.get(n, n) for n in known]
    if len(set(after)) != len(after):
        raise ValueError("two labels would get the same name")
    return names


def replace(text: str, names: Dict[str, str]) -> str:
    """One pass over the text, so swapping two names works."""
    rx = re.compile(r"(?<![\w:])(?:%s)(?![\w-])" % "|".join(re.escape(n) for n in sorted(names, key=len, reverse=True)))
    return rx.sub(lambda m: names[m.group(0)], text)


def main(argv: List[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("pairs", nargs="+", metavar="OLD=NEW")
    parser.add_argument("--dry-run", action="store_true", help="only list the files that would change")
    args = parser.parse_args(argv)
    try:
        names = parse(args.pairs, render.board.load().names)
        with open(render.board.LABELS, "r", encoding="utf-8") as f:
            render.board.Board(json.loads(replace(f.read(), names)))  # check the result before any file changes
    except (ValueError, OSError, render.board.BoardError) as exc:
        print(exc, file=sys.stderr)
        return 1
    for path, text in list(render.text_files()):
        new = replace(text, names)
        if new == text:
            continue
        print("would change" if args.dry_run else "changed", os.path.relpath(path, render.ROOT).replace("\\", "/"))
        if not args.dry_run:
            with open(path, "w", encoding="utf-8", newline="\n") as f:
                f.write(new)
    return 0 if args.dry_run else render.main([])


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
