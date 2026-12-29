import type { z } from "zod";

import {
  problemSchema,
  readinessSchema,
  systemInfoSchema,
  type Problem,
  type Readiness,
  type SystemInfo,
} from "./schemas";

export type ApiErrorKind = "network" | "timeout" | "http" | "invalid_response";

export interface ApiError {
  kind: ApiErrorKind;
  message: string;
  status?: number;
  problem?: Problem;
}

export type ApiResult<T> = { ok: true; data: T; status: number } | { ok: false; error: ApiError };

export interface ApiClientOptions {
  baseUrl: string;
  timeoutMs?: number;
  fetchImpl?: typeof fetch;
}

/**
 * Minimal typed client for the Nimbora API. Expected failures (network errors, timeouts,
 * non-2xx responses, responses that do not match the schema) are returned, never thrown.
 */
export class ApiClient {
  private readonly baseUrl: string;
  private readonly timeoutMs: number;
  private readonly fetchImpl: typeof fetch;

  constructor({ baseUrl, timeoutMs = 3000, fetchImpl }: ApiClientOptions) {
    this.baseUrl = baseUrl.replace(/\/+$/, "");
    this.timeoutMs = timeoutMs;
    this.fetchImpl = fetchImpl ?? fetch;
  }

  /**
   * GET `path` and validate the body with `schema`.
   * `acceptStatuses` lists non-2xx statuses whose body is still a valid `T` (e.g. 503 readiness).
   */
  async get<T>(
    path: string,
    schema: z.ZodType<T>,
    acceptStatuses: readonly number[] = [],
  ): Promise<ApiResult<T>> {
    let response: Response;
    try {
      response = await this.fetchImpl(`${this.baseUrl}${path}`, {
        method: "GET",
        headers: { accept: "application/json" },
        cache: "no-store",
        signal: AbortSignal.timeout(this.timeoutMs),
      });
    } catch (err) {
      const isTimeout = err instanceof DOMException && err.name === "TimeoutError";
      return {
        ok: false,
        error: isTimeout
          ? { kind: "timeout", message: `No response within ${this.timeoutMs} ms` }
          : { kind: "network", message: "The Nimbora API could not be reached" },
      };
    }

    let body: unknown;
    try {
      body = await response.json();
    } catch {
      return {
        ok: false,
        error: {
          kind: "invalid_response",
          status: response.status,
          message: "The API returned a response that is not JSON",
        },
      };
    }

    if (!response.ok && !acceptStatuses.includes(response.status)) {
      const problem = problemSchema.safeParse(body);
      return {
        ok: false,
        error: {
          kind: "http",
          status: response.status,
          message: problem.success ? problem.data.title : `HTTP ${response.status}`,
          problem: problem.success ? problem.data : undefined,
        },
      };
    }

    const parsed = schema.safeParse(body);
    if (!parsed.success) {
      return {
        ok: false,
        error: {
          kind: "invalid_response",
          status: response.status,
          message: "The API response did not match the expected format",
        },
      };
    }
    return { ok: true, data: parsed.data, status: response.status };
  }

  readiness(): Promise<ApiResult<Readiness>> {
    return this.get("/readyz", readinessSchema, [503]);
  }

  systemInfo(): Promise<ApiResult<SystemInfo>> {
    return this.get("/api/v1/system/info", systemInfoSchema);
  }
}
