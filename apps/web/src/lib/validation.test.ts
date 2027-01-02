import { describe, expect, it } from "vitest";

import { connectionCreate, deployBuild, githubSource, networkPlan, roleArn, specConfirm, variableSet, domainAdd, ruleCreate, webhookChannelCreate, assistantQuestion, appSizeSet, autoApproveSet, aiEndpointSet } from "./validation";

const baseSpec = {
  runtime: "python",
  framework: "fastapi",
  runtime_version: "",
  package_manager: "uv",
  install_command: "uv sync",
  build_command: "",
  start_command: "uv run uvicorn main:app",
  output_directory: "",
  dockerfile: "",
  port: "8000",
  services: ["postgres"],
  env_vars: "DATABASE_URL, SECRET_KEY\nDEBUG",
};

describe("specConfirm", () => {
  it("normalizes empty strings, ports, and env var lists", () => {
    const out = specConfirm.parse(baseSpec);
    expect(out.build_command).toBeNull();
    expect(out.port).toBe(8000);
    expect(out.env_vars).toEqual(["DATABASE_URL", "SECRET_KEY", "DEBUG"]);
  });

  it("accepts the repository root as a static output directory", () => {
    expect(specConfirm.parse({ ...baseSpec, runtime: "static", output_directory: "." }).output_directory).toBe(".");
  });

  it.each([
    [{ start_command: "uvicorn main:app\nrm -rf /" }, "start_command"],
    [{ output_directory: "./dist" }, "output_directory"],
    [{ port: "70000" }, "port"],
    [{ env_vars: "lower_case" }, "env_vars"],
    [{ output_directory: "../dist" }, "output_directory"],
    [{ runtime: "php" }, "runtime"],
  ])("rejects %j", (patch, field) => {
    const result = specConfirm.safeParse({ ...baseSpec, ...patch });
    expect(result.success).toBe(false);
    if (!result.success) expect(result.error.issues[0]?.path[0]).toBe(field);
  });
});

describe("githubSource", () => {
  const repo = "01a2c270-a831-7f1c-ab82-22038045a244:9001";
  it("accepts a repository with optional branch and root", () => {
    expect(githubSource.parse({ repo, branch: "", root_directory: "apps/web" }).root_directory).toBe("apps/web");
  });
  it.each([
    { repo: "9001", branch: "", root_directory: "" },
    { repo, branch: "../main", root_directory: "" },
    { repo, branch: "", root_directory: "../../etc" },
  ])("rejects %j", (input) => {
    expect(githubSource.safeParse(input).success).toBe(false);
  });
});

describe("deployBuild", () => {
  it("accepts a build ID", () => {
    const id = "0b8a2f4e-3c1d-4e5f-8a9b-0c1d2e3f4a5b";
    expect(deployBuild.parse({ build_id: id }).build_id).toBe(id);
  });

  it.each(["", "latest", "../builds/x"])("rejects %j", (build_id) => {
    expect(deployBuild.safeParse({ build_id }).success).toBe(false);
  });
});

describe("cloud connections", () => {
  it("accepts regions and role ARNs", () => {
    expect(connectionCreate.parse({ name: "Prod", default_region: " eu-west-1 " }).default_region).toBe("eu-west-1");
    expect(roleArn.parse({ role_arn: "arn:aws:iam::123456789012:role/ops/NimboraAccess-abc" }).role_arn).toContain("ops/");
  });

  it.each([
    "arn:aws:iam::12345678901:role/x",
    "arn:aws:iam::123456789012:user/alice",
    "arn:aws-cn:iam::123456789012:role/x",
    "arn:aws:iam::123456789012:role/bad name",
  ])("rejects role ARN %j", (role_arn) => {
    expect(roleArn.safeParse({ role_arn }).success).toBe(false);
  });

  it("rejects unknown regions", () => {
    expect(connectionCreate.safeParse({ name: "x", default_region: "mars-1" }).success).toBe(false);
  });
});

describe("networkPlan", () => {
  it("accepts private /16 to /20 networks", () => {
    expect(networkPlan.parse({ region: "eu-west-1", cidr_block: " 10.40.0.0/16 " }).cidr_block).toBe("10.40.0.0/16");
    expect(networkPlan.safeParse({ region: "eu-west-1", cidr_block: "172.16.0.0/20" }).success).toBe(true);
  });

  it.each(["8.8.0.0/16", "10.0.0.0/24", "10.0.0.0/8", "10.40.0.0"])("rejects %j", (cidr_block) => {
    expect(networkPlan.safeParse({ region: "eu-west-1", cidr_block }).success).toBe(false);
  });
});

