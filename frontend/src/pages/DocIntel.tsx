/**
 * Document Intelligence — the active deal's documents, their extraction and the language tools.
 *
 * The deal comes from the shell (ctx.ref, carried by the DealContextBar in the header); a document
 * is selected from the table or by the `doc:<documentId>` focus (inbound-mail promoted documents
 * and the Deal Workspace link here). What each output is, and how the screen says it:
 *
 *  1. Classification is a deterministic keyword matcher (its confidence a simulated score):
 *     CLASSIFIED · RULES, never AI.
 *  2. Extraction is the deterministic parser, model-enhanced only when a provider is configured
 *     and answers. The lane follows the run's own `aiStatus` (APPLIED → AI, else deterministic);
 *     a stored extraction read back later carries no flag, so it reads PROVENANCE NOT STATED.
 *     Every extraction is SUGGESTED until a named human confirms or rejects it — Cancel on the
 *     dialog sends nothing. Confirming routes an advisory draft (spread / profile prefill /
 *     facility / collateral) behind its own human gate; the screen links to where it landed.
 *  3. Document checks: verdict, levels and codes are deterministic; only the wording of a message
 *     may be model-drafted (the response's `llmDrafted`).
 *  4. Normalise / translate: advisory text, never saved to a deal; the heading chip follows the
 *     response's own `llmDrafted`.
 * Every write runs through useAction and passes the verified actor.
 */
import { useEffect, useState, type ReactNode } from "react";
import { origination, docIntel, fmt } from "../api";
import { useApp } from "../app-context";
import { useCodes } from "../code-values";
import {
  Badge, Button, Card, CodeSelect, DataTable, DeterministicBadge, Field, GateButton, GovFlow, KeyValue,
  MultiFileInput, NavLink, Notice, PageHeader, Panel, ProvenanceBadge, RefusalNotice, RequireDeal, SafetyFlags, Select, SimChip,
  StatusChip, ValueView, humanizeKey, plainText, useAction, useAiCapability, useAsync, useFocus,
  type AsyncResult, type Col, type MultiFileStatus, type SelectOption,
} from "../ui";
import { DealDocumentsQaCard, TranslationCard } from "./doc-translation";

/** One extracted field. confidence / sourcePage are null when nothing was measured or cited (a
 *  synthetic placeholder, or a line parsed from text that records no page); sourceLine is the 1-based
 *  line of the extracted text the value was read from, when stated. */
type FieldEntry = {
  value: unknown; confidence: number | null; sourcePage: number | null; sourceLine?: number | null; synthetic?: boolean;
  /** Theme C3: the extraction ABSTAINS on this field (missing / conflicting) — no value, the stated reason instead. */
  abstained?: boolean; abstention?: { kind?: string; reason?: string; by?: string } | null;
};
/** Statutory identifiers humanizeKey does not know as acronyms ("cin" would read "Cin"). */
const ID_LABELS: Record<string, string> = {
  cin: "CIN", gstin: "GSTIN", lei: "LEI", tan: "TAN", iec: "IEC", llpin: "LLPIN", uen: "UEN", trn: "TRN", vat: "VAT",
};
const fieldLabel = (k: string) => ID_LABELS[k] ?? ID_LABELS[k.toLowerCase()] ?? humanizeKey(k);
/** The model tag of an extraction that is a placeholder, not a reading of the document (5.3.10). */
const SYNTHETIC_MODEL = "doc-intel-synthetic";
/**
 * The tag every text-less / unparsed extraction carried before 5.3.10: per-deal TEMPLATE values at invented
 * confidences, never read from the document. The server derives synthetic=true for it too; this screen never
 * shows its values or confidences as readings (refute minor 10) — only collapsed, labelled not evidence.
 */
