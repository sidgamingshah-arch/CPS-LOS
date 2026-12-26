/**
 * Policy library (F1) — the bank's policies and the regulator's circulars, versioned, with cited answers.
 *
 *  - Documents: every version with its status (PENDING APPROVAL · PUBLISHED · SUPERSEDED · REJECTED) and whether it is
 *    in force today. A person holding policy-library-govern (credit policy / credit administration) uploads a version;
 *    a DIFFERENT such person publishes or rejects it (the server checks both). Publishing marks the line's earlier
 *    versions SUPERSEDED — kept, and in force only until the day before the new one takes effect.
 *  - Ask: every credit role. The answer is drawn ONLY from published, in-force documents. A drafted answer cites a
 *    retrieved passage in every sentence (the server refuses one that does not: it abstains instead); with no model
 *    configured, the capability off, or the model's answer withheld, the ranked passages are shown with their
 *    citations and no prose. A citation opens the document at its page. Advisory: nothing here changes a rule pack,
 *    a figure or a status.
 *  - Policy items: which AI CAM testable policy item cites which circular.
 */
import { useEffect, useMemo, useState } from "react";
import { policyLibrary } from "../api";
import { HybridNote, RetrievalBadge, hybridApplied, withFoundBy } from "./hybrid-retrieval";
import { useApp } from "../app-context";
import { sameActor } from "../authz";
import { CAPABILITY_CONTROLS } from "../screens";
import {
  Button, Card, DataTable, DatePicker, DeterministicBadge, EmptyState, Field, GateButton, HumanBadge, KeyValue,
  MultiFileInput, Notice, PageHeader, Panel, ProvenanceBadge, RefusalNotice, SafetyFlags, Select, StatusChip, Tabs,
  useAction, useAiCapability, useAsync, type Col,
} from "../ui";

const CAPABILITY = CAPABILITY_CONTROLS["policylibrary.ask"];
const RULE = "PUBLISHER ≠ UPLOADER";

type Viewer = { url: string; page?: number; label: string };

function useViewer() {
  const { actor } = useApp();
  const [viewer, setViewer] = useState<Viewer | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => () => { if (viewer) URL.revokeObjectURL(viewer.url); }, [viewer]);
  async function open(documentId: number, page: number | undefined, label: string) {
    setError(null);
    try {
      const url = await policyLibrary.fileUrl(documentId, actor);
      setViewer({ url, page, label });
    } catch (e: any) {
      setError(String(e?.message ?? e));
    }
  }
  const node = (
    <>
      {error && <Notice kind="err">{error}</Notice>}
      {viewer && (
        <div className="stack">
          <div className="row"><span className="ref">{viewer.label}</span>
            {viewer.page && <span className="muted small">opened at page {viewer.page}</span>}
            <Button size="sm" kind="ghost" onClick={() => setViewer(null)}>Close</Button></div>
          <iframe className="doc-viewer" title={`${viewer.label}${viewer.page ? ` page ${viewer.page}` : ""}`}
            src={`${viewer.url}${viewer.page ? `#page=${viewer.page}` : ""}`} />
        </div>
      )}
    </>
  );
  return { open, node };
}

function citeLabel(c: any) {
  return `${c.documentNumber || c.libraryKey} v${c.versionNo} · p. ${c.page}${c.section ? ` · ${c.section}` : ""}`;
}

/* ------------------------------------------------------------------ ask */

