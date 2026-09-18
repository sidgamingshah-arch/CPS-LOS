import { useState } from "react";
import { collateralJourney, fmt } from "../api";
import { useApp } from "../app-context";
import {
  Badge, Button, Card, DeterministicBadge, EmptyState, Field, HumanBadge,
  Select, Stat, Toast, Unchanged, useAsync,
} from "../ui";

/**
 * The advanced collateral journey.
 *
 * An OBLIGOR-LEVEL holding is an asset the bank holds against a borrower rather than inside one
 * deal — it can exist before any application, and be allocated across several deals / borrowers
 * afterwards. Two things on this screen are the governance story:
 *
 *  1. The ALLOCATION CAP is enforced by the server, not by this form. The sum of the live slices
 *     can never exceed the asset's effective value (market value net of haircut); the headroom
 *     stat below is the deterministic read of that, and an over-allocation attempt is refused with
 *     the arithmetic spelled out.
 *  2. Everything advisory says so. Monitoring triggers are ADVISORY items raised from
 *     COLLATERAL_MASTER thresholds — they never move a figure. Climate bands are advisory until a
 *     SECOND named human confirms them (the capturer cannot). And the market value carries an
 *     UNCHANGED tag, because it moves only through the collateral-intel revaluation apply-gate —
 *     nothing on this screen writes it.
 */
function severityKind(sev?: string): string {
  if (sev === "BREACH") return "bad";
  if (sev === "WARN") return "warn";
  return "";
}

function statusKind(status?: string): string {
  if (status === "OPEN") return "warn";
  if (status === "ACKNOWLEDGED") return "";
  if (status === "CLOSED") return "ok";
  return "";
}

