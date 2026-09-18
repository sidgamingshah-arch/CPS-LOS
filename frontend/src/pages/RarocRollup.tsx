/**
 * RAROC roll-ups — FACILITY → TRANSACTION → CIF → GROUP.
 *
 * A DETERMINISTIC screen, not an AI overlay. Nothing here is drafted, suggested or scored: every
 * figure on the page is either QUOTED verbatim from the service that owns it or plain arithmetic
 * over those quoted numbers. There is no second RAROC implementation behind this surface.
 *
 * Three things the screen states rather than implies:
 *
 *  1. THE HEADLINE IS THE AGGREGATE OF RECORD. risk-service publishes two deterministic pricing
 *     views: the deal's authoritative aggregate, and an additive per-facility breakdown whose sum
 *     risk-service explicitly says need not equal that aggregate. Confusing them would put a
 *     DETERMINISTIC badge on a figure that is not the figure of record, so the of-record column is
 *     the headline and the granular per-facility column sits beside it, labelled as the build-up,
 *     with the reconciliation delta shown.
 *  2. ADDITIVE MEASURES SUM EXACTLY up the ladder, so the four level totals are the same figure —
 *     the page re-checks that identity on the wire payload and shows it as a ● LEVELS RECONCILE tag
 *     rather than trusting it.
 *  3. THE FAMILIES HAVE DIFFERENT GRANULARITY. Sanctioned / utilised / available are
 *     facility-granular; the of-record aggregate, booked EAD / RWA / capital and the tracked actual
 *     RAROC are held one row per DEAL, so they are blank on a facility row. Nothing is pro-rated
 *     down a level its source of record does not hold it at.
 */
import { useMemo, useState } from "react";
import {
  fmt, rarocRollup,
  type RarocRollupNode, type RarocRollupView,
} from "../api";
import { useApp } from "../app-context";
import {
  Badge, Button, Card, DeterministicBadge, EmptyState, Field, InfoDot, Select, Stat, Unchanged,
  useAsync,
} from "../ui";

type Output = "DETAILED" | "SUMMARY";

const OUTPUTS: { code: Output; label: string }[] = [
  { code: "DETAILED", label: "Detailed — every node on the ladder" },
  { code: "SUMMARY", label: "Summary — level totals only" },
];

const LEVEL_LABEL: Record<string, string> = {
  FACILITY: "Facility",
  TRANSACTION: "Transaction (deal)",
  CIF: "CIF (obligor)",
  GROUP: "Group",
};

/**
 * The roll-up is a CROSS-CURRENCY aggregate (booked EAD is merged regardless of currency, exactly
 * as /api/mis/composition does), so money is rendered WITHOUT a currency symbol. Labelling it as
 * one currency would be false.
 */
const money = (v: number | null | undefined) =>
  v == null ? <span className="muted">—</span> : fmt.money(v, "");

const pct = (v: number | null | undefined, dp = 2) =>
  v == null ? <span className="muted">—</span> : fmt.pct(v, dp);

/** Signed basis-point delta — the natural unit for a RAROC gap. */
const bps = (v: number | null | undefined) =>
  v == null ? <span className="muted">—</span>
    : <span className={v < 0 ? "bad" : "ok"}>{(v >= 0 ? "+" : "") + (v * 10000).toFixed(0)} bps</span>;

/** How a ratio was obtained — QUOTED at a leaf, a named weighted mean above it. Never a recompute. */
function basisBadge(basis: string) {
  if (basis === "QUOTED") return <Badge kind="info">quoted</Badge>;
  if (basis === "NO_WEIGHT") return <Badge kind="warn">no weight</Badge>;
  return <Badge kind="">weighted mean</Badge>;
}

type FlatRow = { node: RarocRollupNode; depth: number; key: string; hasKids: boolean };

/**
 * Tree-path key, NOT `level:nodeRef`. The same obligor can legitimately appear under two GROUP
 * subtrees (groupRef is snapshotted per exposure row at registration, so one deal booked before
 * group tagging and one after put the CIF in two places). A level+ref key would then collide:
 * duplicate React keys, and expanding one node would expand both.
 */
const pathKey = (parentKey: string, n: RarocRollupNode) =>
  `${parentKey}/${n.level}:${n.nodeRef}`;

