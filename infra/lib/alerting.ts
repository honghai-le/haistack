import * as path from 'path';
import { Annotations, Duration, RemovalPolicy, Stack } from 'aws-cdk-lib';
import * as cloudwatch from 'aws-cdk-lib/aws-cloudwatch';
import * as actions from 'aws-cdk-lib/aws-cloudwatch-actions';
import * as events from 'aws-cdk-lib/aws-events';
import * as targets from 'aws-cdk-lib/aws-events-targets';
import * as iam from 'aws-cdk-lib/aws-iam';
import * as kms from 'aws-cdk-lib/aws-kms';
import * as lambda from 'aws-cdk-lib/aws-lambda';
import * as logs from 'aws-cdk-lib/aws-logs';
import * as sns from 'aws-cdk-lib/aws-sns';
import * as subs from 'aws-cdk-lib/aws-sns-subscriptions';
import * as sqs from 'aws-cdk-lib/aws-sqs';
import { Construct } from 'constructs';
import { AuditStore, PREFIX, searchRetention } from './audit-store';
import { Slop2ShipConfig } from './config';
import { ModelAccess, operatorRoleName, responderRoleName } from './model-access';

export interface AlertingProps {
  readonly config: Slop2ShipConfig;
  readonly key: kms.Key;
  readonly audit: AuditStore;
  readonly models: ModelAccess;
}

interface AlarmSpec {
  readonly name: string;
  readonly description: string;
  readonly metric: cloudwatch.IMetric;
  readonly threshold: number;
  /** Kill alarms turn the kill switch on when the automatic kill switch is enabled. */
  readonly kill: boolean;
}

/**
 * Alerts for AI misuse and for tampering with the harness.
 *
 * Signals:
 * - Bedrock guardrail interventions (possible prompt attacks or secrets in prompts);
 * - guard events from runners and workstations: injection found, secret in output,
 *   circuit breaker tripped, many denies;
 * - CloudTrail: changes to the audit buckets, trail, guardrail, key, log groups,
 *   alarms and topics (EventBridge rules), and IAM changes to slop2ship policies and
 *   roles, delete attempts on audit records, and changes to the responder (metric
 *   filters on the trail log group, because IAM events reach EventBridge only in
 *   us-east-1).
 *
 * People get every alarm by email. The responder writes an alert record to the
 * audit bucket and turns the kill switch on for tampering. Changes made by
 * CloudFormation (a reviewed deployment) do not raise tamper alerts. Changes made
 * with the operator role raise a notice and a record, never the kill switch.
 */
export class Alerting extends Construct {
  readonly notifyTopic: sns.Topic;
  readonly alarmTopic: sns.Topic;
  readonly responder: lambda.Function;
  readonly alarms: cloudwatch.Alarm[] = [];

