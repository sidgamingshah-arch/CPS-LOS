/**
 * Integration Hub — one read-only console over the platform's integration surface.
 *
 * Three panels, honestly framed:
 *   1. Inbound connectors  — the canonical ingestion contract (com.helix.common.ingest):
 *      Credit Bureau / CRM / Sanctions-Screening / Core-Banking / Market-Data / Corporate
 *      Registry / GST-Tax / Source-DMS / News-Adverse-Media / Inbound mail / Collateral registry.
 *      Activity is sourced from the append-only audit trail (counterparty + portfolio +
 *      origination services), never a bespoke connector-status store. Where a connector publishes
 *      its own mode (inbound mail, collateral registry, market data) the mode chip reads it.
 *   2. Outbound feeds      — the symmetric export contract (com.helix.common.export): the batches
 *      already minted. Downstream Exports is the ONE place a batch is generated; this console
 *      only reads them.
 *   3. Event / activity    — the immutable audit stream filtered to SYSTEM + ingest + export
 *      events. Labelled honestly: an append-only audit stream, NOT a message bus.
 *
 * Nothing here mutates an authoritative figure; ingest is advisory input and every export is
 * idempotent per as-of day.
 */
import { useMemo } from "react";
import {
  audit, collateralRegistry, exports as feeds, fmt, inboundMail, marketData, type ConnectorMode,
} from "../api";
import {
  ActorTypeChip, AsyncState, Badge, Card, type Col, DataTable, DegradedNotice, EmptyState, Fold, NavLink, Notice,
  PageHeader, SimChip, Stat, StatGrid, StatusChip, SubjectLink, useAsync,
} from "../ui";
import { subjectTypeLabel } from "../screens";

type AuditEvt = {
  id: number;
  service?: string;
  actor?: string;
  actorType?: string;
  eventType?: string;
  subjectType?: string;
  subjectId?: string;
  summary?: string;
  detail?: Record<string, any>;
  occurredAt?: string;
  /** Endpoint (gateway prefix) this row was fetched from — set client-side. */
  _endpoint?: string;
};

type ExportBatch = {
  id: number;
  destination: string;
  feedType: string;
  asOf: string;
  recordCount: number;
  status: string;
  generatedBy: string;
  createdAt: string;
};

type ModeKey = "inboundMail" | "collateralRegistry" | "marketData";

type Connector = {
  key: string;
  kind: string;
  /** Gateway prefix whose /api/audit carries this connector's activity. */
  svc: string;
  /** eventType regex identifying this connector's ingest activity. */
  match: RegExp;
  blurb: string;
  /** The connector publishes its own mode endpoint. */
  mode?: ModeKey;
  /** The screen where this connector's admitted data is reviewed. */
  link?: { to: string; label: string; focus?: string };
};

