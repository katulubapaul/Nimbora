import type { Metadata } from "next";
import Link from "next/link";

import { AutoRefresh } from "@/components/auto-refresh";
import { ActionForm } from "@/components/form";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { seg } from "@/lib/api/client";
import { buildLogSchema, buildSchema } from "@/lib/api/schemas";
import { requireOrg, requireUser, unwrap } from "@/lib/api/server";

import { cancelBuild } from "../../../../actions";
import { buildStatusVariant, duration } from "../../builds-section";

export const metadata: Metadata = { title: "Build" };

const MAX_LOG_PAGES = 8; // 2 MiB shown in the page; the API caps stored logs separately

export default async function BuildPage({ params }: PageProps<"/orgs/[org]/projects/[project]/builds/[build]">) {
  const { org: orgSlug, project, build: buildId } = await params;
  const [{ api }, org] = await Promise.all([requireUser(), requireOrg(orgSlug)]);
  const base = `/api/v1/orgs/${seg(org.slug)}/projects/${seg(project)}/builds/${seg(buildId)}`;
  const build = unwrap(await api.get(base, buildSchema));

  let log = "";
  let offset = 0;
  for (let i = 0; i < MAX_LOG_PAGES; i++) {
    const page = unwrap(await api.get(`${base}/logs`, buildLogSchema, { query: { offset } }));
    log += page.content;
    if (page.next_offset === offset) break;
    offset = page.next_offset;
  }

  const active = build.status === "queued" || build.status === "running";
  const canWrite = org.permissions.includes("project:write");

  return (
    <div className="space-y-6">
      <p className="text-sm">
        <Link href={`/orgs/${org.slug}/projects/${project}`} className="text-muted-foreground hover:underline">
          ← Back to project
        </Link>
      </p>
      <Card>
        <CardHeader>
          <div className="flex flex-wrap items-center justify-between gap-2">
            <CardTitle>Build {build.id.slice(-8)}</CardTitle>
            <Badge variant={buildStatusVariant[build.status]}>{build.status}</Badge>
          </div>
          <CardDescription>
            {build.trigger === "push" ? "Triggered by a push" : "Started manually"}
            {build.commit_sha ? ` · commit ${build.commit_sha.slice(0, 7)}` : ""}
            {duration(build) ? ` · ${duration(build)}` : ""}
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-3 text-sm">
          <AutoRefresh active={active} />
          <dl className="grid gap-x-6 gap-y-1 sm:grid-cols-[max-content_1fr]">
            <dt className="text-muted-foreground">Image</dt>
            <dd className="break-all font-mono text-xs">{build.image_ref}</dd>
            <dt className="text-muted-foreground">Digest</dt>
            <dd className="break-all font-mono text-xs">{build.image_digest ?? "—"}</dd>
            <dt className="text-muted-foreground">Runtime</dt>
            <dd>
              {build.spec.runtime}
              {build.spec.framework ? ` (${build.spec.framework})` : ""}
            </dd>
          </dl>
          {build.error && (
            <p role="alert" className="text-destructive">
              {build.error}
            </p>
          )}
          {active && canWrite && (
            <ActionForm
              variant="destructive"
              confirm="Cancel this build?"
              action={cancelBuild.bind(null, org.slug, project, build.id)}
              submitLabel="Cancel build"
            />
          )}
        </CardContent>
      </Card>
      <section aria-labelledby="log-heading" className="space-y-2">
        <h2 id="log-heading" className="font-heading text-lg font-semibold">
          Log
        </h2>
        <pre
          className="max-h-[32rem] overflow-auto rounded-xl border bg-muted/40 p-3 font-mono text-xs leading-5 whitespace-pre-wrap"
          tabIndex={0}
          aria-label="Build log"
        >
          {log || (active ? "Waiting for output…" : "No output.")}
        </pre>
      </section>
    </div>
  );
}