  constructor(scope: Construct, id: string, props: AlertingProps) {
    super(scope, id);
    const { config, key, audit, models } = props;
    const stack = Stack.of(this);
    const name = config.name;

    this.notifyTopic = new sns.Topic(this, 'NotifyTopic', {
      topicName: `${name}-notify`,
      displayName: 'slop2ship alerts',
      masterKey: key,
      enforceSSL: true,
    });
    for (const email of config.alertEmails) {
      this.notifyTopic.addSubscription(new subs.EmailSubscription(email));
    }
    this.alarmTopic = new sns.Topic(this, 'AlarmTopic', {
      topicName: `${name}-alarms`,
      masterKey: key,
      enforceSSL: true,
    });
    key.addToResourcePolicy(new iam.PolicyStatement({
      sid: 'CloudWatchAlarmsPublish',
      principals: [new iam.ServicePrincipal('cloudwatch.amazonaws.com')],
      actions: ['kms:Decrypt', 'kms:GenerateDataKey*'],
      resources: ['*'],
    }));

    // Responder
    const role = new iam.Role(this, 'ResponderRole', {
      roleName: responderRoleName(config),
      assumedBy: new iam.ServicePrincipal('lambda.amazonaws.com'),
      description: 'slop2ship responder: alert records, notices, kill switch on (never off).',
    });
    const logGroup = new logs.LogGroup(this, 'ResponderLogs', {
      logGroupName: `/${name}/responder`,
      retention: searchRetention(config),
      encryptionKey: key,
      removalPolicy: RemovalPolicy.RETAIN,
    });
    logGroup.grantWrite(role);
    role.addToPolicy(new iam.PolicyStatement({
      sid: 'TurnKillSwitchOn',
      actions: ['iam:GetPolicy', 'iam:GetPolicyVersion', 'iam:ListPolicyVersions', 'iam:CreatePolicyVersion', 'iam:DeletePolicyVersion'],
      resources: [models.killSwitchPolicy.managedPolicyArn],
    }));
    role.addToPolicy(new iam.PolicyStatement({
      sid: 'WriteAlertRecords',
      actions: ['s3:PutObject'],
      resources: [audit.bucket.arnForObjects(`${PREFIX.alerts}/*`)],
    }));
    key.grant(role, 'kms:GenerateDataKey', 'kms:Decrypt');
    this.notifyTopic.grantPublish(role);

    const killAlarmNames: string[] = [];
    const dlq = new sqs.Queue(this, 'ResponderDeadLetters', {
      queueName: `${name}-responder-dead-letters`,
      encryption: sqs.QueueEncryption.SQS_MANAGED,
      enforceSSL: true,
      retentionPeriod: Duration.days(14),
    });
    this.responder = new lambda.Function(this, 'Responder', {
      functionName: `${name}-responder`,
      runtime: lambda.Runtime.PYTHON_3_13,
      handler: 'responder.handler',
      code: lambda.Code.fromAsset(path.join(__dirname, '..', '..', 'lambda', 'responder'), {
        exclude: ['test_*', '__pycache__', '*.pyc'],
      }),
      role,
      logGroup,
      timeout: Duration.seconds(60),
      memorySize: 256,
      deadLetterQueue: dlq,
      retryAttempts: 2,
      description: 'slop2ship responder: records alerts and turns the kill switch on.',
      environment: {
        AUTO_KILL_SWITCH: String(config.bedrock.autoKillSwitch),
        AUDIT_BUCKET: audit.bucket.bucketName,
        ALERT_PREFIX: PREFIX.alerts,
        KILL_SWITCH_POLICY_ARN: models.killSwitchPolicy.managedPolicyArn,
        NOTIFY_TOPIC_ARN: this.notifyTopic.topicArn,
        SELF_ROLE_NAME: responderRoleName(config),
        OPERATOR_ROLE_NAME: operatorRoleName(config),
        // Filled in below, once the alarm names are known.
        KILL_ALARMS: '',
      },
    });
    this.alarmTopic.addSubscription(new subs.LambdaSubscription(this.responder, { deadLetterQueue: dlq }));

    // Tamper rules (EventBridge, regional services)
    const notByDeployment = { sourceIPAddress: [{ 'anything-but': 'cloudformation.amazonaws.com' }] };
    const tamperRule = (ruleId: string, description: string, detail: Record<string, unknown>) => {
      const rule = new events.Rule(this, `Tamper${ruleId}`, {
        ruleName: `${name}-tamper-${ruleId.toLowerCase()}`,
        description,
        eventPattern: { detailType: ['AWS API Call via CloudTrail'], detail: { ...detail, ...notByDeployment } },
      });
      rule.addTarget(new targets.LambdaFunction(this.responder, {
        deadLetterQueue: dlq,
        retryAttempts: 4,
        maxEventAge: Duration.hours(2),
      }));
      return rule;
    };
    const buckets = [audit.bucket.bucketName, ...(audit.trailBucket ? [audit.trailBucket.bucketName] : [])];
    tamperRule('S3', 'Changes to the slop2ship audit buckets', {
      eventSource: ['s3.amazonaws.com'],
      eventName: ['PutBucketPolicy', 'DeleteBucketPolicy', 'PutBucketLifecycle', 'DeleteBucketLifecycle',
        'PutBucketVersioning', 'PutObjectLockConfiguration', 'PutBucketEncryption', 'DeleteBucketEncryption',
        'PutBucketAcl', 'PutBucketPublicAccessBlock', 'DeleteBucketPublicAccessBlock', 'PutBucketReplication',
        'PutBucketOwnershipControls'],
      requestParameters: { bucketName: buckets },
    });
    tamperRule('Bedrock', 'Changes to the guardrail or to model invocation logging', {
      eventSource: ['bedrock.amazonaws.com'],
      eventName: ['DeleteGuardrail', 'UpdateGuardrail', 'DeleteModelInvocationLoggingConfiguration',
        'PutModelInvocationLoggingConfiguration'],
    });
    tamperRule('CloudTrail', 'Changes to CloudTrail trails', {
      eventSource: ['cloudtrail.amazonaws.com'],
      eventName: ['StopLogging', 'DeleteTrail', 'UpdateTrail', 'PutEventSelectors', 'PutInsightSelectors'],
    });
    tamperRule('Kms', 'Changes to the slop2ship key', {
      eventSource: ['kms.amazonaws.com'],
      eventName: ['DisableKey', 'ScheduleKeyDeletion', 'PutKeyPolicy', 'DisableKeyRotation'],
      $or: [
        { resources: { ARN: [key.keyArn] } },
        { requestParameters: { keyId: [key.keyArn, key.keyId] } },
      ],
    });
    const logGroupMatch: unknown[] = [{ prefix: `/${name}/` }];
    if (config.trail.logGroupName) logGroupMatch.push(config.trail.logGroupName);
    tamperRule('Logs', 'Changes to slop2ship log groups and their metric filters', {
      eventSource: ['logs.amazonaws.com'],
      eventName: ['DeleteLogGroup', 'PutRetentionPolicy', 'DeleteRetentionPolicy', 'DeleteMetricFilter',
        'PutMetricFilter', 'AssociateKmsKey', 'DisassociateKmsKey', 'DeleteSubscriptionFilter'],
      requestParameters: { logGroupName: logGroupMatch },
    });
    tamperRule('Monitoring', 'Changes to slop2ship alarms', {
      eventSource: ['monitoring.amazonaws.com'],
      eventName: ['DeleteAlarms', 'DisableAlarmActions', 'PutMetricAlarm'],
      requestParameters: { $or: [{ alarmNames: [{ prefix: `${name}-` }] }, { alarmName: [{ prefix: `${name}-` }] }] },
    });
    tamperRule('Sns', 'Changes to slop2ship topics', {
      eventSource: ['sns.amazonaws.com'],
      eventName: ['DeleteTopic', 'SetTopicAttributes', 'Unsubscribe', 'RemovePermission', 'AddPermission'],
      requestParameters: {
        $or: [
          { topicArn: [this.notifyTopic.topicArn, this.alarmTopic.topicArn] },
          { subscriptionArn: [{ prefix: `arn:${stack.partition}:sns:${stack.region}:${stack.account}:${name}-` }] },
        ],
      },
    });

    // Metric filters
    const namespace = name;
    const filterMetric = (group: logs.ILogGroup, id: string, pattern: string) => {
      new logs.MetricFilter(this, `${id}Filter`, {
        logGroup: group,
        filterName: `${name}-${id}`,
        filterPattern: logs.FilterPattern.literal(pattern),
        metricNamespace: namespace,
        metricName: id,
        metricValue: '1',
      });
      return new cloudwatch.Metric({ namespace, metricName: id, statistic: 'Sum', period: Duration.minutes(5) });
    };

    const specs: AlarmSpec[] = [];
    specs.push({
      name: `${name}-guardrail-interventions`,
      description: 'The Bedrock guardrail blocked or masked many model calls: possible prompt attacks, or secrets in prompts.',
      metric: new cloudwatch.Metric({
        namespace: 'AWS/Bedrock/Guardrails',
        metricName: 'InvocationsIntervened',
        dimensionsMap: { GuardrailArn: models.guardrail.attrGuardrailArn, GuardrailVersion: models.guardrailVersion.attrVersion },
        statistic: 'Sum',
        period: Duration.minutes(5),
      }),
      threshold: config.bedrock.interventionThreshold,
      kill: false,
    });
    specs.push({
      name: `${name}-guard-critical`,
      description: 'The slop2ship guard found prompt injection or a secret in tool output, or locked a session.',
      metric: filterMetric(audit.guardLogGroup, 'GuardCritical',
        '{ ($.event = "injection_detected") || ($.event = "secret_in_output") || ($.event = "circuit_breaker_tripped") }'),
      threshold: 1,
      kill: false,
    });
    specs.push({
      name: `${name}-guard-denies`,
      description: 'Many tool calls were denied by the slop2ship guard in five minutes.',
      metric: filterMetric(audit.guardLogGroup, 'GuardDenies', '{ ($.event = "tool_decision") && ($.decision = "deny") }'),
      threshold: config.guard.denyThreshold,
      kill: false,
    });

    if (audit.trailLogGroup) {
      const trail = audit.trailLogGroup;
      const notCfn = '($.sourceIPAddress != "cloudformation.amazonaws.com")';
      const operator = `($.userIdentity.arn = "*:assumed-role/${operatorRoleName(config)}/*")`;
      const notOperator = `($.userIdentity.arn != "*:assumed-role/${operatorRoleName(config)}/*")`;
      const notResponder = `($.userIdentity.arn != "*:assumed-role/${responderRoleName(config)}/*")`;
      const iamWrite = '($.eventSource = "iam.amazonaws.com") && ($.eventName != "Get*") && ($.eventName != "List*")';
      const slop2shipIam = `(($.requestParameters.policyArn = "*:policy/${name}-*") || ($.requestParameters.roleName = "${name}-*"))`;
      specs.push({
        name: `${name}-iam-tamper`,
        description: 'An IAM change to a slop2ship policy or role, not made by a deployment or the operator role.',
        metric: filterMetric(trail, 'IamTamper', `{ ${iamWrite} && ${slop2shipIam} && ${notCfn} && ${notOperator} && ${notResponder} }`),
        threshold: 1,
        kill: true,
      });
      specs.push({
        name: `${name}-operator-change`,
        description: 'A person changed IAM with the operator role (kill switch on or off). Check the alert record for who and why.',
        metric: filterMetric(trail, 'OperatorChange', `{ ${iamWrite} && ${operator} }`),
        threshold: 1,
        kill: false,
      });
      specs.push({
        name: `${name}-audit-delete-attempt`,
        description: 'Someone tried to delete audit records or change their retention.',
        metric: filterMetric(trail, 'AuditDeleteAttempt',
          `{ ($.eventSource = "s3.amazonaws.com") && ($.requestParameters.bucketName = "${audit.bucket.bucketName}") && `
          + '(($.eventName = "DeleteObject*") || ($.eventName = "PutObjectRetention") || ($.eventName = "PutObjectLegalHold")) }'),
        threshold: 1,
        kill: true,
      });
      specs.push({
        name: `${name}-alerting-tamper`,
        description: 'Someone changed the slop2ship tamper rules or the responder function.',
        metric: filterMetric(trail, 'AlertingTamper',
          `{ ((($.eventSource = "events.amazonaws.com") && (($.requestParameters.name = "${name}-*") || ($.requestParameters.rule = "${name}-*")))`
          + ` || (($.eventSource = "lambda.amazonaws.com") && ($.requestParameters.functionName = "*${name}-responder*")))`
          + ' && ($.eventName != "Describe*") && ($.eventName != "List*") && ($.eventName != "Get*") && ' + notCfn + ' }'),
        threshold: 1,
        kill: true,
      });
    } else {
      Annotations.of(this).addWarning('slop2ship: no trail log group, so IAM tamper, delete attempt and responder tamper alarms are off. '
        + 'Set trail.create to true, or trail.logGroupName to your organization trail log group.');
    }

    for (const spec of specs) {
      const alarm = new cloudwatch.Alarm(this, `Alarm-${spec.name}`, {
        alarmName: spec.name,
        alarmDescription: spec.description + (spec.kill ? ' The responder turns the kill switch on.' : ''),
        metric: spec.metric,
        threshold: spec.threshold,
        evaluationPeriods: 1,
        comparisonOperator: cloudwatch.ComparisonOperator.GREATER_THAN_OR_EQUAL_TO_THRESHOLD,
        treatMissingData: cloudwatch.TreatMissingData.NOT_BREACHING,
      });
      alarm.addAlarmAction(new actions.SnsAction(this.alarmTopic), new actions.SnsAction(this.notifyTopic));
      this.alarms.push(alarm);
      if (spec.kill) killAlarmNames.push(spec.name);
    }
    this.responder.addEnvironment('KILL_ALARMS', killAlarmNames.join(','));

    // The responder's own health goes straight to people.
    const health: Array<[string, string, cloudwatch.IMetric]> = [
      [`${name}-responder-errors`, 'The slop2ship responder failed. Alerts may be missing records or the kill switch.',
        this.responder.metricErrors({ period: Duration.minutes(5), statistic: 'Sum' })],
      [`${name}-responder-dead-letters`, 'Events the slop2ship responder could not handle are waiting in the dead-letter queue.',
        dlq.metricApproximateNumberOfMessagesVisible({ period: Duration.minutes(5), statistic: 'Maximum' })],
    ];
    for (const [alarmName, description, metric] of health) {
      const alarm = new cloudwatch.Alarm(this, `Alarm-${alarmName}`, {
        alarmName,
        alarmDescription: description,
        metric,
        threshold: 1,
        evaluationPeriods: 1,
        comparisonOperator: cloudwatch.ComparisonOperator.GREATER_THAN_OR_EQUAL_TO_THRESHOLD,
        treatMissingData: cloudwatch.TreatMissingData.NOT_BREACHING,
      });
      alarm.addAlarmAction(new actions.SnsAction(this.notifyTopic));
      this.alarms.push(alarm);
    }
  }
}
