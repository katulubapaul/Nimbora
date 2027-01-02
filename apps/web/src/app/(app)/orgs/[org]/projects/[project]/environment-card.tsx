import Link from "next/link";

import { AutoRefresh } from "@/components/auto-refresh";
import { ExplainSection } from "@/components/explain-section";
import { ActionForm, Field, SelectField } from "@/components/form";
import { Badge } from "@/components/ui/badge";
import type { ApiClient } from "@/lib/api/client";
import { seg } from "@/lib/api/client";
import {
  connectionSchema,
  deploymentSchema,
  environmentStatusSchema,
  stackSchema,
  pageSchema,
  releaseSchema,
  type Build,
  type Deployment,
  type Environment,
  type Org,
} from "@/lib/api/schemas";
import { unwrap } from "@/lib/api/server";

import { EnvironmentDomains } from "./domains-section";
import { EnvironmentVariables } from "./variables-section";
import { decideDeployment, deployBuildAction, hostSite, planPostgres, rollbackTo, runOnAws, setAppSize } from "../../actions";
import { appSizes } from "@/lib/validation";

export const deploymentStatusVariant = {
  pending_approval: "outline",
  queued: "outline",
  running: "outline",
  succeeded: "secondary",
  failed: "destructive",
  rejected: "outline",
  canceled: "outline",
} as const satisfies Record<
  Deployment["status"],
  "outline" | "secondary" | "destructive"
>;

const statusLabel: Record<Deployment["status"], string> = {
  pending_approval: "awaiting approval",
  queued: "queued",
  running: "deploying",
  succeeded: "live",
  failed: "failed",
  rejected: "rejected",
  canceled: "canceled",
};

const shortDigest = (digest: string) =>
  digest.replace(/^sha256:/, "").slice(0, 12);

