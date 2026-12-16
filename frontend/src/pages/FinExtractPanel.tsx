import { useEffect, useState } from "react";
import { finExtract, fmt } from "../api";
import { useApp } from "../app-context";
import {
  Badge, Button, Card, type Col, DataTable, ErrorState, Field, Fold, HumanBadge, LoadingState, ModuleFlow, ModuleStatus,
  MultiFileInput, NavLink, Notice, Panel, RefusalNotice, Select, StatusChip, useAction, useAiCapability, useAsync,
} from "../ui";

/**
 * FinExtract — the financial-statement extractor, built into CPS as a module (a Card section of
 * Financial Spreading, never a separate product).
 *
 * The flow on this panel is the governance, not a decoration of it:
 *   1. SEND: the analyst sends the statement; origination forwards it to the module server-side.
 *   2. SNAPSHOT (advisory): CPS freezes the module's figures, mapped onto the spread's lines, each
 *      with its page and position. Nothing has reached the spread.
 *   3. ADOPT: a named human accepts the snapshot as ONE batch, on the basis they pick for this deal.
 *      That drafts an UNCONFIRMED spread whose maker is the adopter.
 *   4. CONFIRM (on the grid): a DIFFERENT human confirms the spread; the adopter is refused.
 */

/** A figure in the statement's own currency; when the statement states none, the bare number. */
function money(v: number | null | undefined, ccy: string | null): string {
  if (v == null) return "—";
  return ccy ? fmt.money(v, ccy) : Number(v).toLocaleString("en-US", { maximumFractionDigits: 2 });
}

const BASES = [{ code: "STANDALONE", label: "Standalone" }, { code: "CONSOLIDATED", label: "Consolidated" }];

/** A long file name shortened in the middle, keeping its extension: "01_Audited_Financ….pdf". */
function shortFileName(name: string, max = 26): string {
  const s = String(name ?? "");
  if (s.length <= max) return s;
  const dot = s.lastIndexOf(".");
  const ext = dot > 0 && s.length - dot <= 6 ? s.slice(dot) : "";
  return `${s.slice(0, Math.max(4, max - ext.length - 1))}…${ext}`;
}
/** The Run picker's option: number · status · the shortened file name (fits the field; status never clipped). */
function runOptionLabel(r: any): string {
  const status = String(r?.status ?? "").replace(/_/g, " ");
  return `#${r?.id} · ${status} · ${shortFileName(r?.fileName ?? "", 22)}`;
}
/** The selected run in full, as the field hint: number, file name and the spread version it drafted. */
function runHint(r: any): string {
  return `#${r?.id} · ${r?.fileName ?? "—"}${r?.spreadVersionNo != null ? ` · drafted spread v${r.spreadVersionNo}` : ""}`;
}

