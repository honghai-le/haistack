import { Duration, Stack } from 'aws-cdk-lib';
import * as iam from 'aws-cdk-lib/aws-iam';
import * as kms from 'aws-cdk-lib/aws-kms';
import * as s3 from 'aws-cdk-lib/aws-s3';
import { Construct } from 'constructs';
import { PREFIX } from './audit-store';
import { AppProject, Slop2ShipConfig, pathKey } from './config';

export interface GitLabOidcProps {
  readonly config: Slop2ShipConfig;
  readonly auditBucket: s3.IBucket;
  readonly key: kms.IKey;
}

export interface AppRoles {
  readonly app: AppProject;
  readonly planRole: iam.Role;
  readonly deployRole: iam.Role;
}

/**
 * GitLab CI gets short-lived AWS credentials through OIDC. No AWS keys are stored in GitLab.
 *
 * For each application project:
 * - the plan role is trusted by the project's pipelines on any branch. It can only read
 *   the project's CloudFormation stacks and the CDK bootstrap version, which is what
 *   `cdk diff --no-change-set` needs. It cannot assume the CDK lookup role, because
 *   that role has ReadOnlyAccess to the whole account.
 * - the deploy role is trusted only for the deploy branch. It can assume the CDK
 *   bootstrap roles that deploy and publish assets, and write release records.
 *   GitLab adds the human decision: a protected environment with approvals and a
 *   protected runner.
 */
export class GitLabOidc extends Construct {
  readonly providerArn: string;
  readonly appRoles: AppRoles[];
  readonly exportRole?: iam.Role;

  constructor(scope: Construct, id: string, props: GitLabOidcProps) {
    super(scope, id);
    const { config, auditBucket, key } = props;
    const stack = Stack.of(this);
    const gl = config.gitlab;

    this.providerArn = gl.existingProviderArn
      ?? new iam.OidcProviderNative(this, 'Provider', { url: `https://${gl.issuer}`, clientIds: [gl.audience] }).oidcProviderArn;

    const trust = (subject: string, exact: boolean) => new iam.WebIdentityPrincipal(this.providerArn, exact
      ? { StringEquals: { [`${gl.issuer}:aud`]: gl.audience, [`${gl.issuer}:sub`]: subject } }
      : { StringEquals: { [`${gl.issuer}:aud`]: gl.audience }, StringLike: { [`${gl.issuer}:sub`]: subject } });
    const branchSubject = (project: string, branch: string) => `project_path:${project}:ref_type:branch:ref:${branch}`;

    this.appRoles = gl.apps.map((app) => {
      const planRole = new iam.Role(this, `${app.name}PlanRole`, {
        roleName: `${config.name}-${app.name}-plan`,
        description: `cdk diff for ${app.project} merge requests: read-only.`,
        assumedBy: trust(branchSubject(app.project, '*'), false),
        maxSessionDuration: Duration.hours(1),
      });
      planRole.addToPolicy(new iam.PolicyStatement({
        sid: 'ReadAppStacks',
        actions: [
          'cloudformation:DescribeStacks',
          'cloudformation:GetTemplate',
          'cloudformation:GetTemplateSummary',
          'cloudformation:ListStackResources',
          'cloudformation:DescribeStackResources',
        ],
        resources: [`arn:${stack.partition}:cloudformation:${stack.region}:${stack.account}:stack/${app.stackPattern}/*`],
      }));
      planRole.addToPolicy(new iam.PolicyStatement({
        sid: 'ReadBootstrapVersion',
        actions: ['ssm:GetParameter'],
        resources: [`arn:${stack.partition}:ssm:${stack.region}:${stack.account}:parameter/cdk-bootstrap/${app.cdkQualifier}/version`],
      }));

      const deployRole = new iam.Role(this, `${app.name}DeployRole`, {
        roleName: `${config.name}-${app.name}-deploy`,
        description: `cdk deploy for ${app.project} from ${app.branch} after a person approves the deployment in GitLab.`,
        assumedBy: trust(branchSubject(app.project, app.branch), true),
        maxSessionDuration: Duration.hours(1),
      });
      const bootstrapRole = (kind: string) =>
        `arn:${stack.partition}:iam::${stack.account}:role/cdk-${app.cdkQualifier}-${kind}-role-${stack.account}-${stack.region}`;
      deployRole.addToPolicy(new iam.PolicyStatement({
        sid: 'UseCdkBootstrapRoles',
        actions: ['sts:AssumeRole', 'sts:TagSession'],
        resources: [bootstrapRole('deploy'), bootstrapRole('file-publishing'), bootstrapRole('image-publishing')],
      }));
      deployRole.addToPolicy(new iam.PolicyStatement({
        sid: 'WriteReleaseRecords',
        actions: ['s3:PutObject'],
        resources: [auditBucket.arnForObjects(`${PREFIX.releases}/${pathKey(app.project)}/*`)],
      }));
      deployRole.addToPolicy(new iam.PolicyStatement({
        sid: 'EncryptReleaseRecords',
        actions: ['kms:GenerateDataKey'],
        resources: [key.keyArn],
      }));
      return { app, planRole, deployRole };
    });

    if (gl.auditProject && gl.exportGroups.length > 0) {
      this.exportRole = new iam.Role(this, 'DecisionExportRole', {
        roleName: `${config.name}-decision-export`,
        description: `Daily GitLab decision export from ${gl.auditProject}.`,
        assumedBy: trust(branchSubject(gl.auditProject, gl.auditBranch), true),
        maxSessionDuration: Duration.hours(1),
      });
      this.exportRole.addToPolicy(new iam.PolicyStatement({
        sid: 'WriteDecisionRecords',
        actions: ['s3:PutObject'],
        resources: gl.exportGroups.map((group) => auditBucket.arnForObjects(`${PREFIX.decisions}/${pathKey(group)}/*`)),
      }));
      this.exportRole.addToPolicy(new iam.PolicyStatement({
        sid: 'EncryptDecisionRecords',
        actions: ['kms:GenerateDataKey'],
        resources: [key.keyArn],
      }));
    }
  }
}
