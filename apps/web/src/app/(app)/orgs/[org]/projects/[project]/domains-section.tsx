import { AutoRefresh } from "@/components/auto-refresh";
import { ActionForm, Field } from "@/components/form";
import { Badge } from "@/components/ui/badge";
import type { ApiClient } from "@/lib/api/client";
import { seg } from "@/lib/api/client";
import { domainsSchema, type Domains, type Environment, type Org } from "@/lib/api/schemas";

import { addDomain, planDomains, removeDomain, retryCertificate } from "../../actions";

const statusLabel: Record<Domains["domains"][number]["status"], string> = {
  live: "live (HTTPS)",
  requesting: "requesting certificate",
  validating: "waiting for DNS validation",
  ready: "certificate issued",
  failed: "certificate failed",
  removing: "removed, still attached",
};

const statusVariant = {
  live: "secondary",
  requesting: "outline",
  validating: "outline",
  ready: "outline",
  failed: "destructive",
  removing: "outline",
} as const;

/** Custom domains for environments on AWS: the names, their state, and the DNS records to add. */
export async function EnvironmentDomains({
  api,
  org,
  projectSlug,
  env,
}: {
  api: ApiClient;
  org: Org;
  projectSlug: string;
  env: Environment;
}) {
  const path = `/api/v1/orgs/${seg(org.slug)}/projects/${seg(projectSlug)}/environments/${seg(env.name)}/domains`;
  const result = await api.get(path, domainsSchema);
  if (!result.ok || result.data.target === "local") return null;
  const d = result.data;
  const canWrite = org.permissions.includes("infra:write");
  const validation = d.records.filter((r) => r.purpose === "validation");
  const traffic = d.records.filter((r) => r.purpose === "traffic");
  const waiting = d.domains.some((x) => x.status === "requesting" || x.status === "validating");

  return (
    <details open={d.domains.length > 0}>
      <summary className="cursor-pointer font-medium">Custom domains ({d.domains.length})</summary>
      <div className="mt-2 space-y-3">
        <AutoRefresh active={waiting} intervalMs={15000} />
        <p className="text-muted-foreground">
          Serve this environment at your own domain over HTTPS. Nimbora requests a free certificate from AWS
          Certificate Manager; you add the DNS records it shows at your DNS provider.
        </p>
        {!d.supported && d.reason && <p className="text-muted-foreground">{d.reason}</p>}

        {d.domains.length > 0 && (
          <ul className="divide-y rounded-lg border">
            {d.domains.map((x) => (
              <li key={x.hostname} className="flex flex-wrap items-center justify-between gap-2 p-2">
                <span className="flex flex-wrap items-center gap-2">
                  {x.https_url ? (
                    <a href={x.https_url} className="font-mono text-xs underline" target="_blank" rel="noreferrer">
                      {x.hostname}
                    </a>
                  ) : (
                    <code className="font-mono text-xs">{x.hostname}</code>
                  )}
                  <Badge variant={statusVariant[x.status]}>{statusLabel[x.status]}</Badge>
                </span>
                {canWrite && x.status !== "removing" && (
                  <ActionForm
                    inline
                    variant="outline"
                    confirm={`Remove ${x.hostname} from ${env.name}? It keeps working until you plan the domains.`}
                    action={removeDomain.bind(null, org.slug, projectSlug, env.name, x.hostname)}
                    submitLabel="Remove"
                  />
                )}
              </li>
            ))}
          </ul>
        )}

        {d.certificate?.status === "failed" && (
          <div className="space-y-2" role="alert">
            <p className="text-destructive">
              AWS could not issue the certificate{d.certificate.error ? `: ${d.certificate.error}` : "."}
            </p>
            {canWrite && (
              <ActionForm
                inline
                variant="outline"
                action={retryCertificate.bind(null, org.slug, projectSlug, env.name)}
                submitLabel="Request again"
              />
            )}
          </div>
        )}

        {(validation.length > 0 || traffic.length > 0) && (
          <div className="space-y-2">
            <h5 className="font-medium">DNS records to create</h5>
            <div className="overflow-x-auto rounded-lg border">
              <table className="w-full text-left text-xs">
                <thead className="bg-muted/50">
                  <tr>
                    <th className="p-2 font-medium">For</th>
                    <th className="p-2 font-medium">Type</th>
                    <th className="p-2 font-medium">Name</th>
                    <th className="p-2 font-medium">Value</th>
                  </tr>
                </thead>
                <tbody className="divide-y">
                  {[...validation, ...traffic].map((r) => (
                    <tr key={`${r.purpose}-${r.name}`}>
                      <td className="p-2">{r.purpose === "validation" ? "Certificate" : `Traffic to ${r.hostname}`}</td>
                      <td className="p-2 font-mono">{r.type}</td>
                      <td className="break-all p-2 font-mono">{r.name}</td>
                      <td className="break-all p-2 font-mono">{r.value}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <p className="text-xs text-muted-foreground">
              Keep the certificate records: AWS uses them to renew the certificate. At a zone apex (example.com),
              use your DNS provider&apos;s ALIAS, ANAME, or CNAME flattening instead of a CNAME.
              {waiting ? " Nimbora checks for them automatically; AWS gives up after 72 hours." : ""}
            </p>
          </div>
        )}

        {canWrite && d.plan_needed && (
          <div className="space-y-1">
            <p>The names listed differ from what is attached. Plan the change and approve it to apply it.</p>
            <ActionForm inline action={planDomains.bind(null, org.slug, projectSlug, env.name)} submitLabel="Plan domains" />
            {d.target === "aws" && (
              <p className="text-xs text-muted-foreground">
                The first domain in a network starts with a plan that adds HTTPS to its load balancer; plan the
                domains again once that one is applied.
              </p>
            )}
          </div>
        )}

        {canWrite && d.supported && d.domains.filter((x) => x.status !== "removing").length < d.max_domains && (
          <div className="max-w-md">
            <ActionForm inline action={addDomain.bind(null, org.slug, projectSlug, env.name)} submitLabel="Add domain">
              <Field name="hostname" label="Domain" placeholder="www.example.com" required autoComplete="off" />
            </ActionForm>
          </div>
        )}
      </div>
    </details>
  );
}
