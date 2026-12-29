"use server";

import { revalidatePath } from "next/cache";
import { redirect } from "next/navigation";

import { noContent } from "@/lib/api/client";
import { githubStartSchema, userSchema } from "@/lib/api/schemas";
import { sessionApi } from "@/lib/api/server";
import { formFields, fromApiError, fromZodError, success, type FormState } from "@/lib/forms";
import { setFlowCookie } from "@/lib/github-flow-cookie";
import { passwordChange, profileUpdate } from "@/lib/validation";

export async function updateProfile(_p: FormState, fd: FormData): Promise<FormState> {
  const input = profileUpdate.safeParse(formFields(fd));
  if (!input.success) return fromZodError(input.error);
  const result = await (await sessionApi()).patch("/api/v1/me", userSchema, input.data);
  if (!result.ok) return fromApiError(result.error);
  revalidatePath("/", "layout");
  return success("Saved.");
}

export async function changePassword(_p: FormState, fd: FormData): Promise<FormState> {
  const input = passwordChange.safeParse(formFields(fd));
  if (!input.success) return fromZodError(input.error);
  const result = await (await sessionApi()).post("/api/v1/me/password", noContent, input.data);
  if (!result.ok) return fromApiError(result.error);
  return success("Password changed. Other sessions were signed out.");
}

export async function linkGitHub(_p: FormState, _fd: FormData): Promise<FormState> {
  const result = await (await sessionApi()).post("/api/v1/me/identities/github/start", githubStartSchema);
  if (!result.ok) return fromApiError(result.error);
  await setFlowCookie({ p: "link", s: result.data.state });
  redirect(result.data.authorize_url);
}

export async function unlinkGitHub(_p: FormState, _fd: FormData): Promise<FormState> {
  const result = await (await sessionApi()).delete("/api/v1/me/identities/github");
  if (!result.ok) return fromApiError(result.error);
  // The unlink form disappears once GitHub is unlinked, so confirm on the page instead.
  redirect("/settings?github=unlinked");
}
