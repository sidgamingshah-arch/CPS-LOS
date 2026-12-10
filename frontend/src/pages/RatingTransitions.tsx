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
 * ordering is the whole point of a transition matrix. Every figure is quoted from the response;
 * the browser re-derives nothing.
 *
 * Drill-down: a cell (or a column grade) opens Exposures filtered to the CURRENT grade through the
 * filter channel — the active deal is never touched. The response carries no deal references per
 * cell, so a cell cannot open its deals directly (backend follow-up); the Exposures rows can.
 */
import { useMemo, useState, type ReactNode } from "react";
import {
  config, fmt, mis, ratingTransitions, type RatingTransitionMatrix, type TransitionCell, type TransitionExcluded,
} from "../api";
import { useApp } from "../app-context";
import {
  AsyncState, Badge, Button, Card, type Col, DataTable, DeterministicBadge, Field, InfoDot, NavLink, Notice,
  PageHeader, Select, Stat, StatGrid, TableScroll, useAsync,
} from "../ui";
import {
  BookBasisChip, BookBasisLine, BookWarnings, CURRENCY_NOT_CARRIED, CcyList, isLegacy, transitionTruth, truthCcy,
} from "./BookShared";

/** Which measure the grid cells show. */
type Measure = "rate" | "count" | "exposure";

const MEASURES: { code: Measure; label: string }[] = [
  { code: "rate", label: "Migration rate (row-normalised, on count)" },
  { code: "count", label: "Deal count" },
  { code: "exposure", label: "EAD exposure" },
];

/**
 * EAD currency. portfolio-service now states the ONE currency every amount of the origination grid is in
 * (`currency`, the book reporting currency, each EAD converted at limit-service's governed FX) and how
 * (`currencyBasis`: SINGLE_CURRENCY / FX_CONVERTED / FX_UNAVAILABLE). An exposure with no governed rate sits
 * in the NO_GOVERNED_FX_RATE excluded bucket, whose amount — and so the in-scope / excluded totals — is
 * null: "Not stated", never 0. A legacy response names no basis: its EAD was summed across currencies by
 * the server, so it is quoted WITHOUT a currency symbol and the page says so (contract §8.6).
 */

function notchBadge(notches: number) {
  if (notches === 0) return <Badge kind="ok">STABLE</Badge>;
  if (notches < 0) return <Badge kind="ok">{`↑ ${-notches} NOTCH${notches === -1 ? "" : "ES"}`}</Badge>;
  return <Badge kind={notches >= 3 ? "bad" : "warn"}>{`↓ ${notches} NOTCH${notches === 1 ? "" : "ES"}`}</Badge>;
}

/** Exposures, filtered to a CURRENT grade, through the filter channel (never ctx.ref). */
function GradeLink({ grade, title, children }: { grade: string; title?: string; children: ReactNode }) {
  return (
    <NavLink to="exposures" opts={{ filter: `grade:${grade}` }} withoutDeal
      title={title ?? `Open Exposures currently graded ${grade}`}>
      {children}
    </NavLink>
  );
}

/** `notStated`: the service returned this amount as null — the reason, shown instead of a dash. */
type PopulationRow = { key: string; label: ReactNode; count: number | null; exposure: number | null; flag?: boolean; notStated?: string };

