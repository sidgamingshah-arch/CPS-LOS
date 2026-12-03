/**
 * LLM Token Usage — read-only telemetry answering "how many tokens did each capability take for
 * every task". Usage is captured at the single governed LLM chokepoint that fronts every capability
 * call, so every capability's tokens land in one place. A capability row with zero tokens means it
 * ran DETERMINISTICALLY — no provider was configured, so nothing was sent to a model.
 */
import { fmt, llm, type LlmUsageRow, type LlmUsageSummary } from "../api";
import {
  AsyncState, Badge, Card, type Col, DataTable, DegradedNotice, Fold, NavLink, PageHeader, ProvenanceBadge, Stat,
  StatGrid, StatusChip, SubjectLink, type Tone, humanizeKey, useAsync,
} from "../ui";
import { CAPABILITY_CONTROLS } from "../screens";

// Recent-call feed is merged (best-effort, newest first) from every AI service — the same set the
// summary aggregates, so a token spent by any capability (e.g. screening-rationale, ews-narrative)
// also appears here, not just in the totals.
const RECENT_SERVICES = ["decision", "risk", "origination", "counterparty", "copilot", "portfolio"];
/** Recent calls are capped per read so the table stays responsive; the totals above are complete. */
const RECENT_CAP = 500;

/** The AI Governance toggles (AiCapability.java keys). A chokepoint tag that IS one links to it. */
const GOVERNED = new Set<string>(Object.values(CAPABILITY_CONTROLS));

const n = (v: number | null | undefined) => (v == null ? "0" : v.toLocaleString("en-US"));

/** The ledger outcome's tone: a withheld answer or an egress refusal is a safety event; an abstention is a safe
 *  outcome (info), never a failure. */
const OUTCOME_TONE: Record<string, Tone> = {
  ANSWERED: "ok", ABSTAINED: "info", QUARANTINED: "bad", EGRESS_REFUSED: "bad", FAILED: "warn", NOT_CONFIGURED: "neutral",
};

/** One provenance chip per row: tokens spent → a model was called; none → no model was called. */
function CallChip({ tokens }: { tokens: number | null | undefined }) {
  return <ProvenanceBadge modelDrafted={(tokens ?? 0) > 0} aiLabel="MODEL CALLED" engineLabel="NO MODEL CALLED" />;
}

function CapabilityCell({ capability }: { capability: string }) {
  if (!GOVERNED.has(capability)) return <span className="mono">{capability}</span>;
  return (
    <NavLink to="governance" opts={{ focus: `capability:${capability}` }} title="This capability's AI Governance toggle">
      <span className="mono">{capability}</span>
    </NavLink>
  );
}

/** A recent call plus its position in the merged read: the chokepoint rows carry no id, and two
 *  calls can share service, instant, capability and subject, so the position keeps the key unique. */
type RecentRow = LlmUsageRow & { seq: number };
type RecentRead = { rows: RecentRow[]; failed: string[] };

