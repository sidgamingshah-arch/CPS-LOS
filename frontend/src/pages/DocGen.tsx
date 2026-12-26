/**
 * Document Generation — template-driven documents with clause surgery and a human confirm-lock.
 *
 * Generates formal credit documents (sanction letters, term sheets, facility agreements) from
 * versioned DOC_TEMPLATE_MASTER templates held in decision-service. Each document starts as a
 * DRAFT whose clauses are rendered deterministically from the template; the credit officer can add
 * T&C clauses from the library, remove or edit clauses, and preview the rendered document. Nothing
 * becomes binding until a named human — not the generator — confirms it, which locks it.
 *
 * ATTRIBUTION: generation calls NO model, ever, under ANY configuration — DocGenService.generate
 * renders every clause body from the template payload with deterministic variable substitution.
 * The service's only model call is llmPolishClause, reached solely from addClause for a CUSTOM
 * clause, and only when a provider is configured and answers; the per-clause `source` field then
 * carries "· llm-polished" exactly on the clauses a model touched. So the AI claim belongs on an
 * individual clause, never on the document.
 */

import { useEffect, useState } from "react";
import { docs, fmt, printing } from "../api";
import { availableLanguages } from "../i18n";
import { useApp } from "../app-context";
import { sameActor, sodReason } from "../authz";
import {
  AsyncState, Badge, Button, Card, DataTable, DeterministicBadge, DocumentFrame, EmptyState, Field, GateButton, GovFlow,
  HumanBadge, NavLink, Notice, PageHeader, Panel, ProvenanceBadge, RefusalNotice, RequireDeal, RichText, Select,
  StatusChip, useAction, useAsync, useFocus, type AsyncResult,
} from "../ui";

/** Shape of a generated document as returned by docs.list / docs.generate */
type GeneratedDocument = {
  id: number;
  applicationReference: string;
  templateKey: string;
  format: string;
  title: string;
  html: string;
  clauseOrder: string[];
  clauses: Record<string, {
    title: string; text: string; source: string; addedBy?: string; editedBy?: string;
    /** A bilingual document only: the clause in each second language (template text, never a model's). */
    texts?: Record<string, { title?: string; body?: string; source?: string; stale?: boolean; editedBy?: string; trustedHtml?: boolean }>;
  }>;
  /** Theme O: the document's languages, English first — present only on a bilingual document. */
  languages?: string[];
  /** Theme O: why a document that could have been bilingual is in English only. */
  languageNote?: string;
  variables: Record<string, unknown>;
  status: "DRAFT" | "CONFIRMED" | "ISSUED" | "WITHDRAWN";
  advisory: string;
  generatedBy: string;
  generatedAt?: string;
  createdAt?: string;
  confirmedBy?: string;
  confirmedAt?: string;
  // Set only once the document has actually been withdrawn — absent, never empty, on every other
  // document, so a missing withdrawal is never rendered as a withdrawal by nobody.
  withdrawnBy?: string;
  withdrawnAt?: string;
  withdrawReason?: string;
};

const MIN_WITHDRAW_REASON = 10;

/** A pre-populated schedule renders once, in English, on a bilingual document too (DocGenService.isSchedule). */
const isSchedule = (source?: string) => String(source ?? "").startsWith("prepopulated:");

/** The second language of a bilingual document, else null. */
function secondLanguage(doc: GeneratedDocument): string | null {
  return doc.languages && doc.languages.length > 1 ? doc.languages[1] : null;
}

const isRecord = (v: unknown): v is Record<string, unknown> => typeof v === "object" && v !== null && !Array.isArray(v);

/**
 * The direction of a bilingual document's second column, as pinned on the document at generation
 * (variables.documentTexts[lang].direction). Absent or anything but "ltr" reads "rtl" — the server's rule
 * (DocGenService.documentDirection), so a document generated before U3 keeps its right-to-left column.
 */
function secondDirection(doc: GeneratedDocument, lang: string): "ltr" | "rtl" {
  const all = doc.variables?.documentTexts;
  const mine = isRecord(all) ? all[lang] : undefined;
  return isRecord(mine) && mine.direction === "ltr" ? "ltr" : "rtl";
}

/** The clauses whose second-language text is missing or marked to review — the server's own confirm rule. */
function incompleteClauses(doc: GeneratedDocument): string[] {
  const lang = secondLanguage(doc);
  if (!lang) return [];
  return doc.clauseOrder.filter((r) => {
    const cl = doc.clauses[r];
    if (!cl || isSchedule(cl.source)) return false;
    const t = cl.texts?.[lang];
    return !t || !!t.stale;
  });
}

