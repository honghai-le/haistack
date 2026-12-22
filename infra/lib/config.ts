/**
 * The slop2ship stack reads one context value, `slop2ship`, from cdk.json.
 * loadConfig checks it and fails the synth with a clear message instead of
 * deploying something weaker than intended.
 */

export interface AppProject {
  /** Short name used in role names: <prefix>-<name>-plan and <prefix>-<name>-deploy. */
  readonly name: string;
  /** GitLab project path, for example my-group/my-service. */
  readonly project: string;
  /** The only branch that may deploy. */
  readonly branch: string;
  /** CloudFormation stack names the plan role may read, for example "MyService*". */
  readonly stackPattern: string;
  /** CDK bootstrap qualifier. */
  readonly cdkQualifier: string;
}

export interface Slop2ShipConfig {
  readonly name: string;
  /** A test account: people with the right permission can still delete records. */
  readonly trial: boolean;
  /** Nobody can delete a record before this many days. The user of slop2ship chooses it. */
  readonly retentionDays: number;
  readonly deleteAfterDays: number;
  readonly alertEmails: string[];
  readonly trail: { readonly create: boolean; readonly logGroupName?: string };
  readonly gitlab: {
    readonly url: string;
    /** Issuer without https://, used in IAM condition keys. */
    readonly issuer: string;
    readonly audience: string;
    readonly existingProviderArn?: string;
    readonly auditProject?: string;
    readonly auditBranch: string;
    readonly exportGroups: string[];
    readonly apps: AppProject[];
  };
  readonly bedrock: {
    readonly modelIdPatterns: string[];
    readonly autoKillSwitch: boolean;
    readonly interventionThreshold: number;
  };
  readonly guard: { readonly denyThreshold: number };
}

type Raw = Record<string, unknown>;

class ConfigError extends Error {
  constructor(message: string) {
    super(`slop2ship config: ${message}`);
  }
}

function obj(value: unknown, where: string): Raw {
  if (value === undefined) return {};
  if (typeof value !== 'object' || value === null || Array.isArray(value)) {
    throw new ConfigError(`${where} must be an object`);
  }
  return value as Raw;
}

function str(o: Raw, key: string, where: string, fallback?: string): string {
  const value = o[key] ?? fallback;
  if (typeof value !== 'string' || value.length === 0) {
    throw new ConfigError(`${where}.${key} must be a non-empty string`);
  }
  return value;
}

function optStr(o: Raw, key: string, where: string): string | undefined {
  const value = o[key];
  if (value === undefined || value === '') return undefined;
  if (typeof value !== 'string') throw new ConfigError(`${where}.${key} must be a string`);
  return value;
}

function bool(o: Raw, key: string, where: string, fallback: boolean): boolean {
  const value = o[key] ?? fallback;
  if (typeof value !== 'boolean') throw new ConfigError(`${where}.${key} must be true or false`);
  return value;
}

function int(o: Raw, key: string, where: string, fallback: number, min: number): number {
  const value = o[key] ?? fallback;
  if (typeof value !== 'number' || !Number.isInteger(value) || value < min) {
    throw new ConfigError(`${where}.${key} must be a whole number of at least ${min}`);
  }
  return value;
}

function strList(o: Raw, key: string, where: string, pattern: RegExp, what: string, fallback: string[] = []): string[] {
  const value = o[key] ?? fallback;
  if (!Array.isArray(value)) throw new ConfigError(`${where}.${key} must be a list`);
  return value.map((item, i) => {
    if (typeof item !== 'string' || !pattern.test(item)) {
      throw new ConfigError(`${where}.${key}[${i}] must be ${what}, got ${JSON.stringify(item)}`);
    }
    return item;
  });
}

function match(value: string, pattern: RegExp, where: string, what: string): string {
  if (!pattern.test(value)) throw new ConfigError(`${where} must be ${what}, got ${JSON.stringify(value)}`);
  return value;
}

const PROJECT_PATH = /^[A-Za-z0-9_.-]+(\/[A-Za-z0-9_.-]+)+$/;
const GROUP_PATH = /^[A-Za-z0-9_.-]+(\/[A-Za-z0-9_.-]+)*$/;
const BRANCH = /^[A-Za-z0-9._/-]+$/;

