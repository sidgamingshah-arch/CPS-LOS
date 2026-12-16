import type { ReactNode } from "react";
import { mis, fmt } from "../api";
import { CollectionsChip, RatingValidityChip } from "../governed";
import {
  AsyncState, Card, type Col, DataTable, DeterministicBadge, GradeBadge, KeyValue, NavLink, PageHeader,
  ProvenanceBadge, RequireDeal, SourceBadge, useDeal, Stat, StatGrid, StatusChip, SubjectLink, useAsync,
} from "../ui";

/**
 * Customer-360 — one deal's counterparty view: profile, exposure of record, triggers, financials,
 * ratios, RAROC and provisioning, quoted verbatim from portfolio-service (which reads the figures of
 * record from the engines). Pure read; nothing here is credit-binding. The deal is the shell's
 * active deal (DealContextBar) — never a local copy.
 */
export default function Customer360() {
  // Status chips only once the active deal resolves — a bogus ref gets the not-found state, not chips.
  const { deal } = useDeal();
  const ref: string | undefined = deal?.reference;
  return (
    <div className="stack">
      <PageHeader lanes={["det"]} context="deal"
        status={ref ? <><CollectionsChip reference={ref} /><RatingValidityChip reference={ref} /></> : undefined} />
      <RequireDeal sub="Pick a deal in the Deal picker above to load its Customer-360.">
        {(dealRef, deal) => <Customer360Body reference={dealRef} deal={deal} />}
      </RequireDeal>
    </div>
  );
}

function Customer360Body({ reference, deal }: { reference: string; deal: any }) {
  const q = useAsync(() => mis.customer360(reference), [reference]);
  return (
    <AsyncState q={q} what="Customer-360" notFoundIsEmpty
      empty={{
        glyph: "◍",
        title: `${reference} has no booked exposure yet`,
        sub: "Customer-360 aggregates the booked exposure, its triggers, RAROC and provisioning. Book the deal once it is sanctioned.",
        action: <NavLink to="workspace" deal={reference} kind="button">Open the Deal Workspace →</NavLink>,
      }}>
      {(c) => <CustomerView c={c} reference={reference} ccy={deal?.currency} spreadConfirmed={!!deal?.spreadConfirmed} />}
    </AsyncState>
  );
}

/** Fixed keys we quote, in order; anything the API omits is skipped (never zero-filled). */
const INCOME_KEYS = ["REVENUE", "COGS", "OPERATING_EXPENSES", "EBITDA", "PAT"];
const BALANCE_KEYS = ["TOTAL_ASSETS", "CASH", "TOTAL_DEBT", "NET_WORTH", "WORKING_CAPITAL"];
const RATIO_KEYS = ["NET_LEVERAGE", "INTEREST_COVERAGE", "DSCR", "EBITDA_MARGIN", "CURRENT_RATIO", "RETURN_ON_EQUITY"];
/** Ratios the engine returns as fractions — rendered as percentages; the rest are multiples. */
const PCT_RATIOS = new Set(["EBITDA_MARGIN", "NET_MARGIN", "RETURN_ON_EQUITY", "GEARING"]);

const ACRONYMS = new Set(["COGS", "EBITDA", "EBIT", "PAT", "PBT", "DSCR", "CFO", "FCF", "ROE"]);
function label(k: string) {
  const words = k.split("_").map((w) => (ACRONYMS.has(w) ? w : w.toLowerCase()));
  const s = words.join(" ");
  return s.charAt(0).toUpperCase() + s.slice(1);
}

function kvFrom(map: Record<string, number> | undefined, keys: string[], f: (k: string, v: number) => string): Array<[string, string]> {
  const m = map || {};
  return keys.filter((k) => m[k] !== undefined && m[k] !== null).map((k) => [label(k), f(k, m[k])]);
}

type Signal = { id: number; signalType: string; severity: string; score: number; proposedAction?: string; rationale?: string; status?: string };

/** One governed conduct value as portfolio-service's conduct read states it (roadmap D2). */
type ConductValue = {
  code: string; label?: string; unit: string; value?: number | null; codeValue?: string | null; currency?: string | null;
  accountRef: string; periodStart: string; periodEnd: string; periodLabel?: string | null; ingestionKey?: string;
};

