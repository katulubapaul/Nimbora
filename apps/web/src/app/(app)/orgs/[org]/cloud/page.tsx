import type { Metadata } from "next";
import Link from "next/link";

import { ActionForm, Field } from "@/components/form";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { seg } from "@/lib/api/client";
import { cloudStatusSchema, connectionSchema, pageSchema } from "@/lib/api/schemas";
import { requireOrg, requireUser, unwrap } from "@/lib/api/server";

import { createConnection } from "../actions";
import { CostsSection } from "./costs-section";
import { connectionStatusLabel, connectionStatusVariant } from "./status";

export const metadata: Metadata = { title: "Cloud" };

export default async function CloudPage({ params }: PageProps<"/orgs/[org]/cloud">) {
  const { org: slug } = await params;
  const [{ api }, org] = await Promise.all([requireUser(), requireOrg(slug)]);
  const base = `/api/v1/orgs/${seg(org.slug)}/cloud`;
  const status = unwrap(await api.get(`${base}/status`, cloudStatusSchema));
  const connections = unwrap(
    await api.get(`${base}/connections`, pageSchema(connectionSchema), { query: { limit: 100 } }),
  );
  const canWrite = org.permissions.includes("cloud:write");

  return (
    <div className="space-y-6">
      <section aria-labelledby="cloud-heading" className="space-y-3">
        <h2 id="cloud-heading" className="font-heading text-lg font-semibold">
          AWS accounts
        </h2>
        <p className="max-w-2xl text-sm text-muted-foreground">
          Nimbora works in your AWS account through an IAM role you create. It never asks for
          access keys: each time it needs to act, it requests short-lived credentials for that
          role, and the role only works for Nimbora when it presents this connection&apos;s
          external ID. Open an account to plan networks; environments then run on AWS from their project page.
        </p>
        {!status.aws_enabled && <p className="text-sm text-muted-foreground">{status.reason}</p>}
        {connections.items.length > 0 ? (
          <ul className="divide-y rounded-xl border">
            {connections.items.map((c) => (
              <li key={c.id}>
                <Link
                  href={`/orgs/${org.slug}/cloud/${c.id}`}
                  className="flex flex-wrap items-center justify-between gap-3 p-3 text-sm hover:bg-muted/40"
                >
                  <span className="flex items-center gap-2">
                    <span className="font-medium">{c.name}</span>
                    <Badge variant={connectionStatusVariant[c.status]}>{connectionStatusLabel[c.status]}</Badge>
                  </span>
                  <span className="text-muted-foreground">
                    {c.account_id ? `account ${c.account_id}` : "role not added yet"} · {c.default_region}
                  </span>
                </Link>
              </li>
            ))}
          </ul>
        ) : (
          <p className="text-sm text-muted-foreground">No AWS accounts connected yet.</p>
        )}
      </section>

      <CostsSection api={api} org={org} />

      {canWrite && status.aws_enabled && (
        <Card className="max-w-md">
          <CardHeader>
            <CardTitle>Connect an AWS account</CardTitle>
            <CardDescription>Next, you will create the role in AWS from a template.</CardDescription>
          </CardHeader>
          <CardContent>
            <ActionForm action={createConnection.bind(null, org.slug)} submitLabel="Continue">
              <Field name="name" label="Name" placeholder="Production account" required />
              <Field
                name="default_region"
                label="Default region"
                defaultValue="us-east-1"
                hint="Where Nimbora creates resources unless you choose otherwise."
                required
              />
            </ActionForm>
          </CardContent>
        </Card>
      )}
    </div>
  );
}
