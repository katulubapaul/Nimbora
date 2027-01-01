import Link from "next/link";

import { Badge } from "@/components/ui/badge";
import { requireOrg, requireUser } from "@/lib/api/server";

export default async function OrgLayout({ children, params }: LayoutProps<"/orgs/[org]">) {
  const { org: slug } = await params;
  const [{ me }, org] = await Promise.all([requireUser(), requireOrg(slug)]);
  const advanced = me.ui_mode === "advanced";
  const can = (p: string) => org.permissions.includes(p as (typeof org.permissions)[number]);

  const nav = [
    { href: `/orgs/${org.slug}`, label: "Projects", show: true },
    { href: `/orgs/${org.slug}/members`, label: "Members", show: true },
    { href: `/orgs/${org.slug}/integrations`, label: "Integrations", show: can("integration:read") },
    { href: `/orgs/${org.slug}/cloud`, label: "Cloud", show: can("cloud:read") },
    { href: `/orgs/${org.slug}/notifications`, label: "Notifications", show: true },
    // Advanced Mode only shows these in navigation; the API still decides who can use them.
    { href: `/orgs/${org.slug}/tokens`, label: "API tokens", show: advanced && can("token:write") },
    { href: `/orgs/${org.slug}/audit`, label: "Audit log", show: advanced && can("audit:read") },
    { href: `/orgs/${org.slug}/settings`, label: "Settings", show: can("org:write") },
  ].filter((item) => item.show);

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <p className="text-xs text-muted-foreground">
            <Link href="/orgs" className="hover:underline">
              Organizations
            </Link>{" "}
            /
          </p>
          <h1 className="font-heading text-2xl font-semibold tracking-tight">{org.name}</h1>
        </div>
        <Badge variant="secondary">Your role: {org.role}</Badge>
      </div>
      <nav aria-label="Organization" className="border-b">
        <ul className="-mb-px flex gap-4 text-sm">
          {nav.map((item) => (
            <li key={item.href}>
              <Link
                href={item.href}
                className="inline-block border-b-2 border-transparent pb-2 text-muted-foreground hover:border-foreground/30 hover:text-foreground"
              >
                {item.label}
              </Link>
            </li>
          ))}
        </ul>
      </nav>
      {children}
    </div>
  );
}
