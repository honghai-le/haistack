import { CfnOutput, Duration, RemovalPolicy, Stack, StackProps, Tags } from 'aws-cdk-lib';
import * as iam from 'aws-cdk-lib/aws-iam';
import * as kms from 'aws-cdk-lib/aws-kms';
import { Construct } from 'constructs';
import { Alerting } from './alerting';
import { AuditStore, PREFIX } from './audit-store';
import { Slop2ShipConfig } from './config';
import { GitLabOidc } from './gitlab-oidc';
import { ModelAccess } from './model-access';

export interface Slop2ShipStackProps extends StackProps {
  readonly config: Slop2ShipConfig;
}

/**
 * The AWS side of slop2ship: locked audit storage, model access through a
 * guardrail, alerts with an automatic kill switch, and GitLab OIDC roles for
 * `cdk diff` and human-approved `cdk deploy`.
 */
export class Slop2ShipStack extends Stack {
  readonly key: kms.Key;
  readonly audit: AuditStore;
  readonly models: ModelAccess;
  readonly alerting: Alerting;
  readonly gitlab: GitLabOidc;

  constructor(scope: Construct, id: string, props: Slop2ShipStackProps) {
    super(scope, id, { terminationProtection: true, ...props });
    const { config } = props;
    Tags.of(this).add('slop2ship', config.name);

    this.key = new kms.Key(this, 'Key', {
      alias: `alias/${config.name}`,
      description: 'slop2ship audit records, logs and alerts',
      enableKeyRotation: true,
      removalPolicy: RemovalPolicy.RETAIN,
      pendingWindow: Duration.days(30),
    });

    this.audit = new AuditStore(this, 'Audit', { config, key: this.key });
    this.models = new ModelAccess(this, 'Models', { config });
    this.alerting = new Alerting(this, 'Alerting', { config, key: this.key, audit: this.audit, models: this.models });
    this.gitlab = new GitLabOidc(this, 'GitLab', { config, auditBucket: this.audit.bucket, key: this.key });

    // The operator role also sets up Bedrock logging and records why it changed the kill switch.
    const operator = this.models.operatorRole;
    operator.addToPolicy(new iam.PolicyStatement({
      sid: 'SetUpBedrockLogging',
      actions: ['bedrock:PutModelInvocationLoggingConfiguration', 'bedrock:GetModelInvocationLoggingConfiguration'],
      resources: ['*'],
    }));
    operator.addToPolicy(new iam.PolicyStatement({
      sid: 'PassBedrockLoggingRole',
      actions: ['iam:PassRole'],
      resources: [this.audit.bedrockLoggingRole.roleArn],
      conditions: { StringEquals: { 'iam:PassedToService': 'bedrock.amazonaws.com' } },
    }));
    operator.addToPolicy(new iam.PolicyStatement({
      sid: 'WriteManualAlertRecords',
      actions: ['s3:PutObject'],
      resources: [this.audit.bucket.arnForObjects(`${PREFIX.alerts}/manual/*`)],
    }));
    operator.addToPolicy(new iam.PolicyStatement({
      sid: 'ReadStackOutputs',
      actions: ['cloudformation:DescribeStacks'],
      resources: [this.stackId],
    }));
    this.key.grant(operator, 'kms:GenerateDataKey');

    const out = (id: string, value: string, description: string) => new CfnOutput(this, id, { value, description });
    out('AuditBucketName', this.audit.bucket.bucketName, 'audit_bucket input of the release and decision-export components');
    if (this.audit.trailBucket) out('TrailBucketName', this.audit.trailBucket.bucketName, 'CloudTrail logs, locked for the retention period');
    out('KeyArn', this.key.keyArn, 'KMS key for audit records, logs and alerts');
    out('GuardrailArn', this.models.guardrail.attrGuardrailArn, 'X-Amzn-Bedrock-GuardrailIdentifier header (use the full ARN)');
    out('GuardrailVersion', this.models.guardrailVersion.attrVersion, 'X-Amzn-Bedrock-GuardrailVersion header');
    out('BedrockInvokePolicyArn', this.models.invokePolicy.managedPolicyArn, 'Attach to the permission set for AI tools');
    out('KillSwitchPolicyArn', this.models.killSwitchPolicy.managedPolicyArn, 'Attach next to the invoke policy');
    out('OperatorRoleArn', this.models.operatorRole.roleArn, 'Security team role for scripts/aws/kill-switch.sh and enable-bedrock-logging.sh');
    out('GuardWriterPolicyArn', this.audit.guardWriterPolicy.managedPolicyArn, 'Attach to runner and workstation roles that ship guard logs');
    out('GuardLogGroupName', this.audit.guardLogGroup.logGroupName, 'CloudWatch agent destination for guard events');
    out('BedrockLogGroupName', this.audit.bedrockLogGroup.logGroupName, 'Bedrock model invocation logs');
    out('BedrockLoggingRoleArn', this.audit.bedrockLoggingRole.roleArn, 'Used by scripts/aws/enable-bedrock-logging.sh');
    out('NotifyTopicArn', this.alerting.notifyTopic.topicArn, 'Subscribe people and chat tools here');
    out('GitLabOidcProviderArn', this.gitlab.providerArn, 'GitLab OIDC identity provider');
    for (const roles of this.gitlab.appRoles) {
      out(`${roles.app.name}PlanRoleArn`, roles.planRole.roleArn, `plan_role_arn for ${roles.app.project}`);
      out(`${roles.app.name}DeployRoleArn`, roles.deployRole.roleArn, `deploy_role_arn for ${roles.app.project}`);
    }
    if (this.gitlab.exportRole) out('DecisionExportRoleArn', this.gitlab.exportRole.roleArn, 'export_role_arn of the decision-export component');
  }
}
