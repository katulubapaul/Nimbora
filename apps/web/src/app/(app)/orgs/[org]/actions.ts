"use server";

import { revalidatePath } from "next/cache";
import { redirect } from "next/navigation";

import { seg } from "@/lib/api/client";
import {
  apiTokenCreatedSchema,
  environmentSchema,
  invitationCreatedSchema,
  memberSchema,
  orgSchema,
  projectSchema,
} from "@/lib/api/schemas";
import { sessionApi } from "@/lib/api/server";
import { formFields, fromApiError, fromZodError, success, type FormState } from "@/lib/forms";
import {
  environmentCreate,
  invitationCreate,
  orgUpdate,
  projectCreate,
  roleChange,
  tokenCreate,
} from "@/lib/validation";

// Bound arguments (org slug, IDs) come back from the browser and could be altered. That is fine:
// the API authorizes every request against the signed-in user. They are only URL-encoded here.

const orgPath = (org: string) => `/api/v1/orgs/${seg(org)}`;
const refresh = (org: string) => revalidatePath(`/orgs/${org}`, "layout");

export async function updateOrg(org: string, _p: FormState, fd: FormData): Promise<FormState> {
  const input = orgUpdate.safeParse(formFields(fd));
  if (!input.success) return fromZodError(input.error);
  const result = await (await sessionApi()).patch(orgPath(org), orgSchema, input.data);
  if (!result.ok) return fromApiError(result.error);
  refresh(org);
  return success("Saved.");
}

// --- projects ----------------------------------------------------------------------------

export async function createProject(org: string, _p: FormState, fd: FormData): Promise<FormState> {
  const fields = formFields(fd);
  const input = projectCreate.safeParse({ ...fields, description: fields.description || undefined });
  if (!input.success) return fromZodError(input.error);
  const api = await sessionApi();
  const result = await api.post(`${orgPath(org)}/projects`, projectSchema, input.data);
  if (!result.ok) return fromApiError(result.error);
  redirect(`/orgs/${org}/projects/${result.data.slug}`);
}

export async function deleteProject(
  org: string,
  project: string,
  _p: FormState,
  _fd: FormData,
): Promise<FormState> {
  const api = await sessionApi();
  const result = await api.delete(`${orgPath(org)}/projects/${seg(project)}`);
  if (!result.ok) return fromApiError(result.error);
  refresh(org);
  redirect(`/orgs/${org}`);
}

export async function createEnvironment(
  org: string,
  project: string,
  _p: FormState,
  fd: FormData,
): Promise<FormState> {
  const fields = formFields(fd);
  const input = environmentCreate.safeParse({ ...fields, protected: fields.protected === "on" });
  if (!input.success) return fromZodError(input.error);
  const api = await sessionApi();
  const result = await api.post(
    `${orgPath(org)}/projects/${seg(project)}/environments`,
    environmentSchema,
    input.data,
  );
  if (!result.ok) return fromApiError(result.error);
  refresh(org);
  return success(`Environment “${result.data.name}” created.`);
}

export async function setEnvironmentProtection(
  org: string,
  project: string,
  env: string,
  protect: boolean,
  _p: FormState,
  _fd: FormData,
): Promise<FormState> {
  const api = await sessionApi();
  const result = await api.patch(
    `${orgPath(org)}/projects/${seg(project)}/environments/${seg(env)}`,
    environmentSchema,
    { protected: protect },
  );
  if (!result.ok) return fromApiError(result.error);
  refresh(org);
  return success(protect ? "Protected." : "No longer protected.");
}

export async function deleteEnvironment(
  org: string,
  project: string,
  env: string,
  _p: FormState,
  _fd: FormData,
): Promise<FormState> {
  const api = await sessionApi();
  const result = await api.delete(
    `${orgPath(org)}/projects/${seg(project)}/environments/${seg(env)}`,
  );
  if (!result.ok) return fromApiError(result.error);
  refresh(org);
  return success("Deleted.");
}

// --- members -----------------------------------------------------------------------------

export async function inviteMember(org: string, _p: FormState, fd: FormData): Promise<FormState> {
  const input = invitationCreate.safeParse(formFields(fd));
  if (!input.success) return fromZodError(input.error);
  const api = await sessionApi();
  const result = await api.post(`${orgPath(org)}/invitations`, invitationCreatedSchema, input.data);
  if (!result.ok) return fromApiError(result.error);
  refresh(org);
  return success(`Invitation created for ${result.data.invitation.email}.`, {
    label: "Send this link to the person you invited (valid for 7 days, single use):",
    value: `/invitations/accept?token=${encodeURIComponent(result.data.token)}`,
    kind: "path",
  });
}

export async function changeRole(
  org: string,
  userId: string,
  _p: FormState,
  fd: FormData,
): Promise<FormState> {
  const input = roleChange.safeParse(formFields(fd));
  if (!input.success) return fromZodError(input.error);
  const api = await sessionApi();
  const result = await api.patch(`${orgPath(org)}/members/${seg(userId)}`, memberSchema, input.data);
  if (!result.ok) return fromApiError(result.error);
  refresh(org);
  return success("Role updated.");
}

export async function removeMember(
  org: string,
  userId: string,
  isSelf: boolean,
  _p: FormState,
  _fd: FormData,
): Promise<FormState> {
  const api = await sessionApi();
  const result = await api.delete(`${orgPath(org)}/members/${seg(userId)}`);
  if (!result.ok) return fromApiError(result.error);
  if (isSelf) redirect("/orgs");
  refresh(org);
  return success("Removed.");
}

export async function revokeInvitation(
  org: string,
  invitationId: string,
  _p: FormState,
  _fd: FormData,
): Promise<FormState> {
  const api = await sessionApi();
  const result = await api.delete(`${orgPath(org)}/invitations/${seg(invitationId)}`);
  if (!result.ok) return fromApiError(result.error);
  refresh(org);
  return success("Revoked.");
}

// --- API tokens --------------------------------------------------------------------------

export async function createToken(org: string, _p: FormState, fd: FormData): Promise<FormState> {
  const input = tokenCreate.safeParse({
    ...formFields(fd),
    scopes: fd.getAll("scopes").filter((s) => typeof s === "string"),
  });
  if (!input.success) return fromZodError(input.error);
  const api = await sessionApi();
  const result = await api.post(`${orgPath(org)}/tokens`, apiTokenCreatedSchema, input.data);
  if (!result.ok) return fromApiError(result.error);
  refresh(org);
  return success(`Token “${result.data.api_token.name}” created.`, {
    label: "Your API token:",
    value: result.data.token,
    kind: "token",
  });
}

export async function revokeToken(
  org: string,
  tokenId: string,
  _p: FormState,
  _fd: FormData,
): Promise<FormState> {
  const api = await sessionApi();
  const result = await api.delete(`${orgPath(org)}/tokens/${seg(tokenId)}`);
  if (!result.ok) return fromApiError(result.error);
  refresh(org);
  return success("Revoked.");
}
