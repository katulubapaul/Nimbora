import type { Metadata } from "next";
import Link from "next/link";

import { AutoRefresh } from "@/components/auto-refresh";
import { ActionForm, TextAreaField } from "@/components/form";
import { Badge } from "@/components/ui/badge";
import { seg } from "@/lib/api/client";
import {
  assistantStatusSchema,
  conversationSchema,
  conversationsSchema,
  type Org,
  type Proposal,
  type Turn,
} from "@/lib/api/schemas";
import { requireOrg, requireUser } from "@/lib/api/server";

import { askAssistant, decideProposal, deleteConversation } from "../../../../../actions";

export const metadata: Metadata = { title: "Assistant" };

const UUID = /^[0-9a-f-]{36}$/;

/** The environment assistant: questions, what the AI looked at, and proposals a person decides. */
export default async function AssistantPage({
  params,
  searchParams,
}: PageProps<"/orgs/[org]/projects/[project]/environments/[env]/assistant">) {
  const { org: orgSlug, project, env } = await params;
  const query = await searchParams;
  const selected = typeof query.c === "string" && UUID.test(query.c) ? query.c : null;
  const [{ api }, org] = await Promise.all([requireUser(), requireOrg(orgSlug)]);
  const base = `/api/v1/orgs/${seg(org.slug)}/projects/${seg(project)}/environments/${seg(env)}/assistant`;
  const [status, list, current] = await Promise.all([
    api.get(`/api/v1/orgs/${seg(org.slug)}/assistant`, assistantStatusSchema),
    api.get(`${base}/conversations`, conversationsSchema),
    selected ? api.get(`${base}/conversations/${seg(selected)}`, conversationSchema) : Promise.resolve(null),
  ]);
  const page = `/orgs/${org.slug}/projects/${project}/environments/${env}/assistant`;
  const canAsk = org.permissions.includes("deployment:write") && status.ok && status.data.available;
  const conv = current?.ok ? current.data : null;
  const busy = conv?.turns.some((t) => t.status === "queued" || t.status === "running") ?? false;

  return (
    <div className="space-y-6">
      <div className="space-y-1">
        <p className="text-sm">
          <Link href={`/orgs/${org.slug}/projects/${project}`} className="underline">
            {project}
          </Link>{" "}
          /{" "}
          <Link href={`/orgs/${org.slug}/projects/${project}/environments/${env}`} className="underline">
            {env}
          </Link>
        </p>
        <h2 className="font-heading text-xl font-semibold">Assistant</h2>
        <p className="max-w-2xl text-sm text-muted-foreground">
          Ask about this environment. The AI can look at its status, releases, variables (never secret values), logs,
          metrics, alerts, vulnerabilities, costs, and database, with your permissions. It cannot change anything: it can
          only propose a change, which a person approves or rejects here (unless an admin lets some low-risk kinds apply
          automatically in the organization&apos;s settings).
        </p>
      </div>

      {!status.ok ? (
        <p className="text-sm text-destructive" role="alert">
          {status.error.message}
        </p>
      ) : !status.data.available ? (
        <p className="text-sm text-muted-foreground">{status.data.reason}</p>
      ) : (
        <p className="text-xs text-muted-foreground">
          Model: {status.data.model ?? status.data.provider}
          {status.data.source === "organization" ? " (this organization's own endpoint)" : ""}. What you ask and what the tools return (with secrets removed)
          is sent to it.
        </p>
      )}

      <div className="grid gap-6 lg:grid-cols-[14rem_1fr]">
        <nav aria-label="Conversations" className="space-y-2 text-sm">
          <Link href={page} className={selected ? "underline" : "font-medium"}>
            New conversation
          </Link>
          {list.ok && list.data.conversations.length > 0 && (
            <ul className="space-y-1">
              {list.data.conversations.map((c) => (
                <li key={c.id}>
                  <Link
                    href={`${page}?c=${c.id}`}
                    className={c.id === selected ? "font-medium" : "text-muted-foreground underline"}
                    aria-current={c.id === selected ? "page" : undefined}
                  >
                    {c.title}
                  </Link>
                </li>
              ))}
            </ul>
          )}
          {!list.ok && <p className="text-destructive">{list.error.message}</p>}
        </nav>

        <div className="min-w-0 space-y-4">
          {current && !current.ok && (
            <p className="text-sm text-destructive" role="alert">
              {current.error.message}
            </p>
          )}
          {conv && (
            <>
              <AutoRefresh active={busy} />
              <ol className="space-y-4">
                {conv.turns.map((t) => (
                  <TurnView key={t.id} turn={t} proposals={conv.proposals.filter((p) => p.turn_id === t.id)} org={org} project={project} env={env} />
                ))}
              </ol>
            </>
          )}
          {canAsk && !busy && (
            <ActionForm
              action={askAssistant.bind(null, org.slug, project, env, conv?.id ?? null)}
              submitLabel={conv ? "Ask" : "Start"}
            >
              <TextAreaField
                name="question"
                label={conv ? "Follow-up question" : "Question"}
                maxLength={2000}
                placeholder="Why did the last deployment fail?"
              />
            </ActionForm>
          )}
          {conv && org.permissions.includes("deployment:write") && !busy && (
            <ActionForm
              inline
              variant="outline"
              confirm="Delete this conversation and its proposals?"
              action={deleteConversation.bind(null, org.slug, project, env, conv.id)}
              submitLabel="Delete conversation"
            />
          )}
        </div>
      </div>
    </div>
  );
}

