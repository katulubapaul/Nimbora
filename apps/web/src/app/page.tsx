import Link from "next/link";

import { Badge } from "@/components/ui/badge";
import { buttonVariants } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { roadmap, type PhaseStatus } from "@/lib/roadmap";

const statusLabel: Record<PhaseStatus, string> = {
  done: "Available",
  next: "In progress next",
  planned: "Planned",
};

const statusVariant: Record<PhaseStatus, "default" | "secondary" | "outline"> = {
  done: "default",
  next: "secondary",
  planned: "outline",
};

export default function HomePage() {
  return (
    <div className="space-y-10">
      <section className="space-y-4">
        <h1 className="font-heading text-3xl font-semibold tracking-tight sm:text-4xl">
          Deploy and operate apps on infrastructure you own.
        </h1>
        <p className="max-w-2xl text-muted-foreground">
          Nimbora is an open-source, self-hostable control plane. It will analyze your project,
          propose infrastructure in your own cloud account, and run every change through reviewed,
          audited workflows. AI assists with analysis and recommendations; it never acts without
          your approval.
        </p>
        <div className="flex flex-wrap gap-3">
          <Link href="/status" className={buttonVariants()}>
            Check system status
          </Link>
          <a
            href="https://github.com/katulubapaul/Nimbora"
            className={buttonVariants({ variant: "outline" })}
            rel="noopener noreferrer"
          >
            Source on GitHub
          </a>
        </div>
      </section>

      <section aria-labelledby="roadmap-heading" className="space-y-4">
        <div>
          <h2 id="roadmap-heading" className="font-heading text-xl font-semibold">
            What works today
          </h2>
          <p className="text-sm text-muted-foreground">
            Nimbora is in early development. Only phases marked “Available” are implemented.
          </p>
        </div>
        <ol className="grid gap-3 sm:grid-cols-2">
          {roadmap.map((phase) => (
            <li key={phase.number}>
              <Card className="h-full">
                <CardHeader>
                  <div className="flex items-center justify-between gap-2">
                    <CardTitle>
                      Phase {phase.number}: {phase.title}
                    </CardTitle>
                    <Badge variant={statusVariant[phase.status]}>
                      {statusLabel[phase.status]}
                    </Badge>
                  </div>
                  <CardDescription>{phase.summary}</CardDescription>
                </CardHeader>
              </Card>
            </li>
          ))}
        </ol>
      </section>

      <section aria-labelledby="principles-heading" className="space-y-3">
        <h2 id="principles-heading" className="font-heading text-xl font-semibold">
          Principles
        </h2>
        <Card>
          <CardContent>
            <ul className="list-disc space-y-1 pl-5 text-sm">
              <li>Your infrastructure, credentials, and data stay in your accounts.</li>
              <li>Every change is planned, permission-checked, audited, and approvable.</li>
              <li>AI proposes; people approve; workflows execute.</li>
              <li>Cloud-agnostic core. AWS first, more providers through the same interfaces.</li>
            </ul>
          </CardContent>
        </Card>
      </section>
    </div>
  );
}
