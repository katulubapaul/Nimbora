import type { Metadata } from "next";
import { connection } from "next/server";

import "./globals.css";

export const metadata: Metadata = {
  title: { default: "Nimbora", template: "%s · Nimbora" },
  description:
    "Open-source, self-hostable control plane for deploying and operating applications on your own cloud.",
};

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
        {children}
        <footer className="border-t text-xs text-muted-foreground">
          <div className="mx-auto w-full max-w-5xl px-4 py-4">
            Nimbora is MIT-licensed open source. Early development: see the roadmap for what works.
          </div>
        </footer>
      </body>
    </html>
  );
}
