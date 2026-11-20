import { useEffect, useMemo, useState } from "react";
import { audit, config, fmt, origination, spreadExport } from "../api";
import { useApp } from "../app-context";
import { sameActor } from "../authz";
import {
  type AskSpec, Badge, Button, Card, type Col, DataTable, DegradedNotice, DeterministicBadge, EmptyState,
  ErrorState, FallbackBadge, GateButton, GovFlow, KeyValue, LoadingState, NavLink, Notice, PageHeader, Panel,
  RefusalNotice, RequireDeal, SimChip, StatusChip, TableScroll, Tabs, useAction, useAsync,
} from "../ui";
import FinExtractPanel from "./FinExtractPanel";

/**
 * Financial spreading grid (PRD spreading UI). Rows are taxonomy line items, columns are reporting
 * periods. Each non-derived cell is a controlled input: an edit opens an override dialog (the
 * reason is optional; when the server answers that a material override needs one, the dialog
 * reopens with the reason required). Cancelling at either step restores the stored figure — the
 * UI never decides materiality. Cell provenance (source document · page · confidence) is shown per
 * cell, derived rows are read-only, and the deterministic ratios / trends / benchmark flags render
 * alongside.
 */

/** Demo build only (critic 25): sample lines are SIMULATED, carry no confidence, and block Confirm. */
const DEMO = (import.meta as any).env?.VITE_HELIX_DEMO === "true";
const SIMULATED = "SIMULATED";
const simLine = (value: number) => ({ value, sourceDocument: SIMULATED, sourcePage: SIMULATED, coordinates: SIMULATED });
const samplePeriods = (currency: string) => ({
  source: "MANUAL",
  note: "Demo build sample data — SIMULATED, not a statement",
  periods: [
    { label: "FY2024", gaap: "IFRS", currency, lines: {
      REVENUE: simLine(5e9), COGS: simLine(3.2e9), OPERATING_EXPENSES: simLine(0.9e9), DEPRECIATION: simLine(0.2e9),
      INTEREST_EXPENSE: simLine(0.15e9), TAX: simLine(0.12e9), TOTAL_ASSETS: simLine(6e9), CURRENT_ASSETS: simLine(2.5e9),
      CASH: simLine(0.6e9), CURRENT_LIABILITIES: simLine(1.5e9), SHORT_TERM_DEBT: simLine(0.5e9), LONG_TERM_DEBT: simLine(1.2e9),
      CURRENT_PORTION_LTD: simLine(0.2e9), NET_WORTH: simLine(2.8e9), CFO: simLine(0.7e9) } },
    { label: "FY2023", gaap: "IFRS", currency, lines: {
      REVENUE: simLine(4.5e9), COGS: simLine(2.95e9), OPERATING_EXPENSES: simLine(0.85e9), DEPRECIATION: simLine(0.18e9),
      INTEREST_EXPENSE: simLine(0.16e9), TAX: simLine(0.1e9), TOTAL_ASSETS: simLine(5.6e9), CURRENT_ASSETS: simLine(2.3e9),
      CASH: simLine(0.5e9), CURRENT_LIABILITIES: simLine(1.45e9), SHORT_TERM_DEBT: simLine(0.55e9), LONG_TERM_DEBT: simLine(1.25e9),
      CURRENT_PORTION_LTD: simLine(0.2e9), NET_WORTH: simLine(2.5e9), CFO: simLine(0.6e9) } },
  ],
});

// A cell's confidence is MEASURED or ABSENT. Absent is every derived line (a deterministic
// computation is not a measurement) and any input line whose source stated none; the API sends
// null for it. A hollow dot says "nothing was measured here" — colouring it red would report an
// unscored cell as a low-confidence one. A stated 0.0 is a measurement and still reads red.
function ConfDot({ c, simulated }: { c: number | null | undefined; simulated: boolean }) {
  if (simulated) return <span className="muted small" title="Simulated demo data — nothing was measured">◌</span>;
  if (c == null) return <span className="muted small" title="No extraction confidence stated">○</span>;
  const tone = c >= 0.85 ? "ok" : c >= 0.6 ? "warn" : "bad";
  return <span className={`xai-conf-val ${tone}`} title={`Confidence ${(c * 100).toFixed(0)}%`}>●</span>;
}

