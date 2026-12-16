/**
 * ChargeRegistry — the collateral SOURCE-lane surfaces shared by the Deal Workspace collateral
 * section and the Collateral Journey holding focus (deal-workspace-collateral unit). Not a routed
 * screen: no PageHeader here.
 *
 *  - ChargePostureStrip: COVERAGE, not presence. The registry search posture is a deterministic
 *    read of what was searched; an empty findings list is never rendered as a "clean" badge, and
 *    whenever coverage < 1 the caveats are an always-visible warn Notice.
 *  - HoldingRegistry: bind the registry asset id, search the registry, the append-only search
 *    history, and the named-human prior-charge review (the ingesting actor is refused; a standing
 *    CONFIRMED ruling is only overwritten through an explicit "supersedes search #N" tick).
 *  - RevaluationTable: the ONLY path that moves a market value — a PENDING row is applied by a
 *    DIFFERENT named human than the one who captured or pulled it.
 *  - MarketDataControls: bind a holding to an instrument and pull the latest quote (simulated by
 *    default); the quote lands as a PENDING revaluation, never on the figure.
 */
import { useState } from "react";
import { collateralRegistry, marketData, origination, fmt, type ChargePosture, type ConnectorMode } from "../api";
import { useApp } from "../app-context";
import { sameActor } from "../authz";
import {
  Button, DataTable, DegradedNotice, DeterministicBadge, GateButton, HumanBadge, KeyValue, Notice,
  Panel, Progress, RefusalNotice, SimChip, SourceBadge, StatusChip, Unchanged, useAction, useAsync,
  type AsyncResult, type Col,
} from "../ui";

export type HoldingPosture = ChargePosture["holdingsDetail"][number];

/** A connector's posture; `null` when it could not be read (rendered as a degraded note, never guessed). */
export function useConnectorMode(read: () => Promise<ConnectorMode>): AsyncResult<ConnectorMode> {
  return useAsync(read, []);
}
export const isSimulated = (m?: ConnectorMode | null) => String(m?.mode ?? "").toUpperCase() === "SIMULATED";

export function postureIndex(p?: ChargePosture | null): Map<number, HoldingPosture> {
  const m = new Map<number, HoldingPosture>();
  for (const h of p?.holdingsDetail ?? []) m.set(Number(h.collateralId), h);
  return m;
}

/* ------------------------------------------------------------------ posture strip */

/**
 * The charge posture of a deal (top of the Workspace collateral section). Coverage first: the
 * counts are the server's, the caveats are shown whenever coverage < 1, and the unsearched
 * holdings are NAMED with a per-row "Search now".
 */
export function ChargePostureStrip({ q, mode, onSearched }: {
  q: AsyncResult<ChargePosture>; mode: AsyncResult<ConnectorMode>; onSearched: () => void;
}) {
  const { actor } = useApp();
  const act = useAction();
  if (q.loading && !q.data) return <div className="small muted" aria-busy="true">Reading charge posture…</div>;
  if (q.error || !q.data) {
    return <DegradedNotice source="Collateral registry" error={q.error}>charge posture is not shown</DegradedNotice>;
  }
  const p = q.data;
  const coverage = Number.isFinite(p.searchCoverage) ? p.searchCoverage : 0;
  const sim = isSimulated(mode.data);
  const unsearched = (p.holdingsDetail ?? []).filter((h) => !h.searched && h.registrable);
  const caveats = p.caveats ?? [];
  return (
    <Panel title="Charge posture" right={
      <span className="row gap-6">
        <DeterministicBadge label="CHARGE POSTURE · DETERMINISTIC" />
        <SourceBadge source={String(mode.data?.registry ?? "collateral registry")} simulated={sim} />
      </span>}>
      <div className="row">
        <StatusChip status={p.searchStatus} />
        <span className="grow">
          <Progress value={p.searchedHoldings} max={p.registrableHoldings || 1}
            tone={coverage >= 1 ? "ok" : "warn"}
            label={`${p.searchedHoldings} of ${p.registrableHoldings} registrable holding(s) searched`} />
        </span>
      </div>
      <KeyValue keyPrefix="posture" items={[
        ["Holdings", `${p.holdings} (${p.registrableHoldings} registrable)`],
        ["Prior-charge findings awaiting review", String(p.pendingReviewFindings)],
        ["Confirmed prior charges", String(p.confirmedPriorCharges)],
        ["Dismissed findings", String(p.dismissedFindings)],
      ]} />
      {mode.error && <DegradedNotice source="Registry mode" error={mode.error}>whether the registry feed is live is not shown</DegradedNotice>}
      {coverage < 1 && (
        <Notice kind="warn" title="Search coverage is incomplete">
          {caveats.length > 0 ? caveats.join(" ") : `${p.unsearchedHoldings} holding(s) have not been searched.`}
          {" "}No prior-charge finding on an unsearched holding means nothing — it was not looked for.
        </Notice>
      )}
      {unsearched.length > 0 && (
        <div className="mt-8">
          <div className="small muted">Not searched yet:</div>
          {unsearched.map((h) => (
            <div key={h.collateralId} className="row mt-4">
              <span className="ref">#{h.collateralId}</span>
              <span>{h.collateralType}{h.description ? ` · ${h.description}` : ""}</span>
              {h.registrableBasis === "ASSUMED_REGISTRABLE" && <StatusChip status="ASSUMED_REGISTRABLE" />}
              <Button size="sm" kind="ghost" busy={act.busy}
                onClick={() => act.run(() => collateralRegistry.search(Number(h.collateralId), actor), {
                  success: (r: any) => r?.warnings?.length ? `Searched — ${r.warnings.join(" · ")}` : "Registry searched",
                  reload: onSearched,
                })}>Search now</Button>
              {sim && <SimChip title="The registry feed is simulated in this deployment" />}
            </div>
          ))}
        </div>
      )}
      {act.refusal && <RefusalNotice message={act.refusal} />}
    </Panel>
  );
}

