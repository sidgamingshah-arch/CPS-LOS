// Rating calibration pins + the RATING_PD_MAP Calibration Impact Preview (step 3b, risk half).
//
// Nothing on this page is produced by a model: a calibration is human-authored (or imported) and
// dual-signed in config-service, the pins are copied from the packs a rating actually used, and the
// preview is deterministic arithmetic over the current book. So it uses DeterministicBadge /
// HumanBadge / Unchanged only — never an AI badge, and no advisory split frame either: there is no
// advisory output here, only a candidate figure set beside the figures of record.
import React, { useEffect, useState } from "react";
import { calibration, config, fmt } from "../api";
import type { CalibrationPreview as Preview, CalibrationGradeImpact } from "../api";
import { useApp } from "../app-context";
import {
  AsyncState, Badge, Button, Card, DataTable, DegradedNotice, DeterministicBadge, EmptyState, GradeBadge, HumanBadge,
  InfoDot, KeyValue, NavLink, Notice, PageHeader, Select, StatusChip, Unchanged, useAsync,
} from "../ui";

const STORAGE_KEY = "helix.calibrationPreview.packId";

/** The one-line label naming the calibration a rating was rated under. */
export function calibrationLabel(rating: any): string {
  if (!rating) return "";
  if (rating.pdPackCode == null && rating.pdPackVersion == null) return "CALIBRATION NOT PINNED";
  if (rating.pdPackVersion === 0 || rating.calibrationSource === "BUILT_IN") return "BUILT-IN PD PACK";
  const cal = rating.scoreBreakdown?.pdCalibration?.calibration ?? {};
  let out = `RATING_PD_MAP ${rating.jurisdiction ?? ""} v${rating.pdPackVersion}`;
  switch (rating.calibrationSource) {
    case "AUTOSCORING":
      out += ` · AUTOSCORING ${cal.modelCode ?? ""} ${cal.revision != null ? "r" + cal.revision : (rating.calibrationRef ?? "")}`;
      break;
    case "RULE_PACK":
      out += " · RULE PACK";
      break;
    case "PARTIAL_PACK":
      out += " · PARTIAL PACK";
      break;
    default:
      out += " · SOURCE NOT RECORDED";
  }
  if (rating.modelKey) out += ` · MODEL ${rating.modelKey} v${rating.modelVersion ?? "?"}`;
  if (rating.pinBasis === "BACKFILLED") out += " · backfilled";
  return out.replace(/\s+/g, " ").trim();
}

/** Provenance chip for the calibration a rating is pinned to. Deterministic, never AI. */
export function CalibrationChip({ rating, compact }: { rating: any; compact?: boolean }) {
  if (!rating) return null;
  const text = calibrationLabel(rating);
  if (text === "CALIBRATION NOT PINNED") {
    return (
      <span className="gov-badge" title="Rated before calibration pinning (risk V109.15) and its PD pack could not be reconstructed truthfully">
        CALIBRATION NOT PINNED
      </span>
    );
  }
  if (text === "BUILT-IN PD PACK") {
    return (
      <span title="rated while config-service was unreachable — PD from the built-in conservative table">
        <DeterministicBadge label="BUILT-IN PD PACK" />
      </span>
    );
  }
  const missing: string[] = rating.scoreBreakdown?.pdCalibration?.missingGrades ?? [];
  const chip = rating.calibrationSource === "PARTIAL_PACK"
    ? <Badge kind="warn">{text}</Badge>
    : <DeterministicBadge label={text} />;
  if (compact) return chip;
  const details = (
    <div>
      <div>PD pack: {rating.pdPackCode} v{rating.pdPackVersion}{rating.pdPackId != null ? ` (id ${rating.pdPackId})` : ""}</div>
      <div>LGD pack: {rating.lgdPackCode ?? "—"} v{rating.lgdPackVersion ?? "—"}</div>
      <div>Scorecard pack: {rating.scorecardPackCode ?? "—"} v{rating.scorecardPackVersion ?? "—"}</div>
      <div>Model of record: {rating.modelKey ? `${rating.modelKey} v${rating.modelVersion}` : "none (scorecard)"}</div>
      <div>Calibration ref: {rating.calibrationRef ?? "—"}</div>
      <div>Pin basis: {rating.pinBasis ?? "—"}</div>
      {missing.length > 0 && <div>Grades the pack does not carry: {missing.join(", ")}</div>}
      <div>Overrides and modifiers remap PD through this pinned pack, never the one active now.</div>
    </div>
  );
  return (
    <span className="row gap-6">
      {chip}
      <InfoDot title="Calibration of record" text={details} />
    </span>
  );
}

