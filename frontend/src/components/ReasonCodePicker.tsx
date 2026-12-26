/**
 * Theme K reason codes on screen (U1e). The governed lists are DECLINE_REASON (on a DECLINE), RETURN_REASON (on a
 * send-back) and AMENDMENT_REASON (on a facility amendment); the server validates a named code before anything is
 * written (an unknown or inactive one is 400 REASON_CODE_UNKNOWN) and stays the gate.
 *
 * A code is OPTIONAL everywhere here: with none chosen the request carries no `reasonCode` key at all, so it is
 * byte-identical to the request before the picker existed. Only ACTIVE records whose payload does not say
 * `active: false` are offered (the server's own usable rule, ReasonCodes.usable). Labels go through term(). When the
 * list cannot be read the picker offers nothing and says so with a DegradedNotice naming the list (contract §6.2): a
 * confirm dialog carries it in its body (`ReasonCodesUnreadable`, `withReasonCodeNotice`), a form in place of the picker.
 * The act can still be recorded without a code. While the list is still loading, the field reads "Loading codes…" and
 * offers no code, rather than being left out without a word.
 */
import React from "react";
import { masters } from "../api";
import { term } from "../nomenclature";
import { DegradedNotice, Field, Select, useAsync, type AskField, type SelectOption } from "../ui";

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

/** The act a code is recorded on, as the notice names it. */
const ACT_LABEL: Record<ReasonCodeType, string> = {
  DECLINE_REASON: "the decline",
  RETURN_REASON: "the send-back",
  AMENDMENT_REASON: "the amendment",
};

/** The list could not be read and holds no code from an earlier read: nothing can be offered. */
function unreadable(codes: ReasonCodes): boolean {
  return !!codes.error && codes.options.length === 0;
}

/** Still loading, with no code from an earlier read. */
function stillLoading(codes: ReasonCodes): boolean {
  return codes.loading && !codes.error && codes.options.length === 0;
}

/**
 * The confirm-dialog field for a code (useAction / useConfirm `fields`). Never required; "No reason code" is the empty
 * choice. None when the list was read and offers no code, or could not be read (the dialog body then carries
 * `ReasonCodesUnreadable`). While the list is still loading, a field that offers no code and says it is loading: the
 * dialog does not re-render its fields, so the hint says how to choose one.
 */
export function reasonCodeFields(type: ReasonCodeType, codes: ReasonCodes, name = "reasonCode"): AskField[] {
  if (stillLoading(codes)) {
    return [{
      name, label: `${LIST_LABEL[type]} (optional)`, kind: "select", options: [], placeholder: "Loading codes…",
      hint: "The governed list was still loading when this dialog opened: cancel and open it again to choose a code, "
        + `or go on and ${ACT_LABEL[type]} is recorded without one.`,
    }];
  }
  if (codes.options.length === 0) return [];
  return [{
    name, label: `${LIST_LABEL[type]} (optional)`, kind: "select", options: codes.options,
    placeholder: "No reason code",
    hint: "From the governed list; leave it empty to record the reason in the text only.",
  }];
}

/**
 * The DegradedNotice (contract §6.2) for a list that could not be read: it names the list and says the act is recorded
 * without a code. Nothing when the list was read (or still offers codes from an earlier read).
 */
export function ReasonCodesUnreadable({ type, codes }: { type: ReasonCodeType; codes: ReasonCodes }) {
  if (!unreadable(codes)) return null;
  return (
    <div data-reason-codes-unreadable={type}>
      <DegradedNotice source={term(`${LIST_LABEL[type]} list`)} error={codes.error}>
        no reason code can be chosen; {ACT_LABEL[type]} is recorded without one
      </DegradedNotice>
    </div>
  );
}

/**
 * A confirm dialog's body with the notice after it when the list could not be read; otherwise the body itself,
 * unchanged.
 */
export function withReasonCodeNotice(body: React.ReactNode, type: ReasonCodeType, codes: ReasonCodes): React.ReactNode {
  if (!unreadable(codes)) return body;
  return <>{body}<ReasonCodesUnreadable type={type} codes={codes} /></>;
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
  if (unreadable(c)) return <ReasonCodesUnreadable type={type} codes={c} />;
  if (stillLoading(c)) {
    return (
      <span data-reason-codes-loading={type}>
        <Field label={`${LIST_LABEL[type]} (optional)`}>
          <Select value="" onChange={() => undefined} options={[]} placeholder="Loading codes…" autoSingle={false}
            disabled ariaLabel={LIST_LABEL[type]} />
        </Field>
      </span>
    );
  }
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
