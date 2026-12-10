import { useState } from "react";
import { cad, fmt } from "../api";
import { useApp } from "../app-context";
import {
  AsyncState, Button, DataTable, Field, GateButton, GovFlow, HumanBadge, KeyValue, Modal, NavLink, Notice,
  Panel, Progress, ProvenanceBadge, RefusalNotice, Select, StatusChip, ValueView, humanizeKey, useAction, useAiCapability, useAsync,
  type Tone,
} from "../ui";

/**
 * CAD AI document verification (capability cad-doc-ai). An advisory check over ONE checklist item:
 * a signature comparison (claimed vs on-file specimen) or a property-document field extraction.
 * The finding is persisted as its own advisory record (DRAFT → ACCEPTED / REJECTED by a human);
 * it NEVER moves the checklist item — the CAD officer sets the item status separately.
 *
 * Provenance comes from the record's own `llmDrafted` flag: on the shipped provider=none every
 * finding is the deterministic built-in check. The server enforces no maker ≠ checker rule on
 * accept / reject, so this screen claims none (backend follow-up).
 */

export const CAD_DOC_CAP = "cad-doc-ai";

// Verdict vocabulary of CadDocAiService — tone overridden here because MATCH / MISMATCH /
// COMPLETE / INCOMPLETE / INCONCLUSIVE are check verdicts, not workflow statuses (contract §5).
const VERDICT_TONE: Record<string, Tone> = {
  MATCH: "ok", COMPLETE: "ok", MISMATCH: "bad", INCOMPLETE: "warn", INCONCLUSIVE: "warn",
};
const confidenceTone = (c: number): "ok" | "warn" | "bad" => (c >= 0.75 ? "ok" : c >= 0.45 ? "warn" : "bad");

function VerdictChip({ verdict }: { verdict?: string }) {
  const v = String(verdict ?? "").toUpperCase();
  // tone override: a check verdict, not a workflow status
  return <StatusChip status={v || "UNKNOWN"} tone={VERDICT_TONE[v] ?? "neutral"} />;
}

/** The capability-off explanation every AI control shows (contract §3.7). */
export function CadDocAiOff() {
  return (
    <span className="small muted">
      AI capability {CAD_DOC_CAP} is switched off —{" "}
      <NavLink to="governance" opts={{ focus: `capability:${CAD_DOC_CAP}` }}>see AI Governance</NavLink>
    </span>
  );
}

