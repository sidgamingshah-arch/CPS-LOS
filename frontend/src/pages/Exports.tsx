/**
 * Downstream canonical export feeds (ERM / Finance-GL / CPR / CRILC, plus the CRM, core-banking
 * and EDW write-backs other screens trigger), idempotent batches, examiner-retrievable. Symmetric
 * counterpart to connector ingestion — every write produces a versioned Envelope with a stable
 * idempotencyKey for the as-of day, and re-running the same day returns the existing batch.
 *
 * Every figure here is quoted verbatim from the batch the server persisted: the records are the
 * figures of record AS SENT (OF RECORD · OUTBOUND), never recomputed in the browser.
 */
import { useState } from "react";
import { exports as feeds, fmt } from "../api";
import { useApp } from "../app-context";
import {
  AsyncState, Badge, Button, Card, type Col, DataTable, DeterministicBadge, GradeBadge, KeyValue, NavLink,
  Notice, PageHeader, StatusChip, SubjectLink, ValueView, humanizeKey, plainText, useAction, useAsync, useFocus,
} from "../ui";

type ExportBatch = {
  id: number;
  destination: string;
  feedType: string;
  idempotencyKey: string;
  asOf: string;
  recordCount: number;
  status: string;
  generatedBy: string;
  createdAt: string;
  envelope?: {
    destination: string;
    feedType: string;
    idempotencyKey: string;
    payloadVersion: string;
    generatedAt: string;
    recordCount: number;
    records: any[];
  };
};

/** The feeds this screen generates; the rest (CRM, CORE_BANKING, EDW, …) are triggered elsewhere. */
const GENERATORS: { dest: string; label: string; fn: (actor: string) => Promise<ExportBatch> }[] = [
  { dest: "ERM", label: "ERM", fn: feeds.erm },
  { dest: "FINANCE_GL", label: "Finance/GL", fn: feeds.financeGl },
  { dest: "CPR", label: "CPR", fn: feeds.cpr },
  { dest: "CRILC", label: "CRILC", fn: feeds.crilc },
];

const IDEMPOTENT_HINT = "Returns the existing batch for the same as-of day — never a duplicate";

/** A destination is a neutral label (contract §3: an outbound system is not a governance lane). */
function DestBadge({ dest }: { dest?: string }) {
  return <Badge kind="info">{(dest || "—").replace(/_/g, " ")}</Badge>;
}

/** Batch status. GENERATED / DELIVERED are export-envelope states outside the shared vocabulary. */
function BatchStatus({ status }: { status?: string }) {
  const s = String(status || "").toUpperCase();
  // GENERATED = persisted and retrievable, awaiting pickup (info); DELIVERED = acknowledged (ok).
  if (s === "GENERATED") return <StatusChip status={s} tone="info" />;
  if (s === "DELIVERED") return <StatusChip status={s} tone="ok" />;
  return <StatusChip status={s} />;
}

/** Money only when the record states its currency (contract §8.4); otherwise the figure verbatim. */
function money(v: any, ccy?: string | null) {
  if (v == null || v === "") return <span className="muted">—</span>;
  if (!ccy) return <span title="The record does not state a currency">{plainNumber(v)}</span>;
  return fmt.money(Number(v), ccy);
}
function plainNumber(v: any): string {
  const n = Number(v);
  if (!Number.isFinite(n)) return String(v);
  return n.toLocaleString("en-US", { maximumFractionDigits: 2 });
}
const ratio = (v: any) => (v == null ? "—" : fmt.pct(Number(v), 2));
const cpLink = (ref?: string | null) => (ref ? <SubjectLink type="Counterparty" id={ref} /> : <span className="muted">—</span>);
const dealLink = (ref?: string | null) => (ref ? <SubjectLink type="Application" id={ref} deal={ref} /> : <span className="muted">—</span>);

/** Generic columns beyond this many fold into one "Other fields" column (never dropped). */
const MAX_GENERIC_COLS = 13;

