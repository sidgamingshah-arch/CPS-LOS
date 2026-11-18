/**
 * DocGen — Template-driven Document Generation with Clause Surgery
 *
 * Generates formal credit documents (sanction letters, term sheets, facility
 * agreements) from versioned templates held in decision-service. Each document
 * starts as a DRAFT whose clauses are rendered deterministically from the template;
 * the credit officer can add standard T&C clauses from the clause library, remove or
 * inline-edit individual clauses, and preview the full rendered HTML before
 * committing. Nothing becomes binding until a named human hits "Confirm" — that
 * event is recorded in the audit trail with the actor's identity (X-Actor header).
 * Withdrawn documents move to WITHDRAWN and cannot be edited; the confirm gate is
 * the human accountability checkpoint (PRD §11).
 *
 * ATTRIBUTION: generation calls NO model, ever, under ANY configuration —
 * DocGenService.generate renders every clause body from the DOC_TEMPLATE_MASTER payload
 * with deterministic variable substitution and stamps audit.engine("DOCUMENT_GENERATED")
 * with modelCall=false; the sanction-letter path is the same method. The service's only
 * model call is llmPolishClause, reached solely from addClause for a CUSTOM clause, and
 * only when a provider is configured and answers. So the AI claim belongs on an individual
 * clause, not on the document — and the per-clause `source` field the API already returns
 * carries "· llm-polished" exactly on the clauses a model actually touched, which is what
 * the clause list now labels. A blanket "AI-drafted" on the generate step asserted a model
 * decision that cannot occur here, in the place a borrower reads.
 */

import { useState } from "react";
import { origination, docs, printing } from "../api";
import { useApp } from "../app-context";
import { AiBadge, Badge, Button, Card, EmptyState, Field, GovFlow, RichText, Select, useAsync } from "../ui";

/** Shape of a generated document as returned by docs.list / docs.generate */
type GeneratedDocument = {
  id: number;
  applicationReference: string;
  templateKey: string;
  format: string;
  title: string;
  html: string;
  clauseOrder: string[];
  clauses: Record<string, { title: string; text: string; source: string; addedBy?: string; editedBy?: string }>;
  variables: Record<string, unknown>;
  status: "DRAFT" | "CONFIRMED" | "ISSUED" | "WITHDRAWN";
  advisory: string;
  generatedBy: string;
  confirmedBy?: string;
  confirmedAt?: string;
  // Set only once the document has actually been withdrawn — absent, never empty, on every other
  // document, so a missing withdrawal is never rendered as a withdrawal by nobody.
  withdrawnBy?: string;
  withdrawnAt?: string;
  withdrawReason?: string;
};

function statusBadgeKind(status: string): string {
  if (status === "CONFIRMED" || status === "ISSUED") return "ok";
  if (status === "WITHDRAWN") return "bad";
  if (status === "DRAFT") return "ai";
  return "info";
}

