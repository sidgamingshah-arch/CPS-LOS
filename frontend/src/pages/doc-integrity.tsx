/**
 * Document integrity (E1) — shared by every document list: Deal Workspace documents, the Collateral Journey's
 * holding documents and the counterparty's documents.
 *
 * The integrity report is the platform's own DETERMINISTIC check of a stored file (malware scan, PDF / image tamper
 * indicators, CA-certificate UDIN, validity / expiry), read from the service whose store holds it. Findings are
 * indicators with evidence, never a verdict: only a quarantine (a matched malware signature, or a file no scanner
 * could scan under the fail-closed setting) stops a document being served. A named person who is NOT the uploader
 * dispositions a finding — accept it with a reason, or reject the document — and the server re-checks both rules.
 * A document stored before the checks existed reads NOT CHECKED, never clean; the built-in check is labelled as the
 * built-in check, never as an antivirus engine.
 */
import { useEffect, useMemo, useState } from "react";
import { integrity, type IntegritySvc } from "../api";
import { useApp } from "../app-context";
import { sameActor } from "../authz";
import {
  Button, Card, DataTable, DeterministicBadge, GateButton, HumanBadge, KeyValue, Modal, Notice, RefusalNotice,
  StatusChip, ValueView, useAction, useAsync, type AsyncResult, type Col,
} from "../ui";

const RULE = "DISPOSER ≠ UPLOADER";

/** The integrity reports of a subject's stored documents, keyed by stored-document id. */
export function useIntegrity(svc: IntegritySvc, subjectRef: string | null | undefined, subjectType?: string): AsyncResult<Record<number, any>> {
  return useAsync<Record<number, any>>(async () => {
    if (!subjectRef) return {};
    const rows = await integrity.forSubject(svc, subjectRef, subjectType);
    const out: Record<number, any> = {};
    for (const r of rows || []) out[Number(r.storedDocumentId)] = r;
    return out;
  }, [svc, subjectRef, subjectType]);
}

function chipFor(report: any) {
  if (!report || report.status === "NOT_CHECKED") {
    return <StatusChip status="NOT_CHECKED" label="NOT CHECKED" title="Stored before the integrity checks existed: not scanned, not checked — never read as clean" />;
  }
  const s = String(report.status);
  const builtIn = report.scanStatus === "NO_KNOWN_SIGNATURE";
  switch (s) {
    case "QUARANTINED":
      return <StatusChip status="QUARANTINED" label={report.scanStatus === "INFECTED" ? "QUARANTINED · MALWARE" : "QUARANTINED · NOT SCANNED"}
        title={report.notServedBecause ?? undefined} />;
    case "REJECTED":
      return <StatusChip status="DOCUMENT_REJECTED" label="REJECTED" title={report.rejectedReason ?? undefined} />;
    case "FINDINGS_OPEN":
      return <StatusChip status="FINDINGS_OPEN" label={`${report.openCount} OPEN FINDING${report.openCount === 1 ? "" : "S"}`} />;
    case "NOTES_ONLY":
      return <StatusChip status="NOTES_ONLY" label={builtIn ? "NOTES · BUILT-IN CHECK" : "NOTES ONLY"} />;
    case "REVIEWED":
      // ui-contract: allow tone-override — REVIEWED here means every finding was dispositioned by a named person
      return <StatusChip status="REVIEWED" tone="ok" label="REVIEWED" />;
    default:
      return <StatusChip status="NO_FINDINGS" label={builtIn ? "NO FINDINGS · BUILT-IN CHECK" : "NO FINDINGS"}
        title={builtIn ? String(report.scanLabel ?? "") : undefined} />;
  }
}

/** The status chip of one stored document, with a Review button that opens its findings. */
export function IntegrityCell({ svc, storedId, report, onChanged }: {
  svc: IntegritySvc; storedId: number | null | undefined; report: any; onChanged: () => void;
}) {
  const [open, setOpen] = useState(false);
  if (storedId == null) return <span className="muted small">no file stored</span>;
  return (
    <span className="row gap-6">
      {chipFor(report)}
      <Button size="sm" kind="ghost" onClick={() => setOpen(true)} ariaLabel="Review integrity findings">Review</Button>
      {open && <IntegrityPanel svc={svc} storedId={storedId} onClose={() => setOpen(false)} onChanged={onChanged} />}
    </span>
  );
}

function severityChip(sev: string) {
  return <StatusChip status={sev === "HIGH" ? "CRITICAL" : sev === "WARN" ? "WARNING" : "INFO"} label={sev} />;
}

