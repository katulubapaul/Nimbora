import type { Metadata } from "next";
import Link from "next/link";

import { AutoRefresh } from "@/components/auto-refresh";
import { ActionForm, Field } from "@/components/form";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { seg } from "@/lib/api/client";
import { planLogSchema, planSchema, stackSchema, type Plan } from "@/lib/api/schemas";
import { requireOrg, requireUser, unwrap } from "@/lib/api/server";

import { decidePlan } from "../../../actions";

export const metadata: Metadata = { title: "Infrastructure plan" };

const status: Record<Plan["status"], [label: string, variant: "outline" | "secondary" | "destructive"]> = {
  planning: ["planning", "outline"],
  no_changes: ["no changes", "secondary"],
  awaiting_approval: ["awaiting approval", "outline"],
  applying: ["applying", "outline"],
  applied: ["applied", "secondary"],
  failed: ["failed", "destructive"],
  rejected: ["rejected", "outline"],
  discarded: ["discarded", "outline"],
  expired: ["expired", "outline"],
};

const actionLabel = (actions: string[]) =>
  actions.includes("delete") && actions.includes("create")
    ? "replace"
    : actions.includes("create")
      ? "create"
      : actions.includes("delete")
        ? "destroy"
        : "update";

export default async function PlanPage({ params }: PageProps<"/orgs/[org]/infra/plans/[plan]">) {
  const { org: slug, plan: id } = await params;
  const [{ api, me }, org] = await Promise.all([requireUser(), requireOrg(slug)]);
  const base = `/api/v1/orgs/${seg(org.slug)}/infra`;
  const plan = unwrap(await api.get(`${base}/plans/${seg(id)}`, planSchema));
  const [stack, log] = await Promise.all([
    api.get(`${base}/stacks/${seg(plan.stack_id)}`, stackSchema).then(unwrap),
    api.get(`${base}/plans/${seg(plan.id)}/log`, planLogSchema).then(unwrap),
  ]);
  const mine = plan.requested_by_user_id === me.id;
  const canApprove = org.permissions.includes("infra:approve");
  const waiting = plan.status === "awaiting_approval";
  const [label, variant] = status[plan.status];
  const s = plan.summary;

  return (
    <div className="space-y-6">
      <AutoRefresh active={plan.status === "planning" || plan.status === "applying"} />
      <div className="space-y-1">
        <p className="text-xs text-muted-foreground">
          <Link href={`/orgs/${org.slug}/cloud/${stack.connection_id}`} className="hover:underline">
            AWS connection
          </Link>{" "}
          /
        </p>
        <h2 className="flex flex-wrap items-center gap-2 font-heading text-xl font-semibold">
          {plan.operation === "destroy" ? "Destroy" : "Change"} {plan.stack_name}
          <Badge variant={variant}>{label}</Badge>
        </h2>
        <p className="text-sm text-muted-foreground">
          Requested {new Date(plan.created_at).toLocaleString("en")}
          {mine ? " by you" : ""}
          {waiting ? ` · expires ${new Date(plan.expires_at).toLocaleString("en")}` : ""}
          {plan.self_approved ? " · approved by the requester (only admin)" : ""}
        </p>
        {plan.error && (
          <p role="alert" className="rounded-lg border border-destructive/40 p-3 text-sm text-destructive">
            {plan.error}
          </p>
        )}
      </div>

      {s && (
        <Card>
          <CardHeader>
            <CardTitle>
              {s.add} to add, {s.change} to change, {s.destroy} to destroy
            </CardTitle>
            <CardDescription>
              {plan.status === "no_changes"
                ? "AWS already matches. Nothing to apply."
                : "Exactly this plan is applied after approval. If AWS changes in the meantime, OpenTofu refuses it and you plan again."}
            </CardDescription>
          </CardHeader>
          {s.resources.length > 0 && (
            <CardContent>
              <ul className="divide-y rounded-lg border font-mono text-xs">
                {s.resources.map((r) => (
                  <li key={r.address} className="flex justify-between gap-3 p-2">
                    <span>{r.address}</span>
                    <span className={actionLabel(r.actions) === "create" ? "" : "text-destructive"}>
                      {actionLabel(r.actions)}
                    </span>
                  </li>
                ))}
              </ul>
            </CardContent>
          )}
        </Card>
      )}

      {waiting && (
        <Card className="max-w-md">
          <CardHeader>
            <CardTitle>Decision</CardTitle>
            <CardDescription>
              {mine && !plan.can_self_approve
                ? "Another admin or owner must approve your plan."
                : "Approving applies this plan to AWS."}
            </CardDescription>
          </CardHeader>
          <CardContent className="space-y-3">
            {canApprove && (!mine || plan.can_self_approve) && (
              <ActionForm action={decidePlan.bind(null, org.slug, plan.id, "approve")} submitLabel="Approve and apply">
                {mine && (
                  <Field
                    name="confirm"
                    label={`You are the only admin. Type ${plan.stack_name} to approve your own plan`}
                    required
                  />
                )}
              </ActionForm>
            )}
            <div className="flex gap-2">
              {canApprove && !mine && (
                <ActionForm
                  inline
                  variant="outline"
                  action={decidePlan.bind(null, org.slug, plan.id, "reject")}
                  submitLabel="Reject"
                />
              )}
              {mine && (
                <ActionForm
                  inline
                  variant="outline"
                  action={decidePlan.bind(null, org.slug, plan.id, "discard")}
                  submitLabel="Discard"
                />
              )}
            </div>
          </CardContent>
        </Card>
      )}

      <section aria-labelledby="output-heading" className="space-y-2">
        <h3 id="output-heading" className="font-heading text-lg font-semibold">
          OpenTofu output
        </h3>
        <pre
          aria-label="OpenTofu log"
          className="max-h-[32rem] overflow-auto whitespace-pre-wrap rounded-lg border bg-muted/40 p-3 font-mono text-xs"
        >
          {log.content || (log.complete ? "No output." : "Starting…")}
        </pre>
      </section>
    </div>
  );
}
