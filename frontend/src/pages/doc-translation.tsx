/**
 * Cross-lingual document AI on Document Intelligence (E3):
 *
 *  - TranslationCard — the selected document page by page with its deterministic language per page and block, and a
 *    side-by-side translation: each block's original beside its machine translation (or, with no model, the original
 *    only and why — never a fabricated translation), the deterministic confidence and its basis, the governed
 *    glossary's outcome per term, the figure check, and tables kept as rows and cells. The provenance chip reads the
 *    record's own `modelDrafted`; every translated block carries "machine translation — verify". A named person
 *    other than the requester verifies or rejects it (GateButton shows the SoD reason before the click).
 *  - DealDocumentsQaCard — a question across the deal's documents, answered with every sentence cited to a document,
 *    page and block (a machine translation cited as one), or the ranked passages, or an abstention with its reason.
 *
 * Advisory throughout: the original is the document of record and nothing here moves a figure.
 */
import { useState } from "react";
import { dealDocuments, docIntel, fmt } from "../api";
import { HybridNote, withFoundBy } from "./hybrid-retrieval";
import { useApp } from "../app-context";
import { CAPABILITY_CONTROLS } from "../screens";
import {
  Badge, Button, Card, CodeSelect, DataTable, Field, GateButton, KeyValue, Notice, Panel, ProvenanceBadge, RefusalNotice,
  SafetyFlags, StatusChip, humanizeKey, useAction, useAiCapability, useAsync, type Col,
} from "../ui";

type Lang = { language?: string; languageName?: string; script?: string; confidence?: number; basis?: string; mixed?: boolean };
type GlossaryOutcome = { source: string; target: string; outcome: string };
type Block = {
  id: string; page: number; index: number; kind: "PARAGRAPH" | "TABLE"; original: string; originalRows?: string[][];
  language?: Lang; status: string; label?: string; translated?: string | null; translatedRows?: string[][];
  confidence?: number | null; confidenceBasis?: string[]; glossary?: GlossaryOutcome[];
  figures?: { checked?: number; missing?: string[] }; flags?: string[]; modelDrafted?: boolean;
};
type Translation = {
  id: number; documentId: number; status: string; reviewStatus: string; modelDrafted: boolean; label?: string;
  confidence?: number | null; blocksTranslated: number; blocksTotal: number; targetLanguage: string;
  targetLanguageName?: string; sourceLanguages?: string[]; glossarySource?: string; requestedBy: string;
  requestedAt?: string; reviewedBy?: string | null; reviewNote?: string | null; blocks: Block[];
  promptSafety?: Record<string, unknown> | null;
};

const TRANSLATE_CAP = CAPABILITY_CONTROLS["docintel.translate"];
const QA_CAP = CAPABILITY_CONTROLS["docintel.qa"];

function LangChip({ lang }: { lang?: Lang }) {
  if (!lang || !lang.language) return null;
  if (lang.language === "und") return <StatusChip status="NO_LANGUAGE" label="NO LANGUAGE · FIGURES ONLY" />;
  return (
    <Badge kind="det">
      {(lang.languageName ?? lang.language).toUpperCase()} · {fmt.pct(lang.confidence ?? 0, 0)}
      {lang.mixed ? " · MIXED" : ""}
    </Badge>
  );
}

function RowsTable({ id, rows }: { id: string; rows: string[][] }) {
  const width = Math.max(0, ...rows.map((r) => r.length));
  const cols: Col<string[]>[] = Array.from({ length: width }, (_, i) => ({
    key: `c${i}`, header: i === 0 ? "Column 1" : `Column ${i + 1}`, render: (r) => r[i] ?? "", value: (r) => r[i] ?? "",
  }));
  return <DataTable id={id} minimal columns={cols} rows={rows} rowKey={(r) => rows.indexOf(r) + ":" + r.join("|")} />;
}