// The reference adapters that sit behind the canonical ingestion contract. Each is
// tied to an eventType family stamped on the append-only trail when a feed is ingested.
const CONNECTORS: Connector[] = [
  {
    key: "bureau", kind: "Credit Bureau", svc: "counterparty", match: /BUREAU/,
    blurb: "PD score & tradeline pull — advisory input; no authoritative figure moves.",
    link: { to: "sourcefeeds", label: "Source Feeds" },
  },
  {
    key: "crm", kind: "CRM", svc: "counterparty", match: /CRM/,
    blurb: "Relationship & counterparty master pull from the front-office CRM.",
    link: { to: "sourcefeeds", label: "Source Feeds" },
  },
  {
    key: "screening", kind: "Sanctions / Screening", svc: "counterparty", match: /SCREENING/,
    blurb: "Sanctions, PEP & adverse-media hits — every hit is human-dispositioned.",
    link: { to: "counterparties", label: "Counterparties · screening", focus: "tab:screening" },
  },
  {
    key: "cbs", kind: "Core Banking (CBS)", svc: "portfolio", match: /CORE_BANKING/,
    blurb: "Value-dated conduct & drawn-balance feed from the servicing system.",
    link: { to: "exposures", label: "Exposures" },
  },
  {
    key: "marketdata", kind: "Market Data", svc: "origination", match: /MARKET_DATA/, mode: "marketData",
    blurb: "Instrument quotes revalue bound collateral — deterministic; the human apply-gate still writes the value.",
    link: { to: "collateraljourney", label: "Collateral Journey" },
  },
  {
    key: "collateralregistry", kind: "Collateral Registry", svc: "origination",
    match: /COLLATERAL_REGISTRY|COLLATERAL_PRIOR_CHARGE/, mode: "collateralRegistry",
    blurb: "Charge search against the central registry — a reported prior charge is a finding a named human confirms or dismisses.",
    link: { to: "collateraljourney", label: "Collateral Journey" },
  },
  {
    key: "inboundmail", kind: "Inbound mail", svc: "origination", match: /INBOUND_MAIL/, mode: "inboundMail",
    blurb: "Mail from the monitored mailbox is quarantined as DATA, never instructions — a named human accepts or rejects it before any attachment reaches the deal.",
    link: { to: "workspace", label: "Deal Workspace · documents", focus: "section:documents" },
  },
  // ---- [R9-K] source-system auto-populate · inbound DMS · news feed ----
  {
    key: "registry", kind: "Corporate Registry", svc: "counterparty", match: /REGISTRY_INGESTED|AUTOPOPULATE/,
    blurb: "Company-master pull that auto-populates borrower-profile fields — advisory with per-field provenance; a named human accepts before anything reaches the profile.",
    link: { to: "sourcefeeds", label: "Source Feeds" },
  },
  {
    key: "gsttax", kind: "GST / Tax Registration", svc: "counterparty", match: /GST_INGESTED/,
    blurb: "Tax-registration lookup — evidences the commencement date and tax residency; turnover is kept as provenance, never turned into a figure.",
    link: { to: "sourcefeeds", label: "Source Feeds" },
  },
  {
    key: "sourcedms", kind: "Source DMS (inbound)", svc: "counterparty", match: /SOURCE_DOCUMENT/,
    blurb: "Documents fetched from source systems land in the SAME governed DMS as human uploads, with provenance — evidence only.",
    link: { to: "sourcefeeds", label: "Source Feeds" },
  },
  {
    key: "news", kind: "News / Adverse Media", svc: "counterparty", match: /NEWS_/,
    blurb: "Advisory signals raised for named-human review. Strictly separate from screening: never creates, clears or reopens a hit.",
    link: { to: "sourcefeeds", label: "Source Feeds" },
  },
  // ---- [/R9-K] ----
];

// The origination service is the chattiest in the platform, so its connector activity is fetched
// with SERVER-SIDE eventType filters (contains-match) — an unfiltered fetch would push the
// connector rows out of the recent window.
const ORIGINATION_FAMILIES = ["MARKET_DATA", "COLLATERAL_REGISTRY", "COLLATERAL_PRIOR_CHARGE", "INBOUND_MAIL"];

// SYSTEM + ingest + export event families for the activity stream.
const EVENT_FAMILY =
  /INGEST|BUREAU|CRM|SCREENING|CORE_BANKING|MARKET_DATA|EXPORT|REGISTRY|GST|NEWS|SOURCE_DOCUMENT|AUTOPOPULATE|INBOUND_MAIL|PRIOR_CHARGE/;

// A connector is "active" if it has ingest activity within this window.
const RECENT_DAYS = 30;
const RECENT_MS = RECENT_DAYS * 24 * 60 * 60 * 1000;

function ts(v?: string): number {
  if (!v) return 0;
  const t = new Date(v).getTime();
  return Number.isNaN(t) ? 0 : t;
}

/** The mode a trail-only connector recorded on ingest (the vendor), or null when none is recorded. */
function trailMode(matched: AuditEvt[]): { simulated: boolean; vendor: string } | null {
  for (const e of matched) {
    const v = String(e.detail?.vendor ?? "").trim();
    if (v) return { simulated: v.toLowerCase().includes("sim"), vendor: v };
  }
  return null;
}

function ModeChip({ published, trail }: { published?: ConnectorMode | null; trail: { simulated: boolean; vendor: string } | null }) {
  if (published) {
    const m = String(published.mode ?? "").toUpperCase();
    if (m === "SIMULATED" || published.simulated) return <SimChip title="This connector is configured with its simulated source — no live external system is called." />;
    if (m) return <StatusChip status={m} />;
  }
  if (trail) return trail.simulated ? <SimChip title={`Vendor recorded on ingest: ${trail.vendor}`} /> : <StatusChip status="LIVE" title={`Vendor recorded on ingest: ${trail.vendor}`} />;
  return <span className="muted small">Not recorded</span>;
}

type Activity = { events: AuditEvt[]; failed: string[] };
type Modes = Partial<Record<ModeKey, ConnectorMode>> & { failed: ModeKey[] };

