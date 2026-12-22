import { Duration, RemovalPolicy, Stack } from 'aws-cdk-lib';
import * as cloudtrail from 'aws-cdk-lib/aws-cloudtrail';
import * as iam from 'aws-cdk-lib/aws-iam';
import * as kms from 'aws-cdk-lib/aws-kms';
import * as logs from 'aws-cdk-lib/aws-logs';
import * as s3 from 'aws-cdk-lib/aws-s3';
import { Construct } from 'constructs';
import { Slop2ShipConfig } from './config';

/** Where each kind of record goes in the audit bucket. */
export const PREFIX = {
  guard: 'guard',
  releases: 'releases',
  decisions: 'decisions',
  alerts: 'alerts',
} as const;

/** CloudWatch Logs allows only some periods: the shortest one that is not shorter than `days`. */
export function logRetention(days: number): logs.RetentionDays {
  const allowed = Object.values(logs.RetentionDays).filter((v): v is logs.RetentionDays => typeof v === 'number');
  return allowed.sort((a, b) => a - b).find((v) => v >= days) ?? logs.RetentionDays.INFINITE;
}

/** For log groups that only feed alarms and search: up to a year, never longer than the records. */
export function searchRetention(config: Slop2ShipConfig): logs.RetentionDays {
  return logRetention(Math.min(config.retentionDays, 365));
}

export interface AuditStoreProps {
  readonly config: Slop2ShipConfig;
  readonly key: kms.Key;
}

/**
 * Storage for everything slop2ship records, for as long as `retentionDays` says.
 *
 * - The audit bucket keeps guard logs, release records, GitLab decision exports and
 *   alert records. S3 Object Lock in compliance mode means nobody, root included,
 *   can delete or change a record before its retention ends. (A trial uses governance
 *   mode, so that the test data can be removed.)
 * - The trail bucket keeps CloudTrail logs, with the same lock, in a separate bucket
 *   so that the audit bucket's own data events can be recorded there.
 * - Log groups feed the alarms: CloudTrail (for IAM changes and delete attempts),
 *   guard events from runners and workstations, and Bedrock invocation logs.
 */
export class AuditStore extends Construct {
  readonly bucket: s3.Bucket;
  readonly trailBucket?: s3.Bucket;
  readonly trailLogGroup?: logs.ILogGroup;
  readonly guardLogGroup: logs.LogGroup;
  readonly bedrockLogGroup: logs.LogGroup;
  readonly bedrockLoggingRole: iam.Role;
  readonly guardWriterPolicy: iam.ManagedPolicy;

