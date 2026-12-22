#!/usr/bin/env bash
# Copy finished guard audit files from this machine to the haistack audit bucket, where
# Object Lock keeps them for the retention you chose (retentionDays in infra/cdk.json).
#
#   ship-audit.sh --bucket NAME [--home DIR] [--include-today]
#
# Run it daily from cron or a systemd timer, as the user that runs the AI tools (on a
# shell runner: the gitlab-runner user). The machine's AWS identity needs the stack's
# GuardWriterPolicyArn policy. Files go to guard/<aws user id>/<host>/<file>; IAM lets each
# identity write only under its own user id, so one machine cannot overwrite another's.
#
# Before it copies, the script checks the hash chain of each file (haistack-guard audit
# verify). A broken chain is still copied, because it is evidence, and the script then
# exits 2 so the timer reports a failure. Today's file is still being written, so it is
# copied only with --include-today. The CloudWatch agent (cloudwatch-agent-guard.json)
# sends the same events in near real time for the alarms; these files are the record.
set -euo pipefail
# shellcheck source=lib.sh
. "$(dirname "$0")/lib.sh"

BUCKET=""
HOME_DIR="${HAISTACK_HOME:-$HOME/.haistack}"
TODAY=""
GUARD="${HAISTACK_GUARD:-haistack-guard}"
while [ $# -gt 0 ]; do
  case "$1" in
    --bucket) BUCKET="${2:-}"; shift 2 ;;
    --home) HOME_DIR="${2:-}"; shift 2 ;;
    --include-today) TODAY=1; shift ;;
    -h|--help) sed -n '2,17p' "$0"; exit 0 ;;
    *) die "unknown option: $1" ;;
  esac
done
[ -n "$BUCKET" ] || die "give --bucket (stack output AuditBucketName)"
AUDIT_DIR="$HOME_DIR/audit"
[ -d "$AUDIT_DIR" ] || { echo "No audit folder at $AUDIT_DIR; nothing to ship."; exit 0; }
command -v aws >/dev/null || die "the AWS CLI is not installed"

USER_ID=$(aws sts get-caller-identity --output json | json "d['UserId']")
HOST=$(hostname -s 2>/dev/null || hostname)
HOST=$(printf '%s' "$HOST" | tr -c 'A-Za-z0-9._-' '_')
SHIPPED="$AUDIT_DIR/.shipped"
touch "$SHIPPED"
NOW_DAY=$(date -u +%Y-%m-%d)
BROKEN=0
SENT=0

sha256() { python3 -c 'import hashlib, sys; sys.stdout.reconfigure(newline="\n"); print(hashlib.sha256(open(sys.argv[1], "rb").read()).hexdigest())' "$1"; }

for FILE in "$AUDIT_DIR"/*.jsonl; do
  [ -e "$FILE" ] || continue
  NAME=$(basename "$FILE")
  if [ "$NAME" = "$NOW_DAY.jsonl" ] && [ -z "$TODAY" ]; then continue; fi
  HASH=$(sha256 "$FILE")
  if grep -qxF "$NAME $HASH" "$SHIPPED"; then continue; fi
  if awk -v n="$NAME" '$1 == n {found=1} END {exit !found}' "$SHIPPED"; then
    echo "WARNING: $NAME changed after it was shipped. Shipping it again; the old copy stays locked." >&2
  fi
  if ! "$GUARD" audit verify "$FILE" >/dev/null 2>&1; then
    echo "WARNING: the hash chain of $NAME is broken (records changed or removed). Shipping it as evidence." >&2
    BROKEN=1
  fi
  KEY="guard/$USER_ID/$HOST/$NAME"
  aws s3api put-object --bucket "$BUCKET" --key "$KEY" --body "$FILE" \
    --content-type application/x-ndjson --checksum-algorithm SHA256 --output json >/dev/null
  echo "$NAME $HASH" >>"$SHIPPED"
  SENT=$((SENT + 1))
  echo "Shipped $NAME to s3://$BUCKET/$KEY"
done
echo "Done: $SENT file(s) shipped."
[ "$BROKEN" = 0 ] || exit 2
