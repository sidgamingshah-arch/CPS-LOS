// Rating calibration pins + the RATING_PD_MAP Calibration Impact Preview (step 3b, risk half).
//
// Nothing on this page is produced by a model: a calibration is human-authored (or imported) and
// dual-signed in config-service, the pins are copied from the packs a rating actually used, and the
// preview is deterministic arithmetic over the current book. So it uses DeterministicBadge /
// HumanBadge / Unchanged only — never an AI badge, and not GovSplit (whose left pane is an AI badge).
import { useEffect, useState } from "react";
import { calibration, config } from "../api";
import type { CalibrationPreview as Preview } from "../api";
import { Badge, Button, Card, DeterministicBadge, EmptyState, GradeBadge, HumanBadge, InfoDot, Select, Unchanged } from "../ui";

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
    <span className="inline" style={{ gap: 6 }}>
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

const n2 = (v: number | null | undefined) =>
  v == null ? "—" : v.toLocaleString(undefined, { maximumFractionDigits: 2 });
const pd = (v: number | null | undefined) => (v == null ? "—" : `${(v * 100).toFixed(3)}%`);

function SideKv({ title, side }: { title: string; side: any }) {
  if (!side) {
    return (
      <div className="kv">
        <div className="k">{title}</div>
        <div className="v">none — this jurisdiction has no effective RATING_PD_MAP; compared against the built-in table</div>
      </div>
    );
  }
  return (
    <div className="kv">
      <div className="k">{title}</div><div className="v mono">{side.code} v{side.version} (id {side.id})</div>
      <div className="k">Status</div><div className="v">{side.status ?? (side.active ? "ACTIVE" : side.fullySignedOff ? "SUPERSEDED" : "DRAFT · unsigned")}</div>
      <div className="k">Created by</div><div className="v">{side.createdBy ?? "—"}</div>
      <div className="k">Calibration source</div><div className="v">{side.calibrationSource}{side.calibrationRef ? ` · ${side.calibrationRef}` : ""}</div>
      {side.calibrationSource === "AUTOSCORING" && (
        <>
          <div className="k">Auto-scoring revision</div>
          <div className="v mono">{side.calibration?.modelCode} · {side.calibration?.revisionId}</div>
        </>
      )}
      <div className="k">Coverage</div>
      <div className="v">{side.coverage}{(side.missingGrades ?? []).length ? ` (missing ${side.missingGrades.join(", ")})` : ""}</div>
    </div>
  );
}

/** The read-only impact preview of one RATING_PD_MAP version. Re-run only GETs again. */
export function CalibrationPreviewPanel({ packId }: { packId: number }) {
  const [data, setData] = useState<Preview | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const load = () => {
    setBusy(true);
    setErr(null);
    calibration.preview({ packId })
      .then((p) => setData(p))
      .catch((e: any) => setErr(String(e?.message ?? e)))
      .finally(() => setBusy(false));
  };
  useEffect(load, [packId]);

  if (err) return <Card title="Calibration impact preview"><div className="gate">{err}</div></Card>;
  if (!data) return <Card title="Calibration impact preview"><EmptyState title={busy ? "Computing the preview…" : "No preview"} /></Card>;
  const p = data;
  const bh = p.routing?.belowHurdleIndicative ?? ({} as any);
  return (
    <Card title="Calibration impact preview"
          sub={`RATING_PD_MAP · ${p.jurisdiction} · candidate v${p.candidate?.version} vs ${p.active ? `active v${p.active.version}` : "built-in table (no active pack)"}`}
          right={<HumanBadge label="MODEL-RISK SIGNER DECIDES" />}>
      <div className="inline" style={{ gap: 8, marginBottom: 8 }}>
        <DeterministicBadge label="DETERMINISTIC · IMPACT PREVIEW" />
        <Unchanged label="EXISTING RATINGS PINNED · NO RETROACTIVE MOVEMENT" />
      </div>
      <div className="gate">{p.noRetroactiveMovement}</div>
      <p className="muted" style={{ marginTop: 8 }}>
        <b>No outcome-based discriminatory evidence</b> — {p.evidence?.statement}
      </p>
      <div className="grid2" style={{ marginTop: 8 }}>
        <SideKv title="Candidate" side={p.candidate} />
        <SideKv title="Active" side={p.active} />
      </div>
      {p.activeBasis && <p className="muted">{p.activeBasis}</p>}
      <table className="table" style={{ marginTop: 8 }}>
        <thead>
          <tr>
            <th>Grade</th><th>Ratings</th><th>EAD</th><th>Active PD</th><th>Candidate PD</th><th>ΔPD bps</th>
            <th>EL active</th><th>EL candidate</th><th>ΔEL</th><th>Pinned packs</th>
          </tr>
        </thead>
        <tbody>
          {(p.perGrade ?? []).map((g) => (
            <tr key={g.grade}>
              <td><GradeBadge grade={g.grade} /></td>
              <td>{g.ratings}</td>
              <td>{n2(g.ead)}</td>
              <td>{pd(g.activePd)} {g.activePdServedBy !== "PACK" && <Badge kind="warn">{g.activePdServedBy}</Badge>}</td>
              <td>{g.candidatePd == null ? "— (not in candidate)" : pd(g.candidatePd)}</td>
              <td>{n2(g.pdDeltaBps)}</td>
              <td>{n2(g.elActive)}</td>
              <td>{n2(g.elCandidate)}</td>
              <td>{n2(g.elDelta)}</td>
              <td>{Object.entries(g.byPinnedPack ?? {}).map(([k, v]) => <Badge key={k}>{`${k} × ${v}`}</Badge>)}</td>
            </tr>
          ))}
          <tr>
            <td><b>Total</b></td>
            <td><b>{p.totals?.ratings}</b></td>
            <td><b>{n2(p.totals?.ead)}</b></td>
            <td colSpan={3} className="muted">{p.totals?.amountBasis}</td>
            <td><b>{n2(p.totals?.elActive)}</b></td>
            <td><b>{n2(p.totals?.elCandidate)}</b></td>
            <td><b>{n2(p.totals?.elDelta)}</b></td>
            <td />
          </tr>
        </tbody>
      </table>
      {(p.totals?.gradesNotInCandidate ?? []).length > 0 && (
        <p className="muted">Grades the candidate does not carry ({p.totals.gradesNotInCandidate.join(", ")}): a rating there would take the built-in per-grade PD, so their EL is not stated.</p>
      )}
      <div className="kv" style={{ marginTop: 8 }}>
        <div className="k">DoA tier changes</div><div className="v">{p.routing?.tierChanges} — {p.routing?.tierBasis}</div>
        <div className="k">Below hurdle (indicative)</div>
        <div className="v">
          {bh.computed ? `${bh.newlyBelowHurdle} newly below, ${bh.newlyAboveHurdle} newly above, of ${bh.pricedRatings} priced (${bh.notComputable} not computable)` : "not computable"}
          {" "}<InfoDot text={`${bh.basis ?? ""} ${bh.note ?? ""}`} />
        </div>
        <div className="k">Deviation escalates one level</div>
        <div className="v">{bh.deviationEscalatesOneLevel == null ? "not read" : String(bh.deviationEscalatesOneLevel)}{bh.indicativeRoutingChanges != null ? ` · indicative routing changes ${bh.indicativeRoutingChanges}` : ""}</div>
        <div className="k">Preview hash</div><div className="v mono">{p.previewHash}</div>
        <div className="k">Book as of</div>
        <div className="v">{p.bookAsOf?.ratingsConsidered} ratings considered · {p.bookAsOf?.excludedNoJurisdiction} without a jurisdiction excluded · {p.generatedAt}</div>
      </div>
      <div style={{ marginTop: 8 }}>
        <Button onClick={load} busy={busy}>Re-run (read-only)</Button>
      </div>
    </Card>
  );
}

