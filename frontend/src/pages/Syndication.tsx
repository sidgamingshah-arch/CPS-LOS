/**
 * Syndication agency desk — the mechanics on top of syndicate participation capture.
 *
 *   1. Syndicate book — lenders with commitment, share, funded-to-date, undrawn.
 *   2. Fee waterfall — arrangement / underwriting / agency to the lead/agent;
 *      participation fee to each lender on its share.
 *   3. Agency reconciliation — allocate a funded drawdown pro-rata (idempotent).
 *   4. Participant feed — the canonical downstream statement per lender.
 *
 * Deterministic figures throughout — fees and allocations are computed, not drafted.
 */
import { fmt, syndication } from "../api";
import { useApp } from "../app-context";
import {
  Badge, Button, Card, type Col, DataTable, DegradedNotice, DeterministicBadge, EmptyState, ErrorState, LoadingState,
  NavLink, Notice, PageHeader, RefusalNotice, RequireDeal, Stat, StatGrid, useAction, useAsync, useSyndicatedDeals,
} from "../ui";

export default function Syndication() {
  const synd = useSyndicatedDeals();
  return (
    <div className="grid">
      <PageHeader lanes={["human", "det"]} context="deal" dealFilter={synd.loading ? undefined : synd.filter} dealFilterLabel={synd.label} />
      {synd.error && (
        <DegradedNotice source="Syndicated-deal list" error={synd.error}>
          the picker cannot tell which deals are syndicated — the book below is read for the active deal as-is
        </DegradedNotice>
      )}
      {synd.loading ? <LoadingState label="Loading syndicated deals" /> : (
        <RequireDeal filter={synd.error ? undefined : synd.filter} filterLabel={synd.label}
          sub="Choose a syndicated deal in the Deal picker above. Set a deal's structure to SYNDICATION on Deal Structuring to make it one.">
          {(ref, deal) => <SyndicationBody key={ref} refId={ref} deal={deal} />}
        </RequireDeal>
      )}
      {!synd.loading && synd.refs.size === 0 && !synd.error && (
        <Notice kind="info">
          No deal is syndicated yet. Set a deal's structure to SYNDICATION and add LEAD_BANK and PARTICIPANT_LENDER participants
          on <NavLink to="structuring">Deal Structuring</NavLink>.
        </Notice>
      )}
    </div>
  );
}

