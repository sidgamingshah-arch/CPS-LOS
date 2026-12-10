/**
 * EcraReadout — what the ECRA_MAPPING rule pack WOULD consume for this obligor, beside the capital
 * figure of record it leaves untouched.
 *
 * Reads GET /counterparty/api/external-ratings/{cpRef}/ecra (a read-only, deterministic projection
 * over the same pack: which accepted external rating the selection rule picks, the internal-ladder
 * equivalent, the bucket and the risk weight the pack states for it). It never writes a capital
 * figure — the server says so on every response (authoritativeCapitalUnchanged) and the right-hand
 * pane shows the RWA and risk weight of record from risk-service. No model is involved anywhere,
 * so this readout never carries an AI chip.
 */
import { useState } from "react";
import { externalRatings, fmt } from "../api";
import {
  DeterministicBadge, GovSplit, GradeBadge, KeyValue, LoadingState, ErrorState, NavLink, Notice, Panel,
  StatusChip, Tabs, useAsync,
} from "../ui";

const CLASSES = ["CORPORATE", "BANK"] as const;

/** Risk Lab passes the risk summary's capital (code + version); Company Rating its document's `capitalPack`. */
function capitalPackLabel(capital: any): string {
  if (capital?.capitalPackCode) return `${capital.capitalPackCode}${capital.capitalPackVersion != null ? ` v${capital.capitalPackVersion}` : ""}`;
  return capital?.capitalPack ?? "—";
}

export function EcraReadout({ counterpartyRef, capital, currency }: {
  counterpartyRef?: string | null;
  /** The capital projection of record (risk summary `capital`), or null when none exists yet. */
  capital: any | null;
  currency?: string;
}) {
  const initial = String(capital?.exposureClass ?? "").toUpperCase() === "BANK" ? "BANK" : "CORPORATE";
  const [cls, setCls] = useState<string>(initial);
  const q = useAsync(
    () => (counterpartyRef ? externalRatings.ecra(counterpartyRef, cls) : Promise.resolve(null)),
    [counterpartyRef, cls],
  );

  if (!counterpartyRef) {
    return <Notice kind="warn">This deal names no counterparty reference, so no external-rating ECRA projection can be read.</Notice>;
  }

  const e = q.data;
  const ccy = currency;
  const advisory = (
    <div className="stack gap-6">
      <Tabs tabs={CLASSES.map((c) => ({ key: c, label: c === "BANK" ? "Bank" : "Corporate" }))} active={cls} onChange={setCls} />
      {q.loading && !e && <LoadingState label="Loading the ECRA projection" rows={2} />}
      {q.error && <ErrorState what="the ECRA projection" error={q.error} status={q.errorStatus} onRetry={q.reload} />}
      {e && !q.error && (
        <>
          <div className="row">
            {e.resolved
              ? <StatusChip status="RESOLVED" tone="ok" label="EXTERNAL RATING SELECTED" />
              : <StatusChip status="NONE" label="NO ELIGIBLE EXTERNAL RATING" />}
            {e.selectionRule && <span className="badge neutral nowrap">SELECTION · {String(e.selectionRule).replace(/_/g, " ")}</span>}
            {e.humanAcceptanceRequired && <span className="badge neutral nowrap" title="Only a human-accepted rating may feed the ECRA path">ACCEPTANCE REQUIRED</span>}
          </div>
          {e.reason && <div className="small muted">{e.reason}</div>}
          {e.resolved && (
            <KeyValue items={[
              ["Agency rating", e.agencyCode ? <span className="nowrap">{e.agencyCode} · <b>{e.agencyScaleValue ?? "—"}</b>{e.ratingType ? ` · ${e.ratingType}` : ""}</span> : "—"],
              ["Internal equivalent", e.internalEquivalentGrade
                ? <span className="row"><GradeBadge grade={e.internalEquivalentGrade} />{e.equivalenceNotch != null ? <span className="small muted">notch {e.equivalenceNotch}</span> : null}</span>
                : <StatusChip status={e.equivalenceStatus ?? "UNMAPPED"} />],
              ["ECRA bucket", e.ecraBucket ? <span className="nowrap">{e.ecraBucket}{e.ecraTable ? <span className="small muted"> · {e.ecraTable}</span> : null}</span> : "—"],
              ["Pack risk weight", e.ecraRiskWeight != null ? <span className="num">{fmt.pct(e.ecraRiskWeight, 0)}</span> : "—"],
              ["Pack", e.ecraPackCode ? `${e.ecraPackCode} v${e.ecraPackVersion ?? "?"}` : "—"],
            ]} />
          )}
          {((e.notes ?? []).length > 0 || (e.unmappedAgencyValues ?? []).length > 0) && (
            <Notice kind="info" title="Excluded or not mapped">
              <ul className="mb-0">
                {(e.notes ?? []).map((n: string, i: number) => <li key={`n-${i}`}>{n}</li>)}
                {(e.unmappedAgencyValues ?? []).map((u: string, i: number) => <li key={`u-${i}`}>No equivalence authored for {u} — UNMAPPED, never approximated</li>)}
              </ul>
            </Notice>
          )}
          <div>
            <NavLink to="counterparties" opts={{ cp: counterpartyRef, focus: "tab:external-ratings" }} kind="chip">
              External ratings for {counterpartyRef} →
            </NavLink>
          </div>
        </>
      )}
    </div>
  );

  const auth = capital ? (
    <KeyValue items={[
      ["RWA of record", <span className="num">{fmt.money(capital.rwa, ccy)}</span>],
      ["Applied risk weight", <span className="num">{fmt.pct(capital.appliedRiskWeight, 0)}</span>],
      ["Exposure class", capital.exposureClass ?? "—"],
      ["Capital pack", capitalPackLabel(capital)],
    ]} />
  ) : (
    <span className="small muted">No capital projection of record yet — <NavLink to="workspace" opts={{ focus: "section:capital" }}>compute capital on the Deal Workspace</NavLink>.</span>
  );

  // The server states authoritativeCapitalUnchanged on every response. Only while it says so does the
  // right-hand pane wear the UNCHANGED tag; otherwise the two panes are shown side by side, untagged.
  const notStated = !!e && e.authoritativeCapitalUnchanged !== true;
  if (!capital || notStated) {
    return (
      <div className="stack gap-6">
        {notStated && <Notice kind="warn">The ECRA projection did not state that the capital of record is unchanged.</Notice>}
        <Panel title="External rating → ECRA (what the pack would consume)" right={<DeterministicBadge label="DETERMINISTIC · ADVISORY" />}>{advisory}</Panel>
        <Panel title="Capital of record" right={<DeterministicBadge label="OF RECORD" />}>{auth}</Panel>
      </div>
    );
  }

  return (
    <GovSplit
      advisoryLane="det"
      advisoryLabel="External rating → ECRA (what the pack would consume)"
      advisory={advisory}
      authLabel="RWA and risk weight of record"
      auth={auth}
      authBadgeLabel="OF RECORD"
      unchangedLabel="OF RECORD · UNCHANGED"
    />
  );
}

export default EcraReadout;
