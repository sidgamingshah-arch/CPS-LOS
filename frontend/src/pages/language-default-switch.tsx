/**
 * Theme O week 4 — the default-language switch (Masters › LANGUAGE). The DEFAULT language is governed: what a person with
 * no preference sees and what a counterparty whose preference names no language is written to. It changes only
 * through this act: one person requests it with a reason, a DIFFERENT person approves (both LANGUAGE records move in
 * one act) or rejects it. The SHIPPED language — the code's own text — never changes.
 *
 * Coverage (translations, applicant templates, reason-code texts) is stated, never a gate.
 */
import { useState } from "react";
import { languageDefault } from "../api";
import { useApp } from "../app-context";
import { sodReason } from "../authz";
import { loadI18n } from "../i18n";
import {
  Button, Card, DataTable, Field, GateButton, KeyValue, Notice, RefusalNotice, Select, StatusChip, useAction, useAsync,
} from "../ui";

type Coverage = {
  basis?: string; uiTranslationEntries?: number; uiNamespaces?: string[];
  applicantTemplatesPresent?: string[]; applicantTemplatesMissing?: string[]; reasonCodesWithoutCustomerText?: string[];
};
type Lang = { language: string; label?: string; version: number; default: boolean; coverage?: Coverage };
type Switch = {
  id: number; from: string; to: string; fromVersion: number; toVersion: number; reason: string; status: string;
  requestedBy: string; requestedAt?: string; decidedBy?: string; decidedAt?: string; decisionComment?: string;
};
type Listing = { current: { language: string; version?: number; shipped: string }; languages: Lang[]; switches: Switch[] };

const MIN = 10;
const list = (xs?: string[]) => (xs && xs.length ? xs.join(", ") : "none");

function CoverageView({ c }: { c?: Coverage }) {
  if (!c) return null;
  if (c.basis === "SHIPPED") return <div className="small muted">The shipped language: every screen and notice is written in it.</div>;
  return (
    <KeyValue keyPrefix="cov" items={[
      ["Screen translations", `${c.uiTranslationEntries ?? 0} texts (${list(c.uiNamespaces)})`],
      ["Applicant templates held", list(c.applicantTemplatesPresent)],
      ["Applicant templates missing", list(c.applicantTemplatesMissing)],
      ["Reason codes without a customer text", list(c.reasonCodesWithoutCustomerText)],
    ]} />
  );
}

export default function LanguageDefaultSwitchPanel() {
  const ctx = useApp();
  const q = useAsync<Listing>(() => languageDefault.list() as Promise<Listing>, []);
  const { run, busy, refusal, refusalKind } = useAction();
  const [to, setTo] = useState("");
  const [reason, setReason] = useState("");
  const data = q.data;
  const labelOf = (code: string) => data?.languages.find((l) => l.language === code)?.label ?? code;
  const candidates = (data?.languages ?? []).filter((l) => !l.default);
  const pending = (data?.switches ?? []).find((s) => s.status === "PENDING");
  const target = candidates.find((l) => l.language === to);
  const afterApply = () => { q.reload(); void loadI18n(true); };

  const request = () => run(() => languageDefault.request(to, reason.trim(), ctx.actor), {
    success: `Switch to ${labelOf(to)} requested — a different person approves it`, reload: q.reload,
    onDone: () => { setReason(""); setTo(""); },
  });
  const sod = pending ? sodReason(ctx.actor, { maker: pending.requestedBy, makerRole: "requester", rule: "REQUESTER ≠ APPROVER" }) : null;
  const approve = (s: Switch) => run(() => languageDefault.approve(s.id, ctx.actor), {
    confirm: {
      title: `Make ${labelOf(s.to)} the default language?`, confirmLabel: "Approve and switch",
      body: `Both Language records move now: ${labelOf(s.to)} becomes the default instead of ${labelOf(s.from)}. A person with no preference, and a counterparty whose preference names no language, will get ${labelOf(s.to)}.`,
    },
    success: "Default language switched", onDone: afterApply,
  });
  const reject = (s: Switch) => run((input) => languageDefault.reject(s.id, String(input?.comment ?? "").trim(), ctx.actor), {
    confirm: {
      title: "Reject this switch?", tone: "danger", confirmLabel: "Reject",
      body: "Nothing changes; the request is kept as rejected.",
      fields: [{ name: "comment", label: "Why", kind: "textarea", required: true, min: MIN, hint: `At least ${MIN} characters.` }],
    },
    success: "Switch rejected", reload: q.reload,
  });

  return (
    <Card title="Default language" sub="What a person with no preference sees, and what an applicant with no language preference is written to.">
      {q.error && <Notice kind="err" title="Couldn't read the default-language switch">{q.error}</Notice>}
      {data && (
        <div data-language-default={data.current.language}>
          <KeyValue keyPrefix="cur" items={[
            ["Default language", `${labelOf(data.current.language)} (${data.current.language})`],
            ["Shipped language", `${labelOf(data.current.shipped)} (${data.current.shipped}) — the code's own text; it never changes`],
          ]} />
          {pending ? (
            <div className="mt-8" data-switch-pending={pending.id}>
              <Notice kind="warn" title={`Switch ${pending.id} awaits approval`}>
                {labelOf(pending.from)} → {labelOf(pending.to)}, requested by {pending.requestedBy}: {pending.reason}
              </Notice>
              <CoverageView c={data.languages.find((l) => l.language === pending.to)?.coverage} />
              <div className="btnrow mt-8">
                <GateButton allowed={!sod} reason={sod} busy={busy} onClick={() => approve(pending)}
                  consequence="This records the approval and moves both Language records." nextOwner="No one: the switch applies at once.">Approve…</GateButton>
                <GateButton kind="danger" allowed={!sod} reason={sod} reasonInNotice busy={busy} onClick={() => reject(pending)}>Reject…</GateButton>
              </div>
            </div>
          ) : (
            <div className="mt-8">
              <div className="form-grid">
                <Field label="Make the default">
                  <Select value={to} onChange={setTo} placeholder="Choose a language…" autoSingle={false}
                    options={candidates.map((l) => ({ code: l.language, label: `${l.label ?? l.language} (${l.language})` }))} />
                </Field>
                <Field label="Reason" required hint={`At least ${MIN} characters. A different person approves.`}>
                  <textarea rows={2} value={reason} onChange={(e) => setReason(e.target.value)} aria-label="Reason for the switch" />
                </Field>
              </div>
              {target && <CoverageView c={target.coverage} />}
              <Button busy={busy} disabled={!to || reason.trim().length < MIN} onClick={request}>Request the switch</Button>
            </div>
          )}
          {data.switches.length > 0 && (
            <div className="mt-8">
              <DataTable<Switch> id="language-default-switches" minimal rows={data.switches} rowKey={(s) => String(s.id)}
                initialSort={{ key: "id", dir: "desc" }}
                columns={[
                  { key: "id", header: "Switch", align: "right" },
                  { key: "from", header: "From", render: (s) => labelOf(s.from) },
                  { key: "to", header: "To", render: (s) => labelOf(s.to) },
                  { key: "status", header: "Status", render: (s) => <StatusChip status={s.status} /> },
                  { key: "requestedBy", header: "Requested by" },
                  { key: "decidedBy", header: "Decided by", render: (s) => s.decidedBy ?? "—" },
                  { key: "reason", header: "Reason" },
                ]} />
            </div>
          )}
        </div>
      )}
      {refusal && <RefusalNotice message={refusal} kind={refusalKind ?? undefined} />}
    </Card>
  );
}