/** A language's governed label (LANGUAGE master), else its code. */
function languageLabel(code: string): string {
  return availableLanguages().find((l) => l.code === code)?.label ?? code;
}

/**
 * The plain text of a stored clause text for the editor. A person's own text (`trustedHtml` false) is returned exactly
 * as stored — it is never parsed, so markup-like text ("margin < 2%") survives and nothing in it can run. Only the
 * template's own rendered HTML (`trustedHtml` true, system-authored, values escaped server-side) is reduced to its text,
 * and that parse happens in an INERT document (DOMParser): no image loads and no handler runs.
 */
function plainBody(t?: { body?: string; trustedHtml?: boolean }): string {
  const body = t?.body;
  if (!body) return "";
  if (t?.trustedHtml !== true) return body;
  const doc = new DOMParser().parseFromString(body.replace(/<br\s*\/?>/gi, "\n"), "text/html");
  return (doc.body.textContent ?? "").trim();
}

/** The lane of one clause, read from its own `source` (contract §3.2: AI only when llm-polished). */
function ClauseSource({ source, addedBy }: { source?: string; addedBy?: string }) {
  const s = String(source ?? "template");
  return (
    <div className="row gap-6">
      {s.includes("llm-polished")
        // ui-contract: allow ai-badge-needs-reason — keyed on the clause's own server-set source ("llm-polished" only when a model polished it)
        ? <ProvenanceBadge modelDrafted aiLabel="AI · POLISHED CLAUSE" />
        : s.startsWith("TNC_MASTER")
          ? <DeterministicBadge label="T&C LIBRARY" />
          : s.startsWith("custom")
            ? <Badge kind="info">CUSTOM TEXT</Badge>
            : <DeterministicBadge label="TEMPLATE" />}
      {s.includes("edited") && <Badge kind="info">EDITED</Badge>}
      <span className="small muted">{s}{addedBy ? ` · added by ${addedBy}` : ""}</span>
    </div>
  );
}

export default function DocGen() {
  const ctx = useApp();
  const [selectedId, setSelectedId] = useState<number | null>(null);
  const [focusMissing, setFocusMissing] = useState<string | null>(null);
  // Focus doc:<id> (e.g. the Committee's sanction letter): a document of another deal moves the
  // deal first, then is selected (critic 12).
  useFocus("doc", (id) => {
    setFocusMissing(null);
    docs.get(Number(id)).then((d: any) => {
      if (d?.applicationReference && d.applicationReference !== ctx.ref) ctx.setDeal(d.applicationReference);
      setSelectedId(d.id);
    }).catch(() => setFocusMissing(id));
  });
  return (
    <div className="grid">
      <PageHeader lanes={["ai", "human", "det"]} context="deal" />
      {focusMissing && <Notice kind="warn">Record {focusMissing} not found.</Notice>}
      <RequireDeal>
        {(ref) => <DocGenBody key={ref} dealRef={ref} selectedId={selectedId} setSelectedId={setSelectedId} />}
      </RequireDeal>
    </div>
  );
}

