import { useEffect, useState } from "react";
import { aicam } from "../api";
import { useApp } from "../app-context";
import { sameActor } from "../authz";
import {
  Button, Card, DataTable, DegradedNotice, DeterministicBadge, ErrorState, FallbackBadge, GateButton, GovSplit,
  HumanBadge, KeyValue, LoadingState, MarkdownView, ModuleFlow, ModuleStatus, NavLink, Notice, ProvenanceBadge,
  RefusalNotice, RichText, Select, StatusChip, shortId, useAction, useAiCapability, useAsync,
} from "../ui";
import { CommentarySources } from "./commentary-sources";

/**
 * Draft memo with AI CAM — a CPS module, part of Proposal Commentary, its one host (contract §4.1;
 * Credit Proposal shows a compact summary that links there). Never a separate product.
 *
 * CPS sends its figures of record to AI CAM as a structured input. Figure sections are CPS's own
 * deterministic render (never re-typed by a model); AI CAM writes only the narrative around them.
 * Each narrative section is an advisory draft a named person other than the requester (and other
 * than its last editor) approves; only approved, still-fresh narrative reaches a credit proposal.
 * Every provenance chip on this panel follows the API's own flag (the module's record of model
 * use). AI CAM offline never hides a gate: the built-in drafter is offered as the labelled
 * fallback and its drafts carry the fallback badge wherever they are shown.
 */
const CAPABILITY = "commentary"; // CAPABILITY_CONTROLS "aicam.narrative"
const RULE = "APPROVER ≠ REQUESTER";