function BlockText({ id, text, rows }: { id: string; text?: string | null; rows?: string[][] }) {
  if (rows && rows.length) return <RowsTable id={id} rows={rows} />;
  return <div className="small">{(text ?? "").split("\n").map((l, i) => <div key={i}>{l}</div>)}</div>;
}

function SideBySide({ t }: { t: Translation }) {
  return (
    <div className="stack">
      {t.blocks.map((b) => (
        <Panel key={b.id} title={`Page ${b.page} · block ${b.index} · ${humanizeKey(b.kind)}`}
          right={<span className="row gap-6"><LangChip lang={b.language} /><StatusChip status={b.status} /></span>}>
          <div className="grid cols-2">
            <div className="stack">
              <span className="small muted">Original (document of record)</span>
              <BlockText id={`tr-${t.id}-${b.id}-o`} text={b.original} rows={b.originalRows} />
            </div>
            <div className="stack">
              <span className="row gap-6 small">
                <ProvenanceBadge modelDrafted={b.modelDrafted} aiLabel="MACHINE TRANSLATION · VERIFY" engineLabel="ORIGINAL ONLY" />
                {b.confidence != null && <Badge kind="det">confidence {fmt.pct(b.confidence, 0)}</Badge>}
              </span>
              {b.status === "TRANSLATED"
                ? <BlockText id={`tr-${t.id}-${b.id}-t`} text={b.translated} rows={b.translatedRows} />
                : <span className="small muted">{b.label}</span>}
              {(b.flags ?? []).length > 0 && (
                <span className="row gap-6">{(b.flags ?? []).map((f) => <StatusChip key={f} status="WARNING" label={humanizeKey(f).toUpperCase()} />)}</span>
              )}
              {(b.figures?.missing ?? []).length > 0 && (
                <Notice kind="warn" title="A figure in the original is missing from the translation">
                  {(b.figures?.missing ?? []).join(", ")} — read the original.
                </Notice>
              )}
              {(b.glossary ?? []).length > 0 && (
                <div className="small">
                  Glossary: {(b.glossary ?? []).map((g, i) => (
                    <span key={i} className="muted">{i ? " · " : ""}{g.source} → {g.target} ({humanizeKey(g.outcome)})</span>
                  ))}
                </div>
              )}
              {(b.confidenceBasis ?? []).length > 0 && (
                <details className="small"><summary>How the confidence was computed</summary>
                  <ul>{(b.confidenceBasis ?? []).map((x, i) => <li key={i} className="muted">{x}</li>)}</ul>
                </details>
              )}
            </div>
          </div>
        </Panel>
      ))}
    </div>
  );
}

