/**
 * LLM Token Usage — read-only telemetry answering "how many tokens did each agent take for every
 * task". Usage is captured at the single governed LLM chokepoint that fronts every capability
 * call, so every agent's tokens land in one place. A per-capability row with zero tokens means
 * that agent ran DETERMINISTICALLY — no provider was configured, so nothing was sent to an LLM.
 */
import { fmt, llm, type LlmUsageRow, type LlmUsageSummary } from "../api";
import { AiBadge, Card, DeterministicBadge, EmptyState, Stat, useAsync } from "../ui";

// Recent-call feed is merged (best-effort, newest first) from every AI service — the same set the
// summary aggregates, so a token spent by any capability (e.g. screening-rationale, ews-narrative)
// also appears here, not just in the totals.
const RECENT_SERVICES = ["decision", "risk", "origination", "counterparty", "copilot", "portfolio"];

const n = (v: number | null | undefined) => (v == null ? "0" : v.toLocaleString("en-US"));

export default function LlmUsage() {
  const summary = useAsync<LlmUsageSummary>(() => llm.usageSummary(), []);
  const recent = useAsync<LlmUsageRow[]>(async () => {
    const results = await Promise.allSettled(RECENT_SERVICES.map((s) => llm.usageRecent(s)));
    const rows = results.flatMap((r) => (r.status === "fulfilled" && r.value ? r.value : []));
    return rows.sort((a, b) => String(b.occurredAt).localeCompare(String(a.occurredAt)));
  }, []);

  const s = summary.data;
  const caps = [...(s?.byCapability ?? [])].sort((a, b) => b.totalTokens - a.totalTokens);
  const recentRows = (recent.data ?? []).slice(0, 100);

  return (
    <div className="grid">
      <Card
        title="LLM token usage"
        sub="Tokens taken by each agent for every task. Captured at the single governed LLM chokepoint that every capability call passes through — one meter for the whole platform."
        right={<DeterministicBadge label="TELEMETRY · READ-ONLY" />}
      >
        {summary.loading && <div className="loading">Loading usage…</div>}
        {summary.error && <div className="alert err">{summary.error}</div>}
        {s && (
          <div className="grid cols-4">
            <Stat label="Total calls" value={n(s.calls)} />
            <Stat label="Total tokens" value={n(s.totalTokens)} />
            <Stat label="Prompt tokens" value={n(s.promptTokens)} delta={`${n(s.completionTokens)} completion`} />
            <Stat label="Configured (real-LLM) calls" value={n(s.configuredCalls)}
              delta={`${n((s.calls ?? 0) - (s.configuredCalls ?? 0))} deterministic`} />
          </div>
        )}
      </Card>

      <Card
        title="Tokens by agent (capability)"
        sub="Every governed capability, sorted by total tokens. A zero-token agent ran deterministically — no LLM provider was configured, so nothing was sent."
        right={<AiBadge label="PER-AGENT USAGE" />}
      >
        {s && caps.length === 0 ? (
          <EmptyState
            glyph="◴"
            title="No LLM usage recorded yet"
            sub="Either no capability has run, or the provider is set to none (deterministic) so no tokens were consumed."
          />
        ) : (
          <div className="table-scroll">
            <table>
              <thead>
                <tr>
                  <th>Agent · capability</th>
                  <th>Mode</th>
                  <th className="num">Calls</th>
                  <th className="num">Prompt</th>
                  <th className="num">Completion</th>
                  <th className="num">Total tokens</th>
                </tr>
              </thead>
              <tbody>
                {caps.map((c) => (
                  <tr key={c.capability}>
                    <td className="mono">{c.capability}</td>
                    <td>{c.totalTokens > 0 ? <AiBadge label="LLM" /> : <DeterministicBadge label="DETERMINISTIC" />}</td>
                    <td className="num">{n(c.calls)}</td>
                    <td className="num">{n(c.promptTokens)}</td>
                    <td className="num">{n(c.completionTokens)}</td>
                    <td className="num">{n(c.totalTokens)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>

      <Card
        title="Recent LLM calls"
        sub={`Most recent calls across ${RECENT_SERVICES.join(" · ")} (best-effort, newest first). Each row is one capability call through the chokepoint.`}
      >
        {recent.loading && <div className="loading">Loading recent calls…</div>}
        {recent.error && <div className="alert err">{recent.error}</div>}
        {!recent.loading && !recent.error && recentRows.length === 0 && (
          <EmptyState glyph="◷" title="No recent LLM calls" sub="Nothing has been sent through the chokepoint yet." />
        )}
        {recentRows.length > 0 && (
          <div className="table-scroll">
            <table>
              <thead>
                <tr>
                  <th>Time</th>
                  <th>Agent · capability</th>
                  <th>Subject (task ref)</th>
                  <th>Model</th>
                  <th className="num">Prompt</th>
                  <th className="num">Completion</th>
                  <th className="num">Total</th>
                  <th className="num">Latency</th>
                  <th>Provider</th>
                </tr>
              </thead>
              <tbody>
                {recentRows.map((r, i) => (
                  <tr key={`${r.service}-${r.occurredAt}-${i}`}>
                    <td>{fmt.dateTime(r.occurredAt)}</td>
                    <td className="mono">{r.capability}</td>
                    <td className="mono">{r.subjectRef || "—"}</td>
                    <td className="mono">{r.model || "—"}</td>
                    <td className="num">{n(r.promptTokens)}</td>
                    <td className="num">{n(r.completionTokens)}</td>
                    <td className="num">{n(r.totalTokens)}</td>
                    <td className="num">{r.latencyMs != null ? `${n(r.latencyMs)} ms` : "—"}</td>
                    <td>{r.configured ? (r.provider || "—") : "deterministic"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>
    </div>
  );
}
