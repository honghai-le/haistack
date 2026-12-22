import assert from 'node:assert/strict';
import { describe, it } from 'node:test';
import { readFileSync } from 'node:fs';
import { App } from 'aws-cdk-lib';
import { Annotations, Match, Template } from 'aws-cdk-lib/assertions';
import { RetentionDays } from 'aws-cdk-lib/aws-logs';
import { logRetention } from '../lib/audit-store';
import { loadConfig } from '../lib/config';
import { Slop2ShipStack } from '../lib/slop2ship-stack';

const BASE = {
  name: 'slop2ship',
  retentionDays: 700,
  alertEmails: ['security@example.com'],
  gitlab: {
    url: 'https://gitlab.example.com',
    auditProject: 'grp/slop2ship-audit',
    exportGroups: ['grp'],
    apps: [{ name: 'svc', project: 'grp/svc', branch: 'main', stackPattern: 'Svc*' }],
  },
};

function synth(overrides: Record<string, unknown> = {}) {
  const app = new App();
  const stack = new Slop2ShipStack(app, 'Slop2Ship', {
    config: loadConfig({ ...BASE, ...overrides }),
    env: { account: '111111111111', region: 'eu-west-1' },
  });
  return { stack, template: Template.fromStack(stack) };
}

type Resource = { Type: string; Properties: Record<string, any>; DeletionPolicy?: string };
type Statement = { Sid?: string; Effect: string; Action: string | string[]; Resource?: unknown; Condition?: Record<string, any> };

const json = (value: unknown) => JSON.stringify(value);
const actions = (s: Statement) => (Array.isArray(s.Action) ? s.Action : [s.Action]);

function resources(template: Template, type: string): Resource[] {
  return Object.values(template.findResources(type)) as Resource[];
}

function role(template: Template, name: string): Resource {
  const found = resources(template, 'AWS::IAM::Role').find((r) => r.Properties.RoleName === name);
  assert.ok(found, `role ${name} exists`);
  return found;
}

/** Every statement in inline policies attached to a role, by the role's logical id. */
function roleStatements(template: Template, roleName: string): Statement[] {
  const ids = Object.entries(template.findResources('AWS::IAM::Role'))
    .filter(([, r]) => (r as Resource).Properties.RoleName === roleName).map(([id]) => id);
  return resources(template, 'AWS::IAM::Policy')
    .filter((p) => (p.Properties.Roles ?? []).some((r: any) => ids.includes(r.Ref)))
    .flatMap((p) => p.Properties.PolicyDocument.Statement as Statement[]);
}

function managedPolicy(template: Template, name: string): Statement[] {
  const found = resources(template, 'AWS::IAM::ManagedPolicy').find((p) => p.Properties.ManagedPolicyName === name);
  assert.ok(found, `managed policy ${name} exists`);
  return found.Properties.PolicyDocument.Statement as Statement[];
}

