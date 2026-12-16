/**
 * LLM Usage · AI telemetry (Theme C4) — read-only. For a chosen period, per capability and service: calls and what
 * the one model boundary made of them (answered / abstained / withheld / egress refused / failed), latency p50 / p95
 * over model calls, tokens in / out, cost priced from the governed LLM_PRICE master (one currency with a basis, "Not
 * stated" when no price is governed — never 0), the confidence a capability reports, and the HUMAN outcome of AI
 * output read from the gates' own audit events (edit rate, rejection rate). The hallucination proxy is the answers the
 * answer screen withheld plus AI CAM's untraceable figures. Every figure is a ledger row or a gate event; a rate with
 * no denominator reads "Not stated". Click a row to see its calls.
 */
import { useMemo, useState } from "react";
import {
  fmt, llm, type AiCost, type AiTelemetry, type AiTelemetryRow, type LlmUsageRow, type LlmUsageSummary,
} from "../api";
import {
  AsyncState, Badge, Card, type Col, DataTable, DegradedNotice, Field, Fold, KeyValue, NavLink, PageHeader,
  ProvenanceBadge, Select, Sparkline, Stat, StatGrid, StatusChip, SubjectLink, type Tone, humanizeKey, useAsync,
} from "../ui";
import { CAPABILITY_CONTROLS } from "../screens";

/** The AI Governance toggles (AiCapability.java keys). A chokepoint tag that IS one links to it. */
const GOVERNED = new Set<string>(Object.values(CAPABILITY_CONTROLS));

const n = (v: number | null | undefined) => (v == null ? "0" : v.toLocaleString("en-US"));
const ms = (v: number | null | undefined) => (v == null ? "Not stated" : `${v.toLocaleString("en-US")} ms`);
const rate = (v: number | null | undefined) => (v == null ? "Not stated" : fmt.pct(v, 1));

/** The ledger outcome's tone: a withheld answer or an egress refusal is a safety event; an abstention is a safe
 *  outcome (info), never a failure. */
const OUTCOME_TONE: Record<string, Tone> = {
  ANSWERED: "ok", ABSTAINED: "info", QUARANTINED: "bad", EGRESS_REFUSED: "bad", FAILED: "warn", NOT_CONFIGURED: "neutral",
};

const PERIODS = [
  { code: "24h", label: "Last 24 hours", hours: 24, bucket: "HOUR" },
  { code: "7d", label: "Last 7 days", hours: 24 * 7, bucket: "DAY" },
  { code: "30d", label: "Last 30 days", hours: 24 * 30, bucket: "DAY" },
  { code: "90d", label: "Last 90 days", hours: 24 * 90, bucket: "WEEK" },
];
const METRICS: { code: keyof AiTelemetryRow["trend"]; label: string; unit?: string }[] = [
  { code: "calls", label: "Calls" },
  { code: "modelCalls", label: "Model calls" },
  { code: "tokens", label: "Tokens" },
  { code: "p50Ms", label: "Latency p50", unit: "ms" },
  { code: "withheld", label: "Withheld answers" },
  { code: "abstained", label: "Abstentions" },
  { code: "failed", label: "Failed calls" },
];

function CapabilityCell({ capability }: { capability: string }) {
  if (!GOVERNED.has(capability)) return <span className="mono">{capability}</span>;
  return (
    <NavLink to="governance" opts={{ focus: `capability:${capability}` }} title="This capability's AI Governance toggle">
      <span className="mono">{capability}</span>
    </NavLink>
  );
}