/**
 * Per-destination record columns. A destination with no layout here (REGULATORY — no record type in
 * the export contract yet) gets one humanised column per field (the union over the batch's records,
 * raw key in the header title), values through ValueView compact and the sort / filter / CSV basis
 * through plainText — never JSON. Fields past MAX_GENERIC_COLS read in a final "Other fields" column.
 */
function recordColumns(dest: string, records: any[]): Col<any>[] {
  switch (dest) {
    case "ERM":
      return [
        { key: "obligorRef", header: "Counterparty", nowrap: true, render: (r) => cpLink(r.obligorRef) },
        { key: "name", header: "Name" },
        { key: "grade", header: "Grade of record", render: (r) => <GradeBadge grade={r.grade} /> },
        { key: "ead", header: "EAD", align: "right", nowrap: true, render: (r) => money(r.ead, r.currency), value: (r) => r.ead ?? 0 },
        { key: "rwa", header: "RWA", align: "right", nowrap: true, render: (r) => money(r.rwa, r.currency), value: (r) => r.rwa ?? 0 },
        { key: "capitalRequired", header: "Capital required", align: "right", nowrap: true, render: (r) => money(r.capitalRequired, r.currency), value: (r) => r.capitalRequired ?? 0 },
        { key: "eclStage", header: "ECL stage", render: (r) => <StatusChip status={r.eclStage} /> },
        { key: "ecl", header: "ECL", align: "right", nowrap: true, render: (r) => money(r.ecl, r.currency), value: (r) => r.ecl ?? 0 },
      ];
    case "FINANCE_GL":
      return [
        { key: "obligorRef", header: "Counterparty", nowrap: true, render: (r) => cpLink(r.obligorRef) },
        { key: "glAccount", header: "GL account", nowrap: true, render: (r) => <span className="ref">{r.glAccount}</span> },
        { key: "stage", header: "Stage", render: (r) => <StatusChip status={r.stage} /> },
        { key: "provisionAmount", header: "Provision", align: "right", nowrap: true, render: (r) => money(r.provisionAmount, r.currency), value: (r) => r.provisionAmount ?? 0 },
        { key: "policy", header: "Policy", render: (r) => <span className="ref">{r.policy}</span> },
        { key: "currency", header: "Currency" },
      ];
    case "CPR":
      return [
        { key: "dimension", header: "Dimension" },
        { key: "bucket", header: "Bucket", render: (r) => <span className="ref">{r.bucket}</span> },
        // The CPR line carries no currency field: the EAD is quoted as sent, unformatted.
        { key: "ead", header: "EAD (currency not stated)", align: "right", nowrap: true, render: (r) => money(r.ead, r.currency), value: (r) => r.ead ?? 0 },
        { key: "sharePct", header: "Share", align: "right", render: (r) => (r.sharePct != null ? `${r.sharePct}%` : "—"), value: (r) => r.sharePct ?? 0 },
      ];
    case "CRILC":
      return [
        { key: "borrowerRef", header: "Counterparty", nowrap: true, render: (r) => cpLink(r.borrowerRef) },
        { key: "name", header: "Name" },
        { key: "jurisdiction", header: "Jurisdiction", nowrap: true },
        { key: "aggregateExposure", header: "Aggregate exposure", align: "right", nowrap: true, render: (r) => money(r.aggregateExposure, r.currency), value: (r) => r.aggregateExposure ?? 0 },
        { key: "assetClassification", header: "Classification", render: (r) => <StatusChip status={r.assetClassification} /> },
        { key: "smaClass", header: "SMA", nowrap: true },
        { key: "maxDaysPastDue", header: "Max DPD", align: "right", value: (r) => r.maxDaysPastDue ?? 0 },
      ];
    case "EDW":
      return [
        { key: "applicationRef", header: "Deal", nowrap: true, render: (r) => dealLink(r.applicationRef) },
        { key: "obligorRef", header: "Counterparty", nowrap: true, render: (r) => cpLink(r.obligorRef) },
        { key: "segment", header: "Segment", nowrap: true },
        { key: "raroc", header: "RAROC", align: "right", render: (r) => ratio(r.raroc), value: (r) => r.raroc ?? 0 },
        { key: "hurdleRaroc", header: "Hurdle", align: "right", render: (r) => ratio(r.hurdleRaroc), value: (r) => r.hurdleRaroc ?? 0 },
        { key: "belowHurdle", header: "Hurdle test", render: (r) => r.belowHurdle == null ? <span className="muted">—</span>
            : <StatusChip status={r.belowHurdle ? "BELOW_HURDLE" : "MEETS_HURDLE"} />, value: (r) => (r.belowHurdle ? 1 : 0) },
        { key: "recommendedRate", header: "Rate", align: "right", render: (r) => ratio(r.recommendedRate), value: (r) => r.recommendedRate ?? 0 },
        { key: "ead", header: "EAD", align: "right", nowrap: true, render: (r) => money(r.ead, r.currency), value: (r) => r.ead ?? 0 },
        { key: "expectedLoss", header: "Expected loss", align: "right", nowrap: true, render: (r) => money(r.expectedLoss, r.currency), value: (r) => r.expectedLoss ?? 0 },
        { key: "capitalCharge", header: "Capital charge", align: "right", nowrap: true, render: (r) => money(r.capitalCharge, r.currency), value: (r) => r.capitalCharge ?? 0 },
      ];
    case "CRM":
      return [
        { key: "applicationRef", header: "Deal", nowrap: true, render: (r) => dealLink(r.applicationRef) },
        { key: "counterpartyName", header: "Counterparty", render: (r) => r.obligorRef ? <SubjectLink type="Counterparty" id={r.obligorRef} label={r.counterpartyName || r.obligorRef} /> : (r.counterpartyName || "—") },
        { key: "proposalVersion", header: "Proposal", align: "right", render: (r) => (r.proposalId != null ? `#${r.proposalId} v${r.proposalVersion ?? 1}` : "—") },
        { key: "decisionStatus", header: "Decision", render: (r) => <StatusChip status={r.decisionStatus} /> },
        { key: "decidedBy", header: "Decided by", render: (r) => r.decidedBy ? <span className="ref">{r.decidedBy}</span> : <span className="muted">—</span> },
        { key: "requiredAuthority", header: "Authority", render: (r) => <span className="ref">{r.requiredAuthority ?? "—"}</span> },
        { key: "grade", header: "Grade", render: (r) => <GradeBadge grade={r.grade} /> },
        { key: "amount", header: "Amount", align: "right", nowrap: true, render: (r) => money(r.amount, r.currency), value: (r) => r.amount ?? 0 },
      ];
    case "CORE_BANKING":
      return [
        { key: "lineRef", header: "Line", nowrap: true, render: (r) => <span className="ref">{r.lineRef}</span> },
        { key: "applicationRef", header: "Deal", nowrap: true, render: (r) => dealLink(r.applicationRef) },
        { key: "obligorRef", header: "Counterparty", nowrap: true, render: (r) => cpLink(r.obligorRef) },
        { key: "code", header: "Node", nowrap: true, render: (r) => <span className="ref">{r.code}</span> },
        { key: "level", header: "Level", align: "right", value: (r) => r.level ?? 0 },
        { key: "sanctionedAmount", header: "Sanctioned", align: "right", nowrap: true, render: (r) => money(r.sanctionedAmount, r.currency), value: (r) => r.sanctionedAmount ?? 0 },
        { key: "outstanding", header: "Outstanding", align: "right", nowrap: true, render: (r) => money(r.outstanding, r.currency), value: (r) => r.outstanding ?? 0 },
        { key: "status", header: "Status", render: (r) => <StatusChip status={r.status} /> },
        { key: "expiryDate", header: "Expiry", nowrap: true, render: (r) => fmt.date(r.expiryDate), value: (r) => r.expiryDate ?? "" },
      ];
    case "SYNDICATION":
      // Export.SyndicationParticipantLine — one statement line per participating lender.
      return [
        { key: "applicationRef", header: "Deal", nowrap: true, render: (r) => dealLink(r.applicationRef) },
        { key: "name", header: "Lender", render: (r) => <>{r.name || "—"}{r.participantRef && <><br /><small className="muted ref">{r.participantRef}</small></>}</> },
        { key: "role", header: "Role", render: (r) => <StatusChip status={r.role} /> },
        { key: "commitment", header: "Commitment", align: "right", nowrap: true, render: (r) => money(r.commitment, r.currency), value: (r) => r.commitment ?? 0 },
        // sharePct is participation in percentage points (DealParticipant.sharePct).
        { key: "sharePct", header: "Share", align: "right", render: (r) => (r.sharePct != null ? `${plainNumber(r.sharePct)}%` : "—"), value: (r) => r.sharePct ?? 0 },
        { key: "fundedToDate", header: "Funded to date", align: "right", nowrap: true, render: (r) => money(r.fundedToDate, r.currency), value: (r) => r.fundedToDate ?? 0 },
        { key: "undrawn", header: "Undrawn", align: "right", nowrap: true, render: (r) => money(r.undrawn, r.currency), value: (r) => r.undrawn ?? 0 },
        { key: "totalFees", header: "Fees", align: "right", nowrap: true, render: (r) => money(r.totalFees, r.currency), value: (r) => r.totalFees ?? 0 },
        { key: "currency", header: "Currency" },
      ];
    default: {
      const keys: string[] = [];
      for (const r of records) for (const k of Object.keys(r || {})) if (k !== "__row" && !keys.includes(k)) keys.push(k);
      const shown = keys.length > MAX_GENERIC_COLS + 1 ? keys.slice(0, MAX_GENERIC_COLS) : keys;
      const rest = keys.slice(shown.length);
      const cols: Col<any>[] = shown.map((k) => ({
        key: k, header: humanizeKey(k), title: k,
        align: records.some((r) => typeof r?.[k] === "number") ? "right" as const : undefined,
        render: (r: any) => <ValueView value={r[k]} compact k={k} />,
        value: (r: any) => (typeof r[k] === "number" ? r[k] : plainText(r[k], { full: true })),
      }));
      if (rest.length > 0) {
        const others = (r: any) => Object.fromEntries(rest.filter((k) => r[k] !== undefined).map((k) => [k, r[k]]));
        cols.push({
          key: "__other", header: `Other fields (${rest.length})`, title: rest.join(", "),
          render: (r: any) => <ValueView value={others(r)} compact />,
          value: (r: any) => plainText(others(r), { full: true }),
        });
      }
      return cols;
    }
  }
}

