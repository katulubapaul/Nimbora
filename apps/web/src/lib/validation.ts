import { z } from "zod";

import { environmentKinds, permissions, roles } from "./api/schemas";

// Client-side checks mirror the API's rules for fast feedback. The API remains the authority.

export const slug = z
  .string()
  .trim()
  .toLowerCase()
  .regex(/^[a-z0-9]([a-z0-9-]{0,38}[a-z0-9])?$/, {
    message: "Use 1–40 lowercase letters, numbers, or hyphens (not at the start or end).",
  });

export const name = z.string().trim().min(1, "Enter a name.").max(100);

export const orgCreate = z.object({ name, slug });
export const orgUpdate = z.object({ name });

export const projectCreate = z.object({
  name,
  slug,
  description: z.string().trim().max(500).optional(),
});

export const environmentCreate = z.object({
  name: slug,
  kind: z.enum(environmentKinds),
  protected: z.boolean(),
});

export const invitationCreate = z.object({
  email: z.email("Enter a valid email address.").max(320),
  role: z.enum(roles),
});

export const roleChange = z.object({ role: z.enum(roles) });

export const tokenCreate = z.object({
  name,
  scopes: z.array(z.enum(permissions)).min(1, "Choose at least one permission."),
  expires_in_days: z.coerce.number().int().min(1).max(365),
});

export const profileUpdate = z.object({
  display_name: z.string().trim().min(1, "Enter your name.").max(100),
  ui_mode: z.enum(["simple", "advanced"]),
});

export const passwordChange = z.object({
  current_password: z.string().min(1, "Enter your current password.").max(256),
  new_password: z.string().min(12, "Use at least 12 characters.").max(128),
});

const relPath = z
  .string()
  .trim()
  .max(255)
  // "" and "." mean the root; otherwise relative segments, never "." or ".." inside a path.
  .refine((v) => v === "" || v === "." || v.split("/").every((s) => /^[A-Za-z0-9._-]+$/.test(s) && s !== "." && s !== ".."), {
    message: "Use a relative path such as apps/web.",
  });

export const githubSource = z.object({
  repo: z.string().regex(/^[0-9a-f-]{36}:\d+$/, "Choose a repository."),
  branch: z
    .string()
    .trim()
    .max(255)
    .refine((v) => v === "" || (/^[A-Za-z0-9._/-]+$/.test(v) && !v.includes("..") && !v.startsWith("/")), {
      message: "Enter a valid branch name.",
    }),
  root_directory: relPath,
});

const optionalText = (max: number) =>
  z
    .string()
    .trim()
    .max(max)
    .refine((v) => !/[\u0000-\u001f\u007f]/.test(v), { message: "Remove control characters." })
    .transform((v) => (v === "" ? null : v));

export const specConfirm = z.object({
  runtime: z.enum(["docker", "node", "python", "go", "static"], { message: "Choose a runtime." }),
  framework: optionalText(50),
  runtime_version: optionalText(50),
  package_manager: optionalText(50),
  install_command: optionalText(500),
  build_command: optionalText(500),
  start_command: optionalText(500),
  output_directory: relPath.transform((v) => (v === "" ? null : v)),
  dockerfile: relPath.transform((v) => (v === "" ? null : v)),
  port: z
    .string()
    .trim()
    .transform((v, ctx) => {
      if (v === "") return null;
      const n = Number(v);
      if (!Number.isInteger(n) || n < 1 || n > 65535) {
        ctx.addIssue({ code: "custom", message: "Use a port between 1 and 65535." });
        return z.NEVER;
      }
      return n;
    }),
  services: z.array(z.enum(["postgres", "redis", "mysql", "mongodb"])),
  env_vars: z
    .string()
    .transform((v) => v.split(/[\s,]+/).filter(Boolean))
    .pipe(z.array(z.string().regex(/^[A-Z_][A-Z0-9_]{0,127}$/, "Use UPPER_SNAKE_CASE names.")).max(200)),
});

// Deploying picks a succeeded build from a select; the value still comes back from the browser.
export const deployBuild = z.object({ build_id: z.uuid("Choose a build to deploy.") });

// AWS regions such as us-east-1, eu-west-2, us-gov-west-1.
export const awsRegion = z
  .string()
  .trim()
  .regex(/^[a-z]{2}(-gov)?-[a-z]+-[0-9]$/, "Use an AWS region code such as us-east-1.");

export const connectionCreate = z.object({ name, default_region: awsRegion });

// Mirrors the API's check: arn:aws:iam::<12-digit account>:role/<optional path/>name.
export const roleArn = z.object({
  role_arn: z
    .string()
    .trim()
    .regex(
      /^arn:aws:iam::[0-9]{12}:role\/(?:[A-Za-z0-9+=,.@_-]+\/)*[A-Za-z0-9+=,.@_-]{1,64}$/,
      "Paste the role ARN, e.g. arn:aws:iam::123456789012:role/NimboraAccess-abc.",
    ),
});

