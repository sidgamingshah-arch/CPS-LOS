/**
 * Third-party reports (E2) — valuation, legal / title search, stock audit, inspection, LIE / project monitoring and
 * other lenders' sanction letters the deal already stores, read into findings anchored to their page and quote.
 *
 *  - Reports: the deal's documents and its collateral holdings' documents, each analysable; every finding states its
 *    page, the verbatim line it was read from and who produced it (the deterministic parser, or a model whose quote was
 *    verified on the cited page — the object's own `modelDrafted`). A person OTHER than the analyst confirms or
 *    rejects each finding; confirming moves no figure of record, except that a confirmed other-lender facility becomes
 *    a row of the deal's multiple-banking record. A valuation is never applied to the collateral of record.
 *  - Comparisons: the chain of title and the encumbrances across legal / title reports, the valuers against each
 *    other and against the collateral of record, and the triangulation against the spread, the collateral and the
 *    landed GSTN / Account Aggregator data — every check quoting both sides.
 *  - Observations: the stock-audit / inspection tracker, OPEN → RESPONDED → CLOSED by a different person.
 *  - Multiple banking: the other lenders' facilities a person confirmed into the record.
 */
import { useState } from "react";
import { fmt, thirdPartyReports as tpr } from "../api";
import { useApp } from "../app-context";
import { sameActor } from "../authz";
import { CAPABILITY_CONTROLS } from "../screens";
import {
  Badge, Card, DataTable, DeterministicBadge, EmptyState, Fold, GateButton, GovFlow, HumanBadge, KeyValue, NavLink,
  Notice, PageHeader, Panel, ProvenanceBadge, RefusalNotice, RequireDeal, SafetyFlags, Select, Stat, StatGrid,
  StatusChip, Tabs, ValueView, useAction, useAiCapability, useAsync, type Col,
} from "../ui";

const CAPABILITY = CAPABILITY_CONTROLS["thirdpartyreports.extract"];
const ANALYSE_ROLES = ["RM", "ANALYST", "CREDIT_OPS", "CREDIT_OFFICER", "CAD_OPS", "LIE", "PORTFOLIO", "LEGAL"];
const CONFIRM_ROLES = ["ANALYST", "CREDIT_OPS", "CREDIT_OFFICER", "CAD_OPS"];
const CLOSE_ROLES = ["CREDIT_OPS", "CREDIT_OFFICER", "CAD_OPS", "CAD_HEAD", "CREDIT_HEAD", "RISK_OFFICER", "PORTFOLIO"];
const KIND_LABEL: Record<string, string> = {
  VALUATION: "Valuation report", LEGAL_TITLE: "Legal / title search", STOCK_AUDIT: "Stock audit", INSPECTION: "Inspection",
  LIE: "LIE / project monitoring", OTHER_LENDER_SANCTION: "Other lender's sanction letter",
};

function holds(roles: string[] | undefined, set: string[]) {
  return (roles ?? []).some((r) => set.includes(r));
}

function value(f: any) {
  if (f.valueNumber != null && f.unit === "MONEY") return f.currency ? fmt.money(f.valueNumber, f.currency) : `${f.valueNumber} (currency not stated)`;
  if (f.valueNumber != null && f.unit === "PERCENT") return `${f.valueNumber}%`;
  if (f.valueNumber != null && f.unit === "MONTHS") return `${f.valueNumber} months`;
  if (f.unit === "DATE" && f.detail?.date) return fmt.date(f.detail.date);
  return f.valueText ?? "—";
}

/* ------------------------------------------------------------------ findings */

