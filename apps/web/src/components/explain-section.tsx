import { AutoRefresh } from "@/components/auto-refresh";
import { ActionForm } from "@/components/form";
import type { ApiClient } from "@/lib/api/client";
import { seg } from "@/lib/api/client";
import { assistantStatusSchema, explanationSchema, type Org } from "@/lib/api/schemas";

import { explainFailure } from "@/app/(app)/orgs/[org]/actions";

/** "Explain with AI" for a failed build or deployment. The answer is shown as plain text. */
export async function ExplainSection({
  api,
  org,
  project,
  target,
  id,
}: {
  api: ApiClient;
  org: Org;
  project: string;
  target: "builds" | "deployments";
  id: string;
}) {
  const [status, current] = await Promise.all([
    api.get(`/api/v1/orgs/${seg(org.slug)}/assistant`, assistantStatusSchema),
    api.get(`/api/v1/orgs/${seg(org.slug)}/projects/${seg(project)}/${target}/${seg(id)}/explanation`, explanationSchema),
  ]);
  if (!status.ok || !status.data.configured) return null;
  const e = current.ok ? current.data : null;
  const busy = e?.status === "queued" || e?.status === "running";
  const canAsk = org.permissions.includes("deployment:write") && status.data.available && !busy;

  return (
    <div className="space-y-2 rounded-lg border border-dashed p-3 text-sm">
      <AutoRefresh active={busy} />
      {e?.status === "succeeded" && e.content && (
        <div className="space-y-1">
          <p className="text-xs font-medium text-muted-foreground">
            AI explanation ({e.model ?? e.provider}) · may be wrong; check it against the log
            {e.redactions ? ` · ${e.redactions} secret${e.redactions === 1 ? "" : "s"} removed before sending` : ""}
          </p>
          <p className="whitespace-pre-wrap">{e.content}</p>
        </div>
      )}
      {e?.status === "failed" && <p className="text-destructive">The AI could not explain this: {e.error}</p>}
      {!status.data.enabled ? (
        <p className="text-xs text-muted-foreground">
          AI explanations are off for this organization. An admin can turn them on in the organization&apos;s settings.
        </p>
      ) : (
        canAsk && (
          <ActionForm
            inline
            variant="outline"
            action={explainFailure.bind(null, org.slug, project, target, id)}
            submitLabel={e?.status === "succeeded" ? "Explain again" : "Explain with AI"}
          />
        )
      )}
    </div>
  );
}
