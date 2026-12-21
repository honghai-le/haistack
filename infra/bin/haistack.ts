#!/usr/bin/env node
import { App } from 'aws-cdk-lib';
import { loadConfig } from '../lib/config';
import { HaistackStack } from '../lib/haistack-stack';

const app = new App();
const config = loadConfig(app.node.tryGetContext('haistack'));

new HaistackStack(app, 'Haistack', {
  config,
  env: { account: process.env.CDK_DEFAULT_ACCOUNT, region: process.env.CDK_DEFAULT_REGION },
  description: 'haistack: audit storage (5 years), Bedrock guardrail and kill switch, alerts, GitLab OIDC roles',
});
