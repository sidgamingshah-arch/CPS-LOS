import { useEffect, useRef, useState } from "react";
import { config, fmt, pdCalibration, RulePackReadiness } from "../api";
import { useApp } from "../app-context";
import { Badge, Button, Card, DatePicker, DeterministicBadge, Field, HumanBadge, Modal, useAsync } from "../ui";
import { JsonDiff, NumberInput, PayloadEditor, PayloadView, RationaleBox } from "../config-forms";
import PdCalibrationImport, { ImpactPreviewModal } from "./PdCalibrationImport";

const TYPES = [
  "CAPITAL_SA", "ECRA_MAPPING", "RATING_PD_MAP", "LGD_MAP",
  "PROVISIONING", "DOA_MATRIX", "CDD_TIERS", "EXPOSURE_LIMITS", "PRICING",
  "WORKFLOW_DEFINITION",
];

export default function RulePacks() {
  const { data: jurisdictions, loading } = useAsync(() => config.jurisdictions(), []);
  const [active, setActive] = useState<string>("IN-RBI");
  const [packs, setPacks] = useState<Record<string, any>>({});
  const [sel, setSel] = useState<string>("CAPITAL_SA");
  const { actor, notify } = useApp();
  const [rev, setRev] = useState(0);
  const { data: drafts } = useAsync<any[]>(() => config.drafts(), [rev]);
  const [proposing, setProposing] = useState(false);
  const [importing, setImporting] = useState(false);
  const [preview, setPreview] = useState<{ id: number; code: string; version: number } | null>(null);
  const [readiness, setReadiness] = useState<Record<number, RulePackReadiness>>({});
  const [pdStatus, setPdStatus] = useState<{ valid: boolean; problems: string[] } | null>(null);
  const reload = () => setRev((r) => r + 1);
  const run = async (fn: () => Promise<any>, ok: string) => {
    try { await fn(); notify(ok); reload(); } catch (e: any) { notify(e.message, true); }
  };

  useEffect(() => {
    let alive = true;
    Promise.all(TYPES.map((t) => config.pack(active, t).then((p) => [t, p]).catch(() => [t, null])))
      .then((entries) => { if (alive) setPacks(Object.fromEntries(entries as any)); });
    return () => { alive = false; };
  }, [active, rev]);

  // Sign-off readiness for the CURRENT actor, per draft: the buttons are disabled with the server's own
  // reasons (importer, upstream author, missing role, missing preview, STALE) rather than a guess.
  useEffect(() => {
    let alive = true;
    const list = drafts || [];
    Promise.all(list.map((p: any) => pdCalibration.readiness(p.id, actor).then((r) => [p.id, r]).catch(() => [p.id, null])))
      .then((entries) => {
        if (!alive) return;
        const m: Record<number, RulePackReadiness> = {};
        for (const [id, r] of entries as any[]) if (r) m[id] = r;
        setReadiness(m);
      });
    return () => { alive = false; };
  }, [drafts, actor]);

  useEffect(() => {
    let alive = true;
    pdCalibration.pdStatus(active).then((s) => { if (alive) setPdStatus(s); }).catch(() => { if (alive) setPdStatus(null); });
    return () => { alive = false; };
  }, [active, rev]);

  if (loading) return <div className="loading">Loading jurisdictions…</div>;
  const profile = (jurisdictions || []).find((j: any) => j.code === active);
  const pack = packs[sel];

  return (
    <div className="grid">
      <Card title="Regulatory abstraction layer" sub="A new regime is an overlay (rule-pack data), never a code branch — PRD §10.">
        <div className="btnrow">
          {(jurisdictions || []).map((j: any) => (
            <button key={j.code} className={`btn ${active === j.code ? "" : "subtle"}`} onClick={() => setActive(j.code)}>
              {j.code}
            </button>
          ))}
        </div>
      </Card>

      <Card title="Rule-pack lifecycle · dual sign-off"
        sub="Author a new pack version, then route it through policy + model-risk sign-off. A draft activates and supersedes the prior version only once BOTH controls sign — two distinct humans, neither the author. Sign-offs need a named human: policy needs POLICY_APPROVER, model-risk needs MODEL_RISK; neither may be the author/importer or the upstream author."
        right={<div className="btnrow">
          <Button kind="ghost" disabled={!actor} title={!actor ? "Select a named actor first" : undefined}
            onClick={() => setImporting(true)}>Import PD calibration (Auto-scoring)</Button>
          <Button kind="ghost" onClick={() => setProposing((o) => !o)}>{proposing ? "Cancel" : "+ Propose new pack version"}</Button>
        </div>}>
        <div style={{ marginBottom: 8 }}><HumanBadge label="DUAL SIGN-OFF · POLICY + MODEL RISK" /></div>
        {(drafts || []).length === 0
          ? <div className="muted">No drafts awaiting sign-off.</div>
          : (
          <div className="table-scroll">
          <table>
            <thead><tr><th>Pack</th><th>Juris · Type</th><th>Ver</th><th>Effective</th><th>Source</th><th>Drafted against</th><th>Impact preview</th><th>Policy</th><th>Model-risk</th><th>Sign off</th></tr></thead>
            <tbody>
              {(drafts || []).map((p: any) => {
                const r = readiness[p.id];
                const cal = p.payload?.calibration;
                const isPd = p.type === "RATING_PD_MAP";
                const policyOk = !!actor && !p.policySignedOffBy && (r ? r.policy.eligible : false);
                const mrOk = !!actor && !p.modelRiskSignedOffBy && (r ? r.modelRisk.eligible : false);
                return (
                <tr key={p.id}>
                  <td><b>{p.code}</b></td>
                  <td className="mono"><small>{p.jurisdiction} · {p.type}</small></td>
                  <td className="mono">v{p.version}</td>
                  <td className="mono"><small>{fmt.date(p.effectiveFrom)}</small></td>
                  <td><small>{cal ? <>Auto-scoring {cal.modelCode} r{cal.revision}<br />imported by {cal.importedBy}</> : "hand-authored"}</small></td>
                  <td className="mono"><small>
                    {p.basedOnVersion == null ? <span title="pre-V2, not recorded">—</span> : `v${p.basedOnVersion}`}
                    {r?.stale && <> <Badge kind="warn">STALE · head v{r.headVersion}</Badge></>}
                  </small></td>
                  <td><small>
                    {!isPd ? "—" : (
                      <>
                        {p.previewAckBy
                          ? <>recorded by {p.previewAckBy} · {fmt.date(p.previewAckAt)}</>
                          : <span className="muted">not recorded</span>}
                        <br />
                        <button className="btn subtle" style={{ fontSize: 11, padding: "2px 6px" }} disabled={!actor}
                          onClick={() => setPreview({ id: p.id, code: p.code, version: p.version })}>Open preview</button>
                      </>
                    )}
                  </small></td>
                  <td className="mono"><small>{p.policySignedOffBy || "—"}</small></td>
                  <td className="mono"><small>{p.modelRiskSignedOffBy || "—"}</small></td>
                  <td>
                    <div className="btnrow">
                      <button className="btn subtle" style={{ fontSize: 11, padding: "3px 8px" }} disabled={!policyOk}
                        title={!actor ? "Select a named actor first" : (r?.policy.reasons || []).join("; ")}
                        onClick={() => run(() => config.signoff(p.id, "policy", actor), "Policy sign-off recorded")}>Policy ✓</button>
                      <button className="btn subtle" style={{ fontSize: 11, padding: "3px 8px" }} disabled={!mrOk}
                        title={!actor ? "Select a named actor first" : (r?.modelRisk.reasons || []).join("; ")}
                        onClick={() => run(() => config.signoff(p.id, "model-risk", actor), "Model-risk sign-off recorded")}>Model-risk ✓</button>
                    </div>
                  </td>
                </tr>
                );
              })}
            </tbody>
          </table>
          </div>
        )}
      </Card>

      {importing && (
        <Modal wide title="Import a PD calibration from Auto-scoring" onClose={() => setImporting(false)}>
          <PdCalibrationImport jurisdiction={active} actor={actor} activePdPack={packs.RATING_PD_MAP || null}
            notify={notify} onDone={reload} />
        </Modal>
      )}

      {preview && (
        <ImpactPreviewModal packId={preview.id} packCode={preview.code} version={preview.version} actor={actor}
          notify={notify} onClose={() => setPreview(null)} onRecorded={reload} />
      )}

      {proposing && (
        <ProposePack jurisdiction={active} actor={actor} notify={notify} packs={packs}
          onDone={() => { setProposing(false); reload(); }} />
      )}

      {profile && (
        <div className="grid cols-2">
          <Card title={`Jurisdiction profile · ${profile.code}`} sub={profile.name}>
            <div className="kv">
              <div className="k">Capital approach</div><div className="v">{profile.capitalApproach}</div>
              <div className="k">Capital ruleset</div><div className="v mono">{profile.capitalRuleset}</div>
              <div className="k">ECRA mapping</div><div className="v mono">{profile.ecraMapping}</div>
              <div className="k">CVA approach</div><div className="v">{profile.cvaApproach || "—"}</div>
              <div className="k">Due diligence required</div><div className="v">{String(profile.dueDiligenceRequired)}</div>
              <div className="k">Provisioning</div><div className="v">{(profile.provisioningFrameworks || []).join(", ")}</div>
              <div className="k">Reported provision</div><div className="v mono">{profile.reportedProvisionPolicy}</div>
              <div className="k">Large exposure</div><div className="v mono">{profile.exposureLimits}</div>
              <div className="k">Data residency</div><div className="v">{profile.dataResidency}</div>
              <div className="k">Reporting pack</div><div className="v mono">{profile.reportingPack}</div>
            </div>
          </Card>

          <Card title="Rule packs" sub="Versioned, effective-dated, dual sign-off (policy + model risk).">
            <div className="btnrow" style={{ marginBottom: 12 }}>
              {TYPES.map((t) => (
                <button key={t} className={`btn ${sel === t ? "" : "subtle"}`} style={{ fontSize: 11 }} onClick={() => setSel(t)}>
                  {t}
                </button>
              ))}
            </div>
            {pack ? (
              <>
                <div className="flexbetween" style={{ marginBottom: 8 }}>
                  <span className="mono">{pack.code} · v{pack.version} · eff {fmt.date(pack.effectiveFrom)}</span>
                  <div className="btnrow">
                    {pack.active ? <Badge kind="ok">ACTIVE</Badge> : <Badge>superseded</Badge>}
                    {pack.fullySignedOff
                      ? <Badge kind="ok">Dual sign-off ✓</Badge>
                      : <Badge kind="warn">Awaiting sign-off</Badge>}
                  </div>
                </div>
                <small className="prov">
                  Policy: {pack.policySignedOffBy || "—"} · Model risk: {pack.modelRiskSignedOffBy || "—"}
                </small>
                {sel === "RATING_PD_MAP" && pack.payload?.calibration && (
                  <div style={{ marginTop: 6 }}>
                    <DeterministicBadge label="PD OF RECORD" />{" "}
                    <small>
                      Calibration: Auto-scoring {pack.payload.calibration.modelCode} r{pack.payload.calibration.revision}
                      {" · "}{pack.payload.calibration.revisionHash} · imported by {pack.payload.calibration.importedBy}
                      {" · "}upstream {(pack.payload.calibration.upstreamAuthors || []).join(", ")}
                    </small>
                  </div>
                )}
                {sel === "RATING_PD_MAP" && pdStatus && !pdStatus.valid && (
                  <div style={{ marginTop: 6 }}>
                    <Badge kind="warn">OFF-LADDER / PARTIAL</Badge>{" "}
                    <small>{pdStatus.problems.join("; ")} — rating keeps per-grade behaviour; author a corrected draft</small>
                  </div>
                )}
                <div style={{ marginTop: 10 }}>
                  <div className="sub" style={{ marginBottom: 4 }}>Pack parameters</div>
                  <PayloadView payload={pack.payload} />
                </div>
              </>
            ) : <div className="muted">No pack of this type for {active}.</div>}
          </Card>
        </div>
      )}
    </div>
  );
}