function DocGenBody({ dealRef, selectedId, setSelectedId }: {
  dealRef: string; selectedId: number | null; setSelectedId: (id: number | null) => void;
}) {
  const ctx = useApp();
  const { run, busy, refusal, refusalKind } = useAction();
  const docList = useAsync<GeneratedDocument[]>(() => docs.list(dealRef) as Promise<GeneratedDocument[]>, [dealRef]);
  const templates = useAsync(() => docs.templates(), []);
  const [genTemplate, setGenTemplate] = useState("");
  const list = docList.data ?? [];
  const selectedDoc = list.find((d) => d.id === selectedId);

  const generate = () => run(
    () => docs.generate(dealRef, { templateKey: genTemplate, variables: {} }, ctx.actor) as Promise<GeneratedDocument>,
    { success: (d) => `Draft “${d.title}” generated`, reload: docList.reload, onDone: (d) => setSelectedId(d.id) },
  );

  return (
    <>
      <Card title="Generate a document" sub="Renders a DRAFT from the template; no model is called.">
        <div className="form-grid">
          <Field label="Template">
            <Select value={genTemplate} onChange={setGenTemplate} placeholder="Select a template…"
              options={(templates.data ?? []).map((t: any) => ({ code: String(t.recordKey), label: `${t.recordKey} (${t.format}) — ${(t.clauses ?? []).length} clauses` }))} />
          </Field>
        </div>
        <Button onClick={generate} busy={busy} disabled={!genTemplate}>Generate draft</Button>
        {templates.error && <Notice kind="err" title="Couldn't load templates">{templates.error}</Notice>}
        <div className="mt-8">
          <GovFlow lane="det" ai="TEMPLATE RENDERS" human="HUMAN CONFIRMS" note="generation calls no model; a different person confirms and the document locks" />
        </div>
      </Card>

      <Card title="Documents on this deal">
        <AsyncState q={docList} what="documents" isEmpty={(d) => (d ?? []).length === 0}
          empty={{ title: "No documents on this deal yet", sub: "Generate a draft above. A named human other than the generator confirms it before it locks." }}>
          {(rows) => (
            <DataTable<GeneratedDocument> id="docgen-docs" minimal={rows.length <= 12} rows={rows} rowKey={(d) => String(d.id)}
              initialSort={{ key: "id", dir: "desc" }}
              rowClassName={(d) => (d.id === selectedId ? "is-selected" : undefined)}
              onRowClick={(d) => setSelectedId(d.id === selectedId ? null : d.id)}
              columns={[
                { key: "title", header: "Title" },
                { key: "templateKey", header: "Template", render: (d) => <span className="ref">{d.templateKey}</span> },
                { key: "status", header: "Status", render: (d) => <StatusChip status={d.status} /> },
                { key: "generatedBy", header: "Generated by" },
                { key: "confirmedBy", header: "Confirmed by", render: (d) => (d.confirmedBy ? <span className="row gap-6"><HumanBadge label="HUMAN CONFIRMS" />{d.confirmedBy}</span> : "—") },
              ]} />
          )}
        </AsyncState>
      </Card>

      {selectedDoc && (
        <DocumentWorkspace key={selectedDoc.id} doc={selectedDoc} reload={docList.reload} onWithdrawn={() => setSelectedId(null)} />
      )}
      {refusal && <RefusalNotice message={refusal} kind={refusalKind ?? undefined} />}
    </>
  );
}