const LEGACY_TEMPLATE_MODEL = "doc-intel-v1";
type DocExtraction = {
  id: number;
  documentId: number;
  applicationReference: string;
  classifiedType: string;
  detectedLanguage: string;
  model: string;
  /** null when no confidence was stated (a synthetic placeholder). */
  overallConfidence: number | null;
  /** Derived from the persisted model by the server; absent on a service that predates it. */
  synthetic?: boolean;
  /** NO_SOURCE_TEXT | TEXT, or null when the source document can no longer be read / not stated. */
  sourceStatus?: string | null;
  status: "SUGGESTED" | "CONFIRMED" | "REJECTED";
  fields: Record<string, FieldEntry>;
  reviewedBy?: string;
  reviewedAt?: string;
  reviewNote?: string;
  routedTarget?: string | null;
  routedRef?: string | null;
  // Per-run signal on the optional model enhancement — present only on the extract RESPONSE
  // (@Transient), never on a stored extraction read back later.
  // WITHHELD: the model's answer carried instruction-like content and was dropped at the boundary (Theme C1);
  // ABSTAINED: the model stated an abstention instead of values (C3).
  aiStatus?: "APPLIED" | "UNAVAILABLE" | "DISABLED" | "WITHHELD" | "ABSTAINED";
  aiNote?: string | null;
  /** The boundary's AI-safety observation of the run that produced this row (persisted; Theme C1–C3). */
  promptSafety?: Record<string, unknown> | null;
};
type NormaliseResponse = {
  target: string;
  original: string;
  rewritten: string;
  notes: string[];
  advisory: boolean;
  /** The run's own observation (DocIntelDtos.NormaliseResponse.llmDrafted) — not a guess from
   *  which provider is configured, and the same flag the TEXT_NORMALISED audit stamp follows. */
  llmDrafted: boolean;
};
type TranslateResponse = {
  sourceLanguage: string;
  targetLanguage: string;
  original: string;
  /** E3: null when nothing was translated (no model, withheld, abstained) — the original only, never a stand-in. */
  translated: string | null;
  /** The DETECTION confidence of the source language (deterministic, from the input only). */
  confidence: number;
  advisory: boolean;
  llmDrafted: boolean;
  /** TRANSLATED | SAME_LANGUAGE | NO_LANGUAGE | NOT_TRANSLATED | WITHHELD | ABSTAINED. */
  status?: string;
  label?: string;
  /** The deterministic confidence of the translation itself; null when there is none. */
  translationConfidence?: number | null;
  glossary?: { source: string; target: string; outcome: string }[];
};
type CheckFinding = { level: "OK" | "INFO" | "WARN" | "ERROR"; code: string; message: string };
type DocCheckResponse = {
  documentId: number;
  classifiedType: string;
  passed: boolean;
  findings: CheckFinding[];
  advisory: boolean;
  /** True only when the advisory redraft reworded a finding MESSAGE on this run. `passed` and
   *  every finding's level/code are deterministic on both branches. */
  llmDrafted: boolean;
};

// ui-contract: allow raw-vocab — no CODE_VALUE domain for the normalise target register (LEGAL | PLAIN)
const REGISTERS: SelectOption[] = [{ code: "PLAIN", label: "Plain" }, { code: "LEGAL", label: "Legal" }];

/** Finding levels on the shared status scale (ERROR → bad, WARN → warn, INFO → info, OK → ok). */
const FINDING_STATUS: Record<CheckFinding["level"], string> = { OK: "OK", INFO: "INFO", WARN: "WARN", ERROR: "FAILED" };

const str = (v: unknown) => String(v ?? "").trim();

/** How a document's text was captured from the real bytes (a capture method, not a status). */
function CaptureChip({ method }: { method?: string }) {
  if (!method) return null;
  if (method === "PDFBOX") return <Badge kind="info">PDFBox · real text</Badge>;
  if (method === "TEXT") return <Badge kind="info">Text · real content</Badge>;
  if (method === "OCR_NONE") return <StatusChip status="WARNING" label="NO EMBEDDED TEXT" />;
  if (method.startsWith("OCR_")) return <Badge kind="info">OCR</Badge>;
  return <Badge kind="info">{method}</Badge>;
}

/** A legacy doc-intel-v1 row: template values and invented confidences, whatever the document held. */
const isLegacyTemplate = (ex: DocExtraction) => ex.model === LEGACY_TEMPLATE_MODEL;
/** A placeholder rather than a reading: the persisted model says so (or the server's derived flag). */
const isSynthetic = (ex: DocExtraction) => ex.model === SYNTHETIC_MODEL || isLegacyTemplate(ex) || ex.synthetic === true;
const SYNTHETIC_REASON = "SYNTHETIC: not read from any document — a spread cannot be populated from it";

/** The honest source state of a synthetic extraction: NO SOURCE TEXT, or text that yielded no field. */
function SyntheticChips({ ex }: { ex: DocExtraction }) {
  if (!isSynthetic(ex)) return null;
  return (
    <span className="row gap-6">
      {isLegacyTemplate(ex)
        // tone override: a legacy template row is a warning about the evidence, not a workflow status
        ? <StatusChip status="LEGACY_TEMPLATE" label="LEGACY TEMPLATE OUTPUT" tone="warn" />
        : ex.sourceStatus === "NO_SOURCE_TEXT"
        // tone override: a document with no source text is a warning about the input, not a workflow status
        ? <StatusChip status="NO_SOURCE_TEXT" label="NO SOURCE TEXT" tone="warn" />
        : ex.sourceStatus === "TEXT"
          // tone override: text was present but no recognisable field was found in it
          ? <StatusChip status="TEXT_UNPARSED" label="TEXT · NO FIELD RECOGNISED" tone="warn" />
          : null}
      <SimChip label="SYNTHETIC: not read from any document"
        title="A placeholder recording the fields this document type is expected to hold — no value was read from the document, and it carries no confidence." />
    </span>
  );
}

/**
 * The run's own AI flag: APPLIED → model-enhanced; UNAVAILABLE / DISABLED → parser only; WITHHELD (the model's
 * answer was dropped at the boundary, Theme C1) and ABSTAINED (the model stated an abstention, C3) → the fields
 * shown are the parser's, so the lane is deterministic and the SafetyFlags chip says why.
 */
