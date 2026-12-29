import "server-only";

import { cookies } from "next/headers";

/**
 * The session token lives only in an HttpOnly cookie on the web origin. Browser JavaScript can
 * never read it; the Next.js server forwards it to the API as a bearer token.
 *
 * Secure by default outside development. `NIMBORA_COOKIE_SECURE=false` is only for serving over
 * plain HTTP on a non-localhost address (browsers treat http://localhost as secure).
 */
export function cookieIsSecure(): boolean {
  const configured = process.env.NIMBORA_COOKIE_SECURE;
  if (configured !== undefined) return configured === "true";
  return process.env.NODE_ENV === "production";
}

export function sessionCookieName(): string {
  // The __Host- prefix requires Secure, Path=/ and no Domain: the cookie cannot be set or read
  // by subdomains.
  return cookieIsSecure() ? "__Host-nimbora_session" : "nimbora_session";
}

export async function getSessionToken(): Promise<string | undefined> {
  const value = (await cookies()).get(sessionCookieName())?.value;
  return value && /^nbs_[A-Za-z0-9_-]{43}$/.test(value) ? value : undefined;
}

export async function setSessionToken(token: string, expiresAt: string): Promise<void> {
  (await cookies()).set(sessionCookieName(), token, {
    httpOnly: true,
    secure: cookieIsSecure(),
    sameSite: "lax",
    path: "/",
    expires: new Date(expiresAt),
  });
}

export async function clearSessionToken(): Promise<void> {
  (await cookies()).delete(sessionCookieName());
}
