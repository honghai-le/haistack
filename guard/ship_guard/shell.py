"""Split shell commands into simple commands for policy checks.

This is a tripwire, not a sandbox. A determined program can hide what it
does (for example ``python -c``). The real limits are the OS sandbox, the
network allowlist and least-privilege credentials. This parser makes the
common cases visible and marks commands it cannot read as suspicious.
"""
from __future__ import annotations

import re
import shlex
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

SEPARATOR_CHARS = set(";&|()")
REDIRECT_CHARS = set("<>&")
_ASSIGN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
_BACKTICKS = re.compile(r"`([^`]*)`")
_HEREDOC = re.compile(r"<<(-?)[ \t]*(?:'([^'\n]*)'|\"([^\"\n]*)\"|\\?([^\s;&|()<>'\"]+))")
_PS_ASSIGN = re.compile(r"^\$[\w:]+=")
_CMD_VAR = re.compile(r"%[A-Za-z_][A-Za-z0-9_]*%")
# Words that start a compound command. The real command follows them.
SKIP_WORDS = {"if", "then", "else", "elif", "fi", "do", "done", "while", "until", "!", "{", "}", "esac",
              "coproc", "select", "in"}

SHELLS = {"bash", "sh", "zsh", "dash", "ksh", "fish", "ash", "busybox"}
POWERSHELLS = {"pwsh", "powershell"}
INTERPRETERS = SHELLS | POWERSHELLS | {"python", "python3", "py", "node", "perl", "ruby", "php", "deno", "bun"}
WRAPPERS = {
    "sudo", "doas", "nohup", "time", "nice", "command", "builtin", "exec", "stdbuf", "unbuffer",
    "xargs", "watch", "caffeinate", "timeout", "env", "npx", "bunx", "pnpx", "uvx", "pipx",
    "start-process", "saps", "start",
}
RUNNERS = {"npx", "bunx", "pnpx", "uvx", "pipx", "npm exec", "pnpm dlx", "yarn dlx", "pnpm exec", "npm x"}
FLAGS_WITH_VALUE = {"-u", "-g", "-n", "-I", "-P", "-L", "-s", "-p", "--package", "-C", "-E"}
MAX_DEPTH = 4


@dataclass
class Segment:
    cmd: str
    args: List[str]
    env: Dict[str, str] = field(default_factory=dict)
    inline_code: str = ""
    redirect_targets: List[str] = field(default_factory=list)
    inputs: List[str] = field(default_factory=list)
    wrappers: List[str] = field(default_factory=list)
    # The full command expands $..., ${...}, $(...) or backticks, so some text is only known at run time.
    expansion: bool = False

    @property
    def writes(self) -> bool:
        return bool(self.redirect_targets)


@dataclass
class Parsed:
    segments: List[Segment] = field(default_factory=list)
    tokens: List[str] = field(default_factory=list)
    parse_error: bool = False
    obfuscated: bool = False
    # The command name is built at run time ($X, $(...)), so nobody can tell what runs.
    computed: bool = False

    def merge(self, other: "Parsed") -> None:
        self.segments.extend(other.segments)
        self.tokens.extend(other.tokens)
        self.parse_error = self.parse_error or other.parse_error
        self.obfuscated = self.obfuscated or other.obfuscated
        self.computed = self.computed or other.computed


def command_name(token: str) -> str:
    name = re.split(r"[\\/]", token)[-1].lower()
    for ext in (".exe", ".cmd", ".bat", ".ps1", ".sh", ".com"):
        if name.endswith(ext):
            return name[: -len(ext)]
    return name


def _tokenize(text: str, keep_backslashes: bool) -> List[str]:
    lex = shlex.shlex(text, posix=True, punctuation_chars=True)
    lex.whitespace_split = True
    lex.commenters = ""
    if keep_backslashes:
        lex.escape = ""
    return list(lex)


