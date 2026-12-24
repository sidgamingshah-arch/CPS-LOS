/**
 * Theme K reason codes on screen (U1e). The governed lists are DECLINE_REASON (on a DECLINE), RETURN_REASON (on a
 * send-back) and AMENDMENT_REASON (on a facility amendment); the server validates a named code before anything is
 * written (an unknown or inactive one is 400 REASON_CODE_UNKNOWN) and stays the gate.
 *
 * A code is OPTIONAL everywhere here: with none chosen the request carries no `reasonCode` key at all, so it is
 * byte-identical to the request before the picker existed. Only ACTIVE records whose payload does not say
 * `active: false` are offered (the server's own usable rule, ReasonCodes.usable). Labels go through term(). When the
 * list cannot be read the picker offers nothing and says so; the act can still be recorded without a code.
 */
import React from "react";
import { masters } from "../api";
import { term } from "../nomenclature";
import { Field, Select, useAsync, type AskField, type SelectOption } from "../ui";

export type ReasonCodeType = "DECLINE_REASON" | "RETURN_REASON" | "AMENDMENT_REASON";

export type ReasonCodes = { options: SelectOption[]; loading: boolean; error: string | null };

/** The usable codes of one list: ACTIVE records, payload.active not false, labelled "<label> (<CODE>)". */
export function usableReasonOptions(records: any[] | null | undefined): SelectOption[] {
  const out: SelectOption[] = [];
  for (const r of records ?? []) {
    const code = String(r?.recordKey ?? "").trim().toUpperCase();
    if (!code || (r?.status && r.status !== "ACTIVE") || r?.payload?.active === false) continue;
    if (out.some((o) => o.code === code)) continue;
    const label = String(r?.payload?.label ?? "").trim();
    out.push({ code, label: label ? `${term(label)} (${code})` : code });
  }
  return out.sort((a, b) => a.label.localeCompare(b.label));
}

export function useReasonCodes(type: ReasonCodeType, enabled = true): ReasonCodes {
  const rows = useAsync<any[]>(() => (enabled ? masters.list(type) : Promise.resolve([])), [type, enabled]);
  return { options: usableReasonOptions(rows.data), loading: !!rows.loading, error: rows.error ?? null };
}

const LIST_LABEL: Record<ReasonCodeType, string> = {
  DECLINE_REASON: "Decline reason code",
  RETURN_REASON: "Send-back reason code",
  AMENDMENT_REASON: "Amendment reason code",
};

/**
 * The confirm-dialog field for a code (useAction / useConfirm `fields`), or none when the list offers no code.
 * Never required; "No reason code" is the empty choice.
 */
export function reasonCodeFields(type: ReasonCodeType, codes: ReasonCodes, name = "reasonCode"): AskField[] {
  if (codes.options.length === 0) return [];
  return [{
    name, label: `${LIST_LABEL[type]} (optional)`, kind: "select", options: codes.options,
    placeholder: "No reason code",
    hint: "From the governed list; leave it empty to record the reason in the text only.",
  }];
}

/** The chosen code, or undefined (so the key is left out of the request). */
export function chosenReasonCode(v: unknown): string | undefined {
  const s = String(v ?? "").trim();
  return s ? s : undefined;
}

/** A standalone picker for a form outside a dialog. */
export function ReasonCodePicker({ type, value, onChange, codes }: {
  type: ReasonCodeType; value: string; onChange: (v: string) => void; codes?: ReasonCodes;
}) {
  const own = useReasonCodes(type, !codes);
  const c = codes ?? own;
  if (c.error) return <span className="small muted" data-reason-codes-unreadable="">The {term(LIST_LABEL[type]).toLowerCase()} list could not be read; the act can be recorded without a code.</span>;
  if (c.options.length === 0) return null;
  return (
    <span data-reason-code-picker={type}>
      <Field label={`${LIST_LABEL[type]} (optional)`} hint="From the governed list; leave it empty to record the reason in the text only.">
        <Select value={value} onChange={onChange} options={c.options} placeholder="No reason code" autoSingle={false}
          ariaLabel={LIST_LABEL[type]} />
      </Field>
    </span>
  );
}
