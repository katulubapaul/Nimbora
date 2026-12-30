import type { Metadata } from "next";
import Link from "next/link";

import { login } from "@/app/auth/actions";
import { ActionForm, Field } from "@/components/form";
import { GitHubSignIn } from "@/components/github-signin";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { safeNext } from "@/lib/forms";

export const metadata: Metadata = { title: "Sign in" };

export default async function LoginPage({ searchParams }: PageProps<"/login">) {
  const params = await searchParams;
  const next = safeNext(typeof params.next === "string" ? params.next : undefined);
  const expired = params.expired === "1";
  const signupHref = next.startsWith("/invitations/accept")
    ? `/signup?invitation=${encodeURIComponent(new URL(next, "http://x").searchParams.get("token") ?? "")}`
    : "/signup";

  return (
    <Card className="mx-auto max-w-sm">
      <CardHeader>
        <CardTitle>Sign in</CardTitle>
        <CardDescription>
          {expired ? "Your session ended. Sign in again to continue." : "Welcome back."}
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-4">
        <GitHubSignIn next={next} outcome={params.github} />
        <ActionForm action={login} submitLabel="Sign in">
          <input type="hidden" name="next" value={next} />
          <Field name="email" label="Email" type="email" autoComplete="email" required />
          <Field
            name="password"
            label="Password"
            type="password"
            autoComplete="current-password"
            required
          />
        </ActionForm>
        <p className="text-sm text-muted-foreground">
          New here?{" "}
          <Link href={signupHref} className="underline underline-offset-4">
            Create an account
          </Link>
        </p>
      </CardContent>
    </Card>
  );
}