function BatchDetail({ id }: { id: number }) {
  const detail = useAsync<ExportBatch>(() => feeds.batch(id), [id]);
  return (
    <Card title={`Batch #${id} · envelope`} right={<DeterministicBadge label="OF RECORD · OUTBOUND" />}>
      <AsyncState q={detail} what={`export batch #${id}`} notFoundIsEmpty
        empty={{ title: `Record ${id} not found`, sub: "No export batch has this id. Pick one from the list above." }}>
        {(b) => {
          // Rows carry their position so a record with no natural key still has a stable row key.
          const records = (b.envelope?.records ?? []).map((r: any, i: number) => ({ ...r, __row: i }));
          return (
            <div className="stack">
              <KeyValue items={[
                ["Destination", <DestBadge dest={b.destination} />],
                ["Feed type", <span className="ref">{b.feedType}</span>],
                ["Payload version", b.envelope?.payloadVersion ?? "—"],
                ["As of", fmt.date(b.asOf)],
                ["Records", String(b.recordCount ?? records.length)],
                ["Idempotency key", <span className="ref">{b.idempotencyKey}</span>],
                ["Generated", <>{fmt.dateTime(b.envelope?.generatedAt ?? b.createdAt)} · <span className="ref">{b.generatedBy}</span></>],
                ["Status", <BatchStatus status={b.status} />],
              ]} />
              <DataTable
                id={`exports-records-${b.destination}`}
                columns={recordColumns(b.destination, records)}
                rows={records}
                rowKey={(r: any) => String(r.__row)}
                initialPageSize={25}
                empty={<Notice kind="info" title="This batch carries no records">
                  The feed was generated over an empty book for its as-of day — book exposures and run ECL first,
                  then generate the next day&apos;s batch.
                </Notice>}
              />
            </div>
          );
        }}
      </AsyncState>
    </Card>
  );
}

