"""Tests for the slop2ship responder. Run: python3 -m unittest discover -s infra/lambda/responder"""
import datetime
import json
import unittest

import responder

POLICY = "arn:aws:iam::111111111111:policy/slop2ship-kill-switch"
OFF = {"Version": "2012-10-17", "Statement": [{"Sid": "KillSwitchOff", "Effect": "Deny",
                                               "Action": ["bedrock:InvokeModel"], "Resource": "arn:x"}]}
ENV = {
    "AUTO_KILL_SWITCH": "true",
    "AUDIT_BUCKET": "audit-bucket",
    "KILL_SWITCH_POLICY_ARN": POLICY,
    "NOTIFY_TOPIC_ARN": "arn:aws:sns:eu-west-1:111111111111:slop2ship-notify",
    "KILL_ALARMS": "slop2ship-iam-tamper, slop2ship-audit-delete-attempt",
    "SELF_ROLE_NAME": "slop2ship-responder",
    "OPERATOR_ROLE_NAME": "slop2ship-operator",
    "ALERT_PREFIX": "alerts",
}
NOW = datetime.datetime(2026, 12, 22, 9, 30, 0, tzinfo=datetime.timezone.utc)


class FakeIam:
    def __init__(self, versions=None, fail=False):
        self.fail = fail
        self.versions = versions or [{"VersionId": "v1", "Document": OFF, "IsDefaultVersion": True,
                                      "CreateDate": datetime.datetime(2026, 1, 1)}]
        self.calls = []

    def _default(self):
        return [v for v in self.versions if v["IsDefaultVersion"]][0]

    def get_policy(self, PolicyArn):
        self.calls.append("get_policy")
        return {"Policy": {"Arn": PolicyArn, "DefaultVersionId": self._default()["VersionId"]}}

    def get_policy_version(self, PolicyArn, VersionId):
        v = [v for v in self.versions if v["VersionId"] == VersionId][0]
        return {"PolicyVersion": dict(v)}

    def list_policy_versions(self, PolicyArn):
        return {"Versions": [dict(v) for v in self.versions]}

    def delete_policy_version(self, PolicyArn, VersionId):
        self.calls.append("delete " + VersionId)
        self.versions = [v for v in self.versions if v["VersionId"] != VersionId]

    def create_policy_version(self, PolicyArn, PolicyDocument, SetAsDefault):
        if self.fail:
            raise PermissionError("AccessDenied")
        self.calls.append("create")
        for v in self.versions:
            v["IsDefaultVersion"] = False
        n = max(int(v["VersionId"][1:]) for v in self.versions) + 1
        self.versions.append({"VersionId": "v%d" % n, "Document": json.loads(PolicyDocument),
                              "IsDefaultVersion": SetAsDefault, "CreateDate": datetime.datetime(2026, 12, n)})


class FakeS3:
    def __init__(self):
        self.objects = []

    def put_object(self, **kwargs):
        self.objects.append(kwargs)


class FakeSns:
    def __init__(self):
        self.messages = []

    def publish(self, **kwargs):
        self.messages.append(kwargs)


def clients(iam=None):
    return {"iam": iam or FakeIam(), "s3": FakeS3(), "sns": FakeSns()}


def api_event(name="DeleteGuardrail", source="bedrock.amazonaws.com",
              who="arn:aws:sts::111111111111:assumed-role/admin/someone", error=None):
    detail = {"eventName": name, "eventSource": source, "userIdentity": {"arn": who},
              "sourceIPAddress": "203.0.113.7", "requestParameters": {"guardrailIdentifier": "abc"}}
    if error:
        detail["errorCode"] = error
    return {"detail-type": "AWS API Call via CloudTrail", "detail": detail}


def alarm_event(name, state="ALARM"):
    message = {"AlarmName": name, "NewStateValue": state, "NewStateReason": "Threshold crossed",
               "StateChangeTime": "2026-12-22T09:29:00Z"}
    return {"Records": [{"Sns": {"Subject": "ALARM", "Message": json.dumps(message)}}]}


