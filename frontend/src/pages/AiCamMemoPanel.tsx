import { useEffect, useState } from "react";
import { aicam, memoStudio, printing, type AiCamRedline } from "../api";
import { useApp } from "../app-context";
import { sameActor } from "../authz";
import {
  Button, Card, DataTable, DegradedNotice, DeterministicBadge, ErrorState, FallbackBadge, Fold, GateButton, GovSplit,
  HumanBadge, KeyValue, LoadingState, MarkdownView, ModuleFlow, ModuleStatus, NavLink, Notice, Panel, ProvenanceBadge,
  RefusalNotice, RichText, Select, StatusChip, shortId, useAction, useAiCapability, useAsync,
} from "../ui";
import { CommentarySources } from "./commentary-sources";

/**
 * Draft memo with AI CAM — a CPS module, part of Proposal Commentary, its one host (contract §4.1;
 * Credit Proposal shows a compact summary that links there). Never a separate product.
 *
 * CPS sends its figures of record to AI CAM as a structured input, with the deal's own documents and its real
 * request type / relationship / industry (or empty with the reason). Figure sections are CPS's own deterministic
 * render (never re-typed by a model); AI CAM writes only the narrative around them. A section that fails a check is
 * HELD — not presented as drafted text — until a named person releases or rewrites it. Each narrative section is an
 * advisory draft a named person other than the requester (and other than its last editor or releaser) approves;
 * every edit keeps the AI draft and records its reason, and the redline attributes each word. Every provenance chip
 * follows the API's own flag (the module's record of model use). AI CAM offline never hides a gate: the built-in
 * drafter is offered as the labelled fallback.
 */
const CAPABILITY = "commentary"; // CAPABILITY_CONTROLS "aicam.narrative"
const RULE = "APPROVER ≠ REQUESTER";

function holdList(holds: any[] | null | undefined) {
  return (holds || []).map((h: any, i: number) => <li key={i}><b>{String(h.check || "").replace(/_/g, " ").toLowerCase()}</b> ({h.family}) — {h.detail}</li>);
}

/** Theme A3: the AI draft against the current text, word by word, each run attributed. */
function Redline({ id, tick }: { id: number; tick: number }) {
  const rl = useAsync<AiCamRedline>(() => aicam.redline(id), [id, tick]);
  const versions = useAsync<any[]>(() => aicam.versions(id), [id, tick]);
  if (rl.loading && !rl.data) return <LoadingState label="Loading the redline" rows={2} />;
  if (rl.error) return <ErrorState what="the redline" error={rl.error} status={rl.errorStatus} onRetry={rl.reload} />;
  const r = rl.data!;
  return (
    <Panel title="Redline · AI draft against the current text" right={<HumanBadge label="EDITS ATTRIBUTED" />}>
      <div className="stack">
        <Notice kind="info">{r.disclaimer}</Notice>
        <span className="muted small">
          {r.versions} version(s) · {r.wordsKeptFromDraft} word(s) kept from the AI draft ({r.aiAuthor}) · {r.wordsAddedByPeople} added by
          {r.humanAuthors.length ? ` ${r.humanAuthors.join(", ")}` : " nobody yet"} · {r.wordsRemovedFromDraft} removed
        </span>
        <p className="redline mb-0">
          {r.segments.map((s, i) => s.op === "INSERT"
            ? <ins key={i} className="redline-ins" title={`written by ${s.author}`}>{s.text}</ins>
            : s.op === "DELETE"
              ? <del key={i} className="redline-del" title="AI draft text removed">{s.text}</del>
              : <span key={i} title={`kept from ${s.author}`}>{s.text}</span>)}
        </p>
        {versions.data && (
          <DataTable id="aicam-narrative-versions" minimal rows={versions.data} rowKey={(v: any) => String(v.versionNo)}
            columns={[
              { key: "versionNo", header: "Version", align: "right", render: (v: any) => `v${v.versionNo}` },
              { key: "source", header: "Source", render: (v: any) => v.source === "AI_DRAFT"
                ? <ProvenanceBadge modelDrafted={v.modelCalled} aiLabel="AI DRAFT · MODEL" engineLabel="AI DRAFT · OFFLINE COMPOSER" />
                : <HumanBadge label={v.source === "MANUAL" ? "HUMAN EDIT" : "EDITED BEFORE VERSIONING"} /> },
              { key: "author", header: "Author" },
              { key: "reason", header: "Reason", render: (v: any) => v.reason || "—" },
              { key: "moduleVersionNo", header: "AI CAM version", align: "right", render: (v: any) => v.moduleVersionNo ?? "—" },
            ]} />
        )}
      </div>
    </Panel>
  );
}

