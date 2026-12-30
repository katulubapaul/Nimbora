import { startGitHubSignIn } from "@/app/auth/actions";
import { ActionForm } from "@/components/form";
import { providersSchema } from "@/lib/api/schemas";
import { serverApi } from "@/lib/api/server";
import { outcomeMessage } from "@/lib/github-flow";

/** "Continue with GitHub", shown only when the instance has GitHub sign-in configured. */
export async function GitHubSignIn({
  next,
  invitation,
  outcome,
}: {
  next?: string;
  invitation?: string;
  outcome?: unknown;
}) {
  const providers = await (await serverApi()).get("/api/v1/auth/providers", providersSchema);
  const message = outcomeMessage(outcome);
  return (
    <>
      {message && (
        <p role="alert" className="rounded-lg border border-destructive/40 p-3 text-sm text-destructive">
          {message}
        </p>
      )}
      {providers.ok && providers.data.github && (
        <ActionForm action={startGitHubSignIn} submitLabel="Continue with GitHub" variant="outline">
          {next && <input type="hidden" name="next" value={next} />}
          {invitation && <input type="hidden" name="invitation_token" value={invitation} />}
        </ActionForm>
      )}
    </>
  );
}
