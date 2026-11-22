/**
 * PeerBenchmark — a cross-cutting, reusable peer-cohort view surfaced on Risk Lab,
 * Pricing Lab and Credit Proposal. It renders the DETERMINISTIC statistical picture of
 * where a subject deal sits within a cohort of comparable BOOKED exposures: cohort basis
 * + size, the grade mix, and per-metric P25–median–P75 ranges with the subject's value +
 * percentile position.
 *
 * Governance: this is statistics over the real book — advisory context, NOT a figure of
 * record. It carries the ONE peer chip (DETERMINISTIC "PEER VIEW · DETERMINISTIC · ADVISORY");
 * host pages must not add their own. It never mutates anything.
 *
 * Usage: pass a ready `view`, or a `load` thunk (the component fetches + shows loading /
 * error / empty states itself). When using `load`, re-key the element (`key={ref}`) so a
 * changed subject refetches. `only` narrows the metrics shown (e.g. RAROC + rate on Pricing).
 *
 * Currency: the EAD metric is the one money metric. portfolio-service takes its percentiles in ONE
 * currency (`eadCurrency`: the subject's own, else the book reporting currency, each peer converted at
 * governed FX — `eadBasis`), so it is formatted in that currency — never the implicit INR default. With no
 * subject currency the subject is NOT positioned on EAD (null percentile) and `warnings` says why; that
 * reads "not positioned", never a blank. A legacy view names no currency: no symbol, and it says so.
 */
import { Badge, DegradedNotice, DeterministicBadge, EmptyState, GradeBadge, LoadingState, StatusChip, useAsync } from "./ui";
import { fmt, type PeerBenchmarkView, type PeerGradeShare, type PeerMetricStat } from "./api";
import { BookBasisLine, BookWarnings, peerTruth, truthCcy } from "./pages/BookShared";

// Fractions render as %; ead is an amount (money) in the view's eadCurrency. Mirrors the backend metric semantics.
const PCT_METRICS = new Set(["pd", "lgd", "rwaDensity", "raroc", "rate"]);
function fmtMetric(key: string, v: number | null | undefined, eadCcy: string): string {
  if (v == null || Number.isNaN(v)) return "—";
  return PCT_METRICS.has(key) ? fmt.pct(v, 2) : fmt.money(v, eadCcy);
}

// Local grade → tone so the grade-mix strip colours the same way GradeBadge does, without
// depending on ui.tsx internals.
const GRADE_TONE: Record<string, string> = {
  AAA: "ok", AA: "ok", A: "ok", BBB: "ok", BB: "warn", B: "warn",
  CCC: "bad", CC: "bad", C: "bad", D: "bad",
};

function GradeMix({ mix }: { mix: PeerGradeShare[] }) {
  if (!mix || mix.length === 0) return null;
  return (
    <div className="peer-grademix">
      <div className="peer-grademix-bar">
        {mix.map((g) => (
          <div
            key={g.grade}
            className={`peer-grademix-seg ${GRADE_TONE[g.grade] || ""}`}
            style={{ width: `${g.pct}%` }}
            title={`${g.grade}: ${g.count} (${g.pct.toFixed(0)}%)`}
          />
        ))}
      </div>
      <div className="peer-grademix-legend">
        {mix.map((g) => (
          <span key={g.grade} className="peer-grademix-key">
            <GradeBadge grade={g.grade} />
            <span className="muted">{g.count} · {g.pct.toFixed(0)}%</span>
          </span>
        ))}
      </div>
    </div>
  );
}

