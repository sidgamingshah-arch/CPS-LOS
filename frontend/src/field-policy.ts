/**
 * Config-driven dynamic screen behaviour (FIELD_POLICY) — the UI convenience layer.
 *
 * A business form fetches its field specs once from the FIELD_POLICY master (via the
 * helix-common `/api/field-policy/{formKey}` endpoint) and applies, per field:
 *   - label / help text overrides,
 *   - conditional visibility (visibleWhen) / static hide (hidden),
 *   - conditional-required (requiredWhen) / static required.
 *
 * The SAME condition ops the server evaluates are evaluated here client-side against the
 * current form values (PRESENT | BLANK | EQ | NE | IN | GT | GTE | LT | LTE; a field may name another form's
 * value as "FORM.field", supplied as facts), so the screen stays in lock-step
 * with server enforcement. But the SERVER is authoritative — `FieldPolicyService.enforce`
 * is the gate; hiding a field here never bypasses it. When the policy is empty (no master,
 * config-service down, or the form has no policy) the form behaves exactly as it does today.
 */
import { useEffect, useState } from "react";
import { fieldPolicy } from "./api";

export type FieldCondition = { field: string; op: string; value?: any; values?: any[] };

export type FieldSpec = {
  field: string;
  label?: string;
  help?: string;
  hidden?: boolean;
  required?: boolean;
  requiredSeverity?: string;
  visibleWhen?: FieldCondition;
  requiredWhen?: FieldCondition;
};

export type FieldState = { hidden: boolean; required: boolean; label?: string; help?: string };

const cache = new Map<string, FieldSpec[]>();
const inflight = new Map<string, Promise<FieldSpec[]>>();

async function fetchPolicy(formKey: string): Promise<FieldSpec[]> {
  const cached = cache.get(formKey);
  if (cached) return cached;
  const existing = inflight.get(formKey);
  if (existing) return existing;
  const p = fieldPolicy.get(formKey)
    .then((res) => {
      const specs = (res?.fields || []) as FieldSpec[];
      cache.set(formKey, specs);
      return specs;
    })
    .catch(() => {
      cache.set(formKey, []);   // negative cache; a re-seed + reload refreshes it
      return [];
    })
    .finally(() => inflight.delete(formKey));
  inflight.set(formKey, p);
  return p;
}

/** React hook: a form's field specs (empty until first load / on any failure). */
export function useFieldPolicy(formKey: string): FieldSpec[] {
  const [specs, setSpecs] = useState<FieldSpec[]>(() => cache.get(formKey) || []);
  useEffect(() => {
    let alive = true;
    fetchPolicy(formKey).then((s) => { if (alive) setSpecs(s); });
    return () => { alive = false; };
  }, [formKey]);
  return specs;
}

/** The forms whose FIELD_POLICY the screens apply — read once at sign-in, so a form opens already governed. */
export const POLICY_FORMS = ["ORIGINATION_APPLICATION", "COUNTERPARTY_ONBOARDING", "FACILITY", "COLLATERAL", "DRAWDOWN_REQUEST"];

/** Fetch these forms' policies into the cache now (failures cache empty, as on a form's own first read). */
export function prefetchFieldPolicies(formKeys: string[] = POLICY_FORMS) {
  for (const k of formKeys) void fetchPolicy(k);
}

let lastRefresh = 0;

/** Re-read the governed forms' policies (throttled to once a minute) — e.g. when the window regains focus. */
export function refreshFieldPolicies() {
  const now = Date.now();
  if (now - lastRefresh < 60_000) return;
  lastRefresh = now;
  for (const k of POLICY_FORMS) cache.delete(k);
  prefetchFieldPolicies();
}

/** Imperative cache reset — call after an admin approves a new FIELD_POLICY revision. */
export function invalidateFieldPolicy(formKey?: string) {
  if (formKey) cache.delete(formKey);
  else cache.clear();
}

function isBlank(v: any): boolean {
  return v === undefined || v === null || String(v).trim() === "";
}

function num(v: any): number | null {
  if (v === undefined || v === null || String(v).trim() === "") return null;
  // A plain decimal only — the same pattern as helix-common FieldPolicyService.number (never hex / "Infinity").
  const t = String(v).trim();
  if (!/^[-+]?(\d+(\.\d*)?|\.\d+)([eE][-+]?\d+)?$/.test(t)) return null;
  const n = Number(t);
  return Number.isFinite(n) ? n : null;
}

/** Evaluate one visibleWhen / requiredWhen condition against the current form values. */
function holds(cond: FieldCondition | undefined, values: Record<string, any>): boolean {
  if (!cond) return false;
  const raw = values[cond.field];
  const present = !isBlank(raw);
  const value = raw == null ? "" : String(raw).trim();
  switch ((cond.op || "").toUpperCase()) {
    case "PRESENT": return present;
    case "BLANK": return !present;
    case "EQ": return value === String(cond.value ?? "");
    case "NE": return value !== String(cond.value ?? "");
    case "IN": return Array.isArray(cond.values) && cond.values.some((v) => value === String(v));
    // Theme K: numeric comparisons. A blank or non-numeric side never holds (fail-open).
    case "GT": case "GTE": case "LT": case "LTE": {
      const a = num(value), b = num(cond.value);
      if (a === null || b === null) return false;
      const op = cond.op.toUpperCase();
      return op === "GT" ? a > b : op === "GTE" ? a >= b : op === "LT" ? a < b : a <= b;
    }
    default: return false;   // unknown op → not-holding (fail-open, never hides/requires)
  }
}

/**
 * Per-field {hidden, required, label?, help?} for the current values. A field is hidden when
 * statically `hidden:true` OR its `visibleWhen` condition does not hold; it is required when
 * statically `required:true` OR its `requiredWhen` condition holds. Absent visibleWhen ⇒ always
 * visible; absent requiredWhen ⇒ never conditionally-required.
 */
export function evalPolicy(specs: FieldSpec[], values: Record<string, any>,
                           facts?: Record<string, any>): Record<string, FieldState> {
  // Cross-form facts are keyed "FORM.field" (e.g. ORIGINATION_APPLICATION.requestedAmount); this
  // form's own values win on a clash.
  if (facts) values = { ...facts, ...values };
  const out: Record<string, FieldState> = {};
  for (const s of specs) {
    if (!s.field) continue;
    // A condition that names no field or op (an empty editor row) is no condition at all — never "hide always".
    const vw = s.visibleWhen && s.visibleWhen.field && s.visibleWhen.op ? s.visibleWhen : undefined;
    const rw = s.requiredWhen && s.requiredWhen.field && s.requiredWhen.op ? s.requiredWhen : undefined;
    const hidden = s.hidden === true || (vw ? !holds(vw, values) : false);
    const required = s.required === true || (rw ? holds(rw, values) : false);
    out[s.field] = { hidden, required, label: s.label, help: s.help };
  }
  return out;
}
