import { AutoRefresh } from "@/components/auto-refresh";
import { ActionForm, CheckboxGroup, Field, SelectField } from "@/components/form";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import type { ApiClient } from "@/lib/api/client";
import { seg } from "@/lib/api/client";
import {
  detectionSchema,
  pageSchema,
  runtimes,
  services,
  type Detection,
  type Org,
  type SpecFields,
} from "@/lib/api/schemas";
import { unwrap } from "@/lib/api/server";

import { confirmSpec, requestDetection } from "../../actions";

const statusVariant = {
  pending: "outline",
  running: "outline",
  succeeded: "secondary",
  failed: "destructive",
} as const;

function SpecForm({ org, project, detection }: { org: Org; project: string; detection: Detection }) {
  const base: Partial<SpecFields> = detection.confirmed_spec ?? detection.result ?? {};
  const value = (v: string | number | null | undefined) => (v === null || v === undefined ? "" : String(v));
  return (
    <ActionForm
      action={confirmSpec.bind(null, org.slug, project, detection.id)}
      submitLabel={detection.confirmed_spec ? "Update confirmed settings" : "Confirm settings"}
    >
      <div className="grid gap-4 sm:grid-cols-2">
        <SelectField
          name="runtime"
          label="Runtime"
          defaultValue={value(base.runtime) || "node"}
          options={runtimes.map((r) => ({ value: r, label: r }))}
        />
        <Field name="framework" label="Framework" defaultValue={value(base.framework)} />
        <Field name="runtime_version" label="Runtime version" defaultValue={value(base.runtime_version)} />
        <Field name="package_manager" label="Package manager" defaultValue={value(base.package_manager)} />
        <Field name="install_command" label="Install command" defaultValue={value(base.install_command)} />
        <Field name="build_command" label="Build command" defaultValue={value(base.build_command)} />
        <Field name="start_command" label="Start command" defaultValue={value(base.start_command)} />
        <Field name="port" label="Port" type="number" defaultValue={value(base.port)} />
        <Field name="output_directory" label="Static output directory" defaultValue={value(base.output_directory)} />
        <Field name="dockerfile" label="Dockerfile" defaultValue={value(base.dockerfile)} />
      </div>
      <CheckboxGroup
        name="services"
        legend="Services the app needs"
        options={services.map((s) => ({ value: s, label: s }))}
        defaultValues={base.services ?? []}
      />
      <Field
        name="env_vars"
        label="Environment variable names"
        defaultValue={(base.env_vars ?? []).join(", ")}
        hint="Names only. Set values and secrets per environment under Variables and secrets."
      />
    </ActionForm>
  );
}

export async function DetectionSection({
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
  const page = unwrap(
    await api.get(
      `/api/v1/orgs/${seg(org.slug)}/projects/${seg(projectSlug)}/detections`,
      pageSchema(detectionSchema),
      { query: { limit: 5 } },
    ),
  );
  const latest = page.items[0];
  const active = page.items.some((d) => d.status === "pending" || d.status === "running");
  const canWrite = org.permissions.includes("project:write");
  const spec = latest?.result;

  return (
    <Card>
      <CardHeader>
        <CardTitle>App detection</CardTitle>
        <CardDescription>
          Nimbora reads manifest files (package.json, pyproject.toml, go.mod, Dockerfile…) to work out
          how to build and run the app. It never runs repository code during analysis.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-5">
        <AutoRefresh active={active} />
        {canWrite && !active && (
          <ActionForm action={requestDetection.bind(null, org.slug, projectSlug)} submitLabel="Analyze source" />
        )}
        {latest ? (
          <div className="space-y-4">
            <div className="flex flex-wrap items-center gap-2 text-sm">
              <Badge variant={statusVariant[latest.status]}>{latest.status}</Badge>
              <span className="text-muted-foreground">
                {new Date(latest.created_at).toLocaleString("en")}
                {latest.snapshot?.commit_sha ? ` · commit ${latest.snapshot.commit_sha.slice(0, 7)}` : ""}
              </span>
              {spec && <Badge variant="outline">confidence: {spec.confidence}</Badge>}
              {latest.confirmed_at && <Badge variant="secondary">confirmed</Badge>}
            </div>
            {latest.error && (
              <p role="alert" className="text-sm text-destructive">
                {latest.error}
              </p>
            )}
            {spec && (
              <>
                <dl className="grid gap-x-6 gap-y-1 text-sm sm:grid-cols-[max-content_1fr]">
                  {[
                    ["Runtime", spec.runtime],
                    ["Framework", spec.framework],
                    ["Start", spec.start_command],
                    ["Build", spec.build_command],
                    ["Port", spec.port],
                    ["Services", spec.services.join(", ")],
                  ].map(([k, v]) => (
                    <div key={String(k)} className="contents">
                      <dt className="text-muted-foreground">{k}</dt>
                      <dd className="font-mono text-xs leading-5">{v || "—"}</dd>
                    </div>
                  ))}
                </dl>
                {spec.warnings.length > 0 && (
                  <ul className="list-disc space-y-1 pl-5 text-sm text-amber-700 dark:text-amber-400">
                    {spec.warnings.map((w) => (
                      <li key={w}>{w}</li>
                    ))}
                  </ul>
                )}
                {advanced && spec.evidence.length > 0 && (
                  <details className="text-sm">
                    <summary className="cursor-pointer text-muted-foreground">Evidence ({spec.evidence.length})</summary>
                    <ul className="mt-2 space-y-1">
                      {spec.evidence.map((e, i) => (
                        <li key={`${e.file}-${i}`}>
                          <code className="text-xs">{e.file}</code>: {e.reason}
                        </li>
                      ))}
                    </ul>
                  </details>
                )}
                {canWrite && latest.status === "succeeded" && (
                  <details open className="rounded-lg border p-3">
                    <summary className="cursor-pointer text-sm font-medium">Review and confirm</summary>
                    <div className="pt-4">
                      <SpecForm org={org} project={projectSlug} detection={latest} />
                    </div>
                  </details>
                )}
              </>
            )}
          </div>
        ) : (
          <p className="text-sm text-muted-foreground">No analysis yet.</p>
        )}
      </CardContent>
    </Card>
  );
}
