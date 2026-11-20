/* ============================================================================
   PD calibration import — Auto-scoring published revision → governed RATING_PD_MAP draft.

   NOTHING HERE IS AI. Auto-scoring is a built-in CPS module, the bank's own model workbench: a
   named human authored and published the calibration there, config-service pulls it server-side,
   and a named human here authors the CPS-grade → source-grade map. The draft lands INACTIVE and
   UNSIGNED; CPS's deterministic engine keeps computing the PD of record until a POLICY_APPROVER and
   a MODEL_RISK approver both sign. So this panel uses HumanBadge / DeterministicBadge / Unchanged
   and the module status chip only — never an AI chip. The authored-versus-record frame is a
   GovSplit whose advisory pane is declared HUMAN (an authored, inactive calibration).

   The grade map is NEVER pre-filled from equal names (CORP_V1's "C" is 22%, CPS's "C"
   was 40%, and CORP_V1 has no CCC or CC). The client-side checks mirror the server's
   PdCalibrationValidator for the author's convenience; the server is authoritative.
   ============================================================================ */
import { useMemo, useState } from "react";
import { pdCalibration, PdCalibrationModel, PdCalibrationPkg, PdCalibrationRevision, PdCalibrationStatus, fmt } from "../api";
import {
  Button, Card, DataTable, DeterministicBadge, ErrorState, Field, GateButton, GovSplit, LoadingState,
  Modal, ModuleStatus, Notice, Panel, RefusalNotice, Select, StatusChip, TableScroll, useAction, useAsync,
} from "../ui";
import { RationaleBox } from "../config-forms";
import { CalibrationPreviewPanel } from "./CalibrationPreview";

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