function ProposePack({ jurisdiction, actor, notify, packs, onDone }:
                     { jurisdiction: string; actor: string; notify: (t: string, e?: boolean) => void;
                       packs: Record<string, any>; onDone: () => void }) {
  const [type, setType] = useState(TYPES[0]);
  const [code, setCode] = useState("");
  const [effectiveFrom, setEffectiveFrom] = useState("");
  const [payload, setPayload] = useState<any>({});
  const [payloadErrors, setPayloadErrors] = useState<Record<string, string>>({});
  const [initial, setInitial] = useState<any>({});
  const [resetKey, setResetKey] = useState(0);
  const [rationale, setRationale] = useState("");
  const [attempted, setAttempted] = useState(false);

  // Rule-pack payloads are deeply nested and vary by type, so there is no curated
  // schema — the raw-JSON editor (PayloadEditor with no schema) is the editor here.
  // Superseding an existing active pack of this type is treated as an edit → the
  // before/after diff + a rationale are shown.
  const activePack = packs[type] || null;
  const before = activePack?.payload || null;
  const isEdit = !!activePack;

  // A RATING_PD_MAP's `calibration` object is provenance written ONLY by the Auto-scoring import connector;
  // the server refuses a hand-made draft that carries one. So cloning an imported pack copies its PDs and
  // NOT its provenance — the hand-authored fallback must stay usable after an import has activated.
  const strippedProvenance = type === "RATING_PD_MAP" && !!activePack?.payload?.calibration;
  function cloneActive() {
    if (!activePack) return;
    const p = { ...(activePack.payload || {}) };
    if (type === "RATING_PD_MAP") delete p.calibration;
    setInitial(p);
    setResetKey((k) => k + 1);
  }

  const submit = async () => {
    setAttempted(true);
    if (!actor) { notify("Select a named actor first — a rule pack needs a named human maker", true); return; }
    if (!code.trim()) { notify("Pack code required", true); return; }
    if (!effectiveFrom) { notify("Effective-from date required", true); return; }
    if (Object.keys(payloadErrors).length > 0) { notify("Payload must be valid JSON", true); return; }
    if (isEdit && !rationale.trim()) { notify("A change rationale is required when superseding an active pack", true); return; }
    try {
      await config.createRulePack(
        { code: code.trim(), type, jurisdiction, effectiveFrom, payload, rationale: rationale.trim() } as any, actor);
      notify(`Proposed ${jurisdiction}/${type} pack ${code} (draft — awaiting dual sign-off)`);
      onDone();
    } catch (e: any) { notify(e.message, true); }
  };
  return (
    <Card title={`Propose new pack version · ${jurisdiction}`}
      sub="Created inactive & unsigned. Activates (superseding the prior version) only after policy AND model-risk sign off — the author cannot be a signer."
      right={isEdit ? <Badge kind="warn">supersedes v{activePack.version}</Badge> : <Badge kind="ok">NEW TYPE</Badge>}>
      <div className="grid cols-3">
        <Field label="Pack type">
          <select value={type} onChange={(e) => setType(e.target.value)}>
            {TYPES.map((t) => <option key={t} value={t}>{t}</option>)}
          </select>
        </Field>
        <Field label="Pack code" required>
          <input value={code} onChange={(e) => setCode(e.target.value)} placeholder="e.g. rbi_pricing_v2" />
        </Field>
        <Field label="Effective from" required>
          <DatePicker value={effectiveFrom} onChange={setEffectiveFrom} />
        </Field>
      </div>

      {isEdit && (
        <div className="btnrow" style={{ marginBottom: 8 }}>
          <Button kind="subtle" onClick={cloneActive}>Clone from active v{activePack.version}</Button>
          <span className="muted" style={{ fontSize: 11 }}>Prefill the payload from the currently-active pack, then edit.</span>
          {strippedProvenance && (
            <span className="muted" style={{ fontSize: 11 }}>
              Calibration provenance (Auto-scoring {activePack.payload.calibration.modelCode} r{activePack.payload.calibration.revision})
              is not copied; a hand-authored pack carries none.
            </span>
          )}
        </div>
      )}

      {type === "WORKFLOW_DEFINITION" ? (
        <WorkflowEditor initial={initial} resetKey={resetKey}
          onChange={(p, errs) => { setPayload(p); setPayloadErrors(errs); }} />
      ) : (
        <PayloadEditor schema={null} initial={initial} resetKey={resetKey}
          onChange={(p, errs) => { setPayload(p); setPayloadErrors(errs); }} />
      )}

      {isEdit && (
        <Card title="Diff vs active version" sub="What this draft changes if it is signed off and activated.">
          <JsonDiff before={before} after={payload} />
        </Card>
      )}

      <RationaleBox value={rationale} onChange={setRationale} show={attempted} required={isEdit}
        label={isEdit ? "Change rationale (required)" : "Rationale (optional for a brand-new pack type)"} />

      <Button onClick={submit} disabled={!actor} title={!actor ? "Select a named actor first" : undefined}>
        Submit draft for sign-off
      </Button>
    </Card>
  );
}

