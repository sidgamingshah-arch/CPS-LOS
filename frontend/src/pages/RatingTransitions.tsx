/**
 * Rating-transition matrix — a DETERMINISTIC report, not an AI overlay.
 *
 * Semantics (stated on the screen, not just here): the exposure row persists exactly one from→to
 * grade pair — the grade snapshotted at the FIRST booking (immutable across re-register) and the
 * current grade of record. So this grid is ORIGINATION → CURRENT over booked exposures. It is NOT
 * period-over-period: a deal that moved AAA → BB → A appears only in the AAA → A cell, and there
 * are no as-of dates to slice by. Overstating that would be a governance problem, so the page says
 * it in the header, the axis caption and the footnote.
 *
 * Axes are ordered on the AAA..D master ladder (server-supplied), never alphabetically — that
 * ordering is the whole point of a transition matrix.
 */
import { useMemo, useState, type CSSProperties } from "react";
import { fmt, mis, ratingTransitions, type RatingTransitionMatrix, type TransitionCell } from "../api";
import { useApp } from "../app-context";
import {
  Badge, Button, Card, Col, DataTable, DeterministicBadge, EmptyState, Field, InfoDot, Select, Stat, useAsync,
} from "../ui";

/** Which measure the grid cells show. */
type Measure = "rate" | "count" | "exposure";

const MEASURES: { code: Measure; label: string }[] = [
  { code: "rate", label: "Migration rate (row-normalised, on count)" },
  { code: "count", label: "Deal count" },
  { code: "exposure", label: "EAD exposure" },
];

/**
 * The frozen grade-label column. It must be OPAQUE and above the scrolling cells — a transparent
 * sticky cell renders on top of the cell text underneath it once the grid scrolls sideways (which
 * 10 ladder columns plus two total columns will do on any normal laptop width).
 */
const STICKY: CSSProperties = {
  position: "sticky", left: 0, zIndex: 1, background: "var(--canvas)",
};

/**
 * Book-wide EAD is a CROSS-CURRENCY aggregate (exactly like /api/mis/composition, which merges
 * every exposure's EAD regardless of currency), so it is rendered WITHOUT a currency symbol —
 * the same convention the MIS screen's tables use. Labelling it as one currency would be false.
 */
const eadFmt = (v: number) => fmt.money(v, "");

/** Cell shading: intensity tracks the row-normalised rate, so the diagonal reads as a spine. */
function shade(intensity: number): CSSProperties {
  const clamped = Math.max(0, Math.min(1, intensity));
  if (clamped <= 0) return {};
  // Capped at 34% so the inherited ink stays readable in BOTH the light and dark themes.
  const pct = Math.round(4 + clamped * 30);
  return { background: `color-mix(in srgb, var(--det) ${pct}%, transparent)` };
}

function notchBadge(notches: number) {
  if (notches === 0) return <Badge kind="ok">stable</Badge>;
  if (notches < 0) return <Badge kind="ok">{`↑ ${-notches} notch${notches === -1 ? "" : "es"}`}</Badge>;
  return <Badge kind={notches >= 3 ? "bad" : "warn"}>{`↓ ${notches} notch${notches === 1 ? "" : "es"}`}</Badge>;
}

