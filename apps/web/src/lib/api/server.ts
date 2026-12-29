import "server-only";

import { ApiClient } from "./client";

/**
 * Server-side API client. `NIMBORA_API_URL` is read at request time and is never exposed to the
 * browser (no `NEXT_PUBLIC_` prefix).
 */
export function serverApi(): ApiClient {
  return new ApiClient({ baseUrl: process.env.NIMBORA_API_URL ?? "http://localhost:8000" });
}
