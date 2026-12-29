import { NextResponse, type NextRequest } from "next/server";

import { githubSessionSchema, identitySchema } from "@/lib/api/schemas";
import { serverApi, sessionApi } from "@/lib/api/server";
import { nextAfterSignIn, outcomeFor, stateMatches, type Outcome } from "@/lib/github-flow";
import { takeFlowCookie } from "@/lib/github-flow-cookie";
import { setSessionToken } from "@/lib/session";

/**
 * GitHub redirects here after "Continue with GitHub" or "Link GitHub", with `code` and `state`.
 * The state must match the cookie set when this browser started the flow; the API then checks
 * that the state is one it issued, unused, and for the same purpose.
 */
export async function GET(request: NextRequest) {
  const params = request.nextUrl.searchParams;
  const flow = await takeFlowCookie();
  const to = (path: string) => NextResponse.redirect(new URL(path, request.url), 303);
  const fail = (outcome: Outcome) =>
    to(flow?.p === "link" ? `/settings?github=${outcome}` : `/login?github=${outcome}`);

  const state = params.get("state");
  if (!stateMatches(flow, state)) return fail("state");
  if (params.get("error")) return fail("denied"); // e.g. the user clicked Cancel on GitHub
  const code = params.get("code");
  if (!code || code.length > 200) return fail("failed");
  const body = { code, state: flow.s }; // equal to the callback state (checked above)

  if (flow.p === "link") {
    const result = await (await sessionApi()).post("/api/v1/me/identities/github", identitySchema, body);
    if (!result.ok) return result.error.status === 401 ? to("/auth/expired") : fail(outcomeFor(result.error));
    return to("/settings?github=linked");
  }
  const result = await (await serverApi()).post("/api/v1/auth/github/callback", githubSessionSchema, body);
  if (!result.ok) return fail(outcomeFor(result.error));
  await setSessionToken(result.data.token, result.data.expires_at);
  return to(nextAfterSignIn(flow, result.data.created));
}
