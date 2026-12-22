"""A container engine for tests: it writes down how it was called, and runs nothing."""
import json
import os
import sys
import time

sys.stdout.reconfigure(newline="\n")
args = sys.argv[1:]
stdin = sys.stdin.read() if "--interactive" in args else ""
folder = os.environ["FAKE_ENGINE_LOG"]
with open(os.path.join(folder, "calls.jsonl"), "a", encoding="utf-8") as f:
    f.write(json.dumps({"args": args, "env": dict(os.environ), "stdin": stdin}) + "\n")

if args[0] == "ps":
    path = os.path.join(folder, "leftovers")
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            print(f.read())
elif args[0] == "exec" and "pg_isready" in args:
    print("127.0.0.1:5432 - accepting connections")
elif args[0] == "run" and "--rm" in args:
    command = args[args.index("slop2ship") + 1:]
    if command[0] == "sleep":
        time.sleep(float(command[1]))
    elif command[0] == "fail":
        sys.exit(3)
    elif command[0] == "long":
        print("begin" + "x" * 5000 + "end")
    else:
        print("ran " + " ".join(command))
