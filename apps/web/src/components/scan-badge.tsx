import { Badge } from "@/components/ui/badge";
import type { ScanSummary } from "@/lib/api/schemas";

/** A one-line verdict for an image scan. */
export function ScanBadge({ scan, enabled }: { scan: ScanSummary | undefined; enabled: boolean }) {
  if (!enabled) return null;
  if (!scan) return <Badge variant="outline">not scanned</Badge>;
  if (scan.status === "queued" || scan.status === "running") return <Badge variant="outline">scanning…</Badge>;
  if (scan.status === "failed") return <Badge variant="outline">scan failed</Badge>;
  if (scan.critical) return <Badge variant="destructive">{scan.critical} critical</Badge>;
  if (scan.high) return <Badge variant="outline">{scan.high} high</Badge>;
  return <Badge variant="secondary">no critical or high</Badge>;
}
