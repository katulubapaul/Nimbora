import type { Metadata } from "next";
import { notFound } from "next/navigation";

import { ActionForm, CheckboxGroup, Field } from "@/components/form";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { seg } from "@/lib/api/client";
import { aiEndpointSchema, assistantStatusSchema } from "@/lib/api/schemas";
import { requireOrg, requireUser } from "@/lib/api/server";

import { removeAiEndpoint, setAiEnabled, setAiEndpoint, setAutoApprove, updateOrg } from "../actions";
import { autoApproveKinds } from "@/lib/validation";

export const metadata: Metadata = { title: "Organization settings" };

export default async function OrgSettingsPage({ params }: PageProps<"/orgs/[org]/settings">) {
  const { org: slug } = await params;
  const [{ api }, org] = await Promise.all([requireUser(), requireOrg(slug)]);
  if (!org.permissions.includes("org:write")) notFound();
  const [ai, ep] = await Promise.all([
    api.get(`/api/v1/orgs/${seg(org.slug)}/assistant`, assistantStatusSchema),
    api.get(`/api/v1/orgs/${seg(org.slug)}/assistant/endpoint`, aiEndpointSchema),
  ]);

  return (
    <div className="space-y-6">
      <Card className="max-w-md">
        <CardHeader>
          <CardTitle>Organization settings</CardTitle>
        </CardHeader>
        <CardContent>
          <ActionForm action={updateOrg.bind(null, org.slug)} submitLabel="Save">
            <Field name="name" label="Name" defaultValue={org.name} required />
            <Field
              name="slug_display"
              label="URL name"
              defaultValue={org.slug}
              readOnly
              hint="URL names cannot be changed."
            />
          </ActionForm>
        </CardContent>
      </Card>
      <Card className="max-w-xl">
        <CardHeader>
          <CardTitle>AI explanations</CardTitle>
        </CardHeader>
        <CardContent className="space-y-3 text-sm">
          {!ai.ok || !ai.data.configured ? (
            <p className="text-muted-foreground">
              {ai.ok ? ai.data.reason : "Unavailable."} Until then, nothing is sent to an AI provider.
            </p>
          ) : (
            <>
              <p>
                When on, members who can deploy may ask for an explanation of a failed build or deployment. Nimbora then
                sends the failure message, the build settings, and the end of the build log to{" "}
                <strong>
                  {ai.data.source === "organization"
                    ? `this organization's endpoint (${ep.ok ? ep.data.host : "your own"})`
                    : ai.data.provider === "bedrock"
                      ? "Amazon Bedrock"
                      : "the instance's AI endpoint"}
                </strong>
                {ai.data.model ? ` (${ai.data.model})` : ""}. Secret variables and known secret formats are removed first;
                that removal is best effort. The AI cannot change anything.
              </p>
              <p>Status: {ai.data.enabled ? "on" : "off"}.</p>
              <ActionForm
                inline
                variant={ai.data.enabled ? "outline" : "default"}
                action={setAiEnabled.bind(null, org.slug, !ai.data.enabled)}
                submitLabel={ai.data.enabled ? "Turn off" : "Turn on"}
              />
            </>
          )}
        </CardContent>
      </Card>
      {ep.ok && ep.data.allowed && (
        <Card className="max-w-xl">
          <CardHeader>
            <CardTitle>Your own AI endpoint</CardTitle>
          </CardHeader>
          <CardContent className="space-y-3 text-sm">
            <p>
              Send this organization&apos;s AI requests to an OpenAI-compatible endpoint you run or choose (for example a
              self-hosted model) instead of the instance&apos;s provider. Nimbora calls it from its worker
              {ep.data.private_networks ? "" : " and only at public HTTPS addresses"}; the API key is stored encrypted and
              never shown again.
            </p>
            {ep.data.configured && (
              <p>
                Now: <strong>{ep.data.host}</strong>, model {ep.data.model}
                {ep.data.has_key ? ", with an API key" : ", without an API key"}.
              </p>
            )}
            <ActionForm action={setAiEndpoint.bind(null, org.slug)} submitLabel="Save endpoint">
              <Field name="base_url" label="Endpoint URL" placeholder="https://llm.example.com/v1" hint="The base URL; Nimbora calls /chat/completions under it." />
              <Field name="model" label="Model" defaultValue={ep.data.model ?? ""} />
              <Field
                name="api_key"
                label="API key"
                type="password"
                autoComplete="off"
                hint={ep.data.has_key ? "Leave empty to keep the stored key." : "Optional."}
              />
              {ep.data.has_key && <CheckboxGroup name="remove_key" legend="Key" options={[{ value: "on", label: "Remove the stored key" }]} />}
            </ActionForm>
            {ep.data.configured && (
              <ActionForm
                inline
                variant="outline"
                confirm="Stop using this endpoint? AI requests then go to the instance's provider."
                action={removeAiEndpoint.bind(null, org.slug)}
                submitLabel="Use the instance's provider"
              />
            )}
          </CardContent>
        </Card>
      )}
      {ai.ok && ai.data.configured && (
        <Card className="max-w-xl">
          <CardHeader>
            <CardTitle>Assistant proposals</CardTitle>
          </CardHeader>
          <CardContent className="space-y-3 text-sm">
            <p>
              By default a person approves every change the assistant proposes. You can let these low-risk kinds apply at
              once when the person who asked may make them. They never apply automatically in protected environments, and
              database or size changes always need a person.
            </p>
            <ActionForm action={setAutoApprove.bind(null, org.slug)} submitLabel="Save">
              <CheckboxGroup name="kinds" legend="Apply without approval" options={autoApproveKinds} defaultValues={org.ai_auto_approve} />
            </ActionForm>
          </CardContent>
        </Card>
      )}
    </div>
  );
}
