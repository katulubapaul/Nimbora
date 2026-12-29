import Link from "next/link";

import { ActionForm, Field } from "@/components/form";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { seg } from "@/lib/api/client";
import { pageSchema, projectSchema } from "@/lib/api/schemas";
import { requireOrg, requireUser, unwrap } from "@/lib/api/server";

import { createProject } from "./actions";

export default async function ProjectsPage({ params }: PageProps<"/orgs/[org]">) {
  const { org: slug } = await params;
  const [{ api, me }, org] = await Promise.all([requireUser(), requireOrg(slug)]);
  const projects = unwrap(
    await api.get(`/api/v1/orgs/${seg(org.slug)}/projects`, pageSchema(projectSchema), {
      query: { limit: 200 },
    }),
  );
  const canCreate = org.permissions.includes("project:write");

  return (
    <div className="space-y-8">
      <section aria-labelledby="projects-heading" className="space-y-3">
        <h2 id="projects-heading" className="font-heading text-lg font-semibold">
          Projects
        </h2>
        {projects.items.length > 0 ? (
          <ul className="grid gap-3 sm:grid-cols-2">
            {projects.items.map((p) => (
              <li key={p.id}>
                <Link href={`/orgs/${org.slug}/projects/${p.slug}`} className="block rounded-xl">
                  <Card className="h-full transition-colors hover:bg-muted/40">
                    <CardHeader>
                      <CardTitle>{p.name}</CardTitle>
                      <CardDescription>{p.description ?? p.slug}</CardDescription>
                    </CardHeader>
                  </Card>
                </Link>
              </li>
            ))}
          </ul>
        ) : (
          <p className="text-sm text-muted-foreground">No projects yet.</p>
        )}
        {projects.next_cursor && (
          <p className="text-xs text-muted-foreground">Showing the first 200 projects.</p>
        )}
      </section>

      {canCreate && (
        <Card className="max-w-md">
          <CardHeader>
            <CardTitle>New project</CardTitle>
            <CardDescription>
              {me.ui_mode === "simple"
                ? "A project is one app or service, such as your website or API."
                : "Groups environments (and, from Phase 3, source, builds, and releases)."}
            </CardDescription>
          </CardHeader>
          <CardContent>
            <ActionForm action={createProject.bind(null, org.slug)} submitLabel="Create project">
              <Field name="name" label="Name" placeholder="Website" required />
              <Field name="slug" label="URL name" placeholder="website" required />
              <Field name="description" label="Description (optional)" />
            </ActionForm>
          </CardContent>
        </Card>
      )}
    </div>
  );
}
