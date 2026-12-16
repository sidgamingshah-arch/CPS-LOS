/**
 * Shared by the two config authoring screens (Model Builder, Formula Builder): the pickers a
 * MODEL_DEFINITION / FINANCIAL_TEMPLATE selector is authored with, and the master approve / reject
 * calls their checker queues use.
 *
 * A selector is matched against a deal's own jurisdiction / sector / segment, so it is picked from
 * the same governed vocabularies the deal is captured with (config jurisdictions, CODE_VALUE SECTOR
 * and SEGMENT) instead of being typed. A stored value that is not in the vocabulary (an older or
 * probe record) is kept and shown as such, never displayed as blank.
 */
import { masters } from "../api";
import { useCodes } from "../code-values";
import { Select, type SelectOption } from "../ui";

/** Options plus the current value when it is not among them, so a stored value is never shown as blank. */
export function withCurrent(options: SelectOption[], value: string | null | undefined, note: string): SelectOption[] {
  if (!value || options.some((o) => o.code === value)) return options;
  return [{ code: value, label: `${value} · ${note}` }, ...options];
}

/** The config jurisdictions as Select options (`code · name`). */
export function jurisdictionOptions(rows: any[] | null | undefined): SelectOption[] {
  return (rows ?? []).map((j: any) => ({ code: String(j.code), label: `${j.code} · ${j.name}` }));
}

/** A selector picker over a seeded CODE_VALUE domain; blank means "any". */
/** `id` is forwarded so a wrapping <Field> (which clones one onto its child) labels the select. */
export function SelectorPick({ domain, value, onChange, ariaLabel, id }: {
  domain: "SECTOR" | "SEGMENT"; value: string; onChange: (v: string) => void; ariaLabel: string; id?: string;
}) {
  const codes = useCodes(domain);
  const options = withCurrent(codes.map((c) => ({ code: c.code, label: c.label })), value, `not in ${domain}`);
  return <Select value={value} onChange={onChange} options={options} placeholder="(any)" autoSingle={false} ariaLabel={ariaLabel} id={id} />;
}

// masters.approve / reject forward the checker's note as ?comment= (it reaches the audit trail).
export const approveMaster: (id: number, actor: string, comment?: string) => Promise<any> = masters.approve;
export const rejectMaster: (id: number, actor: string, comment?: string) => Promise<any> = masters.reject;
