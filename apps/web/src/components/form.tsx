"use client";

import { createContext, useActionState, useContext, useId, useSyncExternalStore, type ReactNode } from "react";
import { useFormStatus } from "react-dom";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { idle, retainedValues, type FormState } from "@/lib/forms";

type Action = (state: FormState, formData: FormData) => Promise<FormState>;

const FormContext = createContext<FormState>(idle);

export function ActionForm({
  action,
  submitLabel,
  children,
  confirm,
  variant = "default",
  className,
  inline = false,
}: {
  action: Action;
  submitLabel: string;
  children?: ReactNode;
  /** Ask the user to confirm before submitting (destructive actions). */
  confirm?: string;
  variant?: "default" | "destructive" | "outline";
  className?: string;
  inline?: boolean;
}) {
  // React resets uncontrolled forms after an action; on errors we refill what the user typed
  // (except passwords and tokens) so they only fix the highlighted fields.
  const [state, formAction] = useActionState(async (prev: FormState, formData: FormData) => {
    const result = await action(prev, formData);
    return result.status === "error" ? { ...result, values: retainedValues(formData) } : result;
  }, idle);
  return (
    <FormContext.Provider value={state}>
      <form
        action={formAction}
        className={className ?? (inline ? "flex flex-wrap items-end gap-2" : "space-y-4")}
        onSubmit={(event) => {
          if (confirm && !window.confirm(confirm)) event.preventDefault();
        }}
        noValidate
      >
        {children}
        <SubmitButton label={submitLabel} variant={variant} />
        <FormMessage state={state} />
      </form>
    </FormContext.Provider>
  );
}

function SubmitButton({ label, variant }: { label: string; variant: "default" | "destructive" | "outline" }) {
  const { pending } = useFormStatus();
  return (
    <Button type="submit" variant={variant} disabled={pending} aria-disabled={pending}>
      {pending ? "Working…" : label}
    </Button>
  );
}

function FormMessage({ state }: { state: FormState }) {
  if (state.status === "idle") return null;
  return (
    <div className="w-full space-y-2" role={state.status === "error" ? "alert" : "status"}>
      {state.message && (
        <p
          className={
            state.status === "error" ? "text-sm text-destructive" : "text-sm text-muted-foreground"
          }
        >
          {state.message}
        </p>
      )}
      {state.secret && <SecretBox secret={state.secret} />}
    </div>
  );
}

function SecretBox({ secret }: { secret: NonNullable<FormState["secret"]> }) {
  // Invitation links are built from the address the user is actually on, not the Host header.
  const origin = useSyncExternalStore(
    noopSubscribe,
    () => window.location.origin,
    () => "",
  );
  const value = secret.kind === "path" ? `${origin}${secret.value}` : secret.value;
  return (
    <div className="space-y-1 rounded-lg border border-dashed p-3">
      <p className="text-sm font-medium">{secret.label}</p>
      <code className="block break-all rounded bg-muted px-2 py-1 text-xs">{value}</code>
      <p className="text-xs text-muted-foreground">
        Copy it now. Nimbora stores only a hash and cannot show it again.
      </p>
    </div>
  );
}

function noopSubscribe(): () => void {
  return () => {};
}

function useFieldError(name: string): string | undefined {
  return useContext(FormContext).fieldErrors?.[name];
}

function useRetained(name: string, fallback: string | undefined): string | undefined {
  return useContext(FormContext).values?.[name] ?? fallback;
}