const VERSION_SOURCE: Record<string, string> = {
  FINEXTRACT: "FinExtract batch (adopted)",
  DOC_INTEL: "Built-in extraction (offline fallback)",
  MANUAL: "Entered by hand",
  RESUBMISSION: "Resubmitted",
};

type SpreadVersion = { versionNo: number; source: string; maker: string; at?: string };

/** Sentinel: the server refused an override without a reason (a material override). */
const NEED_REASON = { needReason: true } as const;

export default function Spreading() {
  return (
    <div className="grid">
      <PageHeader lanes={["ai", "human", "det"]} aiCapability="financial-extraction" context="deal" />
      <RequireDeal sub="Choose a deal in the Deal picker above to spread its financials. The multi-period grid loads with cell-level provenance; derived lines compute automatically.">
        {(ref, deal) => <SpreadingBody key={ref} refId={ref} deal={deal} />}
      </RequireDeal>
    </div>
  );
}

function SpreadingBody({ refId, deal }: { refId: string; deal: any }) {
  const ctx = useApp();
  const { run, busy, refusal, refusalKind } = useAction();
  // Level-1 currency view: figures shown in each period's native currency, or restated into the
  // counterparty's presentation currency (analyst edits always apply in the native currency).
  const [ccyView, setCcyView] = useState<"native" | "presentation">("native");
  // Controlled spread cells: a draft per edited cell. A cancelled or refused override drops the
  // draft, so the input shows the stored figure again.
  const [drafts, setDrafts] = useState<Record<number, string>>({});
  const analysis = useAsync(() => origination.analysis(refId), [refId]);
  // Who entered each spread version, read from the trail (SPREAD_VERSION_RECORDED). Used for the
  // maker ≠ checker pre-check on Confirm and for the version list; the server stays authoritative.
  const trail = useAsync(() => audit.subject("origination", "Application", refId), [refId]);
  // The governed FINANCIAL_TEMPLATE (chart augmentation + extraction map) for this deal.
  const template = useAsync(async () => {
    const rec = await config.resolveFinancialTemplate(deal?.jurisdiction, deal?.sector, deal?.segment);
    return rec?.payload ?? null;
  }, [refId, deal?.jurisdiction, deal?.sector, deal?.segment]);

  // A fresh analysis replaces every draft (the stored figures are now the truth on screen).
  useEffect(() => { setDrafts({}); }, [analysis.data]);

  const a = analysis.data;
  const periods: any[] = a?.periods || [];
  const presCcy: string | null = a?.presentationCurrency || null;
  const showPres = ccyView === "presentation" && !!presCcy;

  const versions: SpreadVersion[] = useMemo(() => (trail.data || [])
    .filter((e: any) => e?.eventType === "SPREAD_VERSION_RECORDED" && e?.detail?.versionNo != null)
    .map((e: any) => ({ versionNo: Number(e.detail.versionNo), source: String(e.detail.source ?? ""), maker: String(e.actor ?? ""), at: e.occurredAt }))
    .sort((x: SpreadVersion, y: SpreadVersion) => y.versionNo - x.versionNo), [trail.data]);
  const latest = versions[0];

  // Row order from the first period; union of any extra keys from later periods.
  const rowKeys: string[] = [];
  periods.forEach((p: any) => (p.lines || []).forEach((c: any) => {
    if (!rowKeys.includes(c.taxonomyKey)) rowKeys.push(c.taxonomyKey);
  }));
  const cellOf = (p: any, key: string) => (p.lines || []).find((c: any) => c.taxonomyKey === key);
  const labelOf = (key: string) => {
    for (const p of periods) { const c = cellOf(p, key); if (c) return { label: c.label as string, derived: !!c.derived }; }
    return { label: key, derived: false };
  };
  const allCells: any[] = periods.flatMap((p: any) => p.lines || []);
  const simulated = allCells.some((c) => c.sourceDocument === SIMULATED);
  const overriders = Array.from(new Set(allCells.filter((c) => c.overridden && c.overriddenBy).map((c) => String(c.overriddenBy))));

  // Confirm spread pre-check (contract §7.4): the maker of the latest version and anyone who
  // overrode a cell standing on it are refused by the server; say so before the click.
  const latestBlock: string | null = latest && sameActor(ctx.actor, latest.maker)
    ? (latest.source === "FINEXTRACT"
      ? `You (${ctx.actor}) adopted the FinExtract batch behind spread version ${latest.versionNo} — a different person must confirm it (SoD · ADOPTER ≠ CONFIRMER)`
      : `You (${ctx.actor}) entered spread version ${latest.versionNo} — a different person must confirm it (SoD · MAKER ≠ CHECKER)`)
    : null;
  const overrideBlock: string | null = overriders.some((o) => sameActor(o, ctx.actor))
    ? `You (${ctx.actor}) overrode a cell on this spread — a different person must confirm it (SoD · MAKER ≠ CHECKER)`
    : null;
  const confirmBlock: string | null = simulated ? "Demo data cannot become a spread of record" : latestBlock ?? overrideBlock;

  const reloadAll = () => { analysis.reload(); trail.reload(); };
  const dropDraft = (id: number) => setDrafts((d) => { const n = { ...d }; delete n[id]; return n; });

  const commitCell = async (cell: any, period: any) => {
    const raw = drafts[cell.id];
    if (raw === undefined) return;
    const v = parseFloat(raw.replace(/[, ]/g, ""));
    if (!Number.isFinite(v) || Math.abs(v - cell.value) < 1e-9) { dropDraft(cell.id); return; }
    const ccy: string = period.currency || "";
    const facts = (
      <KeyValue items={[
        ["Line", `${cell.label} · ${period.label}`],
        ["Stored figure", fmt.moneyFull(cell.value, ccy)],
        ["New figure", fmt.moneyFull(v, ccy)],
        ["Source", `${cell.sourceDocument || "—"}${cell.sourcePage ? ` · ${cell.sourcePage}` : ""}`],
      ]} />
    );
    const spec: AskSpec = {
      title: "Override spread cell",
      body: <>{facts}<p className="small muted mt-8">An override replaces the figure rating, capital and pricing read. A material override resets the spread to unconfirmed.</p></>,
      confirmLabel: "Apply override",
      fields: [{ name: "reason", label: "Reason", kind: "textarea", hint: "Optional here — the server requires one when the override is material." }],
    };
    let serverMsg = "";
    const first = await run(async (input) => {
      const reason = String(input?.reason ?? "").trim();
      try {
        return await origination.override(cell.id, { value: v, reason: reason || undefined }, ctx.actor);
      } catch (e: any) {
        if (e?.status === 400 && !reason && /reason/i.test(String(e?.message ?? ""))) { serverMsg = String(e.message); return NEED_REASON; }
        throw e;
      }
    }, { confirm: spec, success: (r: any) => (r === NEED_REASON ? "" : "Override applied") });
    if (first === NEED_REASON) {
      const second = await run((input) => origination.override(cell.id, { value: v, reason: String(input?.reason ?? "").trim() }, ctx.actor), {
        confirm: {
          ...spec,
          title: "Material override — reason required",
          body: <>{facts}<Notice kind="warn">{serverMsg}</Notice></>,
          fields: [{ name: "reason", label: "Reason", kind: "textarea", required: true }],
        },
        success: "Material override applied — the spread must be re-confirmed",
      });
      if (second === undefined) { dropDraft(cell.id); return; }
      reloadAll();
      return;
    }
    if (first === undefined) { dropDraft(cell.id); return; }
    reloadAll();
  };

  const confirmSpread = () => run(() => origination.confirmSpread(refId, ctx.actor), {
    confirm: {
      title: `Confirm the spread for ${refId}?`,
      body: "Confirming releases these figures to rating, capital and pricing. You confirm as a different person from whoever entered or overrode them.",
      confirmLabel: "Confirm spread",
    },
    success: "Spread confirmed — it can now be rated",
    reload: reloadAll,
  });

  const runFallback = () => run(() => origination.spreadFromExtraction(refId, {}, ctx.actor), {
    success: "DRAFT spread pre-filled from the confirmed Document Intelligence extraction — review it, then a different person confirms",
    reload: reloadAll,
  });

  const loadSample = () => run(() => origination.spread(refId, samplePeriods(deal?.currency || ""), ctx.actor), {
    success: "Demo sample loaded — SIMULATED data, it cannot be confirmed",
    reload: reloadAll,
  });

  if (analysis.loading && !a) return <LoadingState label="Loading the spread" />;
  if (analysis.error && !a) {
    return <ErrorState what="the spread" error={analysis.error} status={analysis.errorStatus} onRetry={analysis.reload} />;
  }

  const fallbackFlow = (
    <GovFlow lane="det" ai="BUILT-IN EXTRACTION · OFFLINE FALLBACK" human="ANALYST CONFIRMS"
      note="maps a confirmed extraction into a DRAFT spread; never auto-confirmed" />
  );

  return (
    <>
      <Card title="Spread status"
        right={<span className="row gap-6">
          {a?.financialTemplate && a.financialTemplate !== "(none)" && <Badge kind="info">CHART · {a.financialTemplate}</Badge>}
          {periods.length > 0 && <StatusChip status={a?.spreadConfirmed ? "CONFIRMED" : "DRAFT"} />}
        </span>}>
        <div className="row">
          <Button kind="ghost" busy={busy} onClick={runFallback}>Use built-in extraction (offline fallback)</Button>
          {DEMO && periods.length === 0 && (
            <span className="row gap-6">
              <Button kind="ghost" busy={busy} onClick={loadSample}>Load sample financials</Button>
              <SimChip label="DEMO DATA" />
            </span>
          )}
          {periods.length > 0 && (a?.spreadConfirmed
            ? <span className="row gap-6"><StatusChip status="CONFIRMED" /><NavLink to="risklab" kind="chip">Rate it on Risk Lab →</NavLink></span>
            : <GateButton allowed={!confirmBlock} reason={confirmBlock} busy={busy} onClick={confirmSpread}>Confirm spread</GateButton>)}
          {periods.length > 0 && (
            <Button kind="ghost" onClick={() => spreadExport.download(refId, ctx.actor, (m, err) => ctx.notify(m, err ? "err" : "ok"))}>
              Download spread (CSV)
            </Button>
          )}
        </div>
        {refusal && <RefusalNotice message={refusal} kind={refusalKind ?? undefined} rule="MAKER ≠ CHECKER" />}
        <div className="mt-12">{fallbackFlow}</div>
        <Notice kind="info">
          FinExtract (below) is the extraction path for financial statements. When it is offline, extract the statement
          on <NavLink to="docintel">Document Intelligence</NavLink> and confirm it there; <strong>Use built-in extraction (offline fallback)</strong> then
          maps that confirmed extraction into a DRAFT spread. It reads fewer lines; the analyst completes it and a different person confirms it.
        </Notice>
        <Notice kind="info" title="Provenance and the confirm gate">
          A filled dot is a stated extraction confidence (green ≥ 0.85, amber ≥ 0.6, red below); a hollow dot means no confidence was
          stated — every derived line, and any input line whose source did not score it. Hover a cell for its source document and page.
          Confirm spread is maker-checker: whoever entered the latest version, adopted the FinExtract batch behind it, or overrode a cell
          on it is refused, so a different person confirms.
        </Notice>
        <Panel title="Spread versions" right={<Badge kind="info">FROM THE AUDIT TRAIL</Badge>}>
          {trail.error ? (
            <DegradedNotice source="Audit trail" error={trail.error}>the version list and the maker pre-check are not shown — the server still enforces maker ≠ checker</DegradedNotice>
          ) : trail.loading && !trail.data ? (
            <LoadingState rows={1} label="Loading spread versions" />
          ) : versions.length === 0 ? (
            <p className="muted small">No spread version recorded yet.</p>
          ) : (
            <DataTable minimal id="spread-versions" rows={versions} rowKey={(x) => String(x.versionNo)}
              columns={[
                { key: "versionNo", header: "Version", align: "right", render: (x) => `v${x.versionNo}`, value: (x) => x.versionNo },
                { key: "source", header: "Source", render: (x) => (
                  <span className="row gap-6">
                    {VERSION_SOURCE[x.source] ?? x.source}
                    {x.source === "DOC_INTEL" && <FallbackBadge />}
                  </span>
                ) },
                { key: "maker", header: "Entered by", render: (x) => <span className="ref">{x.maker}</span> },
                { key: "at", header: "Recorded", nowrap: true, render: (x) => (x.at ? fmt.dateTime(x.at) : "—"), value: (x) => x.at ?? "" },
              ] as Col<SpreadVersion>[]} />
          )}
        </Panel>
      </Card>

      <FinExtractPanel refId={refId} onAdopted={reloadAll} onFallback={runFallback} />

      {template.error ? (
        <DegradedNotice source="FINANCIAL_TEMPLATE master" error={template.error}>the resolved chart-of-accounts template is not shown; spreading still works</DegradedNotice>
      ) : template.data ? <TemplateCard t={template.data} /> : null}

      {periods.length === 0 ? (
        <Card>
          <EmptyState glyph="▦" title="No spread on this deal yet"
            sub="Send the audited statements to FinExtract above, or use the built-in extraction (offline fallback) once a Document Intelligence extraction is confirmed. Either way the spread lands as a DRAFT that a different person confirms."
            action={<NavLink to="docintel" kind="chip">Open Document Intelligence →</NavLink>} />
        </Card>
      ) : (
        <>
          <Card title="Spread grid" sub={`${rowKeys.length} line items × ${periods.length} period(s)`}
            right={<span className="row gap-6">
              {simulated && <SimChip label="DEMO DATA" />}
              <DeterministicBadge label="DERIVED LINES · DETERMINISTIC" />
              {presCcy && (a?.currencyConsistent
                ? <Badge kind="info">SINGLE CURRENCY · {presCcy}</Badge>
                : <Badge kind="warn">MULTI-CURRENCY → {presCcy}</Badge>)}
            </span>}>
            {presCcy && !a?.currencyConsistent && (
              <>
                <Tabs active={ccyView} onChange={(k) => setCcyView(k as "native" | "presentation")}
                  tabs={[{ key: "native", label: "Native" }, { key: "presentation", label: `Presentation · ${presCcy}` }]} />
                <Notice kind="info">
                  Periods span multiple currencies — figures are normalised to <strong>{presCcy}</strong> for cross-period trends.
                  Analyst edits always apply in the cell's native currency. Balance-sheet stocks take the <strong>closing</strong> rate
                  and P&amp;L lines the <strong>period-average</strong> rate; each period's header names the rate it used and its source.
                </Notice>
              </>
            )}
            {a?.annualisation && Object.keys(a.annualisation).length > 0 && (
              <Notice kind="info" title="Part-year period(s) annualised">
                {Object.entries(a.annualisation).map(([label, f]: any) => `${label} × ${f}`).join(", ")}. The grid shows the figures
                as reported; the ratios below (and the figures that feed rating, capital and pricing) are computed on FLOW lines
                restated to an annual run-rate. Balance-sheet stocks are period-end balances and are never scaled, and annual debt
                service is re-derived rather than multiplied.
              </Notice>
            )}
            <TableScroll>
              {/* ui-contract: allow raw-table — the spread grid is a matrix editor (contract §8.1 a) */}
              <table className="mt-8">
                <thead>
                  <tr>
                    <th>Line item</th>
                    {periods.map((p: any) => (
                      <th key={p.periodId} className="num">{p.label}<br />
                        <small className="muted">
                          {p.gaap} · {showPres ? presCcy : p.currency}
                          {showPres && p.currency !== presCcy && p.fxToPresentation != null
                            ? ` @ ${p.fxToPresentation}${p.fxRateSource ? " · " + String(p.fxRateSource).replace(/_/g, " ").toLowerCase() : ""}` : ""}
                          {/* Flows translate at the PERIOD-AVERAGE rate, closing balances at the closing rate.
                              Shown only when the two actually differ (CLOSING_FALLBACK otherwise). */}
                          {showPres && p.currency !== presCcy && p.fxFlowRate != null
                            && p.fxToPresentation != null && p.fxFlowRate !== p.fxToPresentation
                            ? ` · flows @ ${p.fxFlowRate}${p.fxFlowRateSource ? " · " + String(p.fxFlowRateSource).replace(/_/g, " ").toLowerCase() : ""}` : ""}
                        </small>
                        {/* A part-year period's FLOW lines are annualised BEFORE the ratios are computed,
                            so the ratio rows deliberately do not match the printed figures above. */}
                        {p.periodMonths != null && p.periodMonths !== 12 && (
                          <><br /><Badge kind="warn">{p.periodMonths}m{p.stub ? " stub" : ""} · flows ×{p.annualisationFactor}</Badge></>
                        )}
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {rowKeys.map((key) => {
                    const meta = labelOf(key);
                    return (
                      <tr key={key}>
                        <td>
                          {meta.label}
                          {meta.derived && <small className="muted"> · derived</small>}
                          <br /><small className="muted mono">{key}</small>
                        </td>
                        {periods.map((p: any) => {
                          const c = cellOf(p, key);
                          if (!c) return <td key={p.periodId} className="num muted">—</td>;
                          const shown = showPres && p.presentationValues && p.presentationValues[key] != null ? p.presentationValues[key] : c.value;
                          const shownCcy: string = (showPres ? presCcy : p.currency) || "";
                          const overrideChip = c.overridden && (
                            <div className="right mt-4" title={`${c.overriddenBy ? `by ${c.overriddenBy}` : ""}${c.overrideReason ? ` · ${c.overrideReason}` : ""}`}>
                              <Badge kind={c.materialOverride ? "warn" : "info"}>{c.materialOverride ? "MATERIAL OVERRIDE" : "OVERRIDE"}</Badge>
                            </div>
                          );
                          if (c.derived) return <td key={p.periodId} className="num muted nowrap">{fmt.money(shown, shownCcy)}</td>;
                          // In presentation view, a restated cell is read-only (edits are always native-currency).
                          if (showPres && p.currency !== presCcy) {
                            return (
                              <td key={p.periodId} className="num nowrap" title={`native ${fmt.moneyFull(c.value, p.currency || "")}`}>
                                {fmt.money(shown, shownCcy)}{overrideChip}
                              </td>
                            );
                          }
                          const isSim = c.sourceDocument === SIMULATED;
                          return (
                            <td key={p.periodId} className="num">
                              <div className="row gap-6 nowrap">
                                <ConfDot c={c.confidence} simulated={isSim} />
                                <input className="dt-edit-input right" inputMode="decimal"
                                  aria-label={`${meta.label} ${p.label}`}
                                  value={drafts[c.id] ?? Math.round(c.value).toLocaleString("en-US")}
                                  title={`${c.sourceDocument || "—"}${c.sourcePage ? " · " + c.sourcePage : ""}`}
                                  onChange={(e) => { const val = e.target.value; setDrafts((d) => ({ ...d, [c.id]: val })); }}
                                  onKeyDown={(e) => {
                                    // preventDefault: the Enter must not fall through to the override
                                    // dialog that the blur opens (it would activate its focused button).
                                    if (e.key === "Enter") { e.preventDefault(); (e.currentTarget as HTMLInputElement).blur(); }
                                    if (e.key === "Escape") dropDraft(c.id);
                                  }}
                                  onBlur={() => { void commitCell(c, p); }} />
                              </div>
                              {overrideChip}
                            </td>
                          );
                        })}
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </TableScroll>
          </Card>

          <div className="grid cols-2">
            <Card title="Ratios" sub="Computed per period from the working spread." right={<DeterministicBadge />}>
              <RatiosTable periods={periods} />
            </Card>
            <Card title="Trends & benchmark flags" right={<DeterministicBadge />}
              sub={presCcy ? `Cross-period trends computed in ${presCcy} (ratios are currency-agnostic).` : undefined}>
              {a?.trends && Object.keys(a.trends).length > 0
                ? <KeyValue keyPrefix="trend" items={Object.entries(a.trends).map(([k, v]: [string, any]) => [k, fmt.pct(v)])} />
                : <p className="muted small">The engine stated no trends for this spread (one period, or no comparable lines).</p>}
              {(a?.benchmarkFlags || []).length > 0 && (
                <Notice kind="warn" title="Benchmark flags">{a.benchmarkFlags.join(" · ")}</Notice>
              )}
            </Card>
          </div>
        </>
      )}
    </>
  );
}

function TemplateCard({ t }: { t: any }) {
  const extraInputs: any[] = t.extraInputLines || [];
  const extraDerived: any[] = t.extraDerivedLines || [];
  const extraRatios: any[] = t.extraRatios || [];
  const extra = [
    ...extraInputs.map((l) => ({ kind: "input", key: l.key, formula: l.label || "—" })),
    ...extraDerived.map((d) => ({ kind: "derived", key: d.key, formula: d.formula })),
    ...extraRatios.map((r) => ({ kind: "ratio", key: r.key, formula: r.formula })),
  ];
  const mapEntries = Object.entries((t.extractionMap || {}) as Record<string, string>).map(([field, key]) => ({ field, key }));
  return (
    <Card title="Resolved chart-of-accounts template"
      sub="The governed FINANCIAL_TEMPLATE master resolved for this deal. It augments the canonical chart with the extra lines and ratios below, and drives the extraction → spread mapping."
      right={<Badge kind="info">{t.templateKey || t.displayName || "TEMPLATE"}</Badge>}>
      <div className="grid cols-2">
        <Panel title="Extra lines & ratios" right={<DeterministicBadge />}>
          {extra.length === 0 ? (
            <p className="muted small">No augmentation — the canonical chart applies unchanged.</p>
          ) : (
            <DataTable minimal id="spread-template-extra" rows={extra} rowKey={(x) => `${x.kind}-${x.key}`}
              columns={[
                { key: "kind", header: "Kind" },
                { key: "key", header: "Key", render: (x) => <span className="mono">{x.key}</span> },
                { key: "formula", header: "Formula", render: (x) => <span className="mono">{x.formula}</span> },
              ]} />
          )}
        </Panel>
        <Panel title="Extraction mapping" right={<DeterministicBadge label="MASTER-DRIVEN" />}>
          <p className="muted small">
            Extraction field name → canonical taxonomy key. A confirmed extraction is mapped against this master to pre-fill a
            DRAFT spread; the built-in default applies for any field the template omits.
          </p>
          {mapEntries.length === 0 ? (
            <p className="muted small">No template mapping — the built-in default applies.</p>
          ) : (
            <DataTable id="spread-template-map" rows={mapEntries} rowKey={(x) => x.field} initialPageSize={10}
              columns={[
                { key: "field", header: "Extraction field", render: (x) => <span className="mono">{x.field}</span> },
                { key: "key", header: "Canonical key", render: (x) => <span className="mono">{x.key}</span> },
              ]} />
          )}
        </Panel>
      </div>
    </Card>
  );
}

function RatiosTable({ periods }: { periods: any[] }) {
  const ratioKeys: string[] = [];
  periods.forEach((p) => Object.keys(p.ratios || {}).forEach((k) => { if (!ratioKeys.includes(k)) ratioKeys.push(k); }));
  if (ratioKeys.length === 0) return <p className="muted small">The engine stated no ratios for this spread.</p>;
  const cols: Col<string>[] = [
    { key: "ratio", header: "Ratio", render: (k) => <span className="mono">{k}</span>, value: (k) => k },
    ...periods.map((p) => ({
      key: `p-${p.periodId}`, header: String(p.label), align: "right" as const, nowrap: true,
      render: (k: string) => { const v = (p.ratios || {})[k]; return v == null ? "—" : fmt.num(v); },
      value: (k: string) => (p.ratios || {})[k] ?? 0,
    })),
  ];
  return <DataTable minimal id="spread-ratios" rows={ratioKeys} rowKey={(k) => k} columns={cols} />;
}