export default function LlmUsage() {
  const summary = useAsync<LlmUsageSummary>(() => llm.usageSummary(), []);
  const recent = useAsync<RecentRead>(async () => {
    const results = await Promise.allSettled(RECENT_SERVICES.map((s) => llm.usageRecent(s)));
    const rows: LlmUsageRow[] = [];
    const failed: string[] = [];
    results.forEach((r, i) => {
      if (r.status === "fulfilled") rows.push(...(r.value || []));
      else failed.push(RECENT_SERVICES[i]);
    });
    if (failed.length === RECENT_SERVICES.length) throw (results[0] as PromiseRejectedResult).reason;
    rows.sort((a, b) => String(b.occurredAt).localeCompare(String(a.occurredAt)));
    return { rows: rows.map((r, seq) => ({ ...r, seq })), failed };
  }, []);

  const capCols: Col<LlmUsageSummary["byCapability"][number]>[] = [
    { key: "capability", header: "Capability", render: (c) => <CapabilityCell capability={c.capability} />, value: (c) => c.capability },
    { key: "mode", header: "Mode", nowrap: true, render: (c) => <CallChip tokens={c.totalTokens} />, value: (c) => (c.totalTokens > 0 ? "MODEL CALLED" : "NO MODEL CALLED") },
    { key: "calls", header: "Calls", align: "right", render: (c) => n(c.calls), value: (c) => c.calls ?? 0 },
    { key: "promptTokens", header: "Prompt", align: "right", render: (c) => n(c.promptTokens), value: (c) => c.promptTokens ?? 0 },
    { key: "completionTokens", header: "Completion", align: "right", render: (c) => n(c.completionTokens), value: (c) => c.completionTokens ?? 0 },
    { key: "totalTokens", header: "Total tokens", align: "right", render: (c) => n(c.totalTokens), value: (c) => c.totalTokens ?? 0 },
    { key: "abstainedCalls", header: "Abstained", align: "right", render: (c) => n(c.abstainedCalls), value: (c) => c.abstainedCalls ?? 0 },
    { key: "quarantinedCalls", header: "Withheld", align: "right", render: (c) => n(c.quarantinedCalls), value: (c) => c.quarantinedCalls ?? 0 },
    { key: "egressRefusedCalls", header: "Egress refused", align: "right", render: (c) => n(c.egressRefusedCalls), value: (c) => c.egressRefusedCalls ?? 0 },
  ];

  const recentCols: Col<RecentRow>[] = [
    { key: "occurredAt", header: "Time", nowrap: true, render: (r) => fmt.dateTime(r.occurredAt), value: (r) => r.occurredAt ?? "" },
    { key: "capability", header: "Capability", render: (r) => <CapabilityCell capability={r.capability} />, value: (r) => r.capability ?? "" },
    {
      key: "subjectRef", header: "Subject (task ref)",
      // The chokepoint records a bare task reference with no subject type; a deal reference is
      // the one shape it can be routed by, so only that links (to the deal's workspace).
      render: (r) => (r.subjectRef
        ? (/^HLX-\d{4}-[A-Z0-9]+$/.test(r.subjectRef) ? <SubjectLink type="Application" id={r.subjectRef} /> : <span className="ref">{r.subjectRef}</span>)
        : <span className="muted">—</span>),
      value: (r) => r.subjectRef ?? "",
    },
    { key: "mode", header: "Mode", nowrap: true, render: (r) => <CallChip tokens={r.totalTokens} />, value: (r) => (r.totalTokens > 0 ? "MODEL CALLED" : "NO MODEL CALLED") },
    { key: "model", header: "Model", render: (r) => <span className="mono">{r.model || "—"}</span>, value: (r) => r.model ?? "" },
    { key: "promptTokens", header: "Prompt", align: "right", render: (r) => n(r.promptTokens), value: (r) => r.promptTokens ?? 0 },
    { key: "completionTokens", header: "Completion", align: "right", render: (r) => n(r.completionTokens), value: (r) => r.completionTokens ?? 0 },
    { key: "totalTokens", header: "Total", align: "right", render: (r) => n(r.totalTokens), value: (r) => r.totalTokens ?? 0 },
    { key: "latencyMs", header: "Latency", align: "right", render: (r) => (r.latencyMs != null ? `${n(r.latencyMs)} ms` : "—"), value: (r) => r.latencyMs ?? 0 },
    { key: "provider", header: "Provider", render: (r) => (r.configured ? (r.provider || "—") : "none"), value: (r) => (r.configured ? r.provider ?? "" : "none") },
    // Theme C: what the boundary made of the call. A row written before the column existed states none.
    { key: "outcome", header: "Outcome", nowrap: true, value: (r) => r.outcome ?? "",
      render: (r) => (r.outcome ? <StatusChip status={r.outcome} label={humanizeKey(r.outcome).toUpperCase()}
        tone={OUTCOME_TONE[r.outcome] ?? "neutral"} title={r.safetyFlags ? `Safety flags: ${r.safetyFlags.split(",").join(", ")}` : undefined} />
        : <span className="muted">Not stated</span>) },
  ];

  return (
    <div className="stack">
      <PageHeader lanes={[]} status={<Badge kind="info">TELEMETRY · READ-ONLY</Badge>} />

      <AsyncState q={summary} what="LLM usage">
        {(s) => (
          <StatGrid>
            <Stat label="Total calls" value={n(s.calls)} />
            <Stat label="Total tokens" value={n(s.totalTokens)} />
            <Stat label="Prompt tokens" value={n(s.promptTokens)} delta={`${n(s.completionTokens)} completion`} />
            <Stat label="Model-provider calls" value={n(s.configuredCalls)}
              delta={`${n((s.calls ?? 0) - (s.configuredCalls ?? 0))} with no model`} />
            {/* Theme C: safe outcomes counted APART from answers — an abstention is never a figure. */}
            <Stat label="Model abstentions" value={n(s.abstainedCalls)}
              delta="stated instead of a value or a guess" />
            <Stat label="Answers withheld" value={n(s.quarantinedCalls)}
              delta={`${n(s.injectionFlaggedCalls)} call(s) with instruction-like case data`} />
            <Stat label="Egress refused" value={n(s.egressRefusedCalls)}
              delta="host not on the allow-list; nothing sent" />
          </StatGrid>
        )}
      </AsyncState>
      <div className="muted small">
        The model provider is set on <NavLink to="llmconfig">LLM Configuration</NavLink>; each capability is
        switched on or off on <NavLink to="governance">AI Governance</NavLink>.
      </div>

      <Card title="Tokens by capability"
        sub="Every capability that has called the chokepoint, sorted by total tokens. A zero-token capability ran deterministically — no model provider was configured, so nothing was sent.">
        <AsyncState q={summary} what="usage by capability">
          {(s) => (
            <DataTable id="llm-usage-by-capability" columns={capCols}
              rows={[...(s.byCapability ?? [])]}
              rowKey={(c) => c.capability}
              initialSort={{ key: "totalTokens", dir: "desc" }}
              empty={<div className="muted">No capability has called the chokepoint yet.</div>} />
          )}
        </AsyncState>
      </Card>

      {/* Open on its own when the read is degraded or failed, so that notice is never behind the fold. */}
      <Fold label="Show recent calls" count={recent.data ? Math.min(recent.data.rows.length, RECENT_CAP) : null}
        defaultOpen={!!recent.error || (recent.data?.failed.length ?? 0) > 0}>
        <Card title="Recent calls"
          sub={`Most recent calls across ${RECENT_SERVICES.join(" · ")}, newest first — at most ${RECENT_CAP} shown. Each row is one capability call through the chokepoint.`}>
          <AsyncState q={recent} what="recent LLM calls">
            {(d) => (
              <>
                {d.failed.length > 0 && (
                  <DegradedNotice source={`Usage on ${d.failed.join(", ")}`}>those services' calls are not shown</DegradedNotice>
                )}
                {d.rows.length > RECENT_CAP && (
                  <div className="muted small">Showing the newest {RECENT_CAP} of {n(d.rows.length)} calls read.</div>
                )}
                <DataTable id="llm-usage-recent" columns={recentCols}
                  rows={d.rows.slice(0, RECENT_CAP)}
                  rowKey={(r) => `${r.service}-${r.occurredAt}-${r.seq}`}
                  initialPageSize={25}
                  empty={<div className="muted">No call has been sent through the chokepoint yet.</div>} />
              </>
            )}
          </AsyncState>
        </Card>
      </Fold>
    </div>
  );
}