/** Live release, deploy form, release history with rollback, and pending approvals. */
export async function EnvironmentDeployments({
  api,
  org,
  projectSlug,
  env,
  builds,
  userId,
  advanced,
}: {
  api: ApiClient;
  org: Org;
  projectSlug: string;
  env: Environment;
  builds: Build[];
  userId: string;
  advanced: boolean;
}) {
  const base = `/api/v1/orgs/${seg(org.slug)}/projects/${seg(projectSlug)}/environments/${seg(env.name)}`;
  const [status, releases, deployments] = await Promise.all([
    api.get(`${base}/status`, environmentStatusSchema).then(unwrap),
    api
      .get(`${base}/releases`, pageSchema(releaseSchema), {
        query: { limit: 10 },
      })
      .then(unwrap),
    api
      .get(`${base}/deployments`, pageSchema(deploymentSchema), {
        query: { limit: 10 },
      })
      .then(unwrap),
  ]);
  const canDeploy = org.permissions.includes("deployment:write");
  const canApprove = org.permissions.includes("deployment:approve");
  const live = status.live_release;
  const active = deployments.items.some(
    (d) => d.status === "queued" || d.status === "running",
  );
  const pending = deployments.items.filter(
    (d) => d.status === "pending_approval",
  );
  const last = status.last_deployment;
  const canRunOnAws = org.permissions.includes("infra:write") && status.target === "local";
  const database =
    status.target === "aws"
      ? await api
          .get(`/api/v1/orgs/${seg(org.slug)}/infra/stacks`, stackSchema.array())
          .then((r) => (r.ok ? r.data.find((s) => s.kind === "postgres" && s.environment_id === env.id && s.status !== "destroyed") : undefined))
      : undefined;
  // Where this environment could run on AWS: networks with a load balancer on app-ready accounts.
  const siteAccounts = canRunOnAws
    ? await api
        .get(`/api/v1/orgs/${seg(org.slug)}/cloud/connections`, pageSchema(connectionSchema), { query: { limit: 100 } })
        .then((r) => (r.ok ? r.data.items.filter((c) => c.sites_ready).map((c) => ({ value: c.id, label: c.name })) : []))
    : [];
  const awsTargets = canRunOnAws
    ? await (async () => {
        const orgBase = `/api/v1/orgs/${seg(org.slug)}`;
        const [conns, stacks] = await Promise.all([
          api.get(`${orgBase}/cloud/connections`, pageSchema(connectionSchema), { query: { limit: 100 } }),
          api.get(`${orgBase}/infra/stacks`, stackSchema.array()),
        ]);
        if (!conns.ok || !stacks.ok) return [];
        const ready = new Map(conns.data.items.filter((c) => c.apps_ready).map((c) => [c.id, c.name]));
        return stacks.data
          .filter((s) => s.kind === "network" && s.status === "ready" && s.outputs.load_balancer_arn && ready.has(s.connection_id))
          .map((s) => ({ value: `${s.connection_id}|${s.region}`, label: `${ready.get(s.connection_id)} · ${s.region}` }));
      })()
    : [];

  return (
    <div className="space-y-3 text-sm">
      <AutoRefresh active={active} />
      <p>
        <Link
          href={`/orgs/${org.slug}/projects/${projectSlug}/environments/${env.name}`}
          className="underline"
        >
          Logs, metrics, and alerts
        </Link>
        {org.permissions.includes("logs:read") && (
          <>
            {" · "}
            <Link href={`/orgs/${org.slug}/projects/${projectSlug}/environments/${env.name}/assistant`} className="underline">
              Assistant
            </Link>
          </>
        )}
      </p>
      {status.target === "site" && (
        <p className="text-muted-foreground">
          Hosted on AWS as a static site (S3 + CloudFront, HTTPS). Deploying uploads the release&apos;s
          files and switches CloudFront to them; rolling back switches back.
        </p>
      )}
      {status.target === "aws" && (
        <p className="text-muted-foreground">
          Runs on AWS (ECS Fargate, {status.target_region}). The load balancer address below is plain
          HTTP; add a custom domain for HTTPS.
        </p>
      )}
      {status.target === "aws" && (
        <div className="space-y-1">
          <p>
            App size: {appSizes.find((s) => s.value === env.app_size)?.label ?? env.app_size} × {env.app_tasks}{" "}
            {env.app_tasks === 1 ? "task" : "tasks"}
          </p>
          {org.permissions.includes("infra:write") && (
            <ActionForm inline variant="outline" action={setAppSize.bind(null, org.slug, projectSlug, env.name)} submitLabel="Change size">
              <SelectField name="app_size" label="Size" options={appSizes} defaultValue={env.app_size} />
              <SelectField
                name="app_tasks"
                label="Tasks"
                options={["1", "2", "3", "4"].map((n) => ({ value: n, label: n }))}
                defaultValue={String(env.app_tasks)}
              />
            </ActionForm>
          )}
          <p className="text-xs text-muted-foreground">Larger sizes and more tasks cost more on AWS. Changes apply from the next deployment.</p>
        </div>
      )}
      {!status.deployments_enabled ? (
        <p className="text-muted-foreground">
          {status.reason ?? "Deployments are not configured."}
        </p>
      ) : (
        <>
          <p>
            {live ? (
              <>
                Live: release v{live.version}
                {live.commit_sha
                  ? ` (${live.commit_sha.slice(0, 7)})`
                  : ""} at{" "}
                <a
                  href={status.url}
                  className="font-medium underline"
                  target="_blank"
                  rel="noreferrer"
                >
                  {status.url}
                </a>
              </>
            ) : (
              <span className="text-muted-foreground">
                Nothing deployed yet.
              </span>
            )}
          </p>
          {last && last.status === "failed" && (
            <p className="text-destructive" role="alert">
              The last deployment (release v{last.release_version}) failed:{" "}
              {last.error ?? "unknown error"}.
              {live ? ` Release v${live.version} is still serving.` : ""}
            </p>
          )}
          {last && last.status === "failed" && (
            <ExplainSection api={api} org={org} project={projectSlug} target="deployments" id={last.id} />
          )}
          {advanced && live && (
            <p className="font-mono text-xs text-muted-foreground">
              {live.image_ref}@{live.image_digest} · port {live.port}
            </p>
          )}

          {canDeploy &&
            (builds.length > 0 ? (
              <ActionForm
                inline
                action={deployBuildAction.bind(
                  null,
                  org.slug,
                  projectSlug,
                  env.name,
                )}
                submitLabel={env.protected ? "Request deployment" : "Deploy"}
              >
                <SelectField
                  name="build_id"
                  label="Build"
                  defaultValue={builds[0]!.id}
                  options={builds.map((b) => ({
                    value: b.id,
                    label: `${new Date(b.created_at).toLocaleString("en")}${
                      b.commit_sha ? ` · ${b.commit_sha.slice(0, 7)}` : ""
                    } · ${b.trigger}`,
                  }))}
                />
              </ActionForm>
            ) : (
              <p className="text-muted-foreground">
                Run a successful build to deploy it here.
              </p>
            ))}
        </>
      )}

      <EnvironmentVariables api={api} org={org} projectSlug={projectSlug} env={env} target={status.target} />
      {status.target !== "local" && <EnvironmentDomains api={api} org={org} projectSlug={projectSlug} env={env} />}

      {status.target === "aws" && (
        <div className="space-y-1">
          <h5 className="font-medium">Database</h5>
          {database && database.status === "ready" ? (
            <p className="text-muted-foreground">
              PostgreSQL {String(database.spec.engine_version)} ({String(database.spec.instance_class)},{" "}
              {String(database.spec.storage_gb)} GB, private, encrypted, 7-day backups). The app receives
              PGHOST, PGPORT, PGDATABASE, PGUSER, and PGPASSWORD on its next deployment; AWS keeps the
              password.
            </p>
          ) : database?.open_plan_id ? (
            <p className="text-muted-foreground">A database plan is open.</p>
          ) : (
            org.permissions.includes("infra:write") && (
              <details>
                <summary className="cursor-pointer">Add PostgreSQL (from about $13 per month)</summary>
                <div className="mt-2 max-w-sm">
                  <ActionForm action={planPostgres.bind(null, org.slug, projectSlug, env.name)} submitLabel="Plan database">
                    <SelectField
                      name="instance_class"
                      label="Size"
                      defaultValue="db.t4g.micro"
                      options={[
                        { value: "db.t4g.micro", label: "Micro (2 vCPU burst, 1 GiB)" },
                        { value: "db.t4g.small", label: "Small (2 vCPU burst, 2 GiB)" },
                        { value: "db.t4g.medium", label: "Medium (2 vCPU burst, 4 GiB)" },
                      ]}
                    />
                    <SelectField
                      name="engine_version"
                      label="PostgreSQL version"
                      defaultValue="17"
                      options={[{ value: "17", label: "17" }, { value: "16", label: "16" }]}
                    />
                    <Field name="storage_gb" label="Storage (GB)" type="number" defaultValue="20" required />
                  </ActionForm>
                </div>
              </details>
            )
          )}
        </div>
      )}

      {siteAccounts.length > 0 && (
        <details>
          <summary className="cursor-pointer font-medium">Host as a static site on AWS</summary>
          <div className="mt-2 space-y-2">
            <p className="text-muted-foreground">
              For static builds (HTML, CSS, JavaScript): a private S3 bucket behind CloudFront with
              HTTPS on a cloudfront.net address. No server runs, so it costs cents for small sites.
            </p>
            <ActionForm inline action={hostSite.bind(null, org.slug, projectSlug, env.name)} submitLabel="Plan">
              <SelectField name="connection" label="AWS account" options={siteAccounts} defaultValue={siteAccounts[0]!.value} />
            </ActionForm>
          </div>
        </details>
      )}

      {awsTargets.length > 0 && (
        <details>
          <summary className="cursor-pointer font-medium">Run on AWS instead</summary>
          <div className="mt-2 space-y-2">
            <p className="text-muted-foreground">
              Plans the AWS resources for this environment (image repository, logs, load balancer
              port, ECS service). After approval, deployments go to AWS.
            </p>
            <ActionForm inline action={runOnAws.bind(null, org.slug, projectSlug, env.name)} submitLabel="Plan">
              <SelectField name="target" label="Account and region" options={awsTargets} defaultValue={awsTargets[0]!.value} />
            </ActionForm>
          </div>
        </details>
      )}

      {pending.length > 0 && (
        <div className="space-y-2">
          <h5 className="font-medium">Waiting for approval</h5>
          <ul className="divide-y rounded-lg border">
            {pending.map((d) => (
              <li
                key={d.id}
                className="flex flex-wrap items-center justify-between gap-2 p-2"
              >
                <span>
                  {d.kind === "rollback" ? "Roll back to" : "Deploy"} release v
                  {d.release_version} ·{" "}
                  {new Date(d.created_at).toLocaleString("en")}
                </span>
                {canApprove && d.requested_by_user_id !== userId ? (
                  <span className="flex gap-2">
                    <ActionForm
                      inline
                      action={decideDeployment.bind(
                        null,
                        org.slug,
                        projectSlug,
                        env.name,
                        d.id,
                        "approve",
                      )}
                      submitLabel="Approve"
                    />
                    <ActionForm
                      inline
                      variant="outline"
                      action={decideDeployment.bind(
                        null,
                        org.slug,
                        projectSlug,
                        env.name,
                        d.id,
                        "reject",
                      )}
                      submitLabel="Reject"
                    />
                  </span>
                ) : (
                  <span className="text-muted-foreground">
                    {d.requested_by_user_id === userId
                      ? "Another admin must approve your request."
                      : "An admin must approve this."}
                  </span>
                )}
              </li>
            ))}
          </ul>
        </div>
      )}

      {releases.items.length > 0 && (
        <details>
          <summary className="cursor-pointer font-medium">
            Releases ({releases.items.length})
          </summary>
          <ul className="mt-2 divide-y rounded-lg border">
            {releases.items.map((r) => (
              <li
                key={r.id}
                className="flex flex-wrap items-center justify-between gap-2 p-2"
              >
                <span className="flex items-center gap-2">
                  <span>v{r.version}</span>
                  {live?.id === r.id && <Badge variant="secondary">live</Badge>}
                  <span className="text-muted-foreground">
                    {new Date(r.created_at).toLocaleString("en")}
                    {r.commit_sha ? ` · ${r.commit_sha.slice(0, 7)}` : ""}
                  </span>
                  {advanced && (
                    <span className="font-mono text-xs text-muted-foreground">
                      {shortDigest(r.image_digest)}
                    </span>
                  )}
                </span>
                {canDeploy &&
                  status.deployments_enabled &&
                  live?.id !== r.id && (
                    <ActionForm
                      inline
                      variant="outline"
                      confirm={`Roll ${env.name} back to release v${r.version}?`}
                      action={rollbackTo.bind(
                        null,
                        org.slug,
                        projectSlug,
                        env.name,
                        r.id,
                      )}
                      submitLabel="Roll back to this"
                    />
                  )}
              </li>
            ))}
          </ul>
        </details>
      )}

      {deployments.items.length > 0 && (
        <details>
          <summary className="cursor-pointer font-medium">
            Deployment history
          </summary>
          <ul className="mt-2 divide-y rounded-lg border">
            {deployments.items.map((d) => (
              <li key={d.id} className="flex flex-wrap items-center gap-2 p-2">
                <Badge variant={deploymentStatusVariant[d.status]}>
                  {statusLabel[d.status]}
                </Badge>
                <span>
                  {d.kind === "rollback" ? "rollback to" : "deploy"} v
                  {d.release_version}
                </span>
                <span className="text-muted-foreground">
                  {new Date(d.created_at).toLocaleString("en")}
                </span>
                {d.error && <span className="text-destructive">{d.error}</span>}
              </li>
            ))}
          </ul>
        </details>
      )}
    </div>
  );
}
