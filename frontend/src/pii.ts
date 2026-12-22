/**
 * pii.ts — PII masking in lists (G3, DPDP Act 2023), governed by the PII_MASKING_POLICY master.
 *
 * One rule, the same as helix-common PiiMaskingPolicy: a field a policy identifier names (PAN, Aadhaar, passport,
 * Emirates ID, DIN …) is shown masked — all but the last `keepLast` characters replaced by `maskChar`, a malformed
 * value masked whole — in every DataTable column keyed by that field, its filter text and its CSV, for a reader who
 * holds none of the policy's `unmaskedRoles`. Masking changes what a list SHOWS, never what is stored or sent.
 *
 * The policy is read once per identity from config-service (Master Data → PII_MASKING_POLICY / DEFAULT, maker-checker)
 * as a keyed query; when it cannot be read the shipped default below applies, labelled BUILT_IN_DEFAULT
 * (byte-identical to the Java seed).
 */
import { useQuery } from "@tanstack/react-query";
import { masters } from "./api";
import { qk } from "./query";

export type PiiRule = { kind: string; label?: string; fields: string[]; pattern?: string; keepLast?: number };
export type PiiPolicy = { identifiers: PiiRule[]; unmaskedRoles: string[]; maskChar?: string };

export const BUILT_IN_PII_POLICY: PiiPolicy = {
  identifiers: [
    { kind: "PAN", label: "Permanent Account Number", fields: ["pan", "panNumber", "pan_no", "panNo"], pattern: "^[A-Z]{5}[0-9]{4}[A-Z]$", keepLast: 4 },
    { kind: "AADHAAR", label: "Aadhaar number", fields: ["aadhaar", "aadhaarNumber", "aadhaarNo", "uid"], pattern: "^[0-9]{4}\\s?[0-9]{4}\\s?[0-9]{4}$", keepLast: 4 },
    { kind: "PASSPORT", label: "Passport number", fields: ["passport", "passportNumber", "passportNo"], pattern: "^[A-Z][0-9]{7}$", keepLast: 3 },
    { kind: "EMIRATES_ID", label: "Emirates ID", fields: ["emiratesId", "emiratesIdNumber"], pattern: "^784-?[0-9]{4}-?[0-9]{7}-?[0-9]$", keepLast: 4 },
    { kind: "DIN", label: "Director Identification Number", fields: ["din"], pattern: "^[0-9]{8}$", keepLast: 4 },
    // Theme P: a person's Bahrain CPR, date of birth and nationality (the People list keys its columns so)
    { kind: "CPR", label: "Bahrain CPR (personal number)", fields: ["cpr", "cprNumber"], pattern: "^[0-9]{9}$", keepLast: 3 },
    { kind: "DATE_OF_BIRTH", label: "Date of birth", fields: ["dateOfBirth"], keepLast: 0 },
    { kind: "NATIONALITY", label: "Nationality", fields: ["nationality"], pattern: "^[A-Z]{2}$", keepLast: 0 },
  ],
  unmaskedRoles: ["COMPLIANCE", "DATA_PROTECTION_OFFICER", "CAD_OPS", "CREDIT_OPS"],
  maskChar: "•",
};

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

/**
 * The policy in force for `actor`: a keyed query on the app's query client (query.ts `qk.piiPolicy(actor)`), read
 * once per identity and shared by every list on screen. The key carries the actor, so a different person never reads
 * the previous person's cached answer, and the cache is reset when the identity changes (query.ts resetForIdentity).
 * Until the master answers, and when it cannot be read, the built-in default applies, labelled BUILT_IN_DEFAULT.
 */
export function usePiiPolicy(actor: string): { policy: PiiPolicy; source: "MASTER" | "BUILT_IN_DEFAULT"; version: number } {
  const q = useQuery({
    queryKey: qk.piiPolicy(actor),
    queryFn: () => masters.active("PII_MASKING_POLICY", "DEFAULT")
      .then((rec: any) => asPolicy(rec?.payload ?? rec))
      // ui-contract: allow optional-read — the governed policy is an override; unread, the built-in default stays (BUILT_IN_DEFAULT)
      .catch(() => null),
    // An unread policy (null) is re-read soon rather than cached for the session: the built-in default applies only
    // until the governed one can be read.
    staleTime: (query) => (query.state.data == null ? 30_000 : Infinity),
    refetchInterval: (query) => (query.state.data == null ? 30_000 : false),
  });
  const p = q.data ?? null;
  return { policy: p ?? BUILT_IN_PII_POLICY, source: p ? "MASTER" : "BUILT_IN_DEFAULT", version: q.dataUpdatedAt };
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
