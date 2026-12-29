import type { Metadata } from "next";

import { ActionForm, Field, SelectField } from "@/components/form";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { seg } from "@/lib/api/client";
import {
  invitationSchema,
  memberSchema,
  pageSchema,
  roles,
  type Role,
} from "@/lib/api/schemas";
import { requireOrg, requireUser, unwrap } from "@/lib/api/server";

import { changeRole, inviteMember, removeMember, revokeInvitation } from "../actions";

export const metadata: Metadata = { title: "Members" };

const roleHelp: Record<Role, string> = {
  owner: "Everything, including managing owners",
  admin: "Manage members, settings, and deletions",
  developer: "Create and change projects and environments",
  viewer: "Read-only access",
};

export default async function MembersPage({ params }: PageProps<"/orgs/[org]/members">) {
  const { org: slug } = await params;
  const [{ api, me }, org] = await Promise.all([requireUser(), requireOrg(slug)]);
  const base = `/api/v1/orgs/${seg(org.slug)}`;
  const members = unwrap(
    await api.get(`${base}/members`, pageSchema(memberSchema), { query: { limit: 200 } }),
  );
  const canManage = org.permissions.includes("member:write");
  const isOwner = org.permissions.includes("owner:manage");
  const invitations = canManage
    ? unwrap(await api.get(`${base}/invitations`, pageSchema(invitationSchema), { query: { limit: 50 } }))
    : null;
  const pending = invitations?.items.filter((i) => i.status === "pending") ?? [];
  const assignable = roles.filter((r) => isOwner || r !== "owner");

  return (
    <div className="space-y-8">
      <section aria-labelledby="members-heading" className="space-y-3">
        <h2 id="members-heading" className="font-heading text-lg font-semibold">
          Members
        </h2>
        <ul className="divide-y rounded-xl border">
          {members.items.map((m) => {
            const self = m.user_id === me.id;
            const manageable = canManage && (isOwner || m.role !== "owner");
            return (
              <li key={m.user_id} className="flex flex-wrap items-center justify-between gap-3 p-3">
                <div>
                  <p className="font-medium">
                    {m.display_name} {self && <span className="text-muted-foreground">(you)</span>}
                  </p>
                  <p className="text-sm text-muted-foreground">{m.email}</p>
                </div>
                <div className="flex flex-wrap items-end gap-2">
                  {manageable ? (
                    <ActionForm
                      inline
                      variant="outline"
                      action={changeRole.bind(null, org.slug, m.user_id)}
                      submitLabel="Change role"
                    >
                      <SelectField
                        name="role"
                        label={`Role for ${m.display_name}`}
                        hideLabel
                        defaultValue={m.role}
                        options={assignable.map((r) => ({ value: r, label: r }))}
                      />
                    </ActionForm>
                  ) : (
                    <Badge variant="secondary">{m.role}</Badge>
                  )}
                  {(self || manageable) && (
                    <ActionForm
                      inline
                      variant="destructive"
                      confirm={self ? `Leave ${org.name}?` : `Remove ${m.display_name}?`}
                      action={removeMember.bind(null, org.slug, m.user_id, self)}
                      submitLabel={self ? "Leave" : "Remove"}
                    />
                  )}
                </div>
              </li>
            );
          })}
        </ul>
      </section>

      {canManage && (
        <>
          <Card className="max-w-md">
            <CardHeader>
              <CardTitle>Invite someone</CardTitle>
              <CardDescription>
                Nimbora does not send email yet. You will get a link to share with them.
              </CardDescription>
            </CardHeader>
            <CardContent>
              <ActionForm action={inviteMember.bind(null, org.slug)} submitLabel="Create invitation">
                <Field name="email" label="Email" type="email" required />
                <SelectField
                  name="role"
                  label="Role"
                  defaultValue="developer"
                  options={assignable.map((r) => ({ value: r, label: `${r}: ${roleHelp[r]}` }))}
                />
              </ActionForm>
            </CardContent>
          </Card>

          <section aria-labelledby="invites-heading" className="space-y-3">
            <h2 id="invites-heading" className="font-heading text-lg font-semibold">
              Pending invitations
            </h2>
            {pending.length > 0 ? (
              <ul className="divide-y rounded-xl border">
                {pending.map((inv) => (
                  <li key={inv.id} className="flex flex-wrap items-center justify-between gap-3 p-3">
                    <div className="text-sm">
                      <p className="font-medium">{inv.email}</p>
                      <p className="text-muted-foreground">
                        {inv.role} · expires {new Date(inv.expires_at).toLocaleDateString("en")}
                      </p>
                    </div>
                    <ActionForm
                      inline
                      variant="outline"
                      action={revokeInvitation.bind(null, org.slug, inv.id)}
                      submitLabel="Revoke"
                    />
                  </li>
                ))}
              </ul>
            ) : (
              <p className="text-sm text-muted-foreground">No pending invitations.</p>
            )}
          </section>
        </>
      )}
    </div>
  );
}