export default function FinExtractPanel({ refId, onAdopted, onFallback }: {
  refId: string; onAdopted: () => void;
  /** The host's offline fallback action ("Use built-in extraction (offline fallback)"). */
  onFallback?: () => void;
}) {
  const ctx = useApp();
  const { run: act, busy, refusal, refusalKind } = useAction();
  const enabled = useAiCapability("financial-extraction");
  const status = useAsync(() => finExtract.status(), []);
  const runs = useAsync(() => finExtract.list(refId), [refId]);
  const [selected, setSelected] = useState<number | null>(null);
  const [files, setFiles] = useState<File[]>([]);
  const [adoptResult, setAdoptResult] = useState<any>(null);
  const [source, setSource] = useState<{ page: number; bbox?: any; label?: string; url?: string; error?: string } | null>(null);

  const list: any[] = runs.data || [];
  const run = list.find((r) => r.id === selected) || list[0] || null;
  // ModuleStatus: undefined while loading (nothing shown), null when the status could not be read.
  const moduleStatus = status.loading && !status.data ? undefined : status.error ? null : status.data;
  const available = !!status.data?.available;

  // A RUNNING run is polled until the module finishes; the GET itself snapshots it. A failed poll is
  // not swallowed for good: the next list load shows the run's real state (or its error).
  useEffect(() => {
    if (!run || run.status !== "RUNNING") return;
    const t = setTimeout(async () => {
      try { await finExtract.get(refId, run.id, ctx.actor); } catch { /* the reload below shows the run's state */ }
      runs.reload();
    }, 2000);
    return () => clearTimeout(t);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [run?.id, run?.status, refId]);

  useEffect(() => () => { if (source?.url) URL.revokeObjectURL(source.url); }, [source?.url]);

  const send = async () => {
    const file = files[0];
    if (!file) return;
    const r = await act(() => finExtract.start(refId, file, ctx.actor), {
      success: (x: any) => (x.status === "READY" ? "FinExtract snapshot ready — review it, then adopt or reject" : "Sent to FinExtract"),
      reload: runs.reload,
    });
    if (r) { setSelected(r.id); setAdoptResult(null); setFiles([]); }
  };

  const snap = run?.snapshot || null;
  const periods: any[] = snap?.periods || [];
  const unmapped: any[] = snap?.unmapped || [];
  const bases: string[] = (snap?.bases || []).map((b: any) => (b == null ? "NOT STATED" : String(b)));
  const batchSize = periods.reduce((n, p) => n + (p.lines || []).length, 0);
  const unitCcy: string | null = snap?.units?.currency || null;
  const ccy = (p: any): string | null => p?.currency || unitCcy;
  const noCurrency = periods.length > 0 && periods.some((p) => !ccy(p));

  const adopt = async () => {
    if (!run) return;
    const r = await act((input) => finExtract.adopt(refId, run.id, {
      basis: String(input?.basis ?? ""), note: String(input?.note ?? "").trim() || undefined,
    }, ctx.actor), {
      confirm: {
        title: `Adopt FinExtract run #${run.id} as one batch?`,
        body: (
          <>
            <p>This adopts all <strong>{batchSize}</strong> mapped figures as ONE batch and drafts an UNCONFIRMED spread version with
              you as its maker. You cannot confirm that spread — a different person confirms it on the grid.</p>
            {unmapped.length > 0 && <p className="small muted">{unmapped.length} printed line(s) the module could not map are held back and are not adopted.</p>}
          </>
        ),
        confirmLabel: `Adopt ${batchSize} figures`,
        fields: [
          { name: "basis", label: "Basis for this deal", kind: "select", required: true, options: BASES,
            hint: `The module states: ${bases.join(", ") || "none"}` },
          { name: "note", label: "Note (optional)", kind: "textarea" },
        ],
      },
      success: (x: any) => `Adopted as one batch of ${x.run.adoptedFigureCount} figures — a different person now confirms the spread`,
      reload: runs.reload,
    });
    if (r) { setAdoptResult(r); onAdopted(); }
  };

  const reject = () => {
    if (!run) return;
    return act((input) => finExtract.reject(refId, run.id, String(input?.reason ?? "").trim(), ctx.actor), {
      confirm: {
        title: `Reject FinExtract run #${run.id}?`,
        body: "Nothing from this run reaches the spread. The reason is recorded on the trail.",
        confirmLabel: "Reject run", tone: "danger",
        fields: [{ name: "reason", label: "Reason", kind: "textarea", required: true }],
      },
      success: "Run rejected",
      reload: runs.reload,
    });
  };

  const showSource = async (page: number, bbox?: any, label?: string) => {
    if (!run || !page) return;
    try {
      const url = await finExtract.pageImage(refId, run.id, page, ctx.actor);
      setSource({ page, bbox, label, url });
    } catch (e: any) {
      setSource({ page, bbox, label, error: String(e?.message ?? `Source page ${page} unavailable`) });
    }
  };

  const sourceLink = (page: number, bbox: any, text: string) => (
    <Button kind="subtle" size="sm" onClick={() => { void showSource(page, bbox, text); }}>{text} · p{page}</Button>
  );

  const lineCols = (p: any): Col<any>[] => [
    { key: "label", header: "Spread line" },
    { key: "value", header: "Figure", align: "right", nowrap: true, render: (l) => <span title={ccy(p) ? fmt.moneyFull(l.value, ccy(p)!) : undefined}>{money(l.value, ccy(p))}</span>, value: (l) => l.value ?? 0 },
    { key: "components", header: "Read from", sortable: false, render: (l) => (
      <div className="stack gap-6">
        {(l.components || []).map((c: any, i: number) => (
          <span key={i} className="row gap-6">
            {sourceLink(c.page, c.bbox, c.sourceLabel)}
            {l.components.length > 1 && <span className="muted small">{money(c.value, ccy(p))}</span>}
          </span>
        ))}
      </div>
    ) },
    { key: "confidence", header: "Confidence", align: "right", render: (l) => (l.confidence == null ? <span className="muted">not stated</span> : `${Math.round(l.confidence * 100)}%`), value: (l) => l.confidence ?? -1 },
  ];

  return (
    <Card title="Statement extraction · FinExtract"
      sub="Send the audited statements. CPS keeps its own snapshot of what the module read, with the page and position of every figure."
      right={moduleStatus === undefined ? undefined : <ModuleStatus module="FinExtract" status={moduleStatus} />}>
      <ModuleFlow module="FinExtract" verb="EXTRACTS"
        modelCalled={run && run.snapshotAt ? (typeof run.modelCalled === "boolean" ? run.modelCalled : null) : undefined}
        human="ANALYST ADOPTS ONE BATCH → CHECKER CONFIRMS"
        note={run && run.snapshotAt && typeof run.modelCalled === "boolean" ? (run.modelCalled
          ? "the module called a model to map captions on this run"
          : "the module mapped captions with its own rules on this run; no model was called") : undefined} />

      {status.error && (
        <Notice kind="warn" title="FinExtract status could not be read">
          {status.error} Extraction may still work; if it does not, extract the statement on <NavLink to="docintel">Document Intelligence</NavLink> and
          use the built-in extraction (offline fallback).
        </Notice>
      )}
      {status.data && !available && (
        <Notice kind="warn" title="FinExtract is offline">
          {status.data.message} Extract the statement on <NavLink to="docintel">Document Intelligence</NavLink> and confirm it there, then use the
          built-in extraction (offline fallback). The spread version it creates is labelled as the fallback.
          {onFallback && <div className="mt-8"><Button kind="ghost" busy={busy} onClick={onFallback}>Use built-in extraction (offline fallback)</Button></div>}
        </Notice>
      )}
      {!enabled && (
        <Notice kind="warn" title="AI capability financial-extraction is switched off">
          Sending to FinExtract is off — see <NavLink to="governance" opts={{ focus: "capability:financial-extraction" }}>AI Governance</NavLink>.
          Runs already on file can still be adopted or rejected, and the built-in extraction (offline fallback) still works.
        </Notice>
      )}

      <div className="form-grid mt-12">
        <Field label="Audited financial statements">
          <MultiFileInput multiple={false} accept=".pdf,.xlsx,.xls,.csv" files={files} onChange={setFiles}
            buttonLabel="Choose statement" ariaLabel="Audited financial statements" disabled={!enabled || !available} />
        </Field>
        <div className="row">
          <Button disabled={files.length === 0 || !available || !enabled} busy={busy} onClick={send}>Send to FinExtract</Button>
        </div>
        {list.length > 1 && (
          // A compact option (run · status · shortened file name) so the status is never clipped off the
          // end of a long file name; the selected run's full file name and spread version are the hint.
          <Field label="Run" hint={run ? runHint(run) : undefined}>
            <Select value={String(run?.id ?? "")} onChange={(v) => { setSelected(Number(v)); setAdoptResult(null); setSource(null); }}
              options={list.map((r) => ({ code: String(r.id), label: runOptionLabel(r) }))} />
          </Field>
        )}
      </div>

      {runs.loading && !runs.data && <LoadingState rows={2} label="Loading FinExtract runs" />}
      {runs.error && <ErrorState what="FinExtract runs" error={runs.error} status={runs.errorStatus} onRetry={runs.reload} />}
      {refusal && <RefusalNotice message={refusal} kind={refusalKind ?? undefined} />}

      {run && (
        <div className="mt-12">
          <div className="row gap-6">
            <StatusChip status={run.status} />
            <span className="muted small">Run #{run.id} · {run.fileName} · module run {run.moduleRunId}{run.moduleRulebook ? ` · chart ${run.moduleRulebook}` : ""}</span>
          </div>
          {run.batchStatement && <Notice kind="info">{run.batchStatement}</Notice>}
          {run.error && <Notice kind="err">{run.error}</Notice>}
          {(snap?.warnings || []).map((w: string, i: number) => <Notice key={i} kind="warn">{w}</Notice>)}
          {noCurrency && (
            <Notice kind="warn">The statement states no currency for some periods — those figures are shown as read, with no currency assumed.</Notice>
          )}
        </div>
      )}

      {/* The figures the module read: open while the run awaits adoption (the person reviews them before adopting);
          once adopted or rejected they are the run's record, behind the fold. */}
      {run && periods.length > 0 && (
        <Fold key={run.id} label="Show the figures FinExtract read" count={batchSize} defaultOpen={run.status === "READY"}>
        <div className={source ? "grid cols-2" : undefined}>
          <div className="stack">
            {periods.map((p) => (
              <Panel key={p.periodKey}
                title={<>Period ending <strong>{p.periodEnd || p.periodKey}</strong></>}
                right={<span className="row gap-6">
                  <Badge kind="info">BASIS · {p.basis || "NOT STATED"}</Badge>
                  <Badge kind="info">{ccy(p) ?? "CURRENCY NOT STATED"}</Badge>
                  <span className="muted small">{(p.lines || []).length} figure(s)</span>
                </span>}>
                <DataTable minimal id={`finextract-${run.id}-${p.periodKey}`} rows={p.lines || []} rowKey={(l: any) => l.cpsKey} columns={lineCols(p)} />
              </Panel>
            ))}

            {unmapped.length > 0 && (
              <details>
                <summary>{unmapped.length} printed line(s) held back — not adopted</summary>
                <DataTable minimal id={`finextract-${run.id}-unmapped`} rows={unmapped.map((u, i) => ({ ...u, _i: i }))} rowKey={(u: any) => String(u._i)}
                  columns={[
                    { key: "sourceLabel", header: "Printed line", render: (u: any) => (u.page ? sourceLink(u.page, u.bbox, u.sourceLabel) : u.sourceLabel) },
                    { key: "value", header: "Figure", align: "right", nowrap: true, render: (u: any) => money(u.value, unitCcy), value: (u: any) => u.value ?? 0 },
                    { key: "reason", header: "Why", render: (u: any) => <span className="row gap-6"><Badge>{u.reason}</Badge><span className="muted small">{u.detail}</span></span> },
                  ]} />
              </details>
            )}

            {(snap?.crossChecks || []).length > 0 && (
              <p className="muted small">
                Printed derived lines (compared with the engine after adoption, never adopted):{" "}
                {(snap.crossChecks || []).map((c: any) => `${c.sourceLabel} ${money(c.value, unitCcy)}`).join(" · ")}
              </p>
            )}
          </div>

          {source && (
            <Panel title={`Source · page ${source.page}${source.label ? ` · ${source.label}` : ""}`}
              right={<Button kind="ghost" size="sm" onClick={() => setSource(null)}>Close</Button>}>
              {source.error ? <Notice kind="warn">{source.error}</Notice> : (
                // ui-contract: allow inline-style — positioning context for the data-driven bbox overlay
                <div style={{ position: "relative" }}>
                  {source.url && <img className="w-100" src={source.url} alt={`Source page ${source.page}`} />}
                  {source.bbox && (
                    // ui-contract: allow inline-style — data-driven geometry (the figure's position on the page)
                    <div className="bbox-overlay" aria-hidden="true" style={{
                      left: `${source.bbox.x0 * 100}%`, top: `${source.bbox.y0 * 100}%`,
                      width: `${(source.bbox.x1 - source.bbox.x0) * 100}%`, height: `${(source.bbox.y1 - source.bbox.y0) * 100}%`,
                    }} />
                  )}
                </div>
              )}
            </Panel>
          )}
        </div>
        </Fold>
      )}

      {run && run.status === "READY" && (
        <div className="row mt-12">
          <HumanBadge label="SoD · ADOPTER ≠ CONFIRMER" />
          <Button busy={busy} onClick={adopt}>Adopt as one batch of {batchSize} figures</Button>
          <Button kind="danger" busy={busy} onClick={reject}>Reject run</Button>
        </div>
      )}

      {adoptResult && (
        <div className="mt-12">
          <Notice kind="ok" title={`Spread version ${adoptResult.run.spreadVersionNo} drafted from batch #${adoptResult.run.id}`}>
            It is a DRAFT: a different person confirms it on the grid (the adopter is refused).
          </Notice>
          {(adoptResult.crossChecks || []).length > 0 && (
            <DataTable minimal id={`finextract-${adoptResult.run.id}-crosschecks`} rows={adoptResult.crossChecks} rowKey={(c: any) => String(c.line)}
              columns={[
                { key: "line", header: "Engine line" },
                { key: "printed", header: "Printed", align: "right", nowrap: true, render: (c: any) => money(c.printed, unitCcy), value: (c: any) => c.printed ?? 0 },
                { key: "engine", header: "Engine", align: "right", nowrap: true, render: (c: any) => money(c.engine, unitCcy), value: (c: any) => c.engine ?? 0 },
                { key: "agree", header: "Check", render: (c: any) => <StatusChip status={c.agree ? "AGREES" : "DIFFERS"} /> },
              ]} />
          )}
          {(adoptResult.warnings || []).map((w: string, i: number) => <Notice key={i} kind="warn">{w}</Notice>)}
        </div>
      )}
    </Card>
  );
}