/** The page: pick a jurisdiction and a RATING_PD_MAP version, then preview it against the active one. */
export default function CalibrationPreview() {
  const [jur, setJur] = useState("");
  const [jurs, setJurs] = useState<string[]>([]);
  const [opts, setOpts] = useState<{ code: string; label: string }[]>([]);
  const [sel, setSel] = useState<string>("");

  useEffect(() => {
    try {
      const seeded = sessionStorage.getItem(STORAGE_KEY);
      if (seeded) {
        setSel(seeded);
        sessionStorage.removeItem(STORAGE_KEY);
      }
    } catch {
      /* storage unavailable */
    }
    config.jurisdictions().then((rows) => {
      const codes = (rows ?? []).map((r: any) => r.code).filter(Boolean);
      setJurs(codes);
      if (codes.length) setJur((j) => j || codes[0]);
    }).catch(() => setJurs([]));
  }, []);

  useEffect(() => {
    if (!jur) return;
    Promise.all([config.drafts().catch(() => []), calibration.pdPackHistory(jur).catch(() => [])])
      .then(([drafts, hist]) => {
        const d = (drafts ?? []).filter((p: any) => p.type === "RATING_PD_MAP" && p.jurisdiction === jur)
          .map((p: any) => ({ code: String(p.id), label: `${p.code} v${p.version} · DRAFT` }));
        const h = (hist ?? []).filter((p: any) => !d.some((x) => x.code === String(p.id)))
          .map((p: any) => ({ code: String(p.id), label: `${p.code} v${p.version} · ${p.active ? "ACTIVE" : p.fullySignedOff ? "SUPERSEDED" : "DRAFT"}` }));
        setOpts([...d, ...h]);
      });
  }, [jur]);

  return (
    <div>
      <Card title="Calibration impact preview" sub="A candidate RATING_PD_MAP version against the active one — read-only, nothing is written"
            right={<DeterministicBadge label="DETERMINISTIC · READ-ONLY" />}>
        <div className="inline" style={{ gap: 12 }}>
          <Select value={jur} onChange={(v) => { setJur(v); setSel(""); }} options={jurs} placeholder="Jurisdiction" ariaLabel="Jurisdiction" />
          <Select value={sel} onChange={setSel} options={opts} placeholder="RATING_PD_MAP version" ariaLabel="RATING_PD_MAP version" />
        </div>
      </Card>
      {sel ? <CalibrationPreviewPanel packId={Number(sel)} /> : <EmptyState title="Pick a RATING_PD_MAP version to preview" />}
    </div>
  );
}