describe('audit store', () => {
  const { template } = synth();

  it('locks every audit record for the chosen time in compliance mode', () => {
    const buckets = resources(template, 'AWS::S3::Bucket');
    assert.equal(buckets.length, 2, 'audit bucket and trail bucket');
    for (const b of buckets) {
      assert.deepEqual(b.Properties.ObjectLockConfiguration, {
        ObjectLockEnabled: 'Enabled',
        Rule: { DefaultRetention: { Mode: 'COMPLIANCE', Days: 700 } },
      });
      assert.equal(b.Properties.ObjectLockEnabled, true);
      assert.equal(b.Properties.VersioningConfiguration.Status, 'Enabled');
      assert.equal(b.Properties.BucketEncryption.ServerSideEncryptionConfiguration[0].ServerSideEncryptionByDefault.SSEAlgorithm, 'aws:kms');
      assert.deepEqual(b.Properties.PublicAccessBlockConfiguration, {
        BlockPublicAcls: true, BlockPublicPolicy: true, IgnorePublicAcls: true, RestrictPublicBuckets: true,
      });
      assert.equal(b.DeletionPolicy, 'Retain');
      const lifecycle = b.Properties.LifecycleConfiguration.Rules[0];
      assert.equal(lifecycle.ExpirationInDays, undefined, 'records are kept unless deleteAfterDays is set');
    }
  });

  it('refuses requests without TLS', () => {
    for (const p of resources(template, 'AWS::S3::BucketPolicy')) {
      const statements = p.Properties.PolicyDocument.Statement as Statement[];
      assert.ok(statements.some((s) => s.Effect === 'Deny' && json(s.Condition).includes('aws:SecureTransport')));
    }
  });

  it('keeps the key and log groups when the stack is deleted', () => {
    template.hasResource('AWS::KMS::Key', { DeletionPolicy: 'Retain', Properties: { EnableKeyRotation: true } });
    for (const g of resources(template, 'AWS::Logs::LogGroup')) {
      assert.equal(g.DeletionPolicy, 'Retain');
      assert.ok(g.Properties.KmsKeyId, `${g.Properties.LogGroupName} is encrypted`);
    }
  });

  it('keeps log groups at least as long as the records they are the only copy of', () => {
    const kept = (t: Template) => Object.fromEntries(resources(t, 'AWS::Logs::LogGroup')
      .map((g) => [g.Properties.LogGroupName, g.Properties.RetentionInDays]));
    assert.deepEqual(kept(template), { '/slop2ship/cloudtrail': 365, '/slop2ship/guard': 365, '/slop2ship/responder': 365, '/slop2ship/bedrock-invocations': 731 });
    assert.deepEqual(kept(synth({ retentionDays: 30 }).template),
      { '/slop2ship/cloudtrail': 30, '/slop2ship/guard': 30, '/slop2ship/responder': 30, '/slop2ship/bedrock-invocations': 30 });
    assert.equal(logRetention(1), RetentionDays.ONE_DAY);
    assert.equal(logRetention(31), RetentionDays.TWO_MONTHS);
    assert.equal(logRetention(20000), RetentionDays.INFINITE);
  });

  it('records reads and writes of audit records in a validated multi-region trail', () => {
    template.hasResourceProperties('AWS::CloudTrail::Trail', {
      IsMultiRegionTrail: true,
      IncludeGlobalServiceEvents: true,
      EnableLogFileValidation: true,
      EventSelectors: Match.arrayWith([Match.objectLike({ ReadWriteType: 'All' })]),
    });
  });

  it('lets each machine write guard logs only under its own user id', () => {
    const statements = managedPolicy(template, 'slop2ship-guard-writer');
    const put = statements.find((s) => s.Sid === 'ShipGuardAuditFiles')!;
    assert.deepEqual(actions(put), ['s3:PutObject']);
    assert.match(json(put.Resource), /guard\/\$\{aws:userid\}\/\*/);
  });

  it('moves records to cheaper storage only before the day they are deleted', () => {
    const days = (deleteAfterDays: number) => resources(synth({ retentionDays: 30, deleteAfterDays }).template, 'AWS::S3::Bucket')
      .map((b) => b.Properties.LifecycleConfiguration.Rules[0])
      .map((r) => [r.ExpirationInDays, (r.Transitions ?? []).map((t: any) => t.TransitionInDays)]);
    assert.deepEqual(days(30), [[30, []], [30, []]]);
    assert.deepEqual(days(120), [[120, [90]], [120, [90]]]);
    assert.deepEqual(days(400), [[400, [90, 365]], [400, [90, 365]]]);
  });

  it('uses governance mode in a trial, so that test data can be removed', () => {
    const { template: trial } = synth({ trial: true, retentionDays: 7 });
    for (const b of resources(trial, 'AWS::S3::Bucket')) {
      assert.deepEqual(b.Properties.ObjectLockConfiguration.Rule.DefaultRetention, { Mode: 'GOVERNANCE', Days: 7 });
    }
  });
});