export default function RatingTransitions() {
  const { actor } = useApp();
  const [jurisdiction, setJurisdiction] = useState("");
  const [segment, setSegment] = useState("");
  const [measure, setMeasure] = useState<Measure>("rate");

  // Filter option sources: the certified composition view already publishes the book's
  // jurisdiction / segment keys, so the dropdowns need no new endpoint.
  const composition = useAsync(() => mis.composition(), []);
  const matrixAsync = useAsync(
    () => ratingTransitions.matrix(actor,
      { jurisdiction: jurisdiction || undefined, segment: segment || undefined }),
    [actor, jurisdiction, segment],
  );

  // MisService.nullSafe buckets a null jurisdiction/segment under the SYNTHETIC key "UNKNOWN",
  // which is a display artefact, not a stored value — offering it would send ?jurisdiction=UNKNOWN
  // and match nothing, so it is dropped from the pickers.
  const jurisdictionOptions = useMemo(
    () => Object.keys((composition.data as any)?.byJurisdiction ?? {}).filter((k) => k !== "UNKNOWN").sort(),
    [composition.data],
  );
  const segmentOptions = useMemo(
    () => Object.keys((composition.data as any)?.bySegment ?? {}).filter((k) => k !== "UNKNOWN").sort(),
    [composition.data],
  );

  // useAsync retains the last successful payload on a failed reload; showing it under the new
  // filter selection would present deterministic figures at the wrong scope, so drop it on error.
  const m = matrixAsync.error ? null : (matrixAsync.data as RatingTransitionMatrix | null);
  const grades = m?.grades ?? [];
  // The scope the DISPLAYED figures actually belong to, taken from the response (not the inputs),
  // so a still-loading filter change can never mislabel the grid.
  const scopeLabel = m
    ? [m.jurisdiction ?? "all jurisdictions", m.segment ?? "all segments"].join(" · ")
    : "";
  const noOrigination = (m?.excluded ?? []).find((b) => b.reason === "NO_ORIGINATION_GRADE");
  const offLadder = (m?.excluded ?? []).find((b) => b.reason === "OFF_LADDER_GRADE");

  const cellText = (c: TransitionCell) => {
    if (c.count === 0) return <span className="muted">·</span>;
    if (measure === "count") return String(c.count);
    if (measure === "exposure") return eadFmt(c.exposure);
    return fmt.pct(c.rate, 1);
  };

  const notableCols: Col<TransitionCell>[] = [
    {
      key: "move", header: "Movement",
      render: (r) => <span className="mono">{r.fromGrade} → {r.toGrade}</span>,
      value: (r) => `${r.fromGrade} → ${r.toGrade}`,
    },
    { key: "notches", header: "Direction", render: (r) => notchBadge(r.notches), value: (r) => r.notches },
    { key: "count", header: "Deals", align: "right", value: (r) => r.count },
    {
      key: "exposure", header: "EAD", align: "right",
      render: (r) => eadFmt(r.exposure), value: (r) => r.exposure,
    },
    {
      key: "rate", header: "Share of row", align: "right",
      render: (r) => fmt.pct(r.rate, 1), value: (r) => r.rate,
    },
  ];

  return (
    <div className="grid">
      <Card
        title="Rating transition matrix — origination → current"
        sub="Deterministic cross-tab of the grade snapshotted at first booking against the current grade of record, over booked exposures. Axes are ordered on the AAA..D master ladder. Read-only: running it moves no figure."
        right={<div className="gov-chips"><DeterministicBadge label="DETERMINISTIC · REPORT" /></div>}
      >
        <div className="grid cols-3" style={{ alignItems: "end" }}>
          <Field label="Jurisdiction" hint="blank = whole book">
            <Select
              value={jurisdiction}
              onChange={setJurisdiction}
              autoSingle={false}
              placeholder="— all jurisdictions —"
              options={jurisdictionOptions}
              ariaLabel="Jurisdiction filter"
            />
          </Field>
          <Field label="Segment" hint="blank = whole book">
            <Select
              value={segment}
              onChange={setSegment}
              autoSingle={false}
              placeholder="— all segments —"
              options={segmentOptions}
              ariaLabel="Segment filter"
            />
          </Field>
          <Field label="Cell measure">
            <Select
              value={measure}
              onChange={(v) => setMeasure(v as Measure)}
              autoSingle={false}
              options={MEASURES}
              ariaLabel="Cell measure"
            />
          </Field>
        </div>
        <div className="btnrow" style={{ gap: 8, marginTop: 10 }}>
          <Button kind="subtle" onClick={() => matrixAsync.reload()}>Refresh</Button>
          <Button kind="subtle" onClick={() => { setJurisdiction(""); setSegment(""); }}>Clear filters</Button>
        </div>
        <div className="inline" style={{ gap: 10, marginTop: 12, alignItems: "center", flexWrap: "wrap" }}>
          <Badge kind="info">{m?.basisLabel ?? "origination → current"}</Badge>
          <span className="muted" style={{ fontSize: 12 }}>
            Not a period-over-period migration matrix
            <InfoDot
              title="What this matrix measures"
              text={
                <>
                  The exposure row stores only the grade at FIRST booking (immutable) and the current
                  grade — no intermediate rating steps and no as-of dates. A deal that moved
                  AAA → BB → A therefore appears only in the AAA → A cell. Population:
                  booked exposures only.
                </>
              }
            />
          </span>
        </div>
      </Card>

      {matrixAsync.loading && <div className="loading">Loading transition matrix…</div>}
      {matrixAsync.error && <div className="alert err">{matrixAsync.error}</div>}

      {m && (
        <>
          <div className="grid cols-4">
            <Stat label="Exposures on the grid" value={String(m.totalCount)}
              delta={`${m.scannedCount} in scope · ${m.excludedCount} excluded`} />
            <Stat label="Stable (unchanged grade)" value={fmt.pct(m.stableShare, 1)}
              delta={`${m.notchSummary.stableCount} deals · ${eadFmt(m.notchSummary.stableExposure)}`}
              tone="var(--ok)" />
            <Stat label="Downgraded" value={fmt.pct(m.notchSummary.downgradeRate, 1)}
              delta={`${m.notchSummary.downgradedCount} deals · max ↓${m.notchSummary.maxDowngradeNotches} notches`}
              tone={m.notchSummary.downgradedCount > 0 ? "var(--bad)" : "var(--ok)"} />
            <Stat label="Upgraded" value={fmt.pct(m.notchSummary.upgradeRate, 1)}
              delta={`${m.notchSummary.upgradedCount} deals · max ↑${m.notchSummary.maxUpgradeNotches} notches`}
              tone="var(--ok)" />
          </div>

          <Card
            title="The matrix"
            sub={`Rows = origination grade · columns = current grade of record · ${
              MEASURES.find((x) => x.code === measure)?.label ?? ""
            }. Cell shading tracks the row-normalised rate; the diagonal is "no change". The row and
            column totals always read deals / EAD, whichever measure the cells show.`}
            right={
              <div className="gov-chips">
                <Badge kind="info">{scopeLabel}</Badge>
                <Badge>{`net notch drift ${fmt.num(m.notchSummary.averageNotchMovement, 2)}`}</Badge>
              </div>
            }
          >
            {m.totalCount === 0 ? (
              <EmptyState
                glyph="▦"
                title="No exposures on the grid"
                sub="Book an exposure (and, for an off-diagonal cell, re-register it after a governed rating change) to populate the matrix."
              />
            ) : (
              <div className="table-scroll">
                <table>
                  <thead>
                    <tr>
                      <th style={STICKY}>Origination ↓ / Current →</th>
                      {grades.map((g) => <th key={g} className="num">{g}</th>)}
                      <th className="num">Row total (deals / EAD)</th>
                      <th className="num">Stable %</th>
                    </tr>
                  </thead>
                  <tbody>
                    {m.rows.map((row) => (
                      <tr key={row.fromGrade}>
                        <th scope="row" className="mono" style={{ ...STICKY, textAlign: "left" }}>
                          {row.fromGrade}
                        </th>
                        {row.cells.map((c) => (
                          <td
                            key={c.toGrade}
                            className="num"
                            style={{
                              ...shade(c.rate),
                              fontWeight: c.notches === 0 && c.count > 0 ? 700 : undefined,
                            }}
                            title={`${c.fromGrade} → ${c.toGrade} · ${c.count} deal(s) · ${
                              eadFmt(c.exposure)} · ${fmt.pct(c.rate, 2)} of the ${c.fromGrade} row`}
                          >
                            {cellText(c)}
                          </td>
                        ))}
                        <td className="num">
                          {row.totalCount === 0
                            ? <span className="muted">·</span>
                            : <>{row.totalCount} <span className="muted">/ {eadFmt(row.totalExposure)}</span></>}
                        </td>
                        <td className="num">
                          {row.totalCount === 0 ? <span className="muted">·</span> : fmt.pct(row.stableRate, 1)}
                        </td>
                      </tr>
                    ))}
                    <tr>
                      <th scope="row" style={{ ...STICKY, textAlign: "left" }}>Column total (deals / EAD)</th>
                      {m.columnTotals.map((t) => (
                        <td key={t.grade} className="num" title={`${t.count} deal(s) · ${eadFmt(t.exposure)}`}>
                          {t.count === 0
                            ? <span className="muted">·</span>
                            : <>{t.count} <span className="muted">/ {eadFmt(t.exposure)}</span></>}
                        </td>
                      ))}
                      <td className="num">{m.totalCount} <span className="muted">/ {eadFmt(m.totalExposure)}</span></td>
                      <td className="num">{fmt.pct(m.stableShare, 1)}</td>
                    </tr>
                  </tbody>
                </table>
              </div>
            )}
          </Card>

          <div className="grid cols-2">
            <Card title="Largest migrations" sub="Off-diagonal cells only, biggest first.">
              {m.notableMigrations.length === 0
                ? <div className="muted">No off-diagonal movement — every exposure still sits at its origination grade.</div>
                : <DataTable
                    id="ratingtransitions.notable"
                    columns={notableCols}
                    rows={m.notableMigrations}
                    rowKey={(r) => `${r.fromGrade}->${r.toGrade}`}
                    initialPageSize={10}
                  />}
            </Card>

            <Card
              title="Population & excluded rows"
              sub="What the grid counts, and what it deliberately does not — nothing is silently dropped."
            >
              <table>
                <tbody>
                  <tr>
                    <td>In scope (after filters)</td>
                    <td className="num">{m.scannedCount}</td>
                    <td className="num">{eadFmt(m.scannedExposure)}</td>
                  </tr>
                  <tr>
                    <td>Placed on the grid</td>
                    <td className="num">{m.totalCount}</td>
                    <td className="num">{eadFmt(m.totalExposure)}</td>
                  </tr>
                  <tr>
                    <td>
                      No origination grade snapshotted
                      <InfoDot
                        title="Legacy rows"
                        text="Exposures booked before the origination-grade snapshot existed have no from-grade, so they cannot sit in any row. They are EXCLUDED from the grid and counted here instead."
                      />
                    </td>
                    <td className="num">
                      {noOrigination
                        ? (noOrigination.count > 0
                            ? <Badge kind="warn">{noOrigination.count}</Badge>
                            : noOrigination.count)
                        : <span className="muted">—</span>}
                    </td>
                    <td className="num">{noOrigination ? eadFmt(noOrigination.exposure) : "—"}</td>
                  </tr>
                  <tr>
                    <td>Grade off the AAA..D master ladder</td>
                    <td className="num">
                      {offLadder
                        ? (offLadder.count > 0 ? <Badge kind="warn">{offLadder.count}</Badge> : offLadder.count)
                        : <span className="muted">—</span>}
                    </td>
                    <td className="num">{offLadder ? eadFmt(offLadder.exposure) : "—"}</td>
                  </tr>
                </tbody>
              </table>
              <div className="muted" style={{ fontSize: 12, marginTop: 10 }}>
                {m.population}
              </div>
            </Card>
          </div>

          <div style={{
            marginTop: 4, padding: "8px 12px", fontSize: 12, lineHeight: 1.5,
            borderLeft: "3px solid var(--det)", borderRadius: 6, background: "var(--det-soft)",
          }}>
            {m.note} Computed {fmt.dateTime(m.computedAt)}.
          </div>
        </>
      )}
    </div>
  );
}
