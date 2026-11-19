/* ============================================================================
   PD calibration import — Auto-scoring published revision → governed RATING_PD_MAP draft.

   NOTHING HERE IS AI. Auto-scoring is the bank's own model workbench: a named human
   authored and published the calibration there, config-service pulls it server-side,
   and a named human here authors the CPS-grade → source-grade map. The draft lands
   INACTIVE and UNSIGNED; CPS's deterministic engine keeps computing the PD of record
   until a POLICY_APPROVER and a MODEL_RISK approver both sign. So this screen uses
   HumanBadge / DeterministicBadge / Unchanged only — never an AI chip, and not GovSplit
   (whose left pane hard-codes one): the two-pane frame below is built from its CSS.

   The grade map is NEVER pre-filled from equal names (CORP_V1's "C" is 22%, CPS's "C"
   was 40%, and CORP_V1 has no CCC or CC). The client-side checks mirror the server's
   PdCalibrationValidator for the author's convenience; the server is authoritative.
   ============================================================================ */
import React, { useEffect, useMemo, useState } from "react";
import {
  fmt, pdCalibration, PdCalibrationModel, PdCalibrationPkg, PdCalibrationRevision, PdCalibrationStatus,
} from "../api";
import { Badge, Button, Card, DeterministicBadge, Field, HumanBadge, Modal, Unchanged } from "../ui";
import { RationaleBox } from "../config-forms";

const CALLOUT: React.CSSProperties = {
  padding: "8px 10px", border: "1px solid var(--hairline)", borderRadius: 8, fontSize: 13,
};
const pdText = (v: number | null | undefined) => (v == null ? "—" : String(v));
const bps = (d: number | null | undefined) => (d == null ? "—" : `${d >= 0 ? "+" : ""}${Math.round(d * 10000)} bps`);

/** Client-side mirror of the server's map + ladder checks (advisory; the server decides). */
export function gradeMapIssues(ladder: string[], map: Record<string, string>,
                               pdOf: (g: string) => number | null | undefined): string[] {
  const out: string[] = [];
  const missing = ladder.filter((g) => !map[g]);
  if (missing.length) out.push(`map must be total — choose a source grade for ${missing.join(", ")}`);
  let prev: { g: string; pd: number } | null = null;
  for (const g of ladder) {
    const pd = map[g] ? pdOf(map[g]) : null;
    if (pd == null) continue;
    if (prev && prev.pd > pd) out.push(`PD inversion: ${prev.g} (${prev.pd}) above ${g} (${pd})`);
    prev = { g, pd };
  }
  if (map["D"] && pdOf(map["D"]) !== 1) out.push("D must map to a 1.0 grade (the default grade's PD is exactly 1.0)");
  return out;
}

