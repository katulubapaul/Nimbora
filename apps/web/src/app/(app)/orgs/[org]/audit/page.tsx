import type { Metadata } from "next";
import Link from "next/link";

import { Badge } from "@/components/ui/badge";
import { seg } from "@/lib/api/client";
import { auditEventSchema, pageSchema } from "@/lib/api/schemas";
import { requireOrg, requireUser, unwrap } from "@/lib/api/server";

export const metadata: Metadata = { title: "Audit log" };

const UUID = /^[0-9a-f-]{36}$/i;

export default async function AuditPage({ params, searchParams }: PageProps<"/orgs/[org]/audit">) {
  const { org: slug } = await params;
  const query = await searchParams;
  const cursor = typeof query.cursor === "string" && UUID.test(query.cursor) ? query.cursor : undefined;
  const [{ api }, org] = await Promise.all([requireUser(), requireOrg(slug)]);
  const page = unwrap(
    await api.get(`/api/v1/orgs/${seg(org.slug)}/audit-events`, pageSchema(auditEventSchema), {
      query: { limit: 50, cursor },
    }),
  );

  return (
    <section className="space-y-3" aria-labelledby="audit-heading">
      <h2 id="audit-heading" className="font-heading text-lg font-semibold">
        Audit log
      </h2>
      <p className="text-sm text-muted-foreground">
        Every change and every denied attempt in this organization, newest first. Entries cannot
        be edited or deleted through Nimbora.
      </p>
      <div className="overflow-x-auto rounded-xl border">
        <table className="w-full text-left text-sm">
          <thead className="bg-muted/50 text-xs text-muted-foreground">
            <tr>
              <th className="p-2 font-medium">Time (UTC)</th>
              <th className="p-2 font-medium">Action</th>
              <th className="p-2 font-medium">Outcome</th>
              <th className="p-2 font-medium">Actor</th>
              <th className="p-2 font-medium">Target</th>
              <th className="p-2 font-medium">Request</th>
            </tr>
          </thead>
          <tbody className="divide-y">
            {page.items.map((e) => (
              <tr key={e.id} className="align-top">
                <td className="whitespace-nowrap p-2 font-mono text-xs">
                  {e.created_at.replace("T", " ").slice(0, 19)}
                </td>
                <td className="p-2">
                  <code className="text-xs">{e.action}</code>
                  {Object.keys(e.metadata).length > 0 && (
                    <pre className="mt-1 max-w-xs overflow-x-auto text-[11px] text-muted-foreground">
                      {JSON.stringify(e.metadata)}
                    </pre>
                  )}
                </td>
                <td className="p-2">
                  <Badge variant={e.outcome === "success" ? "secondary" : "destructive"}>
                    {e.outcome}
                  </Badge>
                </td>
                <td className="p-2 font-mono text-xs">
                  {e.actor_type}
                  {e.actor_id && <div className="text-muted-foreground">{e.actor_id}</div>}
                </td>
                <td className="p-2 font-mono text-xs">
                  {e.target_type ?? "—"}
                  {e.target_id && <div className="text-muted-foreground">{e.target_id}</div>}
                </td>
                <td className="p-2 font-mono text-xs text-muted-foreground">
                  {e.request_id ?? "—"}
                  {e.ip && <div>{e.ip}</div>}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <div className="flex gap-4 text-sm">
        {cursor && (
          <Link href={`/orgs/${org.slug}/audit`} className="underline underline-offset-4">
            Newest
          </Link>
        )}
        {page.next_cursor && (
          <Link
            href={`/orgs/${org.slug}/audit?cursor=${page.next_cursor}`}
            className="underline underline-offset-4"
          >
            Older entries
          </Link>
        )}
      </div>
    </section>
  );
}