def _preprocess(text: str, dialect: str) -> Tuple[str, List[Tuple[str, str]]]:
    """Read the text the way a shell does before it splits words.

    Returns the code text and the heredocs as (command line, body) pairs.
    Newlines outside quotes become " ; ". Newlines inside quotes stay. Comments
    are removed. Heredoc bodies and PowerShell here-strings are taken out, so a
    quote character inside them cannot hide the commands that follow.
    Raises ValueError for an unclosed quote or here-string.
    """
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    ps = dialect == "powershell"
    esc = "`" if ps else "\\"
    out: List[str] = []
    heredocs: List[Tuple[str, str]] = []
    pending: List[Tuple[str, bool]] = []
    line_start = 0
    quote: Optional[str] = None
    i, n = 0, len(text)
    while i < n:
        c = text[i]
        if quote == "'":
            out.append(c)
            if c == "'":
                quote = None
            i += 1
            continue
        if quote == '"':
            if c == esc:
                out.append(text[i:i + 2])
                i += 2
                continue
            out.append(c)
            if c == '"':
                quote = None
            i += 1
            continue
        # Outside quotes.
        if c == esc:
            if text[i + 1:i + 2] == "\n":  # line continuation
                i += 2
                continue
            out.append(text[i:i + 2])
            i += 2
            continue
        if ps and c == "@" and text[i + 1:i + 2] in ("'", '"') and text[i + 2:i + 3] == "\n":
            close = "\n" + text[i + 1] + "@"
            end = text.find(close, i + 3)
            if end < 0:
                raise ValueError("unclosed here-string")
            out.append(" " + shlex.quote(text[i + 3:end]) + " ")
            i = end + len(close)
            continue
        if ps and c == "<" and text[i + 1:i + 2] == "#":
            end = text.find("#>", i + 2)
            if end < 0:
                raise ValueError("unclosed block comment")
            i = end + 2
            continue
        if c == "#" and (not out or out[-1][-1:] in (" ", "\t", ";", "&", "|", "(", ")", "\n")):
            while i < n and text[i] != "\n":
                i += 1
            continue
        if c in ("'", '"'):
            quote = c
            out.append(c)
            i += 1
            continue
        if not ps and text.startswith("<<", i) and not text.startswith("<<<", i):
            m = _HEREDOC.match(text, i)
            if m:
                word = next(g for g in (m.group(2), m.group(3), m.group(4)) if g is not None)
                pending.append((word, m.group(1) == "-"))
                out.append(" << ")
                i = m.end()
                continue
        if c == "\n":
            line = "".join(out[line_start:])
            out.append(" ; ")
            i += 1
            for word, strip_tabs in pending:
                body: List[str] = []
                while i < n:
                    j = text.find("\n", i)
                    j = n if j < 0 else j
                    row = text[i:j]
                    i = j + 1
                    if (row.lstrip("\t") if strip_tabs else row) == word:
                        break
                    body.append(row)
                heredocs.append((line, "\n".join(body)))
            pending = []
            line_start = len(out)
            continue
        out.append(c)
        i += 1
    if quote is not None:
        raise ValueError("unclosed quote")
    for _ in pending:
        heredocs.append(("".join(out[line_start:]), ""))
    return "".join(out), heredocs


def has_expansion(text: str, dialect: str = "bash") -> bool:
    """True when the shell would expand $name, ${...}, $(...) or (bash) backticks in ``text``.

    Text in single quotes is literal. Over-reports in heredocs and comments, which is safe.
    """
    i, n, quote = 0, len(text), ""
    while i < n:
        c = text[i]
        if quote == "'":
            if c == "'":
                quote = ""
            i += 1
            continue
        if c == ("`" if dialect == "powershell" else "\\"):
            i += 2
            continue
        if c == "'" and not quote:
            quote = "'"
        elif c == '"':
            quote = "" if quote == '"' else '"'
        elif c == "$" and i + 1 < n and (text[i + 1].isalnum() or text[i + 1] in "({_@*#?!-$"):
            return True
        elif c == "`" and dialect != "powershell":
            return True
        i += 1
    return False


