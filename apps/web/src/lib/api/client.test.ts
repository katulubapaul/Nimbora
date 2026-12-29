import { describe, expect, it, vi } from "vitest";
import { z } from "zod";

import { ApiClient } from "./client";

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json" },
  });
}

function clientWith(fetchImpl: typeof fetch, timeoutMs = 1000): ApiClient {
  return new ApiClient({ baseUrl: "http://api.test/", timeoutMs, fetchImpl });
}

const readyBody = {
  status: "ok",
  checks: {
    database: { status: "ok", latency_ms: 1.2 },
    redis: { status: "ok", latency_ms: 0.4 },
  },
};

describe("ApiClient", () => {
  it("parses a healthy readiness response and strips the trailing slash from baseUrl", async () => {
    const fetchImpl = vi.fn<typeof fetch>().mockResolvedValue(jsonResponse(readyBody));
    const result = await clientWith(fetchImpl).readiness();

    expect(fetchImpl).toHaveBeenCalledWith(
      "http://api.test/readyz",
      expect.objectContaining({ method: "GET", cache: "no-store" }),
    );
    expect(result).toEqual({ ok: true, status: 200, data: readyBody });
  });

  it("treats a 503 readiness body as valid data", async () => {
    const degraded = {
      status: "degraded",
      checks: { database: { status: "error", latency_ms: 2000 } },
    };
    const result = await clientWith(async () => jsonResponse(degraded, 503)).readiness();
    expect(result).toEqual({ ok: true, status: 503, data: degraded });
  });

  it("returns problem details for other HTTP errors", async () => {
    const problem = {
      type: "urn:nimbora:problem:not-found",
      title: "Not Found",
      status: 404,
      request_id: "abc",
    };
    const result = await clientWith(async () => jsonResponse(problem, 404)).systemInfo();
    expect(result.ok).toBe(false);
    if (!result.ok) {
      expect(result.error).toMatchObject({ kind: "http", status: 404, message: "Not Found" });
      expect(result.error.problem?.request_id).toBe("abc");
    }
  });

  it("rejects responses that do not match the schema", async () => {
    const result = await clientWith(async () =>
      jsonResponse({ name: "something-else", version: "1", api_version: "v1" }),
    ).systemInfo();
    expect(result).toMatchObject({ ok: false, error: { kind: "invalid_response" } });
  });

  it("rejects non-JSON bodies", async () => {
    const result = await clientWith(async () => new Response("<html>", { status: 200 })).systemInfo();
    expect(result).toMatchObject({ ok: false, error: { kind: "invalid_response" } });
  });

  it("reports network failures without throwing", async () => {
    const result = await clientWith(async () => {
      throw new TypeError("fetch failed");
    }).readiness();
    expect(result).toMatchObject({ ok: false, error: { kind: "network" } });
  });

  it("reports timeouts", async () => {
    const hanging: typeof fetch = (_input, init) =>
      new Promise((_resolve, reject) => {
        init?.signal?.addEventListener("abort", () => reject(init.signal?.reason));
      });
    const result = await clientWith(hanging, 20).readiness();
    expect(result).toMatchObject({ ok: false, error: { kind: "timeout" } });
  });
});

describe("ApiClient requests", () => {
  it("sends the bearer token, JSON body, forwarded headers, and query", async () => {
    const fetchImpl = vi.fn<typeof fetch>().mockResolvedValue(
      jsonResponse({ name: "nimbora", version: "1", api_version: "v1" }),
    );
    const client = new ApiClient({
      baseUrl: "http://api.test",
      token: "nbs_secret",
      forwardHeaders: { "user-agent": "browser" },
      fetchImpl,
    });
    await client.request("POST", "/api/v1/system/info", z.unknown(), {
      body: { a: 1 },
      query: { limit: 5, cursor: undefined },
    });
    const [url, init] = fetchImpl.mock.calls[0]!;
    expect(url).toBe("http://api.test/api/v1/system/info?limit=5");
    expect(init?.body).toBe('{"a":1}');
    expect(init?.headers).toMatchObject({
      authorization: "Bearer nbs_secret",
      "content-type": "application/json",
      "user-agent": "browser",
    });
    expect(init?.redirect).toBe("error");
  });

  it("handles 204 No Content", async () => {
    const client = clientWith(async () => new Response(null, { status: 204 }));
    expect(await client.delete("/api/v1/orgs/acme/tokens/x")).toEqual({
      ok: true,
      status: 204,
      data: undefined,
    });
  });

  it("prefers the problem detail as the error message", async () => {
    const client = clientWith(async () =>
      jsonResponse(
        { type: "urn:nimbora:problem:conflict", title: "Conflict", status: 409, detail: "Slug taken." },
        409,
      ),
    );
    const result = await client.post("/api/v1/orgs", z.unknown(), {});
    expect(result).toMatchObject({ ok: false, error: { kind: "http", status: 409, message: "Slug taken." } });
  });
});
