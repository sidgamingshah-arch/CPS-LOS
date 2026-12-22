import { useEffect, useMemo, useRef, useState } from "react";
import { config, decision, DoaLadder, fmt, pdCalibration, RulePackReadiness } from "../api";
import { useApp } from "../app-context";
import { sameActor } from "../authz";
import {
  Badge, Button, Card, DataTable, DatePicker, DegradedNotice, DeterministicBadge, ErrorState, FallbackBadge, Field, Fold,
  GateButton, HumanBadge, KeyValue, LoadingState, Modal, NavLink, Notice, PageHeader, Panel, RefusalNotice, Select,
  StatusChip, Tabs, useAction, useAsync,
} from "../ui";
import { ADVANCED_RAW_TAB, JsonDiff, NumberInput, PayloadEditor, RationaleBox } from "../config-forms";
import { DoaMatrixCurrency, PackReadout } from "../config-readouts";
import PdCalibrationImport, { ImpactPreviewModal } from "./PdCalibrationImport";
import { openCalibrationPreview } from "./CalibrationPreview";
import { AutoDecisionPreviewModal } from "./AutoDecisionGates";

const TYPES = [
  "CAPITAL_SA", "ECRA_MAPPING", "RATING_PD_MAP", "LGD_MAP",
  "PROVISIONING", "DOA_MATRIX", "CDD_TIERS", "EXPOSURE_LIMITS", "PRICING",
  "WORKFLOW_DEFINITION",
];

/** One pack-type read: the active pack, none (404), or a failure the page must show. */
type PackRead = { pack: any | null; error?: string };

/** The readiness read when it succeeded. */
function readinessOk(r: RulePackReadiness | { error: string } | undefined): RulePackReadiness | null {
  return r && !("error" in r) ? r : null;
}

/** Who may not sign this draft, as far as the client can see (the server stays authoritative). */
function clientSodReason(actor: string, p: any, control: "policy" | "model-risk"): string | null {
  const cal = p.payload?.calibration;
  if (sameActor(actor, p.createdBy)) return `You (${actor}) authored this draft — a different person must sign (SoD · AUTHOR ≠ SIGNER)`;
  if (cal && sameActor(actor, cal.importedBy)) return `You (${actor}) imported this calibration — a different person must sign (SoD · IMPORTER ≠ SIGNER)`;
  if (control === "model-risk" && sameActor(actor, p.policySignedOffBy)) return `You (${actor}) signed the policy control — model risk needs a different person (SoD · POLICY ≠ MODEL RISK)`;
  if (control === "policy" && sameActor(actor, p.modelRiskSignedOffBy)) return `You (${actor}) signed the model-risk control — policy needs a different person (SoD · POLICY ≠ MODEL RISK)`;
  return null;
}

