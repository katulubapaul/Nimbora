import { ActionForm } from "@/components/form";
import { Badge } from "@/components/ui/badge";
import type { ApiClient } from "@/lib/api/client";
import { seg } from "@/lib/api/client";
import { costsSchema, type Org } from "@/lib/api/schemas";
import { formatMoney } from "@/lib/charts";

import { refreshCosts } from "../actions";

/** AWS costs per connection and environment, from Cost Explorer (read once a day). */
export async function CostsSection({ api, org }: { api: ApiClient; org: Org }) {
  const result = await api.get(`/api/v1/orgs/${seg(org.slug)}/costs`, costsSchema);
  if (!result.ok || result.data.connections.length === 0) return null;
  const canWrite = org.permissions.includes("cloud:write");

  return (
    <section aria-labelledby="costs-heading" className="space-y-3">
      <h2 id="costs-heading" className="font-heading text-lg font-semibold">
        Costs ({result.data.month})
      </h2>
      <p className="max-w-2xl text-sm text-muted-foreground">
        From AWS Cost Explorer, grouped by the <code>nimbora-stack</code> tag on everything Nimbora creates. This
        month&apos;s amounts are AWS estimates. Networks (VPC, load balancer) are shared by their apps and shown
        separately.
      </p>
      {result.data.connections.map((c) => (
        <div key={c.connection_id} className="space-y-2 rounded-xl border p-4 text-sm">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <span className="flex flex-wrap items-center gap-2">
              <span className="font-medium">{c.name}</span>
              <span>
                {formatMoney(c.month_to_date, c.currency)} this month
                <span className="text-muted-foreground"> · {formatMoney(c.previous_month, c.currency)} last month</span>
              </span>
            </span>
            {canWrite && c.costs_ready && (
              <ActionForm inline variant="outline" action={refreshCosts.bind(null, org.slug, c.connection_id)} submitLabel="Refresh costs" />
            )}
          </div>
          {!c.costs_ready ? (
            <p className="text-muted-foreground">
              The connection&apos;s role predates costs. Update the CloudFormation stack with the current template (5f-1),
              then verify the connection again.
            </p>
          ) : c.status === "never" ? (
            <p className="text-muted-foreground">Not read yet. Nimbora reads costs once a day.</p>
          ) : (
            <p className="text-xs text-muted-foreground">
              {c.status === "running" ? "Reading now…" : `Read ${c.refreshed_at?.replace("T", " ").slice(0, 16)} UTC.`}
            </p>
          )}
          {c.error && <p className="text-destructive">{c.error}</p>}
          {c.tag_status === "inactive" && (
            <p className="text-muted-foreground">
              <Badge variant="outline">tag not active</Badge> AWS only reports costs by a tag once it is activated: in the
              billing console, open Cost allocation tags and activate <code>nimbora-stack</code> (the payer account does
              this in an AWS Organization). Costs appear from then on, up to 24 hours later.
            </p>
          )}
          {(c.environments.length > 0 || c.shared.length > 0) && (
            <table className="w-full text-left text-sm">
              <thead className="text-xs text-muted-foreground">
                <tr>
                  <th className="py-1 font-medium">Environment</th>
                  <th className="py-1 text-right font-medium">This month</th>
                  <th className="py-1 text-right font-medium">Last month</th>
                </tr>
              </thead>
              <tbody className="divide-y">
                {c.environments.map((e) => (
                  <tr key={e.environment_id}>
                    <td className="py-1">{e.project ? `${e.project} / ${e.environment}` : "(deleted environment)"}</td>
                    <td className="py-1 text-right">{formatMoney(e.month_to_date, c.currency)}</td>
                    <td className="py-1 text-right text-muted-foreground">{formatMoney(e.previous_month, c.currency)}</td>
                  </tr>
                ))}
                {c.shared.map((s) => (
                  <tr key={s.name}>
                    <td className="py-1 text-muted-foreground">{s.name} (shared)</td>
                    <td className="py-1 text-right">{formatMoney(s.month_to_date, c.currency)}</td>
                    <td className="py-1 text-right text-muted-foreground">{formatMoney(s.previous_month, c.currency)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
          {c.unattributed_month_to_date > 0 && (
            <p className="text-xs text-muted-foreground">
              {formatMoney(c.unattributed_month_to_date, c.currency)} this month in the account is not from Nimbora&apos;s
              resources (or from before the tag was active).
            </p>
          )}
        </div>
      ))}
    </section>
  );
}