class ResponderTest(unittest.TestCase):
    def test_tamper_event_turns_kill_switch_on_records_and_notifies(self):
        c = clients()
        result = responder.handle(api_event(), c, ENV, NOW)
        self.assertEqual(result["alerts"][0]["kill_switch"], "turned on")
        default = c["iam"]._default()
        self.assertEqual(default["Document"]["Statement"][0]["Sid"], "KillSwitchOn")
        self.assertEqual(default["Document"]["Statement"][0]["Effect"], "Deny")
        put = c["s3"].objects[0]
        self.assertEqual(put["Bucket"], "audit-bucket")
        self.assertTrue(put["Key"].startswith("alerts/2026/12/22/093000Z-"))
        self.assertEqual(put["ChecksumAlgorithm"], "SHA256")
        record = json.loads(put["Body"])
        self.assertEqual(record["kill_switch"], "turned on")
        self.assertEqual(record["details"]["event_name"], "DeleteGuardrail")
        self.assertEqual(len(c["sns"].messages), 1)
        self.assertLessEqual(len(c["sns"].messages[0]["Subject"]), 100)
        self.assertIn("Only a person turns the kill switch off", c["sns"].messages[0]["Message"])

    def test_kill_switch_is_idempotent(self):
        c = clients()
        responder.handle(api_event(), c, ENV, NOW)
        result = responder.handle(api_event(), c, ENV, NOW)
        self.assertEqual(result["alerts"][0]["kill_switch"], "already on")
        self.assertEqual(c["iam"].calls.count("create"), 1)

    def test_failed_call_notifies_without_kill(self):
        c = clients()
        result = responder.handle(api_event(error="AccessDenied"), c, ENV, NOW)
        self.assertEqual(result["alerts"][0]["kill_switch"], "not changed")
        self.assertNotIn("create", c["iam"].calls)
        self.assertEqual(len(c["sns"].messages), 1)
        self.assertTrue(c["sns"].messages[0]["Subject"].startswith("slop2ship: Attempted DeleteGuardrail"))

    def test_own_role_is_ignored(self):
        c = clients()
        result = responder.handle(api_event(who="arn:aws:sts::111111111111:assumed-role/slop2ship-responder/fn"), c, ENV, NOW)
        self.assertEqual(result["alerts"], [])
        self.assertEqual(c["s3"].objects, [])

    def test_operator_change_notifies_without_kill(self):
        c = clients()
        event = api_event(name="PutModelInvocationLoggingConfiguration",
                          who="arn:aws:sts::111111111111:assumed-role/slop2ship-operator/alice")
        result = responder.handle(event, c, ENV, NOW)
        self.assertEqual(result["alerts"][0]["kill_switch"], "not changed")
        self.assertEqual(c["iam"].calls, [])
        self.assertEqual(json.loads(c["s3"].objects[0]["Body"])["kind"], "operator-change")
        self.assertEqual(len(c["sns"].messages), 1)

    def test_role_name_must_match_exactly(self):
        c = clients()
        event = api_event(who="arn:aws:sts::111111111111:assumed-role/slop2ship-operator-fake/x")
        self.assertEqual(responder.handle(event, c, ENV, NOW)["alerts"][0]["kill_switch"], "turned on")

    def test_auto_kill_off_only_records(self):
        c = clients()
        env = dict(ENV, AUTO_KILL_SWITCH="false")
        result = responder.handle(api_event(), c, env, NOW)
        self.assertEqual(result["alerts"][0]["kill_switch"], "not changed (automatic kill switch is off)")
        self.assertEqual(c["iam"].calls, [])

    def test_kill_alarm_turns_on_and_notifies(self):
        c = clients()
        result = responder.handle(alarm_event("slop2ship-iam-tamper"), c, ENV, NOW)
        self.assertEqual(result["alerts"][0]["kill_switch"], "turned on")
        self.assertEqual(len(c["sns"].messages), 1)

    def test_other_alarm_records_without_notice(self):
        c = clients()
        result = responder.handle(alarm_event("slop2ship-guardrail-interventions"), c, ENV, NOW)
        self.assertEqual(result["alerts"][0]["kill_switch"], "not changed")
        self.assertEqual(len(c["s3"].objects), 1)
        self.assertEqual(c["sns"].messages, [])

    def test_ok_state_is_ignored(self):
        c = clients()
        self.assertEqual(responder.handle(alarm_event("slop2ship-iam-tamper", "OK"), c, ENV, NOW)["alerts"], [])

    def test_unreadable_message_is_recorded(self):
        c = clients()
        event = {"Records": [{"Sns": {"Subject": "x", "Message": "not json"}}]}
        result = responder.handle(event, c, ENV, NOW)
        self.assertEqual(len(result["alerts"]), 1)
        self.assertEqual(len(c["sns"].messages), 1)

    def test_failure_to_kill_still_records_then_raises(self):
        c = clients(FakeIam(fail=True))
        with self.assertRaises(RuntimeError):
            responder.handle(api_event(), c, ENV, NOW)
        record = json.loads(c["s3"].objects[0]["Body"])
        self.assertTrue(record["kill_switch"].startswith("failed to turn on"))
        self.assertEqual(len(c["sns"].messages), 1)

    def test_full_version_list_keeps_off_version(self):
        on = {"Version": "2012-10-17", "Statement": [{"Sid": "KillSwitchOn", "Effect": "Deny", "Action": "*", "Resource": "*"}]}
        versions = [{"VersionId": "v1", "Document": OFF, "IsDefaultVersion": False, "CreateDate": datetime.datetime(2026, 1, 1)}]
        for i in range(2, 5):
            versions.append({"VersionId": "v%d" % i, "Document": on, "IsDefaultVersion": False,
                             "CreateDate": datetime.datetime(2026, 2, i)})
        versions.append({"VersionId": "v5", "Document": OFF, "IsDefaultVersion": True, "CreateDate": datetime.datetime(2026, 3, 1)})
        iam = FakeIam(versions)
        self.assertEqual(responder.kill_switch_on(iam, POLICY), "turned on")
        self.assertIn("delete v2", iam.calls)
        self.assertIn("v1", [v["VersionId"] for v in iam.versions])
        self.assertEqual(len(iam.versions), 5)

    def test_long_parameters_are_cut(self):
        event = api_event()
        event["detail"]["requestParameters"] = {"policy": "x" * 10000}
        alert = responder.classify(event, ENV)[0]
        self.assertTrue(alert["details"]["request_parameters"].endswith("...(cut)"))

    def test_url_encoded_document(self):
        import urllib.parse
        doc = urllib.parse.quote(json.dumps(OFF))
        self.assertFalse(responder._is_on(responder._document(doc)))


if __name__ == "__main__":
    unittest.main()