function FindingsTable({ report, onChange }: { report: any; onChange: () => void }) {
  const { actor, roles } = useApp();
  const { run, busy, refusal } = useAction();
  const analyst = sameActor(actor, report.analysedBy);
  const mayConfirm = holds(roles, CONFIRM_ROLES) && !analyst;
  const why = analyst ? `You (${actor}) ran this analysis; a different person confirms or rejects its findings (SoD · ANALYST ≠ REVIEWER)`
    : "A person holding third-party-finding-confirm (analyst, credit ops / officer, CAD) reviews findings";
  const cols: Col<any>[] = [
    { key: "label", header: "Finding", render: (f) => <span className="stack"><span>{f.label}</span>
      <ProvenanceBadge modelDrafted={f.modelDrafted} aiLabel="AI · LOCATED · QUOTE VERIFIED" engineLabel="PARSER" /></span> },
    { key: "value", header: "Value", render: (f) => <span className="stack"><span>{value(f)}</span>
      {f.detail && Object.keys(f.detail).length > 0 && f.fieldKey !== "observation" && <ValueView value={f.detail} compact />}</span> },
    { key: "page", header: "Page", align: "right" },
    { key: "quote", header: "Quote", render: (f) => <span className="small">“{f.quote}”</span> },
    { key: "status", header: "Status", render: (f) => <span className="stack"><StatusChip status={f.status} />
      {f.reviewedBy && <span className="muted small">{f.reviewedBy}{f.reviewNote ? ` — ${f.reviewNote}` : ""}</span>}
      {f.recordRef && <span className="small">→ multiple-banking record</span>}</span> },
    { key: "act", header: "", sortable: false, filterable: false, csv: false, render: (f) => f.status !== "EXTRACTED" ? null : (
      <span className="row">
        <GateButton size="sm" allowed={mayConfirm} reason={why} busy={busy}
          consequence={f.fieldKey === "facility" ? "this facility enters the deal's multiple-banking record" : "recorded as reviewed; no figure of record moves"}
          onClick={() => run((i) => tpr.confirm(f.id, String(i?.note ?? "").trim(), actor), {
            confirm: { title: `Confirm · ${f.label}`, confirmLabel: "Confirm",
              body: `Check it against page ${f.page} of the report first.`, fields: [{ name: "note", label: "Note", kind: "textarea" }] },
            success: "Confirmed", reload: onChange,
          })}>Confirm</GateButton>
        <GateButton size="sm" kind="danger" allowed={mayConfirm} reason={why} busy={busy}
          onClick={() => run((i) => tpr.reject(f.id, String(i?.reason ?? "").trim(), actor), {
            confirm: { title: `Reject · ${f.label}`, confirmLabel: "Reject", tone: "danger",
              fields: [{ name: "reason", label: "Reason", kind: "textarea", required: true }] },
            success: "Rejected", reload: onChange,
          })}>Reject</GateButton>
      </span>) },
  ];
  return (
    <div className="stack">
      <DataTable id={`tpr-findings-${report.id}`} rows={report.findings ?? []} rowKey={(f: any) => String(f.id)} columns={cols}
        minimal={(report.findings ?? []).length <= 12}
        empty={<span className="muted">No finding was read from this report.</span>} />
      {refusal && <RefusalNotice message={refusal} />}
    </div>
  );
}