function DocumentWorkspace({ doc, reload, onWithdrawn }: { doc: GeneratedDocument; reload: () => void; onWithdrawn: () => void }) {
  const ctx = useApp();
  const { run, busy, refusal, refusalKind } = useAction();
  const tncClauses = useAsync(() => docs.tncClauses(), []);
  const isDraft = doc.status === "DRAFT";
  // Confirm-locked: a completed two-human sign-off stands behind the document.
  const isLocked = doc.status === "CONFIRMED" || doc.status === "ISSUED";
  const [editing, setEditing] = useState<{ ref: string; text: string } | null>(null);
  const second = secondLanguage(doc);
  const secondDir = second ? secondDirection(doc, second) : "rtl";
  const incomplete = incompleteClauses(doc);
  const [editingSecond, setEditingSecond] = useState<{ ref: string; title: string; text: string } | null>(null);
  useEffect(() => { if (!isDraft) setEditingSecond(null); }, [isDraft]);
  useEffect(() => { if (!isDraft) setEditing(null); }, [isDraft]);

  const confirmSod = sodReason(ctx.actor, { maker: doc.generatedBy, makerRole: "generator", rule: "GENERATOR ≠ CONFIRMER" });
  // The bilingual confirm rule, read from the document's own texts: named before the click (the server refuses the
  // same with BILINGUAL_TEXT_INCOMPLETE).
  const incompleteReason = second && incomplete.length > 0
    ? `The ${languageLabel(second)} text of ${incomplete.map((r) => doc.clauses[r]?.title ?? r).join(", ")} is missing or marked to review — edit it, then confirm`
    : null;
  const bilingualOnlyPdf = second ? "Bilingual documents print to PDF only" : null;
  const withdrawSod = isLocked
    ? (sameActor(ctx.actor, doc.confirmedBy)
      ? `You (${ctx.actor}) confirmed this document — a third person must withdraw it (SoD)`
      : sameActor(ctx.actor, doc.generatedBy)
        ? `You (${ctx.actor}) generated this document — a third person must withdraw it (SoD)`
        : null)
    : null;

  const confirm = () => run((input) => docs.confirm(doc.id, { comment: String(input?.comment ?? "").trim() || undefined }, ctx.actor), {
    confirm: {
      title: `Confirm “${doc.title}”?`, confirmLabel: "Confirm and lock",
      body: "Confirming locks the document: no clause can change afterwards, and only a third person can withdraw it.",
      fields: [{ name: "comment", label: "Comment (optional)", kind: "textarea" }],
    },
    success: "Document confirmed — it is now locked", reload,
  });
  const withdraw = () => run((input) => docs.withdraw(doc.id, isLocked ? { reason: String(input?.reason ?? "").trim() } : undefined, ctx.actor), {
    confirm: isLocked
      ? {
        title: "Withdraw a confirmed document", tone: "danger", confirmLabel: "Withdraw (unwinds sign-off)",
        body: `This document was confirmed by ${doc.confirmedBy ?? "another person"}. Withdrawing unwinds that sign-off and is recorded.`,
        fields: [{ name: "reason", label: "Reason", kind: "textarea", required: true, min: MIN_WITHDRAW_REASON, hint: `At least ${MIN_WITHDRAW_REASON} characters.` }],
      }
      : { title: "Withdraw this draft?", tone: "danger", confirmLabel: "Withdraw draft", body: "A withdrawn draft cannot be edited or confirmed." },
    success: "Document withdrawn", reload, onDone: () => onWithdrawn(),
  });
  const removeClause = (cRef: string, title: string) => run(() => docs.removeClause(doc.id, cRef, ctx.actor), {
    confirm: { title: `Remove clause “${title}”?`, tone: "danger", confirmLabel: "Remove clause", body: "The clause leaves this draft; the template is unchanged." },
    success: "Clause removed", reload,
  });
  const saveEdit = () => {
    if (!editing) return;
    run(() => docs.editClause(doc.id, editing.ref, { text: editing.text }, ctx.actor), {
      success: "Clause updated", reload, onDone: () => setEditing(null),
    });
  };

  const saveSecond = () => {
    if (!editingSecond || !second) return;
    run(() => docs.editClause(doc.id, editingSecond.ref, { text: editingSecond.text, title: editingSecond.title, language: second }, ctx.actor), {
      success: `${languageLabel(second)} text updated`, reload, onDone: () => setEditingSecond(null),
    });
  };

  const sub = `Generated by ${doc.generatedBy}`
    + (doc.confirmedBy ? ` · confirmed by ${doc.confirmedBy}${doc.confirmedAt ? ` on ${fmt.dateTime(doc.confirmedAt)}` : ""}` : "")
    + (doc.withdrawnBy ? ` · withdrawn by ${doc.withdrawnBy}${doc.withdrawReason ? ` (${doc.withdrawReason})` : ""}` : "");

  return (
    <>
      <Card title={doc.title} sub={sub}
        right={
          <div className="row gap-6">
            <DeterministicBadge label="TEMPLATE · DETERMINISTIC" />
            <StatusChip status={doc.status} />
            {isLocked && <HumanBadge label="HUMAN CONFIRMS" />}
          </div>
        }>
        {second && (
          <div className="small mt-4" data-doc-languages={doc.languages!.join(" ")}>
            <span className="muted">Languages: </span>{doc.languages!.map(languageLabel).join(" · ")}
          </div>
        )}
        {doc.languageNote && <Notice kind="warn" title="English only">{doc.languageNote}</Notice>}
        {isLocked && (
          <Notice kind="ok" title="Confirm-locked">
            {doc.confirmedBy} confirmed this document; its clauses can no longer change. Next:{" "}
            <NavLink to="execution">Document Execution →</NavLink>
          </Notice>
        )}
        <div className="btnrow print-actions mt-8">
          <Button kind="ghost" size="sm" onClick={() => printing.print(printing.documentHtml(doc.id, ctx.actor), ctx.notify)}>Download PDF</Button>
          {bilingualOnlyPdf ? (
            <>
              <GateButton kind="ghost" size="sm" allowed={false} reason={bilingualOnlyPdf} reasonInNotice>Word (.rtf)</GateButton>
              <GateButton kind="ghost" size="sm" allowed={false} reason={bilingualOnlyPdf}>Excel</GateButton>
            </>
          ) : (
            <>
              <Button kind="ghost" size="sm" onClick={() => printing.downloadDocument(doc.id, "rtf", ctx.actor, ctx.notify)}>Word (.rtf)</Button>
              <Button kind="ghost" size="sm" onClick={() => printing.downloadDocument(doc.id, "xlsx", ctx.actor, ctx.notify)}>Excel</Button>
            </>
          )}
        </div>
        <div className="btnrow mt-8">
          {isDraft && (
            <GateButton allowed={!confirmSod && !incompleteReason} reason={confirmSod ?? incompleteReason} busy={busy} onClick={confirm}>Confirm…</GateButton>
          )}
          {/* A document confirmed in error must have a route out — so the action stays available past
              the lock, where the server requires a third named human and a recorded reason. */}
          {(isDraft || isLocked) && (
            <GateButton kind="danger" allowed={!withdrawSod} reason={withdrawSod} busy={busy} onClick={withdraw}>
              {isLocked ? "Withdraw (unwinds sign-off)…" : "Withdraw…"}
            </GateButton>
          )}
        </div>
        <div className="row mt-8 small">
          <span className="muted">Related:</span>
          <NavLink to="execution">Document Execution</NavLink>
          <NavLink to="docversions">Document Versions</NavLink>
          <NavLink to="doccompare">Document Compare</NavLink>
        </div>
        {refusal && <RefusalNotice message={refusal} kind={refusalKind ?? undefined} />}
      </Card>

      <div className="grid cols-2">
        <div className="stack">
          <Card title="Clauses" sub={isDraft ? "Edit or remove clauses while the document is a DRAFT." : "The document is no longer a draft — clauses are read-only."}>
            <DataTable<string> id="docgen-clauses" minimal rows={doc.clauseOrder.filter((r) => !!doc.clauses[r])}
              rowKey={(r) => r} empty="No clauses in this document."
              rowClassName={(r) => (editing?.ref === r ? "is-selected" : undefined)}
              columns={[
                { key: "n", header: "#", align: "right", sortable: false, render: (r) => doc.clauseOrder.indexOf(r) + 1 },
                {
                  key: "title", header: "Clause", value: (r) => doc.clauses[r].title, render: (r) => {
                    const cl = doc.clauses[r];
                    return (
                      <div>
                        <div>{cl.title}{cl.editedBy && <span className="small muted"> · edited by {cl.editedBy}</span>}</div>
                        <ClauseSource source={cl.source} addedBy={cl.addedBy} />
                        {second && !isSchedule(cl.source) && (
                          <div className="mt-4" lang={second} dir={secondDir}>
                            {cl.texts?.[second]?.title && <div className="small">{cl.texts[second].title}</div>}
                          </div>
                        )}
                        {second && !isSchedule(cl.source) && incomplete.includes(r) && (
                          <StatusChip status="TEXT_TO_REVIEW" tone="warn" label={`${languageLabel(second)} text to review`} />
                        )}
                      </div>
                    );
                  },
                },
                ...(isDraft ? [{
                  key: "actions", header: "Actions", sortable: false, filterable: false, csv: false, render: (r: string) => (
                    <div className="btnrow">
                      <Button kind="subtle" size="sm" onClick={() => { setEditingSecond(null); setEditing({ ref: r, text: doc.clauses[r].text }); }}>Edit</Button>
                      {second && !isSchedule(doc.clauses[r].source) && (
                        <Button kind="subtle" size="sm" onClick={() => {
                          const t = doc.clauses[r].texts?.[second];
                          setEditing(null);
                          setEditingSecond({ ref: r, title: t?.title ?? "", text: plainBody(t) });
                        }}>Edit {languageLabel(second)}</Button>
                      )}
                      <Button kind="danger" size="sm" busy={busy} onClick={() => removeClause(r, doc.clauses[r].title)}>Remove…</Button>
                    </div>
                  ),
                }] : []),
              ]} />
            {editing && isDraft && (
              <Panel title={`Editing “${doc.clauses[editing.ref]?.title ?? editing.ref}”`} className="mt-8">
                <RichText value={editing.text} onChange={(t) => setEditing({ ...editing, text: t })} rows={6} ariaLabel="Clause text" />
                <div className="btnrow mt-8">
                  <Button size="sm" busy={busy} disabled={editing.text === doc.clauses[editing.ref]?.text} onClick={saveEdit}>Save clause</Button>
                  <Button kind="ghost" size="sm" onClick={() => setEditing(null)}>Cancel</Button>
                </div>
              </Panel>
            )}
            {editingSecond && isDraft && second && (
              <Panel title={`Editing the ${languageLabel(second)} text of “${doc.clauses[editingSecond.ref]?.title ?? editingSecond.ref}”`} className="mt-8">
                <Field label={`${languageLabel(second)} title`} required>
                  <input type="text" lang={second} dir={secondDir} value={editingSecond.title}
                    onChange={(e) => setEditingSecond({ ...editingSecond, title: e.target.value })} />
                </Field>
                <Field label={`${languageLabel(second)} text`} required hint="Template text, never a model's. Figures and names stay left to right.">
                  <textarea lang={second} dir={secondDir} rows={6} value={editingSecond.text} aria-label={`${languageLabel(second)} clause text`}
                    onChange={(e) => setEditingSecond({ ...editingSecond, text: e.target.value })} />
                </Field>
                <div className="btnrow mt-8">
                  <Button size="sm" busy={busy} disabled={!editingSecond.text.trim() || !editingSecond.title.trim()} onClick={saveSecond}>Save {languageLabel(second)} text</Button>
                  <Button kind="ghost" size="sm" onClick={() => setEditingSecond(null)}>Cancel</Button>
                </div>
              </Panel>
            )}
          </Card>
          {isDraft && <AddClause doc={doc} tnc={tncClauses} reload={reload} />}
        </div>

        <Card title="Document preview" right={<DeterministicBadge label="RENDERED FROM TEMPLATE" />}>
          {doc.html
            ? <DocumentFrame html={doc.html} title={`Preview of ${doc.title}`} maxHeight={720} />
            : <EmptyState glyph="◰" title="No preview" sub="The server returned no rendered body for this document." />}
        </Card>
      </div>
    </>
  );
}

