import type { Metadata } from "next";

import { ActionForm, Field, SelectField } from "@/components/form";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { identitiesSchema, providersSchema } from "@/lib/api/schemas";
import { requireUser, unwrap } from "@/lib/api/server";
import { outcomeMessage } from "@/lib/github-flow";

import { changePassword, linkGitHub, unlinkGitHub, updateProfile } from "./actions";

export const metadata: Metadata = { title: "Settings" };

export default async function SettingsPage({ searchParams }: PageProps<"/settings">) {
  const { github } = await searchParams;
  const { api, me } = await requireUser();
  const [ids, providers] = await Promise.all([
    api.get("/api/v1/me/identities", identitiesSchema).then(unwrap),
    api.get("/api/v1/auth/providers", providersSchema).then(unwrap),
  ]);
  const linked = ids.identities.find((i) => i.provider === "github");
  const message = outcomeMessage(github);
  return (
    <div className="space-y-6">
      <h1 className="font-heading text-2xl font-semibold tracking-tight">Settings</h1>

      <Card className="max-w-md">
        <CardHeader>
          <CardTitle>Profile and mode</CardTitle>
          <CardDescription>
            Simple Mode keeps the interface focused and explains things in plain language.
            Advanced Mode adds API tokens, the audit log, and resource IDs. Your permissions are
            the same in both modes.
          </CardDescription>
        </CardHeader>
        <CardContent>
          <ActionForm action={updateProfile} submitLabel="Save">
            <Field name="display_name" label="Name" defaultValue={me.display_name} required />
            <Field name="email_display" label="Email" defaultValue={me.email} readOnly />
            <SelectField
              name="ui_mode"
              label="Interface mode"
              defaultValue={me.ui_mode}
              options={[
                { value: "simple", label: "Simple" },
                { value: "advanced", label: "Advanced" },
              ]}
            />
          </ActionForm>
        </CardContent>
      </Card>

      <Card className="max-w-md">
        <CardHeader>
          <CardTitle>Sign-in methods</CardTitle>
          <CardDescription>
            {ids.has_password ? "Email and password." : "This account signs in only with GitHub."}
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-3 text-sm">
          {message && (
            <p role="status" className={github === "linked" || github === "unlinked" ? "text-foreground" : "text-destructive"}>
              {message}
            </p>
          )}
          {linked ? (
            <>
              <p>
                GitHub: <span className="font-medium">@{linked.login}</span>
                {linked.last_login_at
                  ? ` · last used ${new Date(linked.last_login_at).toLocaleString("en")}`
                  : " · not used to sign in yet"}
              </p>
              {ids.has_password ? (
                <ActionForm
                  action={unlinkGitHub}
                  submitLabel="Unlink GitHub"
                  variant="outline"
                  confirm="Unlink GitHub? You will sign in with your email and password."
                />
              ) : (
                <p className="text-muted-foreground">
                  GitHub is the only way into this account, so it cannot be unlinked.
                </p>
              )}
            </>
          ) : providers.github ? (
            <ActionForm action={linkGitHub} submitLabel="Link GitHub" variant="outline" />
          ) : (
            <p className="text-muted-foreground">Sign-in with GitHub is not configured on this instance.</p>
          )}
        </CardContent>
      </Card>

      {ids.has_password && (
        <Card className="max-w-md">
          <CardHeader>
            <CardTitle>Change password</CardTitle>
            <CardDescription>You will be signed out everywhere else.</CardDescription>
          </CardHeader>
          <CardContent>
            <ActionForm action={changePassword} submitLabel="Change password">
              <Field
                name="current_password"
                label="Current password"
                type="password"
                autoComplete="current-password"
                required
              />
              <Field
                name="new_password"
                label="New password"
                type="password"
                autoComplete="new-password"
                hint="At least 12 characters."
                required
              />
            </ActionForm>
          </CardContent>
        </Card>
      )}
    </div>
  );
}
