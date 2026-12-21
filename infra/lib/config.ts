/**
 * The haistack stack reads one context value, `haistack`, from cdk.json.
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

export interface HaistackConfig {
  readonly name: string;
  readonly trial: boolean;
  readonly retentionDays: number;
  readonly objectLockMode: 'COMPLIANCE' | 'GOVERNANCE';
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

/** Five years, counting one leap day. */
export const FIVE_YEARS_DAYS = 1827;

type Raw = Record<string, unknown>;

class ConfigError extends Error {
  constructor(message: string) {
    super(`haistack config: ${message}`);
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

export function loadConfig(raw: unknown): HaistackConfig {
  if (raw === undefined) throw new ConfigError('add a "haistack" object to the context in cdk.json');
  const root = obj(raw, 'haistack');

  const name = match(str(root, 'name', 'haistack', 'haistack'), /^[a-z][a-z0-9-]{1,19}$/, 'haistack.name',
    'lowercase letters, digits and dashes (2 to 20 characters)');
  const trial = bool(root, 'trial', 'haistack', false);
  const retentionDays = int(root, 'retentionDays', 'haistack', FIVE_YEARS_DAYS, 1);
  const objectLockMode = str(root, 'objectLockMode', 'haistack', 'COMPLIANCE');
  if (objectLockMode !== 'COMPLIANCE' && objectLockMode !== 'GOVERNANCE') {
    throw new ConfigError('haistack.objectLockMode must be COMPLIANCE or GOVERNANCE');
  }
  if (!trial && retentionDays < FIVE_YEARS_DAYS) {
    throw new ConfigError(`haistack.retentionDays must be at least ${FIVE_YEARS_DAYS} (five years). ` +
      'For a short test, set "trial": true with objectLockMode GOVERNANCE.');
  }
  if (!trial && objectLockMode !== 'COMPLIANCE') {
    throw new ConfigError('haistack.objectLockMode must be COMPLIANCE outside a trial: in GOVERNANCE mode some users can delete audit records');
  }
  if (trial && objectLockMode !== 'GOVERNANCE') {
    throw new ConfigError('a trial must use objectLockMode GOVERNANCE, so that the test data can be removed afterwards');
  }
  const deleteAfterDays = int(root, 'deleteAfterDays', 'haistack', 0, 0);
  if (deleteAfterDays !== 0 && deleteAfterDays < retentionDays) {
    throw new ConfigError('haistack.deleteAfterDays must be 0 (keep) or at least retentionDays');
  }
  const alertEmails = strList(root, 'alertEmails', 'haistack', /^[^@\s]+@[^@\s]+\.[^@\s]+$/, 'an email address');

  const trailRaw = obj(root.trail, 'haistack.trail');
  const trail = {
    create: bool(trailRaw, 'create', 'haistack.trail', true),
    logGroupName: optStr(trailRaw, 'logGroupName', 'haistack.trail'),
  };

  const gl = obj(root.gitlab, 'haistack.gitlab');
  const url = str(gl, 'url', 'haistack.gitlab');
  let parsed: URL;
  try {
    parsed = new URL(url);
  } catch {
    throw new ConfigError(`haistack.gitlab.url is not a URL: ${JSON.stringify(url)}`);
  }
  if (parsed.protocol !== 'https:' || parsed.search || parsed.hash || parsed.username) {
    throw new ConfigError('haistack.gitlab.url must be a plain https URL, for example https://gitlab.example.com');
  }
  const issuer = (parsed.host + parsed.pathname).replace(/\/+$/, '');
  const existingProviderArn = optStr(gl, 'existingProviderArn', 'haistack.gitlab');
  if (existingProviderArn !== undefined) {
    match(existingProviderArn, /^arn:aws[a-z-]*:iam::\d{12}:oidc-provider\/.+$/, 'haistack.gitlab.existingProviderArn', 'an IAM OIDC provider ARN');
  }
  const auditProject = optStr(gl, 'auditProject', 'haistack.gitlab');
  if (auditProject !== undefined) match(auditProject, PROJECT_PATH, 'haistack.gitlab.auditProject', 'a GitLab project path');
  const auditBranch = match(str(gl, 'auditBranch', 'haistack.gitlab', 'main'), BRANCH, 'haistack.gitlab.auditBranch', 'a branch name without wildcards');
  const exportGroups = strList(gl, 'exportGroups', 'haistack.gitlab', GROUP_PATH, 'a GitLab group path');
  if (exportGroups.length > 0 && auditProject === undefined) {
    throw new ConfigError('haistack.gitlab.exportGroups needs haistack.gitlab.auditProject, the project that runs the export');
  }

  const appsRaw = gl.apps ?? [];
  if (!Array.isArray(appsRaw)) throw new ConfigError('haistack.gitlab.apps must be a list');
  const seen = new Set<string>();
  const apps = appsRaw.map((item, i): AppProject => {
    const where = `haistack.gitlab.apps[${i}]`;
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

  const br = obj(root.bedrock, 'haistack.bedrock');
  const bedrock = {
    modelIdPatterns: strList(br, 'modelIdPatterns', 'haistack.bedrock', /^[a-z0-9][a-z0-9.:*-]*$/, 'a Bedrock model id pattern',
      ['anthropic.*']),
    autoKillSwitch: bool(br, 'autoKillSwitch', 'haistack.bedrock', true),
    interventionThreshold: int(br, 'interventionThreshold', 'haistack.bedrock', 10, 1),
  };
  if (bedrock.modelIdPatterns.length === 0) throw new ConfigError('haistack.bedrock.modelIdPatterns must list at least one model');

  const guardRaw = obj(root.guard, 'haistack.guard');
  const guard = { denyThreshold: int(guardRaw, 'denyThreshold', 'haistack.guard', 25, 1) };

  return {
    name, trial, retentionDays, objectLockMode, deleteAfterDays, alertEmails, trail,
    gitlab: {
      url, issuer, audience: str(gl, 'audience', 'haistack.gitlab', 'sts.amazonaws.com'),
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