describe("variableSet", () => {
  it("accepts app variable names and values", () => {
    expect(variableSet.parse({ name: " DATABASE_URL ", value: "postgres://x", secret: true }).name).toBe("DATABASE_URL");
    expect(variableSet.safeParse({ name: "_X", value: "", secret: false }).success).toBe(true);
  });

  it.each(["PORT", "NIMBORA_URL", "AWS_REGION", "ECS_X", "lower", "1X", "A-B"])("rejects name %j", (name) => {
    expect(variableSet.safeParse({ name, value: "x", secret: false }).success).toBe(false);
  });

  it("rejects values over 32 KiB (counted in bytes) and NUL characters", () => {
    expect(variableSet.safeParse({ name: "A", value: "é".repeat(16 * 1024 + 1), secret: false }).success).toBe(false);
    expect(variableSet.safeParse({ name: "A", value: "a\u0000b", secret: false }).success).toBe(false);
  });
});

describe("domainAdd", () => {
  it("normalizes host names", () => {
    expect(domainAdd.parse({ hostname: " WWW.Example.com. " }).hostname).toBe("www.example.com");
  });

  it.each(["https://example.com", "example.com/x", "*.example.com", "localhost", "a..b.com", "-a.example.com"])(
    "rejects %j",
    (hostname) => {
      expect(domainAdd.safeParse({ hostname }).success).toBe(false);
    },
  );
});

describe("alerts", () => {
  it("coerces rule numbers and bounds the duration", () => {
    const ok = ruleCreate.parse({ name: "Busy", metric: "cpu", threshold: "80", duration_minutes: "5", channel_ids: [] });
    expect([ok.threshold, ok.duration_minutes]).toEqual([80, 5]);
    expect(ruleCreate.safeParse({ name: "x", metric: "cpu", threshold: "1", duration_minutes: "61", channel_ids: [] }).success).toBe(false);
    expect(ruleCreate.safeParse({ name: "x", metric: "disk", threshold: "1", duration_minutes: "5", channel_ids: [] }).success).toBe(false);
  });

  it("requires a web URL (the API enforces https)", () => {
    expect(webhookChannelCreate.safeParse({ name: "S", url: "https://hooks.slack.com/services/x" }).success).toBe(true);
    expect(webhookChannelCreate.safeParse({ name: "S", url: "ftp://hooks.example.com/x" }).success).toBe(false);
    expect(webhookChannelCreate.safeParse({ name: "S", url: "hooks.example.com" }).success).toBe(false);
  });
});

describe("assistantQuestion", () => {
  it("trims and bounds questions", () => {
    expect(assistantQuestion.parse({ question: "  why?  " }).question).toBe("why?");
    expect(assistantQuestion.safeParse({ question: "   " }).success).toBe(false);
    expect(assistantQuestion.safeParse({ question: "x".repeat(2001) }).success).toBe(false);
  });
});

describe("appSizeSet and autoApproveSet", () => {
  it("accepts known sizes and 1–4 tasks", () => {
    expect(appSizeSet.parse({ app_size: "large", app_tasks: "2" })).toEqual({ app_size: "large", app_tasks: 2 });
    expect(appSizeSet.safeParse({ app_size: "huge", app_tasks: "1" }).success).toBe(false);
    expect(appSizeSet.safeParse({ app_size: "small", app_tasks: "5" }).success).toBe(false);
  });
  it("only allows low-risk kinds to be auto-approved", () => {
    expect(autoApproveSet.parse({ kinds: ["rollback"] }).kinds).toEqual(["rollback"]);
    expect(autoApproveSet.safeParse({ kinds: ["database_size"] }).success).toBe(false);
    expect(autoApproveSet.safeParse({ kinds: ["app_size"] }).success).toBe(false);
  });
});

describe("aiEndpointSet", () => {
  it("needs a full URL and a model", () => {
    expect(aiEndpointSet.safeParse({ base_url: "https://llm.example.com/v1", model: "m", api_key: "" }).success).toBe(true);
    expect(aiEndpointSet.safeParse({ base_url: "llm.example.com", model: "m", api_key: "" }).success).toBe(false);
    expect(aiEndpointSet.safeParse({ base_url: "https://llm.example.com/v1", model: " ", api_key: "" }).success).toBe(false);
  });
});