export default function RatingTransitions() {
  const { actor } = useApp();
  const [jurisdiction, setJurisdiction] = useState("");
  const [segment, setSegment] = useState("");
  const [measure, setMeasure] = useState<Measure>("rate");

  // Jurisdiction always comes from config (contract §9.1). The segment picker lists the segments
  // the book actually holds — the certified composition view publishes them, so the filter can
  // only offer a value that matches exposures.
  const jurisdictions = useAsync(() => config.jurisdictions(), []);
  const composition = useAsync(() => mis.composition(), []);
  const matrixAsync = useAsync(
    () => ratingTransitions.matrix(actor,
      { jurisdiction: jurisdiction || undefined, segment: segment || undefined }),
    [actor, jurisdiction, segment],
  );

  const jurisdictionOptions = useMemo(
    () => (jurisdictions.data ?? []).map((j: any) => ({ code: String(j.code), label: `${j.code} · ${j.name ?? j.code}` })),
    [jurisdictions.data],
  );
  // MisService.nullSafe buckets a null segment under the SYNTHETIC key "UNKNOWN", which is a
  // display artefact, not a stored value — offering it would send ?segment=UNKNOWN and match
  // nothing, so it is dropped from the picker.
  const segmentOptions = useMemo(
    () => Object.keys((composition.data as any)?.bySegment ?? {}).filter((k) => k !== "UNKNOWN").sort(),
    [composition.data],
  );

  // The currency truth of the DISPLAYED matrix (from the response, never the inputs).
  const t = transitionTruth(matrixAsync.data);
  const ccy = truthCcy(t);
  const ead = (v: number | null | undefined) => (v == null ? "Not stated" : fmt.money(v, ccy));
  const eadHeader = ccy ? `EAD (${ccy})`
    : t.basis === CURRENCY_NOT_CARRIED ? "EAD (currency not carried)" : "EAD (currency not stated)";

  const cellText = (c: TransitionCell) => {
    if (measure === "count") return String(c.count);
    if (measure === "exposure") return ead(c.exposure);
    return fmt.pct(c.rate, 1);
  };

  const notableCols: Col<TransitionCell>[] = [
    {
      key: "move", header: "Movement",
      render: (r) => (
        <GradeLink grade={r.toGrade} title={`Open Exposures currently graded ${r.toGrade} (the ${r.fromGrade} → ${r.toGrade} deals are among them)`}>
          <span className="mono nowrap">{r.fromGrade} → {r.toGrade}</span>
        </GradeLink>
      ),
      value: (r) => `${r.fromGrade} → ${r.toGrade}`,
    },
    { key: "notches", header: "Direction", render: (r) => notchBadge(r.notches), value: (r) => r.notches },
    { key: "count", header: "Deals", align: "right", value: (r) => r.count },
    { key: "exposure", header: eadHeader, align: "right", render: (r) => ead(r.exposure), value: (r) => r.exposure },
    { key: "rate", header: "Share of row", align: "right", render: (r) => fmt.pct(r.rate, 1), value: (r) => r.rate },
  ];

  const populationCols: Col<PopulationRow>[] = [
    { key: "label", header: "Population", render: (r) => r.label, sortable: false, filterable: false },
    {
      key: "count", header: "Deals", align: "right", sortable: false,
      render: (r) => (r.count == null ? <span className="muted">—</span> : r.flag && r.count > 0 ? <Badge kind="warn">{r.count}</Badge> : r.count),
      value: (r) => r.count ?? 0,
    },
    {
      key: "exposure", header: eadHeader, align: "right", sortable: false,
      render: (r) => (r.exposure != null ? ead(r.exposure)
        : r.notStated ? <span className="muted" title={r.notStated}>Not stated</span>
          : <span className="muted" title="This bucket is not returned by the service">—</span>),
      value: (r) => r.exposure ?? 0,
    },
  ];

  const filtered = !!jurisdiction || !!segment;

  // Root is a .stack, not a .grid: the matrix is wider than a laptop column, and a grid track
  // would size to it and widen the page; a column flex box keeps it inside its TableScroll.
  return (
    <div className="stack">
      <PageHeader
        lanes={["det"]}
        laneLabels={{ det: "DETERMINISTIC · REPORT" }}
        context={
          <div className="form-grid">
            <Field label="Jurisdiction" hint="blank = whole book">
              <Select value={jurisdiction} onChange={setJurisdiction} autoSingle={false}
                placeholder="All jurisdictions" options={jurisdictionOptions} ariaLabel="Jurisdiction filter" />
            </Field>
            <Field label="Segment" hint="blank = whole book">
              <Select value={segment} onChange={setSegment} autoSingle={false}
                placeholder="All segments" options={segmentOptions} ariaLabel="Segment filter" />
            </Field>
            <Field label="Cell measure">
              <Select value={measure} onChange={(v) => setMeasure(v as Measure)} autoSingle={false}
                options={MEASURES} ariaLabel="Cell measure" />
            </Field>
          </div>
        }
        actions={
          <>
            <Button kind="subtle" onClick={() => matrixAsync.reload()}>Refresh</Button>
            <Button kind="ghost" onClick={() => { setJurisdiction(""); setSegment(""); }} disabled={!filtered}>Clear filters</Button>
          </>
        }
        status={
          <span className="row gap-6">
            <Badge kind="info">{matrixAsync.data?.basisLabel ?? "ORIGINATION → CURRENT"}</Badge>
            {matrixAsync.data && <BookBasisChip t={t} />}
            <span className="small muted nowrap">
              Not period-over-period
              <InfoDot
                title="What this matrix measures"
                text={
                  <>
                    The exposure row stores only the grade at FIRST booking (immutable) and the current
                    grade — no intermediate rating steps and no as-of dates. A deal that moved
                    AAA → BB → A therefore appears only in the AAA → A cell. Population: booked
                    exposures only.
                  </>
                }
              />
            </span>
          </span>
        }
      />

      {(jurisdictions.error || composition.error) && (
        <Notice kind="warn" title="Filter options unavailable">
          {jurisdictions.error && <>Jurisdictions could not be read from config ({jurisdictions.error}). </>}
          {composition.error && <>The book&apos;s segments could not be read ({composition.error}). </>}
          The matrix itself is unaffected.
        </Notice>
      )}

      <AsyncState q={matrixAsync} what="the transition matrix">
        {(m: RatingTransitionMatrix) => {
          const grades = m.grades ?? [];
          // The scope the DISPLAYED figures belong to, from the response (not the inputs), so a
          // still-loading filter change can never mislabel the grid.
          const scopeLabel = [m.jurisdiction ?? "all jurisdictions", m.segment ?? "all segments"].join(" · ");
          const byReason = (r: string): TransitionExcluded | undefined => (m.excluded ?? []).find((b) => b.reason === r);
          const noOrigination = byReason("NO_ORIGINATION_GRADE");
          const offLadder = byReason("OFF_LADDER_GRADE");
          const noFx = byReason("NO_GOVERNED_FX_RATE");
          const noFxReason = `Not stated — the excluded exposures have no governed limit-service FX rate into ${m.currency ?? "the matrix currency"}`;
          const population: PopulationRow[] = [
            {
              key: "scope", label: "In scope (after filters)", count: m.scannedCount, exposure: m.scannedExposure,
              notStated: m.scannedExposure == null && !isLegacy(t) ? noFxReason : undefined,
            },
            { key: "grid", label: "Placed on the grid", count: m.totalCount, exposure: m.totalExposure },
            {
              key: "noorig", flag: true, count: noOrigination?.count ?? null, exposure: noOrigination?.exposure ?? null,
              label: (
                <span>
                  No origination grade snapshotted
                  <InfoDot title="Legacy rows"
                    text="Exposures booked before the origination-grade snapshot existed have no from-grade, so they cannot sit in any row. They are EXCLUDED from the grid and counted here instead." />
                </span>
              ),
            },
            { key: "offladder", flag: true, label: "Grade off the AAA..D master ladder", count: offLadder?.count ?? null, exposure: offLadder?.exposure ?? null },
            ...(noFx ? [{
              key: "nofx", flag: true, count: noFx.count, exposure: noFx.exposure,
              notStated: noFx.exposure == null ? noFxReason : undefined,
              label: (
                <span>
                  No governed FX rate into {m.currency ?? "the matrix currency"}
                  <InfoDot title="Excluded — no governed FX rate" text={noFx.label} />
                </span>
              ),
            } as PopulationRow] : []),
          ];
          return (
            <>
              <StatGrid>
                <Stat label="Exposures on the grid" value={String(m.totalCount)}
                  delta={`${m.scannedCount} in scope · ${m.excludedCount} excluded`} />
                <Stat label="Stable (unchanged grade)" value={fmt.pct(m.stableShare, 1)}
                  delta={`${m.notchSummary.stableCount} deals · EAD ${ead(m.notchSummary.stableExposure)}`} />
                <Stat label="Downgraded" value={fmt.pct(m.notchSummary.downgradeRate, 1)}
                  delta={`${m.notchSummary.downgradedCount} deals · max ↓${m.notchSummary.maxDowngradeNotches} notches`}
                  tone={m.notchSummary.downgradedCount > 0 ? "bad" : "ok"} />
                <Stat label="Upgraded" value={fmt.pct(m.notchSummary.upgradeRate, 1)}
                  delta={`${m.notchSummary.upgradedCount} deals · max ↑${m.notchSummary.maxUpgradeNotches} notches`}
                  tone="ok" />
              </StatGrid>

              <Card
                title="The matrix"
                sub={`Rows = origination grade · columns = current grade of record · ${
                  MEASURES.find((x) => x.code === measure)?.label ?? ""
                }. The diagonal (bold) is "no change". Row and column totals always read deals / EAD. A cell or a column grade opens Exposures at that current grade.`}
                right={
                  <div className="gov-chips">
                    <DeterministicBadge label="DETERMINISTIC" />
                    <Badge kind="info">{scopeLabel}</Badge>
                    <Badge>{`net notch drift ${fmt.num(m.notchSummary.averageNotchMovement, 2)}`}</Badge>
                  </div>
                }
              >
                {m.totalCount === 0 ? (
                  <Notice kind="info" title="No exposures on the grid">
                    Book an exposure (and, for an off-diagonal cell, re-register it after a governed rating
                    change) to populate the matrix. See <NavLink to="exposures" withoutDeal>Exposures</NavLink>.
                  </Notice>
                ) : (
                  <TableScroll>
                    {/* ui-contract: allow raw-table — the rating-transition matrix is a grid (contract §8.1 a) */}
                    <table>
                      <thead>
                        <tr>
                          <th className="nowrap">Origination ↓ / Current →</th>
                          {grades.map((g) => (
                            <th key={g} className="num"><GradeLink grade={g}><span className="mono">{g}</span></GradeLink></th>
                          ))}
                          <th className="num">Row total (deals / EAD)</th>
                          <th className="num">Stable %</th>
                        </tr>
                      </thead>
                      <tbody>
                        {m.rows.map((row) => (
                          <tr key={row.fromGrade}>
                            <th scope="row" className="mono">{row.fromGrade}</th>
                            {row.cells.map((c) => (
                              <td key={c.toGrade} className="num"
                                title={`${c.fromGrade} → ${c.toGrade} · ${c.count} deal(s) · EAD ${ead(c.exposure)} · ${fmt.pct(c.rate, 2)} of the ${c.fromGrade} row`}>
                                {c.count === 0
                                  ? <span className="muted">·</span>
                                  : (
                                    <GradeLink grade={c.toGrade}
                                      title={`Open Exposures currently graded ${c.toGrade} — the ${c.count} ${c.fromGrade} → ${c.toGrade} deal(s) are among them`}>
                                      {c.notches === 0 ? <strong>{cellText(c)}</strong> : cellText(c)}
                                    </GradeLink>
                                  )}
                              </td>
                            ))}
                            <td className="num nowrap">
                              {row.totalCount === 0
                                ? <span className="muted">·</span>
                                : <>{row.totalCount} <span className="muted">/ {ead(row.totalExposure)}</span></>}
                            </td>
                            <td className="num">
                              {row.totalCount === 0 ? <span className="muted">·</span> : fmt.pct(row.stableRate, 1)}
                            </td>
                          </tr>
                        ))}
                        <tr>
                          <th scope="row" className="nowrap">Column total (deals / EAD)</th>
                          {m.columnTotals.map((t) => (
                            <td key={t.grade} className="num nowrap" title={`${t.count} deal(s) · EAD ${ead(t.exposure)}`}>
                              {t.count === 0
                                ? <span className="muted">·</span>
                                : <>{t.count} <span className="muted">/ {ead(t.exposure)}</span></>}
                            </td>
                          ))}
                          <td className="num nowrap">{m.totalCount} <span className="muted">/ {ead(m.totalExposure)}</span></td>
                          <td className="num">{fmt.pct(m.stableShare, 1)}</td>
                        </tr>
                      </tbody>
                    </table>
                  </TableScroll>
                )}
              </Card>

              <div className="grid cols-2">
                <Card title="Largest migrations" sub="Off-diagonal cells only, biggest first. A movement opens Exposures at its current grade.">
                  <DataTable
                    id="ratingtransitions.notable"
                    columns={notableCols}
                    rows={m.notableMigrations ?? []}
                    rowKey={(r) => `${r.fromGrade}->${r.toGrade}`}
                    initialPageSize={10}
                    empty={<Notice kind="info">No off-diagonal movement — every exposure still sits at its origination grade.</Notice>}
                  />
                </Card>

                <Card
                  title="Population & excluded rows"
                  sub="What the grid counts, and what it deliberately does not — nothing is silently dropped."
                >
                  <DataTable minimal id="ratingtransitions.population" columns={populationCols} rows={population} rowKey={(r) => r.key} />
                  <p className="small muted mt-8">{m.population}</p>
                  {m.exposureByCurrency && Object.keys(m.exposureByCurrency).length > 1 && (
                    <p className="small mt-8">In-scope EAD by currency, unconverted: <CcyList map={m.exposureByCurrency} /></p>
                  )}
                </Card>
              </div>

              <BookWarnings t={t} />
              <Notice kind="info" lane="det" laneLabel="DETERMINISTIC · REPORT">
                {m.note}{" "}
                {isLegacy(t)
                  ? <>Currency basis not stated by the service: EAD is summed by the server across every exposure in
                    scope, whatever its currency, and the response states no currency — so it is shown without one
                    and is not a single-currency figure.</>
                  : t.basis === CURRENCY_NOT_CARRIED
                    ? <>The source names no currency per transition, so the EAD amounts add deal currencies unconverted —
                      read the counts and rates, and quote no amount as one currency.</>
                    : <>Every EAD amount is in {m.currency}.</>}{" "}
                Computed {fmt.dateTime(m.computedAt)}.
                <div className="mt-8"><BookBasisLine t={t} what="EAD amounts" /></div>
              </Notice>
            </>
          );
        }}
      </AsyncState>
    </div>
  );
}