function ReportCard({ r, onChange }: { r: any; onChange: () => void }) {
  return (
    <Card title={`${KIND_LABEL[r.reportKind] ?? r.reportKind} · ${r.fileName}`}
      sub={`${r.issuer ?? "issuer not stated"}${r.reportDate ? ` · ${fmt.date(r.reportDate)}` : ""} · ${r.pageCount ?? "?"} page(s)`
        + `${r.collateralId ? ` · holding #${r.collateralId}` : ""} · analysed by ${r.analysedBy}`}
      right={<span className="row gap-6"><StatusChip status={r.status} />
        <GovFlow modelDrafted={r.modelDrafted} ai="PARSER + MODEL (QUOTES VERIFIED)" aiLabel="PARSER + AI · QUOTES VERIFIED"
          engineLabel="PARSER" human="NAMED PERSON CONFIRMS" /></span>}>
      <div className="stack">
        <SafetyFlags safety={r.promptSafety} />
        {r.status === "NO_SOURCE_TEXT" && <Notice kind="warn">The file holds no readable text; no finding is drawn from it.</Notice>}
        <FindingsTable report={r} onChange={onChange} />
        <Fold label="How it was read">
          <div className="stack">{(r.signals ?? []).map((s: string, i: number) => <span key={i} className="small">{s}</span>)}
            <KeyValue items={[["Kind", `${KIND_LABEL[r.reportKind] ?? r.reportKind} (${String(r.kindBasis).toLowerCase()})`],
              ["Text", r.textMethod ?? "—"], ["sha256", <span key="s" className="mono small">{r.sha256}</span>]]} /></div>
        </Fold>
      </div>
    </Card>
  );
}

function ReportsTab({ reference }: { reference: string }) {
  const { actor, roles } = useApp();
  const aiOn = useAiCapability(CAPABILITY);
  const cand = useAsync<any>(() => tpr.candidates(reference), [reference]);
  const list = useAsync<any[]>(() => tpr.list(reference), [reference]);
  const { run, busy, refusal } = useAction();
  const [kinds, setKinds] = useState<Record<string, string>>({});
  const mayAnalyse = holds(roles, ANALYSE_ROLES) || (roles ?? []).length === 0;
  const reload = () => { cand.reload(); list.reload(); };
  const analyse = (row: any, key: string, reanalyse: boolean) => run(() => tpr.analyse(reference, {
    documentId: row.documentId ?? undefined, storedDocumentId: row.documentId ? undefined : row.storedDocumentId,
    collateralId: row.collateralId ?? undefined, reportKind: kinds[key] || row.suggestedKind || undefined, reanalyse,
  }, actor), { success: (r: any) => `${r.findingCount} finding(s) read${r.observationsOpened ? `, ${r.observationsOpened} observation(s) opened` : ""}`, reload });
  const kindOptions = Object.entries(KIND_LABEL).map(([code, label]) => ({ code, label }));
  const candCols = (prefix: string): Col<any>[] => [
    { key: "fileName", header: "File", render: (d) => <span className="stack"><span>{d.fileName}</span>
      {d.collateralId && <span className="muted small">holding #{d.collateralId} · {d.collateralType}</span>}</span> },
    { key: "kind", header: "Report kind", sortable: false, render: (d) => {
      const key = `${prefix}-${d.storedDocumentId}`;
      return <Select value={kinds[key] ?? d.suggestedKind ?? ""} onChange={(v) => setKinds((p) => ({ ...p, [key]: v }))}
        placeholder="Choose" options={kindOptions} />;
    } },
    { key: "reportId", header: "Analysis", render: (d) => d.reportId ? <span className="ref">report #{d.reportId}</span> : <span className="muted">not analysed</span> },
    { key: "act", header: "", sortable: false, filterable: false, csv: false, render: (d) => {
      const key = `${prefix}-${d.storedDocumentId}`;
      return (
        <GateButton size="sm" kind={d.reportId ? "ghost" : ""} allowed={mayAnalyse} busy={busy}
          reason="A first-line person (RM, analyst, credit ops / officer, CAD, LIE, portfolio, legal) analyses a report"
          disabled={!(kinds[key] ?? d.suggestedKind)} consequence="advisory findings with page anchors; nothing of record moves"
          onClick={() => analyse(d, key, !!d.reportId)}>{d.reportId ? "Re-analyse" : "Analyse"}</GateButton>
      );
    } },
  ];
  const reports = (list.data ?? []).filter((r) => r.status !== "SUPERSEDED");
  return (
    <div className="stack">
      {!aiOn && <Notice kind="info">AI suggestions are off for report intelligence: findings come from the deterministic parser only.</Notice>}
      <Card title="Reports on file" sub="The deal's documents and its collateral holdings' documents. Pick the kind and analyse; a quarantined or rejected file is never read.">
        <div className="stack">
          <Panel title="Deal documents">
            <DataTable id="tpr-candidates-deal" minimal rows={cand.data?.dealDocuments ?? []} loading={cand.loading} error={cand.error}
              rowKey={(d: any) => `d-${d.storedDocumentId}`} columns={candCols("d")}
              empty={<span className="muted">No stored document on this deal.</span>} />
          </Panel>
          <Panel title="Collateral holding documents">
            <DataTable id="tpr-candidates-collateral" minimal rows={cand.data?.collateralDocuments ?? []}
              rowKey={(d: any) => `c-${d.storedDocumentId}`} columns={candCols("c")}
              empty={<span className="muted">No document is stored against this deal's holdings (Collateral Journey).</span>} />
          </Panel>
          {refusal && <RefusalNotice message={refusal} />}
        </div>
      </Card>
      {reports.length === 0 && !list.loading && <EmptyState title="No report analysed yet" sub="Analyse a report above; its findings appear here." />}
      {reports.map((r) => <ReportCard key={r.id} r={r} onChange={reload} />)}
    </div>
  );
}

/* ------------------------------------------------------------------ comparisons */

function Side({ s }: { s: any }) {
  if (!s) return <span className="muted">—</span>;
  return (
    <span className="stack">
      <span className="small"><b>{s.source}</b></span>
      {s.value != null && <span>{Array.isArray(s.value) ? s.value.join(", ") || "none" : typeof s.value === "number"
        ? (s.currency ? fmt.money(s.value, s.currency) : String(s.value)) : String(s.value)}</span>}
      {s.valueByCurrency && <ValueView value={s.valueByCurrency} compact />}
      {s.page != null && <span className="muted small">page {s.page}</span>}
      {s.quote && <span className="small">“{s.quote}”</span>}
      {(s.quotes ?? []).map((q: string, i: number) => <span key={i} className="small">“{q}”</span>)}
      {s.read && <span className="muted small mono">{s.read}</span>}
    </span>
  );
}

export function ChecksTable({ id, checks }: { id: string; checks: any[] }) {
  return (
    <DataTable id={id} minimal rows={checks}
      rowKey={(c: any) => [c.code, c.left?.reportId, c.left?.findingId, c.right?.reportId, c.right?.findingId, c.right?.source]
        .map((x) => x ?? "").join("|")}
      columns={[
        { key: "status", header: "Check", render: (c: any) => <span className="stack"><StatusChip status={c.status}
          label={c.status === "NOT_COMPARABLE" ? "NOT COMPARABLE" : c.status} /><span className="mono small">{c.code}</span></span> },
        { key: "severity", header: "Severity", render: (c: any) => <StatusChip status={c.severity} /> },
        { key: "message", header: "What", render: (c: any) => <span className="small">{c.message}</span> },
        { key: "left", header: "One side", sortable: false, render: (c: any) => <Side s={c.left} /> },
        { key: "right", header: "The other", sortable: false, render: (c: any) => <Side s={c.right} /> },
      ]}
      empty={<span className="muted">Nothing to compare yet.</span>} />
  );
}

export function ComparisonsView({ data, idPrefix }: { data: any; idPrefix: string }) {
  if (!data) return null;
  return (
    <div className="stack">
      <KeyValue items={[["Reports compared", String(data.reportsCompared ?? 0)], ["Flags", String(data.flags ?? 0)],
        ["Thresholds", `${data.policy?.source === "MASTER" ? "REPORT_INTEL_POLICY" : "built-in defaults"} · valuers ${data.policy?.valuationVariancePct}% · record ${data.policy?.collateralVariancePct}%`],
        ["Spread of record", data.spread?.state === "READ" ? `${data.spread.period} (${data.spread.currency})` : `Not stated — ${data.spread?.reason ?? ""}`]]} />
      {(data.title ?? []).map((g: any, i: number) => (
        <Panel key={`t-${i}`} title={`Title · ${g.collateral ?? "the deal"}`}>
          <ChecksTable id={`${idPrefix}-title-${i}`} checks={g.checks ?? []} />
        </Panel>
      ))}
      {(data.valuation ?? []).map((g: any, i: number) => (
        <Panel key={`v-${i}`} title={`Valuation · ${g.collateral ?? "the deal"}`} right={<Badge kind="info">NEVER APPLIED</Badge>}>
          <ChecksTable id={`${idPrefix}-valuation-${i}`} checks={g.checks ?? []} />
        </Panel>
      ))}
      {(data.triangulation ?? []).length > 0 && (
        <Panel title="Triangulation against the records of record" right={<DeterministicBadge label="RULES · BOTH SIDES QUOTED" />}>
          <ChecksTable id={`${idPrefix}-triangulation`} checks={data.triangulation} />
        </Panel>
      )}
    </div>
  );
}

function ComparisonsTab({ reference }: { reference: string }) {
  const cmp = useAsync<any>(() => tpr.comparisons(reference), [reference]);
  return (
    <Card title="Comparisons and triangulation" sub={cmp.data?.statement ?? "A read: each check quotes both sides; nothing here changes a figure of record."}
      right={<DeterministicBadge label="DETERMINISTIC READ" />}>
      {cmp.error ? <Notice kind="err">{String(cmp.error)}</Notice> : <ComparisonsView data={cmp.data} idPrefix="tpr" />}
    </Card>
  );
}

/* ------------------------------------------------------------------ observations */

export function ObservationsTable({ reference, collateralId, rows, onChange }: {
  reference?: string; collateralId?: number; rows: any[]; onChange: () => void;
}) {
  const { actor, roles } = useApp();
  const { run, busy, refusal } = useAction();
  const mayRespond = holds(roles, ANALYSE_ROLES) || (roles ?? []).length === 0;
  const mayClose = holds(roles, CLOSE_ROLES);
  const cols: Col<any>[] = [
    { key: "observation", header: "Observation", render: (o) => <span className="stack"><span>{o.observation}</span>
      <span className="muted small">{o.sourceKind === "MANUAL" ? `raised by ${o.raisedBy}` : `${String(o.sourceKind).replace(/_/g, " ").toLowerCase()} report #${o.reportId}, page ${o.page}`}</span></span> },
    { key: "severity", header: "Severity", render: (o) => <StatusChip status={o.severity} /> },
    { key: "status", header: "Status", render: (o) => <span className="stack"><StatusChip status={o.status} />
      {o.returnedCount > 0 && <span className="muted small">sent back {o.returnedCount}× — {o.lastReturnNote}</span>}</span> },
    { key: "response", header: "Response", render: (o) => o.response ? <span className="stack"><span className="small">{o.response}</span>
      <span className="muted small">{o.respondedBy}</span></span> : <span className="muted">—</span> },
    { key: "closed", header: "Closed", render: (o) => o.closedBy ? <span className="stack"><span className="small">{o.closureNote}</span>
      <span className="muted small">{o.closedBy}</span></span> : <span className="muted">—</span> },
    { key: "act", header: "", sortable: false, filterable: false, csv: false, render: (o) => {
      const responder = sameActor(actor, o.respondedBy);
      const checkWhy = responder ? `You (${actor}) recorded the response; a different person closes it (SoD · RESPONDER ≠ CLOSER)`
        : "A person holding report-observation-close closes or sends back an observation";
      if (o.status === "OPEN") {
        return <GateButton size="sm" allowed={mayRespond} busy={busy} reason="A first-line person records the borrower's response"
          onClick={() => run((i) => tpr.respond(o.id, String(i?.response ?? "").trim(), actor), {
            confirm: { title: "Record the response", confirmLabel: "Record", fields: [{ name: "response", label: "Response (what the borrower did or said)", kind: "textarea", required: true }] },
            success: "Response recorded", reload: onChange,
          })}>Record response</GateButton>;
      }
      if (o.status === "RESPONDED") {
        return (
          <span className="row">
            <GateButton size="sm" allowed={mayClose && !responder} reason={checkWhy} busy={busy}
              consequence="the observation is closed, named to you"
              onClick={() => run((i) => tpr.close(o.id, String(i?.note ?? "").trim(), actor), {
                confirm: { title: "Close the observation", confirmLabel: "Close", fields: [{ name: "note", label: "Closure note", kind: "textarea", required: true }] },
                success: "Closed", reload: onChange,
              })}>Close</GateButton>
            <GateButton size="sm" kind="ghost" allowed={mayClose && !responder} reason={checkWhy} busy={busy}
              onClick={() => run((i) => tpr.sendBack(o.id, String(i?.note ?? "").trim(), actor), {
                confirm: { title: "Send it back", confirmLabel: "Send back", fields: [{ name: "note", label: "Why", kind: "textarea", required: true }] },
                success: "Sent back", reload: onChange,
              })}>Send back</GateButton>
          </span>
        );
      }
      return null;
    } },
  ];
  return (
    <div className="stack">
      <DataTable id={`tpr-observations-${reference ?? ""}-${collateralId ?? "all"}`} rows={rows} rowKey={(o: any) => String(o.id)} columns={cols}
        minimal={rows.length <= 10} empty={<span className="muted">No observation is tracked.</span>} />
      {refusal && <RefusalNotice message={refusal} />}
    </div>
  );
}

function ObservationsTab({ reference }: { reference: string }) {
  const { actor, roles } = useApp();
  const obs = useAsync<any[]>(() => tpr.observations(reference), [reference]);
  const { run, busy, refusal } = useAction();
  const rows = obs.data ?? [];
  const open = rows.filter((o) => o.status !== "CLOSED").length;
  return (
    <Card title="Observation tracker" sub="Stock-audit and inspection observations, opened by the report's analysis or by a person, tracked to closure: OPEN → RESPONDED → CLOSED by a different person."
      right={<HumanBadge label="SoD · RESPONDER ≠ CLOSER" />}>
      <div className="stack">
        <StatGrid><Stat label="Open or awaiting closure" value={open} /><Stat label="Closed" value={rows.length - open} /></StatGrid>
        <ObservationsTable reference={reference} rows={rows} onChange={obs.reload} />
        <span className="row">
          <GateButton size="sm" kind="ghost" allowed={holds(roles, ANALYSE_ROLES) || (roles ?? []).length === 0} busy={busy}
            reason="A first-line person raises an observation"
            onClick={() => run((i) => tpr.raise(reference, { observation: String(i?.observation ?? "").trim(),
              severity: String(i?.severity ?? "MEDIUM") }, actor), {
              confirm: { title: "Raise an observation", confirmLabel: "Raise", fields: [
                { name: "observation", label: "Observation", kind: "textarea", required: true },
                { name: "severity", label: "Severity", kind: "select", options: [{ code: "HIGH", label: "High" }, { code: "MEDIUM", label: "Medium" }, { code: "LOW", label: "Low" }] }] },
              success: "Raised", reload: obs.reload,
            })}>Raise an observation</GateButton>
        </span>
        {refusal && <RefusalNotice message={refusal} />}
      </div>
    </Card>
  );
}

function MultipleBankingTab({ reference }: { reference: string }) {
  const ex = useAsync<any[]>(() => tpr.exposures(reference), [reference]);
  return (
    <Card title="Multiple banking (other lenders)" sub="Other lenders' facilities to the borrower that a person confirmed from their sanction letters. A row exists only because of that confirmation."
      right={<HumanBadge label="CONFIRMED BY A NAMED PERSON" />}>
      <DataTable id="tpr-exposures" rows={ex.data ?? []} loading={ex.loading} error={ex.error} rowKey={(e: any) => String(e.id)}
        columns={[
          { key: "lender", header: "Lender" },
          { key: "facilityType", header: "Facility" },
          { key: "sanctionedAmount", header: "Sanctioned", align: "right", render: (e: any) => fmt.money(e.sanctionedAmount, e.currency) },
          { key: "sanctionDate", header: "Sanctioned on", render: (e: any) => e.sanctionDate ? fmt.date(e.sanctionDate) : "Not stated" },
          { key: "security", header: "Security", render: (e: any) => e.security || "—" },
          { key: "source", header: "Source", render: (e: any) => <span className="stack"><span className="small">report #{e.sourceReportId}, page {e.page}</span>
            <span className="small">“{e.quote}”</span></span> },
          { key: "confirmedBy", header: "Confirmed by", render: (e: any) => <span className="stack"><span>{e.confirmedBy}</span>
            <span className="muted small">{fmt.dateTime(e.confirmedAt)}</span></span> },
        ]}
        empty={<span className="muted">No other lender's facility has been confirmed into the record.</span>} />
    </Card>
  );
}

/* ------------------------------------------------------------------ page + reuse */

export default function ThirdPartyReports() {
  const [tab, setTab] = useState("reports");
  return (
    <div className="stack">
      <PageHeader context="deal" lanes={["ai", "human", "det"]} aiCapability={CAPABILITY} />
      <RequireDeal sub="Choose a deal in the Deal picker above to read its third-party reports.">
        {(reference) => (
          <div className="stack" key={reference}>
            <Tabs tabs={[{ key: "reports", label: "Reports" }, { key: "comparisons", label: "Comparisons" },
              { key: "observations", label: "Observations" }, { key: "banking", label: "Multiple banking" }]} active={tab} onChange={setTab} />
            {tab === "reports" && <ReportsTab reference={reference} />}
            {tab === "comparisons" && <ComparisonsTab reference={reference} />}
            {tab === "observations" && <ObservationsTab reference={reference} />}
            {tab === "banking" && <MultipleBankingTab reference={reference} />}
          </div>
        )}
      </RequireDeal>
    </div>
  );
}

/** The Deal Workspace's summary: counts and flags, with the way to the full screen. */
export function ThirdPartyReportsSummary({ reference }: { reference: string }) {
  const list = useAsync<any[]>(() => tpr.list(reference), [reference]);
  const cmp = useAsync<any>(() => tpr.comparisons(reference), [reference]);
  const obs = useAsync<any[]>(() => tpr.observations(reference), [reference]);
  const reports = (list.data ?? []).filter((r) => r.status !== "SUPERSEDED");
  const toReview = reports.reduce((n, r) => n + (r.findings ?? []).filter((f: any) => f.status === "EXTRACTED").length, 0);
  return (
    <Card title="Third-party reports" sub="Valuation, legal / title, stock audit, inspection, LIE and other lenders' sanction letters, read into findings with page anchors."
      right={<NavLink to="thirdpartyreports" deal={reference}>Open</NavLink>}>
      {list.error ? <Notice kind="err">{String(list.error)}</Notice> : (
        <StatGrid>
          <Stat label="Reports analysed" value={list.loading ? "…" : reports.length} />
          <Stat label="Findings to review" value={list.loading ? "…" : toReview} />
          <Stat label="Comparison flags" value={cmp.data ? cmp.data.flags : cmp.error ? "Not stated" : "…"} />
          <Stat label="Open observations" value={obs.data ? obs.data.filter((o) => o.status !== "CLOSED").length : obs.error ? "Not stated" : "…"} />
        </StatGrid>
      )}
    </Card>
  );
}

/** The Collateral Journey's section for one holding: its reports, findings, comparisons and observations. */
export function HoldingReportsCard({ holdingId, dealRef }: { holdingId: number; dealRef?: string | null }) {
  const data = useAsync<any>(() => tpr.forCollateral(holdingId), [holdingId]);
  const d = data.data;
  const reports = (d?.reports ?? []).filter((r: any) => r.status !== "SUPERSEDED");
  return (
    <Card title={`Third-party reports · holding #${holdingId}`}
      sub="Valuation and title reports on this holding, compared across reports and against the collateral of record — flagged, never applied."
      right={dealRef ? <NavLink to="thirdpartyreports" deal={dealRef}>Analyse on the deal</NavLink> : undefined}>
      <div className="stack">
        {data.error && <Notice kind="err">{String(data.error)}</Notice>}
        {!data.loading && reports.length === 0 && <span className="muted">No report on this holding has been analysed.
          {dealRef ? " Store it under Documents above, then analyse it on the deal." : " Analyse it on a deal this holding secures."}</span>}
        {reports.map((r: any) => (
          <Fold key={r.id} label={`${KIND_LABEL[r.reportKind] ?? r.reportKind} · ${r.fileName} · ${r.findingCount} finding(s)`}>
            <FindingsTable report={r} onChange={data.reload} />
          </Fold>
        ))}
        {(d?.comparisons ?? []).map((c: any, i: number) => (
          <Panel key={i} title={`Comparisons · ${c.applicationRef}`}><ComparisonsView data={c} idPrefix={`cj-${holdingId}-${i}`} /></Panel>
        ))}
        {(d?.observations ?? []).length > 0 && (
          <Panel title="Observations"><ObservationsTable collateralId={holdingId} rows={d.observations} onChange={data.reload} /></Panel>
        )}
      </div>
    </Card>
  );
}
