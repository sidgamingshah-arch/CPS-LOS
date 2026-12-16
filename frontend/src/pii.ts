/**
 * pii.ts — PII masking in lists (G3, DPDP Act 2023), governed by the PII_MASKING_POLICY master.
 *
 * One rule, the same as helix-common PiiMaskingPolicy: a field a policy identifier names (PAN, Aadhaar, passport,
 * Emirates ID, DIN …) is shown masked — all but the last `keepLast` characters replaced by `maskChar`, a malformed
 * value masked whole — in every DataTable column keyed by that field, its filter text and its CSV, for a reader who
 * holds none of the policy's `unmaskedRoles`. Masking changes what a list SHOWS, never what is stored or sent.
 *
 * The policy is read once from config-service (Master Data → PII_MASKING_POLICY / DEFAULT, maker-checker); when it
 * cannot be read the shipped default below applies, labelled BUILT_IN_DEFAULT (byte-identical to the Java seed).
 */
import { useSyncExternalStore } from "react";

export type PiiRule = { kind: string; label?: string; fields: string[]; pattern?: string; keepLast?: number };
export type PiiPolicy = { identifiers: PiiRule[]; unmaskedRoles: string[]; maskChar?: string };

export const BUILT_IN_PII_POLICY: PiiPolicy = {
  identifiers: [
    { kind: "PAN", label: "Permanent Account Number", fields: ["pan", "panNumber", "pan_no", "panNo"], pattern: "^[A-Z]{5}[0-9]{4}[A-Z]$", keepLast: 4 },
    { kind: "AADHAAR", label: "Aadhaar number", fields: ["aadhaar", "aadhaarNumber", "aadhaarNo", "uid"], pattern: "^[0-9]{4}\\s?[0-9]{4}\\s?[0-9]{4}$", keepLast: 4 },
    { kind: "PASSPORT", label: "Passport number", fields: ["passport", "passportNumber", "passportNo"], pattern: "^[A-Z][0-9]{7}$", keepLast: 3 },
    { kind: "EMIRATES_ID", label: "Emirates ID", fields: ["emiratesId", "emiratesIdNumber"], pattern: "^784-?[0-9]{4}-?[0-9]{7}-?[0-9]$", keepLast: 4 },
    { kind: "DIN", label: "Director Identification Number", fields: ["din"], pattern: "^[0-9]{8}$", keepLast: 4 },
  ],
  unmaskedRoles: ["COMPLIANCE", "DATA_PROTECTION_OFFICER", "CAD_OPS", "CREDIT_OPS"],
  maskChar: "•",
};

let policy: PiiPolicy = BUILT_IN_PII_POLICY;
let source: "MASTER" | "BUILT_IN_DEFAULT" = "BUILT_IN_DEFAULT";
let version = 0;
let loading: Promise<void> | null = null;
const listeners = new Set<() => void>();

function emit() {
  version++;
  listeners.forEach((l) => l());
}

function asPolicy(p: any): PiiPolicy | null {
  if (!p || !Array.isArray(p.identifiers)) return null;
  return {
    identifiers: p.identifiers.filter((i: any) => i && Array.isArray(i.fields)).map((i: any) => ({
      kind: String(i.kind ?? ""), label: i.label ? String(i.label) : undefined, fields: i.fields.map(String),
      pattern: i.pattern ? String(i.pattern) : undefined, keepLast: typeof i.keepLast === "number" ? i.keepLast : 4,
    })),
    unmaskedRoles: Array.isArray(p.unmaskedRoles) ? p.unmaskedRoles.map(String) : [],
    maskChar: typeof p.maskChar === "string" && p.maskChar ? p.maskChar : "•",
  };
}

/** Read the governed policy once (a failed read keeps the built-in default, labelled). */
export function loadPiiPolicy(fetcher: () => Promise<any>): Promise<void> {
  if (loading) return loading;
  loading = fetcher().then((rec) => {
    const p = asPolicy(rec?.payload ?? rec);
    if (p) {
      policy = p;
      source = "MASTER";
      emit();
    }
    // ui-contract: allow optional-read — the governed policy is an override; unread, the built-in default stays (BUILT_IN_DEFAULT)
  }).catch(() => {});
  return loading;
}

function subscribe(l: () => void) {
  listeners.add(l);
  return () => listeners.delete(l);
}

/** The policy in force (re-renders when the governed record arrives). */
export function usePiiPolicy(): { policy: PiiPolicy; source: string; version: number } {
  const v = useSyncExternalStore(subscribe, () => version, () => version);
  return { policy, source, version: v };
}

export function piiRuleFor(p: PiiPolicy, fieldKey: string): PiiRule | null {
  const k = fieldKey.toLowerCase();
  for (const r of p.identifiers) if (r.fields.some((f) => f.toLowerCase() === k)) return r;
  return null;
}

export function isUnmasked(p: PiiPolicy, roles: readonly string[] | undefined): boolean {
  return !!roles && roles.some((r) => p.unmaskedRoles.includes(r));
}

/** The masked text of one value under its rule (the same rule as PiiMaskingPolicy.mask). */
export function maskValue(value: unknown, rule: PiiRule, maskChar = "•"): string {
  if (value == null) return "";
  const v = String(value).trim();
  if (!v) return v;
  let wellFormed = true;
  if (rule.pattern) {
    try { wellFormed = new RegExp(rule.pattern).test(v); } catch { wellFormed = false; }
  }
  const keep = wellFormed ? Math.min(rule.keepLast ?? 4, Math.max(0, v.length - 2)) : 0;
  let out = "";
  for (let i = 0; i < v.length - keep; i++) out += /\s/.test(v[i]) ? " " : maskChar;
  return out + v.slice(v.length - keep);
}
