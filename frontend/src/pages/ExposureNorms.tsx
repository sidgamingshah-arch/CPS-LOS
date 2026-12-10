/**
 * Exposure norms (B4) — limit-service's evaluation of a deal against the sector, unsecured, geography and
 * large-exposure (single-name, connected-group) norms, and what a breach did (or would do) to the DoA routing.
 *
 * Read-only and quoted: every figure is limit-service's (POST /limits/api/limits/norms/evaluate), in the ONE currency
 * the evaluation names with its basis; the escalation is decision-service's (the required authority is the higher
 * of the DoA tier and each breached norm's breach authority). The browser derives nothing — a norm that could not
 * be evaluated reads NOT EVALUATED with its reason, never WITHIN, and a figure the evaluation does not state reads
 * "Not stated", never 0.
 */
import { type ReactNode } from "react";
import { authorityLabel } from "../authz";
import { fmt, type ExposureNormRow, type ExposureNormsPreview, type ExposureNormsSection } from "../api";
import { DataTable, DeterministicBadge, Notice, StatusChip, humanize, type Col } from "../ui";

const NOT_STATED = "Not stated";

function money(v: number | null | undefined, ccy: string | null | undefined): ReactNode {
  if (v == null || !ccy) return <span className="muted">{NOT_STATED}</span>;
  return <span className="mono" title={fmt.moneyFull(v, ccy)}>{fmt.money(v, ccy)}</span>;
}

/** "Single name", "Group", "Sector", "Geography", "Unsecured". */
export const normLabel = (n: string) => humanize(n);

const names = (ns: string[] | undefined) => (ns ?? []).map(normLabel).join(", ");

/**
 * The norms table: one row per norm with its limit, the exposure after the deal, the headroom and the authority a
 * breach requires, plus the escalation line. `section` is routingBasis.exposureNorms (recorded) or the preview's.
 */
