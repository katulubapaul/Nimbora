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
export type Page<T> = { items: T[]; next_cursor: string | null };