  constructor(scope: Construct, id: string, props: AuditStoreProps) {
    super(scope, id);
    const { config, key } = props;
    const stack = Stack.of(this);

    this.bucket = this.lockedBucket('AuditBucket', config, key);

    const logGroup = (lid: string, name: string, retention: logs.RetentionDays) => new logs.LogGroup(this, lid, {
      logGroupName: name,
      retention,
      encryptionKey: key,
      removalPolicy: RemovalPolicy.RETAIN,
    });
    key.addToResourcePolicy(new iam.PolicyStatement({
      sid: 'CloudWatchLogsUseKey',
      principals: [new iam.ServicePrincipal(`logs.${stack.region}.amazonaws.com`)],
      actions: ['kms:Encrypt*', 'kms:Decrypt*', 'kms:ReEncrypt*', 'kms:GenerateDataKey*', 'kms:Describe*'],
      resources: ['*'],
      conditions: {
        ArnLike: { 'kms:EncryptionContext:aws:logs:arn': `arn:${stack.partition}:logs:${stack.region}:${stack.account}:log-group:/${config.name}/*` },
      },
    }));

    if (config.trail.create) {
      this.trailBucket = this.lockedBucket('TrailBucket', config, key);
      const trailLogGroup = logGroup('TrailLogGroup', `/${config.name}/cloudtrail`, searchRetention(config));
      this.trailLogGroup = trailLogGroup;
      key.addToResourcePolicy(new iam.PolicyStatement({
        sid: 'CloudTrailEncryptLogs',
        principals: [new iam.ServicePrincipal('cloudtrail.amazonaws.com')],
        actions: ['kms:GenerateDataKey*', 'kms:DescribeKey'],
        resources: ['*'],
        conditions: {
          StringLike: { 'kms:EncryptionContext:aws:cloudtrail:arn': `arn:${stack.partition}:cloudtrail:*:${stack.account}:trail/*` },
        },
      }));
      const trail = new cloudtrail.Trail(this, 'Trail', {
        trailName: config.name,
        bucket: this.trailBucket,
        encryptionKey: key,
        isMultiRegionTrail: true,
        includeGlobalServiceEvents: true,
        enableFileValidation: true,
        sendToCloudWatchLogs: true,
        cloudWatchLogGroup: trailLogGroup,
      });
      // Record every read and write of audit records.
      trail.addS3EventSelector([{ bucket: this.bucket }], { readWriteType: cloudtrail.ReadWriteType.ALL });
    } else if (config.trail.logGroupName) {
      this.trailLogGroup = logs.LogGroup.fromLogGroupName(this, 'TrailLogGroup', config.trail.logGroupName);
    }

    this.guardLogGroup = logGroup('GuardLogGroup', `/${config.name}/guard`, searchRetention(config));
    // This log group is the only record of the model calls.
    this.bedrockLogGroup = logGroup('BedrockLogGroup', `/${config.name}/bedrock-invocations`, logRetention(config.retentionDays));

    // Bedrock writes model invocation logs with this role. scripts/aws/enable-bedrock-logging.sh
    // turns the logging on, because CloudFormation has no resource for it.
    this.bedrockLoggingRole = new iam.Role(this, 'BedrockLoggingRole', {
      roleName: `${config.name}-bedrock-logging`,
      assumedBy: new iam.ServicePrincipal('bedrock.amazonaws.com', {
        conditions: {
          StringEquals: { 'aws:SourceAccount': stack.account },
          ArnLike: { 'aws:SourceArn': `arn:${stack.partition}:bedrock:${stack.region}:${stack.account}:*` },
        },
      }),
      description: 'Bedrock writes model invocation logs to the slop2ship log group.',
    });
    this.bedrockLogGroup.grantWrite(this.bedrockLoggingRole);

    // Runners and workstations ship guard audit files and events with this policy.
    // Each principal can only write under its own user id, so it cannot add records
    // in another user's name.
    this.guardWriterPolicy = new iam.ManagedPolicy(this, 'GuardWriterPolicy', {
      managedPolicyName: `${config.name}-guard-writer`,
      description: 'Ship slop2ship guard audit logs: own S3 prefix and the guard log group only.',
      statements: [
        new iam.PolicyStatement({
          sid: 'ShipGuardAuditFiles',
          actions: ['s3:PutObject'],
          resources: [this.bucket.arnForObjects(`${PREFIX.guard}/\${aws:userid}/*`)],
        }),
        new iam.PolicyStatement({
          sid: 'EncryptAuditFiles',
          actions: ['kms:GenerateDataKey'],
          resources: [key.keyArn],
        }),
        new iam.PolicyStatement({
          sid: 'SendGuardEvents',
          actions: ['logs:CreateLogStream', 'logs:PutLogEvents', 'logs:DescribeLogStreams'],
          resources: [this.guardLogGroup.logGroupArn, `${this.guardLogGroup.logGroupArn}:*`],
        }),
      ],
    });
  }

  private lockedBucket(id: string, config: Slop2ShipConfig, key: kms.Key): s3.Bucket {
    const days = Duration.days(config.retentionDays);
    // S3 refuses a move to cheaper storage on or after the day the record is deleted.
    const archive = [
      { storageClass: s3.StorageClass.GLACIER_INSTANT_RETRIEVAL, after: 90 },
      { storageClass: s3.StorageClass.DEEP_ARCHIVE, after: 365 },
    ].filter((t) => config.deleteAfterDays === 0 || t.after < config.deleteAfterDays)
      .map((t) => ({ storageClass: t.storageClass, transitionAfter: Duration.days(t.after) }));
    const deleteAfter = config.deleteAfterDays > 0 ? Duration.days(config.deleteAfterDays) : undefined;
    return new s3.Bucket(this, id, {
      versioned: true,
      objectLockEnabled: true,
      objectLockDefaultRetention: config.trial
        ? s3.ObjectLockRetention.governance(days)
        : s3.ObjectLockRetention.compliance(days),
      encryption: s3.BucketEncryption.KMS,
      encryptionKey: key,
      bucketKeyEnabled: true,
      blockPublicAccess: s3.BlockPublicAccess.BLOCK_ALL,
      objectOwnership: s3.ObjectOwnership.BUCKET_OWNER_ENFORCED,
      enforceSSL: true,
      minimumTLSVersion: 1.2,
      removalPolicy: RemovalPolicy.RETAIN,
      lifecycleRules: [{
        id: 'archive',
        transitions: archive,
        noncurrentVersionTransitions: archive,
        expiration: deleteAfter,
        noncurrentVersionExpiration: deleteAfter,
        abortIncompleteMultipartUploadAfter: Duration.days(7),
      }],
    });
  }
}
