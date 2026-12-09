/**
 * hub-request — the Request & structure stage summary (docs/CASE-NAV-PLAN.md §6.3; unit U3 case-nav-hubs-pre-sanction),
 * rendered in the case frame's stage summary strip (pages/hub-strip.tsx; the hub pages are retired). Default export, props StageSummaryProps { reference, deal, cs, viewer, inScope }.
 *
 *   Request definition  the facilities as the origination envelope states them (product, amount in its own
 *                       currency, tenor, sublimit / parent, interchangeable group); the proposed total with its
 *                       basis (case-header proposedExposure — never a cross-currency sum); the structure type;
 *                       the security offered (count and types from the envelope's collateral rows — offered vs
 *                       assessed vs perfected cover is NOT computed, audit CR-08).
 *   Counterparty        KYC status, verified-at or NOT STATED, the group tag, and the line that KYC is not a
 *                       routing precondition in this deployment (audit CR-07).
 *
 * Hub-only read: the envelope (origination GET /applications/{ref}/envelope) under the shared `env|` case key —
 * the same read the case state and the header make for an unrouted deal. Out of scope (§4) it is ONE Notice.
 * It never writes (lint nba-no-write).
 */
import { useMemo, type ReactNode } from "react";
import { fmt, origination } from "../api";
import type { StageSummaryProps } from "../case-state";
import { StageSummaryPlaceholder } from "../case-frame";
import { isRouted } from "../case-rules";
import { proposedExposure } from "../case-header";
import { Card, DataTable, DegradedNotice, NavLink, Panel, StatusChip, type Col } from "../ui";
import {
  FigureText, Facts, NotStated, Reading, StageLine, arr, countBy, dealVersion, decisionRowOf, failedText, human, num, okv as okFact, str, up, useHubRead,
} from "./hub-pre-common";
import { HubLayout, type HubTile } from "./hub-layout";

export default function RequestSummary({ reference, deal, cs, inScope, readiness }: StageSummaryProps) {
  if (!inScope) return <StageSummaryPlaceholder stage="request" cs={cs} inScope={false} />;
  return <RequestBody reference={reference} deal={deal} cs={cs} readiness={readiness} />;
}

/** One row of the facility table: a main-line facility, or a sublimit carved inside its parent. */
type LineRow = {
  key: string; kind: "facility" | "sublimit"; ref: string; product: string | null; amount: number | null; currency: string | null;
  tenor: number | null; parent: string | null; group: string | null; primary: boolean;
};

/** The envelope's facilities flattened: each main line, then its sublimits (as the envelope lists them). */
function lineRows(env: any): LineRow[] {
  const out: LineRow[] = [];
  for (const f of arr(env?.facilities)) {
    const ref = str(f?.reference) ?? `facility ${f?.ordinal ?? "?"}`;
    const groups = arr(f?.interchangeabilityGroups).map((g) => str(g?.groupKey)).filter((x): x is string => !!x);
    out.push({
      key: `f-${f?.id ?? ref}`, kind: "facility", ref, product: str(f?.facilityType), amount: num(f?.amount), currency: str(f?.currency),
      tenor: num(f?.tenorMonths), parent: null, group: groups.length ? groups.join(", ") : null, primary: f?.primary === true,
    });
    for (const s of arr(f?.sublimits)) {
      out.push({
        key: `s-${s?.id ?? `${ref}-${s?.code}`}`, kind: "sublimit", ref: str(s?.code) ?? "sublimit", product: str(s?.productType),
        amount: num(s?.amount), currency: str(s?.currency), tenor: num(s?.tenorMonths), parent: ref, group: str(s?.interchangeableGroup), primary: false,
      });
    }
  }
  return out;
}

const LINE_COLS: Col<LineRow>[] = [
  { key: "ref", header: "Line", nowrap: true, render: (r) => r.kind === "facility"
    ? <span><span className="ref">{r.ref}</span>{r.primary ? <span className="small muted"> · primary</span> : null}</span>
    : <span className="small">↳ sublimit <span className="ref">{r.ref}</span></span> },
  { key: "product", header: "Product", render: (r) => (r.product ? human(r.product) : <span className="muted">not stated</span>), value: (r) => r.product ?? "" },
  { key: "amount", header: "Amount", align: "right", nowrap: true,
    // Each line in its OWN currency: nothing is added across lines here (the total, with its basis, is below).
    render: (r) => (r.amount != null && r.currency ? <span className="num">{fmt.money(r.amount, r.currency)}</span> : <span className="muted">not stated</span>),
    value: (r) => r.amount ?? 0 },
  { key: "tenor", header: "Tenor", nowrap: true, render: (r) => (r.tenor != null ? `${r.tenor} months` : <span className="muted">not stated</span>), value: (r) => r.tenor ?? 0 },
  { key: "parent", header: "Sublimit of", nowrap: true, render: (r) => (r.parent ? <span className="ref">{r.parent}</span> : <span className="muted">main line</span>), value: (r) => r.parent ?? "" },
  { key: "group", header: "Group", title: "Interchangeable group: a pool of sublimits sharing one combined cap", render: (r) => (r.group ? <span className="ref">{r.group}</span> : <span className="muted">none</span>), value: (r) => r.group ?? "" },
];

