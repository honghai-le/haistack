#!/usr/bin/env bash
# Turn on Bedrock model invocation logging into the haistack log group (kept five years).
#
#   enable-bedrock-logging.sh --text yes|no [--replace] [--stack NAME]
#
# --text yes  logs prompts and responses. Investigations need them, but they contain
#             source code and business text, so the log group is KMS-encrypted and
#             only the security team should read it.
# --text no   logs only metadata: who called which model, when, token counts.
# This is a decision for people (data owner and security), so there is no default.
#
# Bedrock has one logging setting per account and region. If another one exists, the
# script stops unless you pass --replace. Run it with the operator role (stack output
# OperatorRoleArn): the change raises a notice and a record, not the kill switch.
set -euo pipefail
# shellcheck source=lib.sh
. "$(dirname "$0")/lib.sh"

TEXT=""
REPLACE=""
while [ $# -gt 0 ]; do
  case "$1" in
    --text) TEXT="${2:-}"; shift 2 ;;
    --replace) REPLACE=1; shift ;;
    --stack) HAISTACK_STACK="${2:-}"; shift 2 ;;
    -h|--help) sed -n '2,15p' "$0"; exit 0 ;;
    *) die "unknown option: $1" ;;
  esac
done
case "$TEXT" in
  yes) TEXT_JSON=true ;;
  no) TEXT_JSON=false ;;
  *) die "choose --text yes or --text no (see --help)" ;;
esac
command -v aws >/dev/null || die "the AWS CLI is not installed"

LOG_GROUP=$(stack_output BedrockLogGroupName)
ROLE_ARN=$(stack_output BedrockLoggingRoleArn)
[ -n "$LOG_GROUP" ] && [ -n "$ROLE_ARN" ] || die "cannot read the stack outputs of $HAISTACK_STACK"

CURRENT=$(aws bedrock get-model-invocation-logging-configuration --output json \
  | json "(d.get('loggingConfig') or {}).get('cloudWatchConfig', {}).get('logGroupName')")
if [ -n "$CURRENT" ] && [ "$CURRENT" != "$LOG_GROUP" ] && [ -z "$REPLACE" ]; then
  die "Bedrock already logs to $CURRENT. Pass --replace to log to $LOG_GROUP instead."
fi

CONFIG=$(python3 -c '
import json, sys
sys.stdout.reconfigure(newline="\n")
print(json.dumps({
    "cloudWatchConfig": {"logGroupName": sys.argv[1], "roleArn": sys.argv[2]},
    "textDataDeliveryEnabled": sys.argv[3] == "true",
    "imageDataDeliveryEnabled": False,
    "embeddingDataDeliveryEnabled": False,
}))' "$LOG_GROUP" "$ROLE_ARN" "$TEXT_JSON")

aws bedrock put-model-invocation-logging-configuration --logging-config "$CONFIG" --output json >/dev/null

CHECK=$(aws bedrock get-model-invocation-logging-configuration --output json \
  | json "'%s %s' % ((d.get('loggingConfig') or {}).get('cloudWatchConfig', {}).get('logGroupName'), str((d.get('loggingConfig') or {}).get('textDataDeliveryEnabled')).lower())")
[ "$CHECK" = "$LOG_GROUP $TEXT_JSON" ] || die "the setting did not stick (read back: $CHECK)"
echo "Bedrock invocation logging: on, to $LOG_GROUP, prompt and response text: $TEXT."
