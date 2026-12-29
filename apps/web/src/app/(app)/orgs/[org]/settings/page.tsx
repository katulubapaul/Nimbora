import type { Metadata } from "next";
import { notFound } from "next/navigation";

import { ActionForm, Field } from "@/components/form";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { requireOrg } from "@/lib/api/server";

import { updateOrg } from "../actions";

export const metadata: Metadata = { title: "Organization settings" };

export default async function OrgSettingsPage({ params }: PageProps<"/orgs/[org]/settings">) {
  const { org: slug } = await params;
  const org = await requireOrg(slug);
  if (!org.permissions.includes("org:write")) notFound();

  return (
    <Card className="max-w-md">
      <CardHeader>
        <CardTitle>Organization settings</CardTitle>
      </CardHeader>
      <CardContent>
        <ActionForm action={updateOrg.bind(null, org.slug)} submitLabel="Save">
          <Field name="name" label="Name" defaultValue={org.name} required />
          <Field
            name="slug_display"
            label="URL name"
            defaultValue={org.slug}
            readOnly
            hint="URL names cannot be changed."
          />
        </ActionForm>
      </CardContent>
    </Card>
  );
}
