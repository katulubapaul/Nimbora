import Link from "next/link";

import { buttonVariants } from "@/components/ui/button";
import { getSessionToken } from "@/lib/session";

export default async function PublicLayout({ children }: LayoutProps<"/">) {
  const signedIn = Boolean(await getSessionToken());
  return (
    <>
      <header className="border-b">
        <div className="mx-auto flex h-14 w-full max-w-5xl items-center justify-between px-4">
          <Link href="/" className="font-heading text-lg font-semibold tracking-tight">
            Nimbora
          </Link>
          <nav aria-label="Main" className="flex items-center gap-4 text-sm">
            <Link href="/status" className="text-muted-foreground hover:text-foreground">
              System status
            </Link>
            {signedIn ? (
              <Link href="/orgs" className={buttonVariants({ size: "sm" })}>
                Open Nimbora
              </Link>
            ) : (
              <>
                <Link href="/login" className="text-muted-foreground hover:text-foreground">
                  Sign in
                </Link>
                <Link href="/signup" className={buttonVariants({ size: "sm" })}>
                  Create account
                </Link>
              </>
            )}
          </nav>
        </div>
      </header>
      <main id="main" className="mx-auto w-full max-w-5xl flex-1 px-4 py-10">
        {children}
      </main>
    </>
  );
}
