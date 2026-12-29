"use server";

import { redirect } from "next/navigation";
import { z } from "zod";

import { noContent } from "@/lib/api/client";
import { githubStartSchema, sessionSchema } from "@/lib/api/schemas";
import { serverApi, sessionApi } from "@/lib/api/server";
import { formFields, fromApiError, fromZodError, safeNext, type FormState } from "@/lib/forms";
import { setFlowCookie } from "@/lib/github-flow-cookie";
import { clearSessionToken, setSessionToken } from "@/lib/session";

const email = z.email("Enter a valid email address.").max(320);

const loginInput = z.object({
  email,
  password: z.string().min(1, "Enter your password.").max(256),
  next: z.string().optional(),
});

const signupInput = z.object({
  email,
  display_name: z.string().trim().min(1, "Enter your name.").max(100),
  password: z.string().min(12, "Use at least 12 characters.").max(128),
  invitation_token: z.string().max(100).optional(),
});

export async function login(_prev: FormState, formData: FormData): Promise<FormState> {
  const input = loginInput.safeParse(formFields(formData));
  if (!input.success) return fromZodError(input.error);
  const api = await serverApi();
  const result = await api.post("/api/v1/auth/login", sessionSchema, {
    email: input.data.email,
    password: input.data.password,
  });
  if (!result.ok) return fromApiError(result.error);
  await setSessionToken(result.data.token, result.data.expires_at);
  redirect(safeNext(input.data.next));
}

export async function signup(_prev: FormState, formData: FormData): Promise<FormState> {
  const fields = formFields(formData);
  const input = signupInput.safeParse({
    ...fields,
    invitation_token: fields.invitation_token || undefined,
  });
  if (!input.success) return fromZodError(input.error);
  const api = await serverApi();
  const result = await api.post("/api/v1/auth/signup", sessionSchema, input.data);
  if (!result.ok) return fromApiError(result.error);
  await setSessionToken(result.data.token, result.data.expires_at);
  redirect("/orgs");
}

export async function logout(): Promise<void> {
  const api = await sessionApi();
  // Revoke server-side first; clear the cookie even if the API is unreachable.
  await api.post("/api/v1/auth/logout", noContent);
  await clearSessionToken();
  redirect("/login");
}

const githubStartInput = z.object({
  next: z.string().max(500).optional(),
  invitation_token: z.string().max(100).optional(),
});

/** Starts "Continue with GitHub". A POST (server action), so other sites cannot start it. */
export async function startGitHubSignIn(_prev: FormState, formData: FormData): Promise<FormState> {
  const fields = formFields(formData);
  const input = githubStartInput.safeParse({
    next: fields.next || undefined,
    invitation_token: fields.invitation_token || undefined,
  });
  if (!input.success) return fromZodError(input.error);
  const api = await serverApi();
  const result = await api.post("/api/v1/auth/github/start", githubStartSchema, {
    invitation_token: input.data.invitation_token,
  });
  if (!result.ok) return fromApiError(result.error);
  await setFlowCookie({ p: "signin", s: result.data.state, n: safeNext(input.data.next) });
  redirect(result.data.authorize_url);
}