describe('model access', () => {
  const { template } = synth();

  it('blocks prompt attacks in the guardrail', () => {
    template.hasResourceProperties('AWS::Bedrock::Guardrail', {
      ContentPolicyConfig: { FiltersConfig: Match.arrayWith([{ Type: 'PROMPT_ATTACK', InputStrength: 'HIGH', OutputStrength: 'NONE' }]) },
    });
    template.resourceCountIs('AWS::Bedrock::GuardrailVersion', 1);
  });

  it('allows model calls only with the guardrail and denies them without it', () => {
    const statements = managedPolicy(template, 'slop2ship-bedrock-invoke');
    const allow = statements.find((s) => s.Sid === 'InvokeWithGuardrail')!;
    assert.equal(allow.Effect, 'Allow');
    assert.ok(allow.Condition?.StringEquals?.['bedrock:GuardrailIdentifier']);
    const deny = statements.find((s) => s.Sid === 'DenyWithoutGuardrail')!;
    assert.equal(deny.Effect, 'Deny');
    assert.deepEqual(actions(deny).sort(), ['bedrock:InvokeModel', 'bedrock:InvokeModelWithResponseStream']);
    assert.equal(deny.Resource, '*');
    assert.deepEqual(deny.Condition?.StringNotEquals?.['bedrock:GuardrailIdentifier'], allow.Condition?.StringEquals?.['bedrock:GuardrailIdentifier']);
    for (const s of statements.filter((x) => x.Effect === 'Allow')) {
      assert.ok(actions(s).every((a) => !a.includes('*')), `no wildcard actions in ${s.Sid}`);
    }
  });

  it('ships the kill switch off: it denies nothing real', () => {
    const statements = managedPolicy(template, 'slop2ship-kill-switch');
    assert.equal(statements.length, 1);
    assert.equal(statements[0].Sid, 'KillSwitchOff');
    assert.equal(statements[0].Effect, 'Deny');
    assert.match(json(statements[0].Resource), /kill-switch-is-off/);
  });

  it('lets the responder turn the kill switch on but never set an old version back', () => {
    const statements = roleStatements(template, 'slop2ship-responder');
    const all = statements.flatMap(actions);
    assert.ok(all.includes('iam:CreatePolicyVersion'));
    assert.ok(!all.includes('iam:SetDefaultPolicyVersion'));
    const operator = roleStatements(template, 'slop2ship-operator');
    assert.ok(operator.flatMap(actions).includes('iam:SetDefaultPolicyVersion'));
    const pass = operator.find((s) => s.Sid === 'PassBedrockLoggingRole')!;
    assert.equal(pass.Condition?.StringEquals?.['iam:PassedToService'], 'bedrock.amazonaws.com');
    assert.match(json(operator.find((s) => s.Sid === 'WriteManualAlertRecords')!.Resource), /alerts\/manual\/\*/);
  });
});

