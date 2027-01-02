import { z } from "zod";

// Mirrors the API's Pydantic models (apps/api/src/nimbora/modules/*/schemas.py). Keep in sync.

export const checkResultSchema = z.object({
  status: z.enum(["ok", "error"]),
  latency_ms: z.number().nonnegative(),
});

export const readinessSchema = z.object({
  status: z.enum(["ok", "degraded"]),
  checks: z.record(z.string(), checkResultSchema),
});

export const systemInfoSchema = z.object({
  name: z.literal("nimbora"),
  version: z.string().min(1),
  api_version: z.literal("v1"),
});

// RFC 9457 problem details returned by the API for every error.
export const problemSchema = z.object({
  type: z.string(),
  title: z.string(),
  status: z.number().int(),
  detail: z.string().optional(),
  instance: z.string().optional(),
  request_id: z.string().optional(),
  errors: z
    .array(
      z.object({
        loc: z.array(z.union([z.string(), z.number()])),
        msg: z.string(),
        type: z.string(),
      }),
    )
    .optional(),
});

export const roles = ["owner", "admin", "developer", "viewer"] as const;
export const roleSchema = z.enum(roles);
export const permissions = [
  "org:read",
  "org:write",
  "member:read",
  "member:write",
  "owner:manage",
  "project:read",
  "project:write",
  "project:delete",
  "environment:read",
  "environment:write",
  "audit:read",
  "deployment:write",
  "deployment:approve",
  "variables:write",
  "logs:read",
  "alerts:write",
  "cloud:read",
  "cloud:write",
  "infra:read",
  "infra:write",
  "infra:approve",
  "integration:read",
  "integration:write",
  "token:write",
  "token:admin",
] as const;
export const permissionSchema = z.enum(permissions);
export const uiModeSchema = z.enum(["simple", "advanced"]);
export const environmentKinds = ["production", "staging", "preview", "development"] as const;

const timestamp = z.string();

export const userSchema = z.object({
  id: z.string(),
  email: z.string(),
  display_name: z.string(),
  ui_mode: uiModeSchema,
  created_at: timestamp,
});

export const sessionSchema = z.object({
  token: z.string().startsWith("nbs_"),
  expires_at: timestamp,
  user: userSchema,
});

export const orgSchema = z.object({
  id: z.string(),
  slug: z.string(),
  name: z.string(),
  role: roleSchema,
  permissions: z.array(permissionSchema),
  ai_enabled: z.boolean().default(false),
  ai_auto_approve: z.array(z.string()).default([]),
  created_at: timestamp,
});

export const memberSchema = z.object({
  user_id: z.string(),
  email: z.string(),
  display_name: z.string(),
  role: roleSchema,
  joined_at: timestamp,
});

export const invitationSchema = z.object({
  id: z.string(),
  email: z.string(),
  role: roleSchema,
  status: z.enum(["pending", "accepted", "revoked", "expired"]),
  invited_by_user_id: z.string().nullable(),
  created_at: timestamp,
  expires_at: timestamp,
});

export const invitationCreatedSchema = z.object({
  token: z.string(),
  invitation: invitationSchema,
});

export const apiTokenSchema = z.object({
  id: z.string(),
  name: z.string(),
  token_prefix: z.string(),
  scopes: z.array(z.string()),
  user_id: z.string(),
  created_at: timestamp,
  expires_at: timestamp,
  last_used_at: timestamp.nullable(),
  revoked_at: timestamp.nullable(),
});

export const apiTokenCreatedSchema = z.object({
  token: z.string(),
  api_token: apiTokenSchema,
});

export const projectSchema = z.object({
  id: z.string(),
  slug: z.string(),
  name: z.string(),
  description: z.string().nullable(),
  created_at: timestamp,
  updated_at: timestamp,
});

export const environmentSchema = z.object({
  id: z.string(),
  project_id: z.string(),
  name: z.string(),
  kind: z.enum(environmentKinds),
  protected: z.boolean(),
  block_critical: z.boolean().default(false),
  app_size: z.enum(["small", "medium", "large", "xlarge"]).default("small"),
  app_tasks: z.number().default(1),
  created_at: timestamp,
  updated_at: timestamp,
});

