import Link from "next/link";

import { ActionForm, CheckboxGroup, Field, SelectField } from "@/components/form";
import { Badge } from "@/components/ui/badge";
import type { ApiClient } from "@/lib/api/client";
import { seg } from "@/lib/api/client";
import { alertsSchema, channelsSchema, type Alerts, type Org } from "@/lib/api/schemas";

import { createRule, deleteRule, setRuleEnabled } from "../../../../actions";

const metricLabel: Record<Alerts["metrics"][number], string> = {
  down: "App is down",
  cpu: "CPU above (% of the app's allowance)",
  memory: "Memory above (% of the app's allowance)",
  errors_5xx: "Server errors above",
  latency: "Response time above (seconds)",
  cost: "Cost this month above (budget, in the account's currency)",
  vulnerabilities: "Critical vulnerabilities in the live release above",
};

/** An environment's alert rules, their state, and recent alerts. */
export async function AlertsSection({
  api,
  org,
  project,
  env,
}: {
  api: ApiClient;
  org: Org;
  project: string;
  env: string;
}) {
  const base = `/api/v1/orgs/${seg(org.slug)}`;
  const [alerts, channels] = await Promise.all([
    api.get(`${base}/projects/${seg(project)}/environments/${seg(env)}/alerts`, alertsSchema),
    api.get(`${base}/notification-channels`, channelsSchema),
  ]);
  if (!alerts.ok) {
    return (
      <p className="text-sm text-destructive" role="alert">
        {alerts.error.message}
      </p>
    );
  }
  const a = alerts.data;
  const chans = channels.ok ? channels.data.channels : [];
  const names = new Map(chans.map((c) => [c.id, c.name]));
  const canWrite = org.permissions.includes("alerts:write");
  const errorsLabel = a.target === "site" ? "Server errors above (% of requests)" : "Server errors above (count)";

  return (
    <div className="space-y-4 text-sm">
      {!a.checks_enabled && (
        <p className="text-muted-foreground">Alert checks are turned off on this instance (NIMBORA_ALERT_CHECK_INTERVAL_MINUTES).</p>
      )}
      {a.rules.length === 0 ? (
        <p className="text-muted-foreground">No alert rules yet.</p>
      ) : (
        <ul className="divide-y rounded-lg border">
          {a.rules.map((r) => (
            <li key={r.id} className="space-y-1 p-3">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <span className="flex flex-wrap items-center gap-2">
                  <span className="font-medium">{r.name}</span>
                  <Badge variant={r.state === "firing" ? "destructive" : "secondary"}>{r.state === "firing" ? "firing" : "ok"}</Badge>
                  {!r.enabled && <Badge variant="outline">paused</Badge>}
                  <span className="text-muted-foreground">{r.description}</span>
                </span>
                {canWrite && (
                  <span className="flex gap-2">
                    <ActionForm
                      inline
                      variant="outline"
                      action={setRuleEnabled.bind(null, org.slug, project, env, r.id, !r.enabled)}
                      submitLabel={r.enabled ? "Pause" : "Enable"}
                    />
                    <ActionForm
                      inline
                      variant="destructive"
                      confirm={`Delete the rule ${r.name}?`}
                      action={deleteRule.bind(null, org.slug, project, env, r.id)}
                      submitLabel="Delete"
                    />
                  </span>
                )}
              </div>
              <p className="text-xs text-muted-foreground">
                {r.channel_ids.length ? `Notifies ${r.channel_ids.map((c) => names.get(c) ?? "?").join(", ")}.` : "Notifies nobody (shown here only)."}{" "}
                {r.last_checked_at
                  ? `Checked ${r.last_checked_at.replace("T", " ").slice(0, 16)} UTC${r.last_value !== null && r.metric !== "down" ? `, value ${r.last_value.toFixed(2)}` : ""}.`
                  : "Not checked yet."}
              </p>
              {r.last_error && <p className="text-xs text-destructive">{r.last_error}</p>}
            </li>
          ))}
        </ul>
      )}

      {canWrite && (
        <details>
          <summary className="cursor-pointer font-medium">Add a rule</summary>
          <div className="mt-2 max-w-md">
            <ActionForm action={createRule.bind(null, org.slug, project, env)} submitLabel="Add rule">
              <Field name="name" label="Name" placeholder="Server errors" required />
              <SelectField
                name="metric"
                label="Condition"
                defaultValue={a.metrics[0]}
                options={a.metrics.map((m) => ({ value: m, label: m === "errors_5xx" ? errorsLabel : metricLabel[m] }))}
              />
              <Field name="threshold" label="Threshold (ignored for “App is down”)" type="number" defaultValue="80" />
              <Field
                name="duration_minutes"
                label="For at least (minutes)"
                type="number"
                defaultValue="5"
                required
                hint="Cost and vulnerability rules fire as soon as the value is over the threshold."
              />
              {chans.length > 0 ? (
                <CheckboxGroup name="channel_ids" legend="Notify" options={chans.map((c) => ({ value: c.id, label: c.name }))} />
              ) : (
                <p className="text-xs text-muted-foreground">
                  No channels yet: add one on the <Link href={`/orgs/${org.slug}/notifications`} className="underline">Notifications</Link> page.
                </p>
              )}
            </ActionForm>
          </div>
        </details>
      )}

      {a.events.length > 0 && (
        <div className="space-y-2">
          <h4 className="font-medium">Recent alerts</h4>
          <ul className="divide-y rounded-lg border">
            {a.events.map((e) => (
              <li key={e.id} className="space-y-1 p-2">
                <span className="flex flex-wrap items-center gap-2">
                  <Badge variant={e.state === "firing" ? "destructive" : "secondary"}>{e.state}</Badge>
                  <span className="text-muted-foreground">{e.created_at.replace("T", " ").slice(0, 16)} UTC</span>
                  <span>{e.message}</span>
                </span>
                {e.deliveries.some((x) => !x.ok) && (
                  <p className="text-xs text-destructive">
                    Not delivered to{" "}
                    {e.deliveries
                      .filter((x) => !x.ok)
                      .map((x) => `${names.get(x.channel_id) ?? "a deleted channel"} (${x.error})`)
                      .join(", ")}
                  </p>
                )}
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  );
}
