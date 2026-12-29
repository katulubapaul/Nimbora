import type { Metadata } from "next";
import Link from "next/link";

import { signup } from "@/app/auth/actions";
import { ActionForm, Field } from "@/components/form";
import { GitHubSignIn } from "@/components/github-signin";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";

export const metadata: Metadata = { title: "Create account" };

export default async function SignupPage({ searchParams }: PageProps<"/signup">) {
  const params = await searchParams;
  const invitation = typeof params.invitation === "string" ? params.invitation : "";
  const acceptPath = `/invitations/accept?token=${encodeURIComponent(invitation)}`;

  return (
    <Card className="mx-auto max-w-sm">
      <CardHeader>
        <CardTitle>Create your account</CardTitle>
        <CardDescription>
          {invitation
            ? "You were invited to an organization. Use the email address the invitation was sent to."
            : "You can create an organization right after signing up."}
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-4">
        <GitHubSignIn invitation={invitation || undefined} />
        <ActionForm action={signup} submitLabel="Create account">
          {invitation && <input type="hidden" name="invitation_token" value={invitation} />}
          <Field name="display_name" label="Name" autoComplete="name" required />
          <Field name="email" label="Email" type="email" autoComplete="email" required />
          <Field
            name="password"
            label="Password"
            type="password"
            autoComplete="new-password"
            hint="At least 12 characters. A few unrelated words work well."
            required
          />
        </ActionForm>
        <p className="text-sm text-muted-foreground">
          Already have an account?{" "}
          <Link
            href={invitation ? `/login?next=${encodeURIComponent(acceptPath)}` : "/login"}
            className="underline underline-offset-4"
          >
            Sign in
          </Link>
        </p>
      </CardContent>
    </Card>
  );
}
