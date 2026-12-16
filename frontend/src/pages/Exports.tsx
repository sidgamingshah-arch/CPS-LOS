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

const moneyCol = (key: string, header: string): Col<any> =>
  ({ key, header, align: "right", nowrap: true, render: (r) => money(r[key], r.currency), value: (r) => r[key] ?? 0 });
/** A fraction stated by the engine (PD 0.003, LGD 0.15, RAROC 0.15) as a percentage. */
const ratioCol = (key: string, header: string): Col<any> =>
  ({ key, header, align: "right", render: (r) => ratio(r[key]), value: (r) => r[key] ?? 0 });
const gradeCol = (key: string, header: string): Col<any> =>
  ({ key, header, render: (r) => (r[key] ? <GradeBadge grade={r[key]} /> : <span className="muted">—</span>), value: (r) => r[key] ?? "" });
const codeCol = (key: string, header: string): Col<any> =>
  ({ key, header, nowrap: true, render: (r) => (r[key] ? <span className="ref">{r[key]}</span> : <span className="muted">—</span>), value: (r) => r[key] ?? "" });
const chipCol = (key: string, header: string): Col<any> =>
  ({ key, header, render: (r) => (r[key] ? <StatusChip status={r[key]} /> : <span className="muted">—</span>), value: (r) => r[key] ?? "" });
const dateCol = (key: string, header: string, withTime = false): Col<any> =>
  ({ key, header, nowrap: true, render: (r) => (withTime ? fmt.dateTime(r[key]) : fmt.date(r[key])), value: (r) => r[key] ?? "" });
const yesNoCol = (key: string, header: string): Col<any> =>
  ({ key, header, render: (r) => (r[key] == null ? <span className="muted">—</span> : r[key] ? "Yes" : "No"), value: (r) => (r[key] ? 1 : 0) });
const cpCol = (key = "obligorRef"): Col<any> => ({ key, header: "Counterparty", nowrap: true, render: (r) => cpLink(r[key]) });
const dealCol: Col<any> = { key: "applicationRef", header: "Deal", nowrap: true, render: (r) => dealLink(r.applicationRef) };

/**
 * A record layout per FEED TYPE (one Export record shape each, helix-common com.helix.common.export.Export),
 * never per destination: a destination carries several record shapes (ERM sends OBLIGOR_RISK = ErmRiskRecord,
 * with ECL, and OBLIGOR_RATING = RatingRecord, without), so a destination layout put the ECL columns on the
 * rating feed as a column of dashes and hid its PD / LGD / origination grade / exposure class.
 * `covers` lists fields a column renders besides its own key (the currency a money column formats in, the id
 * a link resolves); every other field a record carries lands in a final "Other fields" column, so a layout can
 * never drop what the batch sent.
 */
