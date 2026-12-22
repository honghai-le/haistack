"""slop2ship alert responder.

Input:
* EventBridge "AWS API Call via CloudTrail" events from the tamper rules: someone
  changed the audit buckets, the trail, the guardrail, the key, the log groups or
  the alerting itself. Changes made with the operator role (the security team)
  get a notice and a record, never the kill switch;
* SNS messages from CloudWatch alarms (guardrail interventions, guard events,
  IAM changes to slop2ship policies, delete attempts on audit records).

For each alert it:
1. turns the kill switch on when the alert is a kill alert and AUTO_KILL_SWITCH is
   "true". The kill switch is a new default version of the kill-switch policy that
   denies every Bedrock model call. The responder never turns it off: a person does,
   after the incident review (scripts/aws/kill-switch.sh off);
2. writes an alert record to the audit bucket (Object Lock protects it from deletion);
3. sends a short notice to people for tamper events, and when it turned the kill
   switch on. People already get alarm notices from CloudWatch directly.

If turning the kill switch on fails, the function still writes the record and sends
the notice, then fails, so the error alarm and the retry queue catch it.
"""
import datetime
import hashlib
import json
import os
import urllib.parse
import uuid

KILL_SWITCH_ON_SID = "KillSwitchOn"
KILL_DOCUMENT = {
    "Version": "2012-10-17",
    "Statement": [{
        "Sid": KILL_SWITCH_ON_SID,
        "Effect": "Deny",
        "Action": ["bedrock:Invoke*", "bedrock:ApplyGuardrail"],
        "Resource": "*",
    }],
}
MAX_POLICY_VERSIONS = 5
MAX_DETAIL_CHARS = 4000


def _env(env, name, default=""):
    return (env if env is not None else os.environ).get(name, default)


def _now():
    return datetime.datetime.now(datetime.timezone.utc)


def _trim(value):
    text = json.dumps(value, sort_keys=True, default=str)
    return value if len(text) <= MAX_DETAIL_CHARS else text[:MAX_DETAIL_CHARS] + "...(cut)"


def classify(event, env=None):
    """Return the alerts in one Lambda event. Each alert is a dict."""
    alerts = []
    if event.get("detail-type") == "AWS API Call via CloudTrail":
        alert = _classify_api_call(event, env)
        if alert:
            alerts.append(alert)
    for record in event.get("Records") or []:
        sns = record.get("Sns") or {}
        alert = _classify_alarm(sns, env)
        if alert:
            alerts.append(alert)
    return alerts


def _is_role(arn, role_name):
    return bool(role_name) and ":assumed-role/%s/" % role_name in arn


def _classify_api_call(event, env):
    detail = event.get("detail") or {}
    who = (detail.get("userIdentity") or {}).get("arn") or "unknown"
    if _is_role(who, _env(env, "SELF_ROLE_NAME")):
        return None
    name = detail.get("eventName") or "unknown call"
    source = detail.get("eventSource") or "unknown service"
    failed = bool(detail.get("errorCode"))
    operator = _is_role(who, _env(env, "OPERATOR_ROLE_NAME"))
    return {
        "kind": "operator-change" if operator else "tamper",
        "title": "%s%s on %s by %s" % ("Attempted " if failed else "", name, source, who),
        "severity": "high" if failed or operator else "critical",
        # A call that AWS refused did not change anything, and the operator role is the
        # security team's own: tell people and keep a record, keep AI running.
        "kill": not failed and not operator,
        "notify": True,
        "details": {
            "event_name": name,
            "event_source": source,
            "user": who,
            "source_ip": detail.get("sourceIPAddress"),
            "user_agent": detail.get("userAgent"),
            "event_time": detail.get("eventTime"),
            "region": detail.get("awsRegion"),
            "error_code": detail.get("errorCode"),
            "request_parameters": _trim(detail.get("requestParameters")),
            "event_id": detail.get("eventID"),
        },
    }


def _classify_alarm(sns, env):
    try:
        message = json.loads(sns.get("Message") or "{}")
    except ValueError:
        message = {}
    if not isinstance(message, dict) or "AlarmName" not in message:
        return {
            "kind": "unknown",
            "title": "Unreadable message on the slop2ship alarm topic",
            "severity": "high",
            "kill": False,
            "notify": True,
            "details": {"subject": sns.get("Subject"), "message": _trim(sns.get("Message"))},
        }
    if message.get("NewStateValue") != "ALARM":
        return None
    alarm = message["AlarmName"]
    kill_alarms = [a.strip() for a in _env(env, "KILL_ALARMS").split(",") if a.strip()]
    return {
        "kind": "alarm",
        "title": "Alarm %s" % alarm,
        "severity": "critical" if alarm in kill_alarms else "high",
        "kill": alarm in kill_alarms,
        "notify": False,
        "details": {
            "alarm": alarm,
            "description": message.get("AlarmDescription"),
            "reason": message.get("NewStateReason"),
            "time": message.get("StateChangeTime"),
        },
    }