export default function CollateralJourney() {
  const { actor } = useApp();
  const [toast, setToast] = useState<{ text: string; err?: boolean } | null>(null);
  const [busy, setBusy] = useState(false);

  // obligor in focus + selected holding
  const [cpRef, setCpRef] = useState("");
  const [holdingId, setHoldingId] = useState("");

  const view = useAsync(() => (cpRef ? collateralJourney.obligor360(cpRef) : Promise.resolve(null)), [cpRef]);
  const holding = useAsync(
    () => (holdingId ? collateralJourney.holding(+holdingId) : Promise.resolve(null)), [holdingId]);
  const [scan, setScan] = useState<any | null>(null);
  // A holding's own revaluation rows. An obligor-level holding has no application reference, so
  // this is the only place a PENDING market-value movement in front of the apply-gate is visible.
  const revals = useAsync(
    () => (holdingId ? collateralJourney.holdingRevaluations(+holdingId) : Promise.resolve([] as any[])),
    [holdingId]);

  // create-holding form
  const [cType, setCType] = useState("PROPERTY");
  const [cDesc, setCDesc] = useState("");
  const [cMv, setCMv] = useState("");
  const [cHaircut, setCHaircut] = useState("0.40");
  const [cCcy, setCCcy] = useState("INR");
  const [cJur, setCJur] = useState("IN-RBI");

  // allocation form
  const [aRef, setARef] = useState("");
  const [aAmount, setAAmount] = useState("");
  const [hHaircut, setHHaircut] = useState("");

  // climate form
  const [climPhysical, setClimPhysical] = useState("");
  const [climTransition, setClimTransition] = useState("");
  const [climHazard, setClimHazard] = useState("");
  const [climSource, setClimSource] = useState("");

  // cash-margin form
  const [mDeriv, setMDeriv] = useState("");
  const [mProduct, setMProduct] = useState("IRS");
  const [mType, setMType] = useState("INITIAL");
  const [mAmount, setMAmount] = useState("");
  const [mMark, setMMark] = useState("0");
  const [mCcy, setMCcy] = useState("INR");

  const three60 = view.data as any;
  const h = holding.data as any;

  function reload() {
    view.reload();
    if (holdingId) {
      holding.reload();
      revals.reload();
    }
  }

  async function run(label: string, fn: () => Promise<any>) {
    setBusy(true);
    try {
      const out = await fn();
      setToast({ text: label });
      reload();
      return out;
    } catch (e: any) {
      setToast({ text: e.message, err: true });
      return null;
    } finally {
      setBusy(false);
    }
  }

  async function createHolding() {
    const made = await run("Obligor-level holding created", () => collateralJourney.createHolding({
      counterpartyRef: cpRef.trim(), collateralType: cType.trim(), description: cDesc.trim(),
      marketValue: +cMv, haircut: +cHaircut, currency: cCcy.trim(), jurisdiction: cJur.trim(),
    }, actor));
    if (made?.id) {
      setCDesc(""); setCMv("");
      setHoldingId(String(made.id));
    }
  }

  async function doScan() {
    setBusy(true);
    try {
      const r = await collateralJourney.scanObligor(cpRef.trim(), actor);
      setScan(r);
      setToast({
        text: `Scan: ${r.raised} raised · ${r.refreshed} refreshed · ${r.resolved} resolved`
          + (r.checksSkipped?.length ? ` · ${r.checksSkipped.length} unconfigured check(s) skipped` : ""),
      });
      reload();
    } catch (e: any) {
      setToast({ text: e.message, err: true });
    } finally {
      setBusy(false);
    }
  }

  const holdingOptions = (three60?.holdingsDetail ?? []).map((x: any) => ({
    code: String(x.id),
    label: `#${x.id} · ${x.collateralType} · ${fmt.money(x.marketValue, x.currency || "INR")}`
      + (x.obligorLevel ? " · obligor-level" : " · deal-scoped"),
  }));

  return (
    <div className="stack">
      <Toast msg={toast} onClose={() => setToast(null)} />

      <Card title="Collateral journey · obligor-level holdings"
        sub="An asset held against the borrower rather than inside one deal. Allocation across deals is capped server-side at the asset's effective value; monitoring triggers are advisory; the market value moves only through the revaluation apply-gate."
        right={<div className="gov-chips">
          <DeterministicBadge label="DETERMINISTIC · COVER" />
          <HumanBadge label="HUMAN-ALLOCATED" />
        </div>}>
        <div className="btnrow" style={{ alignItems: "flex-end", gap: 12, flexWrap: "wrap" }}>
          <Field label="Obligor ref" hint="counterparty reference, e.g. CP-XXXXXXXX">
            <input value={cpRef} onChange={(e) => setCpRef(e.target.value)} placeholder="CP-…" />
          </Field>
          <Button kind="subtle" onClick={reload} disabled={!cpRef.trim()}>Load 360</Button>
          <Button onClick={doScan} busy={busy} disabled={!cpRef.trim()}>Run monitoring scan</Button>
        </div>
      </Card>

      {three60 && (
        <Card title="Collateral 360"
          sub={`${three60.holdings} holding(s) — ${three60.obligorLevelHoldings} obligor-level, ${three60.dealScopedHoldings} deal-scoped`}
          right={<DeterministicBadge />}>
          <div className="statgrid">
            <Stat label="Market value" value={fmt.money(three60.totalMarketValue)} />
            <Stat label="Effective value (net of haircut)" value={fmt.money(three60.totalEffectiveValue)} />
            <Stat label="Allocated" value={fmt.money(three60.totalAllocated)} />
            <Stat label="Free cover (headroom)"
              value={fmt.money(three60.allocationHeadroom)}
              tone={three60.allocationHeadroom < 0 ? "bad" : undefined} />
            <Stat label="Open triggers" value={String(three60.openTriggers)}
              tone={three60.openTriggers > 0 ? "warn" : undefined} />
            <Stat label="Acknowledged" value={String(three60.acknowledgedTriggers ?? 0)} />
            <Stat label="Climate assessed / confirmed"
              value={`${three60.climateAssessed} / ${three60.climateConfirmed}`} />
            <Stat label="Cash-margin holdings" value={String(three60.cashMarginHoldings)} />
            <Stat label="Margin shortfall" value={fmt.money(three60.cashMarginShortfall)}
              tone={three60.cashMarginShortfall > 0 ? "bad" : undefined} />
          </div>
          {(three60.holdingsDetail ?? []).length === 0 ? (
            <EmptyState glyph="◴" title="No collateral on file for this obligor"
              sub="Create an obligor-level holding below — it needs no deal." />
          ) : (
            <div className="table-scroll">
              <table>
                <thead>
                  <tr>
                    <th>#</th><th>Shape</th><th>Type</th><th>Description</th>
                    <th>Market value</th><th>Haircut</th><th>Effective</th>
                    <th>Allocated</th><th>Headroom</th><th>Perfection</th><th>Climate</th><th>Triggers</th>
                  </tr>
                </thead>
                <tbody>
                  {three60.holdingsDetail.map((x: any) => (
                    <tr key={x.id} onClick={() => setHoldingId(String(x.id))} style={{ cursor: "pointer" }}>
                      <td className="mono">{x.id}</td>
                      <td>{x.obligorLevel
                        ? <Badge kind="ok">obligor-level</Badge>
                        : <Badge>deal-scoped</Badge>}</td>
                      <td>{x.collateralType}</td>
                      <td>{x.description}</td>
                      <td>{fmt.money(x.marketValue, x.currency || "INR")} <Unchanged label="APPLY-GATED" /></td>
                      <td className="mono">{(x.haircut * 100).toFixed(0)}%</td>
                      <td>{fmt.money(x.effectiveValue, x.currency || "INR")}</td>
                      <td>{fmt.money(x.allocatedTotal, x.currency || "INR")}</td>
                      <td style={{ color: x.allocationHeadroom < 0 ? "var(--bad)" : undefined }}>
                        {fmt.money(x.allocationHeadroom, x.currency || "INR")}</td>
                      <td>{x.perfectionStatus}</td>
                      <td>{x.climate
                        ? <Badge kind={x.climate.advisory ? "warn" : "ok"}>
                            {x.climate.physicalBand ?? "—"}{x.climate.advisory ? " · advisory" : " · confirmed"}
                          </Badge>
                        : <span className="muted">—</span>}</td>
                      <td>
                        {x.openTriggers > 0
                          ? <Badge kind="warn">{x.openTriggers} open</Badge>
                          : <span className="muted">0 open</span>}
                        {(x.acknowledgedTriggers ?? 0) > 0 &&
                          <> <Badge>{x.acknowledgedTriggers} ack</Badge></>}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </Card>
      )}

      <Card title="Create an obligor-level holding"
        sub="No application required — this is the independent journey. The supervisory haircut is stated explicitly; the market value captured here is the asset's opening valuation, and every later movement routes through the revaluation apply-gate.">
        <div className="btnrow" style={{ alignItems: "flex-end", gap: 12, flexWrap: "wrap" }}>
          <Field label="Type"><input value={cType} onChange={(e) => setCType(e.target.value)} style={{ width: 150 }} /></Field>
          <Field label="Description"><input value={cDesc} onChange={(e) => setCDesc(e.target.value)} placeholder="e.g. Warehouse, Plot 14 Pune" /></Field>
          <Field label="Market value"><input value={cMv} onChange={(e) => setCMv(e.target.value)} /></Field>
          <Field label="Haircut (fraction)"><input value={cHaircut} onChange={(e) => setCHaircut(e.target.value)} style={{ width: 90 }} /></Field>
          <Field label="Currency"><input value={cCcy} onChange={(e) => setCCcy(e.target.value)} style={{ width: 80 }} /></Field>
          <Field label="Jurisdiction"><input value={cJur} onChange={(e) => setCJur(e.target.value)} style={{ width: 110 }} /></Field>
          <Button onClick={createHolding} busy={busy}
            disabled={!cpRef.trim() || !cDesc.trim() || !cMv}>Create holding</Button>
        </div>
      </Card>

      {three60 && holdingOptions.length > 0 && (
        <Card title="Holding in focus" sub="Pick a holding (or click a row above) to allocate, assess or monitor it.">
          <Field label="Holding">
            <Select value={holdingId} onChange={setHoldingId} placeholder="— select holding —"
              autoSingle={false} options={holdingOptions} />
          </Field>
        </Card>
      )}

      {h && (
        <Card title={`Allocations · holding #${h.id}`}
          sub="One asset, several borrowers or deals. The server refuses any allocation that would take the live slices past the effective value — that cap is the feature."
          right={<div className="btnrow" style={{ gap: 8 }}>
            <DeterministicBadge label="CAP ENFORCED SERVER-SIDE" />
          </div>}>
          <div className="statgrid" style={{ marginBottom: 10 }}>
            <Stat label="Effective value" value={fmt.money(h.effectiveValue, h.currency || "INR")} />
            <Stat label="Allocated" value={fmt.money(h.allocatedTotal, h.currency || "INR")} />
            <Stat label="Headroom" value={fmt.money(h.allocationHeadroom, h.currency || "INR")}
              tone={h.allocationHeadroom < 0 ? "bad" : undefined} />
          </div>
          {h.obligorLevel ? (
            <>
              <div className="btnrow" style={{ alignItems: "flex-end", gap: 12, flexWrap: "wrap", marginBottom: 10 }}>
                <Field label="Deal reference"><input value={aRef} onChange={(e) => setARef(e.target.value)} placeholder="HLX-…" /></Field>
                <Field label="Amount"><input value={aAmount} onChange={(e) => setAAmount(e.target.value)} /></Field>
                <Button busy={busy} disabled={!aRef.trim() || !aAmount}
                  onClick={() => run("Allocated", () => collateralJourney.allocate(h.id, {
                    applicationReference: aRef.trim(), allocatedAmount: +aAmount,
                  }, actor))}>Allocate</Button>
              </div>
              <div className="btnrow" style={{ alignItems: "flex-end", gap: 12, flexWrap: "wrap", marginBottom: 10 }}>
                <Field label="Haircut (fraction)"
                  hint="the haircut IS the cap — raising it is refused while live allocations would no longer fit">
                  <input value={hHaircut} onChange={(e) => setHHaircut(e.target.value)} style={{ width: 90 }} />
                </Field>
                <Button kind="subtle" busy={busy} disabled={!hHaircut}
                  onClick={() => run("Haircut changed", () => collateralJourney.changeHaircut(h.id, {
                    haircut: +hHaircut, note: "changed from the collateral journey",
                  }, actor))}>Change haircut</Button>
              </div>
            </>
          ) : (
            <div className="muted" style={{ marginBottom: 10 }}>
              This holding is deal-scoped — it belongs wholly to its deal and is not allocatable.
              Only an obligor-level holding can be spread across deals.
            </div>
          )}
          {(h.allocations ?? []).length === 0 ? (
            <EmptyState glyph="◴" title="Not allocated yet" />
          ) : (
            <div className="table-scroll">
              <table>
                <thead>
                  <tr><th>#</th><th>Deal</th><th>Facility</th><th>Borrower</th><th>Amount</th>
                    <th>Status</th><th>Rev</th><th>By</th><th></th></tr>
                </thead>
                <tbody>
                  {h.allocations.map((a: any) => (
                    <tr key={a.id}>
                      <td className="mono">{a.id}</td>
                      <td className="mono">{a.applicationReference}</td>
                      <td className="mono">{a.facilityReference ?? "pooled"}</td>
                      <td className="mono">{a.counterpartyRef ?? "—"}</td>
                      <td>{fmt.money(a.allocatedAmount, a.currency || "INR")}</td>
                      <td><Badge kind={a.status === "ACTIVE" ? "ok" : ""}>{a.status}</Badge></td>
                      <td className="mono">{a.revisions}</td>
                      <td className="mono">{a.allocatedBy}</td>
                      <td>{a.status === "ACTIVE" && (
                        <Button kind="subtle" busy={busy}
                          onClick={() => run("Allocation released",
                            () => collateralJourney.releaseAllocation(a.id, { note: "released from UI" }, actor))}>
                          Release
                        </Button>
                      )}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </Card>
      )}

      {h && (revals.data ?? []).length > 0 && (
        <Card title={`Revaluations · holding #${h.id}`}
          sub="The ONLY path that moves a market value: a revaluation lands PENDING and a DIFFERENT named human applies it. Listed here because an obligor-level holding has no deal reference to file these under."
          right={<HumanBadge label="APPLY-GATED (SoD)" />}>
          <div className="table-scroll">
            <table>
              <thead>
                <tr><th>#</th><th>Trigger</th><th>Previous</th><th>New</th><th>LTV</th>
                  <th>Severity</th><th>State</th><th>Captured by</th><th>Applied by</th></tr>
              </thead>
              <tbody>
                {(revals.data ?? []).map((r: any) => (
                  <tr key={r.id}>
                    <td className="mono">{r.id}</td>
                    <td>{r.trigger}</td>
                    <td>{fmt.money(r.previousMarketValue, h.currency || "INR")}</td>
                    <td>{fmt.money(r.newMarketValue, h.currency || "INR")}</td>
                    <td className="mono">{fmt.num(r.ltvAfter)}</td>
                    <td><Badge kind={severityKind(r.alertSeverity)}>{r.alertSeverity}</Badge></td>
                    <td><Badge kind={r.confirmStatus === "APPLIED" ? "ok"
                      : r.confirmStatus === "PENDING" ? "warn" : ""}>{r.confirmStatus}</Badge></td>
                    <td className="mono">{r.triggeredBy}</td>
                    <td className="mono">{r.reviewedBy ?? "—"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <div className="muted" style={{ marginTop: 8 }}>
            Applying a PENDING row is done on the Deal Workspace / collateral-intel review gate — the
            capturer cannot apply their own.
          </div>
        </Card>
      )}

      {h && (
        <Card title={`Climate risk · holding #${h.id}`}
          sub="Physical / transition bands with their provenance. Bands are validated against the governed CODE_VALUE band sets when a bank has authored them. ADVISORY until a second named human confirms — the capturer cannot confirm their own assessment."
          right={<HumanBadge label="CAPTURE → CONFIRM (SoD)" />}>
          {h.climate && (
            <div className="statgrid" style={{ marginBottom: 10 }}>
              <Stat label="Physical band" value={h.climate.physicalBand ?? "—"} />
              <Stat label="Transition band" value={h.climate.transitionBand ?? "—"} />
              <Stat label="Source" value={h.climate.source ?? "—"} />
              <Stat label="Band set" value={h.climate.bandDomain ?? "—"} />
              <Stat label="State"
                value={<Badge kind={h.climate.advisory ? "warn" : "ok"}>
                  {h.climate.advisory ? "ADVISORY" : `CONFIRMED by ${h.climate.confirmedBy}`}
                </Badge>} />
            </div>
          )}
          <div className="btnrow" style={{ alignItems: "flex-end", gap: 12, flexWrap: "wrap" }}>
            <Field label="Physical band"><input value={climPhysical} onChange={(e) => setClimPhysical(e.target.value)} placeholder="e.g. HIGH" /></Field>
            <Field label="Transition band"><input value={climTransition} onChange={(e) => setClimTransition(e.target.value)} placeholder="e.g. ELEVATED" /></Field>
            <Field label="Hazard"><input value={climHazard} onChange={(e) => setClimHazard(e.target.value)} placeholder="e.g. FLOOD" /></Field>
            <Field label="Source (required)"><input value={climSource} onChange={(e) => setClimSource(e.target.value)} placeholder="vendor report / model / surveyor" /></Field>
            <Button busy={busy} disabled={!climSource.trim() || (!climPhysical.trim() && !climTransition.trim())}
              onClick={() => run("Climate assessment captured (advisory)",
                () => collateralJourney.captureClimate(h.id, {
                  physicalBand: climPhysical.trim() || undefined,
                  transitionBand: climTransition.trim() || undefined,
                  hazard: climHazard.trim() || undefined,
                  source: climSource.trim(),
                }, actor))}>Capture (advisory)</Button>
            {h.climate?.advisory && (
              <Button kind="primary" busy={busy}
                onClick={() => run("Climate assessment confirmed",
                  () => collateralJourney.confirmClimate(h.id, { note: "confirmed from UI" }, actor))}>
                Confirm as a second human
              </Button>
            )}
          </div>
        </Card>
      )}

      <Card title="Cash margin for derivatives"
        sub="Cash lodged against a named derivative under a CSA — its own collateral shape, with its own lien marking and a MARK (not an LTV) as its cover test. The lien marking is a separate named human from the one who lodged it.">
        <div className="btnrow" style={{ alignItems: "flex-end", gap: 12, flexWrap: "wrap" }}>
          <Field label="Derivative ref"><input value={mDeriv} onChange={(e) => setMDeriv(e.target.value)} placeholder="DRV-…" /></Field>
          <Field label="Product"><input value={mProduct} onChange={(e) => setMProduct(e.target.value)} style={{ width: 120 }} /></Field>
          <Field label="Margin type"><input value={mType} onChange={(e) => setMType(e.target.value)} style={{ width: 130 }} /></Field>
          <Field label="Cash lodged"><input value={mAmount} onChange={(e) => setMAmount(e.target.value)} /></Field>
          <Field label="Mark-to-market exposure"><input value={mMark} onChange={(e) => setMMark(e.target.value)} /></Field>
          <Field label="Currency"><input value={mCcy} onChange={(e) => setMCcy(e.target.value)} style={{ width: 80 }} /></Field>
          <Button busy={busy} disabled={!cpRef.trim() || !mDeriv.trim() || !mAmount}
            onClick={() => run("Cash margin lodged", () => collateralJourney.lodgeCashMargin({
              counterpartyRef: cpRef.trim(), currency: mCcy.trim(), marginType: mType.trim(),
              derivativeRef: mDeriv.trim(), derivativeProduct: mProduct.trim(),
              lodgedAmount: +mAmount, markToMarketExposure: +mMark || 0,
            }, actor))}>Lodge margin</Button>
        </div>
        {h?.cashMargin && (
          <div className="statgrid" style={{ marginTop: 12 }}>
            <Stat label="Derivative" value={h.cashMargin.derivativeRef} />
            <Stat label="Lodged cash" value={fmt.money(h.cashMargin.lodgedAmount, h.cashMargin.currency)} />
            <Stat label="Mark" value={fmt.money(h.cashMargin.markToMarketExposure, h.cashMargin.currency)} />
            <Stat label="Coverage" value={fmt.money(h.cashMargin.coverage, h.cashMargin.currency)}
              tone={h.cashMargin.covered ? undefined : "bad"} />
            <Stat label="Lien" value={<Badge kind={h.cashMargin.lienStatus === "LIEN_MARKED" ? "ok" : "warn"}>
              {h.cashMargin.lienStatus}</Badge>} />
          </div>
        )}
        {h?.cashMargin && h.cashMargin.lienStatus !== "LIEN_MARKED" && (
          <div className="btnrow" style={{ gap: 8, marginTop: 10 }}>
            <Button busy={busy}
              onClick={() => run("Lien marked", () => collateralJourney.markLien(
                h.cashMargin.id, { lienReference: "LIEN-" + h.cashMargin.derivativeRef }, actor))}>
              Mark lien
            </Button>
          </div>
        )}
      </Card>

      {scan && (
        <Card title="Monitoring scan"
          sub="Deterministic, SYSTEM-stamped and ADVISORY: a trigger raises a visible item and never moves a figure. Thresholds come from the COLLATERAL_MASTER — an unconfigured check does not run."
          right={<div className="gov-chips">
            <DeterministicBadge label="DETERMINISTIC · SCAN" />
            <Badge kind="warn">ADVISORY</Badge>
          </div>}>
          <div className="statgrid" style={{ marginBottom: 10 }}>
            <Stat label="Holdings scanned" value={String(scan.holdingsScanned)} />
            <Stat label="Raised" value={String(scan.raised)} tone={scan.raised > 0 ? "warn" : undefined} />
            <Stat label="Refreshed" value={String(scan.refreshed)} />
            <Stat label="Resolved" value={String(scan.resolved)} />
          </div>
          <div className="muted" style={{ marginBottom: 10 }}>
            Checks run: {(scan.checksRun ?? []).join(", ") || "—"}
          </div>
          {(scan.checksSkipped ?? []).length > 0 && (
            <div className="table-scroll" style={{ marginBottom: 12 }}>
              <table>
                <thead><tr><th>Skipped check</th><th>Config key that enables it</th><th>Why</th></tr></thead>
                <tbody>
                  {scan.checksSkipped.map((s: any) => (
                    <tr key={s.triggerType}>
                      <td>{s.triggerType}</td>
                      <td className="mono">{s.configKey}</td>
                      <td className="muted">{s.reason}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          {(scan.openItems ?? []).length === 0 ? (
            <EmptyState glyph="◴" title="No open triggers" sub="Nothing configured fired on this scope." />
          ) : (
            <div className="table-scroll">
              <table>
                <thead>
                  <tr><th>#</th><th>Holding</th><th>Trigger</th><th>Phase</th><th>Severity</th><th>Status</th>
                    <th>Observed</th><th>Threshold</th><th>From</th><th>Summary</th><th></th></tr>
                </thead>
                <tbody>
                  {scan.openItems.map((i: any) => (
                    <tr key={i.id}>
                      <td className="mono">{i.id}</td>
                      <td className="mono">#{i.collateralId}</td>
                      <td>{i.triggerType}</td>
                      <td><Badge>{i.phase}</Badge></td>
                      <td><Badge kind={severityKind(i.severity)}>{i.severity}</Badge></td>
                      <td><Badge kind={statusKind(i.status)}>{i.status}</Badge></td>
                      <td className="mono">{i.observedValue ?? "—"}</td>
                      <td className="mono">{i.thresholdValue ?? "—"}</td>
                      <td className="mono">{i.thresholdSource ?? "—"}</td>
                      <td>{i.summary}</td>
                      <td>
                        <div className="btnrow" style={{ gap: 6 }}>
                          {i.status === "OPEN" && (
                            <Button kind="subtle" busy={busy}
                              onClick={() => run("Trigger acknowledged", async () => {
                                const r = await collateralJourney.acknowledgeTrigger(
                                  i.id, { note: "acknowledged from UI" }, actor);
                                setScan(null);
                                return r;
                              })}>Ack</Button>
                          )}
                          <Button kind="subtle" busy={busy}
                            onClick={() => run("Trigger closed", async () => {
                              const r = await collateralJourney.closeTrigger(
                                i.id, { note: "closed from UI" }, actor);
                              setScan(null);
                              return r;
                            })}>Close</Button>
                        </div>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </Card>
      )}
    </div>
  );
}