export default function RulePacks() {
  const ctx = useApp();
  const { actor, nav } = ctx;
  const { run, busy, refusal, refusalKind } = useAction();
  const jurs = useAsync<any[]>(() => config.jurisdictions(), []);
  const [active, setActive] = useState<string>("");
  const [sel, setSel] = useState<string>("CAPITAL_SA");
  const [rev, setRev] = useState(0);
  const [draftScope, setDraftScope] = useState<"jurisdiction" | "all">("jurisdiction");
  const [selectedDraft, setSelectedDraft] = useState<number | null>(null);
  const [proposing, setProposing] = useState<{ type?: string } | null>(null);
  const [importing, setImporting] = useState(false);
  const [preview, setPreview] = useState<{ id: number; code: string; version: number; blockReason?: string | null; auto?: boolean } | null>(null);
  const reload = () => setRev((r) => r + 1);

  // The context defaults to the first configured jurisdiction — never a hard-coded regime.
  const codes = (jurs.data || []).map((j: any) => j.code as string);
  useEffect(() => {
    if (!active && codes.length) setActive(codes[0]);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [codes.join("|")]);

  const drafts = useAsync<any[]>(() => config.drafts(), [rev]);
  const packsQ = useAsync<Record<string, PackRead>>(() => (!active ? Promise.resolve({}) : Promise.all(TYPES.map((t) =>
    config.pack(active, t).then(
      (p): [string, PackRead] => [t, { pack: p }],
      // 404 means this jurisdiction has no pack of this type (a fact); anything else is a failure.
      (e: any): [string, PackRead] => [t, e?.status === 404 ? { pack: null } : { pack: null, error: String(e?.message ?? e) }],
    ))).then((entries) => Object.fromEntries(entries))), [active, rev]);
  const packs = packsQ.data || {};
  const pdStatusQ = useAsync<any>(() => (active ? pdCalibration.pdStatus(active) : Promise.resolve(null)), [active, rev]);
  // The currency a DOA_MATRIX's tiers are compared in, as decision-service routes on it (DoaExposure.matrixCurrency),
  // served on the DoA ladder — the readout names the served value rather than mirroring decision-service's config.
  const ladderQ = useAsync<DoaLadder | null>(() => (active && sel === "DOA_MATRIX" ? decision.doaLadder(active) : Promise.resolve(null)), [active, sel, rev]);

  // Sign-off readiness for the CURRENT actor, per draft: the buttons are gated with the server's own
  // reasons (importer, upstream author, missing role, missing preview, STALE) rather than a guess.
  const [readiness, setReadiness] = useState<Record<number, RulePackReadiness | { error: string }>>({});
  useEffect(() => {
    let alive = true;
    const list = drafts.data || [];
    Promise.all(list.map((p: any) => pdCalibration.readiness(p.id, actor).then(
      (r) => [p.id, r] as const,
      (e: any) => [p.id, { error: String(e?.message ?? e) }] as const,
    ))).then((entries) => { if (alive) setReadiness(Object.fromEntries(entries)); });
    return () => { alive = false; };
  }, [drafts.data, actor]);

  const profile = (jurs.data || []).find((j: any) => j.code === active);
  const read = packs[sel];
  const pack = read?.pack;
  const allDrafts = drafts.data || [];
  const shownDrafts = draftScope === "all" ? allDrafts : allDrafts.filter((p) => p.jurisdiction === active);
  const draft = allDrafts.find((p) => p.id === selectedDraft) || null;
  const packErrors = Object.entries(packs).filter(([, r]) => r.error);
  // decision-service's answer, only for the pack the ladder was read for; otherwise why there is none (the readout
  // then names the mirrored default, labelled as the offline fallback).
  const doaMatrixCurrency = ((): DoaMatrixCurrency | undefined => {
    if (sel !== "DOA_MATRIX" || !pack) return undefined;
    const l = ladderQ.data;
    if (ladderQ.error) return { unavailable: `the DoA ladder could not be read: ${ladderQ.error}` };
    if (!l) return { unavailable: ladderQ.loading ? "the DoA ladder is still loading" : "the DoA ladder was not read" };
    if (l.jurisdiction !== active || l.pack !== `${pack.code} v${pack.version}`) {
      return { unavailable: ladderQ.loading ? "the DoA ladder is still loading" : `the DoA ladder describes ${l.pack ?? "no pack"}, not this one` };
    }
    return { currency: l.matrixCurrency, source: l.matrixCurrencySource, problem: l.matrixCurrencyProblem ?? null };
  })();

  // A hand-authored RATING_PD_MAP drafted after an imported calibration is the offline fallback path.
  const importedBefore = (p: any) => allDrafts.some((d) => d.type === "RATING_PD_MAP" && d.jurisdiction === p.jurisdiction
      && d.payload?.calibration && d.id < p.id)
    || (p.jurisdiction === active && !!packs.RATING_PD_MAP?.pack?.payload?.calibration && packs.RATING_PD_MAP.pack.id < p.id);

  const signOff = (p: any, control: "policy" | "model-risk") => {
    const r = readiness[p.id];
    const head = r && !("error" in r) ? r.headVersion : p.basedOnVersion;
    const otherSigned = control === "policy" ? !!p.modelRiskSignedOffBy : !!p.policySignedOffBy;
    const controlName = control === "policy" ? "policy" : "model-risk";
    run(() => config.signoff(p.id, control, actor), {
      confirm: otherSigned ? {
        title: `Sign off (2 of 2) · ${controlName} · ${p.code} v${p.version}`,
        body: <>This is the activating signature: <b>{p.jurisdiction} {p.type} v{p.version}</b> becomes active and
          supersedes <b>v{head ?? "—"}</b>. Every engine that reads this pack moves to it.</>,
        confirmLabel: `Sign off and activate v${p.version}`,
      } : {
        title: `Sign off (1 of 2) · ${controlName} · ${p.code} v${p.version}`,
        body: `Records your ${controlName} signature. The draft stays inactive until a different person signs the other control.`,
        confirmLabel: "Sign off",
      },
      success: otherSigned ? `${p.code} v${p.version} activated — dual sign-off complete` : `${controlName} sign-off recorded`,
      reload,
    });
  };

  return (
    <div className="grid">
      <PageHeader lanes={["human", "det"]} laneLabels={{ human: "DUAL SIGN-OFF", det: "OF RECORD" }}
        status={drafts.data ? <StatusChip status={allDrafts.length ? "PENDING" : "NONE"} label={`${allDrafts.length} DRAFT(S) AWAITING SIGN-OFF`} /> : null}
        context={
          <div className="form-grid">
            <Select value={active} onChange={(v) => { setActive(v); setSelectedDraft(null); }} options={codes}
              placeholder={jurs.loading ? "Loading jurisdictions…" : "Jurisdiction"} ariaLabel="Jurisdiction" />
            <div className="muted small">{profile?.name ?? ""}</div>
          </div>
        }
        actions={<>
          <GateButton allowed={!!active} reason={!active ? "Choose a jurisdiction first" : null}
            onClick={() => { setImporting(false); setProposing((o) => (o ? null : {})); }}>{proposing ? "Close the editor" : "+ New pack version"}</GateButton>
          <GateButton kind="ghost" allowed={!!actor && !!active} reason={!actor ? "Sign in as a named human first" : !active ? "Choose a jurisdiction first" : null}
            onClick={() => setImporting(true)}>Import PD calibration (Auto-scoring)</GateButton>
        </>} />

      {jurs.error && <ErrorState what="jurisdictions" error={jurs.error} status={jurs.errorStatus} onRetry={jurs.reload} />}

      <Card title="Drafts awaiting dual sign-off"
        sub="A draft activates — superseding the prior version — only once BOTH controls sign: policy (POLICY_APPROVER) and model risk (MODEL_RISK), two different people, neither the author, importer or upstream author."
        right={<HumanBadge label="DUAL SIGN-OFF" />}>
        <Tabs active={draftScope} onChange={(k) => setDraftScope(k as "jurisdiction" | "all")}
          tabs={[
            { key: "jurisdiction", label: `${active || "This jurisdiction"} · ${allDrafts.filter((p) => p.jurisdiction === active).length}` },
            { key: "all", label: `All jurisdictions · ${allDrafts.length}` },
          ]} />
        {shownDrafts.length > 0 && !draft && <div className="muted small mt-8">Select a draft to sign it or open its impact preview.</div>}
        <div className="mt-12">
          {drafts.error ? <ErrorState what="rule-pack drafts" error={drafts.error} status={drafts.errorStatus} onRetry={drafts.reload} />
            : drafts.loading && !drafts.data ? <LoadingState label="Loading drafts" />
            : (
              <DataTable<any> id="rulepack-drafts" rows={shownDrafts} rowKey={(p) => String(p.id)} initialPageSize={10}
                onRowClick={(p) => setSelectedDraft(p.id)}
                rowClassName={(p) => (p.id === selectedDraft ? "is-selected" : undefined)}
                empty={<div className="muted">No drafts awaiting sign-off{draftScope === "jurisdiction" ? ` in ${active}` : ""}.</div>}
                columns={[
                  { key: "code", header: "Pack", render: (p) => <span className="ref">{p.code}</span> },
                  { key: "version", header: "Ver", align: "right", render: (p) => `v${p.version}` },
                  { key: "type", header: "Juris. · type", value: (p) => `${p.jurisdiction} ${p.type}`,
                    render: (p) => <span className="mono small">{p.jurisdiction} · {p.type}</span> },
                  { key: "createdBy", header: "Proposed by", render: (p) => <span className="ref">{p.createdBy || "—"}</span> },
                  { key: "source", header: "Source", value: (p) => (p.payload?.calibration ? "Auto-scoring" : "hand-authored"),
                    render: (p) => {
                      const cal = p.payload?.calibration;
                      if (cal) return <span className="small">Auto-scoring {cal.modelCode} r{cal.revision} · imported by <span className="ref">{cal.importedBy}</span></span>;
                      return p.type === "RATING_PD_MAP" && importedBefore(p)
                        ? <span className="row gap-6"><span className="small">hand-authored</span><FallbackBadge /></span>
                        : <span className="small">hand-authored</span>;
                    } },
                  { key: "basedOnVersion", header: "Drafted against", value: (p) => p.basedOnVersion ?? -1,
                    render: (p) => {
                      const r = readiness[p.id];
                      return (
                        <span className="row gap-6">
                          <span className="mono">{p.basedOnVersion == null ? "—" : `v${p.basedOnVersion}`}</span>
                          {r && !("error" in r) && r.stale && <StatusChip status="STALE" label={`STALE · HEAD v${r.headVersion}`} />}
                        </span>
                      );
                    } },
                  { key: "preview", header: "Impact preview", value: (p) => p.previewAckBy || "",
                    render: (p) => (p.type !== "RATING_PD_MAP" && !(p.type === "AUTO_DECISION_POLICY" && readinessOk(readiness[p.id])?.previewRequired) ? "—"
                      : p.previewAckBy ? <span className="small">recorded by <span className="ref">{p.previewAckBy}</span> · {fmt.date(p.previewAckAt)}</span>
                      : <StatusChip status="AWAITING" label="NOT RECORDED" />) },
                  { key: "policySignedOffBy", header: "Policy", render: (p) => p.policySignedOffBy ? <span className="ref">{p.policySignedOffBy}</span> : <StatusChip status="PENDING" /> },
                  { key: "modelRiskSignedOffBy", header: "Model risk", render: (p) => p.modelRiskSignedOffBy ? <span className="ref">{p.modelRiskSignedOffBy}</span> : <StatusChip status="PENDING" /> },
                ]} />
            )}
        </div>
        {draft && <DraftSignoff draft={draft} actor={actor} readiness={readiness[draft.id]} busy={busy}
          onSign={(c) => signOff(draft, c)}
          onPreview={(blockReason) => setPreview({ id: draft.id, code: draft.code, version: draft.version, blockReason,
            auto: draft.type === "AUTO_DECISION_POLICY" })}
          onOpenPreviewScreen={() => openCalibrationPreview(nav, draft.id)} />}
        {refusal && <RefusalNotice message={refusal} kind={refusalKind ?? undefined} rule="AUTHOR ≠ SIGNER · POLICY ≠ MODEL RISK" />}
      </Card>

      {importing && (
        <Modal wide title="Import a PD calibration from Auto-scoring" onClose={() => setImporting(false)}>
          <PdCalibrationImport jurisdiction={active} actor={actor} activePdPack={packs.RATING_PD_MAP?.pack || null}
            onDone={reload} onHandAuthor={() => { setImporting(false); setProposing({ type: "RATING_PD_MAP" }); }} />
        </Modal>
      )}

      {preview?.auto && (
        <AutoDecisionPreviewModal packId={preview.id} packCode={preview.code} version={preview.version} actor={actor}
          blockReason={preview.blockReason} onClose={() => setPreview(null)} onRecorded={reload} />
      )}

      {preview && !preview.auto && (
        <ImpactPreviewModal packId={preview.id} packCode={preview.code} version={preview.version} actor={actor}
          blockReason={preview.blockReason} onClose={() => setPreview(null)} onRecorded={reload} />
      )}

      {proposing && active && (
        <ProposePack key={proposing.type ?? "any"} jurisdiction={active} initialType={proposing.type} packs={packs}
          onCancel={() => setProposing(null)} onDone={() => { setProposing(null); reload(); }} />
      )}

      {packErrors.length > 0 && (
        <DegradedNotice source={`${packErrors.length} pack read(s)`}>
          {packErrors.map(([t, r]) => `${t}: ${r.error}`).join(" · ")}
        </DegradedNotice>
      )}

      {active && (
        <div className="grid cols-2">
          <Card title={`Jurisdiction profile · ${active}`} sub={profile?.name}>
            {profile ? (
              <KeyValue items={[
                ["Capital approach", profile.capitalApproach],
                ["Capital ruleset", profile.capitalRuleset],
                ["ECRA mapping", profile.ecraMapping],
                ["CVA approach", profile.cvaApproach || "—"],
                ["Due diligence required", profile.dueDiligenceRequired ? "yes" : "no"],
                ["Provisioning", (profile.provisioningFrameworks || []).join(", ")],
                ["Reported provision", profile.reportedProvisionPolicy],
                ["Large exposure", profile.exposureLimits],
                ["Data residency", profile.dataResidency],
                ["Reporting pack", profile.reportingPack],
              ]} />
            ) : <LoadingState rows={4} />}
          </Card>

          <Card title="Active rule packs" sub="Versioned, effective-dated, dual-signed (policy + model risk)."
            right={<DeterministicBadge label="OF RECORD" />}>
            <Tabs active={sel} onChange={setSel} tabs={TYPES.map((t) => ({ key: t, label: t }))} />
            <div className="mt-12">
              {packsQ.loading && !packsQ.data ? <LoadingState rows={3} />
                : packsQ.error ? <ErrorState what="rule packs" error={packsQ.error} onRetry={packsQ.reload} />
                : read?.error ? <ErrorState what={`the ${sel} pack`} error={read.error} onRetry={reload} />
                : pack ? (
                  <div className="stack">
                    <div className="flexbetween">
                      <span className="mono">{pack.code} · v{pack.version} · eff {fmt.date(pack.effectiveFrom)}</span>
                      <span className="row gap-6">
                        <StatusChip status={pack.active ? "ACTIVE" : "SUPERSEDED"} />
                        {pack.fullySignedOff
                          ? <StatusChip status="SIGNED" label="DUAL SIGN-OFF COMPLETE" />
                          : <StatusChip status="PENDING" label="AWAITING SIGN-OFF" />}
                      </span>
                    </div>
                    <KeyValue keyPrefix="sig" items={[
                      ["Policy", <span className="ref">{pack.policySignedOffBy || "—"}</span>],
                      ["Model risk", <span className="ref">{pack.modelRiskSignedOffBy || "—"}</span>],
                      ["Proposed by", <span className="ref">{pack.createdBy || "—"}</span>],
                    ]} />
                    {sel === "RATING_PD_MAP" && pack.payload?.calibration && (
                      <div className="row small">
                        <DeterministicBadge label="PD OF RECORD" />
                        <span>
                          Calibration: Auto-scoring {pack.payload.calibration.modelCode} r{pack.payload.calibration.revision}
                          {" · "}<span className="ref">{pack.payload.calibration.revisionHash}</span> · imported by {pack.payload.calibration.importedBy}
                          {" · "}upstream {(pack.payload.calibration.upstreamAuthors || []).join(", ")}
                        </span>
                      </div>
                    )}
                    {sel === "RATING_PD_MAP" && pdStatusQ.error && (
                      <DegradedNotice source="PD calibration status" error={pdStatusQ.error}>ladder coverage is not shown</DegradedNotice>
                    )}
                    {sel === "RATING_PD_MAP" && pdStatusQ.data && !pdStatusQ.data.valid && (
                      <Notice kind="warn" title="Off-ladder / partial">
                        {pdStatusQ.data.problems.join("; ")} — rating keeps per-grade behaviour; author a corrected draft.
                      </Notice>
                    )}
                    <div className="row small">
                      <NavLink to="audit" opts={{ focus: `subject:RulePack:${pack.id}` }} kind="chip">Pack history in the Audit Trail →</NavLink>
                      {sel === "WORKFLOW_DEFINITION" && <NavLink to="workflowtracker" kind="chip">Workflow Tracker →</NavLink>}
                      {sel === "DOA_MATRIX" && <><NavLink to="approvalrules" kind="chip">Approval Rules →</NavLink><NavLink to="cockpit" kind="chip">Decision Cockpit →</NavLink></>}
                      {sel === "RATING_PD_MAP" && <NavLink to="calibrationpreview" kind="chip">Calibration Impact Preview →</NavLink>}
                    </div>
                    {/* The pack's full parameter readout (ladders, weights, tiers): the record behind the version and
                        sign-off facts above, one click away. Opened once, it stays open across the type tabs. */}
                    <Fold label={`Show the ${sel} pack parameters`}>
                      <PackReadout type={sel} payload={pack.payload} jurisdiction={active} matrixCurrency={doaMatrixCurrency} />
                    </Fold>
                  </div>
                ) : <div className="muted">No {sel} pack is active for {active}.</div>}
            </div>
          </Card>
        </div>
      )}
    </div>
  );
}

/** The selected draft's sign-off controls, with every reason the client and the server state. */
function DraftSignoff({ draft: p, actor, readiness, busy, onSign, onPreview, onOpenPreviewScreen }: {
  draft: any; actor: string; readiness: RulePackReadiness | { error: string } | undefined; busy: boolean;
  onSign: (control: "policy" | "model-risk") => void;
  onPreview: (blockReason: string | null) => void;
  onOpenPreviewScreen: () => void;
}) {
  const r = readiness && !("error" in readiness) ? readiness : null;
  const readErr = readiness && "error" in readiness ? readiness.error : null;
  const reasonFor = (control: "policy" | "model-risk"): string | null => {
    const signedBy = control === "policy" ? p.policySignedOffBy : p.modelRiskSignedOffBy;
    if (!actor) return "Sign in as a named human first";
    if (signedBy) return `Already signed by ${signedBy}`;
    const sod = clientSodReason(actor, p, control);
    if (sod) return sod;
    if (readErr) return `Sign-off readiness could not be read (${readErr}) — reload before signing`;
    if (!r) return "Checking sign-off readiness…";
    const c = control === "policy" ? r.policy : r.modelRisk;
    return c.eligible ? null : (c.reasons.join("; ") || "Not eligible to sign this control");
  };
  const signatures = (p.policySignedOffBy ? 1 : 0) + (p.modelRiskSignedOffBy ? 1 : 0);
  const n = signatures + 1;
  const policyReason = reasonFor("policy");
  const mrReason = reasonFor("model-risk");
  // Who may RECORD the impact preview: the prospective model-risk signer. The sign-off's own "preview not recorded"
  // reason must not block recording it (it is exactly what the recording clears).
  const ackReason = (() => {
    if (!mrReason || mrReason.startsWith("Checking")) return null;
    if (!r || mrReason !== (r.modelRisk.reasons.join("; ") || "Not eligible to sign this control")) return mrReason;
    const rest = r.modelRisk.reasons.filter((x) => !/preview recorded by the signer/i.test(x));
    return rest.length ? rest.join("; ") : null;
  })();
  const isPd = p.type === "RATING_PD_MAP";
  const isAutoPreview = p.type === "AUTO_DECISION_POLICY" && !!r?.previewRequired;
  return (
    <Panel className="mt-12" title={<span>Sign off · <span className="ref">{p.code}</span> v{p.version} · {p.jurisdiction} {p.type}</span>}
      right={<HumanBadge label="DUAL SIGN-OFF" />}>
      {r?.stale && <Notice kind="warn" title={`Stale — the line's head is v${r.headVersion}`}>{r.staleReason}</Notice>}
      {(r?.validatorProblems || []).length > 0 && (
        <Notice kind="warn" title="Validator problems">{r!.validatorProblems.join("; ")}</Notice>
      )}
      {isPd && (
        <div className="row small mb-8">
          {p.previewAckBy
            ? <span>Impact preview recorded by <span className="ref">{p.previewAckBy}</span> · {fmt.dateTime(p.previewAckAt)}</span>
            : <StatusChip status="AWAITING" label="IMPACT PREVIEW NOT RECORDED" />}
          <Button kind="ghost" size="sm" onClick={() => onPreview(ackReason)}>Open the impact preview</Button>
          <Button kind="subtle" size="sm" onClick={onOpenPreviewScreen}>Calibration Impact Preview screen →</Button>
        </div>
      )}
      {isAutoPreview && (
        <div className="row small mb-8">
          {p.previewAckBy
            ? <span>Impact preview recorded by <span className="ref">{p.previewAckBy}</span> · {fmt.dateTime(p.previewAckAt)}</span>
            : <StatusChip status="AWAITING" label="IMPACT PREVIEW NOT RECORDED" />}
          <Button kind="ghost" size="sm" onClick={() => onPreview(ackReason)}>Open the automated-decision impact preview</Button>
        </div>
      )}
      <div className="row">
        <GateButton allowed={!policyReason} reason={policyReason} busy={busy} onClick={() => onSign("policy")}>
          {p.policySignedOffBy ? "Policy signed" : `Policy · sign off (${n} of 2)`}
        </GateButton>
        <GateButton allowed={!mrReason} reason={mrReason} busy={busy} onClick={() => onSign("model-risk")}>
          {p.modelRiskSignedOffBy ? "Model risk signed" : `Model risk · sign off (${n} of 2)`}
        </GateButton>
      </div>
    </Panel>
  );
}

function ProposePack({ jurisdiction, initialType, packs, onDone, onCancel }: {
  jurisdiction: string; initialType?: string; packs: Record<string, PackRead>; onDone: () => void; onCancel: () => void;
}) {
  const { actor } = useApp();
  const { run, busy, refusal, refusalKind } = useAction();
  const [type, setType] = useState(initialType && TYPES.includes(initialType) ? initialType : TYPES[0]);
  const [code, setCode] = useState("");
  const [effectiveFrom, setEffectiveFrom] = useState("");
  const [payload, setPayload] = useState<any>({});
  const [payloadErrors, setPayloadErrors] = useState<Record<string, string>>({});
  const [initial, setInitial] = useState<any>({});
  const [resetKey, setResetKey] = useState(0);
  const [rationale, setRationale] = useState("");
  const [attempted, setAttempted] = useState(false);

  // Rule-pack payloads vary by type, so there is no curated schema: the editor is the form INFERRED
  // from the active pack's payload (contract §8A — never raw JSON by default; WORKFLOW_DEFINITION keeps
  // its own stage editor). Superseding an existing active pack of this type is treated as an edit →
  // the before/after diff + a rationale are shown.
  const activePack = packs[type]?.pack || null;
  const before = activePack?.payload || null;
  const isEdit = !!activePack;
  // The shape a new version's form offers: the active payload, minus a RATING_PD_MAP's calibration
  // provenance (written only by the Auto-scoring import — a hand-authored draft never carries it).
  const shape = useMemo(() => {
    if (!before) return undefined;
    const p = { ...before };
    if (type === "RATING_PD_MAP") delete p.calibration;
    return p;
  }, [before, type]);

  // A RATING_PD_MAP's `calibration` object is provenance written ONLY by the Auto-scoring import
  // connector; the server refuses a hand-made draft that carries one. So cloning an imported pack
  // copies its PDs and NOT its provenance — the hand-authored fallback must stay usable after an
  // import has activated.
  const strippedProvenance = type === "RATING_PD_MAP" && !!activePack?.payload?.calibration;
  function cloneActive() {
    if (!activePack) return;
    const p = { ...(activePack.payload || {}) };
    if (type === "RATING_PD_MAP") delete p.calibration;
    setInitial(p);
    setResetKey((k) => k + 1);
  }

  const errs = {
    code: attempted && !code.trim() ? "Pack code is required" : null,
    effectiveFrom: attempted && !effectiveFrom ? "Effective-from date is required" : null,
    payload: attempted && Object.keys(payloadErrors).length > 0 ? "Fix the highlighted payload fields first" : null,
  };
  const submit = () => {
    setAttempted(true);
    if (!code.trim() || !effectiveFrom || Object.keys(payloadErrors).length > 0 || (isEdit && !rationale.trim())) return;
    run(() => config.createRulePack(
      { code: code.trim(), type, jurisdiction, effectiveFrom, payload, rationale: rationale.trim() } as any, actor), {
      success: `Submitted ${jurisdiction}/${type} pack ${code.trim()} — a draft awaiting dual sign-off`,
      onDone: () => onDone(),
    });
  };
  return (
    <Card title={`+ New pack version · ${jurisdiction}`}
      sub="Created inactive and unsigned. It activates (superseding the prior version) only after policy AND model risk sign — the author cannot be a signer."
      right={isEdit ? <StatusChip status="CHANGED" label={`SUPERSEDES v${activePack.version}`} /> : <StatusChip status="NEW" label="NEW TYPE" />}>
      <div className="form-grid">
        <Field label="Pack type">
          <Select value={type} onChange={(v) => { setType(v); setInitial({}); setResetKey((k) => k + 1); }} options={TYPES} ariaLabel="Pack type" />
        </Field>
        <Field label="Pack code" required error={errs.code}>
          <input value={code} onChange={(e) => setCode(e.target.value)} placeholder="e.g. rbi_pricing_v2" />
        </Field>
        <Field label="Effective from" required error={errs.effectiveFrom}>
          <DatePicker value={effectiveFrom} onChange={setEffectiveFrom} ariaLabel="Effective from" />
        </Field>
      </div>

      {type === "RATING_PD_MAP" && packs.RATING_PD_MAP?.pack?.payload?.calibration && (
        <div className="row mb-8 gap-6">
          <FallbackBadge />
          <span className="small muted">A hand-authored PD map — the offline fallback to an Auto-scoring calibration import.</span>
        </div>
      )}
      {isEdit && (
        <div className="row mb-8 gap-6">
          <Button kind="subtle" size="sm" onClick={cloneActive}>Clone from active v{activePack.version}</Button>
          <span className="muted small">Prefill the payload from the currently active pack, then edit.</span>
          {strippedProvenance && (
            <span className="muted small">
              Calibration provenance (Auto-scoring {activePack.payload.calibration.modelCode} r{activePack.payload.calibration.revision})
              is not copied; a hand-authored pack carries none.
            </span>
          )}
        </div>
      )}

      {type === "WORKFLOW_DEFINITION" ? (
        <WorkflowEditor initial={initial} resetKey={resetKey}
          onChange={(p, e) => { setPayload(p); setPayloadErrors(e); }} />
      ) : (
        <PayloadEditor schema={null} initial={initial} resetKey={resetKey} shape={shape}
          onChange={(p, e) => { setPayload(p); setPayloadErrors(e); }} />
      )}
      {errs.payload && <Notice kind="err">{errs.payload}</Notice>}

      {isEdit && (
        <Panel title={`Diff vs active v${activePack.version}`}>
          <JsonDiff before={before} after={payload} />
        </Panel>
      )}

      <RationaleBox value={rationale} onChange={setRationale} show={attempted} required={isEdit}
        label={isEdit ? "Change rationale (required)" : "Rationale (optional for a brand-new pack type)"} />
      {refusal && <RefusalNotice message={refusal} kind={refusalKind ?? undefined} rule="AUTHOR ≠ SIGNER" />}
      <div className="btnrow">
        <GateButton allowed={!!actor} reason={!actor ? "Sign in as a named human first" : null} busy={busy} onClick={submit}>
          Submit for approval
        </GateButton>
        <Button kind="ghost" onClick={onCancel}>Cancel</Button>
      </div>
    </Card>
  );
}

/* ============================ WorkflowEditor ==============================
   Guided editor for a WORKFLOW_DEFINITION pack payload
   ({ segment, stp_eligible?, stages:[{ key,label,autonomy,ai,humanGate,slaHours,
   queueKey? }] }). A stage list is added / removed / reordered instead of raw
   JSON; an Advanced · raw JSON tab (never the default) is kept. Reports the same
   (payload, errors) shape as PayloadEditor so the sign-off flow + diff are
   unchanged. The structured form edits the payload object in place, so it
   round-trips faithfully — the JSON the backend receives is unchanged. */

// Stage autonomy codes (A / C / D, "—" = none) — the WORKFLOW_DEFINITION vocabulary, no CODE_VALUE domain.
// ui-contract: allow raw-vocab — no CODE_VALUE domain WORKFLOW_AUTONOMY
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

function Check({ label, checked, onChange }: { label: string; checked: boolean; onChange: (v: boolean) => void }) {
  return (
    <span className="ask-check">
      <label>
        <input type="checkbox" checked={checked} aria-label={label} onChange={(e) => onChange(e.target.checked)} />
        <span className="muted small">{checked ? "true" : "false"}</span>
      </label>
    </span>
  );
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

  const stages: any[] = useMemo(() => (Array.isArray(model.stages) ? model.stages : []), [model]);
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
      <div className="row mb-8">
        <Tabs active={mode} onChange={(k) => (k === mode ? undefined : k === "form" ? toForm() : toRaw())}
          tabs={[{ key: "form", label: "Form" }, { key: "raw", label: ADVANCED_RAW_TAB }]} />
        <span className="muted small">{mode === "form" ? "structured — workflow stages" : "hand-edit the full payload"}</span>
      </div>

      {mode === "form" ? (
        <div>
          <div className="form-grid">
            <Field label="Segment" hint="e.g. MID_CORPORATE, SME">
              <input value={model.segment ?? ""} onChange={(e) => setModel((m: any) => ({ ...m, segment: e.target.value }))} />
            </Field>
            <Field label="STP-eligible" hint="clean straight-through-processing path">
              <Check label="STP-eligible" checked={!!model.stp_eligible}
                onChange={(v) => setModel((m: any) => { const n = { ...m }; if (v) n.stp_eligible = true; else delete n.stp_eligible; return n; })} />
            </Field>
          </div>

          <div className="cfgform-list-head">
            <span className="cfgform-list-label">Stages</span>
            <Button kind="subtle" size="sm" onClick={addStage}>+ Add stage</Button>
          </div>
          {stages.length === 0 && <div className="cfgform-list-empty">No stages yet — use “+ Add stage”.</div>}
          {stages.map((s, i) => (
            <div className="cfgform-block" key={`${tick}-${i}`}>
              <div className="cfgform-block-head">
                <span className="cfgform-block-title">Stage {i + 1}{s.key ? ` · ${s.key}` : ""}</span>
                <div className="row gap-6">
                  <Button kind="subtle" size="sm" title="Move up" ariaLabel="Move up" disabled={i === 0} onClick={() => moveStage(i, -1)}>↑</Button>
                  <Button kind="subtle" size="sm" title="Move down" ariaLabel="Move down" disabled={i === stages.length - 1} onClick={() => moveStage(i, 1)}>↓</Button>
                  <Button kind="danger" size="sm" title="Remove stage" ariaLabel="Remove stage" onClick={() => removeStage(i)}>✕</Button>
                </div>
              </div>
              <div className="form-grid">
                <Field label="Key"><input value={s.key ?? ""} onChange={(e) => patchStage(i, { key: e.target.value })} /></Field>
                <Field label="Label"><input value={s.label ?? ""} onChange={(e) => patchStage(i, { label: e.target.value })} /></Field>
                <Field label="Autonomy" hint="A / C / D · — = none">
                  <Select value={s.autonomy ?? "C"} onChange={(v) => patchStage(i, { autonomy: v })} options={AUTONOMY} ariaLabel="Autonomy" />
                </Field>
                <Field label="AI permitted" hint="a permission, not an act">
                  <Check label="AI permitted" checked={!!s.ai} onChange={(v) => patchStage(i, { ai: v })} />
                </Field>
                <Field label="Human gate">
                  <Check label="Human gate" checked={!!s.humanGate} onChange={(v) => patchStage(i, { humanGate: v })} />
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
        <div data-raw-json-editor="workflow-definition">
          <Field label="Payload (JSON)" error={rawError || undefined}>
            <textarea rows={14} className="mono small" value={rawText} onChange={(e) => setRawText(e.target.value)} />
          </Field>
        </div>
      )}
    </div>
  );
}