export default function PdCalibrationImport({ jurisdiction, actor, activePdPack, onDone, notify }: {
  jurisdiction: string; actor: string; activePdPack: any | null; onDone: () => void;
  notify: (t: string, e?: boolean) => void;
}) {
  const [status, setStatus] = useState<PdCalibrationStatus | null>(null);
  const [models, setModels] = useState<PdCalibrationModel[]>([]);
  const [model, setModel] = useState("");
  const [revisions, setRevisions] = useState<PdCalibrationRevision[]>([]);
  const [revisionId, setRevisionId] = useState("");
  const [pkg, setPkg] = useState<PdCalibrationPkg | null>(null);
  const [map, setMap] = useState<Record<string, string>>({});
  const [rationale, setRationale] = useState("");
  const [attempted, setAttempted] = useState(false);
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<any>(null);
  const [preview, setPreview] = useState<{ code: string; version: number; id: number } | null>(null);
  const [err, setErr] = useState("");

  useEffect(() => {
    pdCalibration.status().then(setStatus).catch((e) => setErr(e.message));
  }, []);
  useEffect(() => {
    if (!status?.available || !status.servesCalibration || !actor) return;
    pdCalibration.models(actor).then(setModels).catch((e) => setErr(e.message));
  }, [status, actor]);
  useEffect(() => {
    setRevisions([]); setRevisionId(""); setPkg(null); setMap({}); setResult(null);
    if (!model || !actor) return;
    pdCalibration.revisions(model, actor).then(setRevisions).catch((e) => setErr(e.message));
  }, [model, actor]);
  useEffect(() => {
    setPkg(null); setMap({}); setResult(null);
    if (!model || !revisionId || !actor) return;
    pdCalibration.pkg(model, revisionId, actor).then(setPkg).catch((e) => setErr(e.message));
  }, [model, revisionId, actor]);

  const ladder: string[] = pkg?.ladder || status?.ladder || [];
  const src = pkg?.calibration;
  const pdOf = (g: string) => src?.grades.find((x) => x.grade === g)?.pd ?? null;
  const activePayload = activePdPack?.payload || {};
  const issues = useMemo(() => (src ? gradeMapIssues(ladder, map, pdOf) : []),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [ladder, map, src]);
  const bySource = useMemo(() => {
    const m: Record<string, string[]> = {};
    for (const g of ladder) if (map[g]) (m[map[g]] = m[map[g]] || []).push(g);
    return m;
  }, [ladder, map]);
  const unused = (src?.grades || []).map((g) => g.grade).filter((g) => !bySource[g]);
  const importable = !!pkg?.eligibility.importable;
  const canImport = !!actor && importable && issues.length === 0 && !!rationale.trim() && !busy;

  const submit = async () => {
    setAttempted(true);
    if (!canImport || !src) return;
    setBusy(true);
    try {
      const r = await pdCalibration.importDraft({
        modelCode: src.modelCode, revisionId: src.revisionId, gradeMap: map, jurisdiction,
        expectedRevisionHash: src.revisionHash, rationale: rationale.trim(),
      }, actor);
      setResult(r);
      notify(r.duplicate ? "Replay — the existing draft was returned" : `Imported as draft ${r.draft.code} v${r.draft.version}`);
      onDone();
    } catch (e: any) {
      notify(e.message, true);
      setErr(e.message);
    } finally { setBusy(false); }
  };

  return (
    <div>
      <div style={{ ...CALLOUT, marginBottom: 12 }}>
        <HumanBadge label="NAMED IMPORTER · MAKER" />{" "}
        Auto-scoring authors and versions the calibration; CPS's deterministic engine still computes the grade
        and PD of record. The import lands as an INACTIVE, UNSIGNED RATING_PD_MAP draft.
      </div>

      {err && <div className="muted" style={{ color: "var(--bad, #8c0019)", marginBottom: 8 }}>{err}</div>}

      {!status ? <div className="loading">Asking Auto-scoring…</div>
        : status.primaryPath !== "AUTOSCORING_IMPORT" ? (
          <Card title="Auto-scoring is not available for import" sub={status.message}>
            <div className="muted">
              Author a RATING_PD_MAP by hand with <b>+ Propose new pack version</b> (same validator, same dual
              sign-off). The jurisdiction's active RATING_PD_MAP stays in force.
            </div>
          </Card>
        ) : (
          <>
            {status.ladderDrift.length > 0 && (
              <div style={{ ...CALLOUT, marginBottom: 10 }}>
                <Badge kind="warn">LADDER DRIFT</Badge> {status.ladderDrift.join("; ")}
              </div>
            )}
            <div className="grid cols-2">
              <Field label="Auto-scoring model" required>
                <select value={model} onChange={(e) => setModel(e.target.value)}>
                  <option value="">— choose —</option>
                  {models.map((m) => (
                    <option key={m.modelCode} value={m.modelCode}>
                      {m.modelCode} · {m.gradeCount} grades · {(m.entityTypes || []).join(", ")}
                    </option>
                  ))}
                </select>
              </Field>
              <Field label="Published revision" required hint="only published revisions are candidates">
                <select value={revisionId} onChange={(e) => setRevisionId(e.target.value)} disabled={!model}>
                  <option value="">— choose —</option>
                  {revisions.map((r) => (
                    <option key={r.revisionId} value={r.revisionId} disabled={r.superseded}>
                      r{r.revision} · {r.configHash} · published by {r.publishedBy} {fmt.date(r.publishedAt)}
                      {r.superseded ? " (superseded)" : ""}
                    </option>
                  ))}
                </select>
              </Field>
            </div>
            {model && revisions.length === 0 && (
              <div className="muted">{model} has no published revision — nothing to import.</div>
            )}

            {src && (
              <>
                <Card title={`Source scale · ${src.modelCode} r${src.revision}`}
                  sub={`revision ${src.revisionHash} · calibration ${src.calibrationHash.slice(0, 12)}… · created by ${src.createdBy} · published by ${src.publishedBy}`}
                  right={<DeterministicBadge label="AUTHORED PDs" />}>
                  <table>
                    <thead><tr><th>Source grade</th><th>PD</th></tr></thead>
                    <tbody>{src.grades.map((g) => (
                      <tr key={g.grade}><td className="mono">{g.grade}</td><td className="mono">{pdText(g.pd)}</td></tr>
                    ))}</tbody>
                  </table>
                  {!importable && (
                    <div style={{ ...CALLOUT, marginTop: 8 }}>
                      <Badge kind="warn">NOT IMPORTABLE</Badge>
                      <ul>{pkg!.eligibility.problems.map((p) => <li key={p}>{p}</li>)}</ul>
                    </div>
                  )}
                  <div className="muted" style={{ fontSize: 12, marginTop: 6 }}>{pkg!.jurisdictionWide}</div>
                </Card>

                <fieldset disabled={!importable} style={{ border: 0, padding: 0, margin: 0 }}>
                  <Card title="Grade map · CPS ladder → source grade"
                    sub="Choose a source grade for EVERY CPS grade. Equal names are never mapped for you; collapsing several CPS grades onto one source grade is allowed and disclosed.">
                    <div className="table-scroll">
                      <table>
                        <thead><tr>
                          <th>CPS grade</th><th>Active PD (v{activePdPack?.version ?? "—"})</th><th>Source grade</th>
                          <th>Imported PD</th><th>Δ vs active</th><th>Note</th>
                        </tr></thead>
                        <tbody>
                          {ladder.map((g) => {
                            const sg = map[g] || "";
                            const imp = sg ? pdOf(sg) : null;
                            const act = typeof activePayload[g] === "number" ? activePayload[g] : null;
                            const others = sg ? (bySource[sg] || []).filter((x) => x !== g) : [];
                            return (
                              <tr key={g}>
                                <td className="mono"><b>{g}</b></td>
                                <td className="mono">{pdText(act)}</td>
                                <td>
                                  <select value={sg} onChange={(e) => setMap((m) => ({ ...m, [g]: e.target.value }))}>
                                    <option value="">— choose —</option>
                                    {src.grades.map((s) => (
                                      <option key={s.grade} value={s.grade}>{s.grade} · {pdText(s.pd)}</option>
                                    ))}
                                  </select>
                                </td>
                                <td className="mono">{pdText(imp)}</td>
                                <td className="mono">{imp != null && act != null ? bps(imp - act) : "—"}</td>
                                <td><small>{others.length ? `collapsed with ${others.join(", ")}` : ""}</small></td>
                              </tr>
                            );
                          })}
                        </tbody>
                      </table>
                    </div>
                    {unused.length > 0 && Object.keys(map).some((k) => map[k]) && (
                      <div className="muted" style={{ fontSize: 12 }}>
                        <Badge kind="warn">UNUSED</Badge> source grade(s) {unused.join(", ")} of {src.modelCode} are used by no CPS grade.
                      </div>
                    )}
                    {issues.length > 0 && (
                      <ul className="muted" style={{ color: "#8a5a00" }}>{issues.map((i) => <li key={i}>{i}</li>)}</ul>
                    )}
                  </Card>

                  <Card title="What this draft changes if both sign-offs land"
                    sub={`Jurisdiction-wide: once active, every segment in ${jurisdiction} prices from these PDs.`}>
                    <table>
                      <thead><tr><th>CPS grade</th><th>Before → after</th><th>From source grade</th></tr></thead>
                      <tbody>{ladder.map((g) => (
                        <tr key={g}>
                          <td className="mono">{g}</td>
                          <td className="mono">{pdText(typeof activePayload[g] === "number" ? activePayload[g] : null)} → {pdText(map[g] ? pdOf(map[g]) : null)}</td>
                          <td className="mono">{map[g] || "—"}</td>
                        </tr>
                      ))}</tbody>
                    </table>
                    {Object.entries(bySource).filter(([, cps]) => cps.length > 1).map(([sg, cps]) => (
                      <div key={sg} className="muted" style={{ fontSize: 12, marginTop: 4 }}>
                        {`{${cps.join(", ")}}`} all map to {`{${sg}}`} ({pdText(pdOf(sg))}). Collapsing grades is a disclosed
                        modelling choice; CPS never interpolates.
                      </div>
                    ))}
                  </Card>

                  <div className="gov-split" style={{ margin: "12px 0" }}>
                    <div className="gov-pane">
                      <div className="gov-pane-head"><Badge kind="warn">AUTHORED · INACTIVE</Badge> <span>Auto-scoring {src.modelCode} r{src.revision}</span></div>
                      <div className="gov-pane-body">
                        <div className="mono"><small>revision {src.revisionHash} · calibration {src.calibrationHash.slice(0, 12)}…</small></div>
                        <div><small>created by {src.createdBy} · published by {src.publishedBy}</small></div>
                      </div>
                    </div>
                    <div className="gov-arrow" aria-hidden="true">→</div>
                    <div className="gov-pane auth">
                      <div className="gov-pane-head"><DeterministicBadge label="AUTHORITATIVE" /> <Unchanged /></div>
                      <div className="gov-pane-body">
                        <div className="gov-auth-label">RATING_PD_MAP v{activePdPack?.version ?? "—"} · {activePdPack?.code ?? "no active pack"}</div>
                        stays the PD of record until a policy approver and a model-risk approver both sign
                      </div>
                    </div>
                  </div>

                  <RationaleBox value={rationale} onChange={setRationale} show={attempted} required
                    label="Why this grade map" />
                  <Button onClick={submit} disabled={!canImport} busy={busy}
                    title={!actor ? "Select a named actor first" : issues.join("; ")}>
                    Import as inactive, unsigned draft
                  </Button>
                </fieldset>
              </>
            )}

            {result && (
              <Card title={`Draft ${result.draft.code} v${result.draft.version} (drafted against v${result.basedOnVersion})`}
                sub={result.message}>
                {result.duplicate && <Badge kind="warn">Replay — existing draft returned</Badge>}
                <ul>{(result.warnings || []).map((w: string) => <li key={w}><small>{w}</small></li>)}</ul>
                <div className="muted">
                  A MODEL_RISK approver opens the impact preview and records it, then policy and model-risk sign in the
                  drafts table. You imported it, so you cannot sign it.
                </div>
                <Button kind="subtle" onClick={() => setPreview({ code: result.draft.code, version: result.draft.version, id: result.draft.id })}>
                  View impact preview
                </Button>
              </Card>
            )}
          </>
        )}

      {preview && (
        <ImpactPreviewModal packId={preview.id} packCode={preview.code} version={preview.version} actor={actor}
          notify={notify} onClose={() => setPreview(null)} onRecorded={onDone} />
      )}
    </div>
  );
}

