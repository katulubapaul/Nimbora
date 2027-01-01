import { describe, expect, it } from "vitest";

import type { ApiError } from "./api/client";
import { formFields, fromApiError, fromZodError, retainedValues, safeNext } from "./forms";
import { orgCreate, tokenCreate } from "./validation";

describe("safeNext", () => {
  it.each([
    ["/orgs/acme", "/orgs/acme"],
    ["/invitations/accept?token=nbi_x", "/invitations/accept?token=nbi_x"],
    [undefined, "/orgs"],
    ["", "/orgs"],
    ["https://evil.example", "/orgs"],
    ["//evil.example", "/orgs"],
    ["/\\evil.example", "/orgs"],
    ["javascript:alert(1)", "/orgs"],
  ])("safeNext(%j) → %j", (input, expected) => {
    expect(safeNext(input)).toBe(expected);
  });
});

describe("fromApiError", () => {
  it("maps validation problems to field errors", () => {
    const error: ApiError = {
      kind: "http",
      status: 422,
      message: "One or more fields are invalid.",
      problem: {
        type: "urn:nimbora:problem:validation-error",
        title: "Request validation failed",
        status: 422,
        errors: [
          { loc: ["body", "slug"], msg: "String should match pattern", type: "string_pattern_mismatch" },
          { loc: ["query", "limit"], msg: "ignored", type: "x" },
        ],
      },
    };
    expect(fromApiError(error)).toEqual({
      status: "error",
      message: "One or more fields are invalid.",
      fieldErrors: { slug: "String should match pattern" },
    });
  });

  it("hides transport details behind a generic message", () => {
    expect(fromApiError({ kind: "network", message: "ECONNREFUSED 10.0.0.3" }).message).not.toContain(
      "10.0.0.3",
    );
  });
});

describe("validation", () => {
  it("normalizes and checks slugs", () => {
    expect(orgCreate.parse({ name: "Acme", slug: " ACME " }).slug).toBe("acme");
    const bad = orgCreate.safeParse({ name: "Acme", slug: "-acme" });
    expect(bad.success).toBe(false);
    if (!bad.success) expect(fromZodError(bad.error).fieldErrors).toHaveProperty("slug");
  });

  it("requires at least one known token scope", () => {
    expect(tokenCreate.safeParse({ name: "ci", scopes: [], expires_in_days: "30" }).success).toBe(false);
    expect(tokenCreate.safeParse({ name: "ci", scopes: ["root"], expires_in_days: "30" }).success).toBe(false);
    const ok = tokenCreate.parse({ name: "ci", scopes: ["project:read"], expires_in_days: "30" });
    expect(ok.expires_in_days).toBe(30);
  });

  it("formFields keeps the first string value per key", () => {
    const fd = new FormData();
    fd.append("a", "1");
    fd.append("a", "2");
    fd.append("b", "x");
    expect(formFields(fd)).toEqual({ a: "1", b: "x" });
  });
});

describe("retainedValues", () => {
  it("keeps ordinary fields but never passwords, tokens, or framework fields", () => {
    const fd = new FormData();
    fd.append("email", "a@example.com");
    fd.append("password", "secret-pass");
    fd.append("new_password", "secret-2");
    fd.append("invitation_token", "nbi_x");
    fd.append("$ACTION_ID_abc", "");
    fd.append("value", "a-secret-variable");
    fd.append("secret_url", "https://hooks.slack.com/services/x");
    expect(retainedValues(fd)).toEqual({ email: "a@example.com" });
  });
});
