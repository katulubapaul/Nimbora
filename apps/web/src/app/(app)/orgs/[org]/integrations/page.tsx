import type { Metadata } from "next";
import { z } from "zod";

import { ActionForm } from "@/components/form";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { seg } from "@/lib/api/client";
import { githubStatusSchema, installationSchema } from "@/lib/api/schemas";
import { requireOrg, requireUser, unwrap } from "@/lib/api/server";

import { connectGitHub, unlinkInstallation } from "../actions";

export const metadata: Metadata = { title: "Integrations" };

const outcomeMessages: Record<string, string> = {
  connected: "GitHub is connected.",
  "no-access": "Your GitHub account cannot access that installation, so it was not linked.",
  expired: "The connection link expired or was already used. Start again.",
  "already-linked": "That GitHub installation is already linked to another organization.",
  pending: "GitHub is waiting for an organization owner to approve the app. Try again once approved.",
  failed: "Connecting GitHub failed. Try again.",
};

export default async function IntegrationsPage({ params, searchParams }: PageProps<"/orgs/[org]/integrations">) {
  const { org: slug } = await params;
  const query = await searchParams;
  const [{ api }, org] = await Promise.all([requireUser(), requireOrg(slug)]);
  const base = `/api/v1/orgs/${seg(org.slug)}/integrations/github`;
  const status = unwrap(await api.get(base, githubStatusSchema));
  const installations = unwrap(await api.get(`${base}/installations`, z.array(installationSchema)));
  const canWrite = org.permissions.includes("integration:write");
  const outcome = typeof query.github === "string" ? outcomeMessages[query.github] : undefined;

  return (
    <div className="space-y-6">
      {outcome && (
        <p role="status" className="rounded-lg border p-3 text-sm">
          {outcome}
        </p>
      )}
      <Card className="max-w-2xl">
        <CardHeader>
          <div className="flex items-center justify-between gap-2">
            <CardTitle>GitHub</CardTitle>
            <Badge variant={status.enabled ? "secondary" : "outline"}>
              {status.enabled ? "Available" : "Not configured"}
            </Badge>
          </div>
          <CardDescription>
            {status.enabled
              ? "Install the Nimbora GitHub App on the repositories you want to deploy. Nimbora only gets read access to their contents."
              : status.reason}
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-4">
          {installations.length > 0 ? (
            <ul className="divide-y rounded-xl border">
              {installations.map((inst) => (
                <li key={inst.id} className="flex flex-wrap items-center justify-between gap-3 p-3">
                  <div className="text-sm">
                    <p className="font-medium">{inst.account_login}</p>
                    <p className="text-muted-foreground">
                      {inst.account_type} · installation {inst.installation_id}
                    </p>
                  </div>
                  <div className="flex items-center gap-2">
                    <Badge variant={inst.status === "active" ? "secondary" : "destructive"}>{inst.status}</Badge>
                    {canWrite && (
                      <ActionForm
                        inline
                        variant="outline"
                        confirm={`Unlink ${inst.account_login}? Projects using its repositories will stop syncing.`}
                        action={unlinkInstallation.bind(null, org.slug, inst.id)}
                        submitLabel="Unlink"
                      />
                    )}
                  </div>
                </li>
              ))}
            </ul>
          ) : (
            <p className="text-sm text-muted-foreground">No GitHub accounts connected yet.</p>
          )}
          {status.enabled && canWrite && (
            <ActionForm action={connectGitHub.bind(null, org.slug)} submitLabel="Connect GitHub" />
          )}
        </CardContent>
      </Card>
    </div>
  );
}
