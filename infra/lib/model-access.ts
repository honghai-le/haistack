import { createHash } from 'crypto';
import { Duration, Stack } from 'aws-cdk-lib';
import * as bedrock from 'aws-cdk-lib/aws-bedrock';
import * as iam from 'aws-cdk-lib/aws-iam';
import { Construct } from 'constructs';
import { Slop2ShipConfig } from './config';

/** The statement id the responder and kill-switch.sh use for "kill switch on". */
export const KILL_SWITCH_ON_SID = 'KillSwitchOn';
export const KILL_SWITCH_OFF_SID = 'KillSwitchOff';

/** The security team's role: kill switch, Bedrock logging, manual alert records. */
export function operatorRoleName(config: Slop2ShipConfig): string {
  return `${config.name}-operator`;
}

export function responderRoleName(config: Slop2ShipConfig): string {
  return `${config.name}-responder`;
}

const MODEL_CALLS = ['bedrock:InvokeModel', 'bedrock:InvokeModelWithResponseStream'];

export interface ModelAccessProps {
  readonly config: Slop2ShipConfig;
}

/**
 * Model access through Amazon Bedrock with a guardrail that cannot be skipped.
 *
 * - The guardrail blocks prompt attacks in the input and masks credentials.
 * - The invoke policy allows model calls only with that guardrail version, and
 *   denies them otherwise. Attach it to the permission set people use for AI tools.
 * - The kill-switch policy denies nothing until the responder or kill-switch.sh
 *   makes a new default version that denies every model call. Attach it next to the
 *   invoke policy. Only a person sets the old version back (kill-switch.sh off),
 *   through the operator role. Changes made with that role send a notice; any
 *   other change to slop2ship policies turns the kill switch on.
 */
export class ModelAccess extends Construct {
  readonly guardrail: bedrock.CfnGuardrail;
  readonly guardrailVersion: bedrock.CfnGuardrailVersion;
  readonly guardrailVersionArn: string;
  readonly invokePolicy: iam.ManagedPolicy;
  readonly killSwitchPolicy: iam.ManagedPolicy;
  readonly operatorRole: iam.Role;

