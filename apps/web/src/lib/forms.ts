import type { z } from "zod";

import { fieldErrors, type ApiError } from "./api/client";

/** Result of a server action, rendered by <ActionForm>. */
export interface FormState {
  status: "idle" | "error" | "success";
  message?: string;
  fieldErrors?: Record<string, string>;
  /** Submitted values to restore after an error (never passwords). */
  values?: Record<string, string>;
  /** A one-time secret (API token, invitation link) to show once and never again. */
  secret?: { label: string; value: string; kind: "token" | "path" };
}

export const idle: FormState = { status: "idle" };

export function success(message: string, secret?: FormState["secret"]): FormState {
  return { status: "success", message, secret };
}

export function fromApiError(error: ApiError): FormState {
  const fields = fieldErrors(error);
  return {
    status: "error",
    message:
      error.kind === "http"
        ? error.message
        : "Nimbora could not complete the request. Try again in a moment.",
    fieldErrors: Object.keys(fields).length ? fields : undefined,
  };
}

export function fromZodError(error: z.ZodError): FormState {
  const fields: Record<string, string> = {};
  for (const issue of error.issues) {
    const key = String(issue.path[0] ?? "");
    if (key && !(key in fields)) fields[key] = issue.message;
  }
  return { status: "error", message: "Check the highlighted fields.", fieldErrors: fields };
}

/** Plain object of string fields from FormData (files and repeated keys ignored). */
export function formFields(formData: FormData): Record<string, string> {
  const out: Record<string, string> = {};
  for (const [key, value] of formData.entries()) {
    if (typeof value === "string" && !(key in out)) out[key] = value;
  }
  return out;
}

/**
 * Only allow same-site relative redirects after sign-in. Rejects absolute URLs,
 * protocol-relative URLs (`//evil.com`) and backslash tricks (`/\evil.com`).
 */
export function safeNext(next: string | null | undefined, fallback = "/orgs"): string {
  if (!next || !next.startsWith("/") || next.startsWith("//") || next.includes("\\")) {
    return fallback;
  }
  return next;
}

/** Non-secret string fields from a submission, used to refill a form after an error.
 * Variable values and anything named *secret* (webhook URLs) are never kept. */
export function retainedValues(formData: FormData): Record<string, string> {
  const out: Record<string, string> = {};
  for (const [key, value] of formData.entries()) {
    if (typeof value !== "string" || key.startsWith("$") || /password|token|value|secret/i.test(key)) continue;
    if (!(key in out)) out[key] = value;
  }
  return out;
}
