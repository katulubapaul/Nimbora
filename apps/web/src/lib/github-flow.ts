import { z } from "zod";

import type { ApiError } from "./api/client";
import { safeNext } from "./forms";

/**
 * "Sign in with GitHub" binds the OAuth `state` to the browser that started the flow: the state
 * is kept in a short-lived HttpOnly cookie and must match the state GitHub sends back. Without
 * this, an attacker could send someone a callback link carrying the attacker's own code and sign
 * them into the attacker's account (login CSRF).
 */
const flowSchema = z.object({
  p: z.enum(["signin", "link"]),
  s: z.string().regex(/^[A-Za-z0-9_-]{20,100}$/),
  n: z.string().max(500).optional(),
});
export type GitHubFlow = z.infer<typeof flowSchema>;

export const FLOW_MAX_AGE_SECONDS = 600; // matches the API's state lifetime

export function encodeFlow(flow: GitHubFlow): string {
  return Buffer.from(JSON.stringify(flow)).toString("base64url");
}

export function decodeFlow(value: string | undefined): GitHubFlow | null {
  if (!value || value.length > 1000) return null;
  try {
    const parsed = flowSchema.safeParse(JSON.parse(Buffer.from(value, "base64url").toString()));
    return parsed.success ? parsed.data : null;
  } catch {
    return null;
  }
}

/** True only if the browser's cookie and GitHub's callback carry the same state. */
export function stateMatches(flow: GitHubFlow | null, state: string | null): flow is GitHubFlow {
  return flow !== null && typeof state === "string" && state.length > 0 && flow.s === state;
}

export function nextAfterSignIn(flow: GitHubFlow, created: boolean): string {
  return created ? "/orgs" : safeNext(flow.n);
}

export const outcomes = {
  state: "That sign-in attempt expired or was started in another browser. Try again.",
  denied: "GitHub sign-in was canceled.",
  "email-exists":
    "A Nimbora account already uses your GitHub email. Sign in with your password, then link GitHub in Settings.",
  "no-email": "Your GitHub account has no verified primary email. Verify it on GitHub, then try again.",
  closed: "Sign-up is closed on this instance. Ask an administrator for an invitation.",
  invitation: "That invitation is not valid for your GitHub email address.",
  disabled: "This account is disabled.",
  conflict: "That GitHub account is already linked to a Nimbora account, or yours already has one.",
  linked: "GitHub is linked. You can now sign in with it.",
  unlinked: "GitHub is unlinked. Sign in with your email and password.",
  unavailable: "Sign-in with GitHub is not available right now.",
  failed: "GitHub sign-in did not work. Try again.",
} as const;
export type Outcome = keyof typeof outcomes;

const byProblem: Record<string, Outcome> = {
  "github-state-invalid": "state",
  "github-email-exists": "email-exists",
  "github-no-verified-email": "no-email",
  "signup-closed": "closed",
  "invalid-invitation": "invitation",
  "account-disabled": "disabled",
  "identity-conflict": "conflict",
  "service-unavailable": "unavailable",
};

export function outcomeFor(error: ApiError): Outcome {
  const code = error.problem?.type.replace(/^urn:nimbora:problem:/, "") ?? "";
  return byProblem[code] ?? "failed";
}

export function outcomeMessage(value: unknown): string | null {
  return typeof value === "string" && value in outcomes ? outcomes[value as Outcome] : null;
}
