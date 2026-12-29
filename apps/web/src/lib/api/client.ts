import { z } from "zod";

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
  /** Bearer token (session or API token). */
  token?: string;
  /** Extra headers forwarded on every request (e.g. user-agent, x-forwarded-for). */
  forwardHeaders?: Record<string, string>;
}

type Method = "GET" | "POST" | "PUT" | "PATCH" | "DELETE";

export interface RequestOptions {
  body?: unknown;
  /** Multipart body (file uploads). Mutually exclusive with `body`. */
  formData?: FormData;
  timeoutMs?: number;
  /** Non-2xx statuses whose body is still a valid `T` (e.g. 503 readiness). */
  acceptStatuses?: readonly number[];
  query?: Record<string, string | number | undefined>;
}

/** Schema for endpoints that answer 204 No Content. */
export const noContent = z.undefined();

/**
 * Typed client for the Nimbora API. Expected failures (network errors, timeouts, non-2xx
 * responses, responses that do not match the schema) are returned, never thrown.
 */
export class ApiClient {
  private readonly baseUrl: string;
  private readonly timeoutMs: number;
  private readonly fetchImpl: typeof fetch;
  private readonly headers: Record<string, string>;

  constructor({ baseUrl, timeoutMs = 5000, fetchImpl, token, forwardHeaders }: ApiClientOptions) {
    this.baseUrl = baseUrl.replace(/\/+$/, "");
    this.timeoutMs = timeoutMs;
    this.fetchImpl = fetchImpl ?? fetch;
    this.headers = { accept: "application/json", ...forwardHeaders };
    if (token) this.headers.authorization = `Bearer ${token}`;
  }

  async request<T>(
    method: Method,
    path: string,
    schema: z.ZodType<T>,
    { body, formData, acceptStatuses = [], query, timeoutMs }: RequestOptions = {},
  ): Promise<ApiResult<T>> {
    const url = new URL(`${this.baseUrl}${path}`);
    for (const [key, value] of Object.entries(query ?? {})) {
      if (value !== undefined) url.searchParams.set(key, String(value));
    }
    const headers = { ...this.headers };
    if (body !== undefined) headers["content-type"] = "application/json";
    const timeout = timeoutMs ?? this.timeoutMs;

    let response: Response;
    try {
      response = await this.fetchImpl(url.toString(), {
        method,
        headers,
        body: formData ?? (body === undefined ? undefined : JSON.stringify(body)),
        cache: "no-store",
        redirect: "error",
        signal: AbortSignal.timeout(timeout),
      });
    } catch (err) {
      const isTimeout = err instanceof DOMException && err.name === "TimeoutError";
      return {
        ok: false,
        error: isTimeout
          ? { kind: "timeout", message: `No response within ${timeout} ms` }
          : { kind: "network", message: "The Nimbora API could not be reached" },
      };
    }

    let data: unknown = undefined;
    if (response.status !== 204) {
      try {
        data = await response.json();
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
    }

    if (!response.ok && !acceptStatuses.includes(response.status)) {
      const problem = problemSchema.safeParse(data);
      return {
        ok: false,
        error: {
          kind: "http",
          status: response.status,
          message: problem.success
            ? (problem.data.detail ?? problem.data.title)
            : `HTTP ${response.status}`,
          problem: problem.success ? problem.data : undefined,
        },
      };
    }

    const parsed = schema.safeParse(data);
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

  get<T>(path: string, schema: z.ZodType<T>, options?: RequestOptions) {
    return this.request("GET", path, schema, options);
  }

  post<T>(path: string, schema: z.ZodType<T>, body?: unknown) {
    return this.request("POST", path, schema, { body });
  }

  patch<T>(path: string, schema: z.ZodType<T>, body: unknown) {
    return this.request("PATCH", path, schema, { body });
  }

  delete(path: string) {
    return this.request("DELETE", path, noContent);
  }

  readiness(): Promise<ApiResult<Readiness>> {
    return this.get("/readyz", readinessSchema, { acceptStatuses: [503] });
  }

  systemInfo(): Promise<ApiResult<SystemInfo>> {
    return this.get("/api/v1/system/info", systemInfoSchema);
  }
}

/** Map API validation errors to form field names (`["body", "email"]` → `email`). */
export function fieldErrors(error: ApiError): Record<string, string> {
  const result: Record<string, string> = {};
  for (const issue of error.problem?.errors ?? []) {
    const field = issue.loc[0] === "body" ? issue.loc[1] : undefined;
    if (typeof field === "string" && !(field in result)) result[field] = issue.msg;
  }
  return result;
}

/** Encode a path segment from user-controlled data. */
export function seg(value: string): string {
  return encodeURIComponent(value);
}
