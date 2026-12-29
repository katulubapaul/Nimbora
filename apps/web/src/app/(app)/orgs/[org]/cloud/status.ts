import type { Connection } from "@/lib/api/schemas";

export const connectionStatusVariant = {
  pending: "outline",
  verifying: "outline",
  verified: "secondary",
  failed: "destructive",
} as const satisfies Record<Connection["status"], "outline" | "secondary" | "destructive">;

export const connectionStatusLabel: Record<Connection["status"], string> = {
  pending: "not verified",
  verifying: "verifying",
  verified: "verified",
  failed: "failed",
};
