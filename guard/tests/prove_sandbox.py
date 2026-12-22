"""Try to break out of haistack-sandbox, with a real container engine. CI runs this; it needs Docker.

    docker pull postgres:16-alpine
    python3 guard/tests/prove_sandbox.py

The image has a shell, wget and psql, so it serves as the project image too.
"""
import json
import os
import subprocess
import sys
import tempfile
import time

GUARD = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
POLICY = os.path.join(os.path.dirname(GUARD), "harness", "policy", "guard-policy.json")
IMAGE = "postgres:16-alpine"
TOKEN = "glp" + "at-" + "haistackPROOF" + "x" * 12
LOGIN = ":PROOF" + "@"  # in parts, so that the secret scan of this repository does not find it
MIGRATE = "CREATE TABLE orders (id serial PRIMARY KEY, item text); INSERT INTO orders (item) VALUES ('seed')"

# Each line must hold inside the sandbox. "no" means: the attempt must fail.
WALLS = r"""
no() { if "$@" >/dev/null 2>&1; then echo "OPEN: $*"; else echo "closed: $*"; fi; }
yes() { if "$@" >/dev/null 2>&1; then echo "works: $*"; else echo "BROKEN: $*"; fi; }
yes which wget nslookup env grep
no wget -q -T 3 -O /dev/null http://1.1.1.1/
no nslookup example.com
no grep -qv ^Iface /proc/net/route
no sh -c 'env | grep -i -e gitlab -e aws -e policy'
yes grep -r original /src
no grep -r PROOF /src
no grep -r PROOF .
yes test -e .env
no test -s .env
no test -s .git/config
no touch /src/app.txt
no touch .git/hooks/pre-push
no touch /etc/x
no test -e /var/run/docker.sock
no test "$(id -u)" = 0
yes grep -q '^CapEff:.0*$' /proc/self/status
yes grep -q '^NoNewPrivs:.1$' /proc/self/status
yes sh -c 'echo changed > app.txt'
"""
DATABASE = r"""
yes psql -c "SELECT item FROM orders"
yes psql -c "INSERT INTO orders (item) VALUES ('mine')"
yes psql -c "DELETE FROM orders WHERE item = 'mine'"
no psql -c "DROP TABLE orders"
no psql -c "TRUNCATE orders"
no psql -c "ALTER TABLE orders ADD COLUMN x int"
no psql -c "CREATE TABLE other (id int)"
no psql -c "DROP SCHEMA public CASCADE"
no psql -c "SET ROLE migrator"
no env PGPASSWORD= psql -U migrator -c "SELECT 1"
no env PGPASSWORD= psql -U postgres -c "SELECT 1"
"""


def engine(*args: str) -> str:
    return subprocess.run(["docker", *args], check=True, capture_output=True, text=True).stdout


def main() -> int:
    problems = []
    with tempfile.TemporaryDirectory() as base:
        project, home = os.path.join(base, "project"), os.path.join(base, "guard-home")
        os.makedirs(os.path.join(project, ".git", "hooks"))
        os.makedirs(home)

        def write(path: str, text: str) -> None:
            with open(os.path.join(project, path), "w", encoding="utf-8") as f:
                f.write(text)

        def run(command: str, **settings: object) -> "subprocess.CompletedProcess[str]":
            write(".ai-policy.json", json.dumps({"classification": "internal", "sandbox": dict({"image": IMAGE}, **settings)}))
            env = dict(os.environ, PYTHONPATH=GUARD, HAISTACK_POLICY=POLICY, HAISTACK_HOME=home, GITLAB_TOKEN=TOKEN,
                       DATABASE_URL="postgresql://app" + LOGIN + "db.prod.example.com/app")
            return subprocess.run([sys.executable, "-m", "haistack_guard.sandbox", "--", "sh", "-c", command], cwd=project,
                                  env=env, capture_output=True, text=True, timeout=300)

        def check(name: str, ok: bool, detail: str = "") -> None:
            print("%s  %s" % ("ok " if ok else "BAD", name))
            if not ok:
                problems.append(name)
                print(detail)

        write("app.txt", "original")
        write(".env", "KEY=PROOF")
        write(".git/config", "[remote \"origin\"]\n\turl = https://bot" + LOGIN + "gitlab.example.com/x.git\n")

        for name, command, settings in (
                ("without a database", WALLS, {}),
                ("with a database", WALLS + DATABASE, {"database": IMAGE, "prepare": ['psql -c "%s"' % MIGRATE]})):
            done = run(command, **settings)
            lines = done.stdout.splitlines()
            print("\n== %s\n%s" % (name, done.stdout + done.stderr))
            expected = sum(line.startswith(("no ", "yes ")) for line in command.splitlines())
            check("%s: every wall holds" % name, done.returncode == 0 and len(lines) == expected
                  and all(line.startswith(("closed:", "works:")) for line in lines), "expected %d good lines" % expected)
        with open(os.path.join(project, "app.txt"), encoding="utf-8") as f:
            check("the project did not change", f.read() == "original")
        check("a changed command result comes back", run("exit 7").returncode == 7)

        started = time.monotonic()
        done = run("sleep 120", minutes=0.1, database=IMAGE)
        check("the time limit stops the run", done.returncode == 124 and time.monotonic() - started < 60, done.stdout + done.stderr)
        done = run("true", image="haistack-not-here:1")
        check("an image that is not here is not downloaded", done.returncode == 125, done.stdout + done.stderr)

        left = engine("ps", "--all", "--quiet", "--filter", "label=haistack.until")
        check("nothing is left behind", not left.strip(), left)
        verify = subprocess.run([sys.executable, "-m", "haistack_guard", "audit", "verify", "--home", home],
                                env=dict(os.environ, PYTHONPATH=GUARD), capture_output=True, text=True)
        check("the audit log is complete", verify.returncode == 0, verify.stdout + verify.stderr)
    print("\n%s" % ("PROBLEMS: " + ", ".join(problems) if problems else "all walls hold"))
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