def _substitutions(text: str) -> Tuple[List[str], bool]:
    """Find the outermost $(...), <(...) and >(...) with nested parentheses, and backticks."""
    found: List[str] = []
    broken = False
    i = 0
    while i < len(text) - 1:
        if text[i] in "$<>" and text[i + 1] == "(":
            depth, j = 1, i + 2
            while j < len(text) and depth:
                if text[j] == "(":
                    depth += 1
                elif text[j] == ")":
                    depth -= 1
                j += 1
            if depth:
                broken = True
                found.append(text[i + 2:])
                break
            found.append(text[i + 2:j - 1])
            i = j
            continue
        i += 1
    found.extend(_BACKTICKS.findall(text))
    return found, broken


def _fallback_tokens(text: str) -> List[str]:
    return re.findall(r"[^\s;&|()]+|[;&|()]+", text)


def _split(tokens: List[str]) -> List[List[str]]:
    groups: List[List[str]] = []
    current: List[str] = []
    for t in tokens:
        if t and all(c in SEPARATOR_CHARS for c in t):
            if current:
                groups.append(current)
                current = []
        else:
            current.append(t)
    if current:
        groups.append(current)
    return groups


def parse(command: str, dialect: str = "bash", depth: int = 0) -> Parsed:
    result = Parsed()
    if depth > MAX_DEPTH:
        result.obfuscated = True
        return result
    command = command or ""
    keep = dialect == "powershell"
    heredocs: List[Tuple[str, str]] = []
    try:
        code, heredocs = _preprocess(command, dialect)
        tokens = _tokenize(code, keep_backslashes=keep)
    except ValueError:
        result.parse_error = True
        code = command.replace("\n", " ; ")
        tokens = _fallback_tokens(code)
    result.tokens.extend(tokens)
    # A second pass keeps Windows paths intact for path checks.
    try:
        result.tokens.extend(_tokenize(code, keep_backslashes=True))
    except ValueError:
        result.tokens.extend(code.split())

    for group in _split(tokens):
        _add_segment(result, group, dialect, depth)

    for line, body in heredocs:
        _add_heredoc(result, line, body, dialect, depth)

    inner_parts, broken = _substitutions(command)
    result.parse_error = result.parse_error or broken
    for inner in inner_parts:
        if inner.strip():
            result.merge(parse(inner, dialect, depth + 1))
    if depth == 0 and has_expansion(command, dialect):
        for seg in result.segments:
            seg.expansion = True
    return result


def _add_heredoc(result: Parsed, line: str, body: str, dialect: str, depth: int) -> None:
    """A heredoc body is data, unless the command that reads it is a shell or an interpreter."""
    if not body.strip():
        return
    names = {seg.cmd for seg in parse(line, dialect, depth + 1).segments}
    if names & SHELLS:
        result.merge(parse(body, "bash", depth + 1))
    elif names & POWERSHELLS:
        result.merge(parse(body, "powershell", depth + 1))
    else:
        for name in sorted(names & INTERPRETERS):
            result.segments.append(Segment(cmd=name, args=[], inline_code=body))


def _skip_options(tokens: List[str], start: int, env: Dict[str, str]) -> int:
    j = start
    while j < len(tokens) and (tokens[j].startswith("-") or _ASSIGN.match(tokens[j])):
        if _ASSIGN.match(tokens[j]):
            k, v = tokens[j].split("=", 1)
            env[k] = v
        elif tokens[j] in FLAGS_WITH_VALUE:
            j += 1
        j += 1
    return j


def _is_redirect(token: str) -> bool:
    return bool(token) and set(token) <= REDIRECT_CHARS


