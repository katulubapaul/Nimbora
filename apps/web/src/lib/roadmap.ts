export type PhaseStatus = "done" | "next" | "planned";

export interface Phase {
  number: number;
  title: string;
  summary: string;
  status: PhaseStatus;
}

// Keep in sync with docs/roadmap.md. Only mark a phase "done" when its spec tasks are complete.
export const roadmap: readonly Phase[] = [
  {
    number: 1,
    title: "Foundation",
    summary: "API and web skeleton, security baseline, health checks, CI, local stack.",
    status: "done",
  },
  {
    number: 2,
    title: "Identity and tenancy",
    summary: "Sign-in, organizations, roles, invitations, projects, environments, API tokens, audit log.",
    status: "done",
  },
  {
    number: 3,
    title: "Source to release",
    summary: "GitHub integration and sign-in, app detection, isolated builds, deployments, rollbacks.",
    status: "done",
  },
  {
    number: 4,
    title: "AWS infrastructure",
    summary: "Role-based AWS connection, OpenTofu plans with approval, app management.",
    status: "next",
  },
  {
    number: 5,
    title: "Operate",
    summary: "Logs, metrics, alerts, domains and HTTPS, scanning, secrets, cost.",
    status: "planned",
  },
  {
    number: 6,
    title: "AI agents",
    summary: "Assistants that analyze and propose; every change still needs approval.",
    status: "planned",
  },
  {
    number: 7,
    title: "Multi-cloud and hardening",
    summary: "Azure and Google Cloud, CLI, plugins, policy-as-code, HA deployment.",
    status: "planned",
  },
];