/** Theme A2: each figure with the document, page and paragraph it was traced to; the viewer opens the page. */
function Evidence({ refId, memoId, id }: { refId: string; memoId: number; id: number }) {
  const { actor } = useApp();
  const ev = useAsync<any>(() => aicam.evidence(id, actor), [id, actor]);
  const [viewer, setViewer] = useState<{ url: string; page: number | null; name: string } | null>(null);
  const [viewErr, setViewErr] = useState<string | null>(null);
  useEffect(() => () => { if (viewer) URL.revokeObjectURL(viewer.url); }, [viewer]);
  async function open(a: any) {
    try {
      setViewErr(null);
      const url = await aicam.documentUrl(refId, memoId, a.cpsDocumentId, actor);
      setViewer({ url, page: a.page ?? null, name: a.fileName || "document" });
    } catch (e: any) {
      setViewErr(String(e?.message || e));
    }
  }
  if (ev.loading && !ev.data) return <LoadingState label="Loading the evidence" rows={2} />;
  if (ev.error) return <ErrorState what="the evidence" error={ev.error} status={ev.errorStatus} onRetry={ev.reload} />;
  const figs: any[] = ev.data?.figures || [];
  return (
    <Panel title="Evidence · where each figure comes from">
      <div className="stack">
        <span className="muted small">{ev.data?.statement}</span>
        <DataTable id="aicam-evidence" minimal={figs.length <= 12} rows={figs} rowKey={(f: any, i?: number) => `${f.figure}-${i}`}
          columns={[
            { key: "figure", header: "Figure", render: (f: any) => <span className="mono">{f.figure}</span> },
            { key: "kind", header: "Traced as", render: (f: any) => <StatusChip status={f.kind === "unattributed" ? "WARNING" : "INFO"} label={String(f.kind || "").toUpperCase()} /> },
            { key: "anchors", header: "Source", sortable: false, render: (f: any) => (f.anchors || []).length === 0
              ? <span className="muted">no page located</span>
              : <span className="stack">{f.anchors.map((a: any, i: number) => a.kind === "CPS_FIGURES_PACKAGE"
                  ? <span key={i}><DeterministicBadge label="CPS FIGURES OF RECORD" /> <span className="muted small">“{a.quote}”</span></span>
                  : <span key={i} className="row">
                      <span>{a.fileName}{a.page ? `, p. ${a.page}` : ""}{a.paragraph ? `, para ${a.paragraph}` : ""}</span>
                      {a.cpsDocumentId != null && <Button size="sm" kind="ghost" onClick={() => void open(a)}>Open{a.page ? ` at p. ${a.page}` : ""}</Button>}
                      <span className="muted small">“{a.quote}”</span>
                    </span>)}</span> },
          ]} />
        {viewErr && <ErrorState what="the document" error={viewErr} />}
        {viewer && (
          <div className="stack">
            <div className="row"><span className="ref">{viewer.name}</span>{viewer.page && <span className="muted small">opened at page {viewer.page}</span>}
              <Button size="sm" kind="ghost" onClick={() => setViewer(null)}>Close</Button></div>
            <iframe className="doc-viewer" title={`${viewer.name}${viewer.page ? ` page ${viewer.page}` : ""}`}
              src={`${viewer.url}${viewer.page ? `#page=${viewer.page}` : ""}`} />
          </div>
        )}
      </div>
    </Panel>
  );
}

export default function AiCamMemoPanel({ refId, onChanged }: { refId: string; onChanged?: () => void }) {
  const { actor, notify } = useApp() as any;
  const aiOn = useAiCapability(CAPABILITY);
  const status = useAsync(() => aicam.status(), []);
  const memos = useAsync<any[]>(() => aicam.listMemos(refId), [refId]);
  const pkg = useAsync<any>(() => aicam.figuresPackage(refId), [refId]);
  const rows = useAsync<any[]>(() => aicam.narratives(refId), [refId]);
  const requestTypes = useAsync<any[]>(() => memoStudio.requestTypes(actor), [actor]);
  const { run, busy, refusal, refusalKind } = useAction();
  const [selectedMemo, setSelectedMemo] = useState<number | null>(null);
  const [memo, setMemo] = useState<any>(null);
  const [memoErr, setMemoErr] = useState<string | null>(null);
  const [memoTick, setMemoTick] = useState(0);
  const [section, setSection] = useState<string | null>(null);
  const [editText, setEditText] = useState<string>("");
  const [requestType, setRequestType] = useState<string>("");
  const [sendDocuments, setSendDocuments] = useState(true);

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
  const iReleased = !!n && sameActor(actor, n.releasedBy);
  const requestedReason = `You (${actor}) requested this draft — a different person must edit, release, approve or reject it (SoD · ${RULE})`;
  const editedReason = `You (${actor}) last edited this text — a different person must approve or reject it (SoD · EDITOR ≠ APPROVER)`;
  const releasedReason = `You (${actor}) released this section over the checks it failed — a different person approves it (SoD · RELEASER ≠ APPROVER)`;
  const figures: any[] = pkg.data?.pkg?.figures || [];
  const held = n?.status === "HELD";
  const holds = sel?.holdReasons || [];

  const requestBlock = !aiOn ? `AI capability ${CAPABILITY} is switched off — see AI Governance`
    : !available ? "AI CAM is offline — use the built-in drafter (offline fallback)" : null;
  const baseRequest = () => ({ requestType: requestType || undefined, sendDocuments });
  const anyHeld = (memo?.heldCount ?? 0) > 0;
  const missing = memo?.missingInformation || null;

  return (
    <Card title="Draft memo with AI CAM"
      sub="CPS sends its figures of record, the deal's documents and its request type to AI CAM. Figure sections are CPS's own deterministic render; AI CAM writes only the narrative, a section that fails a check is held, and each narrative section waits for a person other than the requester."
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
          <Select value={requestType} onChange={setRequestType} ariaLabel="Request type" autoSingle={false}
            options={[{ code: "", label: "Request type: derive it from the deal" },
              ...(requestTypes.data || []).map((r: any) => ({ code: r.code, label: `${r.label} · ${r.templateKey || "general format"}` }))]} />
          <label className="row small">
            <input type="checkbox" checked={sendDocuments} onChange={(e) => setSendDocuments(e.target.checked)} />
            Send the deal's documents to AI CAM
          </label>
          <GateButton allowed={!requestBlock} reason={requestBlock} busy={busy}
            onClick={() => run(() => aicam.requestMemo(refId, baseRequest(), actor), {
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
          {memo && (memo.status === "READY" || memo.status === "SUPERSEDED") && (
            <>
              <GateButton kind="ghost" allowed={!anyHeld} reason="A held section is not presented as drafted text — release or rewrite it before exporting"
                onClick={() => void printing.downloadFile(aicam.exportPath(refId, memo.id, "docx"), actor, notify)}>Export Word</GateButton>
              <GateButton kind="ghost" allowed={!anyHeld} reason="A held section is not presented as drafted text — release or rewrite it before exporting"
                onClick={() => void printing.downloadFile(aicam.exportPath(refId, memo.id, "pdf"), actor, notify)}>Export PDF</GateButton>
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
                {anyHeld && <StatusChip status="HELD" label={`${memo.heldCount} HELD`} />}
              </div>
              {memo.statement && <Notice kind="info">{memo.statement}</Notice>}
              <KeyValue items={[
                ["Request type", memo.requestType ? `${memo.requestType} · ${String(memo.requestTypeBasis || "").replace(/_/g, " ").toLowerCase()}` : "not known — sent empty"],
                ["Relationship", memo.relationship || "not known — sent empty"],
                ["Industry", memo.industryCode || "not known — sent empty"],
                ["Format", `${memo.templateKey}${memo.templateVersion ? ` v${memo.templateVersion}` : ""}${memo.templateBasis ? ` · ${String(memo.templateBasis).replace(/_/g, " ").toLowerCase()}` : ""}`],
                ["Deal documents sent", String((memo.documents || []).filter((d: any) => d.sent).length)],
                ["Gaps", memo.proceedWithGaps ? `drafted with the gaps disclosed${memo.gapsAcknowledgedBy ? ` — ${memo.gapsAcknowledgedBy}: “${memo.gapsReason}”` : " (policy)"}` : "not proceeding with gaps"],
              ]} />
              {memo.derivation && (
                <Fold label="How CPS knew the request type, relationship and industry">
                  <ul className="mb-0 small">
                    {["requestType", "relationship", "industry"].map((k) => memo.derivation[k] ? <li key={k}>{memo.derivation[k]}</li> : null)}
                  </ul>
                </Fold>
              )}
              {(memo.documents || []).length > 0 && (
                <Fold label="The deal's documents sent to AI CAM" count={(memo.documents || []).length}>
                  <DataTable id="aicam-documents" minimal rows={memo.documents} rowKey={(d: any) => String(d.cpsDocumentId)}
                    columns={[
                      { key: "fileName", header: "Document" },
                      { key: "classifiedType", header: "CPS class" },
                      { key: "moduleDoctype", header: "AI CAM type", render: (d: any) => d.moduleDoctype || <span className="muted">{d.tagReason || "untagged"}</span> },
                      { key: "sent", header: "Sent", render: (d: any) => d.sent ? <StatusChip status="SENT" /> : <span className="muted">{d.reason}</span> },
                    ]} />
                </Fold>
              )}

              {memo.status === "NEEDS_INFORMATION" && missing && (
                <Notice kind="gate" lane="human" laneLabel="MISSING INFORMATION · NOTHING ESTIMATED" title="AI CAM did not draft: information is missing">
                  <div className="stack">
                    <span>{missing.statement}</span>
                    <ul className="mb-0">{(missing.documents || []).map((p: any, i: number) => <li key={i}><b>{p.label}</b> — {p.prompt}</li>)}</ul>
                    <div className="row">
                      <GateButton allowed={!requestBlock} reason={requestBlock} busy={busy}
                        consequence="that you proceed with these documents disclosed as gaps; AI CAM writes [not provided], never an estimate"
                        onClick={() => run((i) => aicam.requestMemo(refId, { ...baseRequest(), proceedWithGaps: true, gapsReason: String(i?.reason ?? "").trim() }, actor), {
                          confirm: { title: "Draft with the gaps disclosed", confirmLabel: "Proceed",
                            fields: [{ name: "reason", label: "Why draft before these documents arrive", kind: "textarea", required: true }] },
                          success: "AI CAM memo requested with the gaps disclosed", onDone: (m: any) => { setSelectedMemo(m.id); reloadAll(); },
                        })}>Proceed with the gaps disclosed…</GateButton>
                      <span className="muted small">or attach the documents to the deal and request again</span>
                    </div>
                  </div>
                </Notice>
              )}
              {missing && (missing.facts || []).length > 0 && (
                <Notice kind="warn" title="Facts AI CAM wrote as [not provided]">
                  <ul className="mb-0">{missing.facts.map((f: any, i: number) => (
                    <li key={i}><b>{f.name}</b> — {f.prompt}<ul className="mb-0 small">{(f.lines || []).map((l: string, j: number) => <li key={j}>{l}</li>)}</ul></li>
                  ))}</ul>
                </Notice>
              )}
              {memo.warnings?.length > 0 && (
                <ul className="muted small mb-0">{memo.warnings.map((w: string, i: number) => <li key={i}>{w}</li>)}</ul>
              )}
              {memo.moduleGaps && (
                <details><summary className="small">AI CAM's own data-gap disclosure</summary><MarkdownView md={memo.moduleGaps} /></details>
              )}
              {rows.error && <ErrorState what="AI CAM narratives" error={rows.error} status={rows.errorStatus} onRetry={rows.reload} />}

              {(memo.sections || []).length > 0 && (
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
                  { key: "review", header: "Review", render: (s: any) => (byCode[s.sectionCode]
                    ? <span title={(s.holdReasons || []).map((h: any) => h.check).join(", ")}><StatusChip status={byCode[s.sectionCode].status} /></span> : "—") },
                  { key: "flags", header: "Figure flags", render: (s: any) => {
                    const r = byCode[s.sectionCode];
                    return r && r.flaggedCount > 0 ? <StatusChip status="WARNING" label={`${r.flaggedCount} FIGURE(S) NOT IN PACKAGE`} /> : "—";
                  } },
                ]} />
              )}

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

              {sel && n && held && (
                <Notice kind="gate" lane="human" laneLabel="HELD · NOT DRAFTED TEXT" title={`${n.moduleSectionName || sel.name} is held`}>
                  <div className="stack">
                    <span>It failed {holds.length} check(s) and is not presented as drafted text until a named person releases it (with a reason) or rewrites it.</span>
                    <ul className="mb-0">{holdList(holds)}</ul>
                    <Fold label="The held text, for the person releasing or rewriting it">
                      <MarkdownView md={n.narrative} />
                    </Fold>
                    <RichText rows={6} value={editText} onChange={setEditText} disabled={iRequested} ariaLabel="Rewrite the held section" />
                    <div className="row">
                      <GateButton allowed={!iRequested} reason={requestedReason} busy={busy}
                        consequence="that you override the checks this section failed; it then waits for approval by someone else"
                        onClick={() => run((i) => aicam.releaseNarrative(n.id, String(i?.reason ?? "").trim(), actor), {
                          confirm: { title: "Release the held section", confirmLabel: "Release",
                            fields: [{ name: "reason", label: "Why the failed checks do not stand", kind: "textarea", required: true }] },
                          success: "Released — it waits for approval by another person", reload: reloadAll,
                        })}>Release…</GateButton>
                      <GateButton kind="ghost" allowed={!iRequested && !!editText.trim()} reason={iRequested ? requestedReason : "Write the rewrite first"} busy={busy}
                        onClick={() => run((i) => aicam.editNarrative(n.id, editText, String(i?.reason ?? "").trim(), actor), {
                          confirm: { title: "Rewrite the held section", confirmLabel: "Save rewrite",
                            body: "The rewrite is a new version; the AI draft is kept. It is re-checked against CPS's figures of record.",
                            fields: [{ name: "reason", label: "Reason for the rewrite", kind: "textarea", required: true }] },
                          success: "Rewrite saved", reload: reloadAll,
                        })}>Save rewrite…</GateButton>
                      <GateButton kind="danger" allowed={!iRequested && !iEdited} reason={iRequested ? requestedReason : editedReason} busy={busy}
                        onClick={() => run((i) => aicam.reviewNarrative(n.id, false, String(i?.reason ?? "").trim(), actor), {
                          confirm: { title: "Reject the held section", confirmLabel: "Reject", tone: "danger",
                            fields: [{ name: "reason", label: "Reason", kind: "textarea", required: true }] },
                          success: "Rejected", reload: reloadAll,
                        })}>Reject</GateButton>
                    </div>
                  </div>
                </Notice>
              )}

              {sel && n && !held && (
                <div className="stack">
                  <GovSplit modelDrafted={n.llmDrafted}
                    advisoryLabel={"AI CAM narrative · " + (n.moduleSectionName || sel.name)}
                    advisory={
                      <div className="stack">
                        <MarkdownView md={n.narrative} />
                        {n.tablesWithheld > 0 && <span className="muted small">{n.tablesWithheld} table(s) withheld — CPS renders figures from its figures of record.</span>}
                        {n.releasedBy && <span className="muted small">held before release ({holds.map((h: any) => h.check).join(", ")}); released by {n.releasedBy}: “{n.releaseReason}”</span>}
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
                            onClick={() => run((i) => aicam.editNarrative(n.id, editText, String(i?.reason ?? "").trim(), actor), {
                              confirm: { title: "Save the edit", confirmLabel: "Save edit",
                                body: "Your edit is a new version beside the AI draft, which is kept; the redline shows both.",
                                fields: [{ name: "reason", label: "Reason for the edit", kind: "textarea", required: true }] },
                              success: "Narrative edited — figure check re-run", reload: reloadAll,
                            })}>Save edit…</GateButton>
                          <GateButton allowed={!iRequested && !iEdited && !iReleased} reason={iRequested ? requestedReason : iEdited ? editedReason : releasedReason} busy={busy}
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
                  <Redline id={n.id} tick={memoTick} />
                  <Evidence refId={refId} memoId={memo.id} id={n.id} />
                </div>
              )}
            </div>
          )}
      </div>
    </Card>
  );
}
