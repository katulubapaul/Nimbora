import "server-only";

import { headers } from "next/headers";
import { notFound, redirect } from "next/navigation";
import { cache } from "react";

import { getSessionToken } from "@/lib/session";

import { ApiClient, seg, type ApiResult } from "./client";
import { orgSchema, userSchema, type Org, type User } from "./schemas";

function apiBaseUrl(): string {
  // Server-only; never exposed to the browser (no NEXT_PUBLIC_ prefix).
  return process.env.NIMBORA_API_URL ?? "http://localhost:8000";
}

async function forwardedHeaders(): Promise<Record<string, string>> {
  const incoming = await headers();
  const forwarded: Record<string, string> = {};
  const userAgent = incoming.get("user-agent");
  const forwardedFor = incoming.get("x-forwarded-for");
  if (userAgent) forwarded["user-agent"] = userAgent.slice(0, 512);
  if (forwardedFor) forwarded["x-forwarded-for"] = forwardedFor;
  return forwarded;
}

/** Unauthenticated client (status page, sign-in, sign-up). */
export async function serverApi(): Promise<ApiClient> {
  return new ApiClient({ baseUrl: apiBaseUrl(), forwardHeaders: await forwardedHeaders() });
}

/** Client carrying the signed-in user's session token, if any. */
export async function sessionApi(): Promise<ApiClient> {
  return new ApiClient({
    baseUrl: apiBaseUrl(),
    token: await getSessionToken(),
    forwardHeaders: await forwardedHeaders(),
  });
}

/**
 * Load the current user or send the browser to sign-in. A stale cookie is cleared by the
 * /auth/expired route handler (server components cannot modify cookies).
 */
export const requireUser = cache(async (): Promise<{ api: ApiClient; me: User }> => {
  if (!(await getSessionToken())) redirect("/login");
  const api = await sessionApi();
  const me = await api.get("/api/v1/me", userSchema);
  if (!me.ok) {
    if (me.error.status === 401) redirect("/auth/expired");
    throw new Error(`Could not load your account: ${me.error.message}`);
  }
  return { api, me: me.data };
});

/** Load an organization the user belongs to (or render 404), deduplicated per request. */
export const requireOrg = cache(async (slug: string): Promise<Org> => {
  const { api } = await requireUser();
  return unwrap(await api.get(`/api/v1/orgs/${seg(slug)}`, orgSchema));
});

/**
 * Return data; render the not-found page for 404 and 403 (the page says "does not exist, or you
 * do not have access"); surface anything else to the error boundary.
 */
export function unwrap<T>(result: ApiResult<T>): T {
  if (result.ok) return result.data;
  if (result.error.status === 404 || result.error.status === 403) notFound();
  if (result.error.status === 401) redirect("/auth/expired");
  throw new Error(result.error.message);
}