export default function PdCalibrationImport({ jurisdiction, actor, activePdPack, onDone, onHandAuthor }: {
  jurisdiction: string; actor: string; activePdPack: any | null; onDone: () => void;
  /** Opens the hand-authored RATING_PD_MAP path (the offline fallback). */
  onHandAuthor?: () => void;
  /** Legacy prop: success / failure now go through the shared notifier (useAction). */
  notify?: (t: string, e?: boolean) => void;
}) {
  const { run, busy, refusal, refusalKind } = useAction();
  const [model, setModel] = useState("");
  const [revisionId, setRevisionId] = useState("");
  const [map, setMap] = useState<Record<string, string>>({});
  const [rationale, setRationale] = useState("");
  const [attempted, setAttempted] = useState(false);
  const [result, setResult] = useState<any>(null);
  const [preview, setPreview] = useState<{ code: string; version: number; id: number } | null>(null);

  const statusQ = useAsync<PdCalibrationStatus>(() => pdCalibration.status(), []);
  const status = statusQ.data;
  const importPath = !!status && status.primaryPath === "AUTOSCORING_IMPORT";
  const modelsQ = useAsync<PdCalibrationModel[]>(
    () => (importPath && status?.servesCalibration && actor ? pdCalibration.models(actor) : Promise.resolve([])), [importPath, actor]);
  const revisionsQ = useAsync<PdCalibrationRevision[]>(
    () => (model && actor ? pdCalibration.revisions(model, actor) : Promise.resolve([])), [model, actor]);
  const pkgQ = useAsync<PdCalibrationPkg | null>(
    () => (model && revisionId && actor ? pdCalibration.pkg(model, revisionId, actor) : Promise.resolve(null)), [model, revisionId, actor]);
  const pkg = pkgQ.data;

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
  const blockReason = !actor ? "Sign in as a named human first"
    : !importable ? "This revision is not importable — see the problems above"
    : issues.length ? issues[0]
    : !rationale.trim() ? "Say why this grade map (the rationale is required)" : null;

  const submit = () => {
    setAttempted(true);
    if (blockReason || !src) return;
    run(() => pdCalibration.importDraft({
      modelCode: src.modelCode, revisionId: src.revisionId, gradeMap: map, jurisdiction,
      expectedRevisionHash: src.revisionHash, rationale: rationale.trim(),
    }, actor), {
      success: (r: any) => (r.duplicate ? "Replay — the existing draft was returned" : `Imported as draft ${r.draft.code} v${r.draft.version}`),
      onDone: (r: any) => { setResult(r); onDone(); },
    });
  };

  const modelOpts = (modelsQ.data || []).map((m) => ({
    code: m.modelCode, label: `${m.modelCode} · ${m.gradeCount} grades · ${(m.entityTypes || []).join(", ")}`,
  }));
  const revisionOpts = (revisionsQ.data || []).filter((r) => !r.superseded).map((r) => ({
    code: r.revisionId, label: `r${r.revision} · ${r.configHash} · published by ${r.publishedBy} ${fmt.date(r.publishedAt)}`,
  }));
  const supersededCount = (revisionsQ.data || []).filter((r) => r.superseded).length;

  return (
    <div className="stack">
      <div className="row">
        <ModuleStatus module="Auto-scoring" status={status ? { available: status.available, message: status.message } : statusQ.error ? null : undefined} />
        <DeterministicBadge label="PD OF RECORD · CPS ENGINE" />
      </div>
      <Notice kind="gate" lane="human" laneLabel="DUAL SIGN-OFF">
        Auto-scoring authors and versions the calibration; CPS&apos;s deterministic engine still computes the grade and PD of
        record. You are the named importer (the maker): the import lands as an INACTIVE, UNSIGNED RATING_PD_MAP draft that a
        policy approver and a model-risk approver — neither of them you — must sign.
      </Notice>

      {statusQ.loading && !status ? <LoadingState label="Asking Auto-scoring" />
        : statusQ.error ? <ErrorState what="the Auto-scoring module status" error={statusQ.error} status={statusQ.errorStatus} onRetry={statusQ.reload} />
        : !importPath ? (
          <Notice kind="warn" title="Auto-scoring offline — the hand-authored RATING_PD_MAP remains in force (offline fallback)">
            {status?.message} Author a RATING_PD_MAP by hand instead: the same validator and the same dual sign-off apply.
            {onHandAuthor && <div className="mt-8"><Button kind="ghost" onClick={onHandAuthor}>Use built-in hand authoring (offline fallback)</Button></div>}
          </Notice>
        ) : (
          <>
            {status!.ladderDrift.length > 0 && (
              <Notice kind="warn" title="Ladder drift">{status!.ladderDrift.join("; ")}</Notice>
            )}
            {modelsQ.error && <ErrorState what="the Auto-scoring models" error={modelsQ.error} status={modelsQ.errorStatus} onRetry={modelsQ.reload} />}
            <div className="form-grid">
              <Field label="Auto-scoring model" required>
                <Select value={model} onChange={(v) => { setModel(v); setRevisionId(""); setMap({}); setResult(null); }}
                  options={modelOpts} placeholder="— choose —" autoSingle={false} ariaLabel="Auto-scoring model" />
              </Field>
              <Field label="Published revision" required
                hint={supersededCount ? `only published revisions are candidates · ${supersededCount} superseded hidden` : "only published revisions are candidates"}>
                <Select value={revisionId} onChange={(v) => { setRevisionId(v); setMap({}); setResult(null); }}
                  options={revisionOpts} placeholder="— choose —" disabled={!model} autoSingle={false} ariaLabel="Published revision" />
              </Field>
            </div>
            {revisionsQ.error && <ErrorState what={`${model}'s revisions`} error={revisionsQ.error} status={revisionsQ.errorStatus} onRetry={revisionsQ.reload} />}
            {model && !revisionsQ.loading && !revisionsQ.error && revisionOpts.length === 0 && (
              <Notice kind="info">{model} has no published revision — nothing to import.</Notice>
            )}
            {pkgQ.error && <ErrorState what="the calibration package" error={pkgQ.error} status={pkgQ.errorStatus} onRetry={pkgQ.reload} />}
            {revisionId && pkgQ.loading && !pkg && <LoadingState label="Loading the calibration package" />}

            {src && pkg && (
              <>
                <Panel title={`Source scale · ${src.modelCode} r${src.revision}`}
                  right={<DeterministicBadge label="AUTHORED PDs" />}>
                  <div className="muted small mb-8">
                    revision <span className="ref">{src.revisionHash}</span> · calibration <span className="ref">{src.calibrationHash.slice(0, 12)}…</span> ·
                    created by <span className="ref">{src.createdBy}</span> · published by <span className="ref">{src.publishedBy}</span>
                  </div>
                  <DataTable<any> id="pdcal-source-scale" minimal rows={src.grades} rowKey={(g) => g.grade}
                    columns={[
                      { key: "grade", header: "Source grade", render: (g) => <span className="ref">{g.grade}</span> },
                      { key: "pd", header: "PD (as authored)", align: "right", render: (g) => <span className="mono">{pdText(g.pd)}</span> },
                    ]} />
                  {!importable && (
                    <Notice kind="warn" title="Not importable">
                      <ul>{pkg.eligibility.problems.map((p) => <li key={p}>{p}</li>)}</ul>
                    </Notice>
                  )}
                  <div className="muted small mt-8">{pkg.jurisdictionWide}</div>
                </Panel>

                <Panel title="Grade map · CPS ladder → source grade">
                  <div className="muted small mb-8">
                    Choose a source grade for EVERY CPS grade. Equal names are never mapped for you; collapsing several CPS
                    grades onto one source grade is allowed and disclosed.
                  </div>
                  <TableScroll>
                    {/* ui-contract: allow raw-table — grade-map matrix editor (one Select per CPS grade) */}
                    <table>
                      <thead><tr>
                        <th>CPS grade</th><th className="num">Active PD (v{activePdPack?.version ?? "—"})</th><th>Source grade</th>
                        <th className="num">Imported PD</th><th className="num">Δ vs active</th><th>Note</th>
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
                              <td className="num">{pdText(act)}</td>
                              <td>
                                <Select value={sg} onChange={(v) => setMap((m) => ({ ...m, [g]: v }))} disabled={!importable}
                                  options={src.grades.map((s) => ({ code: s.grade, label: `${s.grade} · ${pdText(s.pd)}` }))}
                                  placeholder="— choose —" autoSingle={false} ariaLabel={`Source grade for ${g}`} />
                              </td>
                              <td className="num">{pdText(imp)}</td>
                              <td className="num">{imp != null && act != null ? bps(imp - act) : "—"}</td>
                              <td className="small">{others.length ? `collapsed with ${others.join(", ")}` : ""}</td>
                            </tr>
                          );
                        })}
                      </tbody>
                    </table>
                  </TableScroll>
                  {unused.length > 0 && Object.keys(map).some((k) => map[k]) && (
                    <div className="row small mt-8">
                      <StatusChip status="UNMAPPED" label="UNUSED" />
                      <span>source grade(s) {unused.join(", ")} of {src.modelCode} are used by no CPS grade.</span>
                    </div>
                  )}
                  {issues.length > 0 && (
                    <Notice kind="warn" title="The map cannot be imported yet">
                      <ul>{issues.map((i) => <li key={i}>{i}</li>)}</ul>
                    </Notice>
                  )}
                </Panel>

                <Panel title="What this draft changes if both sign-offs land">
                  <div className="muted small mb-8">Jurisdiction-wide: once active, every segment in {jurisdiction} prices from these PDs.</div>
                  <DataTable<string> id="pdcal-change" minimal rows={ladder} rowKey={(g) => g}
                    columns={[
                      { key: "grade", header: "CPS grade", value: (g) => g, render: (g) => <span className="ref">{g}</span> },
                      { key: "change", header: "PD before → after", sortable: false, align: "right",
                        value: (g) => `${pdText(typeof activePayload[g] === "number" ? activePayload[g] : null)} → ${pdText(map[g] ? pdOf(map[g]) : null)}`,
                        render: (g) => <span className="mono">{pdText(typeof activePayload[g] === "number" ? activePayload[g] : null)} → {pdText(map[g] ? pdOf(map[g]) : null)}</span> },
                      { key: "source", header: "From source grade", value: (g) => map[g] || "", render: (g) => <span className="mono">{map[g] || "—"}</span> },
                    ]} />
                  {Object.entries(bySource).filter(([, cps]) => cps.length > 1).map(([sg, cps]) => (
                    <div key={sg} className="muted small mt-4">
                      {`{${cps.join(", ")}}`} all map to {`{${sg}}`} ({pdText(pdOf(sg))}). Collapsing grades is a disclosed
                      modelling choice; CPS never interpolates.
                    </div>
                  ))}
                </Panel>

                <GovSplit advisoryLane="human" advisoryLabel={`Auto-scoring r${src.revision} · authored · inactive`}
                  advisory={<>
                    <div className="mono small">revision {src.revisionHash} · calibration {src.calibrationHash.slice(0, 12)}…</div>
                    <div className="small">created by {src.createdBy} · published by {src.publishedBy}</div>
                  </>}
                  authBadgeLabel="PD OF RECORD"
                  authLabel={`RATING_PD_MAP v${activePdPack?.version ?? "—"} · ${activePdPack?.code ?? "no active pack"}`}
                  auth={<span>stays the PD of record until a policy approver and a model-risk approver both sign</span>} />

                <RationaleBox value={rationale} onChange={setRationale} show={attempted} required label="Why this grade map" />
                {refusal && <RefusalNotice message={refusal} kind={refusalKind ?? undefined} rule="IMPORTER ≠ SIGNER" />}
                <div>
                  <GateButton allowed={!blockReason} reason={attempted || issues.length ? blockReason : null} busy={busy} onClick={submit}>
                    Import as inactive, unsigned draft
                  </GateButton>
                </div>
              </>
            )}

            {result && (
              <Card title={`Draft ${result.draft.code} v${result.draft.version} (drafted against v${result.basedOnVersion})`} sub={result.message}>
                {result.duplicate && <StatusChip status="UNCHANGED" label="REPLAY · EXISTING DRAFT RETURNED" />}
                <ul>{(result.warnings || []).map((w: string) => <li key={w} className="small">{w}</li>)}</ul>
                <Notice kind="gate" lane="human" laneLabel="DUAL SIGN-OFF">
                  A model-risk approver opens the impact preview and records it; then policy and model-risk sign in the drafts
                  list. You imported it, so you cannot sign it.
                </Notice>
                <div className="mt-8">
                  <Button kind="ghost" onClick={() => setPreview({ code: result.draft.code, version: result.draft.version, id: result.draft.id })}>
                    View impact preview
                  </Button>
                </div>
              </Card>
            )}
          </>
        )}

      {preview && (
        <ImpactPreviewModal packId={preview.id} packCode={preview.code} version={preview.version} actor={actor}
          blockReason="You imported this draft — only the prospective model-risk signer records the preview"
          onClose={() => setPreview(null)} onRecorded={onDone} />
      )}
    </div>
  );
}

