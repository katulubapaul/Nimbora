import Link from "next/link";

import { ActionForm, Field } from "@/components/form";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import type { ApiClient } from "@/lib/api/client";
import { seg } from "@/lib/api/client";
import { stackSchema, type Connection, type Org } from "@/lib/api/schemas";
import { unwrap } from "@/lib/api/server";

import { planDestroy, planNetwork } from "../../actions";

const stackStatus = {
  empty: ["outline", "not created"],
  ready: ["secondary", "ready"],
  failed: ["destructive", "needs attention"],
  destroyed: ["outline", "destroyed"],
} as const;

function ids(value: unknown): string {
  return Array.isArray(value) ? value.join(", ") : typeof value === "string" ? value : "—";
}

/** The networks Nimbora manages in this AWS account, one per region. */
export async function Networks({ api, org, connection }: { api: ApiClient; org: Org; connection: Connection }) {
  const stacks = unwrap(
    await api.get(`/api/v1/orgs/${seg(org.slug)}/infra/stacks`, stackSchema.array(), {
      query: { connection_id: connection.id },
    }),
  );
  const canPlan = org.permissions.includes("infra:write");

  return (
    <Card>
      <CardHeader>
        <CardTitle>Networks</CardTitle>
        <CardDescription>
          A private network (VPC) per region, with public and private subnets in two availability
          zones and no NAT gateway. Every change is planned first and applied only after approval.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-4 text-sm">
        {stacks.length > 0 && (
          <ul className="divide-y rounded-xl border">
            {stacks.map((s) => {
              const [variant, label] = stackStatus[s.status];
              return (
                <li key={s.id} className="space-y-2 p-3">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="flex items-center gap-2">
                      <span className="font-medium">{s.region}</span>
                      <Badge variant={variant}>{label}</Badge>
                      {typeof s.spec.cidr_block === "string" && (
                        <span className="font-mono text-xs text-muted-foreground">{s.spec.cidr_block}</span>
                      )}
                    </span>
                    {s.open_plan_id && (
                      <Link href={`/orgs/${org.slug}/infra/plans/${s.open_plan_id}`} className="underline">
                        Open plan
                      </Link>
                    )}
                  </div>
                  {s.status === "ready" && (
                    <dl className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-1 font-mono text-xs text-muted-foreground">
                      <dt>VPC</dt>
                      <dd>{ids(s.outputs.vpc_id)}</dd>
                      <dt>Public subnets</dt>
                      <dd>{ids(s.outputs.public_subnet_ids)}</dd>
                      <dt>Private subnets</dt>
                      <dd>{ids(s.outputs.private_subnet_ids)}</dd>
                    </dl>
                  )}
                  {canPlan && (s.status === "ready" || s.status === "failed") && !s.open_plan_id && (
                    <details>
                      <summary className="cursor-pointer text-destructive">Destroy this network</summary>
                      <div className="mt-2 max-w-sm">
                        <ActionForm
                          action={planDestroy.bind(null, org.slug, s.id)}
                          submitLabel="Plan destroy"
                          variant="destructive"
                        >
                          <Field name="confirm" label={`Type ${s.name} to confirm`} required />
                        </ActionForm>
                      </div>
                    </details>
                  )}
                </li>
              );
            })}
          </ul>
        )}
        {!connection.infra_ready ? (
          <p className="text-muted-foreground">
            {connection.status === "verified"
              ? "This connection's role predates infrastructure support. Download the current template above, update the CloudFormation stack, then verify again."
              : "Verify the connection to manage infrastructure."}
          </p>
        ) : (
          canPlan && (
            <div className="max-w-md">
              <ActionForm action={planNetwork.bind(null, org.slug, connection.id)} submitLabel="Plan network">
                <Field name="region" label="Region" defaultValue={connection.default_region} required />
                <Field
                  name="cidr_block"
                  label="Address range"
                  defaultValue="10.40.0.0/16"
                  hint="A private /16 to /20 range that does not overlap your other networks."
                  required
                />
              </ActionForm>
            </div>
          )
        )}
      </CardContent>
    </Card>
  );
}