def _document(raw):
    if isinstance(raw, str):
        return json.loads(urllib.parse.unquote(raw))
    return raw


def _is_on(document):
    return any(s.get("Sid") == KILL_SWITCH_ON_SID for s in document.get("Statement", []))


def kill_switch_on(iam, policy_arn):
    """Make the kill document the default version. Returns "turned on" or "already on"."""
    policy = iam.get_policy(PolicyArn=policy_arn)["Policy"]
    default = policy["DefaultVersionId"]
    current = iam.get_policy_version(PolicyArn=policy_arn, VersionId=default)["PolicyVersion"]
    if _is_on(_document(current["Document"])):
        return "already on"
    versions = iam.list_policy_versions(PolicyArn=policy_arn)["Versions"]
    if len(versions) >= MAX_POLICY_VERSIONS:
        old = sorted((v for v in versions if not v["IsDefaultVersion"]), key=lambda v: v["CreateDate"])
        # Delete an old "on" version first, so the "off" version stays for the person who turns it off.
        on_versions = [v for v in old if _is_on(_document(
            iam.get_policy_version(PolicyArn=policy_arn, VersionId=v["VersionId"])["PolicyVersion"]["Document"]))]
        victim = (on_versions or old)[0]
        iam.delete_policy_version(PolicyArn=policy_arn, VersionId=victim["VersionId"])
    iam.create_policy_version(PolicyArn=policy_arn, PolicyDocument=json.dumps(KILL_DOCUMENT), SetAsDefault=True)
    return "turned on"


def _record_key(prefix, alert_id, now):
    return "%s/%s/%s-%s.json" % (prefix.strip("/"), now.strftime("%Y/%m/%d"), now.strftime("%H%M%SZ"), alert_id)


def _notice(alert, record):
    lines = [
        alert["title"],
        "",
        "Severity: %s" % alert["severity"],
        "Kill switch: %s" % record["kill_switch"],
        "Alert record: s3://%s/%s" % (record["bucket"], record["key"]),
        "",
        "Details:",
        json.dumps(alert["details"], indent=2, sort_keys=True, default=str),
        "",
    ]
    if record["kill_switch"] in ("turned on", "already on"):
        lines.append("AI model calls through Bedrock are stopped. Only a person turns the kill switch off,")
        lines.append("after the incident review: scripts/aws/kill-switch.sh off")
    lines.append("Runbook: docs/incident-response.md in the slop2ship repository.")
    subject = ("slop2ship: " + alert["title"])[:100]
    return subject, "\n".join(lines)


def handle(event, clients, env=None, now=None):
    now = now or _now()
    auto_kill = _env(env, "AUTO_KILL_SWITCH").lower() == "true"
    bucket = _env(env, "AUDIT_BUCKET")
    errors = []
    results = []
    for alert in classify(event, env):
        alert_id = uuid.uuid4().hex[:12]
        if alert["kill"] and auto_kill:
            try:
                kill = kill_switch_on(clients["iam"], _env(env, "KILL_SWITCH_POLICY_ARN"))
            except Exception as exc:  # report and fail at the end
                kill = "failed to turn on: %s" % exc
                errors.append(kill)
        elif alert["kill"]:
            kill = "not changed (automatic kill switch is off)"
        else:
            kill = "not changed"
        record = {
            "v": 1,
            "id": alert_id,
            "time": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "kind": alert["kind"],
            "title": alert["title"],
            "severity": alert["severity"],
            "kill_switch": kill,
            "details": alert["details"],
            "bucket": bucket,
            "key": _record_key(_env(env, "ALERT_PREFIX", "alerts"), alert_id, now),
        }
        body = json.dumps(record, sort_keys=True, indent=2, default=str).encode("utf-8")
        clients["s3"].put_object(Bucket=bucket, Key=record["key"], Body=body,
                                 ContentType="application/json", ChecksumAlgorithm="SHA256")
        if alert["notify"] or kill == "turned on" or kill.startswith("failed"):
            subject, message = _notice(alert, record)
            clients["sns"].publish(TopicArn=_env(env, "NOTIFY_TOPIC_ARN"), Subject=subject, Message=message)
        results.append({"id": alert_id, "title": alert["title"], "kill_switch": kill,
                        "sha256": hashlib.sha256(body).hexdigest()})
    if errors:
        raise RuntimeError("; ".join(errors))
    return {"alerts": results}


def handler(event, context):  # pragma: no cover - AWS entry point
    import boto3
    clients = {"iam": boto3.client("iam"), "s3": boto3.client("s3"), "sns": boto3.client("sns")}
    return handle(event, clients)