  constructor(scope: Construct, id: string, props: ModelAccessProps) {
    super(scope, id);
    const { config } = props;
    const stack = Stack.of(this);

    const guardrailProps: bedrock.CfnGuardrailProps = {
      name: config.name,
      description: 'slop2ship: blocks prompt attacks and masks credentials in model calls from AI coding tools.',
      blockedInputMessaging: 'slop2ship: the Bedrock guardrail blocked this request (possible prompt attack or secret). '
        + 'The call is logged. Tell the user what you were doing.',
      blockedOutputsMessaging: 'slop2ship: the Bedrock guardrail blocked this response. The call is logged.',
      contentPolicyConfig: {
        filtersConfig: [
          // Prompt attack filtering works on input only; output strength must be NONE.
          { type: 'PROMPT_ATTACK', inputStrength: 'HIGH', outputStrength: 'NONE' },
        ],
      },
      sensitiveInformationPolicyConfig: {
        piiEntitiesConfig: [
          { type: 'AWS_ACCESS_KEY', action: 'ANONYMIZE' },
          { type: 'AWS_SECRET_KEY', action: 'ANONYMIZE' },
          { type: 'CREDIT_DEBIT_CARD_NUMBER', action: 'ANONYMIZE' },
          { type: 'INTERNATIONAL_BANK_ACCOUNT_NUMBER', action: 'ANONYMIZE' },
        ],
        regexesConfig: [
          {
            name: 'private-key',
            description: 'PEM private key block',
            pattern: '-----BEGIN [A-Z ]*PRIVATE KEY-----',
            action: 'BLOCK',
          },
          {
            name: 'gitlab-token',
            description: 'GitLab personal, project or group access token',
            pattern: 'glpat-[0-9A-Za-z_-]{20,}',
            action: 'ANONYMIZE',
          },
        ],
      },
    };
    this.guardrail = new bedrock.CfnGuardrail(this, 'Guardrail', guardrailProps);

    // A guardrail version never changes. A new hash in the id makes a new version
    // whenever the guardrail settings change, and the policies follow it.
    const hash = createHash('sha256').update(JSON.stringify(guardrailProps)).digest('hex').slice(0, 8);
    this.guardrailVersion = new bedrock.CfnGuardrailVersion(this, `GuardrailVersion${hash}`, {
      guardrailIdentifier: this.guardrail.attrGuardrailId,
      description: `slop2ship guardrail settings ${hash}`,
    });
    this.guardrailVersionArn = `${this.guardrail.attrGuardrailArn}:${this.guardrailVersion.attrVersion}`;

    const models = config.bedrock.modelIdPatterns.flatMap((pattern) => [
      `arn:${stack.partition}:bedrock:*::foundation-model/${pattern}`,
      `arn:${stack.partition}:bedrock:*:${stack.account}:inference-profile/*${pattern}`,
    ]);
    const withGuardrail = { StringEquals: { 'bedrock:GuardrailIdentifier': this.guardrailVersionArn } };

    this.invokePolicy = new iam.ManagedPolicy(this, 'InvokePolicy', {
      managedPolicyName: `${config.name}-bedrock-invoke`,
      description: 'Call the approved models only through the slop2ship guardrail.',
      statements: [
        new iam.PolicyStatement({
          sid: 'InvokeWithGuardrail',
          actions: MODEL_CALLS,
          resources: models,
          conditions: withGuardrail,
        }),
        new iam.PolicyStatement({
          sid: 'UseGuardrail',
          actions: ['bedrock:ApplyGuardrail'],
          resources: [this.guardrail.attrGuardrailArn],
        }),
        new iam.PolicyStatement({
          sid: 'FindModels',
          actions: ['bedrock:ListInferenceProfiles', 'bedrock:GetInferenceProfile'],
          resources: ['*'],
        }),
        new iam.PolicyStatement({
          sid: 'DenyWithoutGuardrail',
          effect: iam.Effect.DENY,
          actions: MODEL_CALLS,
          resources: ['*'],
          conditions: { StringNotEquals: { 'bedrock:GuardrailIdentifier': this.guardrailVersionArn } },
        }),
      ],
    });

    // Keep this document unchanged: a change makes CloudFormation create a new
    // default version, which would also undo a kill switch that is on.
    this.killSwitchPolicy = new iam.ManagedPolicy(this, 'KillSwitchPolicy', {
      managedPolicyName: `${config.name}-kill-switch`,
      description: 'slop2ship kill switch. This version denies nothing. When the kill switch is on, a newer default version denies every model call.',
      statements: [
        new iam.PolicyStatement({
          sid: KILL_SWITCH_OFF_SID,
          effect: iam.Effect.DENY,
          actions: ['bedrock:InvokeModel'],
          resources: [`arn:${stack.partition}:bedrock:${stack.region}:${stack.account}:kill-switch-is-off`],
        }),
      ],
    });

    // Give sts:AssumeRole on this role only to the security team's permission set.
    this.operatorRole = new iam.Role(this, 'OperatorRole', {
      roleName: operatorRoleName(config),
      description: 'The security team turns the slop2ship kill switch on or off and sets up Bedrock logging with this role.',
      assumedBy: new iam.AccountRootPrincipal(),
      maxSessionDuration: Duration.hours(1),
    });
    this.operatorRole.addToPolicy(new iam.PolicyStatement({
      sid: 'OperateKillSwitch',
      actions: ['iam:GetPolicy', 'iam:GetPolicyVersion', 'iam:ListPolicyVersions', 'iam:CreatePolicyVersion',
        'iam:SetDefaultPolicyVersion', 'iam:DeletePolicyVersion'],
      resources: [this.killSwitchPolicy.managedPolicyArn],
    }));
  }
}