/** Exports page: downstream canonical export feeds, idempotent batches, examiner-retrievable. */
export default function Exports() {
  const { actor } = useApp();
  const [selectedId, setSelectedId] = useState<number | null>(null);
  const { run, busy } = useAction();
  const batches = useAsync<ExportBatch[]>(() => feeds.batches(), []);

  // Deep link: exports {focus batch:<id>} opens that batch.
  useFocus("batch", (v) => { const n = Number(v); if (Number.isFinite(n)) setSelectedId(n); });

  const generate = (g: (typeof GENERATORS)[number]) =>
    run(() => g.fn(actor), {
      // Idempotent per as-of day — no confirm needed (contract §7.2).
      success: (b) => `${g.label} feed — batch #${b.id} · ${b.recordCount} record(s) (same as-of day returns the same batch)`,
      reload: batches.reload,
      onDone: (b) => setSelectedId(b.id),
    });

  const batchCols: Col<ExportBatch>[] = [
    { key: "id", header: "ID", align: "right", render: (b) => <span className="ref">#{b.id}</span>, value: (b) => b.id },
    { key: "destination", header: "Destination", render: (b) => <DestBadge dest={b.destination} />, value: (b) => b.destination ?? "" },
    { key: "feedType", header: "Feed type", nowrap: true, render: (b) => <span className="ref">{b.feedType}</span>, value: (b) => b.feedType ?? "" },
    { key: "asOf", header: "As of", nowrap: true, render: (b) => fmt.date(b.asOf), value: (b) => b.asOf ?? "" },
    { key: "recordCount", header: "Records", align: "right", value: (b) => b.recordCount ?? 0 },
    { key: "status", header: "Status", render: (b) => <BatchStatus status={b.status} />, value: (b) => b.status ?? "" },
    { key: "generatedBy", header: "Generated by", render: (b) => <span className="ref">{b.generatedBy}</span>, value: (b) => b.generatedBy ?? "" },
    { key: "createdAt", header: "Created", nowrap: true, render: (b) => fmt.dateTime(b.createdAt), value: (b) => b.createdAt ?? "" },
  ];

  return (
    <div className="grid">
      <PageHeader
        lanes={["det"]}
        laneLabels={{ det: "DETERMINISTIC · OF RECORD" }}
        status={<span className="badge neutral nowrap" title={IDEMPOTENT_HINT}>IDEMPOTENT PER AS-OF DAY</span>}
        actions={<>
          {GENERATORS.map((g) => (
            <Button key={g.dest} kind="ghost" busy={busy} title={IDEMPOTENT_HINT} onClick={() => generate(g)}>
              Generate {g.label}
            </Button>
          ))}
        </>}
      />

      <Card title="Export batches" right={<DeterministicBadge label="OF RECORD · OUTBOUND" />}>
        <p className="muted small mb-8">
          ERM (obligor risk), Finance/GL (provision entries), CPR (portfolio composition) and CRILC (large-credit
          reporting) are generated here; CRM, core-banking and EDW batches are written by their source screens and
          listed alongside. Generating a feed returns the existing batch for the same as-of day. Connector status:{" "}
          <NavLink to="integrationhub">Integration Hub</NavLink>.
        </p>
        <AsyncState q={batches} what="export batches" isEmpty={(d) => d.length === 0}
          empty={{ glyph: "⇪", title: "No export batches yet", sub: "Generate a feed from the header. Re-running the same as-of day returns the existing batch, not a duplicate." }}>
          {(list) => (
            <DataTable
              id="exports-batches"
              columns={batchCols}
              rows={list}
              rowKey={(b) => String(b.id)}
              onRowClick={(b) => setSelectedId(b.id === selectedId ? null : b.id)}
              rowClassName={(b) => (b.id === selectedId ? "is-selected" : undefined)}
              initialSort={{ key: "id", dir: "desc" }}
            />
          )}
        </AsyncState>
      </Card>

      {selectedId != null && <BatchDetail key={selectedId} id={selectedId} />}
    </div>
  );
}
