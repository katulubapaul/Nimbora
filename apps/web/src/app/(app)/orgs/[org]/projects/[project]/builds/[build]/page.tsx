import type { Metadata } from "next";
import Link from "next/link";

import { AutoRefresh } from "@/components/auto-refresh";
import { ExplainSection } from "@/components/explain-section";
import { ActionForm } from "@/components/form";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { seg } from "@/lib/api/client";
import { buildLogSchema, buildSchema, scanSchema, scansSchema } from "@/lib/api/schemas";
import { requireOrg, requireUser, unwrap } from "@/lib/api/server";

import { cancelBuild, rescanBuild } from "../../../../actions";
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

  const projectBase = `/api/v1/orgs/${seg(org.slug)}/projects/${seg(project)}`;
  const [scanning, scanResult] = await Promise.all([
    api.get(`${projectBase}/scans`, scansSchema).then((r) => r.ok && r.data.enabled),
    api.get(`${base}/scan`, scanSchema),
  ]);
  const scan = scanResult.ok ? scanResult.data : null;
  const scanActive = scan?.status === "queued" || scan?.status === "running";
  const active = build.status === "queued" || build.status === "running" || scanActive;
  const canWrite = org.permissions.includes("project:write");
  const canScan = org.permissions.includes("deployment:write");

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
          {build.status === "failed" && (
            <ExplainSection api={api} org={org} project={project} target="builds" id={build.id} />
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
      {build.status === "succeeded" && (
        <section aria-labelledby="scan-heading" className="space-y-2">
          <h2 id="scan-heading" className="font-heading text-lg font-semibold">
            Vulnerabilities
          </h2>
          {!scanning ? (
            <p className="text-sm text-muted-foreground">Image scanning is off on this instance (NIMBORA_TRIVY_PATH).</p>
          ) : !scan ? (
            <p className="text-sm text-muted-foreground">Not scanned yet.</p>
          ) : scanActive ? (
            <p className="text-sm text-muted-foreground">Scanning the image…</p>
          ) : scan.status === "failed" ? (
            <p className="text-sm text-destructive" role="alert">
              The scan failed: {scan.error}
            </p>
          ) : (
            <div className="space-y-2 text-sm">
              <p>
                <span className={scan.critical ? "font-medium text-destructive" : ""}>{scan.critical} critical</span>,{" "}
                {scan.high} high, {scan.medium} medium, {scan.low} low
                {scan.unknown ? `, ${scan.unknown} unknown` : ""}.{" "}
                <span className="text-muted-foreground">
                  Scanned {scan.finished_at?.replace("T", " ").slice(0, 16)} UTC with Trivy {scan.scanner_version ?? ""}
                  {scan.db_updated_at ? ` (database from ${scan.db_updated_at.slice(0, 10)})` : ""}.
                </span>
              </p>
              {scan.findings.length > 0 && (
                <div className="max-h-[28rem] overflow-auto rounded-xl border">
                  <table className="w-full text-left text-xs">
                    <thead className="sticky top-0 bg-muted text-muted-foreground">
                      <tr>
                        <th className="p-2 font-medium">Severity</th>
                        <th className="p-2 font-medium">Vulnerability</th>
                        <th className="p-2 font-medium">Package</th>
                        <th className="p-2 font-medium">Installed</th>
                        <th className="p-2 font-medium">Fixed in</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y">
                      {scan.findings.map((f) => (
                        <tr key={`${f.id}-${f.package}-${f.installed}`} className="align-top">
                          <td className="p-2">
                            <Badge variant={f.severity === "critical" ? "destructive" : "outline"}>{f.severity}</Badge>
                          </td>
                          <td className="p-2">
                            {f.url?.startsWith("https://") ? (
                              <a href={f.url} target="_blank" rel="noreferrer" className="font-mono underline">
                                {f.id}
                              </a>
                            ) : (
                              <span className="font-mono">{f.id}</span>
                            )}
                            {f.title && <p className="text-muted-foreground">{f.title}</p>}
                          </td>
                          <td className="p-2 font-mono">{f.package}</td>
                          <td className="p-2 font-mono">{f.installed}</td>
                          <td className="p-2 font-mono">{f.fixed ?? "no fix yet"}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
              {scan.findings_total > scan.findings.length && (
                <p className="text-xs text-muted-foreground">
                  Showing the {scan.findings.length} most severe of {scan.findings_total}.
                </p>
              )}
            </div>
          )}
          {scanning && canScan && !scanActive && (
            <ActionForm inline variant="outline" action={rescanBuild.bind(null, org.slug, project, build.id)} submitLabel={scan ? "Scan again" : "Scan now"} />
          )}
        </section>
      )}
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
