#!/usr/bin/env python3
"""Turn the documents a company already has into haistack knowledge pages.

    python3 knowledge/import_knowledge.py SOURCE KNOWLEDGE_BASE --owner team-ops --classification internal

It reads .md, .txt, .rst, .html, .docx and .csv files under SOURCE and writes one page for each into
KNOWLEDGE_BASE/imported/. It changes nothing in SOURCE and sends nothing anywhere.

* Documents (deployment steps, engineering rules, meeting notes) become text pages.
* Tables (.csv) become a description only: column names, kind of value, number of rows. The rows
  stay where they are, so company data does not get into the knowledge base.
* E-mail addresses are taken out.
* A file is refused, with the reason, when it holds something that looks like a secret, or text that
  looks like orders to an AI tool. After you have read such a text, import it with --accept FILE.
  There is no such option for secrets: take the secret out, and change it, because it was in a file.

You say who owns the pages and whether they are public or internal. Confidential documents do not
belong in the knowledge base: every AI session can read it. The pages are a proposal. Read them, and
bring them in with a merge request.

Python 3.9+, standard library only.
"""
import argparse
import csv
import datetime
import hashlib
import io
import os
import re
import sys
import unicodedata
import zipfile
from html.parser import HTMLParser
from typing import Callable, Dict, Iterator, List, NamedTuple, Optional, Sequence, Set, Tuple
from xml.etree import ElementTree

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "guard"))
import check_knowledge  # noqa: E402

try:
    from haistack_guard.injection import neutralize, scan_text, significant
    from haistack_guard.secrets import find_secrets
except ImportError:
    sys.exit("haistack: import_knowledge.py needs the guard next to it (guard/haistack_guard), to look for secrets and "
             "hidden instructions. Run it from a copy of the haistack repository.")

MAX_BYTES = 2000000
MAX_COLUMNS = 200
WORD = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
VALUE = re.compile(r"^[\s\d.,:/%+\-]*\d[\s\d.,:/%+\-]*(?:[eE][+-]?\d+)?$")


class Refused(Exception):
    """This file cannot be imported. The message says why, for a person."""


# --------------------------------------------------------------------------- read

def decode(data: bytes) -> str:
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return data.decode("utf-16")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("cp1252", "replace")  # older Windows files


def without_front_matter(text: str) -> str:
    """A source file must not choose its own owner or classification."""
    if check_knowledge.front_matter(text) is None:
        return text
    lines = text.splitlines()
    return "\n".join(lines[next(i for i, line in enumerate(lines[1:], 1) if line.strip() == "---") + 1:])