type Layout = { cols: Col<any>[]; covers?: string[] };
const LAYOUTS: Record<string, Layout> = {
  // ERM · Export.ErmRiskRecord
  OBLIGOR_RISK: { covers: ["currency"], cols: [
    cpCol(), { key: "name", header: "Name" }, { key: "segment", header: "Segment", nowrap: true },
    { key: "jurisdiction", header: "Jurisdiction", nowrap: true }, { key: "sector", header: "Sector", nowrap: true },
    gradeCol("grade", "Grade of record"), ratioCol("pd", "PD"), ratioCol("lgd", "LGD"),
    moneyCol("ead", "EAD"), moneyCol("rwa", "RWA"), moneyCol("capitalRequired", "Capital required"),
    chipCol("eclStage", "ECL stage"), moneyCol("ecl", "ECL"),
    { key: "daysPastDue", header: "DPD", align: "right", value: (r) => r.daysPastDue ?? 0 },
  ] },
  // ERM · Export.RatingRecord — the rating of record; no ECL. rwa / capitalRequired are null until capital is projected.
  OBLIGOR_RATING: { covers: ["currency"], cols: [
    cpCol(), { key: "name", header: "Name" }, dealCol,
    { key: "segment", header: "Segment", nowrap: true }, { key: "jurisdiction", header: "Jurisdiction", nowrap: true },
    gradeCol("grade", "Grade of record"), gradeCol("originationGrade", "Origination grade"),
    ratioCol("pd", "PD"), ratioCol("lgd", "LGD"),
    moneyCol("ead", "EAD"), moneyCol("rwa", "RWA"), moneyCol("capitalRequired", "Capital required"),
    codeCol("exposureClass", "Exposure class"), dateCol("asOf", "As of"),
  ] },
  // FINANCE_GL · Export.FinanceProvisionEntry
  PROVISION_ENTRY: { cols: [
    cpCol(), codeCol("glAccount", "GL account"), chipCol("stage", "Stage"), moneyCol("provisionAmount", "Provision"),
    codeCol("policy", "Policy"), { key: "currency", header: "Currency" }, dateCol("asOf", "As of"),
  ] },
  // CPR · Export.CprPortfolioLine — the line carries no currency field: the EAD is quoted as sent, unformatted.
  PORTFOLIO_COMPOSITION: { cols: [
    { key: "dimension", header: "Dimension" }, codeCol("bucket", "Bucket"),
    { key: "ead", header: "EAD (currency not stated)", align: "right", nowrap: true, render: (r) => money(r.ead, r.currency), value: (r) => r.ead ?? 0 },
    { key: "sharePct", header: "Share", align: "right", render: (r) => (r.sharePct != null ? `${plainNumber(r.sharePct)}%` : "—"), value: (r) => r.sharePct ?? 0 },
  ] },
  // CRILC · Export.CrilcBorrowerLine
  LARGE_CREDIT: { covers: ["currency"], cols: [
    cpCol("borrowerRef"), { key: "name", header: "Name" }, { key: "jurisdiction", header: "Jurisdiction", nowrap: true },
    moneyCol("aggregateExposure", "Aggregate exposure"), chipCol("assetClassification", "Classification"),
    { key: "smaClass", header: "SMA", nowrap: true },
    { key: "maxDaysPastDue", header: "Max DPD", align: "right", value: (r) => r.maxDaysPastDue ?? 0 },
    dateCol("asOf", "As of"),
  ] },
  // EDW · Export.RarocRecord
  RAROC_PERFORMANCE: { covers: ["currency"], cols: [
    dealCol, cpCol(), { key: "name", header: "Name" }, { key: "segment", header: "Segment", nowrap: true },
    ratioCol("raroc", "RAROC"), ratioCol("hurdleRaroc", "Hurdle"),
    { key: "belowHurdle", header: "Hurdle test", render: (r) => r.belowHurdle == null ? <span className="muted">—</span>
        : <StatusChip status={r.belowHurdle ? "BELOW_HURDLE" : "MEETS_HURDLE"} />, value: (r) => (r.belowHurdle ? 1 : 0) },
    ratioCol("recommendedRate", "Rate"), moneyCol("ead", "EAD"), moneyCol("expectedLoss", "Expected loss"),
    moneyCol("capitalCharge", "Capital charge"), moneyCol("costOfFundsAmount", "Cost of funds"), moneyCol("opexAmount", "Opex"),
    dateCol("asOf", "As of"),
  ] },
  // CRM · Export.CreditProposalRecord
  CREDIT_PROPOSAL: { covers: ["obligorRef", "proposalId", "currency", "generatedAt", "deciderRole"], cols: [
    dealCol,
    { key: "counterpartyName", header: "Counterparty", render: (r) => r.obligorRef ? <SubjectLink type="Counterparty" id={r.obligorRef} label={r.counterpartyName || r.obligorRef} /> : (r.counterpartyName || "—") },
    { key: "proposalVersion", header: "Proposal", align: "right", render: (r) => (r.proposalId != null ? `#${r.proposalId} v${r.proposalVersion ?? 1}` : "—") },
    codeCol("format", "Format"),
    { key: "generatedBy", header: "Drafted by", render: (r) => <>{r.generatedBy ? <span className="ref">{r.generatedBy}</span> : <span className="muted">—</span>}{r.generatedAt && <div className="muted small">{fmt.dateTime(r.generatedAt)}</div>}</>, value: (r) => r.generatedAt ?? "" },
    codeCol("requiredAuthority", "Authority"), chipCol("decisionStatus", "Decision"), chipCol("outcome", "Outcome"),
    { key: "decidedBy", header: "Decided by", render: (r) => <>{r.decidedBy ? <span className="ref">{r.decidedBy}</span> : <span className="muted">—</span>}{r.deciderRole && <div className="muted small">{r.deciderRole}</div>}</>, value: (r) => r.decidedBy ?? "" },
    dateCol("decidedAt", "Decided", true),
    gradeCol("grade", "Grade"), moneyCol("amount", "Amount"), ratioCol("raroc", "RAROC"), dateCol("asOf", "As of"),
  ] },
  // CORE_BANKING · Export.LimitLineRecord
  LIMIT_SANCTION: { covers: ["currency"], cols: [
    codeCol("lineRef", "Line"), dealCol, cpCol(), codeCol("facilityRef", "Facility"), codeCol("code", "Node"),
    { key: "level", header: "Level", align: "right", value: (r) => r.level ?? 0 }, codeCol("parentRef", "Parent"),
    codeCol("productType", "Product"), codeCol("classification", "Classification"),
    yesNoCol("revolving", "Revolving"), yesNoCol("fungible", "Fungible"), codeCol("interchangeableGroup", "Interchangeable group"),
    moneyCol("sanctionedAmount", "Sanctioned"), moneyCol("baseAmount", "Base amount"), moneyCol("outstanding", "Outstanding"),
    moneyCol("cumulativeDrawn", "Cumulative drawn"), moneyCol("reserved", "Reserved"),
    chipCol("status", "Status"), dateCol("expiryDate", "Expiry"), dateCol("asOf", "As of"),
  ] },
  // SYNDICATION · Export.SyndicationParticipantLine — one statement line per participating lender.
  PARTICIPANT_STATEMENT: { covers: ["participantRef"], cols: [
    dealCol,
    { key: "name", header: "Lender", render: (r) => <>{r.name || "—"}{r.participantRef && <><br /><small className="muted ref">{r.participantRef}</small></>}</> },
    chipCol("role", "Role"), moneyCol("commitment", "Commitment"),
    // sharePct is participation in percentage points (DealParticipant.sharePct).
    { key: "sharePct", header: "Share", align: "right", render: (r) => (r.sharePct != null ? `${plainNumber(r.sharePct)}%` : "—"), value: (r) => r.sharePct ?? 0 },
    moneyCol("fundedToDate", "Funded to date"), moneyCol("undrawn", "Undrawn"), moneyCol("totalFees", "Fees"),
    { key: "currency", header: "Currency" },
  ] },
};

