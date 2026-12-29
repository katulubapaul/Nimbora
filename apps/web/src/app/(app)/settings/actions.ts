"use server";

import { revalidatePath } from "next/cache";

import { noContent } from "@/lib/api/client";
import { userSchema } from "@/lib/api/schemas";
import { sessionApi } from "@/lib/api/server";
import { formFields, fromApiError, fromZodError, success, type FormState } from "@/lib/forms";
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