// Private IPv4 network, /16 to /20 (the API checks the same rules precisely).
export const networkPlan = z.object({
  region: awsRegion,
  cidr_block: z
    .string()
    .trim()
    .regex(
      /^(10|172|192)\.[0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,3}\/(1[6-9]|20)$/,
      "Use a private network from /16 to /20, e.g. 10.40.0.0/16.",
    ),
});

// Mirrors nimbora.core.env_names: names Nimbora or the platform set cannot be overridden.
const RESERVED_PREFIXES = ["NIMBORA_", "AWS_", "ECS_"];
export const MAX_VARIABLE_BYTES = 32 * 1024;

export const variableSet = z.object({
  name: z
    .string()
    .trim()
    .regex(/^[A-Z_][A-Z0-9_]{0,127}$/, "Use UPPER_SNAKE_CASE: letters, digits, and underscores.")
    .refine((n) => n !== "PORT" && !RESERVED_PREFIXES.some((p) => n.startsWith(p)), {
      message: "Nimbora or the platform sets this name; choose another.",
    }),
  value: z
    .string()
    .refine((v) => new TextEncoder().encode(v).length <= MAX_VARIABLE_BYTES, "Values can be at most 32 KiB.")
    .refine((v) => !v.includes("\u0000"), "Values cannot contain NUL characters."),
  secret: z.boolean(),
});

// Quick checks for custom domains; the API applies the full rules (reserved names, apps domain).
export const domainAdd = z.object({
  hostname: z
    .string()
    .trim()
    .toLowerCase()
    .transform((h) => h.replace(/\.$/, ""))
    .refine((h) => !h.includes("://") && !h.includes("/"), "Enter only the host name, such as www.example.com.")
    .refine((h) => !h.startsWith("*"), "Wildcard domains are not supported. Add each name you need.")
    .refine(
      (h) => h.length <= 253 && /^([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$/.test(h),
      "Use letters, digits, and hyphens, with at least one dot (for example app.example.com).",
    ),
});

// Alert rules and channels (Phase 5d). The API checks again (members, reachable metrics).
const label = z.string().trim().min(1, "Enter a name.").max(100);
export const ruleCreate = z.object({
  name: label,
  metric: z.enum(["down", "cpu", "memory", "errors_5xx", "latency", "cost", "vulnerabilities"]),
  threshold: z.coerce.number().min(0, "Use 0 or more.").max(1e9),
  duration_minutes: z.coerce.number().int().min(1, "At least 1 minute.").max(60, "At most 60 minutes."),
  channel_ids: z.array(z.string().regex(/^[0-9a-f-]{36}$/)).max(10),
});
export const emailChannelCreate = z.object({
  name: label,
  recipients: z.array(z.string().regex(/^[0-9a-f-]{36}$/)).min(1, "Choose at least one member.").max(20),
});
export const webhookChannelCreate = z.object({
  name: label,
  url: z
    .string()
    .trim()
    .max(2000)
    // https only, unless the operator allows private receivers: the API decides.
    .refine((u) => /^https?:\/\/[^\s/]+/.test(u), "Use an https:// URL."),
});

export const assistantQuestion = z.object({
  question: z.string().trim().min(1, "Ask a question.").max(2000, "Questions can be at most 2000 characters."),
});

export const appSizes = [
  { value: "small", label: "Small: 0.25 vCPU, 512 MiB" },
  { value: "medium", label: "Medium: 0.5 vCPU, 1 GiB" },
  { value: "large", label: "Large: 1 vCPU, 2 GiB" },
  { value: "xlarge", label: "Extra large: 2 vCPU, 4 GiB" },
] as const;
export const appSizeSet = z.object({
  app_size: z.enum(["small", "medium", "large", "xlarge"]),
  app_tasks: z.coerce.number().int().min(1, "At least 1 task.").max(4, "At most 4 tasks."),
});
export const autoApproveKinds = [
  { value: "create_alert_rule", label: "Add alert rules" },
  { value: "set_variable", label: "Set plain variables" },
  { value: "delete_variable", label: "Delete variables" },
  { value: "rollback", label: "Roll back to an earlier release" },
] as const;
export const autoApproveSet = z.object({
  kinds: z.array(z.enum(["create_alert_rule", "set_variable", "delete_variable", "rollback"])).max(4),
});

export const aiEndpointSet = z.object({
  base_url: z.string().trim().min(1, "Enter the endpoint URL.").max(500).url("Enter a full URL, for example https://llm.example.com/v1."),
  model: z.string().trim().min(1, "Enter the model name.").max(200),
  api_key: z.string().max(1000),
});