export function Field({
  name,
  label,
  type = "text",
  defaultValue,
  required,
  autoComplete,
  placeholder,
  hint,
  readOnly,
}: {
  name: string;
  label: string;
  type?: string;
  defaultValue?: string;
  required?: boolean;
  autoComplete?: string;
  placeholder?: string;
  hint?: string;
  readOnly?: boolean;
}) {
  const error = useFieldError(name);
  const value = useRetained(name, defaultValue);
  // Unique per instance: a page can hold several forms with the same field name (one per row),
  // and duplicate ids would point each label at the first matching control.
  const id = useId();
  return (
    <div className="space-y-1.5">
      <Label htmlFor={id}>{label}</Label>
      <Input
        id={id}
        name={name}
        type={type}
        defaultValue={type === "password" ? undefined : value}
        required={required}
        autoComplete={autoComplete}
        placeholder={placeholder}
        readOnly={readOnly}
        aria-invalid={error ? true : undefined}
        aria-describedby={error ? `${id}-error` : hint ? `${id}-hint` : undefined}
      />
      {hint && !error && (
        <p id={`${id}-hint`} className="text-xs text-muted-foreground">
          {hint}
        </p>
      )}
      {error && (
        <p id={`${id}-error`} className="text-xs text-destructive">
          {error}
        </p>
      )}
    </div>
  );
}

export function TextAreaField({
  name,
  label,
  placeholder,
  maxLength,
  rows = 3,
}: {
  name: string;
  label: string;
  placeholder?: string;
  maxLength?: number;
  rows?: number;
}) {
  const error = useFieldError(name);
  const value = useRetained(name, undefined);
  const id = useId();
  return (
    <div className="space-y-1.5">
      <Label htmlFor={id}>{label}</Label>
      <textarea
        id={id}
        name={name}
        rows={rows}
        maxLength={maxLength}
        defaultValue={value}
        placeholder={placeholder}
        aria-invalid={error ? true : undefined}
        aria-describedby={error ? `${id}-error` : undefined}
        className="w-full rounded-lg border bg-transparent px-2.5 py-1.5 text-sm outline-none focus-visible:border-ring focus-visible:ring-3 focus-visible:ring-ring/50 aria-invalid:border-destructive"
      />
      {error && (
        <p id={`${id}-error`} className="text-xs text-destructive">
          {error}
        </p>
      )}
    </div>
  );
}

export function SelectField({
  name,
  label,
  options,
  defaultValue,
  hideLabel,
}: {
  name: string;
  label: string;
  options: readonly { value: string; label: string }[];
  defaultValue?: string;
  hideLabel?: boolean;
}) {
  const error = useFieldError(name);
  const value = useRetained(name, defaultValue);
  // Unique per instance: a page can hold several forms with the same field name (one per row),
  // and duplicate ids would point each label at the first matching control.
  const id = useId();
  return (
    <div className="space-y-1.5">
      <Label htmlFor={id} className={hideLabel ? "sr-only" : undefined}>
        {label}
      </Label>
      <select
        id={id}
        name={name}
        defaultValue={value}
        aria-invalid={error ? true : undefined}
        className="h-8 rounded-lg border border-input bg-transparent px-2 text-sm outline-none focus-visible:border-ring focus-visible:ring-3 focus-visible:ring-ring/50"
      >
        {options.map((o) => (
          <option key={o.value} value={o.value}>
            {o.label}
          </option>
        ))}
      </select>
      {error && <p className="text-xs text-destructive">{error}</p>}
    </div>
  );
}

export function CheckboxField({
  name,
  label,
  defaultChecked,
}: {
  name: string;
  label: string;
  defaultChecked?: boolean;
}) {
  return (
    <label className="flex items-center gap-2 text-sm">
      <input type="checkbox" name={name} defaultChecked={defaultChecked} className="size-4" />
      {label}
    </label>
  );
}

export function CheckboxGroup({
  name,
  legend,
  options,
  defaultValues = [],
}: {
  name: string;
  legend: string;
  options: readonly { value: string; label: string }[];
  defaultValues?: readonly string[];
}) {
  const error = useFieldError(name);
  return (
    <fieldset className="space-y-2">
      <legend className="text-sm font-medium">{legend}</legend>
      <div className="grid gap-1 sm:grid-cols-2">
        {options.map((o) => (
          <label key={o.value} className="flex items-center gap-2 text-sm">
            <input
              type="checkbox"
              name={name}
              value={o.value}
              defaultChecked={defaultValues.includes(o.value)}
              className="size-4"
            />
            <code className="text-xs">{o.label}</code>
          </label>
        ))}
      </div>
      {error && <p className="text-xs text-destructive">{error}</p>}
    </fieldset>
  );
}
