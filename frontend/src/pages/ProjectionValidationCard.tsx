/**
 * Projection validation (week U1, lane c): a read-only card on the Projections screen. It shows what a renewed deal's
 * PRIOR deal projected against what this deal's confirmed spread of record now shows, line by line, under the
 * governed PROJECTION_VALIDATION_POLICY. The figures are risk-service's deterministic read, quoted as served: nothing
 * here is computed, nothing is written, and no model is called. A figure the read cannot state reads Not stated, with
 * the reason the read gave.
 */
import { riskProjectionValidation, type ProjectionValidationLine } from "../api";
import { Card, DataTable, DeterministicBadge, ErrorState, KeyValue, LoadingState, Notice, StatusChip, ValueView, useAsync } from "../ui";
import type { Tone } from "../ui";

/* The read's own statuses are not in the shared status vocabulary, so each chip states its tone here:
   inside / evaluated is ok, outside is warn (an observation, not a refusal), the rest neutral. */
const TONE: Record<string, Tone> = {
  EVALUATED: "ok", WITHIN_TOLERANCE: "ok", OUTSIDE_TOLERANCE: "warn",
  NOT_EVALUATED: "neutral", NOT_STATED: "neutral", NOT_COMPARABLE: "neutral",
};

function Figure({ v }: { v: number | null | undefined }) {
  if (v === null || v === undefined) return <span className="muted small">Not stated</span>;
  return <span className="num"><ValueView value={v} compact /></span>;
}

export function ProjectionValidationCard({ dealRef }: { dealRef: string }) {
  const q = useAsync(() => riskProjectionValidation(dealRef), [dealRef]);
  const v = q.data;
  const head = (
    <span className="gov-chips">
      {v && <StatusChip status={v.status} tone={TONE[v.status] ?? "neutral"} />}
      <DeterministicBadge label="DETERMINISTIC · READ-ONLY" />
    </span>
  );
  if (q.loading && !v) {
    return <Card title="Projection validation (renewals)" right={head}><LoadingState label="Reading the projection validation" /></Card>;
  }
  if (q.error) {
    return (
      <Card title="Projection validation (renewals)" right={head}>
        <ErrorState what="the projection validation" error={q.error} status={q.errorStatus} onRetry={q.reload} />
      </Card>
    );
  }
  if (!v) return null;
  const cols = [
    { key: "line", header: "Line" },
    { key: "period", header: "Year" },
    { key: "projected", header: "Projected", align: "right" as const, render: (l: ProjectionValidationLine) => <Figure v={l.projected} /> },
    { key: "actual", header: "Actual", align: "right" as const, render: (l: ProjectionValidationLine) => <Figure v={l.actual} /> },
    { key: "variance", header: "Variance (actual − projected)", align: "right" as const,
      render: (l: ProjectionValidationLine) => <Figure v={l.variance} /> },
    { key: "variancePct", header: "Variance ÷ |projected|", align: "right" as const,
      render: (l: ProjectionValidationLine) => <Figure v={l.variancePct} /> },
    { key: "tolerancePct", header: "Tolerance", align: "right" as const, render: (l: ProjectionValidationLine) => <Figure v={l.tolerancePct} /> },
    { key: "status", header: "Status", render: (l: ProjectionValidationLine) => <StatusChip status={l.status} tone={TONE[l.status] ?? "neutral"} /> },
    { key: "reason", header: "Reason" },
  ];
  const basis = v.basis;
  return (
    <Card title="Projection validation (renewals)"
      sub="The prior deal's confirmed projection against this deal's spread of record, under the governed policy. Projected, Actual and Variance are amounts in the currency shown; Variance ÷ |projected| and Tolerance are fractions of the projected figure (0.10 = ten per cent); nothing is converted between currencies."
      right={head}>
      <Notice kind={v.status === "EVALUATED" ? "ok" : "info"}>{v.reason}</Notice>
      <div className="mt-8">
        <KeyValue items={[
          ["Policy", v.policy
            ? `PROJECTION_VALIDATION_POLICY ${v.policy.recordKey} v${v.policy.version}`
            : <span className="muted small">Not stated</span>],
          ["Prior projection", basis?.projection?.versionNo != null
            ? `${basis.projection.reference} · version ${basis.projection.versionNo} · confirmed by ${basis.projection.confirmedBy ?? "—"}`
            : basis?.projection?.reference ?? <span className="muted small">Not stated</span>],
          ["Spread of record", basis?.actual?.spreadVersionNo != null
            ? `${basis.actual.reference} · version ${basis.actual.spreadVersionNo}`
            : <span className="muted small">Not stated</span>],
          ["Currency", v.currency ?? <span className="muted small">Not stated</span>],
        ]} />
      </div>
      {v.lines.length > 0 && (
        <div className="mt-12">
          <DataTable id="projection-validation-lines" columns={cols} rows={v.lines}
            rowKey={(l) => `${l.line}|${l.period}`} />
        </div>
      )}
    </Card>
  );
}
