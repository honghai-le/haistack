#!/usr/bin/env bash
# slop2ship kill switch: stop, or allow again, every AI model call through Amazon Bedrock.
#
#   kill-switch.sh status
#   kill-switch.sh on  --reason "what happened" [--incident ID]
#   kill-switch.sh off --reason "why it is safe" --incident ID
#
# Run it with the operator role (stack output OperatorRoleArn), for example:
#   AWS_PROFILE=slop2ship-operator scripts/aws/kill-switch.sh status
#
# "on" makes a version of the kill-switch policy that denies every Bedrock model call
# the default version. The responder Lambda does the same on its own for tampering.
# "off" sets an "off" version back as the default. Only a person does this, after the
# incident review: the script asks for a typed confirmation and writes a record first.
# Every IAM change made with the operator role raises the slop2ship-operator-change
# alarm, and every run of "on" or "off" writes a record to the audit bucket.
#
# Options: --stack NAME (default Slop2Ship), --policy-arn ARN, --bucket NAME.
set -euo pipefail
# shellcheck source=lib.sh
. "$(dirname "$0")/lib.sh"

ACTION="${1:-}"
[ $# -gt 0 ] && shift
REASON=""
INCIDENT=""
POLICY_ARN=""
BUCKET=""
while [ $# -gt 0 ]; do
  case "$1" in
    --reason) REASON="${2:-}"; shift 2 ;;
    --incident) INCIDENT="${2:-}"; shift 2 ;;
    --policy-arn) POLICY_ARN="${2:-}"; shift 2 ;;
    --bucket) BUCKET="${2:-}"; shift 2 ;;
    --stack) SLOP2SHIP_STACK="${2:-}"; shift 2 ;;
    -h|--help) sed -n '2,19p' "$0"; exit 0 ;;
    *) die "unknown option: $1" ;;
  esac
done
case "$ACTION" in
  status|on|off) ;;
  *) die "usage: kill-switch.sh status | on --reason TEXT | off --reason TEXT --incident ID" ;;
esac
command -v aws >/dev/null || die "the AWS CLI is not installed"
command -v python3 >/dev/null || die "python3 is not installed"

[ -n "$POLICY_ARN" ] || POLICY_ARN=$(stack_output KillSwitchPolicyArn)
[ -n "$POLICY_ARN" ] || die "cannot find the kill-switch policy; pass --policy-arn"

KILL_DOC='{"Version":"2012-10-17","Statement":[{"Sid":"KillSwitchOn","Effect":"Deny","Action":["bedrock:Invoke*","bedrock:ApplyGuardrail"],"Resource":"*"}]}'

default_version() { aws iam get-policy --policy-arn "$POLICY_ARN" --output json | json "d['Policy']['DefaultVersionId']"; }
version_sids() { aws iam get-policy-version --policy-arn "$POLICY_ARN" --version-id "$1" --output json | json "' '.join(sids(d['PolicyVersion']['Document']))"; }
# Versions that are not the default, oldest first: "<id> <sids>" per line.
other_versions() {
  local v
  for v in $(aws iam list-policy-versions --policy-arn "$POLICY_ARN" --output json \
      | json "[v['VersionId'] for v in sorted(d['Versions'], key=lambda v: v['CreateDate']) if not v['IsDefaultVersion']]"); do
    echo "$v $(version_sids "$v")"
  done
}
state_of() {
  case " $1 " in
    *" KillSwitchOn "*) echo on ;;
    *" KillSwitchOff "*) echo off ;;
    *) echo unknown ;;
  esac
}

# IAM keeps at most five versions. Delete an old "on" version first, so an "off" version stays.
make_room() {
  local others count victim
  others=$(other_versions)
  count=$(printf '%s\n' "$others" | grep -c . || true)
  [ "$count" -ge 4 ] || return 0
  victim=$(printf '%s\n' "$others" | awk '/ KillSwitchOn( |$)/ {print $1; exit}')
  [ -n "$victim" ] || victim=$(printf '%s\n' "$others" | awk 'NR==1 {print $1}')
  echo "Deleting old policy version $victim to make room."
  aws iam delete-policy-version --policy-arn "$POLICY_ARN" --version-id "$victim"
}