const ranModel = (status?: string): boolean | undefined =>
  status === "APPLIED" ? true
    : status === "UNAVAILABLE" || status === "DISABLED" || status === "WITHHELD" || status === "ABSTAINED" ? false
      : undefined;

/** The DocIntelligenceController.checks endpoint audits X-Actor; api.ts does not pass it yet. */
const runChecks = docIntel.checks as (docId: number, actor?: string) => Promise<any>;

/* ------------------------------------------------------------------ page */

type Selection = { id: number; ref?: string; fromFocus: boolean } | null;

export default function DocIntel() {
  const [sel, setSel] = useState<Selection>(null);
  useFocus("doc", (v) => {
    const n = Number(v);
    if (Number.isFinite(n) && n > 0) setSel({ id: n, fromFocus: true });
  });
  return (
    <div className="stack">
      <PageHeader lanes={["ai", "human", "det"]} aiCapability="doc-intel" context="deal" />
      <RequireDeal sub="Choose a deal in the Deal picker above to browse, upload and extract its documents.">
        {(reference, deal) => (
          <DocIntelBody key={reference} reference={reference} deal={deal}
            selected={sel && (sel.fromFocus || sel.ref === reference) ? sel : null}
            onSelect={(id, fromFocus = false) => setSel(id == null ? null : { id, ref: reference, fromFocus })} />
        )}
      </RequireDeal>
      <LanguageToolsCard />
    </div>
  );
}