describe('GitLab OIDC roles', () => {
  const { template } = synth();
  const issuer = 'gitlab.example.com';

  it('trusts the plan role for the project on any branch, read-only', () => {
    const plan = role(template, 'slop2ship-svc-plan');
    const trust = plan.Properties.AssumeRolePolicyDocument.Statement[0];
    assert.equal(trust.Action, 'sts:AssumeRoleWithWebIdentity');
    assert.equal(trust.Condition.StringEquals[`${issuer}:aud`], 'sts.amazonaws.com');
    assert.equal(trust.Condition.StringLike[`${issuer}:sub`], 'project_path:grp/svc:ref_type:branch:ref:*');
    const all = roleStatements(template, 'slop2ship-svc-plan').flatMap(actions);
    assert.ok(all.length > 0);
    for (const a of all) {
      assert.match(a, /^(cloudformation:(Describe|Get|List)|ssm:GetParameter$)/, `plan role action ${a} is read-only`);
    }
    assert.ok(!all.some((a) => a.startsWith('sts:')), 'the plan role cannot assume the CDK lookup role');
  });

  it('trusts the deploy role only for the deploy branch, and it can only use the CDK bootstrap roles', () => {
    const deploy = role(template, 'slop2ship-svc-deploy');
    const trust = deploy.Properties.AssumeRolePolicyDocument.Statement[0];
    assert.equal(trust.Condition.StringEquals[`${issuer}:sub`], 'project_path:grp/svc:ref_type:branch:ref:main');
    assert.equal(trust.Condition.StringLike, undefined);
    const statements = roleStatements(template, 'slop2ship-svc-deploy');
    const assume = statements.find((s) => s.Sid === 'UseCdkBootstrapRoles')!;
    const targets = json(assume.Resource);
    for (const kind of ['deploy', 'file-publishing', 'image-publishing']) assert.ok(targets.includes(`cdk-hnb659fds-${kind}-role-`));
    assert.ok(!targets.includes('lookup-role'));
    const put = statements.find((s) => s.Sid === 'WriteReleaseRecords')!;
    assert.match(json(put.Resource), /releases\/grp_svc\/\*/);
  });

  it('lets the export role write only decision records for its groups', () => {
    const statements = roleStatements(template, 'slop2ship-decision-export');
    const put = statements.find((s) => s.Sid === 'WriteDecisionRecords')!;
    assert.match(json(put.Resource), /decisions\/grp\/\*/);
    const trust = role(template, 'slop2ship-decision-export').Properties.AssumeRolePolicyDocument.Statement[0];
    assert.equal(trust.Condition.StringEquals[`${issuer}:sub`], 'project_path:grp/slop2ship-audit:ref_type:branch:ref:main');
  });

  it('reuses an existing OIDC provider when one is given', () => {
    const { template: t } = synth({
      gitlab: { ...BASE.gitlab, existingProviderArn: 'arn:aws:iam::111111111111:oidc-provider/gitlab.example.com' },
    });
    t.resourceCountIs('AWS::IAM::OIDCProvider', 0);
    t.resourceCountIs('Custom::AWSCDKOpenIdConnectProvider', 0);
  });
});

describe('alerting', () => {
  const { stack, template } = synth();

  it('has a tamper rule per service that ignores CloudFormation deployments', () => {
    const rules = resources(template, 'AWS::Events::Rule');
    assert.equal(rules.length, 7);
    for (const r of rules) {
      assert.match(r.Properties.Name, /^slop2ship-tamper-/);
      assert.deepEqual(r.Properties.EventPattern.detail.sourceIPAddress, [{ 'anything-but': 'cloudformation.amazonaws.com' }]);
    }
  });

  it('alarms on guard events, the guardrail, IAM tampering and delete attempts', () => {
    const names = resources(template, 'AWS::CloudWatch::Alarm').map((a) => a.Properties.AlarmName).sort();
    assert.deepEqual(names, [
      'slop2ship-alerting-tamper', 'slop2ship-audit-delete-attempt', 'slop2ship-guard-critical', 'slop2ship-guard-denies',
      'slop2ship-guardrail-interventions', 'slop2ship-iam-tamper', 'slop2ship-operator-change',
      'slop2ship-responder-dead-letters', 'slop2ship-responder-errors',
    ]);
  });

  it('turns the kill switch on only for tampering', () => {
    const fn = resources(template, 'AWS::Lambda::Function').find((f) => f.Properties.FunctionName === 'slop2ship-responder')!;
    const env = fn.Properties.Environment.Variables;
    assert.equal(env.AUTO_KILL_SWITCH, 'true');
    assert.equal(env.OPERATOR_ROLE_NAME, 'slop2ship-operator');
    assert.deepEqual(env.KILL_ALARMS.split(',').sort(), ['slop2ship-alerting-tamper', 'slop2ship-audit-delete-attempt', 'slop2ship-iam-tamper']);
  });

  it('does not count the operator role or deployments as IAM tampering', () => {
    const filter = resources(template, 'AWS::Logs::MetricFilter').find((f) => f.Properties.FilterName === 'slop2ship-IamTamper')!;
    const pattern = json(filter.Properties.FilterPattern);
    assert.ok(pattern.includes('assumed-role/slop2ship-operator/'));
    assert.ok(pattern.includes('cloudformation.amazonaws.com'));
    assert.ok(pattern.includes('slop2ship-responder'));
  });

  it('encrypts topics and sends every alarm to people', () => {
    for (const t of resources(template, 'AWS::SNS::Topic')) assert.ok(t.Properties.KmsMasterKeyId);
    template.hasResourceProperties('AWS::SNS::Subscription', { Protocol: 'email', Endpoint: 'security@example.com' });
    for (const a of resources(template, 'AWS::CloudWatch::Alarm')) {
      assert.ok(json(a.Properties.AlarmActions).includes('NotifyTopic'), `${a.Properties.AlarmName} notifies people`);
    }
  });

  it('protects the stack from deletion', () => {
    assert.equal(stack.terminationProtection, true);
  });

  it('warns when there is no trail log group for the IAM alarms', () => {
    const { stack: s, template: t } = synth({ trail: { create: false } });
    assert.equal(resources(t, 'AWS::CloudTrail::Trail').length, 0);
    assert.ok(!resources(t, 'AWS::CloudWatch::Alarm').some((a) => a.Properties.AlarmName === 'slop2ship-iam-tamper'));
    Annotations.fromStack(s).hasWarning('*', Match.stringLikeRegexp('no trail log group'));
    const { template: org } = synth({ trail: { create: false, logGroupName: 'org-trail' } });
    assert.ok(resources(org, 'AWS::CloudWatch::Alarm').some((a) => a.Properties.AlarmName === 'slop2ship-iam-tamper'));
  });
});