export function TranslationCard({ doc }: { doc: any }) {
  const { actor } = useApp();
  const act = useAction();
  const aiOn = useAiCapability(TRANSLATE_CAP);
  const [target, setTarget] = useState("en");
  const pages = useAsync<any>(() => docIntel.pages(Number(doc.id)), [doc.id]);
  const list = useAsync<Translation[]>(() => docIntel.translations(Number(doc.id)), [doc.id]);
  const latest = (list.data ?? [])[0];
  const mine = latest && latest.requestedBy === actor;
  const verifiable = latest && latest.reviewStatus === "UNVERIFIED" && (latest.status === "TRANSLATED" || latest.status === "PARTIAL");
  const run = () => act.run(() => docIntel.translateDocument(Number(doc.id), { targetLanguage: target }, actor), {
    success: (r: any) => `Translation ${r.status === "NOT_TRANSLATED" ? "recorded — original only" : "drafted"}`, reload: list.reload,
  });
  const review = (verify: boolean) => act.run((i) => (verify
    ? docIntel.verifyTranslation(latest!.id, String(i?.note ?? "").trim(), actor)
    : docIntel.rejectTranslation(latest!.id, String(i?.note ?? "").trim(), actor)), {
    confirm: {
      title: verify ? `Verify translation #${latest!.id}` : `Reject translation #${latest!.id}`,
      confirmLabel: verify ? "Verify" : "Reject", tone: verify ? "default" : "danger",
      body: "Compare each translated block with its original first. The original stays the document of record; this moves no figure.",
      fields: [{ name: "note", label: verify ? "Note" : "Reason", kind: "textarea", required: !verify }],
    },
    success: verify ? "Translation verified" : "Translation rejected", reload: list.reload,
  });
  const view = pages.data;
  return (
    <Card title="Translation · side by side"
      sub="Language is detected per page and block from the text itself (script ranges and a small stop-word model). A translation is drafted block by block beside the original, with the governed glossary applied before and after; with no model the original is shown and nothing is translated."
      right={latest ? <ProvenanceBadge modelDrafted={latest.modelDrafted} aiLabel="MACHINE TRANSLATION · VERIFY" engineLabel="ORIGINAL ONLY" /> : undefined}>
      {pages.error && <Notice kind="err" title="Couldn't read the document's pages">{pages.error}</Notice>}
      {view && (
        <KeyValue keyPrefix={`pages-${doc.id}`} items={[
          ["Pages", view.pageCount],
          ["Source", view.sourceStatus === "SOURCE_TEXT" ? humanizeKey(String(view.method ?? "")) : <StatusChip status={view.sourceStatus} />],
          ["Languages", (view.languages ?? []).length ? (view.languages ?? []).map((l: any) => `${l.languageName} ${fmt.pct(l.share, 0)}`).join(" · ") : "Not stated"],
          ["Tables kept as rows and cells", view.tableCount],
        ]} />
      )}
      {view && (view.pages ?? []).length > 0 && (
        <div className="row gap-6 mt-8">
          {(view.pages ?? []).map((p: any) => (
            <span key={p.page} className="small">p{p.page} <LangChip lang={p.language} /></span>
          ))}
        </div>
      )}
      <div className="row mt-12">
        <Field label="Translate into">
          <CodeSelect domain="TRANSLATION_LANGUAGE" value={target} onChange={setTarget} />
        </Field>
        <Button busy={act.busy} disabled={view?.sourceStatus !== "SOURCE_TEXT"} onClick={run}
          title={aiOn ? undefined : `AI capability ${TRANSLATE_CAP} is off: the original is recorded, not translated`}>
          Translate document
        </Button>
        {!aiOn && <span className="small muted">AI suggestions are off for {TRANSLATE_CAP} — the original only.</span>}
      </div>
      {list.error && <Notice kind="err" title="Couldn't load the translations">{list.error}</Notice>}
      {latest && (
        <div className="stack mt-12">
          <div className="row gap-6">
            <StatusChip status={latest.status} />
            <StatusChip status={latest.reviewStatus} />
            <span className="small">{latest.label}</span>
            <SafetyFlags safety={latest.promptSafety} />
          </div>
          <KeyValue keyPrefix={`tr-${latest.id}`} items={[
            ["Translation", `#${latest.id} into ${latest.targetLanguageName ?? latest.targetLanguage}`],
            ["Blocks translated", `${latest.blocksTranslated} of ${latest.blocksTotal}`],
            ["Lowest block confidence", latest.confidence == null ? "Not stated" : fmt.pct(latest.confidence, 0)],
            ["Glossary", humanizeKey(latest.glossarySource ?? "NONE")],
            ["Requested by", latest.requestedBy],
            ["Reviewed by", latest.reviewedBy ? `${latest.reviewedBy}${latest.reviewNote ? ` — ${latest.reviewNote}` : ""}` : "Not yet"],
          ]} />
          {verifiable && (
            <div className="row">
              <GateButton allowed={!mine} reason={mine ? "You requested this translation; a second person verifies it" : null}
                busy={act.busy} consequence="that you compared the translation with the original; the original stays of record"
                onClick={() => review(true)}>Verify</GateButton>
              <GateButton kind="danger" allowed={!mine} reason={mine ? "You requested this translation; a second person reviews it" : null}
                busy={act.busy} onClick={() => review(false)}>Reject</GateButton>
            </div>
          )}
          <SideBySide t={latest} />
        </div>
      )}
      {act.refusal && <RefusalNotice message={act.refusal} />}
    </Card>
  );
}