/** Nav-free entry point for other screens (e.g. Rule Packs): remember the pack, then navigate. */
export function openCalibrationPreview(nav: ((v: string) => void) | null, packId: number) {
  try {
    sessionStorage.setItem(STORAGE_KEY, String(packId));
  } catch {
    /* storage unavailable: the page still opens with its own picker */
  }
  if (nav) {
    nav("calibrationpreview");
  } else {
    window.dispatchEvent(new CustomEvent("helix:navigate", { detail: "calibrationpreview" }));
  }
}

// EAD / EL arrive with no currency (the API sums each deal in its own currency): quoted verbatim.
const amt = (v: number | null | undefined) => (v == null ? "—" : fmt.num(v, 0));
const bps = (v: number | null | undefined) => (v == null ? "—" : fmt.num(v, 2));
const pd3 = (v: number | null | undefined) => (v == null ? "—" : fmt.pct(v, 3));

function sideItems(title: string, side: any): Array<[React.ReactNode, React.ReactNode]> {
  if (!side) return [[title, "none — this jurisdiction has no effective RATING_PD_MAP; compared against the built-in table"]];
  const items: Array<[React.ReactNode, React.ReactNode]> = [
    [title, <span className="ref">{side.code} v{side.version} (id {side.id})</span>],
    ["Status", <StatusChip status={side.status ?? (side.active ? "ACTIVE" : side.fullySignedOff ? "SUPERSEDED" : "DRAFT")} />],
    ["Created by", <span className="ref">{side.createdBy ?? "—"}</span>],
    ["Calibration source", `${side.calibrationSource}${side.calibrationRef ? ` · ${side.calibrationRef}` : ""}`],
  ];
  if (side.calibrationSource === "AUTOSCORING") {
    items.push(["Auto-scoring revision", <span className="ref">{side.calibration?.modelCode} · {side.calibration?.revisionId}</span>]);
  }
  items.push(["Coverage", `${side.coverage}${(side.missingGrades ?? []).length ? ` (missing ${side.missingGrades.join(", ")})` : ""}`]);
  return items;
}

/**
 * The read-only impact preview of one RATING_PD_MAP version. Re-run only GETs again. Rendered on its
 * own screen and inside the Rule Packs preview dialog (no PageHeader — it is a panel).
 */
