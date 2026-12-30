import { NextResponse, type NextRequest } from "next/server";

import { seg } from "@/lib/api/client";
import { connectionSetupSchema } from "@/lib/api/schemas";
import { sessionApi } from "@/lib/api/server";

/** The connection's CloudFormation template as a file download. */
export async function GET(
  request: NextRequest,
  { params }: RouteContext<"/orgs/[org]/cloud/[connection]/template">,
) {
  const { org, connection } = await params;
  const result = await (await sessionApi()).get(
    `/api/v1/orgs/${seg(org)}/cloud/connections/${seg(connection)}/setup`,
    connectionSetupSchema,
  );
  if (!result.ok) {
    if (result.error.status === 401) return NextResponse.redirect(new URL("/auth/expired", request.url), 303);
    return new NextResponse("Not found", { status: 404 });
  }
  return new NextResponse(`${JSON.stringify(result.data.template, null, 2)}\n`, {
    headers: {
      "content-type": "application/json; charset=utf-8",
      "content-disposition": 'attachment; filename="nimbora-access.json"',
      "cache-control": "no-store",
    },
  });
}
