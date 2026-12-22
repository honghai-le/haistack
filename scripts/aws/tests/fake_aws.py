"""A fake AWS CLI for the script tests. State lives in the JSON file named by FAKE_AWS_STATE."""
import json
import os
import sys


def main(argv):
    path = os.environ["FAKE_AWS_STATE"]
    with open(path, encoding="utf-8") as f:
        state = json.load(f)
    service, op, rest = argv[0], argv[1], argv[2:]
    opts = {}
    i = 0
    while i < len(rest):
        name = rest[i][2:]
        if i + 1 < len(rest) and not rest[i + 1].startswith("--"):
            opts[name] = rest[i + 1]
            i += 2
        else:
            opts[name] = True
            i += 1
    opts.pop("output", None)
    state.setdefault("calls", []).append("%s %s" % (service, op))
    out, code = handle(state, service, op, opts)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(state, f, indent=1)
    if code:
        sys.stderr.write(out + "\n")
        return code
    if out is not None:
        print(json.dumps(out))
    return 0


def policy(state):
    return state["policy"]


def handle(state, service, op, o):
    if (service, op) == ("sts", "get-caller-identity"):
        return {"UserId": "AROAEXAMPLE:alice", "Account": "111111111111",
                "Arn": "arn:aws:sts::111111111111:assumed-role/slop2ship-operator/alice"}, 0
    if (service, op) == ("cloudformation", "describe-stacks"):
        outputs = [{"OutputKey": k, "OutputValue": v} for k, v in state.get("outputs", {}).items()]
        return {"Stacks": [{"StackName": o["stack-name"], "Outputs": outputs}]}, 0
    if service == "iam":
        p = policy(state)
        versions = p["versions"]
        if op == "get-policy":
            return {"Policy": {"Arn": o["policy-arn"], "DefaultVersionId": p["default"]}}, 0
        if op == "get-policy-version":
            v = next(v for v in versions if v["id"] == o["version-id"])
            return {"PolicyVersion": {"VersionId": v["id"], "Document": v["doc"], "IsDefaultVersion": v["id"] == p["default"]}}, 0
        if op == "list-policy-versions":
            return {"Versions": [{"VersionId": v["id"], "IsDefaultVersion": v["id"] == p["default"], "CreateDate": v["created"]}
                                 for v in versions]}, 0
        if op == "create-policy-version":
            if len(versions) >= 5:
                return "An error occurred (LimitExceeded) when calling the CreatePolicyVersion operation", 254
            n = max(int(v["id"][1:]) for v in versions) + 1
            versions.append({"id": "v%d" % n, "doc": json.loads(o["policy-document"]), "created": "2026-12-%02dT00:00:00Z" % n})
            if o.get("set-as-default"):
                p["default"] = "v%d" % n
            return {"PolicyVersion": {"VersionId": "v%d" % n}}, 0
        if op == "delete-policy-version":
            if o["version-id"] == p["default"]:
                return "An error occurred (DeleteConflict): cannot delete the default version", 254
            p["versions"] = [v for v in versions if v["id"] != o["version-id"]]
            return None, 0
        if op == "set-default-policy-version":
            p["default"] = o["version-id"]
            return None, 0
    if (service, op) == ("s3api", "put-object"):
        if state.get("fail_put"):
            return "An error occurred (AccessDenied) when calling the PutObject operation", 254
        with open(o["body"], encoding="utf-8") as f:
            body = f.read()
        state.setdefault("objects", {})[o["bucket"] + "/" + o["key"]] = {
            "body": body, "checksum": o.get("checksum-algorithm"), "type": o.get("content-type")}
        return {"ETag": "x"}, 0
    if service == "bedrock":
        if op == "get-model-invocation-logging-configuration":
            return ({"loggingConfig": state["bedrock_logging"]} if state.get("bedrock_logging") else {}), 0
        if op == "put-model-invocation-logging-configuration":
            state["bedrock_logging"] = json.loads(o["logging-config"])
            return {}, 0
    return "fake aws: unsupported call %s %s" % (service, op), 252


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