/**
 * risk-service's read-only Calibration Impact Preview, and the model-risk signer's acknowledgement.
 * Only an actor who could sign the model-risk control may record it (the server enforces this;
 * `blockReason` is the client pre-check, e.g. from the pack's sign-off readiness).
 */
export function ImpactPreviewModal({ packId, packCode, version, actor, onClose, onRecorded, blockReason }: {
  packId: number; packCode: string; version: number; actor: string;
  onClose: () => void; onRecorded: () => void;
  blockReason?: string | null;
  /** Legacy prop: messages now go through the shared notifier. */
  notify?: (t: string, e?: boolean) => void;
}) {
  const { run, busy, refusal, refusalKind } = useAction();
  const reason = !actor ? "Sign in as a named human first" : blockReason ?? null;
  return (
    <Modal wide title={`Calibration Impact Preview · ${packCode} v${version}`}
      sub="Read-only. No outcome-based discriminatory evidence exists for this calibration." onClose={onClose}
      footer={
        <GateButton allowed={!reason} reason={reason} busy={busy}
          onClick={() => run(() => pdCalibration.previewAck(packId, actor), {
            confirm: {
              title: `Record the impact preview · ${packCode} v${version}`,
              body: "This records that you, the prospective model-risk signer, reviewed the preview. The model-risk sign-off stays blocked until it is recorded.",
              confirmLabel: "Record",
              fields: [{ name: "attest", label: "I have reviewed this Calibration Impact Preview", kind: "checkbox", required: true }],
            },
            success: `Impact preview recorded by ${actor}`,
            onDone: () => { onRecorded(); onClose(); },
          })}>Record that I reviewed it</GateButton>
      }>
      {refusal && <RefusalNotice message={refusal} kind={refusalKind ?? undefined} rule="MODEL-RISK SIGNER RECORDS" />}
      <CalibrationPreviewPanel packId={packId} />
    </Modal>
  );
}