export const auditEventSchema = z.object({
  id: z.string(),
  created_at: timestamp,
  actor_type: z.string(),
  actor_id: z.string().nullable(),
  on_behalf_of_user_id: z.string().nullable(),
  action: z.string(),
  target_type: z.string().nullable(),
  target_id: z.string().nullable(),
  outcome: z.enum(["success", "denied", "failure"]),
  request_id: z.string().nullable(),
  ip: z.string().nullable(),
  user_agent: z.string().nullable(),
  metadata: z.record(z.string(), z.unknown()),
});

export const githubStatusSchema = z.object({
  enabled: z.boolean(),
  app_slug: z.string().nullable(),
  reason: z.string().nullable(),
});

export const installationSchema = z.object({
  id: z.string(),
  installation_id: z.number(),
  account_login: z.string(),
  account_type: z.string(),
  status: z.enum(["active", "suspended", "deleted"]),
  created_at: timestamp,
});

export const installationLinkedSchema = z.object({ org_slug: z.string(), installation: installationSchema });
export const installStartSchema = z.object({ install_url: z.string().url() });

export const repositorySchema = z.object({
  id: z.number(),
  full_name: z.string(),
  default_branch: z.string(),
  private: z.boolean(),
});

export const snapshotSchema = z.object({
  id: z.string(),
  kind: z.enum(["github", "upload"]),
  ref: z.string().nullable(),
  commit_sha: z.string().nullable(),
  size_bytes: z.number(),
  sha256: z.string(),
  original_filename: z.string().nullable(),
  created_at: timestamp,
});

export const sourceSchema = z.object({
  kind: z.enum(["github", "upload"]),
  installation: z.string().nullable(),
  repository_id: z.number().nullable(),
  repository_full_name: z.string().nullable(),
  branch: z.string().nullable(),
  root_directory: z.string(),
  last_push_sha: z.string().nullable(),
  last_push_at: timestamp.nullable(),
  latest_snapshot: snapshotSchema.nullable(),
  updated_at: timestamp,
});

export const runtimes = ["docker", "node", "python", "go", "static"] as const;
export const services = ["postgres", "redis", "mysql", "mongodb"] as const;

export const specFieldsSchema = z.object({
  runtime: z.enum(runtimes).nullable(),
  framework: z.string().nullable(),
  runtime_version: z.string().nullable(),
  package_manager: z.string().nullable(),
  install_command: z.string().nullable(),
  build_command: z.string().nullable(),
  start_command: z.string().nullable(),
  output_directory: z.string().nullable(),
  port: z.number().nullable(),
  dockerfile: z.string().nullable(),
  services: z.array(z.enum(services)),
  env_vars: z.array(z.string()),
});

export const appSpecSchema = specFieldsSchema.extend({
  root_directory: z.string(),
  confidence: z.enum(["high", "medium", "low"]),
  evidence: z.array(z.object({ file: z.string(), reason: z.string() })),
  warnings: z.array(z.string()),
});

export const detectionSchema = z.object({
  id: z.string(),
  status: z.enum(["pending", "running", "succeeded", "failed"]),
  requested_ref: z.string().nullable(),
  root_directory: z.string(),
  snapshot: snapshotSchema.nullable(),
  detector_version: z.string().nullable(),
  result: appSpecSchema.nullable(),
  error: z.string().nullable(),
  confirmed_spec: specFieldsSchema.nullable(),
  confirmed_at: timestamp.nullable(),
  confirmed_by_user_id: z.string().nullable(),
  created_at: timestamp,
  updated_at: timestamp,
});

export const buildSchema = z.object({
  id: z.string(),
  status: z.enum(["queued", "running", "succeeded", "failed", "canceled"]),
  trigger: z.enum(["manual", "push"]),
  ref: z.string().nullable(),
  commit_sha: z.string().nullable(),
  root_directory: z.string(),
  spec: specFieldsSchema,
  image_ref: z.string(),
  image_digest: z.string().nullable(),
  error: z.string().nullable(),
  log_bytes: z.number(),
  started_at: timestamp.nullable(),
  finished_at: timestamp.nullable(),
  created_at: timestamp,
});

export const buildLogSchema = z.object({
  content: z.string(),
  offset: z.number(),
  next_offset: z.number(),
  complete: z.boolean(),
});

export const buildsStatusSchema = z.object({ enabled: z.boolean(), reason: z.string().nullable() });

export const releaseSchema = z.object({
  id: z.string(),
  version: z.number().int(),
  build_id: z.string().nullable(),
  image_ref: z.string(),
  image_digest: z.string(),
  port: z.number().int(),
  commit_sha: z.string().nullable(),
  created_at: timestamp,
});