function flatten(nodes: RarocRollupNode[], open: Set<string>, parentKey = "", depth = 0,
                 out: FlatRow[] = []) {
  for (const n of nodes) {
    const key = pathKey(parentKey, n);
    const hasKids = (n.children?.length ?? 0) > 0;
    out.push({ node: n, depth, key, hasKids });
    if (hasKids && open.has(key)) flatten(n.children, open, key, depth + 1, out);
  }
  return out;
}

function collectKeys(nodes: RarocRollupNode[], parentKey = "", out: string[] = []) {
  for (const n of nodes) {
    const key = pathKey(parentKey, n);
    if ((n.children?.length ?? 0) > 0) {
      out.push(key);
      collectKeys(n.children, key, out);
    }
  }
  return out;
}

export default function RarocRollup() {
  const { actor } = useApp();
  const [groupRef, setGroupRef] = useState("");
  const [counterpartyRef, setCounterpartyRef] = useState("");
  const [reference, setReference] = useState("");
  const [output, setOutput] = useState<Output>("DETAILED");
  // Scope actually submitted — typing in a box must not refetch on every keystroke (each in-scope
  // deal costs two upstream reads, so a keystroke-triggered whole-book fan-out would be brutal).
  //
  // `submitted` is why the page does NOT fetch on mount. An unscoped roll-up is the whole booked
  // book: two serialized upstream reads per deal, and a hard 400 above the server's published
  // maxTransactions cap — so a screen that fanned out automatically would be slow-to-broken on any
  // real book, and broken WITHOUT the user having asked for anything. The scope is therefore an
  // explicit act: pick a group / CIF / deal, or press the whole-book button and accept the cost.
  const [applied, setApplied] = useState(
    { groupRef: "", counterpartyRef: "", reference: "", submitted: false });
  const [open, setOpen] = useState<Set<string>>(new Set());

  const async_ = useAsync<RarocRollupView | null>(
    () => (applied.submitted
      ? rarocRollup.view(actor, {
        groupRef: applied.groupRef || undefined,
        counterpartyRef: applied.counterpartyRef || undefined,
        reference: applied.reference || undefined,
        output,
      })
      : Promise.resolve(null)),
    [actor, applied, output],
  );

  // useAsync retains the last successful payload on a failed reload; showing it under a new scope
  // would present deterministic figures at the wrong scope, so it is dropped on error.
  const v = async_.error ? null : async_.data;

  const rows = useMemo(() => (v ? flatten(v.tree, open) : []), [v, open]);

  // The roll-up's own reconciliation identity, re-checked here on the wire payload rather than
  // trusted: every parent is the exact sum of its children, so all four level totals must be the
  // same additive figure. If they ever diverge the page says so instead of quietly showing four
  // different numbers.
  const reconciles = useMemo(() => {
    if (!v || v.levels.length === 0) return null;
    const eq = (a: number, b: number) => Math.abs(a - b) < 0.005;
    const first = v.levels[0].projected;
    return v.levels.every((l) =>
      eq(l.projected.ead, first.ead) && eq(l.projected.rwa, first.rwa)
      && eq(l.projected.capitalCharge, first.capitalCharge)
      && eq(l.projected.expectedLoss, first.expectedLoss));
  }, [v]);

  const group = v?.levels.find((l) => l.level === "GROUP");
  const rollupExcluded = (v?.excluded ?? []).filter((b) => b.scope === "ROLLUP");
  const sideExcluded = (v?.excluded ?? []).filter((b) => b.scope !== "ROLLUP");
  const identityHolds = v
    ? v.scannedTransactions === v.rolledTransactions + v.excludedCount
    : null;

  const scoped = !!(groupRef.trim() || counterpartyRef.trim() || reference.trim());
  const apply = () => setApplied({ groupRef, counterpartyRef, reference, submitted: true });
  const clear = () => {
    setGroupRef("");
    setCounterpartyRef("");
    setReference("");
    setApplied({ groupRef: "", counterpartyRef: "", reference: "", submitted: false });
  };

  return (
    <div className="grid">
      <Card
        title="RAROC roll-up — facility → transaction → CIF → group"
        sub="Deterministic roll-up of the RAROC of record across all four levels of the credit ladder, with the granular per-facility build-up and the booked / drawn position beside it. It QUOTES figures; it never recomputes them."
        right={<div className="gov-chips"><DeterministicBadge label="DETERMINISTIC · QUOTED" /></div>}
      >
        <div className="grid cols-4" style={{ alignItems: "end" }}>
          <Field label="Group" hint="GRP-… · blank = whole book">
            <input value={groupRef} onChange={(e) => setGroupRef(e.target.value)}
              placeholder="— all groups —" aria-label="Group reference filter" />
          </Field>
          <Field label="CIF (obligor)" hint="blank = all obligors">
            <input value={counterpartyRef} onChange={(e) => setCounterpartyRef(e.target.value)}
              placeholder="— all obligors —" aria-label="Counterparty reference filter" />
          </Field>
          <Field label="Deal" hint="blank = all deals">
            <input value={reference} onChange={(e) => setReference(e.target.value)}
              placeholder="— all deals —" aria-label="Deal reference filter" />
          </Field>
          <Field label="Output">
            <Select value={output} onChange={(o) => setOutput(o as Output)}
              autoSingle={false} options={OUTPUTS} ariaLabel="Output shape" />
          </Field>
        </div>
        <div className="btnrow" style={{ gap: 8, marginTop: 10 }}>
          <Button onClick={apply} disabled={!scoped}>Apply scope</Button>
          {/* The whole book is a deliberate, separately-labelled act — see `submitted` above. */}
          <Button kind="subtle" onClick={apply} disabled={scoped}>
            Roll up the whole book
          </Button>
          <Button kind="subtle" onClick={() => async_.reload()}
            disabled={!applied.submitted}>Refresh</Button>
          <Button kind="subtle" onClick={clear}>Clear scope</Button>
          {output === "DETAILED" && v && v.tree.length > 0 && (
            <>
              <Button kind="subtle" onClick={() => setOpen(new Set(collectKeys(v.tree)))}>Expand all</Button>
              <Button kind="subtle" onClick={() => setOpen(new Set())}>Collapse all</Button>
            </>
          )}
        </div>
        <div className="inline" style={{ gap: 10, marginTop: 12, alignItems: "center", flexWrap: "wrap" }}>
          <Badge kind="info">quoted, not recomputed</Badge>
          <span className="muted" style={{ fontSize: 12 }}>
            No RAROC is derived here
            <InfoDot
              title="Where each figure comes from — and which one to quote"
              text={
                <>
                  <strong>Of record</strong> is each deal's own authoritative PricingResult +
                  CapitalResult, quoted verbatim and summed from the transaction upward. That is the
                  figure to quote. <strong>Granular</strong> is risk-service's additive per-facility
                  breakdown: also deterministic, but risk-service states that its sum need not equal
                  the deal aggregate, so it is the facility-level build-up, not the figure of record —
                  the page shows the gap rather than hiding it. <strong>Existing</strong> is this
                  book's booked exposure and RAROC-tracking rows plus limit-service's utilisation
                  ledger. This screen only sums those quoted numbers and takes stated weighted means
                  of the ratios. If an upstream cannot be read the roll-up returns 502 rather than a
                  zero, because an empty roll-up must never look like a book with no RAROC.
                </>
              }
            />
          </span>
          {reconciles === true && <Unchanged label="LEVELS RECONCILE" />}
          {reconciles === false && (
            <Badge kind="bad">level totals disagree — do not quote</Badge>
          )}
        </div>
      </Card>

      {!applied.submitted && !async_.error && (
        <Card title="Pick a scope">
          <EmptyState
            title="Nothing rolled up yet"
            sub="Enter a group, obligor or deal reference and press Apply scope. An unscoped run rolls up every booked deal — two upstream reads each, and the server refuses it above its published cap — so it is the separate 'Roll up the whole book' button rather than what happens on arrival."
          />
        </Card>
      )}

      {async_.loading && applied.submitted && <div className="loading">Loading RAROC roll-up…</div>}
      {async_.error && <div className="alert err">{async_.error}</div>}

      {v && (
        <>
          <div className="grid cols-4">
            <Stat label="Transactions rolled up" value={String(v.rolledTransactions)}
              delta={`${v.scannedTransactions} in scope · ${v.excludedCount} excluded`} />
            <Stat label="Facility leaves" value={String(v.rolledFacilities)}
              delta={`${v.ladder.length} ladder levels`} />
            <Stat label="RAROC of record (capital-weighted)"
              value={group?.ofRecord ? fmt.pct(group.ofRecord.raroc, 2) : "—"}
              delta={group?.ofRecord
                ? `hurdle ${fmt.pct(group.ofRecord.hurdleRaroc, 2)} · ${group.ofRecord.belowHurdleTransactions} deal(s) below`
                : ""}
              tone={group?.ofRecord && group.ofRecord.raroc < group.ofRecord.hurdleRaroc
                ? "var(--bad)" : "var(--ok)"} />
            <Stat label="Existing (tracked actual) RAROC"
              value={group?.existing.actualRaroc != null ? fmt.pct(group.existing.actualRaroc, 2) : "—"}
              delta={group?.variance.rarocDelta != null
                ? `${(group.variance.rarocDelta * 10000).toFixed(0)} bps vs of record`
                : "no tracked actual yet"}
              tone={group?.variance.rarocDelta != null && group.variance.rarocDelta < 0
                ? "var(--bad)" : undefined} />
          </div>

          <Card
            title="Level totals — of record, granular build-up and booked position at every level"
            sub="Every parent is the exact sum of its children, so the additive totals are the SAME figure at all four levels; only the node count changes. The of-record aggregate, booked EAD / RWA / capital and the tracked actual RAROC are held per DEAL, so the facility level reports them as not held (—) rather than attributing them down."
          >
            <div style={{ overflowX: "auto" }}>
              <table>
                <thead>
                  <tr>
                    <th>Level</th>
                    <th className="num">Nodes</th>
                    <th className="num">EAD of record</th>
                    <th className="num">RWA of record</th>
                    <th className="num">RAROC of record</th>
                    <th className="num">Granular EAD</th>
                    <th className="num">Granular RAROC</th>
                    <th className="num">Δ vs granular</th>
                    <th className="num">Sanctioned</th>
                    <th className="num">Utilised</th>
                    <th className="num">Booked EAD</th>
                    <th className="num">Booked RWA</th>
                    <th className="num">Actual RAROC</th>
                    <th className="num">Δ RAROC</th>
                  </tr>
                </thead>
                <tbody>
                  {[...v.levels].reverse().map((l) => (
                    <tr key={l.level}>
                      <td><strong>{LEVEL_LABEL[l.level] ?? l.level}</strong></td>
                      <td className="num">{l.nodeCount}</td>
                      <td className="num">{money(l.ofRecord?.ead)}</td>
                      <td className="num">{money(l.ofRecord?.rwa)}</td>
                      <td className="num">
                        {pct(l.ofRecord?.raroc)}{" "}
                        {l.ofRecord && basisBadge(l.ofRecord.rarocBasis)}
                      </td>
                      <td className="num">{money(l.projected.ead)}</td>
                      <td className="num">
                        {pct(l.projected.raroc)} {basisBadge(l.projected.rarocBasis)}
                      </td>
                      <td className="num">{bps(l.ofRecord?.rarocDeltaVsGranular)}</td>
                      <td className="num">{money(l.existing.sanctioned)}</td>
                      <td className="num">{money(l.existing.utilised)}</td>
                      <td className="num">{money(l.existing.bookedEad)}</td>
                      <td className="num">{money(l.existing.bookedRwa)}</td>
                      <td className="num">{pct(l.existing.actualRaroc)}</td>
                      <td className="num">{bps(l.variance.rarocDelta)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <div className="muted" style={{ fontSize: 12, marginTop: 10 }}>
              {group?.variance.note}
              {group?.ofRecord && (
                <>
                  {" "}
                  <InfoDot title="Why Δ vs granular is expected to be non-zero"
                    text={group.ofRecord.note} />
                </>
              )}
            </div>
          </Card>

          {v.output === "DETAILED" && (
            <Card
              title="The ladder"
              sub="Group → CIF → transaction → facility. Click a row's +/− to expand it. A transaction row also carries the deal's own authoritative aggregate, quoted verbatim, with the reconciliation against its facility build-up."
            >
              {v.tree.length === 0
                ? <EmptyState title="Nothing to roll up"
                    sub="No booked exposure in scope carries a quotable pricing result with a per-facility breakdown. The excluded buckets below say exactly why." />
                : (
                  <div style={{ overflowX: "auto" }}>
                    <table>
                      <thead>
                        <tr>
                          <th>Node</th>
                          <th>Level</th>
                          <th>Grade</th>
                          <th className="num">EAD of record</th>
                          <th className="num">RAROC of record</th>
                          <th className="num">Granular EAD</th>
                          <th className="num">Granular RWA</th>
                          <th className="num">Granular capital charge</th>
                          <th className="num">Granular RAROC</th>
                          <th className="num">Sanctioned</th>
                          <th className="num">Utilised</th>
                          <th className="num">Booked EAD</th>
                          <th className="num">Actual RAROC</th>
                          <th className="num">Δ RAROC</th>
                        </tr>
                      </thead>
                      <tbody>
                        {rows.map(({ node: n, depth, key, hasKids }) => (
                          <tr key={key}>
                            <td style={{ paddingLeft: 6 + depth * 18 }}>
                              {hasKids ? (
                                <button
                                  className="cmdk-btn"
                                  style={{ marginRight: 6, minWidth: 22 }}
                                  aria-expanded={open.has(key)}
                                  aria-label={(open.has(key) ? "Collapse " : "Expand ") + n.label}
                                  onClick={() => setOpen((prev) => {
                                    const next = new Set(prev);
                                    if (next.has(key)) next.delete(key); else next.add(key);
                                    return next;
                                  })}
                                >{open.has(key) ? "−" : "+"}</button>
                              ) : <span style={{ display: "inline-block", width: 28 }} />}
                              <span className="mono">{n.label}</span>
                              {n.dealQuoted && (
                                <InfoDot
                                  title={`${n.nodeRef} — quoted authoritative aggregate`}
                                  text={
                                    <>
                                      risk-service of record: grade {n.dealQuoted.grade}, PD{" "}
                                      {fmt.pct(n.dealQuoted.pd, 3)}, LGD {fmt.pct(n.dealQuoted.lgd, 1)},
                                      RWA {fmt.moneyFull(n.dealQuoted.capitalRwa, "")}, capital required{" "}
                                      {fmt.moneyFull(n.dealQuoted.capitalRequired, "")}, recommended rate{" "}
                                      {fmt.pct(n.dealQuoted.recommendedRate, 2)}, RAROC{" "}
                                      {fmt.pct(n.dealQuoted.raroc, 2)} vs hurdle{" "}
                                      {fmt.pct(n.dealQuoted.hurdleRaroc, 2)}. Booked in this book: EAD{" "}
                                      {fmt.moneyFull(n.dealQuoted.bookedEad, "")}, RWA{" "}
                                      {fmt.moneyFull(n.dealQuoted.bookedRwa, "")}. {n.dealQuoted.note}
                                    </>
                                  }
                                />
                              )}
                            </td>
                            <td><Badge kind={n.level === "FACILITY" ? "" : "info"}>{n.level}</Badge></td>
                            <td className="mono">{n.grade ?? <span className="muted">—</span>}</td>
                            <td className="num">{money(n.ofRecord?.ead)}</td>
                            <td className="num">{pct(n.ofRecord?.raroc)}</td>
                            <td className="num">{money(n.projected.ead)}</td>
                            <td className="num">{money(n.projected.rwa)}</td>
                            <td className="num">{money(n.projected.capitalCharge)}</td>
                            <td className="num">
                              {pct(n.projected.raroc)}
                              {n.projected.belowHurdleFacilities > 0 && (
                                <> <Badge kind="warn">{n.projected.belowHurdleFacilities} below hurdle</Badge></>
                              )}
                            </td>
                            <td className="num">
                              {n.existing.utilisationCoveredFacilities === 0
                                ? <span className="muted" title="No usable limit node — never imputed">no ledger</span>
                                : money(n.existing.sanctioned)}
                            </td>
                            <td className="num"
                                title={`Ledger balance used: ${n.existing.utilisationBasis}`}>
                              {n.existing.utilisationCoveredFacilities === 0
                                ? <span className="muted">—</span>
                                : money(n.existing.utilised)}
                            </td>
                            <td className="num"
                                title={`${n.existing.granularityNote} [currencyBasis=${n.existing.currencyBasis}]`}>
                              {money(n.existing.bookedEad)}
                            </td>
                            <td className="num">{pct(n.existing.actualRaroc)}</td>
                            <td className="num">{bps(n.variance.rarocDelta)}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}
            </Card>
          )}

          <div className="grid cols-2">
            <Card
              title="RAROC of record vs tracked actual, by rating band"
              sub="Ladder-ordered (AAA..D), occupied bands only. A grade off the master ladder cannot be banded — it is counted in the OFF_LADDER_GRADE bucket and still counts in every level total."
            >
              {v.gradeBands.length === 0
                ? <div className="muted">No banded transactions in scope.</div>
                : (
                  <table>
                    <thead>
                      <tr>
                        <th>Grade</th>
                        <th className="num">Deals</th>
                        <th className="num">EAD of record</th>
                        <th className="num">RAROC of record</th>
                        <th className="num">Granular RAROC</th>
                        <th className="num">Booked EAD</th>
                        <th className="num">Actual RAROC</th>
                      </tr>
                    </thead>
                    <tbody>
                      {v.gradeBands.map((b) => (
                        <tr key={b.grade}>
                          <td className="mono"><strong>{b.grade}</strong></td>
                          <td className="num">{b.transactionCount}</td>
                          <td className="num">{money(b.ofRecordEad)}</td>
                          <td className="num">{pct(b.ofRecordRaroc)}</td>
                          <td className="num">{pct(b.granularRaroc)}</td>
                          <td className="num">{money(b.bookedEad)}</td>
                          <td className="num">{pct(b.actualRaroc)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                )}
            </Card>

            <Card
              title="Population & excluded nodes"
              sub="What the ladder rolled up, and what it deliberately could not — labelled and counted, never silently dropped."
            >
              <table>
                <tbody>
                  <tr>
                    <td>Booked deals in scope</td>
                    <td className="num">{v.scannedTransactions}</td>
                    <td className="num">{money(v.scannedBookedEad)}</td>
                  </tr>
                  <tr>
                    <td>Rolled up onto the ladder</td>
                    <td className="num">{v.rolledTransactions}</td>
                    <td className="num">{money(group?.existing.bookedEad)}</td>
                  </tr>
                  {rollupExcluded.map((b) => (
                    <tr key={b.reason}>
                      <td>
                        {b.reason}
                        <InfoDot title={b.reason} text={b.label} />
                      </td>
                      <td className="num">
                        {b.count > 0 ? <Badge kind="warn">{b.count}</Badge> : b.count}
                      </td>
                      <td className="num">{money(b.amount)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
              <div className="muted" style={{ fontSize: 12, margin: "10px 0 6px" }}>
                Reconciliation: {v.scannedTransactions} in scope = {v.rolledTransactions} rolled up
                {" + "}{v.excludedCount} excluded.
                {identityHolds ? " ✓" : " — identity does not hold; do not quote this roll-up."}
              </div>
              <table>
                <tbody>
                  {sideExcluded.map((b) => (
                    <tr key={b.reason}>
                      <td>
                        {b.reason}
                        <InfoDot title={`${b.reason} (${b.scope})`} text={b.label} />
                      </td>
                      <td className="num">
                        {b.count > 0 ? <Badge kind="">{b.count}</Badge> : b.count}
                      </td>
                      <td className="num">{money(b.amount)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
              <div className="muted" style={{ fontSize: 12, marginTop: 10 }}>{v.population}</div>
            </Card>
          </div>

          <Card
            title="Provenance — which system and artifact each quoted figure came from"
            sub="Every number on this screen traces to one of these rows of record. None of them is re-derived here."
          >
            <table>
              <thead>
                <tr><th>System</th><th>Artifact</th><th>What is quoted</th></tr>
              </thead>
              <tbody>
                {v.sources.map((s) => (
                  <tr key={`${s.system}:${s.artifact}`}>
                    <td className="mono">{s.system}</td>
                    <td className="mono">{s.artifact}</td>
                    <td>{s.version}</td>
                  </tr>
                ))}
              </tbody>
            </table>
            <div className="muted" style={{ fontSize: 12, marginTop: 10 }}>
              Quote the <span className="mono">{v.authoritativeFamily}</span> family as the figure of
              record. Roll-up cap: {v.maxTransactions} deals per run — a wider scope is refused
              rather than fanned out unbounded.
            </div>
          </Card>

          <div style={{
            marginTop: 4, padding: "8px 12px", fontSize: 12, lineHeight: 1.5,
            borderLeft: "3px solid var(--det)", borderRadius: 6, background: "var(--det-soft)",
          }}>
            {v.note} Computed {fmt.dateTime(v.computedAt)}.
          </div>
        </>
      )}
    </div>
  );
}
