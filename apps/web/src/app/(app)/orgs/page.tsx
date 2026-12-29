import type { Metadata } from "next";
import Link from "next/link";
import { z } from "zod";

import { ActionForm, Field } from "@/components/form";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { orgSchema } from "@/lib/api/schemas";
import { requireUser, unwrap } from "@/lib/api/server";

import { createOrg } from "./actions";

export const metadata: Metadata = { title: "Organizations" };

export default async function OrgsPage() {
  const { api, me } = await requireUser();
  const orgs = unwrap(await api.get("/api/v1/orgs", z.array(orgSchema)));
  const simple = me.ui_mode === "simple";

  return (
    <div className="space-y-8">
      <div>
        <h1 className="font-heading text-2xl font-semibold tracking-tight">Organizations</h1>
        <p className="text-sm text-muted-foreground">
          {simple
            ? "An organization holds your projects and the people who work on them."
            : "Tenancy boundary for projects, members, API tokens, and audit history."}
        </p>
      </div>

      {orgs.length > 0 ? (
        <ul className="grid gap-3 sm:grid-cols-2">
          {orgs.map((org) => (
            <li key={org.id}>
              <Link href={`/orgs/${org.slug}`} className="block rounded-xl focus-visible:ring-3">
                <Card className="h-full transition-colors hover:bg-muted/40">
                  <CardHeader>
                    <div className="flex items-center justify-between gap-2">
                      <CardTitle>{org.name}</CardTitle>
                      <Badge variant="secondary">{org.role}</Badge>
                    </div>
                    <CardDescription>{org.slug}</CardDescription>
                  </CardHeader>
                </Card>
              </Link>
            </li>
          ))}
        </ul>
      ) : (
        <p className="text-sm text-muted-foreground">
          You are not in any organization yet. Create one below, or ask a teammate for an
          invitation link.
        </p>
      )}

      <Card className="max-w-md">
        <CardHeader>
          <CardTitle>Create an organization</CardTitle>
          <CardDescription>You will be its owner.</CardDescription>
        </CardHeader>
        <CardContent>
          <ActionForm action={createOrg} submitLabel="Create organization">
            <Field name="name" label="Name" placeholder="Acme Inc" required />
            <Field
              name="slug"
              label="URL name"
              placeholder="acme"
              hint="Lowercase letters, numbers, and hyphens. Used in links; cannot be changed."
              required
            />
          </ActionForm>
        </CardContent>
      </Card>
    </div>
  );
}
