import type { Metadata } from "next";

import { ActionForm, Field, SelectField } from "@/components/form";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { requireUser } from "@/lib/api/server";

import { changePassword, updateProfile } from "./actions";

export const metadata: Metadata = { title: "Settings" };

export default async function SettingsPage() {
  const { me } = await requireUser();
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
    </div>
  );
}