export const deploymentStatuses = [
  "pending_approval",
  "queued",
  "running",
  "succeeded",
  "failed",
  "rejected",
  "canceled",
] as const;

export const deploymentSchema = z.object({
  id: z.string(),
  environment_id: z.string(),
  release_id: z.string(),
  release_version: z.number().int(),
  kind: z.enum(["deploy", "rollback"]),
  status: z.enum(deploymentStatuses),
  error: z.string().nullable(),
  requested_by_user_id: z.string().nullable(),
  decided_by_user_id: z.string().nullable(),
  decided_at: timestamp.nullable(),
  started_at: timestamp.nullable(),
  finished_at: timestamp.nullable(),
  created_at: timestamp,
});

export const environmentStatusSchema = z.object({
  environment_id: z.string(),
  url: z.string(),
  live_release: releaseSchema.nullable(),
  last_deployment: deploymentSchema.nullable(),
  deployments_enabled: z.boolean(),
  reason: z.string().nullable().optional(),
  target: z.enum(["local", "aws", "site"]),
  target_region: z.string().nullable(),
  target_stack_id: z.string().nullable(),
});

export const variableSchema = z.object({
  name: z.string(),
  secret: z.boolean(),
  value: z.string().nullable(), // always null for secrets: the API never returns them
  updated_at: timestamp,
});
export const variablesSchema = z.object({
  variables: z.array(variableSchema),
  secrets_enabled: z.boolean(),
  needed: z.array(z.string()),
});

export const providersSchema = z.object({ github: z.boolean() });
export const githubStartSchema = z.object({ authorize_url: z.string().url(), state: z.string() });
export const githubSessionSchema = sessionSchema.extend({ created: z.boolean() });
export const identitySchema = z.object({
  provider: z.literal("github"),
  login: z.string(),
  created_at: timestamp,
  last_login_at: timestamp.nullable(),
});
export const identitiesSchema = z.object({
  has_password: z.boolean(),
  identities: z.array(identitySchema),
});

export const cloudStatusSchema = z.object({
  aws_enabled: z.boolean(),
  reason: z.string().nullable(),
  principal_arn: z.string().nullable(),
});

export const connectionStatuses = ["pending", "verifying", "verified", "failed"] as const;

export const connectionSchema = z.object({
  id: z.string(),
  name: z.string(),
  provider: z.literal("aws"),
  external_id: z.string(),
  default_region: z.string(),
  role_arn: z.string().nullable(),
  account_id: z.string().nullable(),
  status: z.enum(connectionStatuses),
  last_error: z.string().nullable(),
  last_checked_at: timestamp.nullable(),
  verified_at: timestamp.nullable(),
  template_version: z.string().nullable(),
  infra_ready: z.boolean(),
  apps_ready: z.boolean(),
  databases_ready: z.boolean(),
  sites_ready: z.boolean(),
  created_at: timestamp,
  updated_at: timestamp,
});

export const connectionSetupSchema = z.object({
  state_bucket: z.string().nullable(),
  principal_arn: z.string(),
  external_id: z.string(),
  role_name: z.string(),
  stack_name: z.string(),
  template_version: z.string(),
  trust_policy: z.record(z.string(), z.unknown()),
  template: z.record(z.string(), z.unknown()),
  commands: z.array(z.string()),
});

export const stackSchema = z.object({
  id: z.string(),
  name: z.string(),
  connection_id: z.string(),
  kind: z.enum(["network", "service", "postgres", "site"]),
  region: z.string(),
  environment_id: z.string().nullable(),
  listener_port: z.number().nullable(),
  status: z.enum(["empty", "ready", "failed", "destroyed"]),
  spec: z.record(z.string(), z.unknown()),
  outputs: z.record(z.string(), z.unknown()),
  last_applied_at: timestamp.nullable(),
  open_plan_id: z.string().nullable(),
  drift_status: z.enum(["unknown", "in_sync", "drifted", "error"]),
  drift: z.array(z.object({ address: z.string(), actions: z.array(z.string()), attributes: z.array(z.string()) })),
  drift_checked_at: timestamp.nullable(),
  drift_error: z.string().nullable(),
  created_at: timestamp,
});

export const planStatuses = [
  "planning",
  "no_changes",
  "awaiting_approval",
  "applying",
  "applied",
  "failed",
  "rejected",
  "discarded",
  "expired",
] as const;