function RequestBody({ reference, deal, cs, readiness }: { reference: string; deal: any; cs: StageSummaryProps["cs"]; readiness?: ReactNode }) {
  const version = dealVersion(cs, deal);
  const dec = okFact(cs.facts.decision);
  const routed = isRouted(dec);
  const decRow = decisionRowOf(cs);
  const decisionError = failedText(cs.facts.decision);
  // The facility rows: the envelope (shared `env|` key — the case state and the header read it for an unrouted deal).
  const env = useHubRead<any>("env", reference, version, !!reference, () => origination.envelope(reference));
  const rows = useMemo(() => lineRows(env.data), [env.data]);
  const mainLine = rows.filter((r) => r.kind === "facility").length;
  const proposed = cs.facts.decision.s === "loading" || (!decRow?.routingBasis && env.loading)
    ? null
    : proposedExposure(decRow, env.data, deal, { decision: decisionError, envelope: env.error });
  const collaterals = arr(env.data?.collaterals);
  const types = countBy(collaterals, (c) => up(c?.collateralType));
  const struct = cs.facts.structure;
  const structure = struct.s === "ok" ? (human(struct.v.structureType) || "STANDARD") : struct.s === "none" ? "STANDARD (no specialised structure recorded)" : null;
  const cpFact = cs.facts.counterparty;
  const cp = okFact(cpFact);
  const cpRef = str(deal?.counterpartyRef) ?? cp?.reference ?? null;

  // The tiles: what is asked for, and on what. Each figure is the one the full record below quotes.
  const sublimits = rows.filter((r) => r.kind === "sublimit").length;
  const facilityCount = routed ? dec!.facilityCount : env.loading || env.error ? null : mainLine;
  const kyc = cp?.kycStatus ? human(cp.kycStatus) : null;
  const tiles: HubTile[] = [
    { key: "facilities", label: "Facilities", value: facilityCount != null ? String(facilityCount) : "—",
      note: routed ? "main line(s) as routed" : sublimits ? `main line(s) · ${sublimits} sublimit(s)` : "main line(s)", to: "workspace" },
    { key: "proposed", label: "Proposed total", value: proposed ? (proposed.state === "STATED" ? fmt.money(proposed.amount, proposed.currency) : "Not stated") : "…",
      word: !proposed || proposed.state !== "STATED", note: proposed?.state === "STATED" ? (proposed.source === "ROUTING_BASIS" ? "as routed" : proposed.source === "ENVELOPE" ? "from the facilities" : "the requested amount") : undefined },
    { key: "security", label: "Security", value: env.loading ? "…" : env.error ? "—" : String(collaterals.length),
      note: types.length ? types.map((t) => `${human(t.k)}${t.n > 1 ? ` ×${t.n}` : ""}`).join(" · ") : "none offered", to: "workspace", opts: { focus: "section:collateral" } },
    { key: "kyc", label: "KYC", value: kyc ? kyc.charAt(0) + kyc.slice(1).toLowerCase() : cpFact.s === "loading" ? "…" : "Not stated", word: true,
      tone: up(cp?.kycStatus) === "VERIFIED" ? "ok" : cp?.kycStatus ? "warn" : undefined,
      note: cp ? (cp.groupId != null && cp.groupId !== "" ? `group #${cp.groupId}` : "no group tagged") : undefined,
      to: "counterparties", opts: cpRef ? { cp: cpRef } : undefined },
  ];
  // Origination's own structure-lock verdict (quoted by the case view), never re-derived here.
  const lk = okFact(cs.facts.structureLock);
  const status = lk?.locked
    ? <>Locked: the request changes only through an amendment (<span className="mono">STRUCTURE_LOCKED</span>).</>
    : lk ? <>Open: facilities, sublimits and collateral can still change on the case file.</>
    : <>The request as origination records it{cs.facts.structureLock?.s === "failed" ? "; the structure lock verdict could not be read" : ""}.</>;
  return (
    <div data-stage-summary="request">
    <HubLayout stage="request" tiles={tiles} status={status} readiness={readiness}
      detailsLabel="Show the full request — facilities, structure, security and counterparty">
    <Card title="Request definition" sub="The deal's request as origination records it: facilities, structure, security offered and the counterparty.">
      <div className="stack" data-request-record="">
        <StageLine stage="request" cs={cs} />
        <div className="hub-sections">
          <Panel title="Facilities">
            {env.error ? (
              <DegradedNotice source="Deal envelope" error={env.error}>the facility rows are not shown</DegradedNotice>
            ) : (
              <div className="stack" data-hub-facilities={env.loading ? "loading" : String(mainLine)}>
                <DataTable minimal={rows.length <= 12} id="hub-request-facilities" rows={rows} rowKey={(r) => r.key} columns={LINE_COLS}
                  loading={env.loading} empty={<span className="muted">No proposed facility yet: routing would count the requested amount.</span>} />
                <span className="hub-note">Sublimits and interchangeable groups are carved inside their parent facility and are not added to the total.</span>
              </div>
            )}
          </Panel>
          <Panel title="Proposed total and structure">
            <Facts id="request-total" items={[
              ["Main-line facilities", routed
                ? (dec!.facilityCount != null ? <span data-fact-value="facility-count">{dec!.facilityCount} as routed</span>
                  : <NotStated why="the routed decision states no facility count (a legacy row)" />)
                : env.loading ? <Reading /> : env.error ? <NotStated why="the deal envelope could not be read" /> : <span data-fact-value="facility-count">{mainLine}</span>],
              ["Proposed total", proposed ? <FigureText f={proposed} /> : <Reading />],
              ["Requested amount", num(deal?.requestedAmount) != null && str(deal?.currency)
                ? <span><span className="num">{fmt.money(deal.requestedAmount, deal.currency)}</span> <span className="hub-note">captured input on the application</span></span>
                : <NotStated why="the application states no requested amount in a currency" />],
              ["Structure", structure ?? (struct.s === "failed" ? <NotStated why={`the deal structure could not be read (${struct.error})`} /> : <Reading />)],
              ...(routed ? [["Locked", <span key="l">since routing — <span className="mono">STRUCTURE_LOCKED</span>: the request changes only through an amendment</span>] as [string, JSX.Element]] : []),
            ]} />
          </Panel>
          <Panel title="Security offered">
            {env.error ? <DegradedNotice source="Deal envelope" error={env.error}>the collateral rows are not shown</DegradedNotice>
              : env.loading ? <Reading /> : (
                <div className="stack" data-hub-security={String(collaterals.length)}>
                  <Facts id="request-security" items={[
                    ["Collateral items", String(collaterals.length)],
                    ["Types", types.length ? types.map((t) => `${human(t.k)}${t.n > 1 ? ` ×${t.n}` : ""}`).join(" · ") : <span className="muted">none offered</span>],
                  ]} />
                  <span className="hub-note">Offered vs assessed vs perfected cover is not computed here (audit CR-08); the collateral screens hold each item&apos;s value, haircut and perfection.</span>
                  <div className="hub-links">
                    <NavLink to="collateraljourney" opts={cpRef ? { cp: cpRef } : undefined} kind="chip">Collateral Journey</NavLink>
                    <NavLink to="workspace" opts={{ focus: "section:collateral" }} kind="chip">Collateral on the case file</NavLink>
                  </div>
                </div>
              )}
          </Panel>
          <Panel title="Counterparty">
            <div className="stack" data-hub-counterparty={cpRef ?? ""}>
              <Facts id="request-cp" items={[
                ["Counterparty", <span key="c">{str(deal?.counterpartyName) ?? cp?.reference ?? "not stated"}{cpRef ? <> · <span className="ref">{cpRef}</span></> : null}</span>],
                ["KYC status", cp ? (cp.kycStatus ? <StatusChip status={cp.kycStatus} /> : <NotStated why="the counterparty record states no KYC status" />)
                  : cpFact.s === "loading" ? <Reading /> : <NotStated why={failedText(cpFact) ? `the counterparty record could not be read (${failedText(cpFact)})` : "the counterparty record was not found"} />],
                ["KYC verified at", cp ? (cp.verifiedAt ? fmt.date(cp.verifiedAt) : <NotStated why="the counterparty record states no verification date" />) : cpFact.s === "loading" ? <Reading /> : <NotStated why="the counterparty record was not read" />],
                ["Group", cp ? (cp.groupId != null && cp.groupId !== "" ? `tagged #${cp.groupId}` : "not tagged") : cpFact.s === "loading" ? <Reading /> : <NotStated why="the counterparty record was not read" />],
              ]} />
              <span className="hub-note">KYC is not a routing precondition in this deployment (audit CR-07): the credit decision routes whatever the KYC status reads.</span>
              <div className="hub-links">
                <NavLink to="counterparties" opts={cpRef ? { cp: cpRef } : undefined} kind="chip">Counterparty file</NavLink>
                <NavLink to="structuring" kind="chip">Deal structuring</NavLink>
              </div>
            </div>
          </Panel>
        </div>
      </div>
    </Card>
    </HubLayout>
    </div>
  );
}
