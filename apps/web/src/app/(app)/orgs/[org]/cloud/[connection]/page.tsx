import type { Metadata } from "next";
import Link from "next/link";

import { AutoRefresh } from "@/components/auto-refresh";
import { ActionForm, Field } from "@/components/form";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { seg } from "@/lib/api/client";
import { connectionSchema, connectionSetupSchema } from "@/lib/api/schemas";
import { requireOrg, requireUser, unwrap } from "@/lib/api/server";

import { deleteConnection, setConnectionRole, verifyConnection } from "../../actions";
import { Networks } from "./networks";
import { connectionStatusLabel, connectionStatusVariant } from "../status";

export const metadata: Metadata = { title: "AWS connection" };

function Code({ children, label }: { children: string; label: string }) {
  return (
    <pre aria-label={label} className="overflow-x-auto whitespace-pre-wrap break-all rounded-lg border bg-muted/40 p-3 font-mono text-xs">
      {children}
    </pre>
  );
}

export default async function ConnectionPage({ params }: PageProps<"/orgs/[org]/cloud/[connection]">) {
  const { org: slug, connection: id } = await params;
  const [{ api, me }, org] = await Promise.all([requireUser(), requireOrg(slug)]);
  const base = `/api/v1/orgs/${seg(org.slug)}/cloud/connections/${seg(id)}`;
  const [c, setup] = await Promise.all([
    api.get(base, connectionSchema).then(unwrap),
    api.get(`${base}/setup`, connectionSetupSchema).then(unwrap),
  ]);
  const canWrite = org.permissions.includes("cloud:write");
  const advanced = me.ui_mode === "advanced";

  return (
    <div className="space-y-6">
      <AutoRefresh active={c.status === "verifying"} />
      <div className="space-y-1">
        <p className="text-xs text-muted-foreground">
          <Link href={`/orgs/${org.slug}/cloud`} className="hover:underline">
            Cloud
          </Link>{" "}
          /
        </p>
        <h2 className="flex items-center gap-2 font-heading text-xl font-semibold">
          {c.name}
          <Badge variant={connectionStatusVariant[c.status]}>{connectionStatusLabel[c.status]}</Badge>
        </h2>
        <p className="text-sm text-muted-foreground">
          {c.status === "verified" && c.verified_at
            ? `Nimbora can reach AWS account ${c.account_id}. Last checked ${new Date(c.last_checked_at ?? c.verified_at).toLocaleString("en")}.`
            : `Default region ${c.default_region}.`}
          {c.status === "verified" && !c.infra_ready && " The role is from an older template: update the stack to manage infrastructure."}
        </p>
        {c.status === "failed" && c.last_error && (
          <p role="alert" className="rounded-lg border border-destructive/40 p-3 text-sm text-destructive">
            {c.last_error}
          </p>
        )}
      </div>

      <Card>
        <CardHeader>
          <CardTitle>1. Create the role in your AWS account</CardTitle>
          <CardDescription>
            The role trusts only Nimbora ({setup.principal_arn}) and only with this connection&apos;s
            external ID. It can manage only resources Nimbora created (tagged or named nimbora): networks,
            apps on ECS, PostgreSQL databases, static sites, and the bucket that holds Nimbora&apos;s
            infrastructure state. New Nimbora versions may ask you to update the stack.
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-3 text-sm">
          <p>
            <a
              href={`/orgs/${org.slug}/cloud/${c.id}/template`}
              className="font-medium underline underline-offset-4"
              download="nimbora-access.json"
            >
              Download the CloudFormation template
            </a>{" "}
            (nimbora-access.json), then run with the AWS CLI:
          </p>
          <Code label="Commands">{setup.commands.join("\n\n")}</Code>
          <details>
            <summary className="cursor-pointer font-medium">Creating the role by hand instead</summary>
            <div className="mt-2 space-y-2">
              <p>
                In IAM, create a role named <span className="font-mono">{setup.role_name}</span> with
                this trust policy and no permission policies:
              </p>
              <Code label="Trust policy">{JSON.stringify(setup.trust_policy, null, 2)}</Code>
            </div>
          </details>
          <p className="text-muted-foreground">
            External ID: <span className="font-mono">{setup.external_id}</span>
            {advanced && ` · template ${setup.template_version}`}
          </p>
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>2. Tell Nimbora the role ARN</CardTitle>
          <CardDescription>The second command prints it. Changing it requires verifying again.</CardDescription>
        </CardHeader>
        <CardContent>
          {canWrite ? (
            <ActionForm action={setConnectionRole.bind(null, org.slug, c.id)} submitLabel="Save role ARN">
              <Field
                name="role_arn"
                label="Role ARN"
                defaultValue={c.role_arn ?? ""}
                placeholder="arn:aws:iam::123456789012:role/NimboraAccess-…"
                required
              />
            </ActionForm>
          ) : (
            <p className="font-mono text-sm">{c.role_arn ?? "Not added yet."}</p>
          )}
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>3. Verify</CardTitle>
          <CardDescription>
            Nimbora assumes the role with the external ID, checks the account, and confirms the role
            refuses requests without the external ID.
          </CardDescription>
        </CardHeader>
        <CardContent>
          {canWrite && c.role_arn && c.status !== "verifying" ? (
            <ActionForm
              action={verifyConnection.bind(null, org.slug, c.id)}
              submitLabel={c.status === "verified" ? "Verify again" : "Verify connection"}
            />
          ) : (
            <p className="text-sm text-muted-foreground">
              {c.status === "verifying"
                ? "Verifying…"
                : c.role_arn
                  ? "An admin or owner can verify this connection."
                  : "Add the role ARN first."}
            </p>
          )}
        </CardContent>
      </Card>

      <Networks api={api} org={org} connection={c} />

      {canWrite && (
        <Card className="max-w-md border-destructive/40">
          <CardHeader>
            <CardTitle>Remove connection</CardTitle>
            <CardDescription>
              Nimbora forgets this account. Delete the CloudFormation stack in AWS to remove the role.
            </CardDescription>
          </CardHeader>
          <CardContent>
            <ActionForm
              variant="destructive"
              confirm={`Remove the AWS connection ${c.name}?`}
              action={deleteConnection.bind(null, org.slug, c.id)}
              submitLabel="Remove connection"
            />
          </CardContent>
        </Card>
      )}
    </div>
  );
}