export function loadConfig(raw: unknown): Slop2ShipConfig {
  if (raw === undefined) throw new ConfigError('add a "slop2ship" object to the context in cdk.json');
  const root = obj(raw, 'slop2ship');

  const name = match(str(root, 'name', 'slop2ship', 'slop2ship'), /^[a-z][a-z0-9-]{1,19}$/, 'slop2ship.name',
    'lowercase letters, digits and dashes (2 to 20 characters)');
  const trial = bool(root, 'trial', 'slop2ship', false);
  if (root.retentionDays === undefined || root.retentionDays === null) {
    throw new ConfigError('choose slop2ship.retentionDays in cdk.json: how many days nobody can delete an audit record. ' +
      'There is no default, because your laws, contracts and budget decide it. Outside a trial it cannot be made shorter for records that exist.');
  }
  const retentionDays = int(root, 'retentionDays', 'slop2ship', 0, 1);
  const deleteAfterDays = int(root, 'deleteAfterDays', 'slop2ship', 0, 0);
  if (deleteAfterDays !== 0 && deleteAfterDays < retentionDays) {
    throw new ConfigError('slop2ship.deleteAfterDays must be 0 (keep) or at least retentionDays');
  }
  const alertEmails = strList(root, 'alertEmails', 'slop2ship', /^[^@\s]+@[^@\s]+\.[^@\s]+$/, 'an email address');

  const trailRaw = obj(root.trail, 'slop2ship.trail');
  const trail = {
    create: bool(trailRaw, 'create', 'slop2ship.trail', true),
    logGroupName: optStr(trailRaw, 'logGroupName', 'slop2ship.trail'),
  };

  const gl = obj(root.gitlab, 'slop2ship.gitlab');
  const url = str(gl, 'url', 'slop2ship.gitlab');
  let parsed: URL;
  try {
    parsed = new URL(url);
  } catch {
    throw new ConfigError(`slop2ship.gitlab.url is not a URL: ${JSON.stringify(url)}`);
  }
  if (parsed.protocol !== 'https:' || parsed.search || parsed.hash || parsed.username) {
    throw new ConfigError('slop2ship.gitlab.url must be a plain https URL, for example https://gitlab.example.com');
  }
  const issuer = (parsed.host + parsed.pathname).replace(/\/+$/, '');
  const existingProviderArn = optStr(gl, 'existingProviderArn', 'slop2ship.gitlab');
  if (existingProviderArn !== undefined) {
    match(existingProviderArn, /^arn:aws[a-z-]*:iam::\d{12}:oidc-provider\/.+$/, 'slop2ship.gitlab.existingProviderArn', 'an IAM OIDC provider ARN');
  }
  const auditProject = optStr(gl, 'auditProject', 'slop2ship.gitlab');
  if (auditProject !== undefined) match(auditProject, PROJECT_PATH, 'slop2ship.gitlab.auditProject', 'a GitLab project path');
  const auditBranch = match(str(gl, 'auditBranch', 'slop2ship.gitlab', 'main'), BRANCH, 'slop2ship.gitlab.auditBranch', 'a branch name without wildcards');
  const exportGroups = strList(gl, 'exportGroups', 'slop2ship.gitlab', GROUP_PATH, 'a GitLab group path');
  if (exportGroups.length > 0 && auditProject === undefined) {
    throw new ConfigError('slop2ship.gitlab.exportGroups needs slop2ship.gitlab.auditProject, the project that runs the export');
  }

  const appsRaw = gl.apps ?? [];
  if (!Array.isArray(appsRaw)) throw new ConfigError('slop2ship.gitlab.apps must be a list');
  const seen = new Set<string>();
  const apps = appsRaw.map((item, i): AppProject => {
    const where = `slop2ship.gitlab.apps[${i}]`;
    const a = obj(item, where);
    const app: AppProject = {
      name: match(str(a, 'name', where), /^[a-z0-9][a-z0-9-]{0,30}$/, `${where}.name`, 'lowercase letters, digits and dashes'),
      project: match(str(a, 'project', where), PROJECT_PATH, `${where}.project`, 'a GitLab project path without wildcards'),
      branch: match(str(a, 'branch', where, 'main'), BRANCH, `${where}.branch`, 'a branch name without wildcards'),
      stackPattern: match(str(a, 'stackPattern', where), /^[A-Za-z][A-Za-z0-9-]*\*?$/, `${where}.stackPattern`,
        'a stack name or a stack name prefix ending in *'),
      cdkQualifier: match(str(a, 'cdkQualifier', where, 'hnb659fds'), /^[a-z0-9]{1,10}$/, `${where}.cdkQualifier`, 'a CDK bootstrap qualifier'),
    };
    if (seen.has(app.name)) throw new ConfigError(`${where}.name ${app.name} is used twice`);
    seen.add(app.name);
    return app;
  });

  const br = obj(root.bedrock, 'slop2ship.bedrock');
  const bedrock = {
    modelIdPatterns: strList(br, 'modelIdPatterns', 'slop2ship.bedrock', /^[a-z0-9][a-z0-9.:*-]*$/, 'a Bedrock model id pattern',
      ['anthropic.*']),
    autoKillSwitch: bool(br, 'autoKillSwitch', 'slop2ship.bedrock', true),
    interventionThreshold: int(br, 'interventionThreshold', 'slop2ship.bedrock', 10, 1),
  };
  if (bedrock.modelIdPatterns.length === 0) throw new ConfigError('slop2ship.bedrock.modelIdPatterns must list at least one model');

  const guardRaw = obj(root.guard, 'slop2ship.guard');
  const guard = { denyThreshold: int(guardRaw, 'denyThreshold', 'slop2ship.guard', 25, 1) };

  return {
    name, trial, retentionDays, deleteAfterDays, alertEmails, trail,
    gitlab: {
      url, issuer, audience: str(gl, 'audience', 'slop2ship.gitlab', 'sts.amazonaws.com'),
      existingProviderArn, auditProject, auditBranch, exportGroups, apps,
    },
    bedrock,
    guard,
  };
}

/** The key part that release_record.py and the decision export use for a GitLab path. */
export function pathKey(path: string): string {
  return path.replace(/\//g, '_');
}
