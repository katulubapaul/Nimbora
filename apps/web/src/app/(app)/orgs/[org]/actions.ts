"use server";

import { revalidatePath } from "next/cache";
import { z } from "zod";
import { redirect } from "next/navigation";

import { seg } from "@/lib/api/client";
import {
  apiTokenCreatedSchema,
  buildSchema,
  connectionSchema,
  deploymentSchema,
  planSchema,
  stackSchema,
  detectionSchema,
  environmentSchema,
  installStartSchema,
  invitationCreatedSchema,
  memberSchema,
  orgSchema,
  projectSchema,
  sourceSchema,
  variableSchema,
  domainsSchema,
  domainPlanSchema,
  channelCreatedSchema,
  channelSchema,
  ruleSchema,
  testResultSchema,
  scanSummarySchema,
  explanationSchema,
  conversationSchema,
  turnSchema,
  proposalSchema,
  aiEndpointSchema,
} from "@/lib/api/schemas";
import { sessionApi } from "@/lib/api/server";
import { formFields, fromApiError, fromZodError, success, type FormState } from "@/lib/forms";
import {
  connectionCreate,
  deployBuild,
  environmentCreate,
  githubSource,
  invitationCreate,
  networkPlan,
  orgUpdate,
  projectCreate,
  roleArn,
  roleChange,
  specConfirm,
  tokenCreate,
  variableSet,
  domainAdd,
  emailChannelCreate,
  ruleCreate,
  webhookChannelCreate,
  assistantQuestion,
  appSizeSet,
  autoApproveSet,
  aiEndpointSet,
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

// --- integrations, sources, detection (Phase 3a) ---------------------------------------------

export async function connectGitHub(org: string, _p: FormState, _fd: FormData): Promise<FormState> {
  const api = await sessionApi();
  const result = await api.post(`${orgPath(org)}/integrations/github/install`, installStartSchema);
  if (!result.ok) return fromApiError(result.error);
  redirect(result.data.install_url);
}

export async function unlinkInstallation(
  org: string,
  installation: string,
  _p: FormState,
  _fd: FormData,
): Promise<FormState> {
  const api = await sessionApi();
  const result = await api.delete(`${orgPath(org)}/integrations/github/installations/${seg(installation)}`);
  if (!result.ok) return fromApiError(result.error);
  refresh(org);
  return success("Unlinked.");
}

export async function setGitHubSource(
  org: string,
  project: string,
  _p: FormState,
  fd: FormData,
): Promise<FormState> {
  const input = githubSource.safeParse(formFields(fd));
  if (!input.success) return fromZodError(input.error);
  const [installation, repositoryId] = input.data.repo.split(":");
  const api = await sessionApi();
  const result = await api.request("PUT", `${orgPath(org)}/projects/${seg(project)}/source/github`, sourceSchema, {
    body: {
      installation,
      repository_id: Number(repositoryId),
      branch: input.data.branch || null,
      root_directory: input.data.root_directory,
    },
  });
  if (!result.ok) return fromApiError(result.error);
  refresh(org);
  return success(`Connected ${result.data.repository_full_name} (${result.data.branch}).`);
}

export async function removeSource(
  org: string,
  project: string,
  _p: FormState,
  _fd: FormData,
): Promise<FormState> {
  const api = await sessionApi();
  const result = await api.delete(`${orgPath(org)}/projects/${seg(project)}/source`);
  if (!result.ok) return fromApiError(result.error);
  refresh(org);
  return success("Source removed.");
}

export async function requestDetection(
  org: string,
  project: string,
  _p: FormState,
  _fd: FormData,
): Promise<FormState> {
  const api = await sessionApi();
  const result = await api.post(`${orgPath(org)}/projects/${seg(project)}/detections`, detectionSchema);
  if (!result.ok) return fromApiError(result.error);
  refresh(org);
  return success("Analysis started.");
}

export async function confirmSpec(
  org: string,
  project: string,
  detection: string,
  _p: FormState,
  fd: FormData,
): Promise<FormState> {
  const input = specConfirm.safeParse({
    ...formFields(fd),
    services: fd.getAll("services").filter((s) => typeof s === "string"),
  });
  if (!input.success) return fromZodError(input.error);
  const api = await sessionApi();
  const result = await api.request(
    "PUT",
    `${orgPath(org)}/projects/${seg(project)}/detections/${seg(detection)}/confirmed-spec`,
    detectionSchema,
    { body: input.data },
  );
  if (!result.ok) return fromApiError(result.error);
  refresh(org);
  return success("Confirmed. Builds will use this configuration (Phase 3b).");
}

// --- builds (Phase 3b) --------------------------------------------------------------------------

export async function startBuild(org: string, project: string, _p: FormState, _fd: FormData): Promise<FormState> {
  const api = await sessionApi();
  const result = await api.post(`${orgPath(org)}/projects/${seg(project)}/builds`, buildSchema);
  if (!result.ok) return fromApiError(result.error);
  redirect(`/orgs/${org}/projects/${project}/builds/${result.data.id}`);
}

export async function cancelBuild(
  org: string,
  project: string,
  build: string,
  _p: FormState,
  _fd: FormData,
): Promise<FormState> {
  const api = await sessionApi();
  const result = await api.post(`${orgPath(org)}/projects/${seg(project)}/builds/${seg(build)}/cancel`, buildSchema);
  if (!result.ok) return fromApiError(result.error);
  refresh(org);
  return success("Cancel requested.");
}

// --- deployments (Phase 3c) ---------------------------------------------------------------------

const envPath = (org: string, project: string, env: string) =>
  `${orgPath(org)}/projects/${seg(project)}/environments/${seg(env)}`;

function deployedMessage(status: string): string {
  return status === "pending_approval"
    ? "Waiting for approval by another admin."
    : "Deployment started. This page updates automatically.";
}

export async function deployBuildAction(
  org: string,
  project: string,
  env: string,
  _p: FormState,
  fd: FormData,
): Promise<FormState> {
  const input = deployBuild.safeParse(formFields(fd));
  if (!input.success) return fromZodError(input.error);
  const api = await sessionApi();
  const result = await api.post(`${envPath(org, project, env)}/deployments`, deploymentSchema, input.data);
  if (!result.ok) return fromApiError(result.error);
  refresh(org);
  return success(deployedMessage(result.data.status));
}

export async function rollbackTo(
  org: string,
  project: string,
  env: string,
  release: string,
  _p: FormState,
  _fd: FormData,
): Promise<FormState> {
  const api = await sessionApi();
  const result = await api.post(`${envPath(org, project, env)}/deployments`, deploymentSchema, {
    release_id: release,
  });
  if (!result.ok) return fromApiError(result.error);
  refresh(org);
  return success(deployedMessage(result.data.status));
}

export async function decideDeployment(
  org: string,
  project: string,
  env: string,
  deployment: string,
  decision: "approve" | "reject",
  _p: FormState,
  _fd: FormData,
): Promise<FormState> {
  const api = await sessionApi();
  const result = await api.post(
    `${envPath(org, project, env)}/deployments/${seg(deployment)}/${decision}`,
    deploymentSchema,
  );
  if (!result.ok) return fromApiError(result.error);
  refresh(org);
  return success(decision === "approve" ? "Approved. Deploying now." : "Rejected.");
}

// --- cloud connections (Phase 4a) ---------------------------------------------------------------

const cloudPath = (org: string) => `${orgPath(org)}/cloud/connections`;

export async function createConnection(org: string, _p: FormState, fd: FormData): Promise<FormState> {
  const input = connectionCreate.safeParse(formFields(fd));
  if (!input.success) return fromZodError(input.error);
  const api = await sessionApi();
  const result = await api.post(cloudPath(org), connectionSchema, input.data);
  if (!result.ok) return fromApiError(result.error);
  refresh(org);
  redirect(`/orgs/${org}/cloud/${result.data.id}`);
}

export async function setConnectionRole(
  org: string,
  connection: string,
  _p: FormState,
  fd: FormData,
): Promise<FormState> {
  const input = roleArn.safeParse(formFields(fd));
  if (!input.success) return fromZodError(input.error);
  const api = await sessionApi();
  const result = await api.patch(`${cloudPath(org)}/${seg(connection)}`, connectionSchema, input.data);
  if (!result.ok) return fromApiError(result.error);
  refresh(org);
  return success("Saved. Now verify the connection.");
}

export async function verifyConnection(
  org: string,
  connection: string,
  _p: FormState,
  _fd: FormData,
): Promise<FormState> {
  const api = await sessionApi();
  const result = await api.post(`${cloudPath(org)}/${seg(connection)}/verify`, connectionSchema);
  if (!result.ok) return fromApiError(result.error);
  refresh(org);
  return success("Verifying. This page updates automatically.");
}

export async function deleteConnection(
  org: string,
  connection: string,
  _p: FormState,
  _fd: FormData,
): Promise<FormState> {
  const api = await sessionApi();
  const result = await api.delete(`${cloudPath(org)}/${seg(connection)}`);
  if (!result.ok) return fromApiError(result.error);
  refresh(org);
  redirect(`/orgs/${org}/cloud`);
}

// --- infrastructure plans (Phase 4b) ------------------------------------------------------------

const infraPath = (org: string) => `${orgPath(org)}/infra`;

export async function planNetwork(
  org: string,
  connection: string,
  _p: FormState,
  fd: FormData,
): Promise<FormState> {
  const input = networkPlan.safeParse(formFields(fd));
  if (!input.success) return fromZodError(input.error);
  const api = await sessionApi();
  const result = await api.post(`${infraPath(org)}/network-plans`, planSchema, {
    connection_id: connection,
    ...input.data,
    load_balancer: fd.get("load_balancer") === "on",
  });
  if (!result.ok) return fromApiError(result.error);
  refresh(org);
  redirect(`/orgs/${org}/infra/plans/${result.data.id}`);
}

export async function planDestroy(org: string, stack: string, _p: FormState, fd: FormData): Promise<FormState> {
  const confirm = String(fd.get("confirm") ?? "").slice(0, 100);
  const api = await sessionApi();
  const result = await api.post(`${infraPath(org)}/stacks/${seg(stack)}/destroy-plans`, planSchema, { confirm });
  if (!result.ok) return fromApiError(result.error);
  refresh(org);
  redirect(`/orgs/${org}/infra/plans/${result.data.id}`);
}

export async function decidePlan(
  org: string,
  plan: string,
  decision: "approve" | "reject" | "discard",
  _p: FormState,
  fd: FormData,
): Promise<FormState> {
  const confirm = fd.get("confirm");
  const api = await sessionApi();
  const result = await api.post(
    `${infraPath(org)}/plans/${seg(plan)}/${decision}`,
    planSchema,
    decision === "approve" && typeof confirm === "string" ? { confirm: confirm.slice(0, 100) } : undefined,
  );
  if (!result.ok) return fromApiError(result.error);
  refresh(org);
  return success(
    { approve: "Approved. Applying now.", reject: "Rejected.", discard: "Discarded." }[decision],
  );
}

// --- apps on ECS (Phase 4c) ---------------------------------------------------------------------

export async function runOnAws(
  org: string,
  project: string,
  env: string,
  _p: FormState,
  fd: FormData,
): Promise<FormState> {
  const [connection, region] = String(fd.get("target") ?? "").split("|");
  if (!connection || !region) return { status: "error", message: "Choose where to run it." };
  const api = await sessionApi();
  const result = await api.post(`${infraPath(org)}/service-plans`, planSchema, {
    connection_id: connection,
    region,
    project,
    environment: env,
  });
  if (!result.ok) return fromApiError(result.error);
  refresh(org);
  redirect(`/orgs/${org}/infra/plans/${result.data.id}`);
}

// --- databases (Phase 4d) -----------------------------------------------------------------------

const postgresInput = z.object({
  instance_class: z.enum(["db.t4g.micro", "db.t4g.small", "db.t4g.medium"]),
  storage_gb: z.coerce.number().int().min(20, "At least 20 GB.").max(1000, "At most 1000 GB."),
  engine_version: z.enum(["16", "17"]),
});

export async function planPostgres(
  org: string,
  project: string,
  env: string,
  _p: FormState,
  fd: FormData,
): Promise<FormState> {
  const input = postgresInput.safeParse(formFields(fd));
  if (!input.success) return fromZodError(input.error);
  const api = await sessionApi();
  const result = await api.post(`${infraPath(org)}/postgres-plans`, planSchema, {
    project,
    environment: env,
    ...input.data,
  });
  if (!result.ok) return fromApiError(result.error);
  refresh(org);
  redirect(`/orgs/${org}/infra/plans/${result.data.id}`);
}

// --- static sites and drift (Phase 4e) ----------------------------------------------------------

export async function hostSite(org: string, project: string, env: string, _p: FormState, fd: FormData): Promise<FormState> {
  const connection = String(fd.get("connection") ?? "");
  if (!connection) return { status: "error", message: "Choose an AWS account." };
  const api = await sessionApi();
  const result = await api.post(`${infraPath(org)}/site-plans`, planSchema, { connection_id: connection, project, environment: env });
  if (!result.ok) return fromApiError(result.error);
  refresh(org);
  redirect(`/orgs/${org}/infra/plans/${result.data.id}`);
}

export async function checkDrift(org: string, stack: string, _p: FormState, _fd: FormData): Promise<FormState> {
  const api = await sessionApi();
  const result = await api.post(`${infraPath(org)}/stacks/${seg(stack)}/drift-checks`, stackSchema);
  if (!result.ok) return fromApiError(result.error);
  refresh(org);
  return success("Checking. Reload in a minute to see the result.");
}

export async function replanStack(org: string, stack: string, _p: FormState, _fd: FormData): Promise<FormState> {
  const api = await sessionApi();
  const result = await api.post(`${infraPath(org)}/stacks/${seg(stack)}/replans`, planSchema);
  if (!result.ok) return fromApiError(result.error);
  refresh(org);
  redirect(`/orgs/${org}/infra/plans/${result.data.id}`);
}

// --- variables and secrets (Phase 5a) -----------------------------------------------------------

export async function setVariable(
  org: string,
  project: string,
  env: string,
  _p: FormState,
  fd: FormData,
): Promise<FormState> {
  const input = variableSet.safeParse({
    name: String(fd.get("name") ?? ""),
    value: String(fd.get("value") ?? ""),
    secret: fd.get("secret") === "on",
  });
  if (!input.success) return fromZodError(input.error);
  const { name, ...body } = input.data;
  const api = await sessionApi();
  const result = await api.request("PUT", `${envPath(org, project, env)}/variables/${seg(name)}`, variableSchema, { body });
  if (!result.ok) return fromApiError(result.error);
  refresh(org);
  return success(`Saved ${name}. It applies on the next deployment.`);
}

export async function deleteVariable(
  org: string,
  project: string,
  env: string,
  name: string,
  _p: FormState,
  _fd: FormData,
): Promise<FormState> {
  const api = await sessionApi();
  const result = await api.delete(`${envPath(org, project, env)}/variables/${seg(name)}`);
  if (!result.ok) return fromApiError(result.error);
  refresh(org);
  return success(`Deleted ${name}. It is removed on the next deployment.`);
}

// --- custom domains (Phase 5b) ------------------------------------------------------------------

export async function addDomain(org: string, project: string, env: string, _p: FormState, fd: FormData): Promise<FormState> {
  const input = domainAdd.safeParse(formFields(fd));
  if (!input.success) return fromZodError(input.error);
  const api = await sessionApi();
  const result = await api.post(`${envPath(org, project, env)}/domains`, domainsSchema, input.data);
  if (!result.ok) return fromApiError(result.error);
  refresh(org);
  return success(`Added ${input.data.hostname}. Create the DNS records below; Nimbora checks for them automatically.`);
}

export async function removeDomain(
  org: string,
  project: string,
  env: string,
  hostname: string,
  _p: FormState,
  _fd: FormData,
): Promise<FormState> {
  const api = await sessionApi();
  const result = await api.request("DELETE", `${envPath(org, project, env)}/domains/${seg(hostname)}`, domainsSchema);
  if (!result.ok) return fromApiError(result.error);
  refresh(org);
  return success(`Removed ${hostname}. Plan the domains to detach it.`);
}

export async function retryCertificate(org: string, project: string, env: string, _p: FormState, _fd: FormData): Promise<FormState> {
  const api = await sessionApi();
  const result = await api.post(`${envPath(org, project, env)}/domains/certificate-retries`, domainsSchema);
  if (!result.ok) return fromApiError(result.error);
  refresh(org);
  return success("Requested a new certificate.");
}

export async function planDomains(org: string, project: string, env: string, _p: FormState, _fd: FormData): Promise<FormState> {
  const api = await sessionApi();
  const result = await api.post(`${envPath(org, project, env)}/domains/plans`, domainPlanSchema);
  if (!result.ok) return fromApiError(result.error);
  refresh(org);
  redirect(`/orgs/${org}/infra/plans/${result.data.plan.id}`);
}

// --- alerts (Phase 5d) ----------------------------------------------------------------------------

const channelsPath = (org: string) => `${orgPath(org)}/notification-channels`;
const alertsPath = (org: string, project: string, env: string) => `${envPath(org, project, env)}/alerts`;
const ids = (fd: FormData, name: string) => fd.getAll(name).filter((v): v is string => typeof v === "string");

export async function createEmailChannel(org: string, _p: FormState, fd: FormData): Promise<FormState> {
  const input = emailChannelCreate.safeParse({ name: fd.get("name"), recipients: ids(fd, "recipients") });
  if (!input.success) return fromZodError(input.error);
  const api = await sessionApi();
  const result = await api.post(channelsPath(org), channelCreatedSchema, { kind: "email", ...input.data });
  if (!result.ok) return fromApiError(result.error);
  refresh(org);
  return success(`Added ${input.data.name}.`);
}

export async function createWebhookChannel(org: string, _p: FormState, fd: FormData): Promise<FormState> {
  const input = webhookChannelCreate.safeParse({ name: fd.get("name"), url: fd.get("secret_url") });
  if (!input.success) {
    const state = fromZodError(input.error);
    if (state.fieldErrors?.url) state.fieldErrors = { ...state.fieldErrors, secret_url: state.fieldErrors.url };
    return state;
  }
  const api = await sessionApi();
  const result = await api.post(channelsPath(org), channelCreatedSchema, { kind: "webhook", ...input.data });
  if (!result.ok) return fromApiError(result.error);
  refresh(org);
  return success(`Added ${input.data.name}. Receivers can verify X-Nimbora-Signature with this secret:`, {
    label: "Signing secret",
    value: result.data.signing_secret ?? "",
    kind: "token",
  });
}

export async function setChannelEnabled(org: string, channel: string, enabled: boolean, _p: FormState, _fd: FormData): Promise<FormState> {
  const api = await sessionApi();
  const result = await api.patch(`${channelsPath(org)}/${seg(channel)}`, channelSchema, { enabled });
  if (!result.ok) return fromApiError(result.error);
  refresh(org);
  return success(enabled ? "Enabled." : "Paused.");
}

export async function deleteChannel(org: string, channel: string, _p: FormState, _fd: FormData): Promise<FormState> {
  const api = await sessionApi();
  const result = await api.delete(`${channelsPath(org)}/${seg(channel)}`);
  if (!result.ok) return fromApiError(result.error);
  refresh(org);
  return success("Deleted.");
}

export async function testChannel(org: string, channel: string, _p: FormState, _fd: FormData): Promise<FormState> {
  const api = await sessionApi();
  const result = await api.request("POST", `${channelsPath(org)}/${seg(channel)}/tests`, testResultSchema, { timeoutMs: 45_000 });
  if (!result.ok) return fromApiError(result.error);
  refresh(org);
  return result.data.ok
    ? success("Sent a test notification.")
    : { status: "error", message: `The test failed: ${result.data.error ?? "unknown error"}` };
}

export async function createRule(org: string, project: string, env: string, _p: FormState, fd: FormData): Promise<FormState> {
  const input = ruleCreate.safeParse({ ...formFields(fd), threshold: fd.get("threshold") || "0", channel_ids: ids(fd, "channel_ids") });
  if (!input.success) return fromZodError(input.error);
  const api = await sessionApi();
  const result = await api.post(alertsPath(org, project, env), ruleSchema, input.data);
  if (!result.ok) return fromApiError(result.error);
  refresh(org);
  return success(`Added “${result.data.description}”.`);
}

export async function setRuleEnabled(
  org: string,
  project: string,
  env: string,
  rule: string,
  enabled: boolean,
  _p: FormState,
  _fd: FormData,
): Promise<FormState> {
  const api = await sessionApi();
  const result = await api.patch(`${alertsPath(org, project, env)}/${seg(rule)}`, ruleSchema, { enabled });
  if (!result.ok) return fromApiError(result.error);
  refresh(org);
  return success(enabled ? "Enabled." : "Paused.");
}

export async function deleteRule(org: string, project: string, env: string, rule: string, _p: FormState, _fd: FormData): Promise<FormState> {
  const api = await sessionApi();
  const result = await api.delete(`${alertsPath(org, project, env)}/${seg(rule)}`);
  if (!result.ok) return fromApiError(result.error);
  refresh(org);
  return success("Deleted.");
}

// --- image scans (Phase 5e) -----------------------------------------------------------------------

export async function rescanBuild(org: string, project: string, build: string, _p: FormState, _fd: FormData): Promise<FormState> {
  const api = await sessionApi();
  const result = await api.post(`${orgPath(org)}/projects/${seg(project)}/builds/${seg(build)}/scans`, scanSummarySchema);
  if (!result.ok) return fromApiError(result.error);
  refresh(org);
  return success("Scanning. This page updates automatically.");
}

export async function setBlockCritical(
  org: string,
  project: string,
  env: string,
  block: boolean,
  _p: FormState,
  _fd: FormData,
): Promise<FormState> {
  const api = await sessionApi();
  const result = await api.patch(`${orgPath(org)}/projects/${seg(project)}/environments/${seg(env)}`, environmentSchema, {
    block_critical: block,
  });
  if (!result.ok) return fromApiError(result.error);
  refresh(org);
  return success(block ? "Releases with critical vulnerabilities are now refused." : "No longer blocking.");
}

// --- costs (Phase 5f) ---------------------------------------------------------------------------------

export async function refreshCosts(org: string, connection: string, _p: FormState, _fd: FormData): Promise<FormState> {
  const api = await sessionApi();
  const result = await api.request("POST", `${orgPath(org)}/cloud/connections/${seg(connection)}/cost-refreshes`, z.object({ status: z.string() }));
  if (!result.ok) return fromApiError(result.error);
  refresh(org);
  return success("Reading costs from AWS. Reload in a minute.");
}

// --- AI assistant (Phase 6a) ------------------------------------------------------------------------

export async function setAiEnabled(org: string, enabled: boolean, _p: FormState, _fd: FormData): Promise<FormState> {
  const result = await (await sessionApi()).patch(orgPath(org), orgSchema, { ai_enabled: enabled });
  if (!result.ok) return fromApiError(result.error);
  refresh(org);
  return success(enabled ? "AI explanations are on." : "AI explanations are off.");
}

export async function explainFailure(
  org: string,
  project: string,
  target: "builds" | "deployments",
  id: string,
  _p: FormState,
  _fd: FormData,
): Promise<FormState> {
  const api = await sessionApi();
  const result = await api.post(`${orgPath(org)}/projects/${seg(project)}/${target}/${seg(id)}/explanation`, explanationSchema);
  if (!result.ok) return fromApiError(result.error);
  refresh(org);
  return success("Asking the AI. This page updates automatically.");
}

// --- environment assistant (Phase 6b) -----------------------------------------------------------

const assistantPath = (org: string, project: string, env: string) =>
  `${orgPath(org)}/projects/${seg(project)}/environments/${seg(env)}/assistant`;

/** Ask in a new conversation (``conversation`` null) or continue one. */
export async function askAssistant(
  org: string,
  project: string,
  env: string,
  conversation: string | null,
  _p: FormState,
  fd: FormData,
): Promise<FormState> {
  const input = assistantQuestion.safeParse(formFields(fd));
  if (!input.success) return fromZodError(input.error);
  const api = await sessionApi();
  const base = assistantPath(org, project, env);
  if (conversation === null) {
    const result = await api.post(`${base}/conversations`, conversationSchema, input.data);
    if (!result.ok) return fromApiError(result.error);
    refresh(org);
    redirect(`/orgs/${org}/projects/${project}/environments/${env}/assistant?c=${encodeURIComponent(result.data.id)}`);
  }
  const result = await api.post(`${base}/conversations/${seg(conversation)}/turns`, turnSchema, input.data);
  if (!result.ok) return fromApiError(result.error);
  refresh(org);
  return success("Asked. The answer appears here when it is ready.");
}

export async function decideProposal(
  org: string,
  project: string,
  env: string,
  proposal: string,
  approve: boolean,
  _p: FormState,
  _fd: FormData,
): Promise<FormState> {
  const api = await sessionApi();
  const verb = approve ? "approve" : "reject";
  const result = await api.post(`${assistantPath(org, project, env)}/proposals/${seg(proposal)}/${verb}`, proposalSchema);
  refresh(org);
  if (!result.ok) return fromApiError(result.error);
  return success(approve ? "Approved. Nimbora is making the change." : "Rejected. Nothing changed.");
}

export async function deleteConversation(
  org: string,
  project: string,
  env: string,
  conversation: string,
  _p: FormState,
  _fd: FormData,
): Promise<FormState> {
  const api = await sessionApi();
  const result = await api.delete(`${assistantPath(org, project, env)}/conversations/${seg(conversation)}`);
  if (!result.ok) return fromApiError(result.error);
  refresh(org);
  redirect(`/orgs/${org}/projects/${project}/environments/${env}/assistant`);
}

// --- app sizes and auto-approval (Phase 6c) --------------------------------------------------------

export async function setAppSize(org: string, project: string, env: string, _p: FormState, fd: FormData): Promise<FormState> {
  const input = appSizeSet.safeParse(formFields(fd));
  if (!input.success) return fromZodError(input.error);
  const api = await sessionApi();
  const result = await api.patch(`${orgPath(org)}/projects/${seg(project)}/environments/${seg(env)}`, environmentSchema, input.data);
  if (!result.ok) return fromApiError(result.error);
  refresh(org);
  return success("Saved. The new size applies from the next deployment.");
}

export async function setAutoApprove(org: string, _p: FormState, fd: FormData): Promise<FormState> {
  const input = autoApproveSet.safeParse({ kinds: ids(fd, "kinds") });
  if (!input.success) return fromZodError(input.error);
  const result = await (await sessionApi()).patch(orgPath(org), orgSchema, { ai_auto_approve: input.data.kinds });
  if (!result.ok) return fromApiError(result.error);
  refresh(org);
  return success(input.data.kinds.length ? "Saved. These proposals now apply without approval outside protected environments." : "Saved. Every proposal needs a person's approval.");
}

// --- organization AI endpoint (Phase 6d) -----------------------------------------------------------

export async function setAiEndpoint(org: string, _p: FormState, fd: FormData): Promise<FormState> {
  const input = aiEndpointSet.safeParse(formFields(fd));
  if (!input.success) return fromZodError(input.error);
  // An empty key field keeps the stored key; "Remove the key" clears it.
  const { api_key, ...rest } = input.data;
  const body = fd.get("remove_key") === "on" ? { ...rest, api_key: "" } : api_key ? input.data : rest;
  const result = await (await sessionApi()).request("PUT", `${orgPath(org)}/assistant/endpoint`, aiEndpointSchema, { body });
  if (!result.ok) return fromApiError(result.error);
  refresh(org);
  return success(`Saved. AI requests from this organization now go to ${result.data.host}.`);
}

export async function removeAiEndpoint(org: string, _p: FormState, _fd: FormData): Promise<FormState> {
  const result = await (await sessionApi()).delete(`${orgPath(org)}/assistant/endpoint`);
  if (!result.ok) return fromApiError(result.error);
  refresh(org);
  return success("Removed. AI requests use the instance's provider again.");
}
