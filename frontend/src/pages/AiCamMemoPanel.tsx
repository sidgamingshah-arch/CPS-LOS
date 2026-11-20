import { useEffect, useState } from "react";
import { aicam } from "../api";
import { useApp } from "../app-context";
import {
  Badge, Button, Card, DeterministicBadge, GovFlow, GovSplit, HumanBadge, MarkdownView, ProvenanceBadge,
  Unchanged, useAsync,
} from "../ui";

/**
 * Draft memo with AI CAM — module step 4.
 *
 * CPS sends its figures of record to AI CAM as a structured input. Figure sections are CPS's own
 * deterministic render (never re-typed by a model); AI CAM writes only the narrative around them.
 * Each narrative section is an advisory draft a named person other than the requester (and other than
 * its last editor) approves; only approved, still-fresh narrative reaches a credit proposal. Every
 * provenance chip on this panel follows the API's own flag (the module's record of model use).
 */
export default function AiCamMemoPanel({ refId, onChanged }: { refId: string; onChanged?: () => void }) {
  const { actor, notify } = useApp();
  const status = useAsync(() => aicam.status().catch(() => null), []);
  const memos = useAsync(() => aicam.listMemos(refId).catch(() => []), [refId]);
  const pkg = useAsync(() => aicam.figuresPackage(refId).catch(() => null), [refId]);
  const rows = useAsync(() => aicam.narratives(refId).catch(() => []), [refId]);
  const [selectedMemo, setSelectedMemo] = useState<number | null>(null);
  const [memo, setMemo] = useState<any>(null);
  const [section, setSection] = useState<string | null>(null);
  const [editText, setEditText] = useState<string>("");
  const [busy, setBusy] = useState(false);

  const list: any[] = memos.data || [];
  const memoId = selectedMemo ?? (list[0]?.id ?? null);
  const available = status.data?.available ?? false;

  useEffect(() => {
    if (memoId == null) { setMemo(null); return; }
    let cancelled = false;
    aicam.getMemo(refId, memoId).then((m) => { if (!cancelled) setMemo(m); }).catch(() => setMemo(null));
    return () => { cancelled = true; };
  }, [refId, memoId]);

  // A DRAFTING memo is polled until the module run finishes; the GET itself imports it.
  useEffect(() => {
    if (!memo || memo.status !== "DRAFTING") return;
    const t = setTimeout(async () => {
      try { setMemo(await aicam.getMemo(refId, memo.id)); } catch { /* shown on next load */ }
      rows.reload();
    }, 2000);
    return () => clearTimeout(t);
  }, [memo, refId]);

  const narrativeRows: any[] = (rows.data || []).filter((r: any) => r.source === "AICAM" && memo && r.memoId === memo.id);
  const byCode: Record<string, any> = {};
  for (const r of narrativeRows) byCode[r.section] = r;
  const sel = memo?.sections?.find((s: any) => s.sectionCode === section) || null;
  const n = sel ? byCode[sel.sectionCode] : null;
  const iRequested = n && actor && actor.toLowerCase() === String(n.draftedBy || "").toLowerCase();
  const iEdited = n && actor && actor.toLowerCase() === String(n.editedBy || "").toLowerCase();

  async function act(fn: () => Promise<any>, ok: string) {
    setBusy(true);
    try { await fn(); notify(ok); memos.reload(); rows.reload(); if (memoId != null) setMemo(await aicam.getMemo(refId, memoId)); onChanged?.(); }
    catch (e: any) { notify(String(e?.message || e), true); }
    finally { setBusy(false); }
  }

  const figures: any[] = pkg.data?.pkg?.figures || [];

  return (
    <Card title="Draft memo with AI CAM"
      sub="CPS sends its figures of record to AI CAM as input. Figure sections are CPS's own deterministic render; AI CAM writes only the narrative around them, and each narrative section waits for a named person other than the requester."
      right={available ? <Badge kind="ok">AI CAM ONLINE</Badge> : <Badge kind="warn">AI CAM OFFLINE · BUILT-IN FALLBACK</Badge>}>
      {/* Rendered only once the memo is READY: before then the panel cannot know whether a model
          drafted anything, and a guessed lane would be the same defect in either direction. The
          READY lane follows memo.modelCalled — the module's own record. */}
      {memo && memo.status === "READY" && (
        <GovFlow modelDrafted={memo.modelCalled} ai="AI CAM DRAFTS NARRATIVE"
          aiLabel="AI CAM DRAFTS NARRATIVE · MODEL" engineLabel="AI CAM DRAFTS NARRATIVE · OFFLINE COMPOSER"
          human="NON-REQUESTER APPROVES EACH SECTION" note="figures rendered by CPS — never re-typed by a model" />
      )}

      {!available && status.data && (
        <div className="gate">
          {status.data.message}{" "}
          <Button busy={busy} onClick={() => act(() => aicam.fallbackDrafts(refId, {}, actor), "Fallback drafts created — review them below")}>
            Use built-in drafter (offline fallback)
          </Button>{" "}
          <DeterministicBadge label="BUILT-IN FALLBACK · NO MODEL" />
        </div>
      )}

      <div className="btnrow">
        <Button disabled={!available} busy={busy}
          onClick={() => act(async () => { const m = await aicam.requestMemo(refId, {}, actor); setSelectedMemo(m.id); }, "AI CAM memo requested")}>
          Draft memo with AI CAM
        </Button>
        {list.length > 1 && (
          <select value={memoId ?? ""} onChange={(e) => setSelectedMemo(Number(e.target.value))} title="Memo">
            {list.map((m) => <option key={m.id} value={m.id}>#{m.id} · {m.status}</option>)}
          </select>
        )}
        {memo && memo.status === "DRAFTING" && (
          <>
            <Button busy={busy} onClick={() => act(() => aicam.refreshMemo(refId, memo.id, actor), "Refreshed")}>Refresh</Button>
            <Button kind="danger" busy={busy} onClick={() => act(() => aicam.cancelMemo(refId, memo.id, actor), "Cancelled")}>Cancel</Button>
          </>
        )}
      </div>

      {memo && (
        <div style={{ marginTop: 10 }}>
          <div className="btnrow">
            <Badge kind={memo.status === "READY" ? "ok" : memo.status === "FAILED" ? "bad" : ""}>{memo.status}</Badge>
            <span>memo #{memo.id}</span>
            <span className="muted">module run {memo.moduleRunId}</span>
            <span className="muted">package {String(memo.packageSha256 || "").slice(0, 12)}</span>
            <span className="muted">requested by {memo.requestedBy}</span>
            {memo.packageCurrent === false && <Badge kind="bad">STALE — figures changed</Badge>}
          </div>
          <div className="gate">{memo.statement}</div>
          {memo.warnings?.length > 0 && (
            <ul className="muted">{memo.warnings.map((w: string, i: number) => <li key={i}>{w}</li>)}</ul>
          )}
          {memo.moduleGaps && (
            <details><summary>AI CAM's own data-gap disclosure</summary><MarkdownView md={memo.moduleGaps} /></details>
          )}

          <table className="tbl" style={{ marginTop: 8 }}>
            <thead><tr><th>#</th><th>Section</th><th>Source</th><th>Module</th><th>Review</th><th>Figure flags</th></tr></thead>
            <tbody>
              {(memo.sections || []).map((s: any) => {
                const r = byCode[s.sectionCode];
                return (
                  <tr key={s.sectionCode} onClick={() => { setSection(s.sectionCode); setEditText(r?.narrative || ""); }}
                    style={{ cursor: "pointer", fontWeight: section === s.sectionCode ? 600 : undefined }}>
                    <td>{s.order}</td>
                    <td>{s.name}</td>
                    <td>
                      {s.sourceChip === "AICAM_NARRATIVE" && r && (
                        <ProvenanceBadge modelDrafted={r.llmDrafted} aiLabel="AI CAM · MODEL-DRAFTED" engineLabel="AI CAM · OFFLINE COMPOSER (NO MODEL)" />
                      )}
                      {s.sourceChip === "AICAM_NARRATIVE" && !r && <Badge>NOT IMPORTED</Badge>}
                      {s.sourceChip === "CPS_FIGURES" && <DeterministicBadge label="CPS FIGURES · DETERMINISTIC" />}
                      {s.sourceChip === "NOT_IMPORTED" && <span title={s.notImportedReason || ""}><Badge>NOT IMPORTED</Badge></span>}
                    </td>
                    <td className="muted">{s.moduleSkipReason ? "skipped" : s.treatment}</td>
                    <td>{r ? r.status : ""}</td>
                    <td>{r && r.flaggedCount > 0 ? <Badge kind="warn">{r.flaggedCount} figure(s) not in package</Badge> : ""}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>

          {sel && sel.sourceChip === "CPS_FIGURES" && sel.figureSection && (
            <div style={{ marginTop: 10 }}>
              <DeterministicBadge label="CPS FIGURES · DETERMINISTIC" />{" "}
              <span className="muted">
                {sel.figureSection.replacesModuleSection ? `replaces AI CAM section ${sel.name}; ` : ""}not drafted by any model
              </span>
              <MarkdownView md={sel.figureSection.markdown} />
            </div>
          )}

          {sel && n && (
            <div style={{ marginTop: 10 }}>
              <GovSplit modelDrafted={n.llmDrafted}
                advisoryLabel={"AI CAM narrative · " + (n.moduleSectionName || sel.name)}
                advisory={
                  <div>
                    <MarkdownView md={n.narrative} />
                    {n.tablesWithheld > 0 && <div className="muted">{n.tablesWithheld} table(s) withheld — CPS renders figures from its figures of record.</div>}
                    {(n.figureCheck?.flagged || []).length > 0 && (
                      <div>
                        <div className="muted">Figures not in the CPS figures package (matched = present in the package; attribution not verified):</div>
                        <ul>{n.figureCheck.flagged.map((f: any, i: number) => (
                          <li key={i}><b>{f.token}</b> {f.unit ? `(${f.unit})` : ""} — <span className="muted">…{f.context}…</span></li>
                        ))}</ul>
                      </div>
                    )}
                  </div>
                }
                authLabel={"CPS figures package · " + String(n.packageSha256 || "").slice(0, 12)}
                auth={
                  <table className="tbl">
                    <tbody>
                      {figures.map((f: any) => (
                        <tr key={f.key}><td className="muted">{f.group}</td><td>{f.label}</td><td>{f.display}</td>
                          <td className="muted">{f.pointer}{f.asOf ? " · as of " + f.asOf : ""}</td><td><Unchanged label="OF RECORD" /></td></tr>
                      ))}
                    </tbody>
                  </table>
                } />
              {n.status === "DRAFT" && (
                <div className="gate" style={{ marginTop: 8 }}>
                  <HumanBadge label="NAMED NON-REQUESTER" />{" "}
                  {iRequested && <span className="muted">You requested this draft; a different person must edit, approve or reject it.</span>}
                  {!iRequested && iEdited && <span className="muted">You last edited this text; a different person must approve or reject it.</span>}
                  <textarea value={editText} onChange={(e) => setEditText(e.target.value)} rows={6} style={{ width: "100%" }} disabled={!!iRequested} />
                  <div className="btnrow">
                    <Button disabled={!!iRequested} busy={busy}
                      onClick={() => act(() => aicam.editNarrative(n.id, editText, actor), "Narrative edited — figure check re-run")}>Save edit</Button>
                    <Button kind="ok" disabled={!!iRequested || !!iEdited} busy={busy}
                      onClick={() => act(() => aicam.reviewNarrative(n.id, true, undefined, actor), "Approved")}>Approve</Button>
                    <Button kind="danger" disabled={!!iRequested || !!iEdited} busy={busy}
                      onClick={() => {
                        const note = window.prompt("Reason for rejecting this AI CAM narrative (required)");
                        if (note && note.trim()) act(() => aicam.reviewNarrative(n.id, false, note, actor), "Rejected");
                      }}>Reject</Button>
                  </div>
                </div>
              )}
            </div>
          )}
        </div>
      )}
    </Card>
  );
}
