import type { Metadata } from "next";
import Link from "next/link";

import { ActionForm } from "@/components/form";
import { buttonVariants } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { getSessionToken } from "@/lib/session";

import { acceptInvitation } from "./actions";

export const metadata: Metadata = { title: "Accept invitation" };

export default async function AcceptInvitationPage({
  searchParams,
}: PageProps<"/invitations/accept">) {
  const params = await searchParams;
  const token = typeof params.token === "string" ? params.token.slice(0, 100) : "";
  const signedIn = Boolean(await getSessionToken());
  const here = `/invitations/accept?token=${encodeURIComponent(token)}`;

  return (
    <Card className="mx-auto max-w-sm">
      <CardHeader>
        <CardTitle>You have been invited</CardTitle>
        <CardDescription>
          {token
            ? "Join the organization with the account the invitation was sent to."
            : "This link is missing its invitation token."}
        </CardDescription>
      </CardHeader>
      {token && (
        <CardContent className="space-y-3">
          {signedIn ? (
            <ActionForm action={acceptInvitation.bind(null, token)} submitLabel="Accept invitation" />
          ) : (
            <div className="flex flex-wrap gap-2">
              <Link
                href={`/signup?invitation=${encodeURIComponent(token)}`}
                className={buttonVariants()}
              >
                Create an account
              </Link>
              <Link
                href={`/login?next=${encodeURIComponent(here)}`}
                className={buttonVariants({ variant: "outline" })}
              >
                Sign in
              </Link>
            </div>
          )}
        </CardContent>
      )}
    </Card>
  );
}
