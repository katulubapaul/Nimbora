import type { Metadata } from "next";
import Link from "next/link";
import { connection } from "next/server";

import "./globals.css";

export const metadata: Metadata = {
  title: { default: "Nimbora", template: "%s · Nimbora" },
  description:
    "Open-source, self-hostable control plane for deploying and operating applications on your own cloud.",
};

const nav = [
  { href: "/", label: "Overview" },
  { href: "/status", label: "System status" },
];

export default async function RootLayout({ children }: LayoutProps<"/">) {
  // Render every page per request so the CSP nonce from src/proxy.ts can be applied.
  await connection();

  return (
    <html lang="en" className="h-full antialiased">
      <body className="flex min-h-full flex-col">
        <a
          href="#main"
          className="sr-only focus:not-sr-only focus:absolute focus:left-4 focus:top-4 focus:rounded focus:bg-background focus:px-3 focus:py-2"
        >
          Skip to content
        </a>
        <header className="border-b">
          <div className="mx-auto flex h-14 w-full max-w-5xl items-center justify-between px-4">
            <Link href="/" className="font-heading text-lg font-semibold tracking-tight">
              Nimbora
            </Link>
            <nav aria-label="Main">
              <ul className="flex gap-4 text-sm">
                {nav.map((item) => (
                  <li key={item.href}>
                    <Link
                      href={item.href}
                      className="text-muted-foreground transition-colors hover:text-foreground"
                    >
                      {item.label}
                    </Link>
                  </li>
                ))}
              </ul>
            </nav>
          </div>
        </header>
        <main id="main" className="mx-auto w-full max-w-5xl flex-1 px-4 py-10">
          {children}
        </main>
        <footer className="border-t text-xs text-muted-foreground">
          <div className="mx-auto w-full max-w-5xl px-4 py-4">
            Nimbora is MIT-licensed open source. Phase 1 (foundation) build.
          </div>
        </footer>
      </body>
    </html>
  );
}