export const planSchema = z.object({
  id: z.string(),
  stack_id: z.string(),
  stack_name: z.string(),
  operation: z.enum(["apply", "destroy"]),
  status: z.enum(planStatuses),
  spec: z.record(z.string(), z.unknown()),
  summary: z
    .object({
      add: z.number(),
      change: z.number(),
      destroy: z.number(),
      resources: z.array(z.object({ address: z.string(), actions: z.array(z.string()) })),
    })
    .nullable(),
  error: z.string().nullable(),
  requested_by_user_id: z.string().nullable(),
  decided_by_user_id: z.string().nullable(),
  self_approved: z.boolean(),
  can_self_approve: z.boolean(),
  decided_at: timestamp.nullable(),
  expires_at: timestamp,
  started_at: timestamp.nullable(),
  finished_at: timestamp.nullable(),
  created_at: timestamp,
});

export const planLogSchema = z.object({ content: z.string(), complete: z.boolean() });

export function pageSchema<T extends z.ZodType>(item: T) {
  return z.object({ items: z.array(item), next_cursor: z.string().nullable() });
}

export type Readiness = z.infer<typeof readinessSchema>;
export type SystemInfo = z.infer<typeof systemInfoSchema>;
export type Problem = z.infer<typeof problemSchema>;
export type Role = z.infer<typeof roleSchema>;
export type Permission = z.infer<typeof permissionSchema>;
export type User = z.infer<typeof userSchema>;
export type Session = z.infer<typeof sessionSchema>;
export type Org = z.infer<typeof orgSchema>;
export type Member = z.infer<typeof memberSchema>;
export type Invitation = z.infer<typeof invitationSchema>;
export type ApiToken = z.infer<typeof apiTokenSchema>;
export type Project = z.infer<typeof projectSchema>;
export type Environment = z.infer<typeof environmentSchema>;
export type AuditEvent = z.infer<typeof auditEventSchema>;
export type GitHubStatus = z.infer<typeof githubStatusSchema>;
export type Installation = z.infer<typeof installationSchema>;
export type Repository = z.infer<typeof repositorySchema>;
export type Source = z.infer<typeof sourceSchema>;
export type Snapshot = z.infer<typeof snapshotSchema>;
export type AppSpec = z.infer<typeof appSpecSchema>;
export type SpecFields = z.infer<typeof specFieldsSchema>;
export type Detection = z.infer<typeof detectionSchema>;
export type Build = z.infer<typeof buildSchema>;
export type Release = z.infer<typeof releaseSchema>;
export type Deployment = z.infer<typeof deploymentSchema>;
export type Variable = z.infer<typeof variableSchema>;
export type EnvironmentStatus = z.infer<typeof environmentStatusSchema>;
export type Connection = z.infer<typeof connectionSchema>;
export type Stack = z.infer<typeof stackSchema>;
export type Plan = z.infer<typeof planSchema>;
export type Page<T> = { items: T[]; next_cursor: string | null };

// --- custom domains (Phase 5b) ---
export const domainStatuses = ["live", "requesting", "validating", "ready", "failed", "removing"] as const;
export const domainsSchema = z.object({
  target: z.enum(["aws", "site", "local"]),
  supported: z.boolean(),
  reason: z.string().nullable(),
  dns_target: z.string().nullable(),
  domains: z.array(
    z.object({ hostname: z.string(), status: z.enum(domainStatuses), https_url: z.string().nullable() }),
  ),
  records: z.array(
    z.object({
      purpose: z.enum(["validation", "traffic"]),
      hostname: z.string(),
      type: z.string(),
      name: z.string(),
      value: z.string(),
    }),
  ),
  certificate: z.object({ status: z.string(), hostnames: z.array(z.string()), error: z.string().nullable() }).nullable(),
  plan_needed: z.boolean(),
  max_domains: z.number(),
});
export const domainPlanSchema = z.object({ kind: z.enum(["network", "service", "site"]), plan: planSchema });
export type Domains = z.infer<typeof domainsSchema>;

