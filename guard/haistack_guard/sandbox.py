"""Run one command in a throwaway container: no network, no keys, a time limit.

    haistack-sandbox -- ./scripts/verify.sh
    haistack-sandbox -- npm test

The command sees a copy of the project and nothing else of the machine:

* no network. When the project asks for a test database, both share one closed
  network that holds only the two of them, without a way to this machine;
* no keys: no environment variables of the caller, no home folder. Secret files
  in the project (``paths.secret`` in the guard policy) and the Git
  configuration are replaced by empty files;
* the project itself is read-only. The command works on a copy, so it cannot
  plant a Git hook or change a file that runs later outside the sandbox;
* a limit for time, memory, processes and output.

The test database is new for each run and deleted after it. The ``prepare``
commands (migrations, seed data) run as the user "migrator". The command itself
runs as the user "agent", which may read and change rows but owns nothing, so
it cannot drop, alter or truncate a table.

A repository sets this in ``.ai-policy.json``. The guard policy sets the upper limits.

    "sandbox": {
      "image": "registry.example.com/build/node:24",
      "database": "postgres:16-alpine",
      "prepare": ["npm run migrate", "npm run seed"],
      "minutes": 15
    }

Images are never downloaded here, because an image name can carry data out. An
administrator pulls them. Exit code: the command's own, 124 after the time limit,
125 when the sandbox could not start.
"""
from __future__ import annotations

import os
import secrets
import signal
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Tuple

from .audit import AuditLog, preview
from .config import Context, PolicyError, build_context, kill_switch_reason
from .globmatch import is_inside, match_path, path_candidates
from .secrets import redact

TIMED_OUT, NOT_STARTED = 124, 125
LABEL = "haistack.until"
SKIP_FOLDERS = {"node_modules", ".venv", "venv", "__pycache__"}
MAX_HIDDEN = 500
# Copy everything except .git, which stays a read-only link: it can be large, and nothing may change it.
START = """set -e
cd /src
for f in * .[!.]* ..?*; do
  if [ -e "$f" ] || [ -L "$f" ]; then
    if [ "$f" = .git ]; then ln -s /src/.git /work/.git; else cp -RP "$f" /work/; fi
  fi
done
cd /work
exec "$@"
"""


class SandboxError(Exception):
    """The sandbox cannot start. The message says why. Nothing ran."""


class TimeUp(Exception):
    pass


@dataclass
class Settings:
    image: str
    database: str
    prepare: List[str]
    seconds: float
    engine: str
    memory: str
    cpus: str
    pids: int
    max_output: int


def read_settings(ctx: Context) -> Settings:
    limits = ctx.policy.get("sandbox")
    if not isinstance(limits, dict):
        raise SandboxError("the guard policy has no sandbox section")
    repo = ctx.repo_policy.get("sandbox") or {}
    image, database, prepare = repo.get("image") or "", repo.get("database") or "", repo.get("prepare") or []
    if not isinstance(image, str) or not image or image.startswith("-"):
        raise SandboxError("set sandbox.image in .ai-policy.json: the container image with the tools of this project")
    if not isinstance(database, str) or (database and database.split("/")[-1].split(":")[0] != "postgres"):
        raise SandboxError("sandbox.database must be a postgres image, or empty. haistack cannot start others yet")
    if not isinstance(prepare, list) or not all(isinstance(c, str) and c.strip() for c in prepare):
        raise SandboxError("sandbox.prepare must be a list of commands")
    if prepare and not database:
        raise SandboxError("sandbox.prepare fills the test database, so it needs sandbox.database")
    minutes = repo.get("minutes", limits["max_minutes"])
    if isinstance(minutes, bool) or not isinstance(minutes, (int, float)) or minutes <= 0:
        raise SandboxError("sandbox.minutes must be a number above 0")
    return Settings(image, database, prepare, min(minutes, limits["max_minutes"]) * 60, limits["engine"],
                    str(limits["memory"]), str(limits["cpus"]), int(limits["max_processes"]), int(limits["max_output_chars"]))


def check_project(ctx: Context) -> str:
    kill = kill_switch_reason(ctx)
    if kill:
        raise SandboxError("[HS-000] the haistack kill switch is on (%s)" % kill)
    if ctx.repo_policy.get("classification") == "restricted":
        raise SandboxError("[HS-103] this repository is restricted. AI tools may not work on it")
    root = os.path.realpath(ctx.project_root)
    if is_inside(os.path.realpath(ctx.user_home), root):
        raise SandboxError("the project folder %s holds a home folder. Run this inside one project" % root)
    if "," in root:
        raise SandboxError("the project path must not contain a comma")
    return root


