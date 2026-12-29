import { z } from "zod";

import { environmentKinds, permissions, roles } from "./api/schemas";

// Client-side checks mirror the API's rules for fast feedback. The API remains the authority.

export const slug = z
  .string()
  .trim()
  .toLowerCase()
  .regex(/^[a-z0-9]([a-z0-9-]{0,38}[a-z0-9])?$/, {
    message: "Use 1–40 lowercase letters, numbers, or hyphens (not at the start or end).",
  });

export const name = z.string().trim().min(1, "Enter a name.").max(100);

export const orgCreate = z.object({ name, slug });
export const orgUpdate = z.object({ name });

export const projectCreate = z.object({
  name,
  slug,
  description: z.string().trim().max(500).optional(),
});

export const environmentCreate = z.object({
  name: slug,
  kind: z.enum(environmentKinds),
  protected: z.boolean(),
});

export const invitationCreate = z.object({
  email: z.email("Enter a valid email address.").max(320),
  role: z.enum(roles),
});

export const roleChange = z.object({ role: z.enum(roles) });

export const tokenCreate = z.object({
  name,
  scopes: z.array(z.enum(permissions)).min(1, "Choose at least one permission."),
  expires_in_days: z.coerce.number().int().min(1).max(365),
});

export const profileUpdate = z.object({
  display_name: z.string().trim().min(1, "Enter your name.").max(100),
  ui_mode: z.enum(["simple", "advanced"]),
});

export const passwordChange = z.object({
  current_password: z.string().min(1, "Enter your current password.").max(256),
  new_password: z.string().min(12, "Use at least 12 characters.").max(128),
});
