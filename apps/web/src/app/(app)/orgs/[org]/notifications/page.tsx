import type { Metadata } from "next";

import { ActionForm, CheckboxGroup, Field } from "@/components/form";
import { Badge } from "@/components/ui/badge";
import { seg } from "@/lib/api/client";
import { channelsSchema, memberSchema, pageSchema } from "@/lib/api/schemas";
import { requireOrg, requireUser, unwrap } from "@/lib/api/server";

import { createEmailChannel, createWebhookChannel, deleteChannel, setChannelEnabled, testChannel } from "../actions";

export const metadata: Metadata = { title: "Notifications" };

/** Where alerts go: email to members, or signed webhooks (Slack-compatible). */
export default async function NotificationsPage({ params }: PageProps<"/orgs/[org]/notifications">) {
  const { org: slug } = await params;
  const [{ api }, org] = await Promise.all([requireUser(), requireOrg(slug)]);
  const base = `/api/v1/orgs/${seg(org.slug)}`;
  const data = unwrap(await api.get(`${base}/notification-channels`, channelsSchema));
  const canWrite = org.permissions.includes("alerts:write");
  const members = canWrite
    ? unwrap(await api.get(`${base}/members`, pageSchema(memberSchema), { query: { limit: 200 } })).items
    : [];

  return (
    <div className="space-y-8">
      <section className="space-y-3" aria-labelledby="channels-heading">
        <h2 id="channels-heading" className="font-heading text-lg font-semibold">
          Notification channels
        </h2>
        <p className="text-sm text-muted-foreground">
          Alert rules (on each environment&apos;s Logs and metrics page) notify these channels when they start or stop
          firing.
        </p>
        {data.channels.length === 0 ? (
          <p className="text-sm text-muted-foreground">No channels yet.</p>
        ) : (
          <ul className="divide-y rounded-lg border text-sm">
            {data.channels.map((c) => (
              <li key={c.id} className="space-y-2 p-3">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <span className="flex flex-wrap items-center gap-2">
                    <span className="font-medium">{c.name}</span>
                    <Badge variant="outline">{c.kind}</Badge>
                    {!c.enabled && <Badge variant="outline">paused</Badge>}
                    <span className="text-muted-foreground">
                      {c.kind === "webhook"
                        ? `to ${c.webhook_host}`
                        : `to ${c.recipients.map((r) => r.email).join(", ") || "nobody (recipients left the organization)"}`}
                    </span>
                  </span>
                  {canWrite && (
                    <span className="flex flex-wrap gap-2">
                      <ActionForm inline variant="outline" action={testChannel.bind(null, org.slug, c.id)} submitLabel="Send test" />
                      <ActionForm
                        inline
                        variant="outline"
                        action={setChannelEnabled.bind(null, org.slug, c.id, !c.enabled)}
                        submitLabel={c.enabled ? "Pause" : "Enable"}
                      />
                      <ActionForm
                        inline
                        variant="destructive"
                        confirm={`Delete the channel ${c.name}? Rules stop notifying it.`}
                        action={deleteChannel.bind(null, org.slug, c.id)}
                        submitLabel="Delete"
                      />
                    </span>
                  )}
                </div>
                {c.last_error ? (
                  <p className="text-xs text-destructive">Last attempt failed: {c.last_error}</p>
                ) : c.last_sent_at ? (
                  <p className="text-xs text-muted-foreground">Last sent {c.last_sent_at.replace("T", " ").slice(0, 16)} UTC</p>
                ) : null}
              </li>
            ))}
          </ul>
        )}
      </section>

      {canWrite && (
        <section className="grid gap-6 md:grid-cols-2">
          <div className="space-y-2 rounded-xl border p-4">
            <h3 className="font-medium">Add an email channel</h3>
            {data.email_enabled ? (
              <ActionForm action={createEmailChannel.bind(null, org.slug)} submitLabel="Add email channel">
                <Field name="name" label="Name" placeholder="On-call" required />
                <CheckboxGroup
                  name="recipients"
                  legend="Recipients (members of this organization)"
                  options={members.map((m) => ({ value: m.user_id, label: m.email }))}
                />
              </ActionForm>
            ) : (
              <p className="text-sm text-muted-foreground">
                Email is off: the instance operator has not configured an SMTP server (NIMBORA_SMTP_HOST).
              </p>
            )}
          </div>
          <div className="space-y-2 rounded-xl border p-4">
            <h3 className="font-medium">Add a webhook</h3>
            {data.webhooks_enabled ? (
              <ActionForm action={createWebhookChannel.bind(null, org.slug)} submitLabel="Add webhook">
                <Field name="name" label="Name" placeholder="Slack #alerts" required />
                <Field
                  name="secret_url"
                  label="URL (https)"
                  type="password"
                  autoComplete="off"
                  required
                  hint="Slack incoming webhooks work as they are. Nimbora stores the URL encrypted and never shows it again."
                />
              </ActionForm>
            ) : (
              <p className="text-sm text-muted-foreground">
                Webhooks are off: the instance operator has not set NIMBORA_SECRETS_KEY (URLs are stored encrypted).
              </p>
            )}
          </div>
        </section>
      )}
    </div>
  );
}