def hidden_files(ctx: Context, root: str) -> List[str]:
    """Files whose content must not reach the command: secrets, and Git settings, which can hold a token."""
    paths = ctx.policy["paths"]
    out: List[str] = []
    for folder, dirs, names in os.walk(root):
        dirs[:] = [d for d in dirs if d not in SKIP_FOLDERS]
        in_git = ".git" in os.path.relpath(folder, root).split(os.sep)
        for name in names:
            full = os.path.join(folder, name)
            if os.path.islink(full):
                continue  # a link leads to nothing in the container, or to a file that is checked itself
            if in_git:
                secret = name.startswith("config") or name in ("credentials", "FETCH_HEAD")
            else:
                c = path_candidates(full, root, ctx.user_home, root)
                secret = (match_path(paths["secret"], c, ctx.user_home, ctx.tmp)
                          and not match_path(paths.get("secret_exceptions", []), c, ctx.user_home, ctx.tmp))
            if secret:
                rel = os.path.relpath(full, root).replace(os.sep, "/")
                if "," in rel:
                    raise SandboxError("cannot hide the secret file %s: its path has a comma" % rel)
                out.append(rel)
    if len(out) > MAX_HIDDEN:
        raise SandboxError("more than %d secret files in the project. Take them out first" % MAX_HIDDEN)
    return sorted(out)


def roles_sql(migrator: str, agent: str) -> str:
    # The command reaches the server on 127.0.0.1, where PostgreSQL asks for no password by default.
    return """
DO $$ BEGIN
  IF EXISTS (SELECT FROM pg_hba_file_rules WHERE type <> 'local' AND auth_method = 'trust') THEN
    RAISE EXCEPTION 'this database image lets every user in without a password';
  END IF;
END $$;
CREATE ROLE migrator LOGIN PASSWORD '%s';
CREATE ROLE agent LOGIN PASSWORD '%s';
CREATE DATABASE app OWNER migrator;
REVOKE ALL ON DATABASE app, postgres, template1 FROM PUBLIC;
GRANT CONNECT ON DATABASE app TO agent;
\\connect app
ALTER SCHEMA public OWNER TO migrator;
REVOKE ALL ON SCHEMA public FROM PUBLIC;
GRANT USAGE ON SCHEMA public TO agent;
ALTER DEFAULT PRIVILEGES FOR ROLE migrator GRANT USAGE ON SCHEMAS TO agent;
ALTER DEFAULT PRIVILEGES FOR ROLE migrator GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO agent;
ALTER DEFAULT PRIVILEGES FOR ROLE migrator GRANT USAGE, SELECT ON SEQUENCES TO agent;
""" % (migrator, agent)


def database_env(user: str, password: str) -> Dict[str, str]:
    return {"DATABASE_URL": "postgresql://%s:%s@127.0.0.1:5432/app" % (user, password),
            "PGHOST": "127.0.0.1", "PGUSER": user, "PGPASSWORD": password, "PGDATABASE": "app"}