/** Cost in ONE currency with its basis — "Not stated" when any model call has no governed price, never 0. */
function CostText({ c }: { c: AiCost | undefined }) {
  if (!c) return <span className="muted">Not stated</span>;
  if (c.basis === "SINGLE_CURRENCY" && c.amount != null && c.currency) {
    return (
      <span className="mono" title={`Priced from LLM_PRICE: ${n(c.pricedModelCalls)} model call(s)`}>
        {c.currency} {c.amount.toLocaleString("en-US", { maximumFractionDigits: 4 })}
      </span>
    );
  }
  if (c.basis === "NO_MODEL_CALL") return <span className="muted" title={c.note ?? undefined}>No model call</span>;
  const why = c.basis === "FX_UNAVAILABLE"
    ? c.note
    : [c.note, ...c.unpriced.map((u) => u.reason)].filter(Boolean).join(" · ");
  return <span className="muted" title={why ?? undefined}>Not stated</span>;
}

function costString(c: AiCost | undefined) {
  if (!c) return "Not stated";
  if (c.basis === "SINGLE_CURRENCY" && c.amount != null) return `${c.currency} ${c.amount}`;
  return c.basis === "NO_MODEL_CALL" ? "No model call" : "Not stated";
}

const rowKey = (r: AiTelemetryRow) => `${r.serviceKey}:${r.capability}`;

type Window = { from: string; to: string; bucket: string };

function windowOf(code: string): Window {
  const p = PERIODS.find((x) => x.code === code) ?? PERIODS[2];
  const to = new Date();
  const from = new Date(to.getTime() - p.hours * 3600_000);
  return { from: from.toISOString(), to: to.toISOString(), bucket: p.bucket };
}