/* ============================ WorkflowEditor ==============================
   Guided editor for a WORKFLOW_DEFINITION pack payload
   ({ segment, stp_eligible?, stages:[{ key,label,autonomy,ai,humanGate,slaHours,
   queueKey? }] }). A stage list is added / removed / reordered instead of raw
   JSON; a Raw JSON toggle is kept as the escape hatch. Reports the same
   (payload, errors) shape as PayloadEditor so the sign-off flow + diff are
   unchanged. The structured form edits the payload object in place, so it
   round-trips faithfully — the JSON the backend receives is unchanged. */

const AUTONOMY = ["A", "C", "D", "—"];

function seedWorkflow(initial: any): any {
  const base = initial && typeof initial === "object" ? JSON.parse(JSON.stringify(initial)) : {};
  if (typeof base.segment !== "string") base.segment = base.segment != null ? String(base.segment) : "";
  if (!Array.isArray(base.stages)) base.stages = [];
  return base;
}

function normalizeWorkflow(model: any): any {
  const m = JSON.parse(JSON.stringify(model ?? {}));
  if (m.stp_eligible !== true) delete m.stp_eligible;
  if (Array.isArray(m.stages)) {
    m.stages = m.stages.map((s: any) => {
      const o: any = { ...s };
      o.ai = !!o.ai;
      o.humanGate = !!o.humanGate;
      if (o.queueKey === "" || o.queueKey == null) delete o.queueKey;
      if (o.slaHours == null) delete o.slaHours;
      return o;
    });
  }
  return m;
}