@dataclass
class Run:
    settings: Settings
    root: str
    hidden: List[str]
    name: str = field(default_factory=lambda: "haistack-" + secrets.token_hex(6))

    def __post_init__(self) -> None:
        self.deadline = time.monotonic() + self.settings.seconds
        self.until = str(int(time.time() + self.settings.seconds) + 60)
        self.network = "none"
        # The engine gets the settings it needs to find its own server, and nothing else from the caller.
        self.env = {k: v for k, v in os.environ.items() if k in ("PATH", "HOME", "SystemRoot", "XDG_RUNTIME_DIR")}
        self.tail = b""
        self.dropped = 0

    # ----- the container engine --------------------------------------------------------------
    def left(self) -> float:
        seconds = self.deadline - time.monotonic()
        if seconds <= 0:
            raise TimeUp()
        return seconds

    def engine(self, args: Sequence[str], stdin: str = "", env: Optional[Dict[str, str]] = None, check: bool = True) -> str:
        try:
            done = subprocess.run([self.settings.engine, *args], input=stdin.encode(), capture_output=True,
                                  timeout=self.left(), env=dict(self.env, **(env or {})))
        except FileNotFoundError:
            raise SandboxError("%s is not installed" % self.settings.engine)
        except subprocess.TimeoutExpired:
            raise TimeUp()
        if check and done.returncode:
            raise SandboxError("%s %s failed: %s" % (self.settings.engine, args[0], done.stderr.decode("utf-8", "replace").strip()[-400:]))
        return done.stdout.decode("utf-8", "replace") if done.returncode == 0 else ""

    def limits(self) -> List[str]:
        s = self.settings
        return ["--pull", "never", "--label", "%s=%s" % (LABEL, self.until), "--network", self.network,
                "--security-opt", "no-new-privileges", "--cap-drop", "ALL", "--memory", s.memory, "--memory-swap", s.memory,
                "--cpus", s.cpus, "--pids-limit", str(s.pids), "--log-driver", "none"]

    # ----- the test database -----------------------------------------------------------------
    def start_database(self) -> Tuple[Dict[str, str], Dict[str, str]]:
        """Return the variables for the prepare commands and for the command."""
        db = self.name + "-db"
        # The image starts as root to set up its data folder, so it needs a few rights back.
        rights = [x for cap in ("CHOWN", "DAC_OVERRIDE", "FOWNER", "SETGID", "SETUID") for x in ("--cap-add", cap)]
        self.engine(["run", "--detach", "--name", db, *self.limits(), *rights,
                     "--tmpfs", "/haistack-db", "--env", "PGDATA=/haistack-db/data", "--env", "POSTGRES_PASSWORD",
                     "--env", "POSTGRES_INITDB_ARGS=--auth-local=trust --auth-host=scram-sha-256", self.settings.database],
                    env={"POSTGRES_PASSWORD": secrets.token_hex(24)})
        started = time.monotonic()
        # -h: while it sets itself up, the server answers only on its socket file.
        while "accepting" not in self.engine(["exec", db, "pg_isready", "-h", "127.0.0.1", "-U", "postgres"], check=False):
            if time.monotonic() - started > 60:
                raise SandboxError("the test database did not start in 60 seconds")
            time.sleep(0.5)
        migrator, agent = secrets.token_hex(24), secrets.token_hex(24)
        self.engine(["exec", "--interactive", db, "psql", "-q", "-v", "ON_ERROR_STOP=1", "-U", "postgres"],
                    stdin=roles_sql(migrator, agent))
        # Not a network of the engine: from there, the command could reach services on this machine.
        self.network = "container:" + db
        return database_env("migrator", migrator), database_env("agent", agent)

    # ----- the command -----------------------------------------------------------------------
    def container(self, empty: str, env: Dict[str, str], command: Sequence[str]) -> List[str]:
        user = "%d:%d" % (os.getuid(), os.getgid()) if getattr(os, "getuid", lambda: 0)() else "65534:65534"
        tmpfs = "rw,exec,nosuid,nodev,mode=1777"
        args = ["run", "--rm", "--init", "--name", self.name + "-app", *self.limits(), "--read-only", "--user", user,
                "--tmpfs", "/tmp:" + tmpfs, "--tmpfs", "/work:" + tmpfs, "--workdir", "/work", "--env", "HOME=/tmp", "--env", "HAISTACK_SANDBOX=1",
                "--mount", "type=bind,src=%s,dst=/src,readonly" % self.root]
        for rel in self.hidden:
            args += ["--mount", "type=bind,src=%s,dst=/src/%s,readonly" % (empty, rel)]
        for name in env:  # only the name: a value here would show in the list of processes
            args += ["--env", name]
        return [self.settings.engine, *args, "--entrypoint", "sh", self.settings.image, "-c", START, "haistack", *command]

    def execute(self, empty: str, env: Dict[str, str], command: Sequence[str]) -> int:
        child = subprocess.Popen(self.container(empty, env, command), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                 stderr=subprocess.STDOUT, env=dict(self.env, **env))
        reader = threading.Thread(target=self.keep_tail, args=(child.stdout,), daemon=True)
        reader.start()
        try:
            code = child.wait(timeout=self.left())
        except subprocess.TimeoutExpired:
            raise TimeUp()
        finally:
            if child.poll() is None:
                self.remove(self.name + "-app")
                child.kill()
                child.wait()
            reader.join(timeout=10)
        return code

    def keep_tail(self, stream: Any) -> None:
        """Keep only the end of the output, where test tools print their result."""
        with stream:
            for chunk in iter(lambda: stream.read1(65536), b""):
                self.tail += chunk
                extra = len(self.tail) - self.settings.max_output
                if extra > 0:
                    self.tail, self.dropped = self.tail[extra:], self.dropped + extra

    def output(self) -> str:
        text, _ = redact(self.tail.decode("utf-8", "replace"))
        return ("[haistack: the first %d bytes of the output are not shown]\n" % self.dropped if self.dropped else "") + text

    # ----- clean up ---------------------------------------------------------------------------
    def remove(self, *containers: str) -> None:
        subprocess.run([self.settings.engine, "rm", "--force", "--volumes", *containers], capture_output=True, env=self.env)

    def clean_up(self) -> None:
        self.remove(self.name + "-app", self.name + "-db")

    def remove_leftovers(self) -> None:
        """Containers of a run that was killed before it could clean up. The time limit holds for them too."""
        listed = self.engine(["ps", "--all", "--filter", "label=" + LABEL, "--format", '{{.Names}} {{.Label "%s"}}' % LABEL])
        for line in listed.splitlines():
            name, _, until = line.partition(" ")
            if until.strip().isdigit() and int(until) < time.time():
                self.remove(name)