def _add_segment(result: Parsed, group: List[str], dialect: str, depth: int) -> None:
    toks: List[str] = []
    targets: List[str] = []
    inputs: List[str] = []
    k = 0
    while k < len(group):
        t = group[k]
        if t.startswith("<<"):
            # A heredoc (<<WORD, its body is handled apart) or a here-string (<<< text). Not a file.
            k += 1 if t == "<<" else 2
            continue
        if _is_redirect(t):
            nxt = group[k + 1] if k + 1 < len(group) else ""
            if ">" in t:
                # "2>&1" style duplicates a file descriptor; it writes no file.
                if nxt and not (t.endswith("&") and nxt.isdigit()) and nxt != "-":
                    targets.append(nxt)
            elif "<" in t and nxt:
                inputs.append(nxt)
            k += 2
            continue
        toks.append(t)
        k += 1
    # A trailing file descriptor number before a redirect, as in "cmd 2>/dev/null".
    toks = [t for i, t in enumerate(toks) if not (t.isdigit() and i == len(toks) - 1 and targets)]

    env: Dict[str, str] = {}
    wrappers: List[str] = []
    i = 0
    while i < len(toks) and _ASSIGN.match(toks[i]):
        key, value = toks[i].split("=", 1)
        env[key] = value
        i += 1
    while i < len(toks):
        if toks[i] in SKIP_WORDS:
            i += 1
            continue
        if toks[i] == "function":
            i += 2
            continue
        name = command_name(toks[i])
        if name not in WRAPPERS:
            break
        j = _skip_options(toks, i + 1, env)
        if name == "timeout" and j < len(toks):
            j += 1
        if j >= len(toks):
            break
        wrappers.append(name)
        i = j
    if i >= len(toks):
        return

    while i < len(toks) and toks[i] in SKIP_WORDS:
        i += 1
    if dialect == "powershell" and i < len(toks) and toks[i].startswith("$"):
        # A PowerShell assignment: "$x = <expression>" or "$env:X=1". The expression may run a command.
        if i + 1 < len(toks) and toks[i + 1] in ("=", "+=", "-=", "*=", "/=", "??="):
            i += 2
        elif _PS_ASSIGN.match(toks[i]):
            i += 1
    if i >= len(toks):
        return
    if _is_computed(toks[i], dialect):
        result.computed = True
    cmd = command_name(toks[i])
    args = toks[i + 1:]

    # npm exec / pnpm dlx / yarn dlx run another command.
    while cmd in ("npm", "pnpm", "yarn") and args and args[0] in ("exec", "dlx", "x"):
        j = _skip_options(args, 1, env)
        if j >= len(args):
            break
        wrappers.append(cmd + " " + args[0])
        cmd = command_name(args[j])
        args = args[j + 1:]

    inline = ""
    if re.match(r"^(python[0-9.]*|py)$", cmd) and args:
        if args[0] == "-m" and len(args) > 1:
            cmd = command_name(args[1])
            args = args[2:]
        elif "-c" in args:
            k = args.index("-c")
            inline = args[k + 1] if k + 1 < len(args) else ""
    elif cmd in ("node", "deno", "bun", "perl", "ruby", "php") and args:
        for flag in ("-e", "--eval", "-p", "--print", "-r"):
            if flag in args:
                k = args.index(flag)
                inline = args[k + 1] if k + 1 < len(args) else ""
                break

    if cmd in SHELLS and "-c" in args:
        k = args.index("-c")
        if k + 1 < len(args):
            result.merge(parse(args[k + 1], "bash", depth + 1))
    elif cmd in POWERSHELLS:
        lowered = [a.lower() for a in args]
        for k, a in enumerate(lowered):
            if a in ("-e", "-ec", "-en", "-enc", "-encodedcommand"):
                result.obfuscated = True
            if a in ("-c", "-command", "/c") and k + 1 < len(args):
                result.merge(parse(" ".join(args[k + 1:]), "powershell", depth + 1))
                break
    elif cmd == "cmd":
        lowered = [a.lower() for a in args]
        for k, a in enumerate(lowered):
            if a in ("/c", "/k") and k + 1 < len(args):
                result.merge(parse(" ".join(args[k + 1:]), "powershell", depth + 1))
                break
    elif cmd in ("eval", "invoke-expression", "iex"):
        result.merge(parse(" ".join(args), dialect, depth + 1))

    result.segments.append(Segment(cmd=cmd, args=args, env=env, inline_code=inline,
                                   redirect_targets=targets, inputs=inputs, wrappers=wrappers))


def _is_computed(token: str, dialect: str) -> bool:
    """True when the command name comes from a variable or a substitution."""
    if "$" in token or ("`" in token and dialect != "powershell"):
        return True
    return bool(_CMD_VAR.search(token))


def positionals(args: List[str]) -> List[str]:
    return [a for a in args if not a.startswith("-")]
