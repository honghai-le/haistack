#!/usr/bin/env node
import { App } from 'aws-cdk-lib';
import { loadConfig } from '../lib/config';
import { Slop2ShipStack } from '../lib/slop2ship-stack';

const app = new App();
const config = loadConfig(app.node.tryGetContext('slop2ship'));

new Slop2ShipStack(app, 'Slop2Ship', {
  config,
  env: { account: process.env.CDK_DEFAULT_ACCOUNT, region: process.env.CDK_DEFAULT_REGION },
  description: 'slop2ship: locked audit storage, Bedrock guardrail and kill switch, alerts, GitLab OIDC roles',
});