function TurnView({ turn, proposals, org, project, env }: { turn: Turn; proposals: Proposal[]; org: Org; project: string; env: string }) {
  return (
    <li className="space-y-2">
      <p className="whitespace-pre-wrap rounded-lg bg-muted/40 p-3 text-sm">{turn.question}</p>
      {turn.tool_calls.length > 0 && (
        <details className="text-xs text-muted-foreground">
          <summary>
            The AI used {turn.tool_calls.length} tool{turn.tool_calls.length === 1 ? "" : "s"}
          </summary>
          <ul className="mt-1 space-y-0.5 pl-4">
            {turn.tool_calls.map((c, i) => (
              <li key={i}>
                <span className={c.ok ? undefined : "text-destructive"}>
                  {c.ok ? "✓" : "✗"} {c.name}
                </span>
                {": "}
                {c.summary}
              </li>
            ))}
          </ul>
        </details>
      )}
      {turn.status === "succeeded" && turn.answer && (
        <div className="space-y-1 rounded-lg border border-dashed p-3 text-sm">
          <p className="text-xs font-medium text-muted-foreground">
            AI answer ({turn.model ?? turn.provider}) · may be wrong
            {turn.redactions ? ` · ${turn.redactions} secret${turn.redactions === 1 ? "" : "s"} removed before sending` : ""}
          </p>
          <p className="whitespace-pre-wrap">{turn.answer}</p>
        </div>
      )}
      {turn.status === "failed" && <p className="text-sm text-destructive">The assistant could not answer: {turn.error}</p>}
      {proposals.map((p) => (
        <ProposalCard key={p.id} p={p} org={org} project={project} env={env} />
      ))}
    </li>
  );
}

function describe(p: Proposal): string {
  const v = p.payload;
  switch (p.kind) {
    case "set_variable":
      return v.previous === null || v.previous === undefined
        ? `Add the variable ${String(v.name)} = ${JSON.stringify(v.value)}`
        : `Change the variable ${String(v.name)} from ${JSON.stringify(v.previous)} to ${JSON.stringify(v.value)}`;
    case "delete_variable":
      return `Delete the ${v.secret ? "secret" : "variable"} ${String(v.name)}`;
    case "rollback":
      return `Roll back to release v${String(v.version)}${v.from_version ? ` (from v${String(v.from_version)})` : ""}`;
    case "create_alert_rule": {
      const channels = Array.isArray(v.channels) && v.channels.length ? `, notifying ${v.channels.map(String).join(", ")}` : ", without notifications";
      const threshold = v.metric === "down" ? "" : ` above ${String(v.threshold)}`;
      return `Add the alert rule “${String(v.name)}”: ${String(v.metric)}${threshold} for ${String(v.duration_minutes)} min${channels}`;
    }
    case "app_size": {
      const prev = (v.previous ?? {}) as Record<string, unknown>;
      return `Change the app size from ${String(prev.size)} × ${String(prev.tasks)} to ${String(v.size)} × ${String(v.tasks)} (${Number(v.cpu) / 1024} vCPU, ${String(v.memory_mib)} MiB each)`;
    }
    case "database_size": {
      const prev = (v.previous ?? {}) as Record<string, unknown>;
      return `Change the database from ${String(prev.instance_class)}, ${String(prev.storage_gb)} GB to ${String(v.instance_class)}, ${String(v.storage_gb)} GB`;
    }
  }
}

const effect: Record<Proposal["kind"], string> = {
  set_variable: "Takes effect on the next deployment.",
  delete_variable: "Takes effect on the next deployment.",
  rollback: "Starts a rollback deployment (protected environments still wait for a deployment approval).",
  database_size: "Creates an infrastructure plan, which needs its own approval before anything changes on AWS.",
  create_alert_rule: "Adds the rule at once; it is checked every minute.",
  app_size: "Changes the AWS bill. Takes effect on the next deployment.",
};

function ProposalCard({ p, org, project, env }: { p: Proposal; org: Org; project: string; env: string }) {
  const canDecide = p.status === "open" && (org.permissions as readonly string[]).includes(p.permission);
  const plan = typeof p.result.plan_id === "string" ? p.result.plan_id : null;
  return (
    <div className="space-y-2 rounded-lg border border-amber-500/50 p-3 text-sm">
      <div className="flex flex-wrap items-center gap-2">
        <Badge variant={p.status === "open" ? "default" : p.status === "approved" ? "secondary" : "outline"}>{p.status}</Badge>
        <span className="font-medium">{describe(p)}</span>
        {p.auto_approved && <Badge variant="outline">auto-approved by the organization&apos;s policy</Badge>}
      </div>
      <p className="text-xs text-muted-foreground">
        Proposed by the AI. {effect[p.kind]} Approving needs {p.permission}.
      </p>
      <blockquote className="border-l-2 pl-2 text-muted-foreground">
        <span className="text-xs">The AI&apos;s reason (check it yourself):</span>
        <br />
        <span className="whitespace-pre-wrap">{p.reason}</span>
      </blockquote>
      {p.error && <p className="text-destructive">The last approval failed: {p.error}</p>}
      {plan && (
        <p>
          <Link href={`/orgs/${org.slug}/infra/plans/${plan}`} className="underline">
            Review the plan
          </Link>
        </p>
      )}
      {typeof p.result.deployment_id === "string" && (
        <p>
          <Link href={`/orgs/${org.slug}/projects/${project}`} className="underline">
            See the deployment
          </Link>
        </p>
      )}
      {canDecide && (
        <div className="flex flex-wrap gap-2">
          <ActionForm
            inline
            confirm={`Approve: ${describe(p)}?`}
            action={decideProposal.bind(null, org.slug, project, env, p.id, true)}
            submitLabel="Approve"
          />
          <ActionForm
            inline
            variant="outline"
            action={decideProposal.bind(null, org.slug, project, env, p.id, false)}
            submitLabel="Reject"
          />
        </div>
      )}
    </div>
  );
}