// --- logs and metrics (Phase 5c) ---
export const logRanges = ["15m", "1h", "6h", "24h"] as const;
export const metricWindows = ["1h", "6h", "24h", "7d"] as const;
const source = z.enum(["docker", "cloudwatch", "none"]);
export const logsSchema = z.object({
  source,
  available: z.boolean(),
  reason: z.string().nullable(),
  lines: z.array(z.object({ time: z.string(), stream: z.string(), message: z.string() })),
  truncated: z.boolean(),
});
export const metricsSchema = z.object({
  source,
  available: z.boolean(),
  reason: z.string().nullable(),
  window: z.string(),
  series: z.array(
    z.object({
      name: z.string(),
      label: z.string(),
      unit: z.string(),
      points: z.array(z.tuple([z.string(), z.number()])),
    }),
  ),
  current: z
    .object({
      cpu_percent: z.number().nullable(),
      memory_bytes: z.number().nullable(),
      memory_limit_bytes: z.number().nullable(),
      pids: z.number().nullable(),
    })
    .nullable(),
});
export type Logs = z.infer<typeof logsSchema>;
export type Metrics = z.infer<typeof metricsSchema>;

// --- alerts (Phase 5d) ---
export const alertMetrics = ["down", "cpu", "memory", "errors_5xx", "latency", "cost", "vulnerabilities"] as const;
export const channelSchema = z.object({
  id: z.string(),
  name: z.string(),
  kind: z.enum(["email", "webhook"]),
  enabled: z.boolean(),
  recipients: z.array(z.object({ user_id: z.string(), email: z.string(), display_name: z.string() })),
  webhook_host: z.string().nullable(),
  last_sent_at: timestamp.nullable(),
  last_error: z.string().nullable(),
  created_at: timestamp,
});
export const channelsSchema = z.object({
  channels: z.array(channelSchema),
  email_enabled: z.boolean(),
  webhooks_enabled: z.boolean(),
});
export const channelCreatedSchema = z.object({ channel: channelSchema, signing_secret: z.string().nullable() });
export const ruleSchema = z.object({
  id: z.string(),
  name: z.string(),
  metric: z.enum(alertMetrics),
  threshold: z.number(),
  duration_minutes: z.number(),
  channel_ids: z.array(z.string()),
  enabled: z.boolean(),
  state: z.enum(["ok", "firing"]),
  description: z.string(),
  unit: z.string(),
  last_value: z.number().nullable(),
  last_checked_at: timestamp.nullable(),
  last_error: z.string().nullable(),
});
export const alertsSchema = z.object({
  target: z.enum(["local", "service", "site"]),
  metrics: z.array(z.enum(alertMetrics)),
  rules: z.array(ruleSchema),
  events: z.array(
    z.object({
      id: z.string(),
      rule_id: z.string().nullable(),
      rule_name: z.string(),
      state: z.enum(["firing", "resolved"]),
      value: z.number().nullable(),
      message: z.string(),
      deliveries: z.array(z.object({ channel_id: z.string(), ok: z.boolean(), error: z.string().nullable(), at: timestamp })),
      created_at: timestamp,
    }),
  ),
  checks_enabled: z.boolean(),
});
export const testResultSchema = z.object({ ok: z.boolean(), error: z.string().nullable() });
export type Channel = z.infer<typeof channelSchema>;
export type Alerts = z.infer<typeof alertsSchema>;

// --- image scans (Phase 5e) ---
const severity = z.enum(["critical", "high", "medium", "low", "unknown"]);
export const scanSummarySchema = z.object({
  id: z.string(),
  build_id: z.string(),
  image_digest: z.string(),
  trigger: z.string(),
  status: z.enum(["queued", "running", "succeeded", "failed"]),
  critical: z.number(),
  high: z.number(),
  medium: z.number(),
  low: z.number(),
  unknown: z.number(),
  error: z.string().nullable(),
  created_at: timestamp,
  finished_at: timestamp.nullable(),
});
export const scanSchema = scanSummarySchema.extend({
  findings: z.array(
    z.object({
      id: z.string(),
      package: z.string(),
      installed: z.string(),
      fixed: z.string().nullable(),
      severity,
      title: z.string().nullable(),
      url: z.string().nullable(),
      target: z.string(),
    }),
  ),
  findings_total: z.number(),
  scanner_version: z.string().nullable(),
  db_updated_at: timestamp.nullable(),
});
export const scansSchema = z.object({ enabled: z.boolean(), scans: z.array(scanSummarySchema) });
export type ScanSummary = z.infer<typeof scanSummarySchema>;