find_bucket() {
  [ -n "$BUCKET" ] || BUCKET=$(stack_output AuditBucketName)
  [ -n "$BUCKET" ] || die "cannot find the audit bucket; pass --bucket"
}

DEFAULT=$(default_version)
STATE=$(state_of "$(version_sids "$DEFAULT")")

case "$ACTION" in
  status)
    echo "Kill switch: $(echo "$STATE" | tr '[:lower:]' '[:upper:]') (policy $POLICY_ARN, default version $DEFAULT)"
    [ "$STATE" = unknown ] && echo "WARNING: the default version is not a slop2ship kill-switch version. Treat this as tampering."
    echo "Other versions, oldest first:"
    other_versions | while read -r v s; do echo "  $v $(state_of "$s")"; done
    ;;

  on)
    [ -n "$REASON" ] || die "give a --reason"
    find_bucket
    if [ "$STATE" = on ]; then
      RESULT="already on"
    else
      make_room
      aws iam create-policy-version --policy-arn "$POLICY_ARN" --policy-document "$KILL_DOC" --set-as-default --output json >/dev/null
      RESULT="turned on"
    fi
    echo "Kill switch: $RESULT. AI model calls through Bedrock are denied."
    BODY=$(record_json v 1 kind kill-switch action on result "$RESULT" reason "$REASON" incident "$INCIDENT" \
      by "$(caller_arn)" time "$(utc_now)" policy "$POLICY_ARN")
    write_record "$BUCKET" on "$BODY" || echo "WARNING: could not write the record. The kill switch is on; write down who and why in the incident." >&2
    ;;

  off)
    [ -n "$REASON" ] || die "give a --reason"
    [ -n "$INCIDENT" ] || die "give an --incident id: turning the kill switch off needs an incident review"
    find_bucket
    if [ "$STATE" = off ]; then
      echo "Kill switch: already off."
      exit 0
    fi
    TARGET=$(other_versions | awk '/ KillSwitchOff( |$)/ && !/ KillSwitchOn( |$)/ {v=$1} END {print v}')
    echo "This turns the kill switch OFF: AI tools can call Bedrock models again."
    echo "Incident: $INCIDENT"
    echo "Reason:   $REASON"
    if [ -n "$TARGET" ]; then echo "The script sets policy version $TARGET back as the default."; fi
    printf 'Type "turn off for %s" to go on: ' "$INCIDENT"
    read -r ANSWER || ANSWER=""
    ANSWER=${ANSWER%$'\r'}
    [ "$ANSWER" = "turn off for $INCIDENT" ] || die "not confirmed; nothing changed"
    BODY=$(record_json v 1 kind kill-switch action off reason "$REASON" incident "$INCIDENT" \
      by "$(caller_arn)" time "$(utc_now)" policy "$POLICY_ARN" from_version "$DEFAULT" to_version "${TARGET:-new}")
    # No record, no change: the record is how people later see who allowed AI again, and why.
    write_record "$BUCKET" off "$BODY" || die "could not write the record; nothing changed"
    if [ -n "$TARGET" ]; then
      aws iam set-default-policy-version --policy-arn "$POLICY_ARN" --version-id "$TARGET"
    else
      ARN_PARTITION=$(echo "$POLICY_ARN" | cut -d: -f2)
      ARN_ACCOUNT=$(echo "$POLICY_ARN" | cut -d: -f5)
      REGION="${AWS_REGION:-${AWS_DEFAULT_REGION:-}}"
      [ -n "$REGION" ] || die "set AWS_REGION to the slop2ship region"
      OFF_DOC="{\"Version\":\"2012-10-17\",\"Statement\":[{\"Sid\":\"KillSwitchOff\",\"Effect\":\"Deny\",\"Action\":[\"bedrock:InvokeModel\"],\"Resource\":\"arn:${ARN_PARTITION}:bedrock:${REGION}:${ARN_ACCOUNT}:kill-switch-is-off\"}]}"
      make_room
      aws iam create-policy-version --policy-arn "$POLICY_ARN" --policy-document "$OFF_DOC" --set-as-default --output json >/dev/null
    fi
    echo "Kill switch: turned off."
    ;;
esac
