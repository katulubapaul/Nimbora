import "server-only";

import { cookies } from "next/headers";

import { FLOW_MAX_AGE_SECONDS, decodeFlow, encodeFlow, type GitHubFlow } from "./github-flow";
import { cookieIsSecure } from "./session";

function flowCookieName(): string {
  return cookieIsSecure() ? "__Host-nimbora_github_flow" : "nimbora_github_flow";
}

export async function setFlowCookie(flow: GitHubFlow): Promise<void> {
  (await cookies()).set(flowCookieName(), encodeFlow(flow), {
    httpOnly: true,
    secure: cookieIsSecure(),
    // Lax: GitHub's redirect back is a top-level GET navigation, which Lax cookies accompany.
    sameSite: "lax",
    path: "/",
    maxAge: FLOW_MAX_AGE_SECONDS,
  });
}

/** Read the flow cookie and delete it: each state is usable once. */
export async function takeFlowCookie(): Promise<GitHubFlow | null> {
  const jar = await cookies();
  const flow = decodeFlow(jar.get(flowCookieName())?.value);
  jar.delete(flowCookieName());
  return flow;
}
