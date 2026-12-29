import type { Metadata } from "next";

import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import type { ApiError } from "@/lib/api/client";
import { serverApi } from "@/lib/api/server";

export const metadata: Metadata = { title: "System status" };

const checkLabels: Record<string, string> = {
  database: "PostgreSQL",
  redis: "Redis / Valkey",
};

function describeError(error: ApiError): string {
  switch (error.kind) {
    case "network":
      return "The web app could not reach the Nimbora API. Check that the API is running and that NIMBORA_API_URL is correct.";
    case "timeout":
      return `The Nimbora API did not respond in time (${error.message}).`;
    case "http":
      return `The API returned an error: ${error.message}${error.status ? ` (HTTP ${error.status})` : ""}.`;
    case "invalid_response":
      return "The API responded, but not in the expected format. The web app and API versions may not match.";
  }
}

export default async function StatusPage() {
  const api = await serverApi();
  const [readiness, info] = await Promise.all([api.readiness(), api.systemInfo()]);

  return (
    <div className="space-y-6">
      <div className="space-y-1">
        <h1 className="font-heading text-2xl font-semibold tracking-tight">System status</h1>
        <p className="text-sm text-muted-foreground">
          Live readiness of this Nimbora installation, checked when the page loads.
        </p>
      </div>

      {readiness.ok ? (
        <Card>
          <CardHeader>
            <div className="flex items-center justify-between gap-2">
              <CardTitle>API</CardTitle>
              <Badge variant={readiness.data.status === "ok" ? "default" : "destructive"}>
                {readiness.data.status === "ok" ? "Operational" : "Degraded"}
              </Badge>
            </div>
            <CardDescription>
              {info.ok
                ? `Nimbora ${info.data.version}, API ${info.data.api_version}`
                : "Version information unavailable"}
            </CardDescription>
          </CardHeader>
          <CardContent>
            <ul className="divide-y text-sm">
              {Object.entries(readiness.data.checks).map(([name, check]) => (
                <li key={name} className="flex items-center justify-between py-2">
                  <span>{checkLabels[name] ?? name}</span>
                  <span className="flex items-center gap-3">
                    <span className="tabular-nums text-muted-foreground">
                      {check.latency_ms.toFixed(1)} ms
                    </span>
                    <Badge variant={check.status === "ok" ? "secondary" : "destructive"}>
                      {check.status === "ok" ? "OK" : "Unavailable"}
                    </Badge>
                  </span>
                </li>
              ))}
            </ul>
          </CardContent>
        </Card>
      ) : (
        <Card role="alert">
          <CardHeader>
            <div className="flex items-center justify-between gap-2">
              <CardTitle>API</CardTitle>
              <Badge variant="destructive">Unreachable</Badge>
            </div>
            <CardDescription>{describeError(readiness.error)}</CardDescription>
          </CardHeader>
        </Card>
      )}
    </div>
  );
}