class HtmlText(HTMLParser):
    SKIP = {"script", "style", "template", "noscript", "title"}
    BLOCKS = {"p", "div", "br", "tr", "table", "ul", "ol", "section", "article", "pre", "blockquote"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.out: List[str] = []
        self.skipping = 0

    def handle_starttag(self, tag: str, attrs: List[Tuple[str, Optional[str]]]) -> None:
        if tag in self.SKIP:
            self.skipping += 1
        elif re.match(r"h[1-6]$", tag):
            self.out.append("\n\n" + "#" * int(tag[1]) + " ")
        elif tag == "li":
            self.out.append("\n- ")
        elif tag in self.BLOCKS:
            self.out.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in self.SKIP:
            self.skipping = max(0, self.skipping - 1)
        elif tag in ("td", "th"):
            self.out.append(" | ")
        elif tag in self.BLOCKS or re.match(r"h[1-6]$", tag):
            self.out.append("\n")

    def handle_data(self, data: str) -> None:
        if not self.skipping:
            self.out.append(re.sub(r"\s+", " ", data))


def html_text(data: bytes) -> str:
    parser = HtmlText()
    parser.feed(decode(data))
    parser.close()
    return "".join(parser.out)


def docx_text(data: bytes) -> str:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            with z.open("word/document.xml") as f:
                xml = f.read(MAX_BYTES * 10 + 1)
    except (zipfile.BadZipFile, KeyError, RuntimeError):
        raise Refused("not a readable Word file. Save it again as .docx")
    if len(xml) > MAX_BYTES * 10:
        raise Refused("too large")
    if b"<!DOCTYPE" in xml or b"<!ENTITY" in xml:
        raise Refused("a Word file never needs a DOCTYPE. This one may be an attack")
    try:
        body = ElementTree.fromstring(xml)
    except ElementTree.ParseError:
        raise Refused("not a readable Word file. Save it again as .docx")

    def words(node: ElementTree.Element) -> str:
        return "".join(t.text or "" if t.tag == WORD + "t" else " " for t in node.iter() if t.tag in (WORD + "t", WORD + "tab", WORD + "br"))

    out: List[str] = []
    in_tables: Set[ElementTree.Element] = {p for table in body.iter(WORD + "tbl") for p in table.iter(WORD + "p")}
    for node in body.iter():
        if node.tag == WORD + "tr":
            out.append("- " + " | ".join(words(cell).strip() for cell in node.findall(WORD + "tc")))
        elif node.tag == WORD + "p" and node not in in_tables and words(node).strip():
            style = node.find("%spPr/%spStyle" % (WORD, WORD))
            name = (style.get(WORD + "val") or "") if style is not None else ""
            level = re.match(r"(?i)heading([1-6])$", name)
            listed = node.find("%spPr/%snumPr" % (WORD, WORD)) is not None
            out.append(("#" * int(level.group(1)) + " " if level else "- " if listed else "") + words(node).strip())
    return "\n\n".join(out)


def kind_of(values: Sequence[str]) -> str:
    if not values:
        return "empty"
    if all(re.match(r"^\d{4}-\d{2}-\d{2}|^\d{1,2}[./]\d{1,2}[./]\d{2,4}", v) for v in values):
        return "date"
    return "number" if all(VALUE.match(v) for v in values) else "text"


def describe_table(path: str) -> str:
    """Columns, kinds and row count. Never a value from the table."""
    with open(path, "rb") as f:
        head = f.read(65536)
    encoding = "utf-16" if head[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8-sig"
    try:
        with open(path, encoding=encoding) as f:
            for _ in f:
                pass
    except UnicodeError:
        encoding = "cp1252"
    first = next((line for line in decode(head).splitlines() if line.strip()), "")
    delimiter = max(",;\t|", key=first.count)
    samples: List[List[str]] = []
    with open(path, encoding=encoding, errors="replace", newline="") as f:
        try:
            rows = (row for row in csv.reader(f, delimiter=delimiter) if any(cell.strip() for cell in row))
            header = [cell.strip() for cell in next(rows, [])]
            count = 0
            for row in rows:
                count += 1
                if count <= 200:
                    samples.append([cell.strip() for cell in row])
        except csv.Error as exc:
            raise Refused("not a readable table: %s" % exc)
    if not header or len(header) > MAX_COLUMNS:
        raise Refused("no columns found, or more than %d" % MAX_COLUMNS)
    # Without a header line the first line is data, and data must not go into the page.
    seen = {cell for row in samples for cell in row}
    named = len(set(header)) == len(header) and all(
        h and len(h) <= 60 and not VALUE.match(h) and "@" not in h and h not in seen for h in header)
    if not named:
        header = ["column %d" % (i + 1) for i in range(len(header))]
    lines = ["Only the shape of the table is here. The rows stay in the company system.", "",
             "- Rows: %d%s" % (count if named else count + 1, "" if named else " (the file has no header line, so the columns have no names)"),
             "", "| Column | Kind of value |", "| --- | --- |"]
    for i, name in enumerate(header):
        values = [r[i] for r in samples if i < len(r) and r[i]]
        lines.append("| %s | %s |" % (name.replace("|", "/"), kind_of(values)))
    lines += ["", "## Check and add by hand", "",
              "- Are the column names above names? If the file had no header line, they are data: take them out.",
              "- What one row means, and the unit of each number:", "- Which system it comes from, and who may change it:"]
    return "\n".join(lines)


READERS: Dict[str, Callable[[bytes], str]] = {
    ".md": lambda d: without_front_matter(decode(d)), ".markdown": lambda d: without_front_matter(decode(d)),
    ".txt": decode, ".rst": decode, ".html": html_text, ".htm": html_text, ".docx": docx_text}


def read(path: str) -> Tuple[str, bool]:
    """(text, is it a table)"""
    ext = os.path.splitext(path)[1].lower()
    if ext == ".csv":
        return describe_table(path), True
    if ext not in READERS:
        raise Refused("cannot read %s files. Save it as Word, HTML, text or CSV" % (ext or "such"))
    if os.path.getsize(path) > MAX_BYTES:
        raise Refused("larger than %d MB. Split it: small pages are easier to find and to keep right" % (MAX_BYTES // 1000000))
    with open(path, "rb") as f:
        text = READERS[ext](f.read())
    text = re.sub(r"\n{3,}", "\n\n", "\n".join(line.rstrip() for line in text.replace("\r\n", "\n").split("\n"))).strip()
    if not text:
        raise Refused("no text in it")
    return text, False


# --------------------------------------------------------------------------- write

def one_line(text: str, limit: int = 100) -> str:
    return re.sub(r"[\s\"'#:`<>|\[\]]+", " ", neutralize(text)).strip()[:limit].strip()


def page_name(rel: str) -> str:
    plain = unicodedata.normalize("NFKD", rel).encode("ascii", "ignore").decode().lower()
    slug = re.sub(r"[^a-z0-9]+", "-", os.path.splitext(plain)[0]).strip("-")[:80]
    return "%s-%s.md" % (slug or "page", hashlib.sha256(rel.encode("utf-8", "surrogatepass")).hexdigest()[:6])


class Options(NamedTuple):
    owner: str
    classification: str
    kind: str
    review_by: datetime.date
    today: datetime.date


def make_page(path: str, rel: str, options: Options, accepted: bool) -> Tuple[str, int]:
    """The finished page, and how many e-mail addresses were taken out."""
    text, table = read(path)
    if find_secrets(text):
        raise Refused("SECRET: something in it looks like a password, key or token. Take it out of the file and change it")
    text, emails = check_knowledge.EMAIL.subn("[e-mail removed]", text)
    findings = significant(scan_text(text, limit=len(text)))
    if findings and not accepted:
        raise Refused("READ IT FIRST: it holds text that looks like orders to an AI tool (%s): \"%s\". If it is harmless, "
                      "run again with --accept" % (findings[0].kind, neutralize(findings[0].snippet)))
    heading = re.search(r"^#\s+(.+)$", text, re.M)
    title = one_line(heading.group(1) if heading and not table else os.path.splitext(os.path.basename(rel))[0]) or "Imported page"
    page = "\n".join(["---", "title: %s" % title, "type: %s" % ("data" if table else options.kind), "owner: %s" % options.owner,
                      "classification: %s" % options.classification, "review_by: %s" % options.review_by.isoformat(),
                      "source: %s" % one_line(rel, 200), "---", ""])
    page += ("" if heading and not table else "\n# %s\n" % title) + "\n" + text + "\n"
    errors, _ = check_knowledge.check_page(rel, page, options.today, 0)
    if errors:
        raise Refused("; ".join(errors))
    return page, emails


def files(source: str, skip: str) -> Iterator[str]:
    if os.path.isfile(source):
        yield source
        return
    for folder, dirs, names in os.walk(source):
        dirs[:] = sorted(d for d in dirs if not d.startswith(".") and d != "node_modules"
                         and os.path.realpath(os.path.join(folder, d)) != skip)
        for name in sorted(names):
            path = os.path.join(folder, name)
            if not name.startswith((".", "~$")) and not os.path.islink(path):
                yield path


def main(argv: Optional[Sequence[str]] = None) -> int:
    p = argparse.ArgumentParser(description="Turn company documents into haistack knowledge pages.")
    p.add_argument("source", help="a file, or a folder with documents")
    p.add_argument("knowledge_base", help="your copy of the knowledge repository")
    p.add_argument("--owner", required=True, help="GitLab group or username that keeps these pages right")
    p.add_argument("--classification", required=True, choices=sorted(check_knowledge.ALLOWED_CLASSES),
                   help="who may read these documents. Confidential documents cannot be imported")
    p.add_argument("--type", default="process", choices=sorted(check_knowledge.TYPES - {"data"}), help="kind of page (default: process)")
    p.add_argument("--review-days", type=int, default=90, help="the owner checks the pages again after this many days")
    p.add_argument("--accept", action="append", default=[], metavar="FILE", help="you read this file and its text is harmless")
    p.add_argument("--replace", action="store_true", help="write over pages from an earlier import")
    p.add_argument("--dry-run", action="store_true", help="only show what would happen")
    args = p.parse_args(argv)
    if not re.match(r"^[A-Za-z0-9][\w./-]*$", args.owner):
        p.error("--owner must be a GitLab group or username, not a name or an e-mail address")
    if not os.path.exists(args.source):
        p.error("there is no %s" % args.source)
    if args.review_days < 1:
        p.error("--review-days must be at least 1")
    today = datetime.datetime.now(datetime.timezone.utc).date()
    options = Options(args.owner, args.classification, args.type, today + datetime.timedelta(days=args.review_days), today)
    target = os.path.join(args.knowledge_base, "imported")
    accepted = {os.path.realpath(a) for a in args.accept}
    base = args.source if os.path.isdir(args.source) else os.path.dirname(args.source)
    done, removed, refused = 0, 0, []
    for path in files(args.source, os.path.realpath(target)):
        rel = os.path.relpath(path, base or ".").replace(os.sep, "/")
        out = os.path.join(target, page_name(rel))
        try:
            page, emails = make_page(path, rel, options, os.path.realpath(path) in accepted)
            if os.path.exists(out) and not args.replace:
                raise Refused("%s exists already. Use --replace to write over it" % os.path.basename(out))
            if not args.dry_run:
                os.makedirs(target, exist_ok=True)
                with open(out, "w", encoding="utf-8", newline="\n") as f:
                    f.write(page)
        except (Refused, OSError) as exc:
            refused.append("%s: %s" % (one_line(rel, 200), exc))
            continue
        done, removed = done + 1, removed + emails
        print("%s %s -> imported/%s" % ("would import" if args.dry_run else "imported", one_line(rel, 200), os.path.basename(out)))
    print("\nknowledge: %d page(s), %d e-mail address(es) taken out, %d file(s) not imported" % (done, removed, len(refused)))
    for line in refused:
        print("  NOT IMPORTED %s" % line)
    if done and not args.dry_run:
        print("\nNext: read the pages, correct them, and open a merge request in the knowledge repository.")
    return 1 if refused or not done else 0


if __name__ == "__main__":
    sys.exit(main())