def run_command(ctx: Context, command: Sequence[str]) -> Tuple[int, str]:
    """(exit code, output). Writes to the audit log before and after, and does not run when it cannot."""
    audit = AuditLog(ctx.home)
    base = {"engine": "sandbox", "project_root": ctx.project_root,
            "input_preview": preview(" ".join(command), int(ctx.policy.get("audit", {}).get("preview_chars", 400)))}
    try:
        root = check_project(ctx)
        settings = read_settings(ctx)
        run = Run(settings, root, hidden_files(ctx, root))
    except SandboxError as exc:
        audit.write("sandbox_refused", severity="medium", reason=str(exc), **base)
        raise
    audit.write("sandbox_start", severity="info", run=run.name, image=settings.image, database=settings.database or None,
                seconds=settings.seconds, hidden_files=len(run.hidden), **base)
    started, code, reason = time.monotonic(), NOT_STARTED, ""
    handle, empty = tempfile.mkstemp(prefix="haistack-empty-")
    os.close(handle)
    os.chmod(empty, 0o444)
    try:
        run.remove_leftovers()
        prepare_env: Dict[str, str] = {}
        command_env: Dict[str, str] = {}
        if settings.database:
            prepare_env, command_env = run.start_database()
        if settings.prepare:
            # One container for all of them, so that a later command can use what an earlier one built.
            code = run.execute(empty, prepare_env, ["sh", "-c", "set -e\n" + "\n".join(settings.prepare)])
            if code:
                reason = "a prepare command failed"
                return code, run.output() + "\n[haistack: %s]" % reason
        run.tail, run.dropped = b"", 0
        code = run.execute(empty, command_env, command)
        return code, run.output()
    except TimeUp:
        code, reason = TIMED_OUT, "stopped after the time limit of %g minutes" % (settings.seconds / 60)
        return code, run.output() + "\n[haistack: %s]" % reason
    except SandboxError as exc:
        code, reason = NOT_STARTED, str(exc)
        raise
    finally:
        run.clean_up()
        os.chmod(empty, 0o600)
        os.unlink(empty)
        audit.write("sandbox_end", severity="info" if code == 0 else "low", run=run.name, exit_code=code, reason=reason or None,
                    duration_ms=int((time.monotonic() - started) * 1000), **base)


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) < 2 or args[0] != "--":
        sys.stderr.write("usage: haistack-sandbox -- COMMAND [ARGUMENT ...]\n")
        return NOT_STARTED

    def stop(number: int, frame: Any) -> None:
        raise SystemExit(128 + number)  # so that "finally" removes the containers

    signal.signal(signal.SIGTERM, stop)
    try:
        code, output = run_command(build_context(None, None, os.getcwd(), "sandbox", ""), args[1:])
    except (SandboxError, PolicyError) as exc:
        sys.stderr.write("haistack-sandbox: %s\n" % exc)
        return NOT_STARTED
    sys.stdout.write(output)
    sys.stdout.flush()
    return code


if __name__ == "__main__":
    sys.exit(main())