function DocIntelBody({ reference, deal, selected, onSelect }: {
  reference: string; deal: any; selected: Selection; onSelect: (id: number | null, fromFocus?: boolean) => void;
}) {
  const docs = useAsync<any[]>(() => origination.docs(reference), [reference]);
  const list = docs.data ?? [];
  const doc = selected ? list.find((d) => Number(d.id) === selected.id) : undefined;
  const missing = !!selected && !docs.loading && !docs.error && docs.data != null && !doc;
  // A focused document that IS on this deal becomes an ordinary selection once the list confirms it.
  useEffect(() => {
    if (selected?.fromFocus && doc) onSelect(selected.id, false);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [selected?.id, selected?.fromFocus, !!doc]);
  return (
    <>
      {missing && (
        <Notice kind="warn" title={`Record ${selected!.id} not found`}>
          Document {selected!.id} is not on {reference}. No read locates a document by its id alone, so this screen
          cannot switch to its deal — pick the deal the document belongs to in the Deal picker above.
        </Notice>
      )}
      <DocumentsCard reference={reference} q={docs} selectedId={doc ? Number(doc.id) : null}
        onSelect={(id) => onSelect(id)} />
      {doc && <ExtractionCard key={doc.id} reference={reference} deal={deal} doc={doc} onDocChange={docs.reload} />}
      {doc && <ChecksCard key={`checks-${doc.id}`} doc={doc} />}
      {doc && <TranslationCard key={`translation-${doc.id}`} doc={doc} />}
      <DealDocumentsQaCard reference={reference} />
    </>
  );
}

/* ------------------------------------------------------------------ documents */

function DocumentsCard({ reference, q, selectedId, onSelect }: {
  reference: string; q: AsyncResult<any[]>; selectedId: number | null; onSelect: (id: number) => void;
}) {
  const { actor, notify } = useApp();
  const act = useAction();
  const kinds = useCodesOptions();
  const [files, setFiles] = useState<File[]>([]);
  const [status, setStatus] = useState<Record<string, MultiFileStatus>>({});
  // Empty = classify from content. A declared kind is the human's own declaration (taken as
  // ground truth by the classifier), so it is never pre-filled — not even by a master default.
  const [declared, setDeclared] = useState("");

  const upload = () => act.run(async () => {
    const batch = files;
    setStatus(Object.fromEntries(batch.map((f): [string, MultiFileStatus] => [f.name, "pending"])));
    const res = await Promise.allSettled(batch.map(async (f) => {
      try {
        const d = await origination.uploadDocumentFile(reference, f, declared || undefined, actor);
        setStatus((p) => ({ ...p, [f.name]: "done" }));
        return d;
      } catch (e) {
        setStatus((p) => ({ ...p, [f.name]: "error" }));
        throw e;
      }
    }));
    const failed = res.map((r, i) => (r.status === "rejected" ? batch[i].name : null)).filter(Boolean) as string[];
    if (failed.length === res.length) throw (res[0] as PromiseRejectedResult).reason;
    const last = [...res].reverse().find((r) => r.status === "fulfilled") as PromiseFulfilledResult<any> | undefined;
    return { ok: res.length - failed.length, total: res.length, failed, lastId: last?.value?.id as number | undefined };
  }, {
    success: (r) => `Uploaded ${r.ok} of ${r.total}`,
    onDone: (r) => {
      if (r.failed.length) notify(`${r.failed.length} failed: ${r.failed.join(", ")}`, "err");
      setFiles([]);
      if (r.lastId) onSelect(Number(r.lastId));
    },
    reload: q.reload,
  });
  const quickAdd = () => act.run((v) => origination.uploadDoc(reference, {
    fileName: str(v?.fileName), declaredType: str(v?.declaredType) || undefined,
  }, actor), {
    confirm: {
      title: "Quick add (name only)",
      body: "Creates a document record from a file name alone — no bytes are stored and no text is extracted, so it is classified from the file name.",
      confirmLabel: "Add",
      fields: [
        { name: "fileName", label: "File name", required: true, placeholder: "e.g. FY2024 audited financials.pdf" },
        { name: "declaredType", label: "Declared type (optional — blank classifies from the name)", kind: "select", options: kinds },
      ],
    },
    success: "Document record added", reload: q.reload,
  });

  const cols: Col<any>[] = [
    { key: "fileName", header: "File name", render: (d) => (
      <span className="row gap-6">{d.fileName}{!d.storedDocId && <SimChip label="NAME-ONLY · CLASSIFIED FROM FILENAME" title="No bytes stored; classified from the file name" />}</span>) },
    { key: "declaredType", header: "Declared", render: (d) => <span className="mono">{d.declaredType ?? "—"}</span> },
    { key: "classifiedType", header: "Classified", render: (d) => <span className="mono">{d.classifiedType ?? "—"}</span> },
    { key: "classificationConfidence", header: "Confidence", align: "right", value: (d) => d.classificationConfidence,
      render: (d) => fmt.pct(d.classificationConfidence, 0) },
    { key: "needsReview", header: "Routing", value: (d) => (d.needsReview ? "review" : "auto"), render: (d) => (d.needsReview
      ? <StatusChip status="IN_REVIEW" label="REVIEW QUEUE" /> : <StatusChip status="CLEARED" label="AUTO-ROUTED" />) },
    { key: "extractionMethod", header: "Capture", render: (d) => <CaptureChip method={d.extractionMethod} /> },
  ];
  return (
    <Card title="Documents"
      sub="Upload the real file: the server stores the bytes, extracts the document's text (PDFBox / OCR) and classifies it from content. The classifier is rules-based; low confidence is routed to human review."
      right={<span className="row gap-6"><DeterministicBadge label="CLASSIFIED · RULES" />
        <SimChip label="SIMULATED CONFIDENCE" title="The classifier is a deterministic keyword matcher; its confidence is a simulated score" /></span>}>
      <div className="row">
        <MultiFileInput files={files} status={status} disabled={act.busy} buttonLabel="Choose files"
          ariaLabel="Choose one or more documents to upload"
          hint="Each file is stored, text-extracted and classified. The declared type applies to all files."
          onChange={(f) => { setFiles(f); setStatus({}); }} />
        <CodeSelect domain="DOC_KIND" value={declared} onChange={setDeclared} applyMasterDefault={false} autoSingle={false}
          placeholder="Classify from content" ariaLabel="Declared document type (optional)" />
        <Button busy={act.busy} disabled={files.length === 0} onClick={upload}>Upload &amp; extract text</Button>
        <Button kind="subtle" busy={act.busy} onClick={quickAdd}>Quick add (name only)…</Button>
      </div>
      <div className="mt-8">
        <DataTable id="docintel-documents" columns={cols} rows={q.data ?? []} rowKey={(d) => String(d.id)}
          loading={q.loading} error={q.error} onRowClick={(d) => onSelect(Number(d.id))}
          rowClassName={(d) => (Number(d.id) === selectedId ? "is-selected" : undefined)}
          empty={<span className="muted">No documents on this deal yet — upload one with the controls above.</span>} />
      </div>
      {act.refusal && <RefusalNotice message={act.refusal} />}
    </Card>
  );
}

function useCodesOptions(): SelectOption[] {
  return useCodes("DOC_KIND").map((c) => ({ code: c.code, label: c.label || c.code }));
}

/* ------------------------------------------------------------------ extraction */

function ExtractionCard({ reference, deal, doc, onDocChange }: { reference: string; deal: any; doc: any; onDocChange: () => void }) {
  const { actor, nav } = useApp();
  const act = useAction();
  const aiOn = useAiCapability("doc-intel");
  const extractions = useAsync<DocExtraction[]>(() => docIntel.extractions(Number(doc.id)) as Promise<DocExtraction[]>, [doc.id]);
  // The model flag exists only on the extract RESPONSE of this session's run.
  const [lastRun, setLastRun] = useState<{ id: number; status?: string; note?: string | null } | null>(null);
  const text: string | null = doc.extractedText ?? null;
  const lines = text ? text.split(/\r?\n/).filter((l: string) => l.trim().length > 0) : [];
  const preview = lines.slice(0, 15);
  const isStatement = doc.classifiedType === "FINANCIAL_STATEMENT" || doc.declaredType === "FINANCIAL_STATEMENT";

  const extract = () => act.run(() => docIntel.extract(Number(doc.id), actor) as Promise<DocExtraction>, {
    success: (r) => (r && isSynthetic(r)
      ? "Nothing was read from this document — a SYNTHETIC placeholder was recorded (no values, no confidence)"
      : "Extraction complete — review the suggestion below"),
    onDone: (r) => setLastRun({ id: Number(r?.id), status: r?.aiStatus, note: r?.aiNote }),
    reload: extractions.reload,
  });
  const confirm = (ex: DocExtraction) => act.run((v) => docIntel.confirm(ex.id, { note: str(v?.note) || undefined }, actor), {
    confirm: {
      title: `Confirm extraction #${ex.id}`,
      body: isSynthetic(ex)
        ? "Records your review of a SYNTHETIC placeholder. Nothing was read from the document, so no spread is drafted and nothing is routed from it."
        : ex.classifiedType === "FINANCIAL_STATEMENT"
          ? "Records your name on the extraction and drafts an UNCONFIRMED spread from it. The figures still need the confirm-spread gate before they can feed rating or capital."
          : "Records your name on the extraction. Any draft it routes to waits behind its own human gate.",
      confirmLabel: "Confirm",
      fields: [{ name: "note", label: "Note", kind: "textarea" }],
    },
    success: isSynthetic(ex) ? "Review recorded — a synthetic placeholder drafts nothing"
      : ex.classifiedType === "FINANCIAL_STATEMENT" ? "Extraction confirmed — an unconfirmed spread was drafted" : "Extraction confirmed",
    reload: () => { extractions.reload(); onDocChange(); },
  });
  const reject = (ex: DocExtraction) => act.run((v) => docIntel.reject(ex.id, { reason: str(v?.reason) }, actor), {
    confirm: {
      title: `Reject extraction #${ex.id}`, tone: "danger", confirmLabel: "Reject",
      fields: [{ name: "reason", label: "Reason", kind: "textarea", required: true }],
    },
    success: "Extraction rejected", reload: extractions.reload,
  });

  const fieldCols: Col<[string, FieldEntry]>[] = [
    // A humanised label ("Key persons"), the stored key in its title; the value through ValueView — a list
    // of names reads as chips, a list of person records (keyPersons) as a small table, never [object Object].
    { key: "field", header: "Field", render: ([k]) => <span title={k}>{fieldLabel(k)}</span>, value: ([k]) => fieldLabel(k) },
    // An abstained field (Theme C3) shows its stated abstention, never a blank that could read as zero.
    { key: "value", header: "Value", render: ([k, f]) => (f.abstained
        ? <SafetyFlags safety={{ abstained: true, abstention: f.abstention }} />
        : <ValueView value={f.value} k={k} maxRows={8} />),
      value: ([, f]) => (f.abstained ? `Abstained: ${f.abstention?.reason ?? ""}` : plainText(f.value, { full: true })) },
    // null = nothing was measured: "—", never a 0 % that reads as a low score.
    { key: "confidence", header: "Confidence", align: "right", render: ([, f]) => (f.confidence == null ? "—" : fmt.pct(f.confidence, 0)),
      value: ([, f]) => f.confidence ?? -1 },
    { key: "page", header: "Source", align: "right", value: ([, f]) => f.sourcePage ?? f.sourceLine ?? -1,
      render: ([, f]) => (f.sourcePage != null ? `page ${f.sourcePage}` : f.sourceLine != null ? `line ${f.sourceLine}` : "—") },
  ];
  // A legacy doc-intel-v1 row: the field and its template value, labelled — no confidence and no source column,
  // because neither was ever measured or cited.
  const legacyCols: Col<[string, FieldEntry]>[] = [
    fieldCols[0],
    { key: "value", header: "Template value (not evidence)", render: ([k, f]) => <ValueView value={f.value} k={k} maxRows={8} />,
      value: ([, f]) => plainText(f.value, { full: true }) },
  ];
  const latestFlag = lastRun ? ranModel(lastRun.status) : undefined;

  return (
    <Card title={`Document #${doc.id} · ${doc.fileName}`}
      sub="Parser extraction · model-enhanced when enabled. Every extraction is a suggestion until a named human confirms it; it never auto-applies to a figure."
      right={<GovFlow modelDrafted={latestFlag} ai="EXTRACTS" aiLabel="MODEL-ENHANCED EXTRACTION" engineLabel="PARSER EXTRACTS"
        human="HUMAN CONFIRMS" note="figures stay human-spread" />}>
      <div className="row small">
        <CaptureChip method={doc.extractionMethod} />
        {doc.pageCount ? <span className="muted">{doc.pageCount} page(s)</span> : null}
        {doc.sha256 ? <span className="mono muted" title={doc.sha256}>sha256 {String(doc.sha256).slice(0, 12)}…</span> : null}
      </div>
      {isStatement && (
        <Notice kind="info">FinExtract on <NavLink to="spreading" deal={reference}>Financial Spreading</NavLink> is the primary path for statements; this extraction is the offline fallback.</Notice>
      )}
      {text ? (
        <Panel title={`Extracted text · first ${preview.length} line${preview.length === 1 ? "" : "s"}`}>
          <pre className="trace">{preview.join("\n")}</pre>
        </Panel>
      ) : (
        <Notice kind="info">
          No embedded text captured for this document
          {doc.extractionMethod === "OCR_NONE" ? " (scanned image — an OCR provider is configured at deploy)."
            : doc.storedDocId ? "." : " — this is a file-name-only record; upload the file to capture its text."}
        </Notice>
      )}

      <div className="row mt-12">
        <GateButton allowed={aiOn} busy={act.busy} onClick={extract}
          reason={aiOn ? null : "AI capability doc-intel is switched off — see AI Governance"}>Extract fields</GateButton>
        {!aiOn && <NavLink to="governance" opts={{ focus: "capability:doc-intel" }}>AI Governance</NavLink>}
        {lastRun?.status === "UNAVAILABLE" && (
          <span className="small"><StatusChip status="OFFLINE" label="MODEL UNAVAILABLE" /> {lastRun.note ? `${lastRun.note}; ` : ""}showing the parser's extraction.</span>
        )}
        {lastRun?.status === "DISABLED" && <span className="small muted">No model provider configured — parser extraction.</span>}
      </div>

      <div className="stack mt-12">
        {extractions.error && <Notice kind="err" title="Couldn't load the extractions">{extractions.error}</Notice>}
        {!extractions.error && !extractions.loading && (extractions.data ?? []).length === 0 && (
          <span className="muted">No extractions on this document yet — “Extract fields” runs the parser.</span>
        )}
        {(extractions.data ?? []).map((ex) => (
          <Panel key={ex.id} title={`Extraction #${ex.id}`}
            right={<span className="row gap-6">
              <StatusChip status={ex.status} />
              {isSynthetic(ex)
                ? <SyntheticChips ex={ex} />
                : <ProvenanceBadge modelDrafted={lastRun && lastRun.id === ex.id ? latestFlag : undefined}
                    aiLabel="MODEL-ENHANCED" engineLabel="PARSER · DETERMINISTIC" />}
              <SafetyFlags safety={ex.promptSafety} />
            </span>}>
            <KeyValue keyPrefix={`ex-${ex.id}`} items={exFacts(ex)} />
            {isLegacyTemplate(ex) ? (
              <Notice kind="warn" title="Legacy extraction (doc-intel-v1) — not evidence">
                This row was recorded by the retired doc-intel-v1 extractor, which filled the fields this document type
                is expected to hold with per-deal template values and confidences it never measured. Nothing in it was
                read from the document, so its values and confidences are not shown as readings and carry no
                confidence. It drafts no spread and routes nothing. Re-extract the document, or enter the figures by hand.
              </Notice>
            ) : isSynthetic(ex) && (
              <Notice kind="warn" title="Synthetic placeholder — nothing was read from the document">
                {ex.sourceStatus === "NO_SOURCE_TEXT"
                  ? "The document carries no source text, so the extractor recorded the fields this document type is expected to hold, with no values read and no confidence. "
                  : "No recognisable field was found, so the extractor recorded the fields this document type is expected to hold, with no values read and no confidence. "}
                It drafts no spread and routes nothing. Upload the file with its text, or enter the figures by hand.
              </Notice>
            )}
            {Object.keys(ex.fields ?? {}).length > 0 && (isLegacyTemplate(ex) ? (
              // Collapsed and labelled: the field names say what the document type holds; the template values are
              // shown only on request, never with a confidence or a source, under "not evidence".
              <details className="mt-8" data-legacy-extraction={ex.id}>
                <summary className="small">Legacy extractor output — not evidence ({Object.keys(ex.fields).length} template
                  value{Object.keys(ex.fields).length === 1 ? "" : "s"}, never read from the document)</summary>
                <DataTable id={`docintel-legacy-fields-${ex.id}`} minimal columns={legacyCols} rows={Object.entries(ex.fields)} rowKey={([k]) => k} />
              </details>
            ) : (
              <div className="mt-8">
                <DataTable id={`docintel-fields-${ex.id}`} minimal columns={fieldCols} rows={Object.entries(ex.fields)} rowKey={([k]) => k} />
              </div>
            ))}
            {ex.status === "SUGGESTED" && (
              <div className="row mt-8">
                <Button size="sm" busy={act.busy} onClick={() => confirm(ex)}>Confirm</Button>
                <Button size="sm" kind="ghost" busy={act.busy} onClick={() => reject(ex)}>Reject</Button>
                <span className="small muted">Confirming records your name in the audit trail; the figures still need the confirm-spread gate.</span>
              </div>
            )}
            {ex.status === "CONFIRMED" && !isSynthetic(ex) && <RoutedLink ex={ex} reference={reference} deal={deal} />}
            {ex.classifiedType === "FINANCIAL_STATEMENT" && ex.status !== "REJECTED" && (
              // Populate spread: the built-in fallback on Financial Spreading maps a CONFIRMED extraction
              // into a DRAFT spread. A synthetic placeholder cannot feed it (the server refuses it too).
              <div className="row mt-8">
                <GateButton kind="ghost" size="sm" allowed={!isSynthetic(ex) && ex.status === "CONFIRMED"}
                  reason={isSynthetic(ex) ? SYNTHETIC_REASON : ex.status !== "CONFIRMED" ? "Confirm the extraction first — only a confirmed extraction can populate a spread" : null}
                  onClick={() => nav("spreading", reference)}>Populate spread on Financial Spreading →</GateButton>
              </div>
            )}
          </Panel>
        ))}
      </div>
      {act.refusal && <RefusalNotice message={act.refusal} />}
    </Card>
  );
}

function exFacts(ex: DocExtraction): Array<[ReactNode, ReactNode]> {
  const items: Array<[ReactNode, ReactNode]> = [
    ["Classified as", <span className="mono">{ex.classifiedType}</span>],
    ["Language", <span className="mono">{ex.detectedLanguage}</span>],
    ["Overall confidence", isLegacyTemplate(ex) ? "— (legacy template, never measured)"
      : ex.overallConfidence == null ? "—" : fmt.pct(ex.overallConfidence, 0)],
    ...(ex.sourceStatus ? [["Source text", ex.sourceStatus === "NO_SOURCE_TEXT" ? "none — no source text on the document" : "present"] as [ReactNode, ReactNode]] : []),
    ["Engine", <span className="mono">{ex.model}</span>],
  ];
  if (ex.reviewedBy) {
    items.push(["Reviewed", <span><span className="ref">{ex.reviewedBy}</span>{ex.reviewedAt ? ` · ${fmt.dateTime(ex.reviewedAt)}` : ""}{ex.reviewNote ? ` · “${ex.reviewNote}”` : ""}</span>]);
  }
  return items;
}

/** Where a confirmed extraction's advisory draft landed — each behind its own human gate. */
function RoutedLink({ ex, reference, deal }: { ex: DocExtraction; reference: string; deal: any }) {
  const t = ex.routedTarget;
  if (t === "SPREAD_DRAFT" || (!t && ex.classifiedType === "FINANCIAL_STATEMENT")) {
    return <div className="small mt-8">An unconfirmed spread was drafted — <NavLink to="spreading" deal={reference}>review and confirm it on Financial Spreading →</NavLink></div>;
  }
  if (t === "PROFILE_PREFILL") {
    return <div className="small mt-8">A borrower-profile suggestion was drafted — <NavLink to="counterparties" opts={{ focus: "tab:suggestions", cp: deal?.counterpartyRef }}>review it on Counterparties →</NavLink></div>;
  }
  if (t === "FACILITY_DRAFT") {
    return <div className="small mt-8">A draft facility was proposed — <NavLink to="workspace" deal={reference}>review it on the Deal Workspace →</NavLink></div>;
  }
  if (t === "COLLATERAL_EXTRACTION") {
    return <div className="small mt-8">A collateral extraction was drafted — <NavLink to="workspace" deal={reference} opts={{ focus: "section:collateral" }}>confirm it in collateral intelligence →</NavLink></div>;
  }
  return null;
}

/* ------------------------------------------------------------------ checks */

function ChecksCard({ doc }: { doc: any }) {
  const { actor } = useApp();
  const act = useAction();
  const [checks, setChecks] = useState<DocCheckResponse | null>(null);
  const run = () => act.run(() => runChecks(Number(doc.id), actor) as Promise<DocCheckResponse>, {
    success: "Checks complete", onDone: (r) => setChecks(r),
  });
  const cols: Col<CheckFinding & { i: number }>[] = [
    { key: "level", header: "Level", render: (f) => <StatusChip status={FINDING_STATUS[f.level] ?? f.level} label={f.level} /> },
    { key: "code", header: "Code", render: (f) => <span className="mono">{f.code}</span> },
    { key: "message", header: "Message" },
  ];
  return (
    <Card title="Document checks"
      sub="Structural and completeness checks — missing signatures, stale dates, entity-name mismatches. The verdict, levels and codes are deterministic; advisory only."
      right={<Button size="sm" kind="subtle" busy={act.busy} onClick={run}>Run checks</Button>}>
      {checks ? (
        <div className="stack">
          <div className="row">
            <StatusChip status={checks.passed ? "PASSED" : "FAILED"} />
            <span className="mono small">{checks.classifiedType}</span>
            {checks.advisory && (
              // Follows THIS response's llmDrafted: detection (which findings exist, their level and
              // code) and the verdict are deterministic either way; a model may only reword a message.
              <ProvenanceBadge modelDrafted={checks.llmDrafted}
                aiLabel="AI-REWORDED · ADVISORY" engineLabel="ADVISORY · DETERMINISTIC" />
            )}
          </div>
          <DataTable id={`docintel-checks-${doc.id}`} minimal columns={cols} rows={checks.findings.map((f, i) => ({ ...f, i }))}
            rowKey={(f) => String(f.i)} empty={<span className="muted">No findings.</span>} />
        </div>
      ) : (
        <span className="muted">“Run checks” analyses the selected document.</span>
      )}
      {act.refusal && <RefusalNotice message={act.refusal} />}
    </Card>
  );
}

/* ------------------------------------------------------------------ language tools */

function LanguageToolsCard() {
  const { actor } = useApp();
  const act = useAction();
  const [normText, setNormText] = useState("");
  const [normTarget, setNormTarget] = useState("PLAIN");
  const [normResult, setNormResult] = useState<NormaliseResponse | null>(null);
  const [transText, setTransText] = useState("");
  const [transLang, setTransLang] = useState("en");
  const [transResult, setTransResult] = useState<TranslateResponse | null>(null);

  const normalise = () => act.run(() => docIntel.normalise({ text: normText, target: normTarget }, actor) as Promise<NormaliseResponse>, {
    success: "Normalisation complete", onDone: (r) => setNormResult(r),
  });
  const translate = () => act.run(() => docIntel.translate({ text: transText, targetLanguage: transLang }, actor) as Promise<TranslateResponse>, {
    success: "Translation complete", onDone: (r) => setTransResult(r),
  });
  return (
    <Card title="Language tools"
      sub="Normalise contract or financial text to a target register, or translate a snippet. Deterministic rewrites on the shipped default, model-drafted only where a provider is configured and answers — advisory either way, and never saved to a deal record.">
      <div className="grid cols-2">
        <div className="stack">
          <h4 className="row gap-6">Normalise language
            {normResult && (
              <ProvenanceBadge modelDrafted={normResult.llmDrafted}
                aiLabel="AI-REWRITTEN · ADVISORY" engineLabel="ADVISORY · DETERMINISTIC" />
            )}
          </h4>
          <Field label="Text to normalise">
            <textarea rows={5} value={normText} onChange={(e) => setNormText(e.target.value)} placeholder="Paste a contract clause or financial text" />
          </Field>
          <Field label="Target register">
            <Select value={normTarget} onChange={setNormTarget} options={REGISTERS} autoSingle={false} />
          </Field>
          <div className="row"><Button busy={act.busy} disabled={!normText.trim()} onClick={normalise}>Normalise</Button></div>
          {normResult && (
            <Panel title={`Rewritten (${normResult.target})`}>
              <pre className="trace">{normResult.rewritten}</pre>
              {normResult.notes.length > 0 && (
                <ul className="small mt-8">{normResult.notes.map((n, i) => <li key={i} className="muted">{n}</li>)}</ul>
              )}
            </Panel>
          )}
        </div>
        <div className="stack">
          <h4 className="row gap-6">Translate
            {transResult && (
              // False whenever source == target: that path returns the text verbatim and never
              // attempts a call, so it could not have been a model act.
              <ProvenanceBadge modelDrafted={transResult.llmDrafted}
                aiLabel="AI-TRANSLATED · ADVISORY" engineLabel="ORIGINAL ONLY · NOT TRANSLATED" />
            )}
          </h4>
          <Field label="Text to translate">
            <textarea rows={5} value={transText} onChange={(e) => setTransText(e.target.value)} placeholder="Paste text to translate" />
          </Field>
          <Field label="Target language">
            <CodeSelect domain="TRANSLATION_LANGUAGE" value={transLang} onChange={setTransLang} />
          </Field>
          <div className="row"><Button busy={act.busy} disabled={!transText.trim()} onClick={translate}>Translate</Button></div>
          {transResult && (
            <Panel title={`${transResult.sourceLanguage} → ${transResult.targetLanguage} · language detected at ${fmt.pct(transResult.confidence, 0)}`}
              right={<StatusChip status={transResult.status ?? (transResult.translated == null ? "NOT_TRANSLATED" : "TRANSLATED")} />}>
              {transResult.translated != null
                ? <pre className="trace">{transResult.translated}</pre>
                : <Notice kind="info" title="Original only — not translated">{transResult.label ?? "No translation was made; read the original."}</Notice>}
              {transResult.translated != null && transResult.label && <div className="small muted mt-8">{transResult.label}
                {transResult.translationConfidence != null ? ` · translation confidence ${fmt.pct(transResult.translationConfidence, 0)}` : ""}</div>}
              {(transResult.glossary ?? []).length > 0 && (
                <div className="small mt-8">Glossary: {(transResult.glossary ?? []).map((g, i) => (
                  <span key={i} className="muted">{i ? " · " : ""}{g.source} → {g.target} ({humanizeKey(g.outcome)})</span>))}</div>
              )}
            </Panel>
          )}
        </div>
      </div>
      {act.refusal && <RefusalNotice message={act.refusal} />}
    </Card>
  );
}
