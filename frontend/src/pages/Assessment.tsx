/**
 * Facility Assessment (roadmap Theme B1–B3) — risk-service /risk/api/assessments.
 *
 * The governed ASSESSMENT_METHOD pack picks a method per facility (turnover, MPBF I / II, cash budget, the bank's
 * cash-flow hook; packing credit, bill discounting, vendor / dealer; LC, BG, SBLC; term loan DSCR). The engine is
 * deterministic — no model in the figure path — and every run is a new version PINNED to the pack code + version it
 * ran under. The screen shows, per facility, the method and why, the inputs with their sources, each step's working,
 * the assessed limit against the requested amount, and for a term loan the schedule, the DSCR and the stress cases
 * side by side. A credit officer other than the analyst who ran it confirms the latest version as the assessment of
 * record (server-enforced; the GateButton pre-checks it). Nothing here moves the rating, capital or pricing of record.
 */
import { useEffect, useState } from "react";
import { assessments, fmt } from "../api";
import { useApp } from "../app-context";
import { sameActor } from "../authz";
import {
  Card, Col, DataTable, DeterministicBadge, EmptyState, ErrorState, Field, Fold, GateButton, HumanBadge,
  KeyValue, LoadingState, Notice, PageHeader, RefusalNotice, RequireDeal, Select, Stat, StatGrid, StatusChip,
  humanize, plainText, useAction, useAsync,
} from "../ui";

/** The roles risk-service's assessment-confirm action allows (ProtectedAction.ASSESSMENT_CONFIRM). */
const CONFIRM_ROLES = new Set(["CREDIT_OFFICER", "CREDIT_HEAD"]);

type Param = { key: string; label: string; kind: string; required?: boolean; columns?: { key: string; label: string; kind: string }[] };
type PreviewRow = {
  facilityRef: string; facilityType: string; requestedAmount: number; currency: string; tenorMonths: number;
  method?: string | null; family?: string | null; ruleId?: string | null; rulePolicyRef?: string | null; reason: string;
  rulesNotMatched?: string[]; readsProjection?: boolean; parameters: Param[];
};
type Preview = {
  currency: string; spreadConfirmed: boolean; spreadVersionNo?: number | null; confirmedProjectionVersionNo?: number | null;
  pack?: { id: number; code: string; version: number; illustrative: boolean; policyRef?: string } | null;
  facilities: PreviewRow[]; refusals: string[];
};

