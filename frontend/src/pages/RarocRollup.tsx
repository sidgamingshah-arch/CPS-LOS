/**
 * RAROC roll-ups — FACILITY → TRANSACTION → CIF → GROUP.
 *
 * A DETERMINISTIC screen, not an AI overlay. Nothing here is drafted, suggested or scored: every
 * figure on the page is QUOTED verbatim from the service that owns it (the server sums the
 * additive measures and takes the stated weighted means). There is no second RAROC implementation
 * behind this surface, and the browser re-derives no figure.
 *
 * Three things the screen states rather than implies:
 *
 *  1. THE HEADLINE IS THE AGGREGATE OF RECORD (RAROC · at origination). risk-service publishes two
 *     deterministic pricing views: the deal's authoritative aggregate, and an additive per-facility
 *     breakdown (RAROC · granular) whose sum risk-service explicitly says need not equal that
 *     aggregate. The of-record column is the headline and the granular column sits beside it,
 *     labelled as the build-up, with the reconciliation delta shown.
 *  2. ADDITIVE MEASURES SUM EXACTLY up the ladder, so the four level totals are the same figure.
 *     The page re-checks that identity on the wire payload — and says it is a BROWSER check
 *     ("RECONCILES · CHECKED IN BROWSER" / "LEVELS DISAGREE · DO NOT QUOTE"), never a server status.
 *  3. THE FAMILIES HAVE DIFFERENT GRANULARITY. Sanctioned / utilised / available are
 *     facility-granular; the of-record aggregate, booked EAD / RWA / capital and RAROC · actual are
 *     held one row per DEAL, so they are blank on a facility row. Nothing is pro-rated down a level
 *     its source of record does not hold it at.
 *
 * Every run is stamped into the audit trail as a report run by the signed-in actor, so the page
 * never fetches on arrival: the scope is an explicit act. The scope pickers default from the
 * active deal (or counterparty) and list only what the booked book holds — no free text.
 */
import { useMemo, useState, type ReactNode } from "react";
import {
  fmt, portfolio, rarocRollup,
  type RarocExcludedBucket, type RarocGradeBand, type RarocLevelSummary, type RarocQuotedSource,
  type RarocRollupNode, type RarocRollupView,
} from "../api";
import { useApp } from "../app-context";
import {
  AsyncState, Badge, Button, Card, type Col, DataTable, DeterministicBadge, EmptyState, Field, GradeBadge,
  InfoDot, NavLink, Notice, PageHeader, Select, Stat, StatGrid, StatusChip, SubjectLink, TableScroll, useAsync,
  useDeals,
} from "../ui";

type Output = "DETAILED" | "SUMMARY";

const OUTPUTS: { code: Output; label: string }[] = [
  { code: "DETAILED", label: "Detailed — every node on the ladder" },
  { code: "SUMMARY", label: "Summary — level totals only" },
];

const LEVEL_LABEL: Record<string, string> = {
  FACILITY: "Facility",
  TRANSACTION: "Transaction (deal)",
  CIF: "CIF (counterparty)",
  GROUP: "Group",
};

/**
 * The roll-up is a CROSS-CURRENCY aggregate (booked EAD is merged regardless of currency, and the
 * ledger figures are platform base currency — `currencyBasis`), so money is rendered WITHOUT a
 * currency symbol: fmt.money with an empty code scales the figure and prints no currency.
 * Labelling it as one currency would be false (contract §8.6).
 */
const money = (v: number | null | undefined) =>
  v == null ? <span className="muted">—</span> : fmt.money(v, "");

const pct = (v: number | null | undefined, dp = 2) =>
  v == null ? <span className="muted">—</span> : fmt.pct(v, dp);

/** Signed basis-point delta — the natural unit for a RAROC gap; the sign reads through .up/.down. */
const bps = (v: number | null | undefined) => {
  if (v == null) return <span className="muted">—</span>;
  const text = (v >= 0 ? "+" : "") + (v * 10000).toFixed(0) + " bps";
  return <span className={`nowrap${v > 0 ? " up" : v < 0 ? " down" : ""}`}>{text}</span>;
};

/** How a ratio was obtained — QUOTED at a leaf, a named weighted mean above it. Never a recompute. */
function basisBadge(basis: string) {
  if (basis === "QUOTED") return <Badge kind="info">QUOTED</Badge>;
  if (basis === "NO_WEIGHT") return <Badge kind="warn">NO WEIGHT</Badge>;
  return <Badge>WEIGHTED MEAN</Badge>;
}