/** Per-holding registry cells for the collateral table (Registry ID · search · prior charge). */
export function RegistryIdCell({ hp, registryAssetId, collateralId, onChange, idStated = true }: {
  hp?: HoldingPosture; registryAssetId?: string | null; collateralId: number; onChange: () => void;
  /** false where the read in hand does not carry the bound id: render NOT STATED, never "unbound". */
  idStated?: boolean;
}) {
  const { actor } = useApp();
  const act = useAction();
  const id = registryAssetId ?? hp?.registryAssetId ?? null;
  return (
    <span className="row gap-6">
      {id ? <span className="ref" title="Registry asset id">{id}</span>
        : <span className="muted small">{idStated ? "unbound" : "not stated on this view"}</span>}
      <Button size="sm" kind="subtle" busy={act.busy} ariaLabel={`Bind registry asset id for holding ${collateralId}`}
        onClick={() => act.run((v) => collateralRegistry.bindAssetId(collateralId, String(v?.registryAssetId ?? "").trim(), actor), {
          confirm: {
            title: `Registry asset id · holding #${collateralId}`,
            body: "The identifier the collateral registry knows this asset by. A later search uses it; re-binding is audited.",
            confirmLabel: "Bind",
            fields: [{ name: "registryAssetId", label: "Registry asset id", required: true, initial: id ?? "" }],
          },
          success: "Registry asset id bound", reload: onChange,
        })}>{id ? "Re-bind" : "Bind"}</Button>
    </span>
  );
}

export function RegistrySearchCell({ hp }: { hp?: HoldingPosture }) {
  if (!hp) return <span className="muted">—</span>;
  if (!hp.searched) return <StatusChip status={hp.registrable ? "NOT_SEARCHED" : "NOT_APPLICABLE"} />;
  return (
    <span className="row gap-6">
      <StatusChip status={hp.registrySearchStatus ?? "SEARCHED"} />
      {hp.searchedAsOf && <span className="small muted nowrap">as of {fmt.date(String(hp.searchedAsOf))}</span>}
    </span>
  );
}

export function PriorChargeCell({ hp }: { hp?: HoldingPosture }) {
  if (!hp) return <span className="muted">—</span>;
  return (
    <span className="row gap-6">
      {hp.registrableBasis === "ASSUMED_REGISTRABLE" && <StatusChip status="ASSUMED_REGISTRABLE" />}
      <StatusChip status={hp.reviewStatus} />
      {hp.priorChargeStatus && <StatusChip status={hp.priorChargeStatus} label={`PRIOR CHARGE ${hp.priorChargeStatus.replace(/_/g, " ")}`} />}
    </span>
  );
}

/* ------------------------------------------------------------------ holding registry focus */

