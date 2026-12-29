import { NextResponse, type NextRequest } from "next/server";

import { seg } from "@/lib/api/client";
import { sourceSchema } from "@/lib/api/schemas";
import { sessionApi } from "@/lib/api/server";
import { getSessionToken } from "@/lib/session";

const MAX_BYTES = 50 * 1024 * 1024;

function sameOrigin(request: NextRequest): boolean {
  // CSRF defense for this JSON endpoint: the browser's Origin must match the host it called.
  const origin = request.headers.get("origin");
  const host = request.headers.get("x-forwarded-host") ?? request.headers.get("host");
  if (!origin || !host) return false;
  try {
    return new URL(origin).host === host;
  } catch {
    return false;
  }
}

export async function POST(
  request: NextRequest,
  { params }: RouteContext<"/orgs/[org]/projects/[project]/source/upload">,
) {
  if (!sameOrigin(request)) {
    return NextResponse.json({ ok: false, message: "Cross-origin upload refused." }, { status: 403 });
  }
  if (!(await getSessionToken())) {
    return NextResponse.json({ ok: false, message: "Sign in again." }, { status: 401 });
  }
  const declared = Number(request.headers.get("content-length") ?? "0");
  if (declared > MAX_BYTES + 64 * 1024) {
    return NextResponse.json({ ok: false, message: "The archive is larger than 50 MiB." }, { status: 413 });
  }

  let form: FormData;
  try {
    form = await request.formData();
  } catch {
    return NextResponse.json({ ok: false, message: "Choose an archive to upload." }, { status: 400 });
  }
  const file = form.get("file");
  const rootDirectory = form.get("root_directory");
  if (!(file instanceof File) || file.size === 0) {
    return NextResponse.json({ ok: false, message: "Choose an archive to upload." }, { status: 400 });
  }
  if (file.size > MAX_BYTES) {
    return NextResponse.json({ ok: false, message: "The archive is larger than 50 MiB." }, { status: 413 });
  }

  const { org, project } = await params;
  const upstream = new FormData();
  upstream.set("file", file, file.name.slice(0, 255));
  if (typeof rootDirectory === "string" && rootDirectory) upstream.set("root_directory", rootDirectory);

  const api = await sessionApi();
  const result = await api.request(
    "POST",
    `/api/v1/orgs/${seg(org)}/projects/${seg(project)}/source/upload`,
    sourceSchema,
    { formData: upstream, timeoutMs: 120_000 },
  );
  if (!result.ok) {
    return NextResponse.json(
      { ok: false, message: result.error.message },
      { status: result.error.status && result.error.status < 500 ? result.error.status : 502 },
    );
  }
  return NextResponse.json({ ok: true, message: "Uploaded." }, { status: 201 });
}
