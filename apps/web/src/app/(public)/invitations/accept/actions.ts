"use server";

import { redirect } from "next/navigation";

import { orgSchema } from "@/lib/api/schemas";
import { sessionApi } from "@/lib/api/server";
import { fromApiError, type FormState } from "@/lib/forms";

export async function acceptInvitation(
  token: string,
  _p: FormState,
  _fd: FormData,
): Promise<FormState> {
  const api = await sessionApi();
  const result = await api.post("/api/v1/invitations/accept", orgSchema, { token });
  if (!result.ok) {
    if (result.error.status === 401) redirect("/auth/expired");
    return fromApiError(result.error);
  }
  redirect(`/orgs/${result.data.slug}`);
}