const fieldsOf = (records: any[]) => {
  const keys: string[] = [];
  for (const r of records) for (const k of Object.keys(r || {})) if (k !== "__row" && !keys.includes(k)) keys.push(k);
  return keys;
};

/** The fields no column shows, as one humanised key/value column — so nothing the batch sent is dropped. */
function otherFieldsCol(rest: string[]): Col<any> {
  const others = (r: any) => Object.fromEntries(rest.filter((k) => r[k] !== undefined).map((k) => [k, r[k]]));
  return {
    key: "__other", header: `Other fields (${rest.length})`, title: rest.join(", "), sortable: false,
    render: (r: any) => <ValueView value={others(r)} compact />,
    value: (r: any) => plainText(others(r), { full: true }),
  };
}

/**
 * The record columns of a batch, chosen by its feed type. A feed type with no layout here (CRM CASE_STATUS,
 * a future REGULATORY feed, anything new) gets one humanised column per field (the union over the batch's
 * records, raw key in the header title), values through ValueView compact and the sort / filter / CSV basis
 * through plainText — never JSON. Fields past MAX_GENERIC_COLS read in a final "Other fields" column.
 */
function recordColumns(feedType: string | undefined, records: any[]): Col<any>[] {
  const keys = fieldsOf(records);
  const layout = feedType ? LAYOUTS[String(feedType).toUpperCase()] : undefined;
  if (layout) {
    const covered = new Set([...layout.cols.map((c) => c.key), ...(layout.covers ?? [])]);
    const rest = keys.filter((k) => !covered.has(k));
    return rest.length ? [...layout.cols, otherFieldsCol(rest)] : layout.cols;
  }
  const shown = keys.length > MAX_GENERIC_COLS + 1 ? keys.slice(0, MAX_GENERIC_COLS) : keys;
  const rest = keys.slice(shown.length);
  const cols: Col<any>[] = shown.map((k) => ({
    key: k, header: humanizeKey(k), title: k,
    align: records.some((r) => typeof r?.[k] === "number") ? "right" as const : undefined,
    render: (r: any) => <ValueView value={r[k]} compact k={k} />,
    value: (r: any) => (typeof r[k] === "number" ? r[k] : plainText(r[k], { full: true })),
  }));
  if (rest.length > 0) cols.push(otherFieldsCol(rest));
  return cols;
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
                ["Idempotency key", <span className="ref ref-wrap">{b.idempotencyKey}</span>],
                ["Generated", <>{fmt.dateTime(b.envelope?.generatedAt ?? b.createdAt)} · <span className="ref">{b.generatedBy}</span></>],
                ["Status", <BatchStatus status={b.status} />],
              ]} />
              <DataTable
                id={`exports-records-${b.destination}-${b.feedType}`}
                columns={recordColumns(b.feedType, records)}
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