describe('config', () => {
  const bad = (overrides: Record<string, unknown>, message: RegExp) =>
    assert.throws(() => loadConfig({ ...BASE, ...overrides }), message);

  it('has no default for the retention: the user of slop2ship chooses it', () => {
    bad({ retentionDays: undefined }, /choose slop2ship.retentionDays/);
    const shipped = JSON.parse(readFileSync('cdk.json', 'utf8')).context.slop2ship;
    assert.throws(() => loadConfig(shipped), /choose slop2ship.retentionDays/);
    assert.equal(loadConfig({ ...shipped, retentionDays: 90 }).retentionDays, 90);
    for (const wrong of [0, 1.5, '90']) bad({ retentionDays: wrong }, /whole number of at least 1/);
    bad({ deleteAfterDays: 30 }, /deleteAfterDays/);
  });

  it('rejects wildcards and plain http in GitLab settings', () => {
    bad({ gitlab: { ...BASE.gitlab, url: 'http://gitlab.example.com' } }, /plain https URL/);
    bad({ gitlab: { ...BASE.gitlab, apps: [{ name: 'svc', project: 'grp/*', stackPattern: 'Svc*' }] } }, /project path/);
    bad({ gitlab: { ...BASE.gitlab, apps: [{ name: 'svc', project: 'grp/svc', branch: 'release/*', stackPattern: 'Svc*' }] } }, /branch/);
    bad({ gitlab: { ...BASE.gitlab, apps: [{ name: 'svc', project: 'grp/svc', stackPattern: '*' }] } }, /stackPattern/);
    bad({ gitlab: { ...BASE.gitlab, auditProject: undefined } }, /exportGroups needs/);
    bad({ gitlab: { ...BASE.gitlab, apps: [BASE.gitlab.apps[0], BASE.gitlab.apps[0]] } }, /used twice/);
  });

  it('fails when the context is missing', () => {
    assert.throws(() => loadConfig(undefined), /add a "slop2ship" object/);
  });

  it('keeps the issuer path for GitLab under a sub-path', () => {
    const config = loadConfig({ ...BASE, gitlab: { ...BASE.gitlab, url: 'https://example.com/gitlab/' } });
    assert.equal(config.gitlab.issuer, 'example.com/gitlab');
  });
});
