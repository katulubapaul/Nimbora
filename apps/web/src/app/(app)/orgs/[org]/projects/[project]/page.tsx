import { ActionForm, CheckboxField, Field, SelectField } from "@/components/form";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { seg } from "@/lib/api/client";
import {
  buildSchema,
  detectionSchema,
  environmentKinds,
  environmentSchema,
  pageSchema,
  projectSchema,
} from "@/lib/api/schemas";
import { requireOrg, requireUser, unwrap } from "@/lib/api/server";

import { BuildsSection } from "./builds-section";
import { DetectionSection } from "./detection-section";
import { EnvironmentDeployments } from "./environment-card";
import { SourceSection } from "./source-section";
import {
  createEnvironment,
  deleteEnvironment,
  deleteProject,
  setBlockCritical,
  setEnvironmentProtection,
} from "../../actions";

const kindLabels: Record<(typeof environmentKinds)[number], string> = {
  production: "Production",
  staging: "Staging",
  preview: "Preview",
  development: "Development",
};

export default async function ProjectPage({ params }: PageProps<"/orgs/[org]/projects/[project]">) {
  const { org: orgSlug, project: projectSlug } = await params;
  const [{ api, me }, org] = await Promise.all([requireUser(), requireOrg(orgSlug)]);
  const base = `/api/v1/orgs/${seg(org.slug)}/projects/${seg(projectSlug)}`;
  const project = unwrap(await api.get(base, projectSchema));
  const envs = unwrap(
    await api.get(`${base}/environments`, pageSchema(environmentSchema), { query: { limit: 200 } }),
  );
  const advanced = me.ui_mode === "advanced";
  const confirmed = unwrap(
    await api.get(`${base}/detections`, pageSchema(detectionSchema), { query: { limit: 50 } }),
  );
  const succeeded = unwrap(
    await api.get(`${base}/builds`, pageSchema(buildSchema), { query: { limit: 50 } }),
  ).items.filter((b) => b.status === "succeeded" && b.image_digest !== null);
  const canWriteEnv = org.permissions.includes("environment:write");
  const canDelete = org.permissions.includes("project:delete");

  return (
    <div className="space-y-8">
      <div className="space-y-1">
        <h2 className="font-heading text-xl font-semibold">{project.name}</h2>
        {project.description && <p className="text-sm text-muted-foreground">{project.description}</p>}
        {advanced && (
          <p className="font-mono text-xs text-muted-foreground">
            id {project.id} · slug {project.slug} · created {new Date(project.created_at).toISOString()}
          </p>
        )}
      </div>

      <SourceSection api={api} org={org} projectSlug={project.slug} advanced={advanced} />
      <DetectionSection api={api} org={org} projectSlug={project.slug} advanced={advanced} />
      <BuildsSection
        api={api}
        org={org}
        projectSlug={project.slug}
        hasConfirmedSpec={confirmed.items.some((d) => d.confirmed_at !== null)}
      />

      <section aria-labelledby="envs-heading" className="space-y-3">
        <h3 id="envs-heading" className="font-heading text-lg font-semibold">
          Environments
        </h3>
        <p className="text-sm text-muted-foreground">
          Each environment runs one release of a successful build. Deploying to a protected
          environment waits for another admin to approve it.
        </p>
        {envs.items.length > 0 ? (
          <ul className="divide-y rounded-xl border">
            {envs.items.map((env) => (
              <li key={env.id} className="space-y-3 p-3">
                <div className="flex flex-wrap items-center justify-between gap-3">
                  <div className="flex items-center gap-2">
                    <span className="font-medium">{env.name}</span>
                    <Badge variant="outline">{kindLabels[env.kind]}</Badge>
                    {env.protected && <Badge variant="secondary">Protected</Badge>}
                    {env.block_critical && <Badge variant="secondary">Blocks critical vulnerabilities</Badge>}
                    {advanced && <span className="font-mono text-xs text-muted-foreground">{env.id}</span>}
                  </div>
                  <div className="flex gap-2">
                  {canWriteEnv && (
                    <ActionForm
                      inline
                      variant="outline"
                      action={setEnvironmentProtection.bind(
                        null, org.slug, project.slug, env.name, !env.protected,
                      )}
                      submitLabel={env.protected ? "Unprotect" : "Protect"}
                    />
                  )}
                  {canWriteEnv && (
                    <ActionForm
                      inline
                      variant="outline"
                      action={setBlockCritical.bind(null, org.slug, project.slug, env.name, !env.block_critical)}
                      submitLabel={env.block_critical ? "Allow critical vulnerabilities" : "Block critical vulnerabilities"}
                    />
                  )}
                  {canDelete && (
                    <ActionForm
                      inline
                      variant="destructive"
                      confirm={`Delete environment ${env.name}? Its running app is stopped and removed.`}
                      action={deleteEnvironment.bind(null, org.slug, project.slug, env.name)}
                      submitLabel="Delete"
                    />
                  )}
                  </div>
                </div>
                <EnvironmentDeployments
                  api={api}
                  org={org}
                  projectSlug={project.slug}
                  env={env}
                  builds={succeeded}
                  userId={me.id}
                  advanced={advanced}
                />
              </li>
            ))}
          </ul>
        ) : (
          <p className="text-sm text-muted-foreground">No environments yet.</p>
        )}
      </section>

      {canWriteEnv && (
        <Card className="max-w-md">
          <CardHeader>
            <CardTitle>Add an environment</CardTitle>
            <CardDescription>
              Deployments to a protected environment need approval from another admin or owner.
            </CardDescription>
          </CardHeader>
          <CardContent>
            <ActionForm
              action={createEnvironment.bind(null, org.slug, project.slug)}
              submitLabel="Add environment"
            >
              <Field name="name" label="Name" placeholder="production" required />
              <SelectField
                name="kind"
                label="Kind"
                defaultValue="production"
                options={environmentKinds.map((k) => ({ value: k, label: kindLabels[k] }))}
              />
              <CheckboxField name="protected" label="Protected" />
            </ActionForm>
          </CardContent>
        </Card>
      )}

      {canDelete && (
        <Card className="max-w-md border-destructive/40">
          <CardHeader>
            <CardTitle>Delete project</CardTitle>
            <CardDescription>Removes the project and all of its environments.</CardDescription>
          </CardHeader>
          <CardContent>
            <ActionForm
              variant="destructive"
              confirm={`Delete project ${project.name} and all its environments?`}
              action={deleteProject.bind(null, org.slug, project.slug)}
              submitLabel="Delete project"
            />
          </CardContent>
        </Card>
      )}
    </div>
  );
}
