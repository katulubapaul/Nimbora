import Link from "next/link";

export default function NotFound() {
  return (
    <main id="main" className="mx-auto w-full max-w-5xl flex-1 space-y-2 px-4 py-16">
      <h1 className="font-heading text-2xl font-semibold">Not found</h1>
      <p className="text-sm text-muted-foreground">
        This page does not exist, or you do not have access to it.
      </p>
      <Link href="/orgs" className="text-sm underline underline-offset-4">
        Go to your organizations
      </Link>
    </main>
  );
}