export default function IntegrationHub() {
  // Inbound + activity: the append-only audit trail on the services that own the ingestion
  // contract. Best-effort per service — a service being down is stated, never a hard error across
  // the whole hub.
  const activity = useAsync<Activity>(async () => {
    const svcs: { svc: string; eventType?: string }[] = [
      { svc: "counterparty" }, { svc: "portfolio" },
      ...ORIGINATION_FAMILIES.map((f) => ({ svc: "origination", eventType: f })),
    ];
    const results = await Promise.allSettled(
      svcs.map((s) => audit.recent(s.svc, s.eventType ? { eventType: s.eventType } : undefined)),
    );
    const seen = new Set<string>();
    const events: AuditEvt[] = [];
    const failed = new Set<string>();
    results.forEach((r, i) => {
      if (r.status === "fulfilled" && Array.isArray(r.value)) {
        for (const e of r.value as AuditEvt[]) {
          const k = `${svcs[i].svc}-${e.id}`;
          if (seen.has(k)) continue;
          seen.add(k);
          events.push({ ...e, _endpoint: svcs[i].svc });
        }
      } else {
        failed.add(svcs[i].svc);
      }
    });
    // Every read failed: that is a failed read, not "no activity".
    if (results.every((r) => r.status === "rejected")) throw (results[0] as PromiseRejectedResult).reason;
    return { events, failed: Array.from(failed) };
  }, []);

  // The connectors that publish their own mode (contract §3.1 SOURCE lane + SimChip when simulated).
  const modes = useAsync<Modes>(async () => {
    const keys: ModeKey[] = ["inboundMail", "collateralRegistry", "marketData"];
    const reads = [inboundMail.mode(), collateralRegistry.mode(), marketData.mode()];
    const results = await Promise.allSettled(reads);
    const out: Modes = { failed: [] };
    results.forEach((r, i) => {
      if (r.status === "fulfilled") out[keys[i]] = r.value;
      else out.failed.push(keys[i]);
    });
    return out;
  }, []);

  const batches = useAsync<ExportBatch[]>(() => feeds.batches(), []);

  const events: AuditEvt[] = activity.data?.events ?? [];
  const batchList: ExportBatch[] = batches.data ?? [];

  // Per-connector rollup off the trail.
  const connStats = useMemo(() => {
    const now = Date.now();
    return CONNECTORS.map((c) => {
      const matched = events
        .filter((e) => e._endpoint === c.svc && c.match.test(e.eventType || ""))
        .sort((a, b) => ts(b.occurredAt) - ts(a.occurredAt));
      const latest = matched.length ? ts(matched[0].occurredAt) : 0;
      return {
        conn: c,
        count: matched.length,
        subjects: new Set(matched.map((e) => e.subjectId).filter(Boolean)).size,
        latestAt: matched.length ? matched[0].occurredAt : undefined,
        latestEvent: matched.length ? matched[0].eventType : undefined,
        healthy: matched.length > 0 && now - latest <= RECENT_MS,
        trail: trailMode(matched),
      };
    });
  }, [events]);

  const inboundTotal = connStats.reduce((s, c) => s + c.count, 0);
  const activeConnectors = connStats.filter((c) => c.healthy).length;
  const recordsExported = batchList.reduce((s, b) => s + (b.recordCount || 0), 0);

  // Event / activity stream: SYSTEM actor OR an ingest/export event family, newest first.
  const streamRows = useMemo(
    () =>
      events
        .filter((e) => e.actorType === "SYSTEM" || EVENT_FAMILY.test(e.eventType || ""))
        .sort((a, b) => ts(b.occurredAt) - ts(a.occurredAt)),
    [events],
  );

  /** One connector card: what it is, its status, mode and trail activity, and the screen that reviews its data. */
  const connectorCard = ({ conn, count, subjects, latestAt, latestEvent, healthy, trail }: (typeof connStats)[number]) => {
    const published = conn.mode ? modes.data?.[conn.mode] : undefined;
    return (
      <div key={conn.key} className="ih-conn">
        <div className="ih-conn-head">
          <div>
            <div className="ih-conn-kind">{conn.kind}</div>
            <div className="ih-conn-svc">{conn.svc}-service · /api/audit</div>
          </div>
          {healthy
            ? <StatusChip status="ACTIVE" />
            // A connector with no trail activity is a warning to look, not a failure.
            : <StatusChip status="NO_RECENT_ACTIVITY" label="NO RECENT ACTIVITY" tone="warn" />}
        </div>
        <div className="ih-conn-blurb">{conn.blurb}</div>
        {/* Mode sits on its own full-width row: its chip does not fit a half-width cell on a phone. */}
        <div className="ih-conn-fig">
          <span className="k">Mode</span>
          <span className="v"><ModeChip published={published} trail={trail} /></span>
        </div>
        <div className="ih-conn-grid">
          <div className="ih-conn-fig">
            <span className="k">Ingest events</span>
            <span className="v">{count}{subjects > 0 ? ` · ${subjects} subject(s)` : ""}</span>
          </div>
          <div className="ih-conn-fig">
            <span className="k">Last activity</span>
            <span className="v">{latestAt ? fmt.dateTime(latestAt) : "—"}</span>
          </div>
          {published?.mailbox && (
            <div className="ih-conn-fig">
              <span className="k">Mailbox</span>
              <span className="v mono">{String(published.mailbox)}</span>
            </div>
          )}
          {published?.registry && (
            <div className="ih-conn-fig">
              <span className="k">Registry</span>
              <span className="v">{String(published.registry)}</span>
            </div>
          )}
        </div>
        {published?.contentIsData && (
          <div className="ih-conn-blurb">Mail subject and body are data, never instructions — shown as plain text only.</div>
        )}
        {latestEvent && <div className="ih-conn-svc">latest · <span className="mono">{latestEvent}</span></div>}
        {conn.link && (
          <div><NavLink to={conn.link.to} kind="chip" opts={conn.link.focus ? { focus: conn.link.focus } : undefined}>
            {conn.link.label} →
          </NavLink></div>
        )}
      </div>
    );
  };
  const liveConnectors = connStats.filter((c) => c.healthy);
  const idleConnectors = connStats.filter((c) => !c.healthy);

  const batchCols: Col<ExportBatch>[] = [
    { key: "id", header: "ID", width: "64px", render: (b) => <SubjectLink type="ExportBatch" id={b.id} />, value: (b) => b.id },
    { key: "destination", header: "Destination", nowrap: true, render: (b) => <Badge kind="info">{b.destination}</Badge>, value: (b) => b.destination ?? "" },
    { key: "feedType", header: "Feed type", render: (b) => <span className="mono">{b.feedType}</span>, value: (b) => b.feedType ?? "" },
    { key: "asOf", header: "As-of", nowrap: true, render: (b) => fmt.date(b.asOf), value: (b) => b.asOf ?? "" },
    { key: "recordCount", header: "Records", align: "right", render: (b) => b.recordCount, value: (b) => b.recordCount ?? 0 },
    { key: "status", header: "Status", nowrap: true, render: (b) => <StatusChip status={b.status} />, value: (b) => b.status ?? "" },
    { key: "generatedBy", header: "Generated by", render: (b) => <span className="ref">{b.generatedBy ?? "—"}</span>, value: (b) => b.generatedBy ?? "" },
    { key: "createdAt", header: "Created", nowrap: true, render: (b) => fmt.dateTime(b.createdAt), value: (b) => b.createdAt ?? "" },
  ];

  const streamCols: Col<AuditEvt>[] = [
    {
      key: "occurredAt", header: "When", width: "170px", nowrap: true,
      render: (e) => <span className="mono nowrap">{fmt.dateTime(e.occurredAt)}</span>,
      value: (e) => e.occurredAt ?? "",
    },
    { key: "service", header: "Service", render: (e) => <span className="mono">{e.service ?? e._endpoint ?? "—"}</span>, value: (e) => e.service ?? e._endpoint ?? "" },
    { key: "eventType", header: "Event", render: (e) => <span className="mono">{e.eventType}</span>, value: (e) => e.eventType ?? "" },
    { key: "actorType", header: "Actor", nowrap: true, render: (e) => <ActorTypeChip type={e.actorType} />, value: (e) => e.actorType ?? "" },
    {
      key: "subject", header: "Subject",
      render: (e) => (e.subjectId
        ? <SubjectLink type={e.subjectType ?? ""} id={e.subjectId} label={`${subjectTypeLabel(e.subjectType)} ${e.subjectId}`.trim()} />
        : <span className="muted">—</span>),
      value: (e) => [e.subjectType, e.subjectId].filter(Boolean).join(" "),
    },
    {
      key: "_trail", header: "Trail", sortable: false, filterable: false, csv: false,
      render: (e) => (e.subjectType && e.subjectId
        ? <NavLink to="audit" opts={{ focus: `subject:${e.subjectType}:${e.subjectId}` }} title="This subject's full audit trail">Audit trail</NavLink>
        : <span className="muted">—</span>),
    },
  ];

  return (
    <div className="stack">
      <PageHeader lanes={["source", "det"]} laneLabels={{ det: "EXPORT BATCHES · DETERMINISTIC" }}
        status={<Badge kind="info">READ-ONLY CONSOLE</Badge>} />

      <StatGrid>
        <Stat label="Inbound events (recent)" value={activity.data ? inboundTotal : "—"} />
        <Stat label="Active connectors" value={activity.data ? `${activeConnectors} / ${CONNECTORS.length}` : "—"} />
        <Stat label="Outbound batches" value={batches.data ? batchList.length : "—"} />
        <Stat label="Records exported" value={batches.data ? recordsExported : "—"} />
      </StatGrid>

      <Fold label="Show the integration contracts">
        <Notice kind="info">
          Inbound connectors are governed by <span className="mono">com.helix.common.ingest</span> (Envelope → validate/map →
          idempotency guard). Outbound feeds are governed by the symmetric <span className="mono">com.helix.common.export</span>{" "}
          contract (idempotent <span className="mono">ExportBatch</span> per as-of day). Connector activity below is derived from the
          append-only audit trail — nothing here is a live socket, and ingest is advisory input that never moves an authoritative figure.
        </Notice>
      </Fold>

      <Card title="Inbound connectors"
        sub={`Reference adapters behind the canonical ingestion contract. Active means ingest activity on the trail within the last ${RECENT_DAYS} days.`}>
        <AsyncState q={activity} what="connector activity">
          {(a) => (
            <>
              {a.failed.length > 0 && (
                <DegradedNotice source={`Audit trail on ${a.failed.join(", ")}`}>those connectors' activity is not counted</DegradedNotice>
              )}
              {modes.data && modes.data.failed.length > 0 && (
                <DegradedNotice source="Connector mode">the published mode of {modes.data.failed.join(", ")} is not shown</DegradedNotice>
              )}
              {modes.error && <DegradedNotice source="Connector mode" error={modes.error}>published modes are not shown</DegradedNotice>}
              {liveConnectors.length > 0
                ? <div className="ih-connectors">{liveConnectors.map(connectorCard)}</div>
                : <div className="muted small">No connector has ingest activity on the trail in the last {RECENT_DAYS} days.</div>}
              {idleConnectors.length > 0 && (
                <Fold label="Show the connectors with no recent activity" count={idleConnectors.length}>
                  <div className="ih-connectors">{idleConnectors.map(connectorCard)}</div>
                </Fold>
              )}
            </>
          )}
        </AsyncState>
      </Card>

      <Card title="Outbound feeds"
        sub="Canonical downstream feeds — ERM (obligor risk), Finance/GL (provision entries), CPR (portfolio composition), CRILC (regulatory). Each batch is idempotent per as-of day.">
        <div className="muted small mb-8">
          Batches are generated on <NavLink to="exports">Downstream Exports</NavLink>, where each envelope and its records can be inspected. This console only reads them.
        </div>
        <AsyncState q={batches} what="export batches">
          {(list) => (
            <DataTable
              id="ih-export-batches"
              columns={batchCols}
              rows={list}
              rowKey={(b) => String(b.id)}
              initialPageSize={10}
              initialSort={{ key: "createdAt", dir: "desc" }}
              empty={<EmptyState glyph="⇪" title="No export batches yet"
                sub="A batch appears here once one is generated on Downstream Exports."
                action={<NavLink to="exports" kind="button">Open Downstream Exports</NavLink>} />}
            />
          )}
        </AsyncState>
      </Card>

      <Fold label="Show the event layer — append-only audit stream" count={activity.data ? streamRows.length : null}>
        <Card title="Event layer — append-only audit stream (not a message bus)"
          sub="The immutable audit trail across the counterparty, portfolio and origination services, filtered to SYSTEM, ingest and export events. A read-only projection of what already happened — not a live queue or broker.">
          <AsyncState q={activity} what="integration events">
            {() => (
              <DataTable
                id="ih-event-layer"
                columns={streamCols}
                rows={streamRows}
                rowKey={(e) => `${e._endpoint ?? e.service ?? "?"}-${e.id}`}
                initialPageSize={25}
                empty={<EmptyState glyph="≋" title="No integration events yet" sub="Events appear once a connector ingests or an export batch is generated." />}
              />
            )}
          </AsyncState>
        </Card>
      </Fold>
    </div>
  );
}