export default function AiCamMemoPanel({ refId, onChanged }: { refId: string; onChanged?: () => void }) {
  const { actor } = useApp();
  const aiOn = useAiCapability(CAPABILITY);
  const status = useAsync(() => aicam.status(), []);
  const memos = useAsync<any[]>(() => aicam.listMemos(refId), [refId]);
  const pkg = useAsync<any>(() => aicam.figuresPackage(refId), [refId]);
  const rows = useAsync<any[]>(() => aicam.narratives(refId), [refId]);
  const { run, busy, refusal, refusalKind } = useAction();
  const [selectedMemo, setSelectedMemo] = useState<number | null>(null);
  const [memo, setMemo] = useState<any>(null);
  const [memoErr, setMemoErr] = useState<string | null>(null);
  const [memoTick, setMemoTick] = useState(0);
  const [section, setSection] = useState<string | null>(null);
  const [editText, setEditText] = useState<string>("");

  const list: any[] = memos.data || [];
  const memoId = selectedMemo ?? (list[0]?.id ?? null);
  const available = status.data?.available ?? false;

  useEffect(() => {
    if (memoId == null) { setMemo(null); setMemoErr(null); return; }
    let cancelled = false;
    aicam.getMemo(refId, memoId)
      .then((m) => { if (!cancelled) { setMemo(m); setMemoErr(null); } })
      .catch((e) => { if (!cancelled) { setMemo(null); setMemoErr(String(e?.message || e)); } });
    return () => { cancelled = true; };
  }, [refId, memoId, memoTick]);

  // A DRAFTING memo is polled until the module run finishes; the GET itself imports it.
  useEffect(() => {
    if (!memo || memo.status !== "DRAFTING") return;
    const t = setTimeout(() => { setMemoTick((x) => x + 1); rows.reload(); }, 2000);
    return () => clearTimeout(t);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [memo]);

  const reloadAll = () => { memos.reload(); rows.reload(); setMemoTick((x) => x + 1); onChanged?.(); };

  const narrativeRows: any[] = (rows.data || []).filter((r: any) => r.source === "AICAM" && memo && r.memoId === memo.id);
  const byCode: Record<string, any> = {};
  for (const r of narrativeRows) byCode[r.section] = r;
  const sel = memo?.sections?.find((s: any) => s.sectionCode === section) || null;
  const n = sel ? byCode[sel.sectionCode] : null;
  const iRequested = !!n && sameActor(actor, n.draftedBy);
  const iEdited = !!n && sameActor(actor, n.editedBy);
  const requestedReason = `You (${actor}) requested this draft — a different person must edit, approve or reject it (SoD · ${RULE})`;
  const editedReason = `You (${actor}) last edited this text — a different person must approve or reject it (SoD · EDITOR ≠ APPROVER)`;
  const figures: any[] = pkg.data?.pkg?.figures || [];

  const requestBlock = !aiOn ? `AI capability ${CAPABILITY} is switched off — see AI Governance`
    : !available ? "AI CAM is offline — use the built-in drafter (offline fallback)" : null;

  return (
    <Card title="Draft memo with AI CAM"
      sub="CPS sends its figures of record to AI CAM as input. Figure sections are CPS's own deterministic render; AI CAM writes only the narrative around them, and each narrative section waits for a person other than the requester."
      right={<ModuleStatus module="AI CAM" status={status.data ? { available: status.data.available, message: status.data.message } : null} />}>
      <div className="stack">
        {/* Rendered only once the memo is READY: before then the panel cannot know whether a model
            drafted anything. The READY lane follows memo.modelCalled — the module's own record. */}
        {memo && (
          <ModuleFlow module="AI CAM" verb="DRAFTS NARRATIVE"
            modelCalled={memo.status === "READY" ? (typeof memo.modelCalled === "boolean" ? memo.modelCalled : null) : undefined}
            human={`SoD · ${RULE}`} note="figures rendered by CPS — never re-typed by a model" />
        )}
        {status.error && <DegradedNotice source="AI CAM status" error={status.error}>the module's availability is not known</DegradedNotice>}
        {!aiOn && (
          <Notice kind="info">
            AI capability {CAPABILITY} is switched off — <NavLink to="governance" opts={{ focus: `capability:${CAPABILITY}` }}>see AI Governance</NavLink>.
            The built-in drafter and every review gate stay available.
          </Notice>
        )}

        {status.data && !available && (
          <Notice kind="gate" title="AI CAM is offline">
            <div className="stack">
              <span>{status.data.message}</span>
              <div className="row">
                <Button busy={busy} onClick={() => run(() => aicam.fallbackDrafts(refId, {}, actor), {
                  success: "Fallback drafts created — review them in the built-in drafter below", reload: reloadAll,
                })}>Use built-in drafter (offline fallback)</Button>
                <FallbackBadge label="BUILT-IN FALLBACK · NO MODEL" />
              </div>
            </div>
          </Notice>
        )}

        <div className="row">
          <GateButton allowed={!requestBlock} reason={requestBlock} busy={busy}
            onClick={() => run(() => aicam.requestMemo(refId, {}, actor), {
              success: "AI CAM memo requested", onDone: (m: any) => { setSelectedMemo(m.id); reloadAll(); },
            })}>Draft memo with AI CAM</GateButton>
          {list.length > 1 && (
            <Select value={String(memoId ?? "")} onChange={(v) => setSelectedMemo(Number(v))} ariaLabel="Memo"
              options={list.map((m) => ({ code: String(m.id), label: `#${m.id} · ${m.status}` }))} />
          )}
          {memo && memo.status === "DRAFTING" && (
            <>
              <Button kind="ghost" busy={busy} onClick={() => run(() => aicam.refreshMemo(refId, memo.id, actor), { success: "Refreshed", reload: reloadAll })}>Refresh</Button>
              <GateButton kind="danger" busy={busy} allowed={sameActor(actor, memo.requestedBy)}
                reason={`Only the requester (${memo.requestedBy}) cancels this memo run`}
                onClick={() => run(() => aicam.cancelMemo(refId, memo.id, actor), {
                  confirm: { title: `Cancel AI CAM memo #${memo.id}`, confirmLabel: "Cancel the run", cancelLabel: "Keep it", tone: "danger" },
                  success: "Cancelled", reload: reloadAll,
                })}>Cancel run</GateButton>
            </>
          )}
        </div>
        {refusal && <RefusalNotice message={refusal} rule={refusalKind === "sod" ? RULE : undefined} kind={refusalKind ?? undefined} />}

        {memos.error ? <ErrorState what="AI CAM memos" error={memos.error} status={memos.errorStatus} onRetry={memos.reload} />
          : memoErr ? <ErrorState what={`AI CAM memo #${memoId}`} error={memoErr} onRetry={() => setMemoTick((x) => x + 1)} />
          : memos.loading && !memos.data ? <LoadingState label="Loading AI CAM memos" rows={2} />
          : memo && (
            <div className="stack">
              <div className="row">
                <StatusChip status={memo.status} />
                <span className="ref">memo #{memo.id}</span>
                <span className="muted small">module run <span className="mono" title={String(memo.moduleRunId ?? "")}>{memo.moduleRunId ? shortId(String(memo.moduleRunId)) : "—"}</span></span>
                <span className="muted small">package <span className="ref" title={String(memo.packageSha256 ?? "")}>{memo.packageSha256 ? shortId(String(memo.packageSha256)) : "—"}</span></span>
                <span className="muted small">requested by {memo.requestedBy}</span>
                {memo.packageCurrent === false && <StatusChip status="STALE" label="STALE · FIGURES CHANGED" />}
              </div>
              {memo.statement && <Notice kind="info">{memo.statement}</Notice>}
              {memo.warnings?.length > 0 && (
                <ul className="muted small mb-0">{memo.warnings.map((w: string, i: number) => <li key={i}>{w}</li>)}</ul>
              )}
              {memo.moduleGaps && (
                <details><summary className="small">AI CAM's own data-gap disclosure</summary><MarkdownView md={memo.moduleGaps} /></details>
              )}
              {rows.error && <ErrorState what="AI CAM narratives" error={rows.error} status={rows.errorStatus} onRetry={rows.reload} />}

              <DataTable minimal={(memo.sections || []).length <= 12} id="aicam-sections" rows={memo.sections || []}
                rowKey={(s: any) => s.sectionCode}
                onRowClick={(s: any) => { setSection(s.sectionCode); setEditText(byCode[s.sectionCode]?.narrative || ""); }}
                rowClassName={(s: any) => (s.sectionCode === section ? "is-selected" : undefined)}
                columns={[
                  { key: "order", header: "#", align: "right" },
                  { key: "name", header: "Section" },
                  { key: "source", header: "Source", sortable: false, render: (s: any) => {
                    const r = byCode[s.sectionCode];
                    if (s.sourceChip === "AICAM_NARRATIVE" && r) {
                      return <ProvenanceBadge modelDrafted={r.llmDrafted} aiLabel="AI CAM · MODEL-DRAFTED" engineLabel="AI CAM · OFFLINE COMPOSER (NO MODEL)" />;
                    }
                    if (s.sourceChip === "CPS_FIGURES") return <DeterministicBadge label="CPS FIGURES · DETERMINISTIC" />;
                    return <span title={s.notImportedReason || ""}><StatusChip status="NOT_IMPORTED" /></span>;
                  } },
                  { key: "treatment", header: "Module", render: (s: any) => <span className="muted">{s.moduleSkipReason ? "skipped" : s.treatment}</span> },
                  { key: "review", header: "Review", render: (s: any) => (byCode[s.sectionCode] ? <StatusChip status={byCode[s.sectionCode].status} /> : "—") },
                  { key: "flags", header: "Figure flags", render: (s: any) => {
                    const r = byCode[s.sectionCode];
                    return r && r.flaggedCount > 0 ? <StatusChip status="WARNING" label={`${r.flaggedCount} FIGURE(S) NOT IN PACKAGE`} /> : "—";
                  } },
                ]} />

              {sel && sel.sourceChip === "CPS_FIGURES" && sel.figureSection && (
                <div className="stack">
                  <div className="row">
                    <DeterministicBadge label="CPS FIGURES · DETERMINISTIC" />
                    <span className="muted small">
                      {sel.figureSection.replacesModuleSection ? `replaces AI CAM section ${sel.name}; ` : ""}not drafted by any model
                    </span>
                  </div>
                  <MarkdownView md={sel.figureSection.markdown} />
                </div>
              )}

              {sel && n && (
                <div className="stack">
                  <GovSplit modelDrafted={n.llmDrafted}
                    advisoryLabel={"AI CAM narrative · " + (n.moduleSectionName || sel.name)}
                    advisory={
                      <div className="stack">
                        <MarkdownView md={n.narrative} />
                        {n.tablesWithheld > 0 && <span className="muted small">{n.tablesWithheld} table(s) withheld — CPS renders figures from its figures of record.</span>}
                        {/* The module's own provenance for this section, as one sentence (ids behind Technical detail). */}
                        {n.sources && Object.keys(n.sources).length > 0 && <CommentarySources sources={n.sources} />}
                        {(n.figureCheck?.flagged || []).length > 0 && (
                          <div>
                            <span className="muted small">Figures not in the CPS figures package (matched = present in the package; attribution not verified):</span>
                            <ul className="mb-0">{n.figureCheck.flagged.map((f: any, i: number) => (
                              <li key={i}><b>{f.token}</b> {f.unit ? `(${f.unit})` : ""} — <span className="muted">…{f.context}…</span></li>
                            ))}</ul>
                          </div>
                        )}
                      </div>
                    }
                    authLabel={"CPS figures package · " + (n.packageSha256 ? shortId(String(n.packageSha256)) : "—")}
                    authBadgeLabel="CPS FIGURES · DETERMINISTIC" unchangedLabel="OF RECORD · UNCHANGED"
                    auth={pkg.error
                      ? <DegradedNotice source="CPS figures package" error={pkg.error}>the figures are not shown</DegradedNotice>
                      : <KeyValue items={figures.map((f: any) => [
                          <span title={`${f.pointer}${f.asOf ? " · as of " + f.asOf : ""}`}>{f.label}</span>, f.display,
                        ])} />} />
                  {n.status === "DRAFT" && (
                    <Notice kind="gate" lane="human" laneLabel={`SoD · ${RULE}`}>
                      <div className="stack">
                        <RichText rows={6} value={editText} onChange={setEditText} disabled={iRequested} ariaLabel="AI CAM narrative" />
                        <div className="row">
                          <GateButton kind="ghost" allowed={!iRequested} reason={requestedReason} busy={busy}
                            onClick={() => run(() => aicam.editNarrative(n.id, editText, actor), {
                              success: "Narrative edited — figure check re-run", reload: reloadAll,
                            })}>Save edit</GateButton>
                          <GateButton allowed={!iRequested && !iEdited} reason={iRequested ? requestedReason : editedReason} busy={busy}
                            onClick={() => run((i) => aicam.reviewNarrative(n.id, true, String(i?.note ?? "").trim() || undefined, actor), {
                              confirm: { title: "Approve this AI CAM narrative", confirmLabel: "Approve",
                                fields: [{ name: "note", label: "Note (optional)", kind: "textarea" }] },
                              success: "Approved", reload: reloadAll,
                            })}>Approve</GateButton>
                          <GateButton kind="danger" allowed={!iRequested && !iEdited} reason={iRequested ? requestedReason : editedReason} busy={busy}
                            onClick={() => run((i) => aicam.reviewNarrative(n.id, false, String(i?.reason ?? "").trim(), actor), {
                              confirm: { title: "Reject this AI CAM narrative", confirmLabel: "Reject", tone: "danger",
                                fields: [{ name: "reason", label: "Reason", kind: "textarea", required: true }] },
                              success: "Rejected", reload: reloadAll,
                            })}>Reject</GateButton>
                        </div>
                      </div>
                    </Notice>
                  )}
                  {n.status !== "DRAFT" && (
                    <div className="row"><HumanBadge label="HUMAN CONFIRMS" /><StatusChip status={n.status} />
                      <span className="muted small">{n.reviewedBy ? `by ${n.reviewedBy}` : ""}</span></div>
                  )}
                </div>
              )}
            </div>
          )}
      </div>
    </Card>
  );
}