export default function LlmUsage() {
  const [periodCode, setPeriodCode] = useState("30d");
  const [metric, setMetric] = useState<string>("calls");
  const [selected, setSelected] = useState<string | null>(null);
  const win = useMemo(() => windowOf(periodCode), [periodCode]);
  const tel = useAsync<AiTelemetry>(() => llm.telemetry(win.from, win.to, win.bucket), [win.from, win.to, win.bucket]);
  const summary = useAsync<LlmUsageSummary>(() => llm.usageSummary(), []);
  const sel = tel.data?.rows.find((r) => rowKey(r) === selected) ?? null;
  const calls = useAsync<LlmUsageRow[] | null>(
    () => (sel ? llm.usageCalls(sel.gatewayPrefix, sel.capability, win.from, win.to) : Promise.resolve(null)),
    [sel?.gatewayPrefix, sel?.capability, win.from, win.to]);
  const m = METRICS.find((x) => x.code === metric) ?? METRICS[0];

  const capCols: Col<AiTelemetryRow>[] = [
    { key: "capability", header: "Capability", render: (r) => <CapabilityCell capability={r.capability} />, value: (r) => r.capability },
    { key: "service", header: "Service", nowrap: true, value: (r) => r.serviceKey, render: (r) => r.serviceKey },
    { key: "calls", header: "Calls", align: "right", render: (r) => n(r.calls), value: (r) => r.calls },
    { key: "modelCalls", header: "Model calls", align: "right", render: (r) => n(r.modelCalls), value: (r) => r.modelCalls },
    { key: "answered", header: "Answered", align: "right", render: (r) => n(r.outcomes.ANSWERED), value: (r) => r.outcomes.ANSWERED ?? 0 },
    { key: "abstained", header: "Abstained", align: "right", value: (r) => r.outcomes.ABSTAINED ?? 0,
      render: (r) => <span title={`${n(r.noCallAbstentions)} decided with no model call`}>{n(r.outcomes.ABSTAINED)}</span> },
    { key: "withheld", header: "Withheld", align: "right", render: (r) => n(r.outcomes.QUARANTINED), value: (r) => r.outcomes.QUARANTINED ?? 0 },
    { key: "egress", header: "Egress refused", align: "right", render: (r) => n(r.outcomes.EGRESS_REFUSED), value: (r) => r.outcomes.EGRESS_REFUSED ?? 0 },
    { key: "failed", header: "Failed", align: "right", render: (r) => n(r.outcomes.FAILED), value: (r) => r.outcomes.FAILED ?? 0 },
    { key: "p50", header: "Latency p50", align: "right", nowrap: true, render: (r) => ms(r.latency.p50Ms), value: (r) => r.latency.p50Ms ?? -1 },
    { key: "p95", header: "Latency p95", align: "right", nowrap: true, render: (r) => ms(r.latency.p95Ms), value: (r) => r.latency.p95Ms ?? -1 },
    { key: "tokensIn", header: "Tokens in", align: "right", render: (r) => n(r.tokens.prompt), value: (r) => r.tokens.prompt },
    { key: "tokensOut", header: "Tokens out", align: "right", render: (r) => n(r.tokens.completion), value: (r) => r.tokens.completion },
    { key: "cost", header: "Cost", align: "right", nowrap: true, render: (r) => <CostText c={r.cost} />, value: (r) => costString(r.cost) },
    { key: "confidence", header: "Confidence (median)", align: "right", value: (r) => r.confidence.median ?? -1,
      render: (r) => (r.confidence.n > 0 && r.confidence.median != null
        ? <span title={`${n(r.confidence.n)} call(s) reported a confidence`}>{fmt.pct(r.confidence.median, 0)}</span>
        : <span className="muted">Not stated</span>) },
    { key: "editRate", header: "Edit rate", align: "right", value: (r) => r.humanGate?.editRate ?? -1,
      render: (r) => <span title={r.humanGate?.editRateBasis}>{rate(r.humanGate?.editRate)}</span> },
    { key: "rejectionRate", header: "Rejection rate", align: "right", value: (r) => r.humanGate?.rejectionRate ?? -1,
      render: (r) => <span title={r.humanGate?.rejectionRateBasis}>{rate(r.humanGate?.rejectionRate)}</span> },
    { key: "withheldRate", header: "Withheld rate", align: "right", value: (r) => r.withheldRate ?? -1,
      render: (r) => <span title="Answers the answer screen withheld / calls a model answered">{rate(r.withheldRate)}</span> },
    { key: "trend", header: `Trend · ${m.label}`, sortable: false, filterable: false, csv: false,
      render: (r) => <Sparkline values={r.trend[m.code] ?? []} label={`${r.capability} ${m.label.toLowerCase()}`}
        format={(v) => (m.unit ? `${v.toLocaleString("en-US")} ${m.unit}` : v.toLocaleString("en-US"))} /> },
  ];

  const gateCols: Col<AiTelemetryRow>[] = [
    { key: "capability", header: "Capability", render: (r) => <CapabilityCell capability={r.capability} />, value: (r) => r.capability },
    { key: "gate", header: "Gate", value: (r) => r.humanGate?.gate ?? "", render: (r) => r.humanGate?.gate ?? "" },
    { key: "decided", header: "Model-drafted decided", align: "right", value: (r) => r.humanGate?.modelDrafted.decided ?? 0,
      render: (r) => n(r.humanGate?.modelDrafted.decided) },
    { key: "confirmed", header: "Confirmed", align: "right", value: (r) => r.humanGate?.modelDrafted.confirmed ?? 0,
      render: (r) => n(r.humanGate?.modelDrafted.confirmed) },
    { key: "edited", header: "Edited before confirming", align: "right", value: (r) => r.humanGate?.modelDrafted.editedBeforeConfirm ?? -1,
      render: (r) => (r.humanGate?.editGate ? n(r.humanGate.modelDrafted.editedBeforeConfirm) : <span className="muted">No edit step</span>) },
    { key: "rejected", header: "Rejected", align: "right", value: (r) => r.humanGate?.modelDrafted.rejected ?? 0,
      render: (r) => n(r.humanGate?.modelDrafted.rejected) },
    { key: "editRate", header: "Edit rate", align: "right", value: (r) => r.humanGate?.editRate ?? -1, render: (r) => rate(r.humanGate?.editRate) },
    { key: "rejectionRate", header: "Rejection rate", align: "right", value: (r) => r.humanGate?.rejectionRate ?? -1,
      render: (r) => rate(r.humanGate?.rejectionRate) },
    { key: "deterministic", header: "Deterministic drafts decided", align: "right", value: (r) => r.humanGate?.deterministic.decided ?? 0,
      render: (r) => n(r.humanGate?.deterministic.decided) },
    { key: "unstated", header: "Provenance not stated", align: "right", value: (r) => r.humanGate?.provenanceNotStated ?? 0,
      render: (r) => n(r.humanGate?.provenanceNotStated) },
  ];

  const callCols: Col<LlmUsageRow & { seq: number }>[] = [
    { key: "occurredAt", header: "Time", nowrap: true, render: (r) => fmt.dateTime(r.occurredAt), value: (r) => r.occurredAt ?? "" },
    {
      key: "subjectRef", header: "Subject (task ref)",
      render: (r) => (r.subjectRef
        ? (/^HLX-\d{4}-[A-Z0-9]+$/.test(r.subjectRef) ? <SubjectLink type="Application" id={r.subjectRef} /> : <span className="ref">{r.subjectRef}</span>)
        : <span className="muted">—</span>),
      value: (r) => r.subjectRef ?? "",
    },
    { key: "mode", header: "Mode", nowrap: true, value: (r) => (r.modelCall === false ? "NO MODEL CALLED" : r.modelCall ? "MODEL CALLED" : "NOT STATED"),
      render: (r) => (r.modelCall == null
        ? <span className="muted">Not stated</span>
        : <ProvenanceBadge modelDrafted={r.modelCall} aiLabel="MODEL CALLED" engineLabel="NO MODEL CALLED" />) },
    { key: "outcome", header: "Outcome", nowrap: true, value: (r) => r.outcome ?? "",
      render: (r) => (r.outcome
        ? <StatusChip status={r.outcome} label={humanizeKey(r.outcome).toUpperCase()} tone={OUTCOME_TONE[r.outcome] ?? "neutral"}
          title={r.safetyFlags ? `Safety flags: ${r.safetyFlags.split(",").join(", ")}` : undefined} />
        : <span className="muted">Not stated</span>) },
    { key: "abstentionKind", header: "Abstention", value: (r) => r.abstentionKind ?? "",
      render: (r) => (r.abstentionKind ? humanizeKey(r.abstentionKind) : <span className="muted">—</span>) },
    { key: "provider", header: "Provider", render: (r) => r.provider || "—", value: (r) => r.provider ?? "" },
    { key: "modelLabel", header: "Model label", render: (r) => (r.modelLabel ? <span className="mono">{r.modelLabel}</span> : <span className="muted">Not stated</span>),
      value: (r) => r.modelLabel ?? "" },
    { key: "promptTokens", header: "Tokens in", align: "right", render: (r) => n(r.promptTokens), value: (r) => r.promptTokens ?? 0 },
    { key: "completionTokens", header: "Tokens out", align: "right", render: (r) => n(r.completionTokens), value: (r) => r.completionTokens ?? 0 },
    { key: "latencyMs", header: "Latency", align: "right", render: (r) => (r.modelCall === false ? <span className="muted">—</span> : ms(r.latencyMs)),
      value: (r) => r.latencyMs ?? 0 },
    { key: "confidence", header: "Confidence", align: "right", value: (r) => r.confidence ?? -1,
      render: (r) => (r.confidence == null ? <span className="muted">Not stated</span> : fmt.pct(r.confidence, 0)) },
  ];

  return (
    <div className="stack">
      <PageHeader lanes={[]} status={<Badge kind="info">TELEMETRY · READ-ONLY</Badge>} />

      <div className="telemetry-controls">
        <Field label="Period">
          <Select ariaLabel="Period" value={periodCode} onChange={(v) => { setPeriodCode(v); setSelected(null); }}
            options={PERIODS.map((p) => ({ code: p.code, label: p.label }))} autoSingle={false} />
        </Field>
        <Field label="Trend metric">
          <Select ariaLabel="Trend metric" value={metric} onChange={setMetric}
            options={METRICS.map((x) => ({ code: x.code, label: x.label }))} autoSingle={false} />
        </Field>
        <div className="muted small">
          Prices are governed in <NavLink to="masters">Master Data</NavLink> (LLM_PRICE, per provider and model label);
          the model and its label are set on <NavLink to="llmconfig">LLM Configuration</NavLink>; each capability is
          switched on or off on <NavLink to="governance">AI Governance</NavLink>.
        </div>
      </div>

      <AsyncState q={tel} what="AI telemetry">
        {(t) => (
          <>
            {t.sources.filter((s) => s.status !== "OK").map((s) => (
              <DegradedNotice key={s.service} source={`${s.service}-service usage ledger`} error={s.reason}>
                its calls are not counted in this period (not counted as zero)
              </DegradedNotice>
            ))}
            {t.prices.status !== "OK" && (
              <DegradedNotice source="The LLM_PRICE master" error={t.prices.reason}>every cost reads Not stated</DegradedNotice>
            )}
            <StatGrid>
              <Stat label="Calls" value={n(t.totals.calls)} delta={`${n(t.totals.modelCalls)} reached a model`} />
              <Stat label="Tokens in / out" value={`${n(t.totals.tokens.prompt)} / ${n(t.totals.tokens.completion)}`} />
              <Stat label="Cost" value={<CostText c={t.totals.cost} />}
                delta={t.totals.cost.unpricedModelCalls > 0 ? `${n(t.totals.cost.unpricedModelCalls)} model call(s) with no governed price` : undefined} />
              <Stat label="Abstentions" value={n(t.totals.outcomes.ABSTAINED)}
                delta={`${n(t.totals.noCallAbstentions)} decided with no model call — a safe outcome`} />
              <Stat label="Answers withheld" value={n(t.hallucinationProxy.withheld)}
                delta={`withheld rate ${rate(t.hallucinationProxy.withheldRate)} of model answers`} />
              <Stat label="Egress refused" value={n(t.totals.outcomes.EGRESS_REFUSED)} delta="host not on the allow-list; nothing sent" />
              <Stat label="AI CAM untraced figures"
                value={t.hallucinationProxy.aicam.status === "OK" ? n(t.hallucinationProxy.aicam.untraceableFigures) : "Not stated"}
                delta={t.hallucinationProxy.aicam.status === "OK"
                  ? `${n(t.hallucinationProxy.aicam.blocksDrafted)} memo blocks drafted · last ${t.hallucinationProxy.aicam.windowDays} day(s)`
                  : (t.hallucinationProxy.aicam.reason ?? "AI CAM could not be read")} />
            </StatGrid>

            <Card title="By capability and service"
              sub={`${fmt.dateTime(t.from)} to ${fmt.dateTime(t.to)} · trend by ${t.bucket.toLowerCase()}. Latency is over model calls only; cost is tokens × the governed price, "Not stated" when a call has no governed price. Click a row for its calls.`}>
              <DataTable id="ai-telemetry-by-capability" columns={capCols} rows={t.rows} rowKey={rowKey}
                onRowClick={(r) => setSelected(rowKey(r) === selected ? null : rowKey(r))}
                rowClassName={(r) => (rowKey(r) === selected ? "selected" : undefined)}
                initialSort={{ key: "calls", dir: "desc" }}
                empty={<div className="muted">No capability called the chokepoint in this period.</div>} />
            </Card>

            {sel && (
              <Card title={`Calls · ${sel.capability} (${sel.serviceKey})`}
                sub="This capability's ledger rows in the period, newest first (at most 500).">
                {sel.confidence.n > 0 && sel.confidence.buckets && (
                  <div className="conf-hist" aria-label="Confidence distribution">
                    {sel.confidence.buckets.map((b) => (
                      <ConfidenceBucket key={b.from} from={b.from} to={b.to} count={b.count} total={sel.confidence.n} />
                    ))}
                  </div>
                )}
                {sel.confidence.n === 0 && <div className="muted small">{sel.confidence.note}</div>}
                <AsyncState q={calls} what="the capability's calls">
                  {(rows) => (
                    <DataTable id="ai-telemetry-calls" columns={callCols}
                      rows={(rows ?? []).map((r, seq) => ({ ...r, seq }))}
                      rowKey={(r) => `${r.id ?? ""}-${r.occurredAt}-${r.seq}`}
                      initialPageSize={25}
                      empty={<div className="muted">No call in this period.</div>} />
                  )}
                </AsyncState>
              </Card>
            )}

            <Card title="Human outcome of AI output"
              sub="Read from each gate's own audit events. Rates are over model-drafted outputs; a deterministic draft and an output whose gate does not state its provenance are counted apart. A rate with no denominator reads Not stated.">
              <DataTable id="ai-telemetry-human-gates" columns={gateCols} rows={t.rows.filter((r) => r.humanGate)} rowKey={rowKey}
                minimal empty={<div className="muted">No AI output reached a human gate in this period.</div>} />
            </Card>

            <Card title="Hallucination proxy" sub={t.hallucinationProxy.basis}>
              <KeyValue items={[
                ["Answers withheld by the answer screen", n(t.hallucinationProxy.withheld)],
                ["Calls a model answered", n(t.hallucinationProxy.modelAnswers)],
                ["Withheld rate", rate(t.hallucinationProxy.withheldRate)],
                ["AI CAM untraceable figures", t.hallucinationProxy.aicam.status === "OK"
                  ? n(t.hallucinationProxy.aicam.untraceableFigures) : <span className="muted">Not stated — {t.hallucinationProxy.aicam.reason}</span>],
                ["AI CAM untraced figures per drafted block", t.hallucinationProxy.aicam.status === "OK"
                  ? (t.hallucinationProxy.aicam.untraceablePerBlock == null ? "Not stated" : t.hallucinationProxy.aicam.untraceablePerBlock.toLocaleString("en-US"))
                  : "Not stated"],
                ["AI CAM window", t.hallucinationProxy.aicam.windowNote],
              ]} />
            </Card>
          </>
        )}
      </AsyncState>

      <Fold label="All-time ledger totals per capability">
        <AsyncState q={summary} what="LLM usage">
          {(s) => (
            <StatGrid>
              <Stat label="Total calls" value={n(s.calls)} />
              <Stat label="Total tokens" value={n(s.totalTokens)} />
              <Stat label="Model-provider calls" value={n(s.configuredCalls)} delta={`${n((s.calls ?? 0) - (s.configuredCalls ?? 0))} with no model`} />
              <Stat label="Model abstentions" value={n(s.abstainedCalls)} delta="stated instead of a value or a guess" />
              <Stat label="Answers withheld" value={n(s.quarantinedCalls)} delta={`${n(s.injectionFlaggedCalls)} call(s) with instruction-like case data`} />
            </StatGrid>
          )}
        </AsyncState>
      </Fold>
    </div>
  );
}

function ConfidenceBucket({ from, to, count, total }: { from: number; to: number; count: number; total: number }) {
  const pct = total > 0 ? Math.round((count / total) * 100) : 0;
  return (
    <>
      <span className="mono">{fmt.pct(from, 0)}–{fmt.pct(to, 0)}</span>
      <svg className="conf-bar" viewBox="0 0 100 8" preserveAspectRatio="none" role="meter"
        aria-label={`Confidence ${fmt.pct(from, 0)} to ${fmt.pct(to, 0)}: ${pct}% of the calls that reported one`}
        aria-valuenow={pct} aria-valuemin={0} aria-valuemax={100}>
        <rect className="conf-bar-track" x={0} y={0} width={100} height={8} rx={4} />
        <rect className="conf-bar-fill" x={0} y={0} width={pct} height={8} rx={4} />
      </svg>
      <span className="mono">{n(count)}</span>
    </>
  );
}