export default function DocGen() {
  const { actor, notify, ref: ctxRef } = useApp();

  /* ── Deal selector ─────────────────────────────────────────── */
  const apps = useAsync(() => origination.list(), []);
  const [ref, setRef] = useState<string>(ctxRef ?? "");

  /* ── Document list for selected deal ──────────────────────── */
  const docList = useAsync<GeneratedDocument[]>(
    () => (ref ? docs.list(ref) as Promise<GeneratedDocument[]> : Promise.resolve([])),
    [ref],
  );

  /* ── Selected document (derived from list) ─────────────────── */
  const [selectedId, setSelectedId] = useState<number | null>(null);
  const selectedDoc: GeneratedDocument | undefined =
    (docList.data ?? []).find((d) => d.id === selectedId);

  /* ── Template list ─────────────────────────────────────────── */
  const templates = useAsync(() => docs.templates(), []);

  /* ── T&C clause library ────────────────────────────────────── */
  const tncClauses = useAsync(() => docs.tncClauses(), []);

  /* ── Generate form state ───────────────────────────────────── */
  const [genTemplate, setGenTemplate] = useState<string>("");
  const [genBusy, setGenBusy] = useState(false);

  const handleGenerate = async () => {
    if (!ref || !genTemplate) { notify("Select a deal and a template first.", true); return; }
    setGenBusy(true);
    try {
      const newDoc = await docs.generate(ref, { templateKey: genTemplate, variables: {} }, actor) as GeneratedDocument;
      notify(`Document "${newDoc.title}" generated.`);
      docList.reload();
      setSelectedId(newDoc.id);
    } catch (e: any) { notify(e.message, true); }
    finally { setGenBusy(false); }
  };

  /* ── Add-clause form state ─────────────────────────────────── */
  const [addClauseRef, setAddClauseRef] = useState<string>("");
  const [addTncKey, setAddTncKey] = useState<string>("");
  const [addTitle, setAddTitle] = useState<string>("");
  const [addText, setAddText] = useState<string>("");
  const [addPos, setAddPos] = useState<string>("");
  const [addBusy, setAddBusy] = useState(false);

  // The clause library is the primary selector — picking a library clause keys the
  // new clause by its recordKey; the typed reference is only the custom-clause fallback.
  const effectiveClauseRef = (addTncKey || addClauseRef).trim();

  const handleAddClause = async () => {
    if (!selectedDoc || !effectiveClauseRef) { notify("Pick a library clause or enter a clause reference.", true); return; }
    setAddBusy(true);
    try {
      await docs.addClause(
        selectedDoc.id,
        {
          clauseRef: effectiveClauseRef,
          tncRecordKey: addTncKey || undefined,
          customTitle: addTitle || undefined,
          customText: addText || undefined,
          position: addPos !== "" ? Number(addPos) : undefined,
        },
        actor,
      );
      notify("Clause added.");
      setAddClauseRef(""); setAddTncKey(""); setAddTitle(""); setAddText(""); setAddPos("");
      docList.reload();
    } catch (e: any) { notify(e.message, true); }
    finally { setAddBusy(false); }
  };

  const isDraft = selectedDoc?.status === "DRAFT";
  // Confirm-locked: a completed two-human sign-off stands behind the document.
  const isLocked = selectedDoc?.status === "CONFIRMED" || selectedDoc?.status === "ISSUED";

  /* ── Clause edit ───────────────────────────────────────────── */
  const handleEditClause = async (clauseRef: string, currentText: string) => {
    if (!selectedDoc) return;
    const newText = window.prompt("Edit clause text:", currentText);
    if (newText === null || newText === currentText) return;
    try {
      await docs.editClause(selectedDoc.id, clauseRef, { text: newText }, actor);
      notify("Clause updated.");
      docList.reload();
    } catch (e: any) { notify(e.message, true); }
  };

  /* ── Clause remove ─────────────────────────────────────────── */
  const handleRemoveClause = async (clauseRef: string) => {
    if (!selectedDoc) return;
    if (!window.confirm(`Remove clause "${clauseRef}"?`)) return;
    try {
      await docs.removeClause(selectedDoc.id, clauseRef, actor);
      notify("Clause removed.");
      docList.reload();
    } catch (e: any) { notify(e.message, true); }
  };

  /* ── Confirm ───────────────────────────────────────────────── */
  const handleConfirm = async () => {
    if (!selectedDoc) return;
    const comment = window.prompt("Confirm document — enter a comment (required):");
    if (!comment) return;
    try {
      await docs.confirm(selectedDoc.id, { comment }, actor);
      notify("Document confirmed.");
      docList.reload();
    } catch (e: any) { notify(e.message, true); }
  };

  /* ── Download PDF (print pipeline) ─────────────────────────── */
  // Opens the backend print-optimised standalone HTML in a new window and lets the
  // browser save it as a PDF. The rendering is a faithful copy of the authoritative
  // document body — no clause or figure is recomputed.
  const handleDownloadPdf = () => {
    if (!selectedDoc) return;
    printing.print(printing.documentHtml(selectedDoc.id, actor), notify);
  };
  // Word (.rtf) / Excel (SpreadsheetML) office output — the same authoritative body, no figure
  // recomputed. Served as an attachment; the source document stays byte-identical.
  const handleDownloadRtf = () => {
    if (!selectedDoc) return;
    printing.downloadDocument(selectedDoc.id, "rtf", actor, notify);
  };
  const handleDownloadExcel = () => {
    if (!selectedDoc) return;
    printing.downloadDocument(selectedDoc.id, "xlsx", actor, notify);
  };

  /* ── Withdraw ──────────────────────────────────────────────── */
  // Withdrawing a CONFIRMED / ISSUED document unwinds a completed two-human sign-off, so the
  // server requires a recorded reason and a THIRD named human (neither the generator nor the
  // confirmer). A DRAFT has no sign-off to unwind and needs neither.
  const handleWithdraw = async () => {
    if (!selectedDoc) return;
    let reason: string | null = null;
    if (isLocked) {
      reason = window.prompt(
        `This document was confirmed by ${selectedDoc.confirmedBy ?? "another human"}. ` +
        "Withdrawing unwinds that sign-off and must be recorded — why is it being withdrawn? " +
        "(at least 10 characters; the generator and the confirmer may not withdraw it)");
      if (reason === null) return;
    } else if (!window.confirm("Withdraw this draft? This cannot be undone.")) {
      return;
    }
    try {
      await docs.withdraw(selectedDoc.id, reason === null ? undefined : { reason }, actor);
      notify("Document withdrawn.");
      setSelectedId(null);
      docList.reload();
    } catch (e: any) { notify(e.message, true); }
  };

  return (
    <div className="grid">

      {/* ── Deal selector ── */}
      <Card title="Document Generation" sub="Select a deal to manage its generated documents."
        right={<GovFlow lane="deterministic" ai="TEMPLATE RENDERS" human="HUMAN CONFIRMS"
          note="generation calls no model; confirmation locks the document" />}>
        <Field label="Deal reference">
          <Select value={ref} onChange={(v) => { setRef(v); setSelectedId(null); }} placeholder="— pick a deal —"
            options={(apps.data ?? []).map((a: any) => ({ code: String(a.reference), label: `${a.reference} · ${a.counterpartyName} · ${a.status}` }))} />
        </Field>
      </Card>

      {!ref && (
        <Card>
          <EmptyState
            glyph="◰"
            title="Select a deal to draft documents"
            sub="Pick an application above. Generation drafts from the template + clause library; nothing reaches the deal record until a named human confirms the draft."
          />
        </Card>
      )}

      {ref && (
        <>
          {/* ── Generate panel ── */}
          <Card title="Generate document" sub="Pick a template and generate a new DRAFT.">
            <div className="grid cols-2">
              <Field label="Template">
                <Select value={genTemplate} onChange={setGenTemplate} placeholder="— select template —"
                  options={(templates.data ?? []).map((t: any) => ({ code: String(t.recordKey), label: `${t.recordKey} (${t.format}) — ${(t.clauses ?? []).length} clauses` }))} />
              </Field>
              <div style={{ display: "flex", alignItems: "flex-end" }}>
                <Button onClick={handleGenerate} busy={genBusy} disabled={!genTemplate || !ref}>
                  Generate
                </Button>
              </div>
            </div>
          </Card>

          {/* ── Documents table ── */}
          <Card
            title="Documents"
            sub={`${(docList.data ?? []).length} document(s) for ${ref}`}
          >
            {docList.loading && <div className="loading">Loading…</div>}
            {!docList.loading && (docList.data ?? []).length === 0 && (
              <EmptyState
                glyph="◰"
                title="No documents on this deal yet"
                sub="Generate one above to begin. Drafts are rendered from the template and clause library; a named human must confirm before the document is locked to the deal."
              />
            )}
            {(docList.data ?? []).length > 0 && (
              <table>
                <thead>
                  <tr>
                    <th>Title</th>
                    <th>Template</th>
                    <th>Status</th>
                    <th>Confirmed by</th>
                  </tr>
                </thead>
                <tbody>
                  {(docList.data ?? []).map((d) => (
                    <tr
                      key={d.id}
                      className="rowlink"
                      onClick={() => setSelectedId(d.id === selectedId ? null : d.id)}
                      style={d.id === selectedId ? { background: "var(--surface-raised, #f5f5f5)" } : undefined}
                    >
                      <td>{d.title}</td>
                      <td><Badge kind="info">{d.templateKey}</Badge></td>
                      <td><Badge kind={statusBadgeKind(d.status)}>{d.status}</Badge></td>
                      <td className="muted">{d.confirmedBy ?? "—"}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </Card>

          {/* ── Document workspace ── */}
          {selectedDoc && (
            <>
              {/* Header card */}
              <Card
                title={selectedDoc.title}
                sub={`Generated by ${selectedDoc.generatedBy}`
                  + (selectedDoc.confirmedBy ? ` · Confirmed by ${selectedDoc.confirmedBy}` : "")
                  // The unwind is named wherever the document is read, not only in the audit trail.
                  + (selectedDoc.withdrawnBy
                    ? ` · Withdrawn by ${selectedDoc.withdrawnBy}`
                      + (selectedDoc.withdrawReason ? ` (${selectedDoc.withdrawReason})` : "")
                    : "")}
                right={
                  <div className="btnrow">
                    <Badge kind="info">{selectedDoc.templateKey}</Badge>
                    <Badge kind={statusBadgeKind(selectedDoc.status)}>{selectedDoc.status}</Badge>
                    {/* Generation renders a template and calls no model on any path (DocGenService's own
                        docblock says so); only the separate clause POLISH below is two-branch. The
                        purple AI chip sat on every DRAFT regardless. */}
                    {isDraft && <Badge kind="det">DETERMINISTIC · advisory</Badge>}
                  </div>
                }
              >
                <div className="btnrow print-actions" style={{ marginTop: 8 }}>
                  <Button kind="ghost" onClick={handleDownloadPdf}>Download PDF</Button>
                  <Button kind="ghost" onClick={handleDownloadRtf}>Word (.rtf)</Button>
                  <Button kind="ghost" onClick={handleDownloadExcel}>Excel</Button>
                  {isDraft && <Button onClick={handleConfirm}>Confirm</Button>}
                  {/* A document confirmed in error must have a route out — so the action stays
                      available past the lock, where the server requires a third named human and a
                      recorded reason. Hiding it would leave no route at all. */}
                  {(isDraft || isLocked) && (
                    <Button kind="danger" onClick={handleWithdraw}>
                      {isLocked ? "Withdraw (unwinds sign-off)" : "Withdraw"}
                    </Button>
                  )}
                </div>
              </Card>

              {/* Two-column workspace */}
              <div className="grid cols-2">

                {/* Left — clauses */}
                <div className="grid">
                  <Card title="Clauses" sub="Ordered list of document clauses.">
                    {selectedDoc.clauseOrder.length === 0 && (
                      <div className="muted">No clauses in this document.</div>
                    )}
                    {selectedDoc.clauseOrder.length > 0 && (
                      <table>
                        <thead>
                          <tr>
                            <th className="num">#</th>
                            <th>Title</th>
                            <th>Source</th>
                            {isDraft && <th>Actions</th>}
                          </tr>
                        </thead>
                        <tbody>
                          {selectedDoc.clauseOrder.map((cRef, idx) => {
                            const cl = selectedDoc.clauses[cRef];
                            if (!cl) return null;
                            return (
                              <tr key={cRef}>
                                <td className="num">{idx + 1}</td>
                                <td>
                                  {cl.title}
                                  {cl.editedBy && (
                                    <small className="prov"> · edited by {cl.editedBy}</small>
                                  )}
                                </td>
                                <td>
                                  <small className="prov">{cl.source}{cl.addedBy ? ` · added by ${cl.addedBy}` : ""}</small>
                                  {typeof cl.source === "string" && cl.source.includes("llm-polished")
                                    ? <AiBadge label="AI-POLISHED" />
                                    : null}
                                </td>
                                {isDraft && (
                                  <td>
                                    <div className="btnrow">
                                      <Button
                                        kind="subtle"
                                        onClick={() => handleEditClause(cRef, cl.text)}
                                      >
                                        Edit
                                      </Button>
                                      <Button
                                        kind="danger"
                                        onClick={() => handleRemoveClause(cRef)}
                                      >
                                        Remove
                                      </Button>
                                    </div>
                                  </td>
                                )}
                              </tr>
                            );
                          })}
                        </tbody>
                      </table>
                    )}
                  </Card>

                  {/* Add clause form — DRAFT only */}
                  {isDraft && (
                    <Card title="Add clause" sub="Pick a standard T&C clause from the library, or write a custom one.">
                      {(tncClauses.data ?? []).length > 0 && (
                        <Field label="T&C clause (library)" hint="Picking a library clause keys it automatically — no reference needed.">
                          <Select value={addTncKey} onChange={setAddTncKey} placeholder="— custom clause —" autoSingle={false}
                            options={(tncClauses.data ?? []).map((c: any) => ({ code: String(c.recordKey), label: `${c.recordKey}${c.appliesTo ? ` (${c.appliesTo})` : ""}` }))} />
                        </Field>
                      )}
                      {!addTncKey && (
                        <Field label="Clause reference" required>
                          <input
                            type="text"
                            value={addClauseRef}
                            onChange={(e) => setAddClauseRef(e.target.value)}
                            placeholder="e.g. EVENTS_OF_DEFAULT"
                          />
                        </Field>
                      )}
                      <Field label="Custom title (optional)">
                        <input
                          type="text"
                          value={addTitle}
                          onChange={(e) => setAddTitle(e.target.value)}
                          placeholder="Override clause title"
                        />
                      </Field>
                      <Field label="Custom text (optional)" hint="Rich text — stored as markdown; no HTML is ever rendered.">
                        <RichText
                          value={addText}
                          onChange={setAddText}
                          rows={4}
                          ariaLabel="Custom clause body text"
                          placeholder="Override clause body text"
                        />
                      </Field>
                      <Field label="Position (optional, 1-based)">
                        <input
                          type="number"
                          value={addPos}
                          onChange={(e) => setAddPos(e.target.value)}
                          placeholder="Leave blank to append"
                          min={1}
                        />
                      </Field>
                      <Button onClick={handleAddClause} busy={addBusy} disabled={!effectiveClauseRef}>
                        Add clause
                      </Button>
                    </Card>
                  )}
                </div>

                {/* Right — HTML preview */}
                <Card title="Document preview">
                  {selectedDoc.html ? (
                    <div
                      className="helix-doc-preview"
                      dangerouslySetInnerHTML={{ __html: selectedDoc.html }}
                    />
                  ) : (
                    <div className="muted">No preview available.</div>
                  )}
                </Card>

              </div>
            </>
          )}
        </>
      )}
    </div>
  );
}
