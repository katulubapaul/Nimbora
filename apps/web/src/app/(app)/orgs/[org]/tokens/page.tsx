import type { Metadata } from "next";

import { ActionForm, CheckboxGroup, Field } from "@/components/form";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { seg } from "@/lib/api/client";
import { apiTokenSchema, pageSchema } from "@/lib/api/schemas";
import { requireOrg, requireUser, unwrap } from "@/lib/api/server";

import { createToken, revokeToken } from "../actions";

export const metadata: Metadata = { title: "API tokens" };

// Tokens can never hold these, whatever the creator's role (enforced by the API).
// Mirrors TOKEN_SCOPABLE in the API. Approving deployments is reserved for people.
const NOT_SCOPABLE = new Set(["token:write", "token:admin", "owner:manage", "deployment:approve", "cloud:write", "infra:approve"]);

export default async function TokensPage({ params }: PageProps<"/orgs/[org]/tokens">) {
  const { org: slug } = await params;
  const [{ api, me }, org] = await Promise.all([requireUser(), requireOrg(slug)]);
  const tokens = unwrap(
    await api.get(`/api/v1/orgs/${seg(org.slug)}/tokens`, pageSchema(apiTokenSchema), {
      query: { limit: 200 },
    }),
  );
  const scopable = org.permissions.filter((p) => !NOT_SCOPABLE.has(p));
  const seesAll = org.permissions.includes("token:admin");

  return (
    <div className="space-y-8">
      <section className="space-y-3" aria-labelledby="tokens-heading">
        <h2 id="tokens-heading" className="font-heading text-lg font-semibold">
          API tokens
        </h2>
        <p className="text-sm text-muted-foreground">
          Tokens let scripts and CI call the Nimbora API for this organization. A token never has
          more access than its creator&apos;s current role.
          {seesAll ? " You can see everyone's tokens." : " You can see your own tokens."}
        </p>
        {tokens.items.length > 0 ? (
          <ul className="divide-y rounded-xl border">
            {tokens.items.map((t) => {
              const expired = new Date(t.expires_at) <= new Date();
              const status = t.revoked_at ? "Revoked" : expired ? "Expired" : "Active";
              return (
                <li key={t.id} className="flex flex-wrap items-center justify-between gap-3 p-3">
                  <div className="space-y-1 text-sm">
                    <p className="flex items-center gap-2 font-medium">
                      {t.name} <code className="text-xs">{t.token_prefix}…</code>
                      <Badge variant={status === "Active" ? "secondary" : "outline"}>{status}</Badge>
                      {t.user_id === me.id && <Badge variant="outline">yours</Badge>}
                    </p>
                    <p className="text-xs text-muted-foreground">
                      {t.scopes.join(", ")} · expires {new Date(t.expires_at).toLocaleDateString("en")}
                      {t.last_used_at
                        ? ` · last used ${new Date(t.last_used_at).toLocaleString("en")}`
                        : " · never used"}
                    </p>
                  </div>
                  {status === "Active" && (
                    <ActionForm
                      inline
                      variant="destructive"
                      confirm={`Revoke token ${t.name}? Anything using it will stop working.`}
                      action={revokeToken.bind(null, org.slug, t.id)}
                      submitLabel="Revoke"
                    />
                  )}
                </li>
              );
            })}
          </ul>
        ) : (
          <p className="text-sm text-muted-foreground">No tokens yet.</p>
        )}
      </section>

      <Card className="max-w-xl">
        <CardHeader>
          <CardTitle>Create a token</CardTitle>
          <CardDescription>Grant only the permissions the script needs.</CardDescription>
        </CardHeader>
        <CardContent>
          <ActionForm action={createToken.bind(null, org.slug)} submitLabel="Create token">
            <Field name="name" label="Name" placeholder="GitHub Actions" required />
            <Field
              name="expires_in_days"
              label="Expires after (days)"
              type="number"
              defaultValue="90"
              hint="1 to 365 days."
            />
            <CheckboxGroup
              name="scopes"
              legend="Permissions"
              options={scopable.map((p) => ({ value: p, label: p }))}
            />
          </ActionForm>
        </CardContent>
      </Card>
    </div>
  );
}
