import { z } from "zod";

// Mirrors apps/api/src/nimbora/modules/system/schemas.py. Keep in sync.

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
});

export type Readiness = z.infer<typeof readinessSchema>;
export type SystemInfo = z.infer<typeof systemInfoSchema>;
export type Problem = z.infer<typeof problemSchema>;
