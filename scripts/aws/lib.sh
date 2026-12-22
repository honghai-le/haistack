# Shared helpers for the slop2ship AWS scripts. Needs bash, the AWS CLI v2 and python3.
# shellcheck shell=bash

SLOP2SHIP_STACK="${SLOP2SHIP_STACK:-Slop2Ship}"

die() { echo "$(basename "$0"): $*" >&2; exit 1; }

# json EXPR: read JSON from stdin as d, run the Python expression, print the result.
json() {
  python3 -c '
import json, sys, urllib.parse
sys.stdout.reconfigure(newline="\n")
d = json.load(sys.stdin)
def doc(x):
    return json.loads(urllib.parse.unquote(x)) if isinstance(x, str) else x
def sids(x):
    s = doc(x).get("Statement", [])
    return [t.get("Sid", "") for t in (s if isinstance(s, list) else [s])]
r = eval(sys.argv[1])
if isinstance(r, (list, tuple)):
    print("\n".join(str(v) for v in r))
elif r is not None:
    print(r)
' "$1"
}

# stack_output KEY: one output of the slop2ship stack, or nothing.
stack_output() {
  aws cloudformation describe-stacks --stack-name "$SLOP2SHIP_STACK" --output json \
    | json "next((o['OutputValue'] for o in d['Stacks'][0].get('Outputs', []) if o['OutputKey'] == '$1'), None)"
}

caller_arn() { aws sts get-caller-identity --output json | json "d['Arn']"; }

utc_now() { date -u +%Y-%m-%dT%H:%M:%SZ; }

# write_record BUCKET ACTION JSON: put a manual alert record in the audit bucket.
write_record() {
  local bucket=$1 action=$2 body=$3 key tmp
  key="alerts/manual/$(date -u +%Y/%m/%d/%H%M%SZ)-${action}-$$.json"
  tmp=$(mktemp)
  printf '%s\n' "$body" >"$tmp"
  if aws s3api put-object --bucket "$bucket" --key "$key" --body "$tmp" \
       --content-type application/json --checksum-algorithm SHA256 --output json >/dev/null; then
    rm -f "$tmp"
    echo "Record: s3://$bucket/$key"
  else
    rm -f "$tmp"
    return 1
  fi
}

# record_json k1 v1 k2 v2 ...: a JSON object of strings.
record_json() {
  python3 -c 'import json, sys; sys.stdout.reconfigure(newline="\n"); a = sys.argv[1:]; print(json.dumps(dict(zip(a[::2], a[1::2])), indent=2, sort_keys=True))' "$@"
}