export function ExposureNormsTable({ section, id, preview }: {
  section: ExposureNormsSection | null | undefined; id: string; preview?: boolean;
}) {
  const ev = section?.evaluation;
  if (!ev) {
    return <span className="small muted">No exposure-norm evaluation is recorded on this decision (routed before the norms were evaluated at routing).</span>;
  }
  const ccy = ev.currency ?? null;
  const esc = section?.escalation;
  const cols: Col<ExposureNormRow>[] = [
    { key: "norm", header: "Norm", render: (n) => <span title={n.scope ?? undefined}>{normLabel(n.norm)}{n.key != null && n.key !== "" ? <span className="small muted"> · <span className="ref">{String(n.key)}</span></span> : null}</span> },
    { key: "status", header: "Status", render: (n) => <span title={n.reason ?? undefined}><StatusChip status={n.status} /></span> },
    { key: "limit", header: `Limit${ccy ? ` (${ccy})` : ""}`, align: "right", nowrap: true, render: (n) => (n.limit == null ? <span className="muted">—</span> : money(n.limit, ccy)) },
    { key: "exposureAfter", header: "Exposure after the deal", align: "right", nowrap: true, render: (n) => (n.exposureAfter == null ? <span className="muted">—</span> : money(n.exposureAfter, ccy)) },
    { key: "headroom", header: "Headroom", align: "right", nowrap: true, render: (n) => (n.headroom == null ? <span className="muted">—</span> : money(n.headroom, ccy)) },
    { key: "breachAuthority", header: "A breach requires", render: (n) => (n.breachAuthority ? authorityLabel(n.breachAuthority) : <span className="muted">{NOT_STATED}</span>) },
    { key: "reason", header: "Note", render: (n) => (n.reason ? <span className="small muted">{n.reason}</span> : <span className="small muted">{n.limitRule ?? ""}</span>) },
  ];
  return (
    <div className="stack" data-exposure-norms={preview ? "preview" : "recorded"}>
      <div className="row gap-6">
        <DeterministicBadge label={preview ? "EXPOSURE NORMS · PREVIEW · DETERMINISTIC" : "EXPOSURE NORMS · OF RECORD"} />
        {ev.pack?.code && <span className="small muted">pack <span className="ref">{ev.pack.code} v{ev.pack.version ?? "?"}</span></span>}
        <span className="small muted">in {ccy ?? NOT_STATED}{ev.basis ? ` · ${humanize(ev.basis)}` : ""}{ev.fx?.snapshotVersion != null ? ` · FX snapshot v${ev.fx.snapshotVersion}` : ""}</span>
      </div>
      <DataTable minimal id={id} rows={ev.norms ?? []} rowKey={(n) => n.norm} columns={cols} />
      {esc && (esc.breached ?? []).length > 0 ? (
        esc.lifted === true ? (
          <Notice kind="warn" title={`Escalated to ${authorityLabel(esc.requiredAuthority ?? "")}`}>
            Breached: {names(esc.breached)}. The DoA tier alone is {authorityLabel(esc.baseAuthority ?? "") || NOT_STATED}; a breach of
            {" "}{names(esc.breached)} requires {authorityLabel(esc.requiredByNorms ?? "")}, so the {preview ? "route will be" : "decision was"} routed there.
          </Notice>
        ) : esc.lifted === false ? (
          <Notice kind="info" title="Breach already within the routed authority">
            Breached: {names(esc.breached)}, which requires {authorityLabel(esc.requiredByNorms ?? "")} — already met by the DoA tier ({authorityLabel(esc.baseAuthority ?? "")}).
          </Notice>
        ) : (
          <Notice kind="warn" title="Exposure norm breached">
            Breached: {names(esc.breached)}, which requires at least {authorityLabel(esc.requiredByNorms ?? "")}. {esc.note}
          </Notice>
        )
      ) : (
        <span className="small muted">
          {(ev.notEvaluated ?? []).length > 0
            ? `Within every evaluated norm; not evaluated: ${names(ev.notEvaluated)}. `
            : "Within every exposure norm. "}
          The DoA routing is {preview ? "not changed by them" : "unchanged by them"}.
        </span>
      )}
      {section?.collateralCurrencyBasis && <span className="small muted">Collateral: {section.collateralCurrencyBasis}</span>}
    </div>
  );
}

/**
 * The exposure-norm half of the route's consequence text, from the read-only preview (null when it was not read;
 * `error` when it failed — the route itself then refuses while limit-service cannot evaluate the norms).
 */
export function normsConsequence(p: ExposureNormsPreview | null | undefined, error?: string | null): string {
  if (error) return `the exposure norms could not be read (${error}) — the route refuses, recording nothing, while limit-service cannot evaluate them`;
  const esc = p?.exposureNorms?.escalation;
  const ev = p?.exposureNorms?.evaluation;
  if (!ev || !esc) return "limit-service evaluates the exposure norms (sector, unsecured, geography, single-name and group) as it routes, and a breach lifts the required authority";
  if ((esc.breached ?? []).length === 0) {
    return `the exposure norms read within every evaluated norm now${(ev.notEvaluated ?? []).length > 0 ? ` (not evaluated: ${names(ev.notEvaluated)})` : ""}, so they do not change the DoA authority`;
  }
  if (esc.lifted === true) {
    return `the exposure norms read BREACHED now (${names(esc.breached)}): the route escalates from ${authorityLabel(esc.baseAuthority ?? "")} to ${authorityLabel(esc.requiredAuthority ?? "")}${p?.committeeMode ? ` — a committee, quorum ${p.quorumRequired ?? NOT_STATED}` : ""}`;
  }
  if (esc.lifted === false) {
    return `the exposure norms read BREACHED now (${names(esc.breached)}), requiring ${authorityLabel(esc.requiredByNorms ?? "")} — already met by the DoA tier (${authorityLabel(esc.baseAuthority ?? "")}); the breach is recorded on the decision`;
  }
  return `the exposure norms read BREACHED now (${names(esc.breached)}): the route requires at least ${authorityLabel(esc.requiredByNorms ?? "")}`;
}
