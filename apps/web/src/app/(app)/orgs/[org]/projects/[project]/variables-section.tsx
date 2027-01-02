import { ActionForm, CheckboxField, Field } from "@/components/form";
import { Badge } from "@/components/ui/badge";
import type { ApiClient } from "@/lib/api/client";
import { seg } from "@/lib/api/client";
import { variablesSchema, type Environment, type EnvironmentStatus, type Org } from "@/lib/api/schemas";

import { deleteVariable, setVariable } from "../../actions";

/** An environment's variables. Secrets are write-only: the API never returns their values. */
export async function EnvironmentVariables({
  api,
  org,
  projectSlug,
  env,
  target,
}: {
  api: ApiClient;
  org: Org;
  projectSlug: string;
  env: Environment;
  target: EnvironmentStatus["target"];
}) {
  const path = `/api/v1/orgs/${seg(org.slug)}/projects/${seg(projectSlug)}/environments/${seg(env.name)}/variables`;
  const result = await api.get(path, variablesSchema);
  if (!result.ok) return null;
  const { variables, secrets_enabled, needed } = result.data;
  const canWrite = org.permissions.includes("variables:write");

  return (
    <details>
      <summary className="cursor-pointer font-medium">
        Variables and secrets ({variables.length})
      </summary>
      <div className="mt-2 space-y-3">
        {target === "site" ? (
          <p className="text-muted-foreground">
            Static sites have no server, so they do not read variables. Variables set here are kept but
            not used.
          </p>
        ) : (
          <p className="text-muted-foreground">
            The app reads these as environment variables. Changes apply on the next deployment.
            {target === "aws"
              ? " On AWS, secrets are stored in your account's Secrets Manager and given to the app when it starts."
              : ""}
          </p>
        )}
        {needed.length > 0 && (
          <p role="status">
            The app&apos;s settings expect{" "}
            {needed.map((n, i) => (
              <span key={n}>
                {i > 0 && ", "}
                <code className="font-mono text-xs">{n}</code>
              </span>
            ))}
            , which {needed.length === 1 ? "is" : "are"} not set.
          </p>
        )}
        {variables.length > 0 && (
          <ul className="divide-y rounded-lg border">
            {variables.map((v) => (
              <li key={v.name} className="flex flex-wrap items-center justify-between gap-2 p-2">
                <span className="flex min-w-0 items-center gap-2">
                  <code className="font-mono text-xs">{v.name}</code>
                  {v.secret ? (
                    <Badge variant="outline">secret</Badge>
                  ) : (
                    <span className="truncate font-mono text-xs text-muted-foreground" title={v.value ?? ""}>
                      {v.value === "" ? "(empty)" : v.value}
                    </span>
                  )}
                </span>
                {canWrite && (
                  <ActionForm
                    inline
                    variant="outline"
                    confirm={`Delete ${v.name} from ${env.name}?`}
                    action={deleteVariable.bind(null, org.slug, projectSlug, env.name, v.name)}
                    submitLabel="Delete"
                  />
                )}
              </li>
            ))}
          </ul>
        )}
        {canWrite && (
          <div className="max-w-md">
            <ActionForm action={setVariable.bind(null, org.slug, projectSlug, env.name)} submitLabel="Save variable">
              <Field name="name" label="Variable name" placeholder="DATABASE_URL" required autoComplete="off" />
              <Field
                name="value"
                label="Value"
                type="password"
                autoComplete="off"
                hint="Saving an existing name replaces its value. Secret values cannot be shown again."
              />
              {secrets_enabled ? (
                <CheckboxField name="secret" label="Secret (write-only, encrypted)" defaultChecked />
              ) : (
                <p className="text-xs text-muted-foreground">
                  Secrets are off: the instance operator has not set NIMBORA_SECRETS_KEY. Plain variables still
                  work.
                </p>
              )}
            </ActionForm>
          </div>
        )}
      </div>
    </details>
  );
}