// --- costs (Phase 5f) ---
const periodCost = { month_to_date: z.number(), previous_month: z.number() };
export const costsSchema = z.object({
  month: z.string(),
  connections: z.array(
    z.object({
      connection_id: z.string(),
      name: z.string(),
      costs_ready: z.boolean(),
      status: z.enum(["never", "running", "ok", "failed"]),
      refreshed_at: timestamp.nullable(),
      tag_status: z.enum(["active", "inactive", "unknown"]),
      error: z.string().nullable(),
      currency: z.string(),
      ...periodCost,
      environments: z.array(
        z.object({ environment_id: z.string(), project: z.string().nullable(), environment: z.string().nullable(), ...periodCost }),
      ),
      shared: z.array(z.object({ name: z.string(), ...periodCost })),
      unattributed_month_to_date: z.number(),
    }),
  ),
});
export const environmentCostsSchema = z.object({
  available: z.boolean(),
  reason: z.string().nullable(),
  currency: z.string(),
  ...periodCost,
  daily: z.array(z.tuple([z.string(), z.number()])),
  estimated: z.boolean(),
  refreshed_at: timestamp.nullable(),
});

// --- AI assistant (Phase 6a) ---
export const assistantStatusSchema = z.object({
  available: z.boolean(),
  configured: z.boolean(),
  enabled: z.boolean(),
  provider: z.string().nullable(),
  model: z.string().nullable(),
  reason: z.string().nullable(),
  source: z.enum(["instance", "organization"]).default("instance"),
});
export const aiEndpointSchema = z.object({
  allowed: z.boolean(),
  private_networks: z.boolean(),
  configured: z.boolean(),
  host: z.string().nullable(),
  model: z.string().nullable(),
  has_key: z.boolean(),
  updated_at: timestamp.nullable(),
});
export const explanationSchema = z.object({
  id: z.string(),
  target_type: z.enum(["build", "deployment"]),
  target_id: z.string(),
  status: z.enum(["queued", "running", "succeeded", "failed"]),
  content: z.string().nullable(),
  provider: z.string().nullable(),
  model: z.string().nullable(),
  input_chars: z.number(),
  redactions: z.number(),
  error: z.string().nullable(),
  created_at: timestamp,
  finished_at: timestamp.nullable(),
});

// --- environment assistant (Phase 6b) ----------------------------------------------------------

export const toolCallSchema = z.object({
  name: z.string(),
  kind: z.enum(["read", "propose"]).nullable(),
  arguments: z.record(z.string(), z.unknown()),
  ok: z.boolean(),
  summary: z.string(),
  proposal_id: z.string().nullable().optional(),
});
export const turnSchema = z.object({
  id: z.string(),
  question: z.string(),
  status: z.enum(["queued", "running", "succeeded", "failed"]),
  answer: z.string().nullable(),
  tool_calls: z.array(toolCallSchema),
  provider: z.string().nullable(),
  model: z.string().nullable(),
  input_chars: z.number(),
  redactions: z.number(),
  error: z.string().nullable(),
  requested_by_user_id: z.string().nullable(),
  created_at: timestamp,
  finished_at: timestamp.nullable(),
});
export const proposalSchema = z.object({
  id: z.string(),
  conversation_id: z.string(),
  turn_id: z.string(),
  kind: z.enum(["set_variable", "delete_variable", "rollback", "database_size", "create_alert_rule", "app_size"]),
  payload: z.record(z.string(), z.unknown()),
  reason: z.string(),
  status: z.enum(["open", "approved", "rejected", "expired"]),
  permission: z.string(),
  result: z.record(z.string(), z.unknown()),
  error: z.string().nullable(),
  proposed_for_user_id: z.string().nullable(),
  decided_by_user_id: z.string().nullable(),
  decided_at: timestamp.nullable(),
  auto_approved: z.boolean().default(false),
  expires_at: timestamp,
  created_at: timestamp,
});
const conversationSummarySchema = z.object({
  id: z.string(),
  title: z.string(),
  created_by_user_id: z.string().nullable(),
  created_at: timestamp,
  updated_at: timestamp,
});
export const conversationSchema = conversationSummarySchema.extend({
  turns: z.array(turnSchema),
  proposals: z.array(proposalSchema),
});
export const conversationsSchema = z.object({ conversations: z.array(conversationSummarySchema) });
export const proposalsSchema = z.object({ proposals: z.array(proposalSchema) });
export type Turn = z.infer<typeof turnSchema>;
export type Proposal = z.infer<typeof proposalSchema>;