function AskTab() {
  const { actor } = useApp();
  const aiOn = useAiCapability(CAPABILITY);
  const [question, setQuestion] = useState("");
  const [asOf, setAsOf] = useState("");
  const [answer, setAnswer] = useState<any | null>(null);
  const { run, busy, refusal } = useAction();
  const viewer = useViewer();
  const history = useAsync<any[]>(() => policyLibrary.answers(actor), [actor, answer?.id]);

  const ask = () => run(() => policyLibrary.ask(question.trim(), asOf || undefined, actor), {
    onDone: (r) => setAnswer(r),
  });

  const passageCols: Col<any>[] = [
    { key: "marker", header: "", render: (p) => <span className="mono">{p.marker}</span> },
    { key: "document", header: "Document", render: (p) => <span className="stack"><span className="ref">{p.documentNumber || p.libraryKey} v{p.versionNo}</span>
      <span className="muted small">{p.title}</span></span> },
    { key: "page", header: "Page", align: "right" },
    { key: "section", header: "Section", render: (p) => p.section || <span className="muted">—</span> },
    { key: "quote", header: "Passage", render: (p) => <span className="small">“{p.quote}”</span> },
    { key: "flags", header: "", sortable: false, render: (p) => p.injectionSuspected
      ? <StatusChip status="WARNING" label="INSTRUCTION-LIKE TEXT · FENCED" title="This passage carries instruction-like text; it was sent to the model only inside a document fence and is never obeyed" />
      : null },
    { key: "open", header: "", sortable: false, filterable: false, csv: false,
      render: (p) => <Button size="sm" kind="ghost" onClick={() => void viewer.open(p.documentId, p.page, citeLabel(p))}>Open at p. {p.page}</Button> },
  ];

  const a = answer;
  const modeChip = a && (a.mode === "DRAFTED"
    ? <ProvenanceBadge modelDrafted={a.llmDrafted} aiLabel="AI · DRAFTED FROM CITED PASSAGES" />
    : a.mode === "PASSAGES_ONLY"
      ? <RetrievalBadge hybrid={a.retrieval?.hybrid} fallbackLabel="RANKED PASSAGES · BM25" />
      : <StatusChip status="ABSTAINED" label="NOT ANSWERED" />);

  return (
    <div className="stack">
      <Card title="Ask the library" sub="Answered only from published documents in force on the as-of date. Every drafted sentence cites its passage; nothing here changes a rule pack, figure or status.">
        <div className="stack">
          <Field label="Question" hint="Ask what a policy or circular says — a limit, a condition, who it applies to.">
            <textarea rows={3} value={question} onChange={(e) => setQuestion(e.target.value)} />
          </Field>
          <div className="row">
            <Field label="As of" hint="Leave empty for today. An earlier date answers from the versions then in force.">
              <DatePicker value={asOf} onChange={setAsOf} ariaLabel="As of" />
            </Field>
            <Button busy={busy} disabled={!question.trim()} onClick={ask}>Ask</Button>
          </div>
          {!aiOn && <Notice kind="info">AI suggestions are off for policy answers: the ranked passages with their citations are shown, with no drafted answer.</Notice>}
          {refusal && <RefusalNotice message={refusal} />}
        </div>
      </Card>

      {a && (
        <Card title="Answer" sub={a.statement} right={<span className="row gap-6">{modeChip}</span>}>
          <div className="stack">
            <Notice kind={a.mode === "DRAFTED" ? "info" : a.mode === "ABSTAINED" ? "warn" : "info"}>{a.modeLabel}</Notice>
            <SafetyFlags safety={a.promptSafety} />
            {a.abstention && a.mode === "ABSTAINED" && (
              <KeyValue items={[["Abstention", `${String(a.abstention.kind).replace(/_/g, " ").toLowerCase()} — ${a.abstention.reason}`],
                ["Stated by", a.abstention.by === "MODEL" ? "the model" : "the platform"]]} />
            )}
            {(a.answer || []).length > 0 && (
              <div className="stack">
                {(a.answer as any[]).map((s, i) => (
                  <div key={i} className="stack">
                    <span>{s.text}</span>
                    <span className="row gap-6">{(s.citations || []).map((c: any, j: number) => (
                      <Button key={j} size="sm" kind="subtle" title={c.quote ? `“${c.quote}”` : undefined}
                        onClick={() => void viewer.open(c.documentId, c.page, citeLabel(c))}>[{c.marker}] {citeLabel(c)}</Button>
                    ))}</span>
                  </div>
                ))}
              </div>
            )}
            {viewer.node}
            <Panel title={`Passages retrieved (${(a.passages || []).length})`} right={<RetrievalBadge hybrid={a.retrieval?.hybrid} fallbackLabel="RETRIEVAL · BM25" />}>
              <DataTable id="policy-passages" minimal rows={a.passages || []} rowKey={(p: any) => `${p.marker}-${p.passageId}`} columns={withFoundBy(passageCols, a.retrieval?.hybrid)}
                empty={<span className="muted">No published, in-force passage answers this question.</span>} />
              {a.retrieval && <span className="muted small">{a.retrieval.method}; a passage must hold at least {Math.round(Number(a.retrieval.minCoverage) * 100)}% of the question's terms{hybridApplied(a.retrieval.hybrid) ? `, or be found by the embedding at similarity ≥ ${a.retrieval.hybrid.dense?.minSimilarity}` : ""} · {a.retrieval.documentsInForce} document version(s) in force as of {a.asOf}.</span>}
            </Panel>
            <HybridNote hybrid={a.retrieval?.hybrid} />
          </div>
        </Card>
      )}

      <Card title="Your recent questions">
        <DataTable id="policy-answers" minimal rows={history.data ?? []} loading={history.loading} error={history.error}
          rowKey={(h: any) => String(h.id)}
          columns={[
            { key: "askedAt", header: "Asked", nowrap: true },
            { key: "question", header: "Question" },
            { key: "asOf", header: "As of" },
            { key: "mode", header: "Answer", render: (h: any) => <StatusChip status={h.mode === "DRAFTED" ? "RECORDED" : h.mode} label={String(h.mode).replace(/_/g, " ")} /> },
            { key: "view", header: "", sortable: false, csv: false, render: (h: any) => <Button size="sm" kind="ghost" onClick={() => setAnswer(h)}>Show</Button> },
          ]}
          empty={<span className="muted">No questions yet.</span>} />
      </Card>
    </div>
  );
}

/* ------------------------------------------------------------------ documents */

function UploadPanel({ governs, docTypes, onDone }: { governs: boolean; docTypes: string[]; onDone: () => void }) {
  const { actor } = useApp();
  const { run, busy, refusal } = useAction();
  const [files, setFiles] = useState<File[]>([]);
  const [f, setF] = useState<Record<string, string>>({ docType: "", title: "", issuer: "", documentNumber: "", effectiveFrom: "",
    effectiveTo: "", supersedes: "", tags: "", policyItemCodes: "", changeNote: "" });
  const set = (k: string) => (v: string) => setF((p) => ({ ...p, [k]: v }));
  const ready = files.length === 1 && f.title.trim() && f.docType && f.documentNumber.trim() && f.effectiveFrom;
  const submit = () => run(() => policyLibrary.upload(f, files[0], actor), {
    success: (r: any) => `${r.libraryKey} v${r.versionNo} uploaded — a second person publishes it`,
    reload: () => { setFiles([]); onDone(); },
  });
  return (
    <Panel title="Upload a version" right={<HumanBadge label={`SoD · ${RULE}`} />}>
      <div className="stack">
        <MultiFileInput multiple={false} files={files} onChange={setFiles} ariaLabel="Policy or circular file" buttonLabel="Choose the file" />
        <div className="grid-2">
          <Field label="Title" required><input value={f.title} onChange={(e) => set("title")(e.target.value)} /></Field>
          <Field label="Type" required><Select value={f.docType} onChange={set("docType")} placeholder="Choose"
            options={docTypes.map((t) => ({ code: t, label: t.replace(/_/g, " ").toLowerCase() }))} /></Field>
          <Field label="Issuer"><input value={f.issuer} onChange={(e) => set("issuer")(e.target.value)} /></Field>
          <Field label="Number" required hint="The issuer's reference; it names the document line its versions belong to.">
            <input value={f.documentNumber} onChange={(e) => set("documentNumber")(e.target.value)} /></Field>
          <Field label="Effective from" required><DatePicker value={f.effectiveFrom} onChange={set("effectiveFrom")} ariaLabel="Effective from" /></Field>
          <Field label="Effective to"><DatePicker value={f.effectiveTo} onChange={set("effectiveTo")} ariaLabel="Effective to" /></Field>
          <Field label="Supersedes" hint="Other document numbers this one replaces, comma separated."><input value={f.supersedes} onChange={(e) => set("supersedes")(e.target.value)} /></Field>
          <Field label="Applicability tags" hint="Comma separated."><input value={f.tags} onChange={(e) => set("tags")(e.target.value)} /></Field>
          <Field label="AI CAM policy items" hint="The testable policy-item codes this document governs, comma separated."><input value={f.policyItemCodes} onChange={(e) => set("policyItemCodes")(e.target.value)} /></Field>
          <Field label="Change note"><input value={f.changeNote} onChange={(e) => set("changeNote")(e.target.value)} /></Field>
        </div>
        <span className="row">
          <GateButton allowed={governs} reason="A person holding policy-library-govern (credit policy or credit administration) uploads library versions"
            busy={busy} disabled={!ready} onClick={submit}
            consequence="a new version awaiting approval; it answers nothing until a second person publishes it">Upload for approval</GateButton>
        </span>
        {refusal && <RefusalNotice message={refusal} />}
      </div>
    </Panel>
  );
}

function DocumentsTab({ governs, docTypes }: { governs: boolean; docTypes: string[] }) {
  const { actor } = useApp();
  const docs = useAsync<any[]>(() => policyLibrary.list(), []);
  const { run, busy, refusal } = useAction();
  const viewer = useViewer();
  const rows = docs.data ?? [];
  const notGoverning = "A person holding policy-library-govern publishes or rejects a library version";
  const cols: Col<any>[] = [
    { key: "libraryKey", header: "Document", render: (d) => <span className="stack"><span className="ref">{d.documentNumber || d.libraryKey}</span>
      <span className="muted small">{d.title}</span></span> },
    { key: "versionNo", header: "Version", align: "right", render: (d) => `v${d.versionNo}` },
    { key: "docType", header: "Type", render: (d) => String(d.docType).replace(/_/g, " ").toLowerCase() },
    { key: "issuer", header: "Issuer", render: (d) => d.issuer || "—" },
    { key: "status", header: "Status", render: (d) => <span className="stack"><StatusChip status={d.status} />
      {d.inForce ? <StatusChip status="ACTIVE" label="IN FORCE" /> : null}</span> },
    { key: "effectiveFrom", header: "Effective", nowrap: true, render: (d) => `${d.effectiveFrom}${d.effectiveTo ? ` → ${d.effectiveTo}` : ""}` },
    { key: "passageCount", header: "Passages", align: "right", render: (d) => d.textNote
      ? <span className="muted small" title={d.textNote}>none (no text)</span> : d.passageCount },
    { key: "uploadedBy", header: "Uploaded by" },
    { key: "decidedBy", header: "Decided by", render: (d) => d.decidedBy ? `${d.decidedBy}${d.decisionReason ? ` — ${d.decisionReason}` : ""}` : "—" },
    { key: "flags", header: "", sortable: false, render: (d) => d.injectionSuspected
      ? <StatusChip status="WARNING" label="INSTRUCTION-LIKE TEXT" title="A passage carries instruction-like text; it is fenced whenever it reaches a model and never obeyed" /> : null },
    { key: "acts", header: "", sortable: false, filterable: false, csv: false, render: (d) => {
      const maker = sameActor(actor, d.uploadedBy);
      const sod = `You (${actor}) uploaded ${d.libraryKey} v${d.versionNo}; a different person decides it (SoD · ${RULE})`;
      return (
        <span className="row">
          <Button size="sm" kind="ghost" onClick={() => void viewer.open(d.id, undefined, `${d.documentNumber || d.libraryKey} v${d.versionNo}`)}>Open</Button>
          {d.status === "PENDING_APPROVAL" && (
            <>
              <GateButton size="sm" allowed={governs && !maker} reason={!governs ? notGoverning : sod} busy={busy}
                consequence={`publishing ${d.libraryKey} v${d.versionNo}: questions are answered from it, and earlier versions are marked superseded`}
                onClick={() => run((i) => policyLibrary.publish(d.id, String(i?.note ?? "").trim(), actor), {
                  confirm: { title: `Publish ${d.documentNumber || d.libraryKey} v${d.versionNo}`, confirmLabel: "Publish",
                    body: "Check the file against the issuer's copy first. Publishing changes what the library answers from; it moves no figure of record.",
                    fields: [{ name: "note", label: "Note", kind: "textarea" }] },
                  success: "Published", reload: docs.reload,
                })}>Publish</GateButton>
              <GateButton size="sm" kind="danger" allowed={governs && !maker} reason={!governs ? notGoverning : sod} busy={busy}
                onClick={() => run((i) => policyLibrary.reject(d.id, String(i?.reason ?? "").trim(), actor), {
                  confirm: { title: `Reject ${d.documentNumber || d.libraryKey} v${d.versionNo}`, confirmLabel: "Reject", tone: "danger",
                    fields: [{ name: "reason", label: "Reason", kind: "textarea", required: true }] },
                  success: "Rejected", reload: docs.reload,
                })}>Reject</GateButton>
            </>
          )}
        </span>
      );
    } },
  ];
  return (
    <div className="stack">
      <UploadPanel governs={governs} docTypes={docTypes} onDone={docs.reload} />
      <Card title="Library" sub="Every version is kept. A superseded version stays readable and is in force only up to the day before its successor takes effect.">
        <DataTable id="policy-documents" rows={rows} loading={docs.loading} error={docs.error} rowKey={(d: any) => String(d.id)} columns={cols}
          initialPageSize={15} empty={<EmptyState title="The library is empty" sub="Upload a policy or circular; a second person publishes it." />} />
        {refusal && <RefusalNotice message={refusal} />}
        {viewer.node}
      </Card>
    </div>
  );
}

/* ------------------------------------------------------------------ AI CAM policy items */

function PolicyItemsTab() {
  const { actor } = useApp();
  const [country, setCountry] = useState("in");
  const links = useAsync<any>(() => policyLibrary.policyItems(country, actor), [country, actor]);
  const items: any[] = links.data?.items || [];
  return (
    <Card title="AI CAM policy items and the circulars they cite"
      sub="AI CAM tests every memo against its published policy items. An item cites a library document when its requirement names the document's number, or the document declares the item."
      right={<DeterministicBadge label="LINK · RULES" />}>
      <div className="stack">
        <Field label="Exposure country" hint="AI CAM's country code; the bank-wide policy is always included.">
          <input value={country} onChange={(e) => setCountry(e.target.value.trim().toLowerCase())} />
        </Field>
        {links.data?.aiCam === "NOT_STATED" && <Notice kind="warn" title="AI CAM's policy items are not stated">{links.data.reason}</Notice>}
        {links.data?.aiCam === "READ" && (
          <DataTable id="policy-item-links" rows={items} rowKey={(i: any) => String(i.code)} loading={links.loading} error={links.error}
            columns={[
              { key: "code", header: "Item", render: (i: any) => <span className="mono">{i.code}</span> },
              { key: "requirement", header: "Requirement" },
              { key: "policyName", header: "Policy" },
              { key: "citesDocuments", header: "Cites", sortable: false, render: (i: any) => (i.citesDocuments || []).length === 0
                ? <span className="muted">no library document</span>
                : <span className="stack">{(i.citesDocuments as any[]).map((c, j) => (
                  <span key={j} className="row gap-6"><span className="ref">{c.documentNumber || c.libraryKey} v{c.versionNo}</span>
                    <StatusChip status={c.status} />{c.inForce && <StatusChip status="ACTIVE" label="IN FORCE" />}
                    <span className="muted small">{c.matchedOn === "DECLARED_BY_DOCUMENT" ? "declared by the document" : "named in the item"}</span></span>
                ))}</span> },
            ]} empty={<span className="muted">AI CAM holds no published policy item for this country.</span>} />
        )}
        {(links.data?.declaredByDocuments || []).length > 0 && (
          <Panel title="Items the library documents declare">
            <DataTable id="policy-item-declared" minimal rows={links.data.declaredByDocuments} rowKey={(d: any, i?: number) => `${d.code}-${d.documentId}-${i}`}
              columns={[
                { key: "code", header: "Item", render: (d: any) => <span className="mono">{d.code}</span> },
                { key: "libraryKey", header: "Document", render: (d: any) => `${d.libraryKey} v${d.versionNo}` },
                { key: "status", header: "Status", render: (d: any) => <StatusChip status={d.status} /> },
                { key: "knownToAiCam", header: "In AI CAM", render: (d: any) => d.knownToAiCam == null ? <span className="muted">not stated</span>
                  : d.knownToAiCam ? "yes" : <StatusChip status="WARNING" label="NOT PUBLISHED IN AI CAM" /> },
              ]} />
          </Panel>
        )}
      </div>
    </Card>
  );
}

/* ------------------------------------------------------------------ page */

export default function PolicyLibrary() {
  const { actor } = useApp();
  const status = useAsync<any>(() => policyLibrary.status(actor), [actor]);
  const [tab, setTab] = useState("ask");
  const governs = !!status.data?.governs;
  const docTypes: string[] = useMemo(() => status.data?.docTypes ?? [], [status.data]);
  return (
    <div className="stack">
      <PageHeader context="none" lanes={["ai", "human", "det"]} aiCapability={CAPABILITY} />
      <Tabs tabs={[{ key: "ask", label: "Ask" }, { key: "documents", label: "Documents" }, { key: "items", label: "Policy items" }]}
        active={tab} onChange={setTab} />
      {tab === "ask" && <AskTab />}
      {tab === "documents" && <DocumentsTab governs={governs} docTypes={docTypes} />}
      {tab === "items" && <PolicyItemsTab />}
    </div>
  );
}
