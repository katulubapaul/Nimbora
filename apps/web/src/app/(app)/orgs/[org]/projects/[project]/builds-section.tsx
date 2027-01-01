import Link from "next/link";

import { AutoRefresh } from "@/components/auto-refresh";
import { ActionForm } from "@/components/form";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import type { ApiClient } from "@/lib/api/client";
import { seg } from "@/lib/api/client";
import { ScanBadge } from "@/components/scan-badge";
import { buildSchema, buildsStatusSchema, pageSchema, scansSchema, type Build, type Org } from "@/lib/api/schemas";
import { unwrap } from "@/lib/api/server";

import { startBuild } from "../../actions";

export const buildStatusVariant = {
  queued: "outline",
  running: "outline",
  succeeded: "secondary",
  failed: "destructive",
  canceled: "outline",
} as const;

export function duration(build: Build): string | null {
  if (!build.started_at) return null;
  const end = build.finished_at ? new Date(build.finished_at) : new Date();
  const seconds = Math.max(0, Math.round((end.getTime() - new Date(build.started_at).getTime()) / 1000));
  return seconds < 60 ? `${seconds}s` : `${Math.floor(seconds / 60)}m ${seconds % 60}s`;
}

export async function BuildsSection({
  api,
  org,
  projectSlug,
  hasConfirmedSpec,
}: {
  api: ApiClient;
  org: Org;
  projectSlug: string;
  hasConfirmedSpec: boolean;
}) {
  const status = unwrap(await api.get(`/api/v1/orgs/${seg(org.slug)}/builds-status`, buildsStatusSchema));
  const builds = unwrap(
    await api.get(`/api/v1/orgs/${seg(org.slug)}/projects/${seg(projectSlug)}/builds`, pageSchema(buildSchema), {
      query: { limit: 8 },
    }),
  );
  const scans = await api
    .get(`/api/v1/orgs/${seg(org.slug)}/projects/${seg(projectSlug)}/scans`, scansSchema)
    .then((r) => (r.ok ? r.data : { enabled: false, scans: [] }));
  const scanOf = new Map(scans.scans.map((s) => [s.build_id, s]));
  const active =
    builds.items.some((b) => b.status === "queued" || b.status === "running") ||
    scans.scans.some((s) => s.status === "queued" || s.status === "running");
  const canWrite = org.permissions.includes("project:write");

  return (
    <Card>
      <CardHeader>
        <CardTitle>Builds</CardTitle>
        <CardDescription>
          Container images built from the confirmed settings in an isolated builder. Pushes to the
          tracked branch build automatically. Deploy a successful build from an environment below.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-4">
        <AutoRefresh active={active} />
        {!status.enabled ? (
          <p className="text-sm text-muted-foreground">{status.reason}</p>
        ) : !hasConfirmedSpec ? (
          <p className="text-sm text-muted-foreground">Analyze the source and confirm its settings to enable builds.</p>
        ) : (
          canWrite && <ActionForm action={startBuild.bind(null, org.slug, projectSlug)} submitLabel="Build now" />
        )}
        {builds.items.length > 0 ? (
          <ul className="divide-y rounded-xl border">
            {builds.items.map((b) => (
              <li key={b.id}>
                <Link
                  href={`/orgs/${org.slug}/projects/${projectSlug}/builds/${b.id}`}
                  className="flex flex-wrap items-center justify-between gap-3 p-3 text-sm hover:bg-muted/40"
                >
                  <span className="flex items-center gap-2">
                    <Badge variant={buildStatusVariant[b.status]}>{b.status}</Badge>
                    {b.status === "succeeded" && <ScanBadge scan={scanOf.get(b.id)} enabled={scans.enabled} />}
                    <span className="text-muted-foreground">
                      {b.trigger === "push" ? "push" : "manual"}
                      {b.commit_sha ? ` · ${b.commit_sha.slice(0, 7)}` : ""}
                    </span>
                  </span>
                  <span className="text-muted-foreground">
                    {new Date(b.created_at).toLocaleString("en")}
                    {duration(b) ? ` · ${duration(b)}` : ""}
                  </span>
                </Link>
              </li>
            ))}
          </ul>
        ) : (
          <p className="text-sm text-muted-foreground">No builds yet.</p>
        )}
      </CardContent>
    </Card>
  );
}