export function CalibrationPreviewPanel({ packId, onLoaded }: { packId: number; onLoaded?: (p: Preview) => void }) {
  const q = useAsync<Preview>(() => calibration.preview({ packId }), [packId]);
  useEffect(() => {
    if (q.data && onLoaded) onLoaded(q.data);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [q.data]);
  return (
    <Card title="Calibration impact preview"
          sub={q.data
            ? `RATING_PD_MAP · ${q.data.jurisdiction} · candidate v${q.data.candidate?.version} vs ${q.data.active ? `active v${q.data.active.version}` : "built-in table (no active pack)"}`
            : `RATING_PD_MAP pack id ${packId}`}
          right={<HumanBadge label="DUAL SIGN-OFF" />}>
      <AsyncState q={q} what="the calibration impact preview">
        {(p) => {
          const bh = p.routing?.belowHurdleIndicative ?? ({} as any);
          return (
            <div className="stack">
              <div className="row">
                <DeterministicBadge label="DETERMINISTIC · IMPACT PREVIEW" />
                <Unchanged label="OF RECORD · UNCHANGED" />
                <span className="small muted">existing ratings stay pinned to the calibration they were rated under</span>
              </div>
              <Notice kind="info" title="No retroactive movement">{p.noRetroactiveMovement}</Notice>
              <p className="muted mb-0">
                <b>No outcome-based discriminatory evidence</b> — {p.evidence?.statement}
              </p>
              <div className="grid cols-2">
                <KeyValue keyPrefix="cand" items={sideItems("Candidate", p.candidate)} />
                <KeyValue keyPrefix="act" items={sideItems("Active", p.active)} />
              </div>
              {p.activeBasis && <p className="muted small mb-0">{p.activeBasis}</p>}
              <Notice kind="warn" title="Amounts carry no currency">
                {(p.totals?.amountBasis || "EAD and EL are summed as the risk service returns them").replace(/\.?\s*$/, ".")} Quoted verbatim, not converted here.
              </Notice>
              <DataTable<CalibrationGradeImpact> id="calibration-preview-grades" minimal rows={p.perGrade ?? []} rowKey={(g) => g.grade}
                empty="No ratings in this jurisdiction's book."
                columns={[
                  { key: "grade", header: "Grade", render: (g) => <GradeBadge grade={g.grade} /> },
                  { key: "ratings", header: "Ratings", align: "right" },
                  { key: "ead", header: "EAD", align: "right", nowrap: true, render: (g) => amt(g.ead) },
                  { key: "activePd", header: "Active PD (3 dp)", align: "right", nowrap: true,
                    render: (g) => (
                      <span className="row gap-6">{pd3(g.activePd)}
                        {/* served by the built-in table rather than the pack: a caution, not a workflow status */}
                        {g.activePdServedBy !== "PACK" && <StatusChip status={g.activePdServedBy} tone="warn" />}
                      </span>
                    ) },
                  { key: "candidatePd", header: "Candidate PD (3 dp)", align: "right", nowrap: true,
                    render: (g) => (g.candidatePd == null ? "— (not in candidate)" : pd3(g.candidatePd)) },
                  { key: "pdDeltaBps", header: "ΔPD bps", align: "right", render: (g) => bps(g.pdDeltaBps) },
                  { key: "elActive", header: "EL active", align: "right", nowrap: true, render: (g) => amt(g.elActive) },
                  { key: "elCandidate", header: "EL candidate", align: "right", nowrap: true, render: (g) => amt(g.elCandidate) },
                  { key: "elDelta", header: "ΔEL", align: "right", nowrap: true, render: (g) => amt(g.elDelta) },
                  { key: "byPinnedPack", header: "Pinned packs", sortable: false,
                    value: (g) => Object.entries(g.byPinnedPack ?? {}).map(([k, v]) => `${k} × ${v}`).join("; "),
                    render: (g) => (
                      <span className="row gap-6">
                        {Object.entries(g.byPinnedPack ?? {}).map(([k, v]) => <Badge key={k} kind="neutral">{`${k} × ${v}`}</Badge>)}
                      </span>
                    ) },
                ]} />
              <KeyValue keyPrefix="tot" items={[
                ["Total ratings", p.totals?.ratings ?? "—"],
                ["Total EAD", amt(p.totals?.ead)],
                ["EL · active → candidate", `${amt(p.totals?.elActive)} → ${amt(p.totals?.elCandidate)}`],
                ["ΔEL", amt(p.totals?.elDelta)],
              ]} />
              {(p.totals?.gradesNotInCandidate ?? []).length > 0 && (
                <p className="muted small mb-0">Grades the candidate does not carry ({p.totals.gradesNotInCandidate.join(", ")}): a rating there would take the built-in per-grade PD, so their EL is not stated.</p>
              )}
              <KeyValue keyPrefix="route" items={[
                ["DoA tier changes", `${p.routing?.tierChanges} — ${p.routing?.tierBasis}`],
                ["Below hurdle (indicative)", (
                  <span>
                    {bh.computed ? `${bh.newlyBelowHurdle} newly below, ${bh.newlyAboveHurdle} newly above, of ${bh.pricedRatings} priced (${bh.notComputable} not computable)` : "not computable"}
                    {" "}<InfoDot text={`${bh.basis ?? ""} ${bh.note ?? ""}`} />
                  </span>
                )],
                ["Deviation escalates one level", `${bh.deviationEscalatesOneLevel == null ? "not read" : bh.deviationEscalatesOneLevel ? "yes" : "no"}${bh.indicativeRoutingChanges != null ? ` · indicative routing changes ${bh.indicativeRoutingChanges}` : ""}`],
                ["Preview hash", <span className="ref">{p.previewHash}</span>],
                ["Book as of", `${p.bookAsOf?.ratingsConsidered} ratings considered · ${p.bookAsOf?.excludedNoJurisdiction} without a jurisdiction excluded · ${fmt.dateTime(p.generatedAt)}`],
              ]} />
              <div className="row">
                <Button kind="ghost" onClick={q.reload} busy={q.loading}>Re-run (read-only)</Button>
                <NavLink to="audit" kind="button" opts={{ focus: `subject:RulePack:${p.packId ?? packId}` }}>Audit trail for this pack →</NavLink>
              </div>
            </div>
          );
        }}
      </AsyncState>
    </Card>
  );
}

/** The page: pick a jurisdiction and a RATING_PD_MAP version, then preview it against the active one. */
export default function CalibrationPreview() {
  const [jur, setJur] = useState("");
  const [sel, setSel] = useState<string>(() => {
    try {
      const seeded = sessionStorage.getItem(STORAGE_KEY);
      if (seeded) { sessionStorage.removeItem(STORAGE_KEY); return seeded; }
    } catch {
      /* storage unavailable */
    }
    return "";
  });
  const jurs = useAsync<any[]>(() => config.jurisdictions(), []);
  const codes = (jurs.data ?? []).map((r: any) => r.code).filter(Boolean) as string[];
  useEffect(() => {
    if (!jur && codes.length) setJur(codes[0]);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [codes.join("|")]);

  const drafts = useAsync<any[]>(() => config.drafts(), []);
  const hist = useAsync<any[]>(() => (jur ? calibration.pdPackHistory(jur) : Promise.resolve([])), [jur]);
  const d = (drafts.data ?? []).filter((p: any) => p.type === "RATING_PD_MAP" && p.jurisdiction === jur)
    .map((p: any) => ({ code: String(p.id), label: `${p.code} v${p.version} · DRAFT` }));
  const h = (hist.data ?? []).filter((p: any) => !d.some((x) => x.code === String(p.id)))
    .map((p: any) => ({ code: String(p.id), label: `${p.code} v${p.version} · ${p.active ? "ACTIVE" : p.fullySignedOff ? "SUPERSEDED" : "DRAFT"}` }));
  const opts = [...d, ...h];
  // A preview opened from Rule Packs may belong to another jurisdiction than the first one: keep the
  // selected pack in the picker so the context reads true.
  const versionOpts = !sel || opts.some((o) => o.code === sel) ? opts : [{ code: sel, label: `pack id ${sel}` }, ...opts];

  return (
    <div className="grid">
      <PageHeader lanes={["det", "human"]} laneLabels={{ det: "DETERMINISTIC · ADVISORY · READ-ONLY", human: "DUAL SIGN-OFF" }}
        actions={<NavLink to="rulepacks" kind="button">← Rule Packs</NavLink>}
        context={
          <div className="form-grid">
            <Select value={jur} onChange={(v) => { setJur(v); setSel(""); }} options={codes} placeholder="Jurisdiction" ariaLabel="Jurisdiction" />
            <Select value={sel} onChange={setSel} options={versionOpts} placeholder="RATING_PD_MAP version"
              ariaLabel="RATING_PD_MAP version" autoSingle={false} />
          </div>
        } />
      {jurs.error && <Notice kind="err" title="Couldn't load jurisdictions">{jurs.error}</Notice>}
      {drafts.error && <DegradedNotice source="Rule-pack drafts" error={drafts.error}>draft versions are not offered in the picker</DegradedNotice>}
      {hist.error && <DegradedNotice source="RATING_PD_MAP history" error={hist.error}>signed versions are not offered in the picker</DegradedNotice>}
      {sel
        ? <CalibrationPreviewPanel packId={Number(sel)} onLoaded={(p) => { if (p.jurisdiction && p.jurisdiction !== jur) setJur(p.jurisdiction); }} />
        : (
          <Card title="Choose a version">
            <EmptyState title="Pick a RATING_PD_MAP version to preview"
              sub="Drafts awaiting sign-off come first; the model-risk signer records the preview from Rule Packs."
              action={<NavLink to="rulepacks" kind="button">Open Rule Packs →</NavLink>} />
          </Card>
        )}
    </div>
  );
}