function SyndicationBody({ refId, deal }: { refId: string; deal: any }) {
  const ctx = useApp();
  const { run, busy, refusal, refusalKind } = useAction();
  const book = useAsync(() => syndication.book(refId), [refId]);
  const ledger = useAsync(() => syndication.allocations(refId), [refId]);
  const b = book.data;
  const ccy: string = b?.currency || deal?.currency || "";

  const allocate = () => run((input) => syndication.allocate(refId, {
    drawdownRef: String(input?.drawdownRef ?? "").trim(),
    amount: parseFloat(String(input?.amount ?? "").replace(/[, ]/g, "")),
    currency: ccy || undefined,
  }, ctx.actor), {
    confirm: {
      title: "Allocate a funded drawdown",
      body: `The funded amount is allocated pro-rata to the lenders on their shares. Allocation is idempotent per drawdown reference. Currency: ${ccy || "not stated"}.`,
      confirmLabel: "Allocate drawdown",
      fields: [
        { name: "drawdownRef", label: "Drawdown reference", required: true, placeholder: "e.g. DRAW-3" },
        { name: "amount", label: `Funded amount${ccy ? ` (${ccy})` : ""}`, kind: "number", required: true, min: 0.01 },
      ],
    },
    success: (r: any) => (r?.reused ? "Drawdown already allocated (idempotent) — nothing changed" : "Drawdown allocated pro-rata"),
    reload: () => { book.reload(); ledger.reload(); },
  });

  const downloadFeed = () => run(async () => {
    const feed = await syndication.feed(refId);
    const blob = new Blob([JSON.stringify(feed, null, 2)], { type: "application/json" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `participant-feed-${refId}.json`;
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 60_000);
    return feed;
  }, { success: (f: any) => { const n = Number(f?.recordCount ?? 0); return `Participant feed downloaded (JSON) — ${n} lender line${n === 1 ? "" : "s"}`; } });

  if (book.loading && !b) return <LoadingState label="Loading the syndicate book" />;
  if (book.error && !b) return <ErrorState what="the syndicate book" error={book.error} status={book.errorStatus} onRetry={book.reload} />;
  if (!b) return null;

  const lenders: any[] = b.lenders || [];
  const lenderCols: Col<any>[] = [
    { key: "name", header: "Lender" },
    { key: "role", header: "Role", render: (l) => <Badge kind="info">{l.role === "LEAD_BANK" ? "LEAD / AGENT" : "PARTICIPANT"}</Badge>, value: (l) => l.role ?? "" },
    { key: "commitment", header: "Commitment", align: "right", nowrap: true, render: (l) => fmt.money(l.commitment, ccy), value: (l) => l.commitment ?? 0 },
    { key: "sharePct", header: "Share", align: "right", render: (l) => fmt.pct(l.sharePct), value: (l) => l.sharePct ?? 0 },
    { key: "fundedToDate", header: "Funded", align: "right", nowrap: true, render: (l) => fmt.money(l.fundedToDate, ccy), value: (l) => l.fundedToDate ?? 0 },
    { key: "undrawn", header: "Undrawn", align: "right", nowrap: true, render: (l) => fmt.money(l.undrawn, ccy), value: (l) => l.undrawn ?? 0 },
    { key: "arr", header: "Arrangement", align: "right", nowrap: true, render: (l) => (l.fees?.arrangementFee ? fmt.money(l.fees.arrangementFee, ccy) : "—"), value: (l) => l.fees?.arrangementFee ?? 0 },
    { key: "uw", header: "Underwriting", align: "right", nowrap: true, render: (l) => (l.fees?.underwritingFee ? fmt.money(l.fees.underwritingFee, ccy) : "—"), value: (l) => l.fees?.underwritingFee ?? 0 },
    { key: "agency", header: "Agency", align: "right", nowrap: true, render: (l) => (l.fees?.agencyFee ? fmt.money(l.fees.agencyFee, ccy) : "—"), value: (l) => l.fees?.agencyFee ?? 0 },
    { key: "particip", header: "Participation", align: "right", nowrap: true, render: (l) => fmt.money(l.fees?.participationFee, ccy), value: (l) => l.fees?.participationFee ?? 0 },
    { key: "total", header: "Total fee", align: "right", nowrap: true, render: (l) => <strong>{fmt.money(l.fees?.totalFee, ccy)}</strong>, value: (l) => l.fees?.totalFee ?? 0 },
  ];
  const ledgerCols: Col<any>[] = [
    { key: "drawdownRef", header: "Drawdown", nowrap: true, render: (a) => <span className="ref">{a.drawdownRef}</span> },
    { key: "participantName", header: "Lender" },
    { key: "sharePct", header: "Share", align: "right", render: (a) => fmt.pct(a.sharePct), value: (a) => a.sharePct ?? 0 },
    { key: "drawdownAmount", header: "Drawdown", align: "right", nowrap: true, render: (a) => fmt.money(a.drawdownAmount, a.currency || ccy), value: (a) => a.drawdownAmount ?? 0 },
    { key: "allocatedAmount", header: "Allocated", align: "right", nowrap: true, render: (a) => fmt.money(a.allocatedAmount, a.currency || ccy), value: (a) => a.allocatedAmount ?? 0 },
  ];

  return (
    <>
      <Card title="Syndicate book" sub={`${deal?.counterpartyName ? `Counterparty ${deal.counterpartyName} · ` : ""}participants and commitments are captured on Deal Structuring; shares and the fee waterfall are derived from them.`}
        right={<DeterministicBadge label="DETERMINISTIC · COMPUTED" />}>
        <div className="row">
          <Button busy={busy} onClick={allocate}>Allocate drawdown</Button>
          <Button kind="ghost" busy={busy} onClick={downloadFeed}>Download participant feed (JSON)</Button>
          <NavLink to="structuring" kind="chip">Deal Structuring →</NavLink>
          <NavLink to="syndicationim" kind="chip">Syndication IM →</NavLink>
          <NavLink to="exports" kind="chip">Downstream Exports →</NavLink>
        </div>
        {refusal && <RefusalNotice message={refusal} kind={refusalKind ?? undefined} />}
        <div className="mt-12">
          <StatGrid>
            <Stat label={`Facility (syndicated)${ccy ? ` · ${ccy}` : ""}`} value={fmt.money(b.facilityAmount, ccy)} />
            <Stat label="Total committed" value={fmt.money(b.totalCommitment, ccy)} />
            <Stat label="Total funded" value={fmt.money(b.totalFunded, ccy)} />
            <Stat label="Total fees" value={fmt.money(b.feeTotals?.totalFee, ccy)} />
          </StatGrid>
        </div>
        <div className="mt-12">
          <DataTable id={`synd-book-${refId}`} columns={lenderCols} rows={lenders} rowKey={(l) => String(l.participantId)}
            empty={<EmptyState glyph="◌" title="No lenders captured yet"
              sub="Add LEAD_BANK and PARTICIPANT_LENDER participants on Deal Structuring; the book, fee waterfall and reconciliation then appear here."
              action={<NavLink to="structuring" kind="chip">Open Deal Structuring →</NavLink>} />} />
        </div>
      </Card>

      <Card title="Agency reconciliation ledger" sub="Every funded drawdown allocated pro-rata to the lenders. Idempotent per drawdown reference."
        right={<DeterministicBadge />}>
        {ledger.error ? <ErrorState what="the reconciliation ledger" error={ledger.error} status={ledger.errorStatus} onRetry={ledger.reload} /> : (
          <DataTable id={`synd-ledger-${refId}`} columns={ledgerCols} rows={ledger.data ?? []} rowKey={(a) => String(a.id)}
            loading={ledger.loading && !ledger.data}
            empty={<EmptyState glyph="◌" title="No drawdown allocated yet" sub="Use Allocate drawdown once a drawdown is funded." />} />
        )}
      </Card>
    </>
  );
}
