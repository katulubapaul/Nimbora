import { NextResponse, type NextRequest } from "next/server";

import { installationLinkedSchema } from "@/lib/api/schemas";
import { sessionApi } from "@/lib/api/server";
import { getSessionToken } from "@/lib/session";

/**
 * GitHub "Setup URL" target. GitHub redirects here after the App is installed, with
 * installation_id, code (user OAuth), and the state Nimbora issued. The API verifies all three.
 */
export async function GET(request: NextRequest) {
  const params = request.nextUrl.searchParams;
  const installationId = Number(params.get("installation_id"));
  const code = params.get("code") ?? "";
  const state = params.get("state") ?? "";
  const back = (org: string | null, outcome: string) =>
    NextResponse.redirect(new URL(org ? `/orgs/${encodeURIComponent(org)}/integrations?github=${outcome}` : `/orgs?github=${outcome}`, request.url), 303);

  if (!(await getSessionToken())) {
    return NextResponse.redirect(new URL("/login", request.url), 303);
  }
  if (params.get("setup_action") === "request") return back(null, "pending");
  if (!Number.isSafeInteger(installationId) || installationId <= 0 || !code || !state) {
    return back(null, "failed");
  }

  const api = await sessionApi();
  const result = await api.post("/api/v1/integrations/github/callback", installationLinkedSchema, {
    installation_id: installationId,
    code: code.slice(0, 200),
    state: state.slice(0, 100),
  });
  if (result.ok) return back(result.data.org_slug, "connected");
  const outcome =
    { 401: "expired", 403: "no-access", 409: "already-linked" }[result.error.status ?? 0] ?? "failed";
  return back(null, outcome);
}