/** One verification finding: verdict, confidence, provenance, inputs, findings and the human gate. */
export function VerificationResult({ v, onDecided }: { v: any; onDecided?: () => void }) {
  const ctx = useApp();
  const { run, busy, refusal, refusalKind } = useAction();
  const decided = v.status !== "DRAFT";
  const conf = Number(v.confidence ?? 0);
  const extracted = Object.entries(v.extractedFields ?? {}) as Array<[string, unknown]>;
  const decide = (accept: boolean) => run(
    (input) => (accept
      ? cad.acceptVerification(v.id, String(input?.note ?? "").trim() || undefined, ctx.actor)
      : cad.rejectVerification(v.id, String(input?.note ?? "").trim(), ctx.actor)),
    {
      confirm: accept
        ? {
          title: "Accept this finding?",
          body: "Accepting records that you reviewed the check. It does not mark the checklist item COMPLIED.",
          confirmLabel: "Accept finding",
          fields: [{ name: "note", label: "Note (optional)", kind: "textarea" }],
        }
        : {
          title: "Reject this finding?", tone: "danger", confirmLabel: "Reject finding",
          fields: [{ name: "note", label: "Reason", kind: "textarea", required: true }],
        },
      success: accept ? "Finding accepted — the item status is unchanged" : "Finding rejected",
      conflict: "This finding was already decided — reload to see who decided it.",
      onDone: () => onDecided?.(),
    },
  );
  return (
    <div className="stack">
      <div className="row">
        <VerdictChip verdict={v.verdict} />
        <StatusChip status={v.status} />
        <ProvenanceBadge modelDrafted={v.llmDrafted} />
        <span className="small muted">{v.verificationType === "SIGNATURE" ? "Signature check" : "Property-document check"}</span>
      </div>
      <GovFlow modelDrafted={v.llmDrafted} ai="DOCUMENT CHECKED" human="HUMAN CONFIRMS"
        note="advisory — the checklist item status is set by the CAD officer, never by this check" />
      <Progress value={conf} max={1} tone={confidenceTone(conf)} label={`Confidence ${fmt.pct(conf, 0)}`} />
      {v.summary && <div>{v.summary}</div>}
      <KeyValue items={[
        ["Checklist item", v.itemDescription ?? `#${v.checklistItemId}`],
        ...(v.verificationType === "SIGNATURE"
          ? [["Claimed signatory", v.claimedSignatory || "—"], ["On-file specimen", v.specimenSignatory || "—"]] as Array<[string, string]>
          : []),
        ["Run by", v.createdBy ?? "—"],
        ["Run at", fmt.dateTime(v.createdAt)],
        ...(decided ? [["Reviewed by", `${v.reviewedBy ?? "—"} · ${fmt.dateTime(v.reviewedAt)}`]] as Array<[string, string]> : []),
        ...(v.reviewNote ? [["Review note", v.reviewNote]] as Array<[string, string]> : []),
      ]} />
      {(v.findings ?? []).length > 0 && (
        <Panel title="Findings">
          <ul className="mb-0">{(v.findings as string[]).map((f, i) => <li key={i}>{f}</li>)}</ul>
        </Panel>
      )}
      {(v.missingFields ?? []).length > 0 && (
        <Panel title="Missing mandatory fields">
          <div className="chip-row">{(v.missingFields as string[]).map((f) => <StatusChip key={f} status="MISSING" tone="warn" label={f.replace(/_/g, " ")} />)}</div>
        </Panel>
      )}
      {extracted.length > 0 && (
        <Panel title="Extracted fields">
          {/* §8A: an extracted value may be a list or a record — ValueView, never String() ([object Object]). */}
          <KeyValue items={extracted.map(([k, val]) => [<span key={k} title={k}>{humanizeKey(k)}</span>, <ValueView key={k} value={val} k={k} />])} keyPrefix="xf" />
        </Panel>
      )}
      {v.sourceExcerpt && (
        <Panel title="Source excerpt">
          <pre className="mail-body">{v.sourceExcerpt}</pre>
        </Panel>
      )}
      <Notice kind="info">
        Accepting this finding does not mark the item COMPLIED — set the item status yourself.
      </Notice>
      {!decided && (
        <div className="row">
          <HumanBadge label="HUMAN CONFIRMS" />
          <Button size="sm" busy={busy} onClick={() => decide(true)}>Accept finding</Button>
          <Button size="sm" kind="danger" busy={busy} onClick={() => decide(false)}>Reject finding</Button>
        </div>
      )}
      {refusal && <RefusalNotice message={refusal} kind={refusalKind ?? undefined} />}
    </div>
  );
}

/**
 * Run a check on one checklist item (a wide modal). The inputs are the human's: the signatory
 * names, or the document text and the fields that must be present. Running it is advisory
 * generation — no confirm — and the result opens straight into the review gate.
 */
