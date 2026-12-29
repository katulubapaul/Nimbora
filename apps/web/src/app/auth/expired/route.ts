import { NextResponse, type NextRequest } from "next/server";

import { userSchema } from "@/lib/api/schemas";
import { sessionApi } from "@/lib/api/server";
import { clearSessionToken } from "@/lib/session";

/**
 * Server components cannot change cookies, so pages that find an invalid session redirect here.
 * The cookie is cleared only if the API confirms the session is invalid, so a cross-site link to
 * this URL cannot sign anyone out.
 */
export async function GET(request: NextRequest) {
  const api = await sessionApi();
  const me = await api.get("/api/v1/me", userSchema);
  const target = new URL(me.ok ? "/orgs" : "/login", request.url);
  if (!me.ok && me.error.status === 401) {
    await clearSessionToken();
    target.searchParams.set("expired", "1");
  }
  return NextResponse.redirect(target, { status: 303 });
}
