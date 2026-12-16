/**
 * FIELD_POLICY on a form, in one component (docs: Master Data → "Field rules"). A form evaluates its policy
 * once (`useFormPolicy(formKey, values)`) and renders each governed field through `PolicyField`, which applies
 * the policy's label / help text, static or conditional hiding, and static or conditional "required" mark. The
 * field `name` is the server request's own field key, so the same rule the server enforces on submit
 * (helix-common `FieldPolicyService.enforceRecord`) is the one the screen shows. Labels and hints also pass
 * through the bank's nomenclature (inside `Field`). With no policy authored, a form renders exactly as before.
 */
import React from "react";
import { Field, type AskField } from "./ui";
import { evalPolicy, useFieldPolicy, type FieldSpec, type FieldState } from "./field-policy";
import { term } from "./nomenclature";

export type FormPolicy = Record<string, FieldState>;

/** A form's FIELD_POLICY evaluated against its current values (empty until loaded, or with no policy). */
export function useFormPolicy(formKey: string, values: Record<string, any>): FormPolicy {
  return evalPolicy(useFieldPolicy(formKey), values);
}

function blank(v: unknown): boolean {
  return v === undefined || v === null || String(v).trim() === "";
}

/**
 * The fields the policy makes required that are still blank (hidden fields excluded), named as the screen names
 * them — the policy's label, else the form's own label, through the nomenclature. For a form's "missing" list.
 */
export function policyMissing(policy: FormPolicy, values: Record<string, any>, labels: Record<string, string>): string[] {
  const out: string[] = [];
  for (const [field, st] of Object.entries(policy)) {
    if (!st.required || st.hidden) continue;
    if (!blank(values[field])) continue;
    out.push(term(st.label || labels[field] || field));
  }
  return out;
}

/** True when the policy hides this field (statically, or because its visibleWhen does not hold). */
export function policyHidden(policy: FormPolicy, name: string): boolean {
  return policy[name]?.hidden === true;
}

export function PolicyField({ policy, name, label, hint, required, error, children }: {
  policy: FormPolicy; name: string; label: string; hint?: string; required?: boolean; error?: string | null;
  children: React.ReactNode;
}) {
  const st = policy[name];
  if (st?.hidden) return null;
  return (
    <Field label={st?.label || label} hint={st?.help || hint} required={Boolean(required || st?.required)} error={error}>
      {children}
    </Field>
  );
}

/**
 * FIELD_POLICY on a confirm dialog's field list (`useConfirm` / `run({confirm: {fields}})`), whose values are
 * only known once it is submitted: the STATIC parts apply here — label / help, `hidden: true`, `required: true`;
 * a conditional rule (visibleWhen / requiredWhen) is enforced by the server on submit. `names` maps a dialog
 * field to the request field the policy names when they differ (e.g. milestone → milestoneSequence).
 */
export function policyAskFields(specs: FieldSpec[], fields: AskField[], names: Record<string, string> = {}): AskField[] {
  const by = new Map(specs.filter((x) => x.field).map((x) => [x.field, x]));
  const out: AskField[] = [];
  for (const f of fields) {
    const sp = by.get(names[f.name] ?? f.name);
    if (!sp) { out.push(f); continue; }
    if (sp.hidden === true) continue;
    out.push({ ...f, label: sp.label || f.label, hint: sp.help || f.hint, required: Boolean(f.required || sp.required === true) });
  }
  return out;
}