/** The value in the unit the governed ACCOUNT_CONDUCT_METRIC declares — the source states it; nothing is inferred. */
function conductValue(v: ConductValue): ReactNode {
  if (v.unit === "CODE") return v.codeValue ? <StatusChip status={v.codeValue} label={v.codeValue} /> : "Not stated";
  if (v.value == null) return "Not stated";
  switch (v.unit) {
    case "PERCENT": return `${fmt.num(v.value, 1)} %`;
    case "DAYS": return `${fmt.num(v.value, 0)} days`;
    case "AMOUNT": return v.currency ? fmt.money(v.value, v.currency) : `${fmt.num(v.value, 0)} (currency not stated)`;
    default: return fmt.num(v.value, 0);
  }
}

/**
 * Account conduct — the obligor's core-banking conduct feed (roadmap D2), each account's latest delivered period
 * quoted from portfolio-service. A metric the bank's system did not deliver is absent, never shown as 0; an obligor
 * with no delivery says so in the read's own words.
 */
function AccountConductCard({ counterpartyRef }: { counterpartyRef: string }) {
  const q = useAsync(() => mis.accountConduct(counterpartyRef), [counterpartyRef]);
  const cols: Col<ConductValue>[] = [
    { key: "label", header: "Metric", value: (v) => v.label ?? v.code },
    { key: "accountRef", header: "Account", render: (v) => <span className="ref">{v.accountRef}</span>, value: (v) => v.accountRef },
    { key: "period", header: "Period", value: (v) => v.periodLabel || `${v.periodStart} – ${v.periodEnd}` },
    { key: "value", header: "Value", align: "right", render: conductValue, value: (v) => v.value ?? v.codeValue ?? "" },
    { key: "unit", header: "Unit", value: (v) => v.unit },
  ];
  return (
    <Card title="Account conduct" sub="Each account's latest period from the core-banking feed; definitions are the governed conduct metrics."
      right={<SourceBadge source="core banking" asOf={q.data?.asOf ?? null} />}>
      <AsyncState q={q} what="Account conduct">
        {(c: any) => c.stated
          ? <DataTable minimal id="c360-conduct" columns={cols} rows={(c.latest ?? []) as ConductValue[]}
              rowKey={(v) => `${v.accountRef}:${v.code}`} />
          : <div className="muted">Not stated — {String(c.notStated ?? "no account conduct has been delivered")}.</div>}
      </AsyncState>
    </Card>
  );
}