function WorkflowEditor({ initial, resetKey, onChange }: {
  initial: any; resetKey?: any; onChange: (payload: any, errors: Record<string, string>) => void;
}) {
  const [mode, setMode] = useState<"form" | "raw">("form");
  const [model, setModel] = useState<any>(() => seedWorkflow(initial));
  const [rawText, setRawText] = useState<string>(() => JSON.stringify(seedWorkflow(initial), null, 2));
  const [rawError, setRawError] = useState("");
  const [tick, setTick] = useState(0);
  const bump = () => setTick((t) => t + 1);

  const onChangeRef = useRef(onChange);
  onChangeRef.current = onChange;

  // Full reset when the parent bumps resetKey (type switch / clone-from-active).
  const first = useRef(true);
  useEffect(() => {
    if (first.current) { first.current = false; return; }
    const seeded = seedWorkflow(initial);
    setModel(seeded);
    setRawText(JSON.stringify(seeded, null, 2));
    setRawError("");
    setMode("form");
    bump();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [resetKey]);

  // Report the current payload upward whenever it changes.
  useEffect(() => {
    if (mode === "raw") {
      try { const p = JSON.parse(rawText); setRawError(""); onChangeRef.current(p, {}); }
      catch (e: any) { setRawError("Invalid JSON: " + e.message); onChangeRef.current(model, { _raw: "Invalid JSON" }); }
    } else {
      onChangeRef.current(normalizeWorkflow(model), {});
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [model, rawText, mode]);

  const stages: any[] = Array.isArray(model.stages) ? model.stages : [];
  const setStages = (next: any[]) => setModel((m: any) => ({ ...m, stages: next }));
  const patchStage = (i: number, p: any) => setStages(stages.map((s, idx) => (idx === i ? { ...s, ...p } : s)));
  const addStage = () => {
    setStages([...stages, { key: "", label: "", autonomy: "C", ai: false, humanGate: false, slaHours: 0 }]);
    bump();
  };
  const removeStage = (i: number) => { setStages(stages.filter((_, idx) => idx !== i)); bump(); };
  const moveStage = (i: number, d: -1 | 1) => {
    const j = i + d;
    if (j < 0 || j >= stages.length) return;
    const n = stages.slice();
    const t = n[i]; n[i] = n[j]; n[j] = t;
    setStages(n); bump();
  };

  function toForm() {
    try { const p = JSON.parse(rawText); setModel(seedWorkflow(p)); setRawError(""); setMode("form"); bump(); }
    catch (e: any) { setRawError("Invalid JSON: " + e.message); }
  }
  function toRaw() {
    setRawText(JSON.stringify(normalizeWorkflow(model), null, 2));
    setRawError("");
    setMode("raw");
  }

  return (
    <div>
      <div className="cfgform-mb-toolbar">
        <button type="button" className={`btn ${mode === "form" ? "" : "subtle"}`} style={{ fontSize: 11 }}
          onClick={() => (mode === "form" ? undefined : toForm())}>Form</button>
        <button type="button" className={`btn ${mode === "raw" ? "" : "subtle"}`} style={{ fontSize: 11 }}
          onClick={() => (mode === "raw" ? undefined : toRaw())}>Raw JSON</button>
        <span className="muted" style={{ fontSize: 11 }}>
          {mode === "form" ? "structured — workflow stages" : "escape hatch — hand-edit the full payload"}
        </span>
      </div>

      {mode === "form" ? (
        <div>
          <div className="cfgform-mb-grid">
            <Field label="Segment" hint="e.g. MID_CORPORATE, SME">
              <input value={model.segment ?? ""} onChange={(e) => setModel((m: any) => ({ ...m, segment: e.target.value }))} />
            </Field>
            <Field label="STP-eligible" hint="clean straight-through-processing path">
              <label className="inline" style={{ padding: "6px 0" }}>
                <input type="checkbox" checked={!!model.stp_eligible} style={{ width: "auto" }}
                  onChange={(e) => setModel((m: any) => {
                    const n = { ...m }; if (e.target.checked) n.stp_eligible = true; else delete n.stp_eligible; return n;
                  })} />
                <span className="muted" style={{ fontSize: 12 }}>{model.stp_eligible ? "true" : "false"}</span>
              </label>
            </Field>
          </div>

          <div className="cfgform-list-head">
            <span className="cfgform-list-label">Stages</span>
            <button type="button" className="btn subtle cfgform-addbtn" onClick={addStage}>+ Add stage</button>
          </div>
          {stages.length === 0 && <div className="cfgform-list-empty">No stages yet — use “+ Add stage”.</div>}
          {stages.map((s, i) => (
            <div className="cfgform-block" key={`${tick}-${i}`}>
              <div className="cfgform-block-head">
                <span className="cfgform-block-title">Stage {i + 1}{s.key ? ` · ${s.key}` : ""}</span>
                <div className="cfgform-row-ctrls">
                  <button type="button" className="cfgform-move" title="Move up" aria-label="Move up"
                    disabled={i === 0} onClick={() => moveStage(i, -1)}>↑</button>
                  <button type="button" className="cfgform-move" title="Move down" aria-label="Move down"
                    disabled={i === stages.length - 1} onClick={() => moveStage(i, 1)}>↓</button>
                  <button type="button" className="cfgform-del" title="Remove stage" aria-label="Remove stage"
                    onClick={() => removeStage(i)}>✕</button>
                </div>
              </div>
              <div className="cfgform-mb-grid">
                <Field label="Key"><input value={s.key ?? ""} onChange={(e) => patchStage(i, { key: e.target.value })} /></Field>
                <Field label="Autonomy" hint="A / C / D · — = none">
                  <select value={s.autonomy ?? "C"} onChange={(e) => patchStage(i, { autonomy: e.target.value })}>
                    {AUTONOMY.map((a) => <option key={a} value={a}>{a}</option>)}
                  </select>
                </Field>
                <div style={{ gridColumn: "1 / -1" }}>
                  <Field label="Label"><input value={s.label ?? ""} onChange={(e) => patchStage(i, { label: e.target.value })} /></Field>
                </div>
                <Field label="AI-assisted">
                  <label className="inline" style={{ padding: "6px 0" }}>
                    <input type="checkbox" checked={!!s.ai} style={{ width: "auto" }}
                      onChange={(e) => patchStage(i, { ai: e.target.checked })} />
                    <span className="muted" style={{ fontSize: 12 }}>{s.ai ? "true" : "false"}</span>
                  </label>
                </Field>
                <Field label="Human gate">
                  <label className="inline" style={{ padding: "6px 0" }}>
                    <input type="checkbox" checked={!!s.humanGate} style={{ width: "auto" }}
                      onChange={(e) => patchStage(i, { humanGate: e.target.checked })} />
                    <span className="muted" style={{ fontSize: 12 }}>{s.humanGate ? "true" : "false"}</span>
                  </label>
                </Field>
                <Field label="SLA (hours)"><NumberInput value={s.slaHours} onChange={(n) => patchStage(i, { slaHours: n })} /></Field>
                <Field label="Queue key (optional)" hint="drops the deal into an ASSIGNMENT_POOL queue">
                  <input value={s.queueKey ?? ""} onChange={(e) => patchStage(i, { queueKey: e.target.value })} placeholder="e.g. approval.queue" />
                </Field>
              </div>
            </div>
          ))}
        </div>
      ) : (
        <Field label="Payload (JSON)" error={rawError || undefined}>
          <textarea rows={14} value={rawText}
            style={{ fontFamily: "ui-monospace, Menlo, monospace", fontSize: 12 }}
            onChange={(e) => setRawText(e.target.value)} />
        </Field>
      )}
    </div>
  );
}