function AddClause({ doc, tnc, reload }: { doc: GeneratedDocument; tnc: AsyncResult<any[]>; reload: () => void }) {
  const ctx = useApp();
  const { run, busy } = useAction();
  const [clauseRef, setClauseRef] = useState("");
  const [tncKey, setTncKey] = useState("");
  const [title, setTitle] = useState("");
  const [text, setText] = useState("");
  const [pos, setPos] = useState("");
  // The clause library is the primary selector — picking a library clause keys the new clause by
  // its recordKey; the typed reference is only the custom-clause fallback.
  const effectiveRef = (tncKey || clauseRef).trim();
  const ready = !!effectiveRef && (!!tncKey || !!text.trim());
  const add = () => run(() => docs.addClause(doc.id, {
    clauseRef: effectiveRef, tncRecordKey: tncKey || undefined, customTitle: title.trim() || undefined,
    customText: text.trim() || undefined, position: pos !== "" ? Number(pos) : undefined,
  }, ctx.actor), {
    success: "Clause added", reload,
    onDone: () => { setClauseRef(""); setTncKey(""); setTitle(""); setText(""); setPos(""); },
  });
  return (
    <Card title="Add a clause" sub="A standard clause from the T&C library, or a custom one you write.">
      {tnc.error && <Notice kind="warn" title="T&C library unavailable">{tnc.error} — only a custom clause can be added.</Notice>}
      <div className="form-grid">
        {(tnc.data ?? []).length > 0 && (
          <Field label="T&C clause (library)" hint="A library clause keys itself — no reference needed.">
            <Select value={tncKey} onChange={setTncKey} placeholder="Custom clause" autoSingle={false}
              options={(tnc.data ?? []).map((c: any) => ({ code: String(c.recordKey), label: `${c.recordKey}${c.appliesTo ? ` (${c.appliesTo})` : ""}` }))} />
          </Field>
        )}
        {!tncKey && (
          <Field label="Clause reference" required>
            <input type="text" value={clauseRef} onChange={(e) => setClauseRef(e.target.value)} placeholder="e.g. EVENTS_OF_DEFAULT" />
          </Field>
        )}
        <Field label="Title (optional)">
          <input type="text" value={title} onChange={(e) => setTitle(e.target.value)} placeholder="Override the clause title" />
        </Field>
        <Field label="Position (optional, 1-based)">
          <input type="number" value={pos} onChange={(e) => setPos(e.target.value)} placeholder="Blank appends" min={1} />
        </Field>
      </div>
      {!tncKey && (
        <Field label="Clause text" required hint="Stored as markdown; no HTML is ever rendered. With a model provider configured the wording may be polished — the clause is then marked AI.">
          <RichText value={text} onChange={setText} rows={4} ariaLabel="Custom clause text" placeholder="The clause text" />
        </Field>
      )}
      <Button busy={busy} disabled={!ready} onClick={add}>Add clause</Button>
    </Card>
  );
}