function CustomerView({ c, reference, ccy, spreadConfirmed }: { c: any; reference: string; ccy?: string; spreadConfirmed: boolean }) {
  const profile = c.borrowerProfile || {};
  const limits = c.limitsAndUtilisation || {};
  const triggers = c.triggersAndBreaches || {};
  const raroc = c.raroc || {};
  const prov = c.provisioning || {};
  const cov = c.covenants || {};
  const bench: Record<string, number> = c.externalOutlook?.industryBenchmark || {};
  // The exposure's OWN currency (portfolio-service names it beside its figures), else the deal currency;
  // never the implicit INR default.
  const expCcy: string | undefined = limits.currency || prov.currency || undefined;
  const figCcy = expCcy ?? ccy ?? "";
  const money = (v: number | null | undefined) => (v == null ? "—" : fmt.money(v, figCcy));
  const stmt = (v: number) => fmt.money(v, "");
  const ratio = (k: string, v: number) => (PCT_RATIOS.has(k) ? fmt.pct(v, 2) : fmt.num(v, 2) + "×");
  const dpd = limits.daysPastDue ?? null;
  const recent: Signal[] = triggers.recent || [];
  const cpRef: string | undefined = profile.counterpartyRef || undefined;
  // The financials are whatever spread cells are on file; an edit or override clears the deal's
  // spreadConfirmed, so only a confirmed spread is the spread of record (§3).
  const draftChip = <StatusChip tone="warn" label="DRAFT SPREAD · NOT CONFIRMED" title="The deal's spread has not been confirmed by a checker" />;
  const spreadMark = spreadConfirmed
    ? <DeterministicBadge label="SPREAD · OF RECORD" />
    : <span className="row gap-6">
        {draftChip}
        <NavLink to="spreading" deal={reference} kind="chip">Confirm on Financial Spreading →</NavLink>
      </span>;

  const signalCols: Col<Signal>[] = [
    { key: "signalType", header: "Signal", render: (s) => <span className="ref">{s.signalType}</span>, value: (s) => s.signalType ?? "" },
    { key: "severity", header: "Severity", render: (s) => <StatusChip status={s.severity} />, value: (s) => s.severity ?? "" },
    { key: "score", header: "Score", align: "right", render: (s) => fmt.num(s.score, 2), value: (s) => s.score ?? 0 },
    { key: "status", header: "Status", render: (s) => <StatusChip status={s.status} />, value: (s) => s.status ?? "" },
    { key: "proposedAction", header: "Proposed action", value: (s) => s.proposedAction ?? "" },
    { key: "rationale", header: "Rationale", value: (s) => s.rationale ?? "" },
    {
      key: "open", header: "", sortable: false, filterable: false, csv: false,
      render: (s) => <SubjectLink type="EWS_SIGNAL" id={s.id} deal={reference} label="Disposition →" title="Open the disposition on the Deal Workspace monitor section" />,
    },
  ];

  return (
    <>
      <Card title={profile.counterpartyName || reference} right={<DeterministicBadge label="OF RECORD" />}>
        <KeyValue keyPrefix="profile" items={[
          ["Counterparty", cpRef ? <span className="ref">{cpRef}</span> : "—"],
          ["Segment", profile.segment || "—"],
          ["Jurisdiction", profile.jurisdiction || "—"],
          ["Exposure status", <StatusChip status={limits.status} />],
          ["Currency", expCcy ? `${expCcy} (exposure currency)` : ccy ? `${ccy} (deal currency)` : <StatusChip status="UNKNOWN" label="CURRENCY NOT STATED" />],
        ]} />
        <div className="mt-12">
          <StatGrid>
            <Stat label="Grade of record" value={<GradeBadge grade={profile.internalRating} />} />
            <Stat label="EAD" value={money(limits.ead)} />
            <Stat label="RWA" value={money(limits.rwa)} />
            <Stat label="Capital required" value={money(limits.capitalRequired)} />
            <Stat label="DPD" value={dpd ?? "—"} tone={dpd != null && dpd > 0 ? "warn" : undefined} />
          </StatGrid>
        </div>
        <div className="row mt-12">
          {cpRef && <NavLink to="counterparties" opts={{ cp: cpRef }} kind="chip">Counterparty profile</NavLink>}
          {cpRef && <NavLink to="deals" withoutDeal opts={{ filter: `counterparty:${cpRef}` }} kind="chip">Deals</NavLink>}
          {cpRef && <NavLink to="limits" opts={{ cp: cpRef }} kind="chip">Limits</NavLink>}
          {cpRef && <NavLink to="exposures" opts={{ filter: `counterparty:${cpRef}` }} kind="chip">Exposures</NavLink>}
          <NavLink to="monitoring" deal={reference} kind="chip">Deferrals & Conditions (MER)</NavLink>
          <NavLink to="exceptions" deal={reference} kind="chip">Exceptions</NavLink>
          <NavLink to="companyrating" deal={reference} kind="chip">Company Rating</NavLink>
          <NavLink to="covenants" deal={reference} kind="chip">Covenants</NavLink>
        </div>
      </Card>

      <Card title="Triggers & breaches" sub="Open early-warning signals on this deal; a named human dispositions each one."
        right={<DeterministicBadge label="SEVERITY · SCORE DETERMINISTIC" />}>
          <div className="row">
            <span>Open signals <b>{triggers.openSignals ?? 0}</b></span>
            {Object.entries(triggers.bySeverity || {}).map(([k, v]) => (
              <span key={k} className="row gap-6"><StatusChip status={k} /> {String(v)}</span>
            ))}
          </div>
          {recent.length > 0 ? (
            <div className="mt-12">
              <DataTable minimal id="c360-signals" columns={signalCols} rows={recent} rowKey={(s) => String(s.id)} />
              <div className="row mt-8 small muted">
                Rationale text <ProvenanceBadge />
              </div>
            </div>
          ) : <div className="muted mt-8">No signals raised on this deal.</div>}
        </Card>

      <div className="grid cols-2">
        <Card title="RAROC" sub="At origination vs the latest actual period." right={<DeterministicBadge />}>
          {raroc.tracked ? (
            <KeyValue keyPrefix="raroc" items={[
              ["RAROC · at origination", fmt.pct(raroc.projected, 2)],
              ["RAROC · actual (latest)", fmt.pct(raroc.latestActual, 2)],
              ["Variance", fmt.pct(raroc.latestVariance, 2)],
              ["Status", raroc.materialMiss
                ? <StatusChip status="BREACH" label="MATERIAL MISS" title="Flagged by portfolio-service against its RAROC tracking threshold" />
                : <StatusChip status="OK" label="WITHIN TOLERANCE" title="Flagged by portfolio-service against its RAROC tracking threshold" />],
            ]} />
          ) : (
            <div className="muted">Actual RAROC is not tracked yet — compute it on the <NavLink to="workspace" deal={reference}>Deal Workspace</NavLink>.</div>
          )}
        </Card>
        <Card title="Provisioning" sub={prov.policy ? `Policy: ${prov.policy}` : undefined} right={<DeterministicBadge label="OF RECORD" />}>
          <KeyValue keyPrefix="prov" items={[
            ["Stage", prov.stage && prov.stage !== "—" ? <StatusChip status={prov.stage} /> : <span className="muted">Not computed yet</span>],
            ...(prov.reportedProvision != null ? [["Reported provision", <b>{money(prov.reportedProvision)}</b>] as [string, ReactNode]] : []),
          ]} />
        </Card>
      </div>

      <Card title="Latest financials"
        sub={spreadConfirmed ? "From the confirmed spread (origination-service)."
          : "The spread cells on file (origination-service) — not confirmed, so not the spread of record."}
        right={<span className="row gap-6">{spreadMark}<StatusChip status="UNKNOWN" label="STATEMENT CURRENCY NOT STATED" /></span>}>
        {Object.keys(c.financials || {}).length === 0 ? (
          <div className="muted">No spread figures on file — see <NavLink to="spreading" deal={reference}>Financial Spreading</NavLink>.</div>
        ) : (
          <div className="grid cols-2">
            <div>
              <h4>Income statement</h4>
              <KeyValue keyPrefix="is" items={kvFrom(c.financials, INCOME_KEYS, (_k, v) => stmt(v))} />
            </div>
            <div>
              <h4>Balance sheet</h4>
              <KeyValue keyPrefix="bs" items={kvFrom(c.financials, BALANCE_KEYS, (_k, v) => stmt(v))} />
            </div>
          </div>
        )}
      </Card>

      <div className="grid cols-2">
        <Card title="Ratios" right={spreadConfirmed ? <DeterministicBadge /> : draftChip}>
          {Object.keys(c.ratios || {}).length === 0
            ? <div className="muted">No ratios on file — see <NavLink to="spreading" deal={reference}>Financial Spreading</NavLink>.</div>
            : <KeyValue keyPrefix="ratio" items={kvFrom(c.ratios, RATIO_KEYS, ratio)} />}
        </Card>
        <Card title="Covenants" sub="Covenants on this deal and the tests recorded against them." right={<DeterministicBadge />}>
          <KeyValue keyPrefix="cov" items={[
            ["Covenants", String(cov.count ?? 0)],
            ["Tests recorded", String(cov.tests ?? 0)],
          ]} />
        </Card>
      </div>

      {cpRef && <AccountConductCard counterpartyRef={cpRef} />}

      <Card title="Industry outlook" sub="Benchmark values for the segment from the INDUSTRY_BENCHMARK master.">
        {Object.keys(bench).length === 0
          ? <div className="muted">No benchmark recorded for this segment — see <NavLink to="masters" opts={{ focus: "type:INDUSTRY_BENCHMARK" }}>Master Data</NavLink>.</div>
          : <KeyValue keyPrefix="bench" items={Object.keys(bench).map((k) => [label(k), fmt.num(bench[k], 2)])} />}
      </Card>
    </>
  );
}