type Search = {
  id: number; collateralId: number; registryName?: string; assetIdentifier?: string; ownerName?: string;
  registrySearchStatus?: string; searchedAsOf?: string; chargesReported: number; charges?: any[];
  priorChargeReported: boolean; bankChargeFound: boolean; priorChargeBasis?: string; priorChargeHolder?: string;
  priorChargeAmount?: number | null; priorChargeDate?: string | null; priorChargeRanking?: number | null;
  reviewStatus: string; ingestedBy?: string; reviewedBy?: string; reviewedAt?: string; reviewNote?: string;
  supersededBySearchId?: number | null; sourceVendor?: string; createdAt?: string;
};

/**
 * A holding's charge registry: bind, search, the append-only search history and the named-human
 * prior-charge ruling. `currency` is the holding's own (for the finding's amount); `marketValue`
 * and `haircut` are shown with Unchanged — a registry ruling never moves them.
 */
export function HoldingRegistry({ collateralId, registryAssetId, registryIdStated = true, currency, marketValue, haircut, onChange }: {
  collateralId: number; registryAssetId?: string | null; registryIdStated?: boolean; currency?: string | null;
  marketValue?: number | null; haircut?: number | null; onChange?: () => void;
}) {
  const { actor } = useApp();
  const act = useAction();
  const mode = useConnectorMode(collateralRegistry.mode);
  const q = useAsync<Search[]>(() => collateralRegistry.searches(collateralId), [collateralId]);
  const rows = q.data ?? [];
  const latest = [...rows].sort((a, b) => b.id - a.id)[0];
  // The standing ruling on the collateral: an ACKNOWLEDGED (= CONFIRMED prior charge) search that
  // nothing superseded. Confirming another search would overwrite it, so the server demands an
  // explicit supersedesSearchId — the dialog makes that a tick the human has to give.
  const standing = rows.find((r) => r.reviewStatus === "ACKNOWLEDGED" && !r.supersededBySearchId);
  const reload = () => { q.reload(); onChange?.(); };
  const sim = isSimulated(mode.data);

  const review = (s: Search, acknowledge: boolean) => {
    const conflicting = acknowledge && standing && standing.id !== s.id ? standing : undefined;
    return act.run((v) => collateralRegistry.review(s.id, {
      acknowledge,
      ourRanking: acknowledge && String(v?.ourRanking ?? "").trim() ? Number(v?.ourRanking) : undefined,
      note: String(v?.note ?? "").trim() || undefined,
      supersedesSearchId: conflicting && v?.supersedes === true ? conflicting.id : undefined,
    }, actor), {
      confirm: {
        title: acknowledge ? `Acknowledge the prior charge on search #${s.id}` : `Dismiss the finding on search #${s.id}`,
        tone: acknowledge ? "default" : "danger",
        body: acknowledge
          ? "Records the reported prior charge as CONFIRMED on the holding, with the bank's ranking behind it. Market value and haircut are not changed."
          : "Records that the reported charge does not encumber this holding. The search row stays in the append-only history.",
        confirmLabel: acknowledge ? "Acknowledge" : "Dismiss",
        fields: [
          ...(acknowledge ? [{ name: "ourRanking", label: "Our charge ranking", kind: "number" as const, min: 1, hint: "1 = first charge" }] : []),
          { name: "note", label: acknowledge ? "Note" : "Reason for dismissing", kind: "textarea" as const, required: !acknowledge },
          ...(conflicting ? [{
            name: "supersedes", kind: "checkbox" as const, required: true,
            label: `This ruling supersedes the CONFIRMED ruling on search #${conflicting.id}`,
            hint: `Search #${conflicting.id} was acknowledged by ${conflicting.reviewedBy ?? "a named human"}; without this tick the server refuses to overwrite it.`,
          }] : []),
        ],
      },
      success: acknowledge ? "Prior charge acknowledged" : "Finding dismissed",
      reload,
      conflict: (m) => `The holding's prior-charge ruling changed or already exists — reload and, if you mean to replace it, tick "supersedes". (${m})`,
    });
  };

  const cols: Col<Search>[] = [
    { key: "id", header: "#", render: (s) => <span className="ref">#{s.id}</span>, value: (s) => s.id },
    { key: "searchedAsOf", header: "As of", render: (s) => (s.searchedAsOf ? fmt.date(s.searchedAsOf) : "—"), nowrap: true },
    { key: "registrySearchStatus", header: "Search", render: (s) => <StatusChip status={s.registrySearchStatus} /> },
    { key: "chargesReported", header: "Charges", align: "right", value: (s) => s.chargesReported },
    { key: "reviewStatus", header: "Review", render: (s) => (
      <span className="row gap-6"><StatusChip status={s.reviewStatus} />{s.supersededBySearchId ? <StatusChip status="SUPERSEDED" label={`SUPERSEDED BY #${s.supersededBySearchId}`} /> : null}</span>) },
    { key: "ingestedBy", header: "Ingested by", render: (s) => <span className="ref">{s.ingestedBy ?? "—"}</span> },
    { key: "reviewedBy", header: "Reviewed by", render: (s) => <span className="ref">{s.reviewedBy ?? "—"}</span> },
  ];

  return (
    <div className="stack">
      <div className="row">
        <span className="small muted">Registry asset id</span>
        <RegistryIdCell collateralId={collateralId} registryAssetId={registryAssetId ?? latest?.assetIdentifier ?? null}
          idStated={registryIdStated} onChange={reload} />
        <Button size="sm" busy={act.busy}
          onClick={() => act.run(() => collateralRegistry.search(collateralId, actor), {
            success: (r: any) => r?.warnings?.length ? `Searched — ${r.warnings.join(" · ")}` : "Registry searched", reload,
          })}>Search registry</Button>
        <SourceBadge source={String(mode.data?.registry ?? "collateral registry")} simulated={sim} />
        {mode.error && <span className="small muted">registry mode unreadable</span>}
      </div>
      <div className="row">
        <span className="small muted">Market value</span>
        <span className="num">{marketValue != null ? fmt.money(marketValue, currency ?? "") : "—"}</span>
        <span className="small muted">Haircut</span>
        <span className="num">{haircut != null ? fmt.pct(haircut, 0) : "—"}</span>
        <Unchanged label="UNCHANGED" />
        <span className="small muted">a registry ruling never moves either figure</span>
      </div>
      <DataTable id={`registry-searches-${collateralId}`} minimal columns={cols} rows={rows} rowKey={(s) => String(s.id)}
        loading={q.loading} error={q.error} initialSort={{ key: "id", dir: "desc" }}
        empty={<span className="muted">No registry search on this holding yet — a holding that was never searched has NO finding, not a clean one.</span>} />
      {latest && <FindingPanel s={latest} currency={currency} actor={actor} busy={act.busy} standing={standing}
        onReview={review} />}
      {act.refusal && <RefusalNotice message={act.refusal} />}
    </div>
  );
}

function FindingPanel({ s, currency, actor, busy, standing, onReview }: {
  s: Search; currency?: string | null; actor: string; busy: boolean; standing?: Search;
  onReview: (s: Search, acknowledge: boolean) => void;
}) {
  const ingester = sameActor(actor, s.ingestedBy);
  const reason = ingester ? `You (${actor}) ingested search #${s.id} — a different person must rule on it (SoD · REVIEWER ≠ INGESTING ACTOR)` : null;
  return (
    <Panel title={`Finding · search #${s.id}`} right={<HumanBadge label="SoD · REVIEWER ≠ INGESTING ACTOR" />}>
      <KeyValue keyPrefix={`finding-${s.id}`} items={[
        ["Charges reported", String(s.chargesReported)],
        ["Prior charge reported", s.priorChargeReported ? "Yes" : "No"],
        ["Holder", s.priorChargeHolder ?? "—"],
        ["Amount", s.priorChargeAmount != null ? fmt.money(s.priorChargeAmount, currency ?? "") : "—"],
        ["Date", s.priorChargeDate ? fmt.date(s.priorChargeDate) : "—"],
        ["Ranking", s.priorChargeRanking != null ? String(s.priorChargeRanking) : "—"],
        ["Our charge found", s.bankChargeFound ? "Yes" : "No"],
        ["Basis", s.priorChargeBasis ?? "—"],
      ]} />
      {standing && standing.id !== s.id && (
        <Notice kind="info">A CONFIRMED ruling already stands on search #{standing.id}. Acknowledging this one asks you to tick that it supersedes it.</Notice>
      )}
      {s.reviewStatus === "PENDING" ? (
        <div className="row mt-8">
          <GateButton allowed={!ingester} reason={reason} busy={busy} onClick={() => onReview(s, true)}>Acknowledge</GateButton>
          <GateButton allowed={!ingester} reason={reason} kind="ghost" busy={busy} onClick={() => onReview(s, false)}>Dismiss</GateButton>
        </div>
      ) : (
        <div className="row mt-8 small">
          <StatusChip status={s.reviewStatus} />
          {s.reviewedBy && <span>by <span className="ref">{s.reviewedBy}</span>{s.reviewedAt ? ` · ${fmt.dateTime(s.reviewedAt)}` : ""}</span>}
          {s.reviewNote && <span className="muted">“{s.reviewNote}”</span>}
        </div>
      )}
    </Panel>
  );
}

/* ------------------------------------------------------------------ revaluation apply-gate */

export type Revaluation = {
  id: number; collateralId: number; applicationReference?: string | null; previousMarketValue: number;
  newMarketValue: number; drawnExposure?: number; ltvBefore: number; ltvAfter: number; trigger?: string;
  alertSeverity?: string; ltvBreached?: boolean; ltvThreshold?: number; triggeredBy?: string;
  confirmStatus: string; reviewedBy?: string; reviewedAt?: string; instrumentRef?: string | null;
  sourceSystem?: string | null; sourceVendor?: string | null; observationAsOf?: string | null; createdAt?: string;
};

/**
 * Revaluation rows with the human apply-gate. Apply is refused (and pre-checked here) for the
 * human who captured or pulled the row; Reject stays open. A newer row makes an older one stale
 * (409 → "A newer revaluation exists — apply that one").
 */
export function RevaluationTable({ id, rows, currencyOf, loading, error, onChange }: {
  id: string; rows: Revaluation[]; currencyOf: (r: Revaluation) => string | null | undefined;
  loading?: boolean; error?: string | null; onChange: () => void;
}) {
  const { actor } = useApp();
  const act = useAction();
  const decide = (r: Revaluation, apply: boolean) => act.run((v) => origination.colReviewRevaluation(r.id, {
    apply, note: String(v?.note ?? "").trim() || undefined,
  }, actor), {
    confirm: {
      title: apply ? `Apply revaluation #${r.id} to holding #${r.collateralId}` : `Reject revaluation #${r.id}`,
      tone: apply ? "default" : "danger",
      body: apply
        ? `Moves the holding's market value of record from ${fmt.money(r.previousMarketValue, currencyOf(r) ?? "")} to ${fmt.money(r.newMarketValue, currencyOf(r) ?? "")}.`
        : "The holding's market value stays as it is.",
      confirmLabel: apply ? "Apply" : "Reject",
      fields: [{ name: "note", label: apply ? "Note" : "Reason", kind: "textarea", required: !apply }],
    },
    success: apply ? "Applied to the holding's market value" : "Revaluation rejected",
    reload: onChange,
    conflict: "A newer revaluation exists — apply that one",
  });
  const cols: Col<Revaluation>[] = [
    { key: "createdAt", header: "When", render: (r) => (r.createdAt ? fmt.dateTime(r.createdAt) : "—"), nowrap: true },
    { key: "collateralId", header: "Holding", render: (r) => <span className="ref">#{r.collateralId}</span>, value: (r) => r.collateralId },
    { key: "trigger", header: "Trigger", render: (r) => (
      <span className="row gap-6">
        <StatusChip status={r.trigger} tone={r.trigger === "MARKET_DATA" ? "info" : undefined} />
        {r.trigger === "MARKET_DATA" && <SourceBadge source={r.sourceVendor || "MARKET DATA"} asOf={r.observationAsOf ?? undefined} />}
      </span>) },
    { key: "mv", header: "Market value", align: "right", nowrap: true,
      render: (r) => <span>{fmt.money(r.previousMarketValue, currencyOf(r) ?? "")} → {fmt.money(r.newMarketValue, currencyOf(r) ?? "")}</span>,
      value: (r) => r.newMarketValue },
    { key: "ltv", header: "LTV before → after", align: "right", nowrap: true,
      render: (r) => <span className="row gap-6"><span className="num">{fmt.pct(r.ltvBefore, 1)} → {fmt.pct(r.ltvAfter, 1)}</span><DeterministicBadge label="LTV · DETERMINISTIC" /></span>,
      value: (r) => r.ltvAfter },
    { key: "alertSeverity", header: "Severity", render: (r) => <StatusChip status={r.alertSeverity} /> },
    { key: "confirmStatus", header: "State", render: (r) => <StatusChip status={r.confirmStatus} /> },
    { key: "triggeredBy", header: "Captured by", render: (r) => <span className="ref">{r.triggeredBy ?? "—"}</span> },
    { key: "act", header: "", sortable: false, filterable: false, csv: false, render: (r) => {
      if (r.confirmStatus !== "PENDING") return r.reviewedBy ? <span className="small muted">by <span className="ref">{r.reviewedBy}</span></span> : null;
      const own = sameActor(actor, r.triggeredBy);
      return (
        <span className="row gap-6">
          <GateButton size="sm" allowed={!own} busy={act.busy}
            reason={own ? "You captured or pulled this revaluation — a different person must apply it (SoD)" : null}
            onClick={() => decide(r, true)}>Apply</GateButton>
          <Button size="sm" kind="ghost" busy={act.busy} onClick={() => decide(r, false)}>Reject</Button>
        </span>
      );
    } },
  ];
  return (
    <>
      <DataTable id={id} minimal columns={cols} rows={rows} rowKey={(r) => String(r.id)} loading={loading} error={error}
        initialSort={{ key: "createdAt", dir: "desc" }} empty={<span className="muted">No revaluations captured yet.</span>} />
      {act.refusal && <RefusalNotice message={act.refusal} />}
    </>
  );
}

/* ------------------------------------------------------------------ market data */

/**
 * Bind a holding to a market instrument (audited) and pull the latest quote. A pulled quote lands
 * as a PENDING MARKET_DATA revaluation — the market value of record stays unchanged until a
 * different human applies it. Ingest warnings render inline.
 */
export function MarketDataControls({ collateralId, instrumentRef, quantity, onChange, instrumentStated = true }: {
  collateralId: number; instrumentRef?: string | null; quantity?: number | null; onChange: () => void;
  /** false where the read in hand does not carry the binding: render NOT STATED, never "not bound". */
  instrumentStated?: boolean;
}) {
  const { actor } = useApp();
  const act = useAction();
  const mode = useConnectorMode(marketData.mode);
  const sim = isSimulated(mode.data);
  const [warnings, setWarnings] = useState<string[]>([]);
  return (
    <div className="stack">
      <div className="row">
        <span className="small muted">Instrument</span>
        {instrumentRef ? <span className="ref">{instrumentRef}</span>
          : <span className="small muted">{instrumentStated ? "not bound" : "not stated on this view"}</span>}
        {quantity != null && <span className="small muted">× {quantity}</span>}
        <Button size="sm" kind="subtle" busy={act.busy}
          onClick={() => act.run((v) => origination.colBindInstrument(collateralId, {
            instrumentRef: String(v?.instrumentRef ?? "").trim(),
            quantity: String(v?.quantity ?? "").trim() ? Number(v?.quantity) : undefined,
          }, actor), {
            confirm: {
              title: `Bind holding #${collateralId} to a market instrument`,
              body: "An inbound quote for this instrument then creates a PENDING revaluation of this holding. Without a quantity, the quote is taken as the holding's total value.",
              confirmLabel: "Bind",
              fields: [
                { name: "instrumentRef", label: "Instrument reference", required: true, initial: instrumentRef ?? "" },
                { name: "quantity", label: "Units held", kind: "number", min: 0, hint: "Optional — blank means the quote is the total value" },
              ],
            },
            success: "Instrument bound", reload: onChange,
          })}>{instrumentRef || !instrumentStated ? "Bind / re-bind" : "Bind instrument"}</Button>
        <Button size="sm" kind="ghost" busy={act.busy}
          onClick={() => act.run((v) => marketData.pull(String(v?.instrument ?? instrumentRef ?? "").trim(), actor), {
            confirm: instrumentRef ? undefined : {
              title: "Pull the latest quote",
              confirmLabel: "Pull",
              fields: [{ name: "instrument", label: "Instrument reference", required: true }],
            },
            success: (r: any) => r?.accepted === false ? `Quote not admitted: ${r?.message ?? ""}` : "Quote pulled — a PENDING revaluation awaits a second human",
            onDone: (r: any) => setWarnings(Array.isArray(r?.warnings) ? r.warnings : []),
            reload: onChange,
          })}>Pull latest quote</Button>
        <SourceBadge source="MARKET DATA" simulated={sim} />
        {mode.error && <span className="small muted">market-data mode unreadable</span>}
      </div>
      {warnings.length > 0 && <Notice kind="warn" title="Ingest warnings">{warnings.join(" · ")}</Notice>}
      {act.refusal && <RefusalNotice message={act.refusal} />}
    </div>
  );
}