function MetricRow({ m, eadCcy, eadWarnings }: { m: PeerMetricStat; eadCcy: string; eadWarnings: string[] }) {
  const hasSubject = m.subjectValue != null && Number.isFinite(m.subjectValue);
  const subjVal = hasSubject ? (m.subjectValue as number) : null;

  // Domain spans the IQR and (if present) the subject, with padding so markers aren't flush
  // to the edge. Degenerate (all equal) ranges get a synthetic half-width span.
  const lo = Math.min(m.p25, subjVal ?? m.p25);
  const hi = Math.max(m.p75, subjVal ?? m.p75);
  let dLo = lo, dHi = hi;
  const span = hi - lo;
  if (span > 0) { const pad = span * 0.15; dLo = lo - pad; dHi = hi + pad; }
  else { const base = Math.abs(hi) || 1; dLo = hi - base * 0.5; dHi = hi + base * 0.5; }
  const denom = dHi - dLo || 1;
  const pos = (v: number) => Math.max(0, Math.min(100, ((v - dLo) / denom) * 100));

  const bandLeft = pos(m.p25);
  const bandWidth = Math.max(0, pos(m.p75) - bandLeft);
  const medianPos = pos(m.p50);
  const subjPos = subjVal != null ? pos(subjVal) : null;
  const pctLabel = m.subjectPercentile != null ? `P${Math.round(m.subjectPercentile)}` : null;
  // The subject has a value but the service did not position it (EAD with no subject currency).
  const unpositioned = subjVal != null && m.subjectPercentile == null;
  const unpositionedWhy = m.metric === "ead" && eadWarnings.length
    ? eadWarnings.join(" ")
    : "The service returned no percentile for the subject on this metric.";
  const f = (v: number | null | undefined) => fmtMetric(m.metric, v, eadCcy);

  const ariaLabel =
    `${m.label}: cohort P25 ${f(m.p25)}, median ${f(m.p50)}, ` +
    `P75 ${f(m.p75)}` +
    (subjVal != null ? `; subject ${f(subjVal)}${pctLabel ? ` (${pctLabel})` : unpositioned ? " (not positioned)" : ""}` : "");

  return (
    <div className="peer-metric">
      <div className="peer-metric-head">
        <span className="peer-metric-label">{m.label}</span>
        <span className="peer-metric-sub">
          {subjVal != null ? (
            <>
              <b>{f(subjVal)}</b>
              {pctLabel && <span className="peer-pct" title="Subject's percentile within the cohort">{pctLabel}</span>}
              {unpositioned && <StatusChip tone="warn" label="NOT POSITIONED" title={unpositionedWhy} />}
            </>
          ) : (
            <span className="muted">no subject value</span>
          )}
        </span>
      </div>
      <div className="peer-track" role="img" aria-label={ariaLabel}>
        <div className="peer-band" style={{ left: `${bandLeft}%`, width: `${bandWidth}%` }} />
        <div className="peer-median" style={{ left: `${medianPos}%` }} />
        {subjPos != null && !unpositioned && <div className="peer-marker" style={{ left: `${subjPos}%` }} />}
      </div>
      <div className="peer-scale">
        <span>P25 {f(m.p25)}</span>
        <span>Median {f(m.p50)}</span>
        <span>P75 {f(m.p75)}</span>
      </div>
      {unpositioned && <div className="small muted">Not positioned — {unpositionedWhy}</div>}
    </div>
  );
}

export function PeerBenchmark({ view, load, only }: {
  view?: PeerBenchmarkView | null;
  load?: () => Promise<PeerBenchmarkView>;
  only?: string[];
}) {
  // When `load` is given we own the fetch + its loading/error states; otherwise render `view`.
  // Re-key the element from the parent (key={ref}) to refetch when the subject changes.
  const asyncView = useAsync<PeerBenchmarkView | null>(
    () => (load ? load() : Promise.resolve(view ?? null)),
    [],
  );
  const v = load ? asyncView.data : (view ?? null);

  if (load && asyncView.loading) return <LoadingState label="Loading peer cohort" rows={2} />;
  if (load && asyncView.error) {
    return <DegradedNotice source="Peer benchmark" error={asyncView.error}>the peer view is not shown</DegradedNotice>;
  }
  if (!v) {
    return (
      <EmptyState
        glyph="◴"
        title="No peer benchmark"
        sub="Select a deal with a known segment to benchmark it against the booked book."
      />
    );
  }

  const metrics = only ? v.metrics.filter((m) => only.includes(m.metric)) : v.metrics;
  const et = peerTruth(v);
  const eadCcy = truthCcy(et);
  const showsEad = metrics.some((m) => m.metric === "ead");
  const basisLabel =
    v.basis === "SEGMENT+SECTOR" ? "segment + sector"
    : v.basis === "SEGMENT" ? "segment"
    : v.basis === "ALL_BOOKED" ? "all booked"
    : v.basis;

  return (
    <div className="peer">
      <div className="peer-head">
        <div className="peer-head-meta">
          <span className="peer-basis">Cohort basis · <b>{basisLabel}</b></span>
          <span className="peer-size">{v.cohortSize} peer{v.cohortSize === 1 ? "" : "s"}</span>
          {v.segment && <Badge kind="info">{v.segment}</Badge>}
          {v.sector && <Badge>{v.sector}</Badge>}
        </div>
        <DeterministicBadge label="PEER VIEW · DETERMINISTIC · ADVISORY" />
      </div>

      {v.note && <div className="peer-note prov">{v.note}</div>}

      {v.cohortSize === 0 ? (
        <EmptyState
          glyph="◴"
          title="No comparable booked exposures yet"
          sub="No booked peers match this cohort. As the book grows, the benchmark populates automatically — deterministic statistics over the real book, never a figure of record."
        />
      ) : (
        <>
          <GradeMix mix={v.gradeMix} />
          <div className="peer-metrics">
            {metrics.map((m) => <MetricRow key={m.metric} m={m} eadCcy={eadCcy} eadWarnings={et.warnings} />)}
          </div>
          {showsEad && (
            <>
              <div className="mt-8"><BookBasisLine t={et} what="EAD percentiles" /></div>
              <BookWarnings t={et} title="EAD benchmark · currency notes from portfolio-service" />
            </>
          )}
        </>
      )}
    </div>
  );
}
