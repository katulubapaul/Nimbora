import Link from "next/link";

import { logout } from "@/app/auth/actions";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { requireUser } from "@/lib/api/server";

export default async function AppLayout({ children }: LayoutProps<"/">) {
  const { me } = await requireUser();
  return (
    <>
      <header className="border-b">
        <div className="mx-auto flex h-14 w-full max-w-5xl items-center justify-between gap-4 px-4">
          <nav aria-label="Main" className="flex items-center gap-5 text-sm">
            <Link href="/orgs" className="font-heading text-lg font-semibold tracking-tight">
              Nimbora
            </Link>
            <Link href="/orgs" className="text-muted-foreground hover:text-foreground">
              Organizations
            </Link>
            <Link href="/settings" className="text-muted-foreground hover:text-foreground">
              Settings
            </Link>
          </nav>
          <div className="flex items-center gap-3 text-sm">
            <Badge variant="outline" title="Change this in Settings">
              {me.ui_mode === "advanced" ? "Advanced mode" : "Simple mode"}
            </Badge>
            <span className="hidden text-muted-foreground sm:inline">{me.display_name}</span>
            <form action={logout}>
              <Button type="submit" variant="outline" size="sm">
                Sign out
              </Button>
            </form>
          </div>
        </div>
      </header>
      <main id="main" className="mx-auto w-full max-w-5xl flex-1 px-4 py-8">
        {children}
      </main>
    </>
  );
}