/** One document's integrity report: the scan, the checks that ran, the findings and the disposition gate. */
export function IntegrityPanel({ svc, storedId, onClose, onChanged }: {
  svc: IntegritySvc; storedId: number; onClose: () => void; onChanged: () => void;
}) {
  const { actor } = useApp();
  const rep = useAsync<any>(() => integrity.report(svc, storedId), [svc, storedId]);
  const { run, busy, refusal } = useAction();
  const [viewer, setViewer] = useState<{ url: string; label: string } | null>(null);
  const [openErr, setOpenErr] = useState<string | null>(null);
  useEffect(() => () => { if (viewer) URL.revokeObjectURL(viewer.url); }, [viewer]);
  const r = rep.data;
  const uploader = r?.uploadedBy;
  const isUploader = sameActor(actor, uploader);
  const sod = `You (${actor}) uploaded this document; a different person dispositions its findings (SoD · ${RULE})`;
  const rejected = r?.status === "REJECTED";
  const isPdf = useMemo(() => String(r?.filename ?? "").toLowerCase().endsWith(".pdf"), [r?.filename]);
  const reload = () => { rep.reload(); onChanged(); };

  async function openFile(watermarked: boolean) {
    setOpenErr(null);
    try {
      const url = await integrity.fileUrl(svc, storedId, actor, watermarked);
      setViewer({ url, label: watermarked ? "Controlled copy (watermarked)" : "Original" });
    } catch (e: any) {
      setOpenErr(String(e?.message ?? e));
    }
  }

  const cols: Col<any>[] = [
    { key: "severity", header: "Severity", render: (f) => severityChip(f.severity) },
    { key: "category", header: "Check", render: (f) => String(f.category ?? "").toLowerCase() },
    { key: "title", header: "Finding", render: (f) => <span>{f.title}</span> },
    { key: "evidence", header: "Evidence", sortable: false, render: (f) => <ValueView value={f.evidence} compact maxRows={6} /> },
    { key: "status", header: "State", render: (f) => <span className="stack">
      <StatusChip status={f.status === "OPEN" ? "OPEN" : f.status === "NOTED" ? "NOTED" : f.status} />
      {f.dispositionedBy && <span className="muted small">{f.dispositionedBy}: {f.dispositionReason}</span>}
    </span> },
    { key: "acts", header: "", sortable: false, filterable: false, csv: false, render: (f) => (
      <span className="row">
        {f.status === "OPEN" && f.code !== "MALWARE_SIGNATURE_MATCHED" && (
          <GateButton size="sm" allowed={!isUploader && !rejected} reason={isUploader ? sod : "The document was rejected"} busy={busy}
            consequence="the acceptance of this finding, with your reason, on the document's trail"
            onClick={() => run((i) => integrity.disposition(svc, f.id, "ACCEPT", String(i?.reason ?? "").trim(), actor), {
              confirm: { title: `Accept finding: ${f.code}`, confirmLabel: "Accept with reason",
                body: f.blocking ? "Accepting the unscanned-file risk releases the document: it will be served again." : "The document stays as it is; the finding is closed with your reason.",
                fields: [{ name: "reason", label: "Reason", kind: "textarea", required: true }] },
              success: "Finding accepted", reload,
            })}>Accept</GateButton>
        )}
        {!rejected && (f.status === "OPEN" || f.status === "NOTED") && (
          <GateButton size="sm" kind="danger" allowed={!isUploader} reason={sod} busy={busy}
            consequence="the rejection of this document: it is never served or read again"
            onClick={() => run((i) => integrity.disposition(svc, f.id, "REJECT_DOCUMENT", String(i?.reason ?? "").trim(), actor), {
              confirm: { title: `Reject ${r?.filename ?? "the document"}`, confirmLabel: "Reject document", tone: "danger",
                body: "A rejected document is not served, downloaded or read for extraction again. The stored original is kept as evidence.",
                fields: [{ name: "reason", label: "Reason", kind: "textarea", required: true }] },
              success: "Document rejected", reload,
            })}>Reject document</GateButton>
        )}
      </span>
    ) },
  ];

  return (
    <Modal wide title={<span className="row">Integrity · {r?.filename ?? `document ${storedId}`} {r && chipFor(r)}</span>}
      sub="Deterministic checks of the stored file. A finding is an indicator with evidence for a person to judge, never a verdict."
      onClose={onClose}
      footer={<span className="row">
        {r?.servable && <Button size="sm" kind="ghost" onClick={() => void openFile(false)}>Open original</Button>}
        {r?.servable && isPdf && <Button size="sm" onClick={() => void openFile(true)}>Open controlled copy</Button>}
        <Button size="sm" kind="ghost" onClick={onClose}>Close</Button>
      </span>}>
      {rep.loading && !r ? <span className="muted">Loading the report…</span> : rep.error ? <Notice kind="err">{rep.error}</Notice> : r && (
        <div className="stack">
          <span className="row gap-6"><DeterministicBadge label="INTEGRITY CHECKS · RULES" /><HumanBadge label={`SoD · ${RULE}`} /></span>
          {r.status === "NOT_CHECKED" ? <Notice kind="warn">{r.note}</Notice> : (
            <>
              {r.notServedBecause && <Notice kind="err" title="Not served">{r.notServedBecause}</Notice>}
              <KeyValue items={[
                ["File", r.filename],
                ["Uploaded by", r.uploadedBy ?? "—"],
                ["SHA-256 of the original", <span className="mono small">{r.sha256}</span>],
                ["Malware scan", <span className="stack"><StatusChip status={r.scanStatus} />
                  <span className="muted small">{r.scanLabel}</span>
                  {r.scanDetail && <span className="muted small">{r.scanDetail}</span>}</span>],
                ["Checks that ran", <ValueView value={r.checks} compact maxRows={8} />],
                ["Document kind", r.documentKind ? String(r.documentKind).replace(/_/g, " ").toLowerCase() : "not a kind the validity rules govern"],
                ["Released by", r.releasedBy ? `${r.releasedBy}: ${r.releasedReason}` : "—"],
                ["Rejected by", r.rejectedBy ? `${r.rejectedBy}: ${r.rejectedReason}` : "—"],
              ]} />
              <DataTable id="integrity-findings" minimal rows={r.findings || []} rowKey={(f: any) => String(f.id)} columns={cols}
                empty={<span className="muted">No findings.</span>} />
            </>
          )}
          {refusal && <RefusalNotice message={refusal} />}
          {openErr && <Notice kind="err">{openErr}</Notice>}
          {viewer && (
            <div className="stack">
              <div className="row"><span className="ref">{viewer.label}</span>
                <Button size="sm" kind="ghost" onClick={() => setViewer(null)}>Close viewer</Button></div>
              <iframe className="doc-viewer" title={viewer.label} src={viewer.url} />
            </div>
          )}
        </div>
      )}
    </Modal>
  );
}