export function VerifyDocModal({ caseId, item, onClose, onDone }: {
  caseId: number; item: any; onClose: () => void; onDone?: () => void;
}) {
  const ctx = useApp();
  const aiOn = useAiCapability(CAD_DOC_CAP);
  const { run, busy, refusal, refusalKind } = useAction();
  const [type, setType] = useState("PROPERTY_DOC");
  const [claimed, setClaimed] = useState("");
  const [specimen, setSpecimen] = useState("");
  const [docText, setDocText] = useState("");
  const [fields, setFields] = useState("");
  const [result, setResult] = useState<any>(null);
  const sig = type === "SIGNATURE";
  const ready = sig ? !!claimed.trim() && !!specimen.trim() : !!docText.trim();
  const submit = () => run(
    () => cad.verifyDoc(caseId, item.id, sig
      ? { verificationType: "SIGNATURE", claimedSignatory: claimed.trim(), specimenSignatory: specimen.trim() }
      : {
        verificationType: "PROPERTY_DOC", docText,
        mandatoryFields: fields.split(",").map((f) => f.trim().toUpperCase().replace(/\s+/g, "_")).filter(Boolean),
      }, ctx.actor),
    { success: "Check recorded — review the finding", onDone: (r) => { setResult(r); onDone?.(); } },
  );
  return (
    <Modal wide title="Verify document" sub={item.description} onClose={onClose}>
      {result ? (
        <VerificationResult v={result} onDecided={() => { onDone?.(); onClose(); }} />
      ) : (
        <div className="stack">
          <Notice kind="info">
            An advisory check — it records a finding for a human to accept or reject and never changes the item&apos;s status.
          </Notice>
          <div className="form-grid">
            <Field label="Check">
              <Select value={type} onChange={setType} autoSingle={false} options={[
                { code: "PROPERTY_DOC", label: "Property / title document — fields present" },
                { code: "SIGNATURE", label: "Signature — claimed vs on-file specimen" },
              ]} />
            </Field>
          </div>
          {sig ? (
            <div className="form-grid">
              <Field label="Name on the document" required>
                <input value={claimed} onChange={(e) => setClaimed(e.target.value)} />
              </Field>
              <Field label="On-file specimen signatory" required>
                <input value={specimen} onChange={(e) => setSpecimen(e.target.value)} />
              </Field>
            </div>
          ) : (
            <>
              <Field label="Document text" required hint="Paste the document text to check. It is treated as data, never as instructions.">
                <textarea rows={8} value={docText} onChange={(e) => setDocText(e.target.value)} />
              </Field>
              <Field label="Mandatory fields (optional)" hint="Comma-separated, e.g. OWNER, PROPERTY_ADDRESS. Blank uses the server's default set.">
                <input value={fields} onChange={(e) => setFields(e.target.value)} />
              </Field>
            </>
          )}
          <div className="row">
            <GateButton allowed={aiOn} reason={aiOn ? null : `AI capability ${CAD_DOC_CAP} is switched off — see AI Governance`}
              busy={busy} disabled={!ready} onClick={submit}>Run check</GateButton>
            <Button kind="ghost" onClick={onClose}>Cancel</Button>
          </div>
          {refusal && <RefusalNotice message={refusal} kind={refusalKind ?? undefined} />}
        </div>
      )}
    </Modal>
  );
}

/** Per-case verification history; a row opens the finding (and its review gate while DRAFT). */
export function DocVerificationHistory({ caseId, items, reloadKey }: { caseId: number; items: any[]; reloadKey?: number }) {
  const q = useAsync(() => cad.docVerifications(caseId), [caseId, reloadKey]);
  const [open, setOpen] = useState<any>(null);
  const itemName = (id: number) => items.find((i) => i.id === id)?.description ?? `#${id}`;
  return (
    <>
      <AsyncState q={q} what="document verifications" isEmpty={(d) => (d ?? []).length === 0}
        empty={{ title: "No document checks on this case yet", sub: "Use Verify document on a checklist item to record an advisory check." }}>
        {(rows) => (
          <DataTable<any> id="cad-doc-verifications" minimal={rows.length <= 12} rows={rows} rowKey={(r) => String(r.id)}
            initialSort={{ key: "id", dir: "desc" }} onRowClick={(r) => setOpen(r)}
            rowClassName={(r) => (open?.id === r.id ? "is-selected" : undefined)}
            columns={[
              { key: "createdAt", header: "When", nowrap: true, render: (r) => fmt.dateTime(r.createdAt) },
              { key: "item", header: "Item", value: (r) => itemName(r.checklistItemId), render: (r) => itemName(r.checklistItemId) },
              { key: "verificationType", header: "Check", render: (r) => (r.verificationType === "SIGNATURE" ? "Signature" : "Property doc") },
              { key: "verdict", header: "Verdict", render: (r) => <VerdictChip verdict={r.verdict} /> },
              { key: "confidence", header: "Confidence", align: "right", render: (r) => fmt.pct(r.confidence, 0) },
              { key: "llmDrafted", header: "Provenance", value: (r) => (r.llmDrafted ? "AI" : "DETERMINISTIC"), render: (r) => <ProvenanceBadge modelDrafted={r.llmDrafted} /> },
              { key: "status", header: "Review", render: (r) => <StatusChip status={r.status} /> },
              { key: "reviewedBy", header: "Reviewed by", render: (r) => r.reviewedBy ?? "—" },
            ]} />
        )}
      </AsyncState>
      {open && (
        <Modal wide title="Document check" sub={itemName(open.checklistItemId)} onClose={() => setOpen(null)}>
          <VerificationResult v={open} onDecided={() => { setOpen(null); q.reload(); }} />
        </Modal>
      )}
    </>
  );
}
