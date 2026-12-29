"use server";

import { redirect } from "next/navigation";

import { orgSchema } from "@/lib/api/schemas";
import { sessionApi } from "@/lib/api/server";
import { formFields, fromApiError, fromZodError, type FormState } from "@/lib/forms";
import { orgCreate } from "@/lib/validation";

export async function createOrg(_prev: FormState, formData: FormData): Promise<FormState> {
  const input = orgCreate.safeParse(formFields(formData));
  if (!input.success) return fromZodError(input.error);
  const api = await sessionApi();
  const result = await api.post("/api/v1/orgs", orgSchema, input.data);
  if (!result.ok) return fromApiError(result.error);
  redirect(`/orgs/${result.data.slug}`);
}
