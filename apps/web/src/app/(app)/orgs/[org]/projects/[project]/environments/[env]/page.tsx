import type { Metadata } from "next";
import Link from "next/link";

import { Badge } from "@/components/ui/badge";
import { seg } from "@/lib/api/client";
import {
  environmentCostsSchema,
  logRanges,
  logsSchema,
  metricWindows,
  metricsSchema,
  type Metrics,
} from "@/lib/api/schemas";
import { requireOrg, requireUser } from "@/lib/api/server";
import { formatBytes, formatMoney, formatValue, sparkline } from "@/lib/charts";

import { AlertsSection } from "./alerts-section";

export const metadata: Metadata = { title: "Logs and metrics" };

const LIMITS = ["100", "500", "2000"] as const;
const pick = <T extends string>(value: unknown, allowed: readonly T[], fallback: T): T =>
  typeof value === "string" && (allowed as readonly string[]).includes(value) ? (value as T) : fallback;

/** One environment's app logs and metrics. Reads go through the worker (Docker or CloudWatch). */
export default async function EnvironmentObservePage({
  params,
  searchParams,
}: PageProps<"/orgs/[org]/projects/[project]/environments/[env]">) {
  const { org: orgSlug, project, env } = await params;
  const query = await searchParams;
  const range = pick(query.range, logRanges, "1h");
  const window = pick(query.window, metricWindows, "1h");
  const limit = pick(query.limit, LIMITS, "500");
  const rawSearch = typeof query.search === "string" ? query.search : "";
  const search = rawSearch.replace(/["\u0000-\u001f]/g, "").slice(0, 200);
  const [{ api }, org] = await Promise.all([requireUser(), requireOrg(orgSlug)]);
  const base = `/api/v1/orgs/${seg(org.slug)}/projects/${seg(project)}/environments/${seg(env)}`;
  const [logs, metrics, costs] = await Promise.all([
    api.get(`${base}/logs`, logsSchema, { query: { range, limit, search: search || undefined }, timeoutMs: 35_000 }),
    api.get(`${base}/metrics`, metricsSchema, { query: { window }, timeoutMs: 35_000 }),
    api.get(`${base}/costs`, environmentCostsSchema),
  ]);
  const costChart = costs.ok && costs.data.available ? sparkline(costs.data.daily.map((d) => d[1])) : null;

  return (
    <div className="space-y-8">
      <div className="space-y-1">
        <p className="text-sm">
          <Link href={`/orgs/${org.slug}/projects/${project}`} className="underline">
            {project}
          </Link>{" "}
          / {env}
        </p>
        <h2 className="font-heading text-xl font-semibold">Logs and metrics</h2>
        {org.permissions.includes("logs:read") && (
          <p className="text-sm">
            <Link href={`/orgs/${org.slug}/projects/${project}/environments/${env}/assistant`} className="underline">
              Ask the assistant about this environment
            </Link>
          </p>
        )}
      </div>

      <section className="space-y-3" aria-labelledby="metrics-heading">
        <div className="flex flex-wrap items-end justify-between gap-2">
          <h3 id="metrics-heading" className="font-heading text-lg font-semibold">
            Metrics
          </h3>
          <form method="get" className="flex items-end gap-2 text-sm">
            <input type="hidden" name="range" value={range} />
            <input type="hidden" name="limit" value={limit} />
            {search && <input type="hidden" name="search" value={search} />}
            <label className="space-y-1">
              <span className="block text-xs text-muted-foreground">Window</span>
              <select name="window" defaultValue={window} className="h-8 rounded-lg border bg-transparent px-2">
                {metricWindows.map((w) => (
                  <option key={w} value={w}>
                    Last {w}
                  </option>
                ))}
              </select>
            </label>
            <button type="submit" className="h-8 rounded-lg border px-3">
              Show
            </button>
          </form>
        </div>
        {!metrics.ok ? (
          <p className="text-sm text-destructive" role="alert">
            {metrics.error.message}
          </p>
        ) : (
          <MetricsView data={metrics.data} />
        )}
      </section>

      {costs.ok && (
        <section className="space-y-2" aria-labelledby="costs-heading">
          <h3 id="costs-heading" className="font-heading text-lg font-semibold">
            Cost
          </h3>
          {!costs.data.available ? (
            <p className="text-sm text-muted-foreground">{costs.data.reason}</p>
          ) : (
            <div className="max-w-md space-y-1 rounded-lg border p-3 text-sm">
              <p>
                <span className="text-lg">{formatMoney(costs.data.month_to_date, costs.data.currency)}</span> this month
                {costs.data.estimated ? " (estimated)" : ""}
                <span className="text-muted-foreground"> · {formatMoney(costs.data.previous_month, costs.data.currency)} last month</span>
              </p>
              {costChart && (
                <svg viewBox="0 0 100 30" className="h-12 w-full" role="img" aria-label="Daily cost this month">
                  <polyline points={costChart} fill="none" stroke="currentColor" strokeWidth="1" vectorEffect="non-scaling-stroke" />
                </svg>
              )}
              <p className="text-xs text-muted-foreground">
                This environment&apos;s app, database, or site; its share of the network is not included. Add a budget with an
                alert rule below.
              </p>
            </div>
          )}
        </section>
      )}

      <section className="space-y-3" aria-labelledby="alerts-heading">
        <h3 id="alerts-heading" className="font-heading text-lg font-semibold">
          Alerts
        </h3>
        <AlertsSection api={api} org={org} project={project} env={env} />
      </section>

      <section className="space-y-3" aria-labelledby="logs-heading">
        <h3 id="logs-heading" className="font-heading text-lg font-semibold">
          Logs
        </h3>
        <form method="get" className="flex flex-wrap items-end gap-2 text-sm">
          <input type="hidden" name="window" value={window} />
          <label className="space-y-1">
            <span className="block text-xs text-muted-foreground">Since</span>
            <select name="range" defaultValue={range} className="h-8 rounded-lg border bg-transparent px-2">
              {logRanges.map((r) => (
                <option key={r} value={r}>
                  Last {r}
                </option>
              ))}
            </select>
          </label>
          <label className="space-y-1">
            <span className="block text-xs text-muted-foreground">Lines</span>
            <select name="limit" defaultValue={limit} className="h-8 rounded-lg border bg-transparent px-2">
              {LIMITS.map((l) => (
                <option key={l} value={l}>
                  {l}
                </option>
              ))}
            </select>
          </label>
          <label className="space-y-1">
            <span className="block text-xs text-muted-foreground">Contains</span>
            <input
              name="search"
              defaultValue={search}
              maxLength={200}
              placeholder="error"
              className="h-8 w-56 rounded-lg border bg-transparent px-2"
            />
          </label>
          <button type="submit" className="h-8 rounded-lg border px-3">
            Show
          </button>
        </form>
        {!logs.ok ? (
          <p className="text-sm text-destructive" role="alert">
            {logs.error.message}
          </p>
        ) : !logs.data.available ? (
          <p className="text-sm text-muted-foreground">{logs.data.reason}</p>
        ) : (
          <div className="space-y-2">
            <p className="text-xs text-muted-foreground">
              {logs.data.source === "docker"
                ? "From the running container (Docker keeps the current release's output, up to 30 MB)."
                : "From CloudWatch Logs (kept for 30 days)."}{" "}
              Times are UTC.
              {logs.data.truncated ? ` Showing the newest ${logs.data.lines.length} lines; older ones exist.` : ""}
            </p>
            {logs.data.lines.length === 0 ? (
              <p className="text-sm text-muted-foreground">No lines{search ? ` containing “${search}”` : ""} in this range.</p>
            ) : (
              <pre className="max-h-[32rem] overflow-auto rounded-lg border bg-muted/30 p-2 text-xs leading-5">
                {logs.data.lines.map((l, i) => (
                  <div key={i} className={l.stream === "stderr" ? "text-destructive" : undefined}>
                    <span className="select-none text-muted-foreground">{l.time.slice(0, 19).replace("T", " ")} </span>
                    {logs.data.source === "cloudwatch" && (
                      <span className="select-none text-muted-foreground">[{l.stream}] </span>
                    )}
                    {l.message}
                  </div>
                ))}
              </pre>
            )}
          </div>
        )}
      </section>
    </div>
  );
}

function MetricsView({ data }: { data: Metrics }) {
  if (!data.available) return <p className="text-sm text-muted-foreground">{data.reason}</p>;
  if (data.current) {
    const c = data.current;
    return (
      <div className="space-y-2">
        <dl className="grid max-w-xl grid-cols-3 gap-3 text-sm">
          <div className="rounded-lg border p-3">
            <dt className="text-xs text-muted-foreground">CPU (100 % = one core)</dt>
            <dd className="text-lg">{c.cpu_percent === null ? "—" : `${c.cpu_percent.toFixed(1)} %`}</dd>
          </div>
          <div className="rounded-lg border p-3">
            <dt className="text-xs text-muted-foreground">Memory</dt>
            <dd className="text-lg">
              {formatBytes(c.memory_bytes)}
              <span className="text-xs text-muted-foreground"> of {formatBytes(c.memory_limit_bytes)}</span>
            </dd>
          </div>
          <div className="rounded-lg border p-3">
            <dt className="text-xs text-muted-foreground">Processes</dt>
            <dd className="text-lg">{c.pids ?? "—"}</dd>
          </div>
        </dl>
        <p className="text-xs text-muted-foreground">
          A sample taken now from Docker. Local deployments keep no metric history yet.
        </p>
      </div>
    );
  }
  return (
    <div className="space-y-2">
      <ul className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
        {data.series.map((s) => {
          const last = s.points.at(-1)?.[1];
          const chart = sparkline(s.points.map((p) => p[1]));
          return (
            <li key={s.name} className="space-y-1 rounded-lg border p-3">
              <div className="flex items-baseline justify-between gap-2">
                <span className="text-sm font-medium">{s.label}</span>
                {last === undefined ? (
                  <Badge variant="outline">no data</Badge>
                ) : (
                  <span className="text-sm">{formatValue(last, s.unit)}</span>
                )}
              </div>
              {chart ? (
                <svg viewBox="0 0 100 30" className="h-16 w-full" role="img" aria-label={`${s.label} over the last ${data.window}`}>
                  <polyline points={chart} fill="none" stroke="currentColor" strokeWidth="1" vectorEffect="non-scaling-stroke" />
                </svg>
              ) : (
                <div className="h-16" />
              )}
              {chart && (
                <p className="text-xs text-muted-foreground">
                  max {formatValue(Math.max(...s.points.map((p) => p[1])), s.unit)}
                </p>
              )}
            </li>
          );
        })}
      </ul>
      <p className="text-xs text-muted-foreground">From CloudWatch, last {data.window}. AWS publishes these every minute.</p>
    </div>
  );
}