/** A value in the unit its source declared — never inferred from a name. */
function UnitValue({ v, unit, ccy }: { v: unknown; unit?: string; ccy: string }) {
  if (v == null) return <span className="muted">Not stated</span>;
  if (typeof v === "boolean") return <>{v ? "Yes" : "No"}</>;
  if (typeof v === "string") return <>{unit === "TEXT" ? humanize(v) : v}</>;
  if (typeof v !== "number") return <>{plainText(v)}</>;
  switch (unit) {
    case "MONEY": return <span className="num">{new Intl.NumberFormat(ccy === "INR" ? "en-IN" : "en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 }).format(v)} {ccy}</span>;
    case "FRACTION": return <span className="num">{fmt.pct(v, 2)}</span>;
    case "DAYS": return <span className="num">{v} days</span>;
    case "MONTHS": return <span className="num">{v} months</span>;
    case "TIMES": return <span className="num">{v.toFixed(4)}×</span>;
    default: return <span className="num">{String(v)}</span>;
  }
}

const money = (v: unknown, ccy: string) => <UnitValue v={v} unit="MONEY" ccy={ccy} />;

/** Builds the run request's facility parameters from the typed form values, by each parameter's declared kind. */
function buildParams(rows: PreviewRow[], values: Record<string, Record<string, string>>) {
  const out: Record<string, Record<string, unknown>> = {};
  const parse = (kind: string, raw: string): unknown => {
    const t = raw.trim();
    if (t === "") return undefined;
    if (kind === "TEXT" || kind === "DATE") return t;
    const n = Number(t.replace(/,/g, ""));
    return Number.isFinite(n) ? n : t;
  };
  for (const r of rows) {
    if (!r.parameters.length) continue;
    const fv = values[r.facilityRef] ?? {};
    const p: Record<string, unknown> = {};
    for (const prm of r.parameters) {
      const raw = fv[prm.key] ?? "";
      if (prm.kind === "ROWS") {
        const lines = raw.split("\n").map((l) => l.trim()).filter(Boolean);
        if (!lines.length) continue;
        p[prm.key] = lines.map((l) => {
          const cells = l.split(",");
          const o: Record<string, unknown> = {};
          (prm.columns ?? []).forEach((c, i) => {
            const v = parse(c.kind, cells[i] ?? "");
            if (v !== undefined) o[c.key] = v;
          });
          return o;
        });
      } else if (prm.kind === "FRACTION_LIST") {
        const parts = raw.split(",").map((x) => x.trim()).filter(Boolean).map(Number);
        if (parts.length) p[prm.key] = parts;
      } else {
        const v = parse(prm.kind, raw);
        if (v !== undefined) p[prm.key] = v;
      }
    }
    if (Object.keys(p).length) out[r.facilityRef] = p;
  }
  return out;
}

/** The form values a stated parameter set reads back as (so a re-run starts from the last run's inputs). */
function toValues(rows: PreviewRow[], stated: Record<string, Record<string, unknown>> | undefined) {
  const out: Record<string, Record<string, string>> = {};
  for (const r of rows) {
    const s = stated?.[r.facilityRef];
    if (!s) continue;
    const fv: Record<string, string> = {};
    for (const prm of r.parameters) {
      const v = s[prm.key];
      if (v == null) continue;
      if (prm.kind === "ROWS" && Array.isArray(v)) {
        fv[prm.key] = v.map((row: any) => (prm.columns ?? []).map((c) => (row?.[c.key] ?? "")).join(", ")).join("\n");
      } else if (Array.isArray(v)) {
        fv[prm.key] = v.join(", ");
      } else {
        fv[prm.key] = String(v);
      }
    }
    out[r.facilityRef] = fv;
  }
  return out;
}

export default function Assessment() {
  return (
    <div className="grid">
      <PageHeader context="deal" lanes={["det", "human"]}
        laneLabels={{ det: "DETERMINISTIC · PINNED PACK", human: "ANALYST RUNS · CREDIT OFFICER CONFIRMS" }} />
      <RequireDeal sub="Choose a deal to assess its facilities.">
        {(ref) => <DealAssessment key={ref} dealRef={ref} />}
      </RequireDeal>
    </div>
  );
}

function DealAssessment({ dealRef }: { dealRef: string }) {
  const { actor } = useApp();
  const [tick, setTick] = useState(0);
  const preview = useAsync<Preview>(() => assessments.preview(dealRef), [dealRef, tick]);
  const history = useAsync<any[]>(() => assessments.history(dealRef), [dealRef, tick]);
  const [selected, setSelected] = useState<number | null>(null);
  const [values, setValues] = useState<Record<string, Record<string, string>>>({});
  const [note, setNote] = useState("");
  const act = useAction();
  const versions = history.data ?? [];
  const latest = versions.length ? versions[versions.length - 1] : null;

  useEffect(() => {
    if (preview.data && latest) setValues(toValues(preview.data.facilities, latest.inputs?.facilityParameters));
  }, [preview.data, latest?.versionNo]); // eslint-disable-line react-hooks/exhaustive-deps

  if (preview.loading && !preview.data) return <LoadingState label="Reading the assessment methods for this deal" />;
  if (preview.error) return <ErrorState what="the assessment preview" error={preview.error} status={preview.errorStatus} onRetry={preview.reload} />;
  const pv = preview.data!;
  const ccy = pv.currency;
  const shown = versions.find((v) => v.versionNo === selected) ?? latest;
  const reload = () => setTick((t) => t + 1);
  const runReason = pv.refusals.length ? pv.refusals.join(" · ") : null;
  const run = (rerunOf?: number) => act.run(
    () => assessments.run(dealRef, { facilities: buildParams(pv.facilities, values), rerunOf, note: note.trim() || undefined }, actor),
    {
      success: (a: any) => `Assessment v${a.versionNo} run under ${a.packCode} v${a.packVersion}`,
      onDone: (a: any) => { setSelected(a.versionNo); reload(); },
      conflict: (m) => m,
    });

  const methodCols: Col<PreviewRow>[] = [
    { key: "facilityRef", header: "Facility", nowrap: true, render: (r) => <span className="ref">{r.facilityRef}</span> },
    { key: "facilityType", header: "Type", render: (r) => humanize(r.facilityType) },
    { key: "requestedAmount", header: "Requested", align: "right", render: (r) => money(r.requestedAmount, r.currency) },
    { key: "method", header: "Method", render: (r) => (r.method ? <StatusChip label={humanize(r.method).toUpperCase()} tone="info" /> : <StatusChip status="NO_METHOD" />) },
    { key: "reason", header: "Why", render: (r) => <span className="small">{r.reason}</span> },
    { key: "readsProjection", header: "Reads projection", render: (r) => (r.readsProjection ? "Yes" : "No") },
  ];

  return (
    <div className="stack">
      <Card title="Method per facility" sub="The active ASSESSMENT_METHOD pack selects one method per facility: the first rule whose facility types, segment, sector and amount band match."
        right={<span className="gov-chips">
          {pv.pack ? <span className="ref ref-wrap">{pv.pack.code} v{pv.pack.version}</span> : <StatusChip status="MISSING" label="NO ACTIVE PACK" />}
          {pv.pack?.illustrative && <StatusChip label="ILLUSTRATIVE PACK" tone="warn" title="The seeded pack's bands and margins are placeholders until the bank's policy supplies them" />}
        </span>}>
        <DataTable minimal id="assessment-methods" columns={methodCols} rows={pv.facilities} rowKey={(r) => r.facilityRef}
          empty={<EmptyState glyph="◴" title="No facilities" sub="The deal has no proposed facilities to assess." />} />
        {pv.pack?.policyRef && <div className="small muted mt-8">Policy: {pv.pack.policyRef}</div>}
      </Card>

      <Card title="Run the assessment" sub="Each run writes the next version; nothing earlier is overwritten. Inputs are the confirmed spread of record, the confirmed projection where a method reads one, and the facility parameters below."
        right={<DeterministicBadge label="DETERMINISTIC · NO MODEL" />}>
        <KeyValue items={[
          ["Spread of record", pv.spreadConfirmed ? `Version ${pv.spreadVersionNo ?? "—"} (confirmed)` : "Not confirmed"],
          ["Confirmed projection", pv.confirmedProjectionVersionNo != null ? `Version ${pv.confirmedProjectionVersionNo}` : "None confirmed"],
        ]} />
        {pv.facilities.filter((r) => r.parameters.length).map((r) => (
          <Fold key={r.facilityRef} label={`${r.facilityRef} · ${humanize(r.facilityType)} → ${humanize(r.method ?? "")}`} defaultOpen={!latest}>
            <div className="form-grid">
              {r.parameters.map((prm) => {
                const v = values[r.facilityRef]?.[prm.key] ?? "";
                const set = (nv: string) => setValues((s) => ({ ...s, [r.facilityRef]: { ...(s[r.facilityRef] ?? {}), [prm.key]: nv } }));
                const hint = prm.kind === "ROWS"
                  ? `One per line, comma-separated: ${(prm.columns ?? []).map((c) => c.label).join(", ")}`
                  : prm.kind === "FRACTION" || prm.kind === "FRACTION_LIST" ? "A decimal: 0.10 = 10%"
                  : prm.kind === "MONEY" ? `An amount in ${ccy}` : prm.kind === "DATE" ? "YYYY-MM-DD" : undefined;
                return (
                  <Field key={prm.key} label={prm.label} required={prm.required} hint={hint}>
                    {prm.kind === "ROWS"
                      ? <textarea rows={4} value={v} onChange={(e) => set(e.target.value)} />
                      : <input value={v} onChange={(e) => set(e.target.value)} />}
                  </Field>
                );
              })}
            </div>
          </Fold>
        ))}
        <div className="form-grid mt-8">
          <Field label="Note" hint="Optional, recorded on the version"><input value={note} onChange={(e) => setNote(e.target.value)} /></Field>
        </div>
        <div className="btnrow mt-8">
          <GateButton allowed={!runReason} reason={runReason} busy={act.busy} onClick={() => run()}>Run assessment</GateButton>
          {latest && (
            <GateButton allowed={!runReason} reason={runReason} busy={act.busy} kind="ghost" onClick={() => run(latest.versionNo)}>
              {`Re-run on v${latest.versionNo}'s pinned pack (${latest.packCode} v${latest.packVersion})`}
            </GateButton>
          )}
        </div>
        {act.refusal && <RefusalNotice message={act.refusal} kind={act.refusalKind ?? undefined} />}
      </Card>

      {history.loading && !history.data ? <LoadingState label="Loading the assessment versions" />
        : history.error ? <ErrorState what="the assessment versions" error={history.error} status={history.errorStatus} onRetry={history.reload} />
        : !shown ? <EmptyState glyph="◴" title="No assessment yet" sub="Run the assessment to record version 1." />
        : <VersionView dealRef={dealRef} version={shown} versions={versions} latest={latest} onSelect={setSelected} onChanged={reload} />}
    </div>
  );
}

function VersionView({ dealRef, version: v, versions, latest, onSelect, onChanged }: {
  dealRef: string; version: any; versions: any[]; latest: any; onSelect: (n: number) => void; onChanged: () => void;
}) {
  const { actor, roles } = useApp();
  const act = useAction();
  const ccy: string = v.currency;
  const result = v.result ?? {};
  const facilities: any[] = result.facilities ?? [];
  const totals = result.totals ?? {};
  const heldNone = roles.length > 0 && !roles.some((r) => CONFIRM_ROLES.has(String(r).toUpperCase()));
  const reason = v.status !== "DRAFT" ? `Version ${v.versionNo} is ${humanize(v.status).toLowerCase()} — a version is confirmed once`
    : latest && latest.versionNo !== v.versionNo ? `Version ${latest.versionNo} followed it — only the latest run may become the assessment of record`
    : !v.complete ? "Facilities have missing inputs — run it again with them stated"
    : sameActor(actor, v.runBy) ? `You (${actor}) ran this version — a second person confirms it (SoD · CONFIRMER ≠ RUNNER)`
    : heldNone ? `Confirming needs CREDIT OFFICER or CREDIT HEAD (assessment-confirm); you (${actor}) hold ${roles.join(", ")}`
    : null;
  const confirm = () => act.run(() => assessments.confirm(dealRef, v.versionNo, actor), {
    confirm: {
      title: `Confirm assessment v${v.versionNo} as the assessment of record?`,
      body: <>Run by <b>{v.runBy}</b> under {v.packCode} v{v.packVersion}: total assessed {money(v.totalAssessed, ccy)} against {money(v.totalRequested, ccy)} requested.</>,
      confirmLabel: "Confirm assessment",
    },
    success: `Assessment v${v.versionNo} confirmed as the assessment of record`,
    onDone: onChanged,
  });
  const opts = versions.map((x) => ({ code: String(x.versionNo), label: `v${x.versionNo} · ${humanize(x.status)}` }));

  const facCols: Col<any>[] = [
    { key: "facilityRef", header: "Facility", nowrap: true, render: (f) => <span className="ref">{f.facilityRef}</span> },
    { key: "facilityType", header: "Type", render: (f) => humanize(f.facilityType) },
    { key: "method", header: "Method", render: (f) => (f.method ? humanize(f.method) : <span className="muted">None</span>) },
    { key: "status", header: "Status", render: (f) => <StatusChip status={f.status} /> },
    { key: "requestedAmount", header: "Requested", align: "right", render: (f) => money(f.requestedAmount, ccy) },
    { key: "assessedLimit", header: "Assessed", align: "right", render: (f) => money(f.assessedLimit, ccy) },
    { key: "variance", header: "Variance", align: "right", render: (f) => money(f.variance, ccy) },
    { key: "breaches", header: "Breaches", align: "right", value: (f) => (f.breaches ?? []).length, render: (f) => String((f.breaches ?? []).length) },
  ];

  return (
    <Card title={`Assessment v${v.versionNo}`} sub="Quoted as recorded: re-reading a version returns the same figures."
      right={<span className="gov-chips">
        <StatusChip status={v.status} />
        <DeterministicBadge label="DETERMINISTIC" />
        {v.status === "CONFIRMED" && <HumanBadge label={`CONFIRMED · ${v.confirmedBy}`} />}
      </span>}>
      <div className="form-grid">
        <Field label="Version"><Select value={String(v.versionNo)} onChange={(x) => onSelect(Number(x))} options={opts} autoSingle={false} /></Field>
      </div>
      <KeyValue items={[
        ["Pack (pinned)", <><span className="ref">{v.packCode} v{v.packVersion}</span>{v.packIllustrative ? " · illustrative" : ""} · {v.packResolution === "PINNED_RERUN" ? `re-run of v${v.rerunOfVersionNo}'s pin` : "active at run time"}</>],
        ["Spread of record", `Version ${v.spreadVersionNo} · ${v.spreadPeriodLabel ?? "—"} (confirmed by ${v.spreadConfirmedBy ?? "—"})`],
        ["Projection", v.projectionVersionNo != null ? `Version ${v.projectionVersionNo} (confirmed)` : "Not read by any method"],
        ["Run by", `${v.runBy} · ${fmt.dateTime(v.createdAt)}`],
        ["Confirmed by", v.confirmedBy ? `${v.confirmedBy} · ${fmt.dateTime(v.confirmedAt)}` : "Not confirmed"],
        ["Money", `${ccy} · ${humanize(v.moneyBasis)}`],
        ...(v.note ? [["Note", v.note] as [string, string]] : []),
      ]} />
      <StatGrid>
        <Stat label="Total assessed" value={money(totals.totalAssessed, ccy)} />
        <Stat label="Total requested" value={money(totals.totalRequested, ccy)} />
        <Stat label="Variance" value={money(totals.totalVariance, ccy)} />
        <Stat label="Facilities assessed" value={`${totals.assessedFacilities ?? 0} of ${totals.facilities ?? facilities.length}`} />
      </StatGrid>
      {totals.totalsBasis && <div className="small muted">{totals.totalsBasis}</div>}
      <div className="mt-12">
        <DataTable minimal id="assessment-facilities" columns={facCols} rows={facilities} rowKey={(f) => String(f.facilityRef)} />
      </div>
      {facilities.map((f) => <FacilityDetail key={f.facilityRef} f={f} ccy={ccy} />)}
      <div className="btnrow mt-12">
        <GateButton allowed={!reason} reason={reason} busy={act.busy} onClick={confirm}
          consequence={<>your confirmation of assessment v{v.versionNo} as the deal's assessment of record, in your name. No figure changes; a later run is confirmed afresh</>}
          nextOwner="the assessed limits are read beside the credit proposal; the credit decision stays with the DoA authority">
          Confirm as assessment of record
        </GateButton>
      </div>
      {act.refusal && <RefusalNotice message={act.refusal} kind={act.refusalKind ?? undefined} />}
    </Card>
  );
}

function FacilityDetail({ f, ccy }: { f: any; ccy: string }) {
  const inputCols: Col<any>[] = [
    { key: "label", header: "Input", render: (r) => r.label },
    { key: "value", header: "Value", align: "right", value: (r) => (typeof r.value === "number" ? r.value : String(r.value ?? "")), render: (r) => <UnitValue v={r.value} unit={r.unit} ccy={ccy} /> },
    { key: "source", header: "Source", render: (r) => <span className="small">{r.source}</span> },
  ];
  const stepCols: Col<any>[] = [
    { key: "key", header: "Step", nowrap: true, render: (r) => <span className="ref">{r.key}</span> },
    { key: "label", header: "Working", render: (r) => r.label },
    { key: "formula", header: "Formula", render: (r) => <span className="small">{r.formula}</span> },
    { key: "value", header: "Value", align: "right", value: (r) => (typeof r.value === "number" ? r.value : String(r.value ?? "")), render: (r) => <UnitValue v={r.value} unit={r.unit} ccy={ccy} /> },
  ];
  const label = `${f.facilityRef} · ${humanize(f.facilityType)}${f.method ? ` → ${humanize(f.method)}` : ""}`;
  return (
    <Fold label={label} className="mt-8">
      <div className="stack">
        <div className="small"><b>Why this method:</b> {f.selection?.reason}</div>
        {(f.selection?.rulesNotMatched ?? []).length > 0 && (
          <div className="small muted">Rules not matched: {(f.selection.rulesNotMatched as string[]).join(" · ")}</div>
        )}
        {(f.policyRefs ?? []).length > 0 && <div className="small muted">Policy: {(f.policyRefs as string[]).join(" · ")}</div>}
        {(f.missingInputs ?? []).length > 0 && <Notice kind="err" title="Missing inputs (never read as 0)">{(f.missingInputs as string[]).join(" · ")}</Notice>}
        {(f.breaches ?? []).map((b: any, i: number) => <Notice key={`b${i}`} kind="warn" title={humanize(b.code)}>{b.message}</Notice>)}
        {(f.warnings ?? []).map((w: any, i: number) => <Notice key={`w${i}`} kind="info" title={humanize(w.code)}>{w.message}</Notice>)}
        {(f.inputs ?? []).length > 0 && <DataTable minimal id={`assessment-inputs-${f.facilityRef}`} columns={inputCols} rows={f.inputs} rowKey={(r) => String(r.key)} />}
        {(f.workings ?? []).length > 0 && (
          <div>
            <div className="row gap-6"><b>Workings</b><DeterministicBadge /></div>
            <DataTable minimal id={`assessment-workings-${f.facilityRef}`} columns={stepCols} rows={f.workings} rowKey={(r) => String(r.key)} />
          </div>
        )}
        {f.cashMargin != null && <div className="small">Cash margin to be held (security, not deducted): {money(f.cashMargin, ccy)}</div>}
        {Array.isArray(f.schedule) && <TermLoanDetail f={f} ccy={ccy} />}
      </div>
    </Fold>
  );
}

function TermLoanDetail({ f, ccy }: { f: any; ccy: string }) {
  const schedCols: Col<any>[] = [
    { key: "year", header: "Year", render: (y) => `Y${y.year}` },
    { key: "opening", header: "Opening", align: "right", render: (y) => money(y.opening, ccy) },
    { key: "principal", header: "Principal", align: "right", render: (y) => money(y.principal, ccy) },
    { key: "interest", header: "Interest", align: "right", render: (y) => money(y.interest, ccy) },
    { key: "debtService", header: "Debt service", align: "right", render: (y) => money(y.debtService, ccy) },
    { key: "existingDebtService", header: "Existing debt service", align: "right", render: (y) => money(y.existingDebtService, ccy) },
    { key: "cfads", header: "CFADS", align: "right", render: (y) => money(y.cfads, ccy) },
    { key: "dscr", header: "DSCR", align: "right", render: (y) => <UnitValue v={y.dscr} unit="TIMES" ccy={ccy} /> },
  ];
  const stressCols: Col<any>[] = [
    { key: "label", header: "Scenario", render: (s) => s.label },
    { key: "minDscr", header: "Min DSCR", align: "right", render: (s) => (s.state === "NOT_STATED" ? <span className="muted">Not stated</span> : <UnitValue v={s.minDscr} unit="TIMES" ccy={ccy} />) },
    { key: "averageDscr", header: "Average DSCR", align: "right", render: (s) => <UnitValue v={s.averageDscr} unit="TIMES" ccy={ccy} /> },
    { key: "debtCapacity", header: "Debt capacity", align: "right", render: (s) => money(s.debtCapacity, ccy) },
    { key: "meetsMinDscr", header: "Meets min DSCR", render: (s) => (s.meetsMinDscr == null ? <span className="muted">{s.reason ?? "Not stated"}</span> : s.meetsMinDscr ? <StatusChip status="OK" label="MEETS" tone="ok" /> : <StatusChip status="BREACH" label="BELOW MIN" tone="bad" />) },
  ];
  const optCols: Col<any>[] = [
    { key: "option", header: "Repayment option", render: (o) => <>{humanize(o.option)}{o.selected ? " (selected)" : ""}</> },
    { key: "minDscr", header: "Min DSCR", align: "right", render: (o) => <UnitValue v={o.minDscr} unit="TIMES" ccy={ccy} /> },
    { key: "averageDscr", header: "Average DSCR", align: "right", render: (o) => <UnitValue v={o.averageDscr} unit="TIMES" ccy={ccy} /> },
    { key: "finalYearShare", header: "Final-year share", align: "right", render: (o) => <UnitValue v={o.finalYearShare} unit="FRACTION" ccy={ccy} /> },
    { key: "balloon", header: "Balloon", render: (o) => (o.balloon ? "Yes" : "No") },
    { key: "debtCapacity", header: "Debt capacity", align: "right", render: (o) => money(o.debtCapacity, ccy) },
  ];
  return (
    <div className="stack">
      <div className="small muted">{f.scheduleBasis}</div>
      <DataTable minimal id={`assessment-schedule-${f.facilityRef}`} columns={schedCols} rows={f.schedule} rowKey={(y) => String(y.year)} />
      <div><b>Stress, side by side</b> <span className="small muted">{f.stressBasis}</span></div>
      <DataTable minimal id={`assessment-stress-${f.facilityRef}`} columns={stressCols} rows={f.stress ?? []} rowKey={(s) => String(s.code)} />
      <div><b>Repayment options</b></div>
      <DataTable minimal id={`assessment-options-${f.facilityRef}`} columns={optCols} rows={f.scheduleOptions ?? []} rowKey={(o) => String(o.option)} />
    </div>
  );
}