/**
 * risk-service's read-only Calibration Impact Preview, and the model-risk signer's acknowledgement.
 * Only an actor who could sign the model-risk control may record it (the server enforces this).
 */
export function ImpactPreviewModal({ packId, packCode, version, actor, notify, onClose, onRecorded }: {
  packId: number; packCode: string; version: number; actor: string;
  notify: (t: string, e?: boolean) => void; onClose: () => void; onRecorded: () => void;
}) {
  const [body, setBody] = useState<any>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    pdCalibration.preview(packCode, version, actor).then(setBody).catch((e) => setError(e.message));
  }, [packCode, version, actor]);
  const record = async () => {
    setBusy(true);
    try {
      await pdCalibration.previewAck(packId, actor);
      notify(`Impact preview recorded by ${actor}`);
      onRecorded();
      onClose();
    } catch (e: any) { notify(e.message, true); } finally { setBusy(false); }
  };
  return (
    <Modal wide title={`Calibration Impact Preview · ${packCode} v${version}`}
      sub="Read-only. No outcome-based discriminatory evidence exists for this calibration." onClose={onClose}
      footer={<Button onClick={record} disabled={!actor || !body || busy} busy={busy}
        title={!actor ? "Select a named actor first" : "Only the prospective model-risk signer may record it"}>
        Record that I reviewed it</Button>}>
      {error ? <div className="muted">{error}</div>
        : !body ? <div className="loading">Loading the preview…</div>
          : <pre className="mono" style={{ fontSize: 11, maxHeight: 420, overflow: "auto" }}>{JSON.stringify(body, null, 2)}</pre>}
    </Modal>
  );
}