/** The validity / expiry gap report of a subject's documents (governed DOCUMENT_VALIDITY_RULE). */
export function GapReportCard({ svc, subjectRef, subjectType, title = "Validity and expiry" }: {
  svc: IntegritySvc; subjectRef: string; subjectType?: string; title?: string;
}) {
  const g = useAsync<any>(() => integrity.gaps(svc, subjectRef, subjectType), [svc, subjectRef, subjectType]);
  const rows: any[] = g.data?.documents || [];
  const cols: Col<any>[] = [
    { key: "filename", header: "Document" },
    { key: "label", header: "Kind" },
    { key: "governingDate", header: "Date read", render: (d) => d.governingDate ?? <span className="muted">not stated</span> },
    { key: "gap", header: "Gap", render: (d) => <StatusChip
      status={d.gap === "NONE" ? "WITHIN" : d.gap === "DOCUMENT_REJECTED" ? "DOCUMENT_REJECTED"
        : d.gap === "VALIDITY_DATE_NOT_STATED" ? "NOT_STATED" : d.severity === "INFO" ? "DUE_SOON" : "EXPIRED"}
      label={d.gap === "NONE" ? "WITHIN VALIDITY" : String(d.gap).replace(/_/g, " ")} /> },
    { key: "title", header: "Why", render: (d) => <span className="small">{d.title}{d.quote ? <span className="muted"> — “{d.quote}”</span> : null}</span> },
  ];
  return (
    <Card title={title} sub={`As of ${g.data?.asOf ?? "today"}: valuation age, insurance expiry and sanction-letter validity, under the governed rules. A date that is not stated is not assessable, never valid.`}
      right={<DeterministicBadge label="GAP REPORT · RULES" />}>
      <DataTable id="integrity-gaps" minimal={rows.length <= 10} rows={rows} loading={g.loading} error={g.error}
        rowKey={(d: any) => String(d.storedDocumentId)} columns={cols}
        empty={<span className="muted">No valuation report, insurance policy or sanction letter among these documents.</span>} />
      {(g.data?.rules || []).length > 0 && (
        <div className="muted small mt-8">Rules: {(g.data.rules as any[]).map((r) => `${r.label} (${r.basis === "REPORT_DATE" ? `max ${r.maxAgeDays} days` : r.basis === "VALID_UNTIL" ? `valid-until date${r.validityDays ? `, else ${r.validityDays} days from issue` : ""}` : "expiry date"}; ${r.source})`).join(" · ")}</div>
      )}
    </Card>
  );
}