/* ------------------------------------------------------------------ cross-document Q&A */

export function DealDocumentsQaCard({ reference }: { reference: string }) {
  const { actor } = useApp();
  const act = useAction();
  const aiOn = useAiCapability(QA_CAP);
  const [question, setQuestion] = useState("");
  const [answer, setAnswer] = useState<any>(null);
  const ask = () => act.run(() => dealDocuments.ask(reference, question.trim(), actor), { onDone: (r) => setAnswer(r) });
  return (
    <Card title="Ask the deal's documents"
      sub="Answered only from this deal's own pages and tables (and their machine translations), every sentence cited to its document, page and block — or the answer abstains. With no model the ranked passages are shown with their citations.">
      <Field label="Question">
        <textarea rows={2} value={question} onChange={(e) => setQuestion(e.target.value)} placeholder="e.g. What was the borrower's revenue in 2024?" />
      </Field>
      <div className="row">
        <Button busy={act.busy} disabled={!question.trim()} onClick={ask}>Ask</Button>
        {!aiOn && <span className="small muted">AI suggestions are off for {QA_CAP} — the ranked passages only.</span>}
      </div>
      {answer && (
        <div className="stack mt-12">
          <div className="row gap-6">
            <StatusChip status={answer.mode} />
            <ProvenanceBadge modelDrafted={answer.llmDrafted} aiLabel="AI-DRAFTED · CITED" engineLabel="RETRIEVAL · DETERMINISTIC" />
            <span className="small">{answer.modeLabel}</span>
            <SafetyFlags safety={answer.promptSafety} />
          </div>
          {answer.abstention && (
            <Notice kind="warn" title={`Abstained · ${humanizeKey(String(answer.abstention.kind ?? ""))}`}>{answer.abstention.reason}</Notice>
          )}
          {(answer.answer ?? []).map((s: any, i: number) => (
            <Panel key={i} title={`Sentence ${i + 1}`}>
              <div>{s.text}</div>
              <div className="row gap-6 mt-8">
                {(s.citations ?? []).map((c: any) => (
                  <span key={c.marker} className="small">
                    <Badge kind="det">{c.marker}</Badge> {c.fileName} · page {c.page} · {c.blockId}
                    {c.machineTranslation ? <> · <StatusChip status="UNVERIFIED" label={`MACHINE TRANSLATION · ${String(c.translationReview ?? "UNVERIFIED")}`} /></> : null}
                  </span>
                ))}
              </div>
            </Panel>
          ))}
          {(answer.passages ?? []).length > 0 && (
            <DataTable id={`deal-qa-${reference}`} minimal rows={answer.passages} rowKey={(p: any) => p.marker} columns={withFoundBy<any>([
              { key: "marker", header: "Passage" },
              { key: "fileName", header: "Document" },
              { key: "page", header: "Page", align: "right" },
              { key: "blockId", header: "Block" },
              { key: "language", header: "Language" },
              { key: "quote", header: "Text", render: (p: any) => <span className="small">{p.translationQuote ? `${p.quote} — machine translation: ${p.translationQuote}` : p.quote}</span>,
                value: (p: any) => String(p.quote ?? "") },
              { key: "coverage", header: "Coverage", align: "right", render: (p: any) => fmt.pct(p.coverage, 0), value: (p: any) => Number(p.coverage ?? 0) },
            ], answer.retrieval?.hybrid)} />
          )}
          <HybridNote hybrid={answer.retrieval?.hybrid} />
          {(answer.notSearched ?? []).length > 0 && (
            <Notice kind="info" title="Not searched">
              {(answer.notSearched ?? []).map((n: any) => `${n.fileName ?? `document ${n.documentId}`}: ${n.reason}`).join(" · ")}
            </Notice>
          )}
        </div>
      )}
      {act.refusal && <RefusalNotice message={act.refusal} />}
    </Card>
  );
}