type FlatRow = { node: RarocRollupNode; depth: number; key: string; hasKids: boolean; firstDeal?: string };

/**
 * Tree-path key, NOT `level:nodeRef`. The same obligor can legitimately appear under two GROUP
 * subtrees (groupRef is snapshotted per exposure row at registration, so one deal booked before
 * group tagging and one after put the CIF in two places). A level+ref key would then collide:
 * duplicate React keys, and expanding one node would expand both.
 */
const pathKey = (parentKey: string, n: RarocRollupNode) => `${parentKey}/${n.level}:${n.nodeRef}`;

/** The first deal (TRANSACTION) beneath a node — Customer-360 is opened on a deal of the CIF. */
function firstDealOf(n: RarocRollupNode): string | undefined {
  if (n.level === "TRANSACTION") return n.nodeRef;
  for (const c of n.children ?? []) {
    const d = firstDealOf(c);
    if (d) return d;
  }
  return undefined;
}

function flatten(nodes: RarocRollupNode[], open: Set<string>, parentKey = "", depth = 0, out: FlatRow[] = []) {
  for (const n of nodes) {
    const key = pathKey(parentKey, n);
    const hasKids = (n.children?.length ?? 0) > 0;
    out.push({ node: n, depth, key, hasKids, firstDeal: n.level === "CIF" ? firstDealOf(n) : undefined });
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

/** The node's identity, linked to the screen that resolves it (contract §13.1). */
function NodeLinks({ row }: { row: FlatRow }) {
  const n = row.node;
  if (n.level === "GROUP") {
    // An ungrouped counterparty is its own one-member "group" keyed by its CIF (the exposure row
    // snapshots groupRef = counterpartyRef): there is no group record to open.
    const solo = (n.children?.length ?? 0) === 1 && n.children[0].nodeRef === n.nodeRef;
    if (solo) return <span className="nowrap"><span className="ref">{n.label}</span> <span className="small muted">(no group)</span></span>;
    return <SubjectLink type="Group" id={n.nodeRef} label={n.label} title={`Open group ${n.nodeRef} on Borrower Groups`} />;
  }
  if (n.level === "CIF") {
    return (
      <>
        <SubjectLink type="Counterparty" id={n.nodeRef} label={n.label} title={`Open ${n.label} on Counterparties`} />
        {row.firstDeal && (
          <>
            {" · "}
            <NavLink to="customer360" deal={row.firstDeal} opts={{ cp: n.nodeRef }}
              title={`Open Customer-360 for ${n.label} (on ${row.firstDeal})`}>Customer-360</NavLink>
          </>
        )}
      </>
    );
  }
  if (n.level === "TRANSACTION") {
    return (
      <>
        <SubjectLink type="Application" id={n.nodeRef} label={n.label} title={`Open ${n.nodeRef} in the Deal Workspace`} />
        {" · "}
        <NavLink to="companyrating" deal={n.nodeRef} title={`Open the Company Rating document for ${n.nodeRef}`}>Company Rating</NavLink>
      </>
    );
  }
  if (n.level === "FACILITY") {
    return <SubjectLink type="Facility" id={n.nodeRef} label={n.label} deal={n.parentRef} title={`Open ${n.nodeRef} in the Deal Workspace`} />;
  }
  return <span className="ref">{n.label}</span>;
}

type BookRow = { applicationReference?: string; counterpartyRef?: string; counterpartyName?: string; groupRef?: string };

export default function RarocRollup() {
  const ctx = useApp();
  const { actor } = ctx;
  const { deals } = useDeals();
  // undefined = follow the context default; "" = the human cleared it. Never seeded from ctx.ref
  // (contract §2.1): the default is DERIVED below, so a deal switch elsewhere follows through.
  const [groupPick, setGroupPick] = useState<string | undefined>(undefined);
  const [cpPick, setCpPick] = useState<string | undefined>(undefined);
  const [dealPick, setDealPick] = useState<string | undefined>(undefined);
  const [output, setOutput] = useState<Output>("DETAILED");
  const [applied, setApplied] = useState({ groupRef: "", counterpartyRef: "", reference: "", submitted: false });
  const [open, setOpen] = useState<Set<string>>(new Set());

  // The roll-up filters on the exposure row's own snapshotted refs, so the pickers list exactly
  // the groups / CIFs / deals the booked book holds — a value that cannot match is never offered.
  const book = useAsync<BookRow[]>(() => portfolio.exposures(), []);
  const bookRows = book.data ?? [];
  const statusOf = useMemo(() => new Map<string, string>((deals ?? []).map((d: any) => [d.reference, d.status])), [deals]);
  const bookedDeals = useMemo(() => new Set(bookRows.map((r) => r.applicationReference).filter(Boolean) as string[]), [bookRows]);
  const bookedCps = useMemo(() => new Set(bookRows.map((r) => r.counterpartyRef).filter(Boolean) as string[]), [bookRows]);

  const dealDefault = ctx.ref && bookedDeals.has(ctx.ref) ? ctx.ref : "";
  const cpDefault = !dealDefault && ctx.cp && bookedCps.has(ctx.cp) ? ctx.cp : "";
  const groupRef = groupPick ?? "";
  const counterpartyRef = cpPick ?? cpDefault;
  const reference = dealPick ?? dealDefault;

  const groupOptions = useMemo(() => {
    const m = new Map<string, string>();
    for (const r of bookRows) {
      if (!r.groupRef || m.has(r.groupRef)) continue;
      m.set(r.groupRef, r.groupRef === r.counterpartyRef ? `${r.groupRef} · ${r.counterpartyName ?? ""} (no group)` : r.groupRef);
    }
    return [...m.entries()].sort((a, b) => a[0].localeCompare(b[0])).map(([code, label]) => ({ code, label }));
  }, [bookRows]);
  const cpOptions = useMemo(() => {
    const m = new Map<string, string>();
    for (const r of bookRows) {
      if (!r.counterpartyRef || m.has(r.counterpartyRef)) continue;
      if (groupRef && r.groupRef !== groupRef) continue;
      m.set(r.counterpartyRef, `${r.counterpartyName ?? r.counterpartyRef} · ${r.counterpartyRef}`);
    }
    return [...m.entries()].sort((a, b) => a[1].localeCompare(b[1])).map(([code, label]) => ({ code, label }));
  }, [bookRows, groupRef]);
  const dealOptions = useMemo(() => {
    const m = new Map<string, string>();
    for (const r of bookRows) {
      const ref = r.applicationReference;
      if (!ref || m.has(ref)) continue;
      if (groupRef && r.groupRef !== groupRef) continue;
      if (counterpartyRef && r.counterpartyRef !== counterpartyRef) continue;
      const status = statusOf.get(ref);
      m.set(ref, [ref, r.counterpartyName, status].filter(Boolean).join(" · "));
    }
    const recent = new Map(ctx.recentDeals.map((r, i) => [r, i]));
    return [...m.entries()]
      .sort((a, b) => (recent.get(a[0]) ?? 99) - (recent.get(b[0]) ?? 99) || a[0].localeCompare(b[0]))
      .map(([code, label]) => ({ code, label }));
  }, [bookRows, groupRef, counterpartyRef, statusOf, ctx.recentDeals]);

  const rollup = useAsync<RarocRollupView | null>(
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

  const scoped = !!(groupRef || counterpartyRef || reference);
  const appliedScoped = !!(applied.groupRef || applied.counterpartyRef || applied.reference);
  const apply = () => setApplied({ groupRef, counterpartyRef, reference, submitted: true });
  const wholeBook = () => setApplied({ groupRef: "", counterpartyRef: "", reference: "", submitted: true });
  const clear = () => {
    setGroupPick("");
    setCpPick("");
    setDealPick("");
    setApplied({ groupRef: "", counterpartyRef: "", reference: "", submitted: false });
  };

  // The roll-up's own reconciliation identity, re-checked in the BROWSER on the wire payload:
  // every parent is the exact sum of its children, so all four level totals must be the same
  // additive figure. It is labelled as a browser check, never as a server status (critic 29).
  const reconcileOf = (v: RarocRollupView): boolean | null => {
    if (v.levels.length === 0) return null;
    const eq = (a: number, b: number) => Math.abs(a - b) < 0.005;
    const first = v.levels[0].projected;
    return v.levels.every((l) =>
      eq(l.projected.ead, first.ead) && eq(l.projected.rwa, first.rwa)
      && eq(l.projected.capitalCharge, first.capitalCharge)
      && eq(l.projected.expectedLoss, first.expectedLoss));
  };
  const IDENTITY = "Identity checked in the browser on the response: granular EAD, RWA, capital charge and expected loss are equal at the facility, transaction, CIF and group levels (every parent is the exact sum of its children).";

  const levelCols: Col<RarocLevelSummary>[] = [
    { key: "level", header: "Level", render: (l) => <strong className="nowrap">{LEVEL_LABEL[l.level] ?? l.level}</strong>, value: (l) => l.level },
    { key: "nodes", header: "Nodes", align: "right", value: (l) => l.nodeCount },
    { key: "orEad", header: "EAD of record", align: "right", render: (l) => money(l.ofRecord?.ead), value: (l) => l.ofRecord?.ead ?? 0 },
    { key: "orRwa", header: "RWA of record", align: "right", render: (l) => money(l.ofRecord?.rwa), value: (l) => l.ofRecord?.rwa ?? 0 },
    {
      key: "orRaroc", header: "RAROC · at origination", align: "right",
      render: (l) => <span className="nowrap">{pct(l.ofRecord?.raroc)} {l.ofRecord && basisBadge(l.ofRecord.rarocBasis)}</span>,
      value: (l) => l.ofRecord?.raroc ?? 0,
    },
    { key: "grEad", header: "EAD · granular", align: "right", render: (l) => money(l.projected.ead), value: (l) => l.projected.ead },
    {
      key: "grRaroc", header: "RAROC · granular", align: "right",
      render: (l) => <span className="nowrap">{pct(l.projected.raroc)} {basisBadge(l.projected.rarocBasis)}</span>,
      value: (l) => l.projected.raroc,
    },
    { key: "dGr", header: "Δ origination vs granular", align: "right", render: (l) => bps(l.ofRecord?.rarocDeltaVsGranular), value: (l) => l.ofRecord?.rarocDeltaVsGranular ?? 0 },
    { key: "sanc", header: "Sanctioned", align: "right", render: (l) => money(l.existing.sanctioned), value: (l) => l.existing.sanctioned },
    { key: "util", header: "Utilised", align: "right", render: (l) => money(l.existing.utilised), value: (l) => l.existing.utilised },
    { key: "bEad", header: "Booked EAD", align: "right", render: (l) => money(l.existing.bookedEad), value: (l) => l.existing.bookedEad ?? 0 },
    { key: "bRwa", header: "Booked RWA", align: "right", render: (l) => money(l.existing.bookedRwa), value: (l) => l.existing.bookedRwa ?? 0 },
    { key: "act", header: "RAROC · actual", align: "right", render: (l) => pct(l.existing.actualRaroc), value: (l) => l.existing.actualRaroc ?? 0 },
    { key: "dAct", header: "Δ actual vs origination", align: "right", render: (l) => bps(l.variance.rarocDelta), value: (l) => l.variance.rarocDelta ?? 0 },
  ];

  const bandCols: Col<RarocGradeBand>[] = [
    { key: "grade", header: "Grade", render: (b) => <GradeBadge grade={b.grade} />, value: (b) => b.grade },
    { key: "n", header: "Deals", align: "right", value: (b) => b.transactionCount },
    { key: "ead", header: "EAD of record", align: "right", render: (b) => money(b.ofRecordEad), value: (b) => b.ofRecordEad },
    { key: "or", header: "RAROC · at origination", align: "right", render: (b) => pct(b.ofRecordRaroc), value: (b) => b.ofRecordRaroc },
    { key: "gr", header: "RAROC · granular", align: "right", render: (b) => pct(b.granularRaroc), value: (b) => b.granularRaroc },
    { key: "bead", header: "Booked EAD", align: "right", render: (b) => money(b.bookedEad), value: (b) => b.bookedEad ?? 0 },
    { key: "act", header: "RAROC · actual", align: "right", render: (b) => pct(b.actualRaroc), value: (b) => b.actualRaroc ?? 0 },
  ];

  const bucketCols = (withScope: boolean): Col<RarocExcludedBucket>[] => [
    {
      key: "reason", header: "Bucket", sortable: false,
      render: (b) => <span className="nowrap"><span className="mono">{b.reason}</span><InfoDot title={withScope ? `${b.reason} (${b.scope})` : b.reason} text={b.label} /></span>,
      value: (b) => b.reason,
    },
    { key: "count", header: "Count", align: "right", render: (b) => (b.count > 0 ? <Badge kind={withScope ? "" : "warn"}>{b.count}</Badge> : b.count), value: (b) => b.count },
    { key: "amount", header: "Amount", align: "right", render: (b) => money(b.amount), value: (b) => b.amount },
  ];

  const sourceCols: Col<RarocQuotedSource>[] = [
    { key: "system", header: "System", render: (s) => <span className="mono">{s.system}</span>, value: (s) => s.system },
    { key: "artifact", header: "Artifact", render: (s) => <span className="mono">{s.artifact}</span>, value: (s) => s.artifact },
    { key: "version", header: "What is quoted", render: (s) => s.version ?? <span className="muted">—</span>, value: (s) => s.version ?? "" },
  ];

  const familiesInfo: ReactNode = (
    <>
      <strong>RAROC · at origination</strong> is each deal&apos;s own authoritative PricingResult +
      CapitalResult, quoted verbatim and summed from the transaction upward — the figure of record to
      quote. <strong>RAROC · granular</strong> is risk-service&apos;s additive per-facility breakdown:
      also deterministic, but risk-service states its sum need not equal the deal aggregate, so it is
      the facility-level build-up, not the figure of record — the gap is shown, not hidden.
      <strong> RAROC · actual</strong> comes from this book&apos;s booked exposure and RAROC-tracking
      rows plus limit-service&apos;s utilisation ledger. If an upstream cannot be read the roll-up
      returns 502 rather than a zero, because an empty roll-up must never look like a book with no RAROC.
    </>
  );

  return (
    <div className="stack">
      <PageHeader
        lanes={["det"]}
        laneLabels={{ det: "DETERMINISTIC · QUOTED" }}
        context={
          <div className="form-grid">
            <Field label="Group" hint="blank = every group">
              <Select value={groupRef} onChange={(v) => { setGroupPick(v); setCpPick(""); setDealPick(""); }}
                options={groupOptions} placeholder="All groups" autoSingle={false} ariaLabel="Group scope"
                disabled={book.loading && !book.data} />
            </Field>
            <Field label="Counterparty (CIF)" hint="blank = every counterparty">
              <Select value={counterpartyRef} onChange={(v) => { setCpPick(v); setDealPick(""); }}
                options={cpOptions} placeholder="All counterparties" autoSingle={false} ariaLabel="Counterparty scope"
                disabled={book.loading && !book.data} />
            </Field>
            <Field label="Deal" hint={dealDefault && dealPick === undefined ? "the active deal" : "blank = every deal"}>
              <Select value={reference} onChange={setDealPick} options={dealOptions} placeholder="All deals"
                autoSingle={false} ariaLabel="Deal scope" disabled={book.loading && !book.data} />
            </Field>
            <Field label="Output">
              <Select value={output} onChange={(o) => setOutput(o as Output)} autoSingle={false} options={OUTPUTS} ariaLabel="Output shape" />
            </Field>
          </div>
        }
        actions={
          <>
            <Button onClick={apply} disabled={!scoped}>Apply scope</Button>
            {/* The whole book is a deliberate, separately-labelled act — two upstream reads per deal, capped server-side. */}
            <Button kind="subtle" onClick={wholeBook} disabled={scoped}>Roll up the whole book</Button>
            <Button kind="ghost" onClick={clear} disabled={!scoped && !applied.submitted}>Clear scope</Button>
          </>
        }
        status={
          <span className="row gap-6">
            <Badge kind="info">QUOTED · NOT RECOMPUTED</Badge>
            <span className="small muted nowrap">
              Which RAROC to quote
              <InfoDot title="Where each figure comes from — and which one to quote" text={familiesInfo} />
            </span>
          </span>
        }
      />

      {book.error && (
        <Notice kind="warn" title="Scope pickers unavailable">
          The booked book could not be read ({book.error}), so the group, counterparty and deal pickers
          are empty. Rolling up the whole book still works.
        </Notice>
      )}

      {!applied.submitted ? (
        <EmptyState
          title="Nothing rolled up yet"
          sub={`Pick a group, counterparty or deal and press Apply scope${dealDefault ? ` (the active deal ${dealDefault} is preselected)` : ""}. An unscoped run rolls up every booked deal — two upstream reads each, refused above the server's cap — so it is the separate 'Roll up the whole book' action, and every run is recorded in the audit trail under your name.`}
        />
      ) : (
        <AsyncState q={rollup} what="the RAROC roll-up">
          {(v) => {
            if (!v) return null;
            const reconciles = reconcileOf(v);
            const group = v.levels.find((l) => l.level === "GROUP");
            const rollupExcluded = (v.excluded ?? []).filter((b) => b.scope === "ROLLUP");
            const sideExcluded = (v.excluded ?? []).filter((b) => b.scope !== "ROLLUP");
            const identityHolds = v.scannedTransactions === v.rolledTransactions + v.excludedCount;
            const rows = flatten(v.tree, open);
            const scopeLabel = [v.groupRef, v.counterpartyRef, v.reference].filter(Boolean).join(" · ") || "whole booked book";
            return (
              <>
                <div className="row gap-6">
                  <Badge kind="info">{`Scope: ${scopeLabel}`}</Badge>
                  {reconciles === true && (
                    <StatusChip status="RECONCILES" label="RECONCILES · CHECKED IN BROWSER" title={IDENTITY} />
                  )}
                  {reconciles === false && (
                    <StatusChip status="DOES_NOT_RECONCILE" label="LEVELS DISAGREE · DO NOT QUOTE" title={IDENTITY} />
                  )}
                  <Button kind="subtle" size="sm" onClick={() => rollup.reload()}>Refresh</Button>
                  {appliedScoped && <span className="small muted">Scoped run — the pickers above still list the whole book.</span>}
                </div>

                <StatGrid>
                  <Stat label="Transactions rolled up" value={String(v.rolledTransactions)}
                    delta={`${v.scannedTransactions} in scope · ${v.excludedCount} excluded`} />
                  <Stat label="Facility leaves" value={String(v.rolledFacilities)}
                    delta={`${v.ladder.length} ladder levels`} />
                  <Stat label="RAROC · at origination (capital-weighted)"
                    value={group?.ofRecord ? fmt.pct(group.ofRecord.raroc, 2) : "—"}
                    delta={group?.ofRecord
                      ? `hurdle ${fmt.pct(group.ofRecord.hurdleRaroc, 2)} · ${group.ofRecord.belowHurdleTransactions} deal(s) below hurdle`
                      : ""}
                    tone={group?.ofRecord && group.ofRecord.belowHurdleTransactions > 0 ? "warn" : undefined} />
                  <Stat label="RAROC · actual"
                    value={group?.existing.actualRaroc != null ? fmt.pct(group.existing.actualRaroc, 2) : "—"}
                    delta={group?.variance.rarocDelta != null
                      ? `${(group.variance.rarocDelta >= 0 ? "+" : "") + (group.variance.rarocDelta * 10000).toFixed(0)} bps vs at origination`
                      : "no tracked actual yet"}
                    tone={group?.variance.rarocDelta != null && group.variance.rarocDelta < 0 ? "bad" : undefined} />
                </StatGrid>

                <Card
                  title="Level totals"
                  sub="Every parent is the exact sum of its children, so the additive totals are the SAME figure at all four levels; only the node count changes. The of-record aggregate, booked EAD / RWA / capital and RAROC · actual are held per DEAL, so the facility level reports them as not held (—) rather than attributing them down."
                  right={<DeterministicBadge label="OF RECORD · QUOTED" />}
                >
                  <DataTable minimal id="rarocrollup.levels" columns={levelCols} rows={[...v.levels].reverse()} rowKey={(l) => l.level} />
                  {(group?.variance.note || group?.ofRecord) && (
                    <p className="small muted mt-8">
                      {group?.variance.note}
                      {group?.ofRecord && <InfoDot title="Why Δ origination vs granular is expected to be non-zero" text={group.ofRecord.note} />}
                    </p>
                  )}
                </Card>

                {v.output === "DETAILED" && (
                  <Card
                    title="The ladder"
                    sub="Group → CIF → transaction → facility. Expand a row to see beneath it. Each node links to the screen that holds it; a transaction row also carries the deal's own authoritative aggregate, quoted verbatim."
                    right={v.tree.length > 0 ? (
                      <span className="row gap-6">
                        <Button kind="subtle" size="sm" onClick={() => setOpen(new Set(collectKeys(v.tree)))}>Expand all</Button>
                        <Button kind="subtle" size="sm" onClick={() => setOpen(new Set())}>Collapse all</Button>
                      </span>
                    ) : undefined}
                  >
                    {v.tree.length === 0
                      ? <Notice kind="info" title="Nothing to roll up">No booked exposure in scope carries a quotable pricing result with a per-facility breakdown. The excluded buckets below say exactly why.</Notice>
                      : (
                        <TableScroll>
                          {/* ui-contract: allow raw-table — the RAROC roll-up ladder is a tree table (contract §8.1 b) */}
                          <table>
                            <thead>
                              <tr>
                                <th aria-label="Expand" />
                                <th>Node</th>
                                <th>Level</th>
                                <th>Grade</th>
                                <th className="num">EAD of record</th>
                                <th className="num">RAROC · at origination</th>
                                <th className="num">EAD · granular</th>
                                <th className="num">RWA · granular</th>
                                <th className="num">Capital charge · granular</th>
                                <th className="num">RAROC · granular</th>
                                <th className="num">Sanctioned</th>
                                <th className="num">Utilised</th>
                                <th className="num">Booked EAD</th>
                                <th className="num">RAROC · actual</th>
                                <th className="num">Δ actual vs origination</th>
                              </tr>
                            </thead>
                            <tbody>
                              {rows.map((row) => {
                                const { node: n, depth, key, hasKids } = row;
                                const isOpen = open.has(key);
                                return (
                                  <tr key={key}>
                                    <td>
                                      {hasKids && (
                                        <Button kind="subtle" size="sm"
                                          ariaLabel={(isOpen ? "Collapse " : "Expand ") + n.label}
                                          onClick={() => setOpen((prev) => {
                                            const next = new Set(prev);
                                            if (next.has(key)) next.delete(key); else next.add(key);
                                            return next;
                                          })}
                                        >{isOpen ? "−" : "+"}</Button>
                                      )}
                                    </td>
                                    {/* ui-contract: allow inline-style — data-driven tree indentation (node depth) */}
                                    <td className="nowrap" style={{ paddingLeft: 8 + depth * 18 }}>
                                      <NodeLinks row={row} />
                                      {n.dealQuoted && (
                                        <InfoDot
                                          title={`${n.nodeRef} — quoted authoritative aggregate`}
                                          text={
                                            <>
                                              risk-service of record: grade {n.dealQuoted.grade}, PD{" "}
                                              {fmt.pct(n.dealQuoted.pd, 3)}, LGD {fmt.pct(n.dealQuoted.lgd, 1)},
                                              RWA {fmt.moneyFull(n.dealQuoted.capitalRwa, "")}, capital required{" "}
                                              {fmt.moneyFull(n.dealQuoted.capitalRequired, "")}, recommended rate{" "}
                                              {fmt.pct(n.dealQuoted.recommendedRate, 2)}, RAROC · at origination{" "}
                                              {fmt.pct(n.dealQuoted.raroc, 2)} vs hurdle{" "}
                                              {fmt.pct(n.dealQuoted.hurdleRaroc, 2)} ({n.dealQuoted.belowHurdle ? "below hurdle" : "meets hurdle"}).
                                              Booked in this book: EAD {fmt.moneyFull(n.dealQuoted.bookedEad, "")}, RWA{" "}
                                              {fmt.moneyFull(n.dealQuoted.bookedRwa, "")}. {n.dealQuoted.note}
                                            </>
                                          }
                                        />
                                      )}
                                    </td>
                                    <td><Badge kind={n.level === "FACILITY" ? "" : "info"}>{n.level}</Badge></td>
                                    <td><GradeBadge grade={n.grade ?? undefined} /></td>
                                    <td className="num">{money(n.ofRecord?.ead)}</td>
                                    <td className="num">{pct(n.ofRecord?.raroc)}</td>
                                    <td className="num">{money(n.projected.ead)}</td>
                                    <td className="num">{money(n.projected.rwa)}</td>
                                    <td className="num">{money(n.projected.capitalCharge)}</td>
                                    <td className="num nowrap">
                                      {pct(n.projected.raroc)}
                                      {n.projected.belowHurdleFacilities > 0 && (
                                        <> <Badge kind="warn">{`${n.projected.belowHurdleFacilities} below hurdle`}</Badge></>
                                      )}
                                    </td>
                                    <td className="num">
                                      {n.existing.utilisationCoveredFacilities === 0
                                        ? <span className="muted nowrap" title="No usable limit node — never imputed">no ledger</span>
                                        : money(n.existing.sanctioned)}
                                    </td>
                                    <td className="num" title={`Ledger balance used: ${n.existing.utilisationBasis}`}>
                                      {n.existing.utilisationCoveredFacilities === 0 ? <span className="muted">—</span> : money(n.existing.utilised)}
                                    </td>
                                    <td className="num" title={`${n.existing.granularityNote} [currencyBasis=${n.existing.currencyBasis}]`}>
                                      {money(n.existing.bookedEad)}
                                    </td>
                                    <td className="num">{pct(n.existing.actualRaroc)}</td>
                                    <td className="num">{bps(n.variance.rarocDelta)}</td>
                                  </tr>
                                );
                              })}
                            </tbody>
                          </table>
                        </TableScroll>
                      )}
                  </Card>
                )}

                <Card
                  title="RAROC by rating band"
                  sub="RAROC · at origination vs granular vs actual, ladder-ordered (AAA..D), occupied bands only. A grade off the master ladder cannot be banded — it is counted in the OFF_LADDER_GRADE bucket and still counts in every level total."
                >
                  <DataTable minimal id="rarocrollup.bands" columns={bandCols} rows={v.gradeBands ?? []} rowKey={(b) => b.grade}
                    empty={<Notice kind="info">No banded transactions in scope.</Notice>} />
                </Card>

                <Card
                  title="Population & excluded nodes"
                  sub="What the ladder rolled up, and what it deliberately could not — labelled and counted, never silently dropped."
                  right={identityHolds
                    ? <StatusChip status="RECONCILES" label="RECONCILES · CHECKED IN BROWSER" title="Checked in the browser: transactions in scope = rolled up + excluded." />
                    : <StatusChip status="DOES_NOT_RECONCILE" label="IDENTITY FAILS · DO NOT QUOTE" title="Checked in the browser: transactions in scope ≠ rolled up + excluded." />}
                >
                  <p className="small">
                    Booked deals in scope: <strong>{v.scannedTransactions}</strong> (booked EAD {money(v.scannedBookedEad)}) ={" "}
                    rolled up <strong>{v.rolledTransactions}</strong> (booked EAD {money(group?.existing.bookedEad)}) + excluded{" "}
                    <strong>{v.excludedCount}</strong>.
                  </p>
                  <DataTable minimal id="rarocrollup.excluded" columns={bucketCols(false)} rows={rollupExcluded} rowKey={(b) => `${b.scope}:${b.reason}`}
                    empty={<Notice kind="ok">No deal in scope was excluded from the roll-up.</Notice>} />
                  {sideExcluded.length > 0 && (
                    <>
                      <p className="small muted mt-12">Side buckets — counted beneath a node, not excluded from the ladder:</p>
                      <DataTable minimal id="rarocrollup.side" columns={bucketCols(true)} rows={sideExcluded} rowKey={(b) => `${b.scope}:${b.reason}`} />
                    </>
                  )}
                  <p className="small muted mt-8">{v.population}</p>
                </Card>

                <Card
                  title="Provenance"
                  sub="Which system and artifact each quoted figure came from. Every number on this screen traces to one of these rows of record; none is re-derived here."
                >
                  <DataTable minimal id="rarocrollup.sources" columns={sourceCols} rows={v.sources ?? []} rowKey={(s) => `${s.system}:${s.artifact}`} />
                  <p className="small muted mt-8">
                    Quote the <span className="mono">{v.authoritativeFamily}</span> family (RAROC · at origination) as
                    the figure of record. Roll-up cap: {v.maxTransactions} deals per run — a wider scope is refused
                    rather than fanned out unbounded.
                  </p>
                </Card>

                <Notice kind="info" lane="det" laneLabel="DETERMINISTIC · QUOTED">
                  {v.note} Amounts carry no currency: the roll-up merges currencies (ledger figures are
                  platform base currency, booked figures the node&apos;s own), so no single currency is stated.
                  Computed {fmt.dateTime(v.computedAt)}.
                </Notice>
              </>
            );
          }}
        </AsyncState>
      )}
    </div>
  );
}
