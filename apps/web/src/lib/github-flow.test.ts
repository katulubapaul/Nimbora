import { describe, expect, it } from "vitest";

import { decodeFlow, encodeFlow, nextAfterSignIn, outcomeFor, outcomeMessage, stateMatches } from "./github-flow";

const state = "abcdefghijklmnopqrstuvwxyz0123456789_-ABCDE";

describe("GitHub flow cookie", () => {
  it("round-trips", () => {
    const flow = { p: "signin" as const, s: state, n: "/orgs/acme" };
    expect(decodeFlow(encodeFlow(flow))).toEqual(flow);
  });

  it.each([undefined, "", "not-base64!", Buffer.from("{}").toString("base64url"),
    encodeFlow({ p: "signin", s: "short" }), "x".repeat(2000)])("rejects %j", (value) => {
    expect(decodeFlow(value)).toBeNull();
  });

  it("requires the callback state to equal the cookie state", () => {
    const flow = { p: "signin" as const, s: state };
    expect(stateMatches(flow, state)).toBe(true);
    expect(stateMatches(flow, state + "x")).toBe(false);
    expect(stateMatches(flow, null)).toBe(false);
    expect(stateMatches(null, state)).toBe(false);
  });

  it("only redirects to same-site paths after sign-in", () => {
    expect(nextAfterSignIn({ p: "signin", s: state, n: "//evil.example" }, false)).toBe("/orgs");
    expect(nextAfterSignIn({ p: "signin", s: state, n: "/orgs/acme" }, false)).toBe("/orgs/acme");
    expect(nextAfterSignIn({ p: "signin", s: state, n: "/orgs/acme" }, true)).toBe("/orgs");
  });
});

describe("outcomes", () => {
  it("maps API problems to messages", () => {
    const err = (type: string) => ({
      kind: "http" as const, message: "x", status: 409,
      problem: { type: `urn:nimbora:problem:${type}`, title: "t", status: 409 },
    });
    expect(outcomeFor(err("github-email-exists"))).toBe("email-exists");
    expect(outcomeFor(err("something-else"))).toBe("failed");
    expect(outcomeFor({ kind: "network", message: "down" })).toBe("failed");
    expect(outcomeMessage("email-exists")).toMatch(/link GitHub in Settings/);
    expect(outcomeMessage("<script>")).toBeNull();
    expect(outcomeMessage(["state"])).toBeNull();
  });
});
