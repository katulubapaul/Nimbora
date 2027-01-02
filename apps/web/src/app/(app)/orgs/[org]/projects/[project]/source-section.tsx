import Link from "next/link";
import { z } from "zod";

import { ActionForm, Field, SelectField } from "@/components/form";
import { UploadForm } from "@/components/upload-form";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import type { ApiClient } from "@/lib/api/client";
import { seg } from "@/lib/api/client";
import {
  githubStatusSchema,
  installationSchema,
  repositorySchema,
  sourceSchema,
  type Org,
  type Repository,
} from "@/lib/api/schemas";
import { unwrap } from "@/lib/api/server";

import { removeSource, setGitHubSource } from "../../actions";

function formatBytes(n: number): string {
  return n > 1024 * 1024 ? `${(n / 1024 / 1024).toFixed(1)} MiB` : `${Math.max(1, Math.round(n / 1024))} KiB`;
}

export async function SourceSection({
  api,
  org,
  projectSlug,
  advanced,
}: {
  api: ApiClient;
  org: Org;
  projectSlug: string;
  advanced: boolean;
}) {
  const orgBase = `/api/v1/orgs/${seg(org.slug)}`;
  const sourceResult = await api.get(`${orgBase}/projects/${seg(projectSlug)}/source`, sourceSchema);
  const source = sourceResult.ok ? sourceResult.data : null;
  if (!sourceResult.ok && sourceResult.error.status !== 404) unwrap(sourceResult);

  const canWrite = org.permissions.includes("project:write");
  const github = unwrap(await api.get(`${orgBase}/integrations/github`, githubStatusSchema));
  const installations = github.enabled
    ? unwrap(await api.get(`${orgBase}/integrations/github/installations`, z.array(installationSchema))).filter(
        (i) => i.status === "active",
      )
    : [];
  const repoOptions: { value: string; label: string }[] = [];
  const repoErrors: string[] = [];
  if (canWrite) {
    for (const inst of installations) {
      const repos = await api.get(
        `${orgBase}/integrations/github/installations/${seg(inst.id)}/repositories`,
        z.array(repositorySchema),
      );
      if (repos.ok) {
        repoOptions.push(
          ...repos.data.map((r: Repository) => ({
            value: `${inst.id}:${r.id}`,
            label: `${r.full_name}${r.private ? " (private)" : ""}`,
          })),
        );
      } else {
        repoErrors.push(`${inst.account_login}: ${repos.error.message}`);
      }
    }
  }

  return (
    <Card>
      <CardHeader>
        <CardTitle>Source code</CardTitle>
        <CardDescription>
          Where Nimbora gets this project&apos;s code. Analysis only reads it; the code runs only
          inside the isolated builder when you build.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-6">
        {source ? (
          <div className="space-y-2 text-sm">
            <div className="flex flex-wrap items-center gap-2">
              <Badge variant="secondary">{source.kind === "github" ? "GitHub" : "Uploaded archive"}</Badge>
              {source.kind === "github" && (
                <span className="font-medium">
                  {source.repository_full_name} · {source.branch}
                </span>
              )}
              {source.kind === "github" && !source.installation && (
                <Badge variant="destructive">Disconnected: choose an installation again</Badge>
              )}
              {source.root_directory && <span className="text-muted-foreground">in {source.root_directory}/</span>}
            </div>
            {source.last_push_sha && (
              <p className="text-muted-foreground">
                Last push {source.last_push_sha.slice(0, 7)}
                {source.last_push_at ? ` at ${new Date(source.last_push_at).toLocaleString("en")}` : ""}
              </p>
            )}
            {source.latest_snapshot && (
              <p className="text-muted-foreground">
                Latest snapshot: {source.latest_snapshot.original_filename ?? source.latest_snapshot.commit_sha?.slice(0, 7)} ·{" "}
                {formatBytes(source.latest_snapshot.size_bytes)}
                {advanced && <span className="font-mono"> · sha256 {source.latest_snapshot.sha256.slice(0, 16)}…</span>}
              </p>
            )}
            {canWrite && (
              <ActionForm
                inline
                variant="outline"
                confirm="Remove this project's source? Past detections stay in the history."
                action={removeSource.bind(null, org.slug, projectSlug)}
                submitLabel="Remove source"
              />
            )}
          </div>
        ) : (
          <p className="text-sm text-muted-foreground">No source yet.</p>
        )}

        {canWrite && (
          <div className="grid gap-6 md:grid-cols-2">
            <section aria-labelledby="gh-heading" className="space-y-3">
              <h4 id="gh-heading" className="text-sm font-semibold">
                {source ? "Switch to a GitHub repository" : "From GitHub"}
              </h4>
              {!github.enabled ? (
                <p className="text-sm text-muted-foreground">{github.reason}</p>
              ) : installations.length === 0 ? (
                <p className="text-sm text-muted-foreground">
                  Connect GitHub on the{" "}
                  <Link href={`/orgs/${org.slug}/integrations`} className="underline underline-offset-4">
                    Integrations
                  </Link>{" "}
                  page first.
                </p>
              ) : repoOptions.length === 0 ? (
                <p className="text-sm text-muted-foreground">
                  No repositories are shared with Nimbora yet. Add some in the GitHub App settings.
                </p>
              ) : (
                <ActionForm action={setGitHubSource.bind(null, org.slug, projectSlug)} submitLabel="Use repository">
                  <SelectField name="repo" label="Repository" options={repoOptions} />
                  <Field name="branch" label="Branch (optional)" placeholder="default branch" />
                  <Field name="root_directory" label="Root directory (optional)" placeholder="apps/web" />
                </ActionForm>
              )}
              {repoErrors.map((e) => (
                <p key={e} className="text-xs text-destructive">
                  {e}
                </p>
              ))}
            </section>
            <section aria-labelledby="upload-heading" className="space-y-3">
              <h4 id="upload-heading" className="text-sm font-semibold">
                {source ? "Upload a new archive" : "Upload an archive"}
              </h4>
              <UploadForm action={`/orgs/${org.slug}/projects/${projectSlug}/source/upload`} />
            </section>
          </div>
        )}
      </CardContent>
    </Card>
  );
}
