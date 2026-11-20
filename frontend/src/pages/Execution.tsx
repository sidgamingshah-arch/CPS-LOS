/**
 * Document Execution — execution workflow + signatory matrix (CLoM R1-14 / F73-F74).
 *
 * Tracks the signing and receipt of the documents generated for a deal. Open an execution package
 * over the deal's confirmed documents; each document runs PENDING → SENT → SIGNED → RECEIVED (one
 * step at a time, server-enforced) with a facade e-sign envelope id stamped on SENT, a per-document
 * signatory matrix (INTERNAL / CUSTOMER), and deferral / waiver tags. The package completes once
 * every document is received or waived.
 *
 * Governance: execution tracks status only — the source generated document (content + confirm-lock)
 * is never edited here, so it stays byte-identical. Every transition records the signed-in human.
 */

import { useMemo, useState } from "react";
import { docs, execution, fmt } from "../api";
import { useApp } from "../app-context";
import {
  AsyncState, Button, Card, DataTable, EmptyState, Field, GateButton, HumanBadge, Modal, NavLink, Notice, PageHeader,
  RefusalNotice, RequireDeal, Select, StatusChip, Tabs, Unchanged, useAction, useAsync, useDeal, useFocus,
} from "../ui";

type GeneratedDocument = { id: number; title: string; templateKey: string; status: string };
type Signatory = {
  id: number; signatoryName: string; signatoryRole?: string; side: "INTERNAL" | "CUSTOMER";
  status: "PENDING" | "SIGNED"; signedAt?: string; signedBy?: string;
};
type DocumentExecution = {
  id: number; execRef: string; docRef: string; documentTitle: string;
  status: "PENDING" | "SENT" | "SIGNED" | "RECEIVED";
  esignEnvelopeId?: string; deferralTag?: string; waiverTag?: string;
};
type PackageView = {
  executionPackage: { execRef: string; subjectRef: string; status: string; createdBy?: string; createdAt?: string };
  documents: { document: DocumentExecution; signatories: Signatory[] }[];
};

const STATUS_STEPS: DocumentExecution["status"][] = ["PENDING", "SENT", "SIGNED", "RECEIVED"];
const ENROLLABLE = ["CONFIRMED", "ISSUED"];
/** The inbox (All open, contract §2.4): ExecutionPackage is OPEN | IN_PROGRESS | COMPLETED. */
const isOpenPackage = (p: any) => p?.status !== "COMPLETED";

export default function Execution() {
  const ctx = useApp();
  const { ref } = useDeal();
  const [selected, setSelected] = useState<string | null>(null);
  const [building, setBuilding] = useState(false);
  const [focusMissing, setFocusMissing] = useState<string | null>(null);
  const [tab, setTab] = useState<"deal" | "all">("deal");
  const [inboxTick, setInboxTick] = useState(0);
  const inbox = useAsync<any[]>(() => execution.list(), [inboxTick]);
  const openPackages = (inbox.data ?? []).filter(isOpenPackage);
  // Focus package:<execRef>: a package of another deal moves the deal first (critic 12).
  useFocus("package", (id) => {
    setFocusMissing(null);
    execution.view(id).then((v: PackageView) => {
      const deal = v?.executionPackage?.subjectRef;
      if (deal && deal !== ctx.ref) ctx.setDeal(deal);
      setSelected(v.executionPackage.execRef);
      setTab("deal");
    }).catch(() => setFocusMissing(id));
  });
  const openFromInbox = (p: any) => {
    if (p.subjectRef && p.subjectRef !== ctx.ref) ctx.setDeal(p.subjectRef);
    setSelected(p.execRef);
    setTab("deal");
  };
  return (
    <div className="grid">
      <PageHeader lanes={["human", "det"]} context="deal"
        actions={<>
          <GateButton allowed={!!ref} reason={ref ? null : "Pick a deal first"} onClick={() => { setTab("deal"); setBuilding(true); }}>+ Build package</GateButton>
          <NavLink to="docversions" kind="chip">Doc Versions →</NavLink>
        </>} />
      <Tabs active={tab} onChange={(k) => setTab(k as "deal" | "all")}
        tabs={[{ key: "deal", label: "This deal" }, { key: "all", label: `All open${inbox.data ? ` (${openPackages.length})` : ""}` }]} />
      {focusMissing && <Notice kind="warn">Record {focusMissing} not found.</Notice>}
      {tab === "all" ? (
        <Card title="Open execution packages" sub="Every package not yet completed. Click a package to open it on its deal.">
          <AsyncState q={inbox} what="execution packages" isEmpty={(d) => (d ?? []).filter(isOpenPackage).length === 0}
            empty={{ title: "No open execution packages", sub: "Completed packages stay on their deal's This deal tab." }}>
            {(rows) => (
              <DataTable<any> id="execution-inbox" rows={rows.filter(isOpenPackage)} rowKey={(p) => p.execRef}
                rowClassName={(p) => (p.execRef === selected ? "is-selected" : undefined)} onRowClick={openFromInbox}
                columns={[
                  { key: "subjectRef", header: "Deal", nowrap: true, render: (p) => <span className="ref">{p.subjectRef ?? "—"}</span> },
                  { key: "execRef", header: "Package", nowrap: true, render: (p) => <span className="ref">{p.execRef}</span> },
                  { key: "status", header: "Status", render: (p) => <StatusChip status={p.status} /> },
                  { key: "createdBy", header: "Opened by", render: (p) => p.createdBy ?? "—" },
                  { key: "createdAt", header: "Opened", nowrap: true, render: (p) => fmt.dateTime(p.createdAt) },
                ]} />
            )}
          </AsyncState>
        </Card>
      ) : (
        <RequireDeal>
          {(dealRef) => (
            <Packages key={dealRef} dealRef={dealRef} selected={selected} setSelected={setSelected}
              building={building} setBuilding={setBuilding} onChanged={() => setInboxTick((t) => t + 1)} />
          )}
        </RequireDeal>
      )}
    </div>
  );
}

function Packages({ dealRef, selected, setSelected, building, setBuilding, onChanged }: {
  dealRef: string; selected: string | null; setSelected: (s: string | null) => void;
  building: boolean; setBuilding: (b: boolean) => void; onChanged?: () => void;
}) {
  const packages = useAsync<any[]>(() => execution.list(dealRef), [dealRef]);
  const list = packages.data ?? [];
  const sel = list.find((p) => p.execRef === selected) ?? (list.length === 1 ? list[0] : null);
  return (
    <>
      <Card title="Execution packages on this deal">
        <Notice kind="info">
          Execution tracks status only. The source generated document and its confirm-lock are never edited here.
        </Notice>
        <div className="mt-8">
          <AsyncState q={packages} what="execution packages" isEmpty={(d) => (d ?? []).length === 0}
            empty={{
              title: "No execution packages yet",
              sub: "Build one from this deal's confirmed documents.",
              action: <div className="row"><Button kind="ghost" onClick={() => setBuilding(true)}>+ Build package</Button><NavLink to="docgen">Generate documents first →</NavLink></div>,
            }}>
            {(rows) => (
              <DataTable<any> id="execution-packages" minimal={rows.length <= 12} rows={rows} rowKey={(p) => p.execRef}
                rowClassName={(p) => (sel?.execRef === p.execRef ? "is-selected" : undefined)}
                onRowClick={(p) => setSelected(p.execRef)}
                columns={[
                  { key: "execRef", header: "Package", nowrap: true, render: (p) => <span className="ref">{p.execRef}</span> },
                  { key: "status", header: "Status", render: (p) => <StatusChip status={p.status} /> },
                  { key: "createdBy", header: "Opened by", render: (p) => p.createdBy ?? "—" },
                  { key: "createdAt", header: "Opened", nowrap: true, render: (p) => fmt.dateTime(p.createdAt) },
                ]} />
            )}
          </AsyncState>
        </div>
      </Card>
      {sel
        ? <PackageDetail key={sel.execRef} execRef={sel.execRef} onChange={() => { packages.reload(); onChanged?.(); }} />
        : list.length > 1 && <Card><EmptyState glyph="◰" title="Select a package" sub="Pick a package above to track its documents." /></Card>}
      {building && (
        <BuildPackage dealRef={dealRef} onClose={() => setBuilding(false)}
          onDone={(execRef) => { setBuilding(false); packages.reload(); onChanged?.(); setSelected(execRef); }} />
      )}
    </>
  );
}

function BuildPackage({ dealRef, onClose, onDone }: { dealRef: string; onClose: () => void; onDone: (execRef: string) => void }) {
  const ctx = useApp();
  const docList = useAsync<GeneratedDocument[]>(() => docs.list(dealRef) as Promise<GeneratedDocument[]>, [dealRef]);
  const [picked, setPicked] = useState<Record<number, boolean>>({});
  const { run, busy, refusal, refusalKind } = useAction();
  const chosen = useMemo(() => (docList.data ?? []).filter((d) => picked[d.id]), [docList.data, picked]);
  const submit = () => run(() => execution.create({
    subjectRef: dealRef, documents: chosen.map((d) => ({ docRef: String(d.id), title: d.title })),
  }, ctx.actor) as Promise<PackageView>, {
    success: (v) => `Execution package ${v.executionPackage.execRef} opened (${chosen.length} document(s))`,
    onDone: (v) => onDone(v.executionPackage.execRef),
  });
  return (
    <Modal title="Build an execution package" sub={`Confirmed documents of ${dealRef}`} onClose={onClose}
      footer={<>
        <Button kind="subtle" onClick={onClose}>Cancel</Button>
        <Button busy={busy} disabled={chosen.length === 0} onClick={submit}>Open package ({chosen.length})</Button>
      </>}>
      <AsyncState q={docList} what="generated documents" isEmpty={(d) => (d ?? []).length === 0}
        empty={{ title: "No generated documents on this deal", sub: "Generate and confirm them first.", action: <NavLink to="docgen">Doc Generation →</NavLink> }}>
        {(rows) => (
          <>
            <Notice kind="info">Only a CONFIRMED or ISSUED document can be enrolled — its confirm-lock is the gate.</Notice>
            <DataTable<GeneratedDocument> id="execution-build" minimal rows={rows} rowKey={(d) => String(d.id)}
              columns={[
                {
                  key: "pick", header: "", sortable: false, filterable: false, csv: false, render: (d) => (
                    <input type="checkbox" aria-label={`Execute ${d.title}`} disabled={!ENROLLABLE.includes(d.status)}
                      checked={!!picked[d.id]} onChange={() => setPicked((p) => ({ ...p, [d.id]: !p[d.id] }))} />
                  ),
                },
                { key: "title", header: "Title" },
                { key: "templateKey", header: "Template", render: (d) => <span className="ref">{d.templateKey}</span> },
                { key: "status", header: "Status", render: (d) => <StatusChip status={d.status} /> },
              ]} />
          </>
        )}
      </AsyncState>
      {refusal && <RefusalNotice message={refusal} kind={refusalKind ?? undefined} />}
    </Modal>
  );
}

function PackageDetail({ execRef, onChange }: { execRef: string; onChange: () => void }) {
  const ctx = useApp();
  const view = useAsync<PackageView>(() => execution.view(execRef), [execRef]);
  const { run, busy, refusal, refusalKind } = useAction();
  const reload = () => { view.reload(); onChange(); };
  return (
    <AsyncState q={view} what={`execution package ${execRef}`}>
      {(d) => {
        const p = d.executionPackage;
        const setStatus = (doc: DocumentExecution, status: string, label: string, confirmBody?: string) => run(
          () => execution.setStatus(execRef, doc.id, { status }, ctx.actor),
          {
            confirm: confirmBody ? { title: `${label}?`, body: confirmBody, confirmLabel: label } : undefined,
            success: `${doc.documentTitle}: ${status.toLowerCase()}`, reload,
          },
        );
        const tag = (doc: DocumentExecution, kind: "defer" | "waive") => run((input) => {
          const reason = String(input?.reason ?? "").trim();
          return kind === "defer"
            ? execution.defer(execRef, doc.id, { deferralTag: reason }, ctx.actor)
            : execution.waive(execRef, doc.id, { waiverTag: reason }, ctx.actor);
        }, {
          confirm: {
            title: kind === "defer" ? `Defer “${doc.documentTitle}”` : `Waive “${doc.documentTitle}”`,
            tone: kind === "waive" ? "danger" : "default", confirmLabel: kind === "defer" ? "Defer" : "Waive",
            body: "A deferred or waived document may be received without the full signing ceremony.",
            fields: [{ name: "reason", label: "Reason", kind: "textarea", required: true }],
          },
          success: kind === "defer" ? "Document deferred" : "Document waived", reload,
        });
        const sign = (doc: DocumentExecution, s: Signatory) => run(() => execution.sign(execRef, doc.id, s.id, ctx.actor), {
          confirm: { title: `Record ${s.signatoryName}'s signature?`, body: `${s.side} signatory${s.signatoryRole ? ` · ${s.signatoryRole}` : ""} on “${doc.documentTitle}”.`, confirmLabel: "Record signature" },
          success: "Signature recorded", reload,
        });
        return (
          <>
            <Card title={`Package ${p.execRef}`} sub={`Opened by ${p.createdBy ?? "—"}`}
              right={<div className="row gap-6"><HumanBadge label="HUMAN CONFIRMS" /><StatusChip status={p.status} /></div>}>
              <div className="small muted">
                Each document runs PENDING → SENT → SIGNED → RECEIVED with a facade e-sign envelope stamped on SENT. The package
                completes when every document is received or waived.
              </div>
              {p.status === "COMPLETED" && (
                <Notice kind="ok" title="Execution complete">
                  Every document is received or waived. Next: <NavLink to="cad">CAD · Documentation →</NavLink>{" "}
                  <NavLink to="disbursement">Disbursement · CPs →</NavLink>
                </Notice>
              )}
              {refusal && <RefusalNotice message={refusal} kind={refusalKind ?? undefined} />}
            </Card>

            {d.documents.map(({ document: doc, signatories }) => {
              const tagged = !!(doc.deferralTag || doc.waiverTag);
              const activeIdx = STATUS_STEPS.indexOf(doc.status);
              return (
                <Card key={doc.id} title={doc.documentTitle}
                  sub={doc.esignEnvelopeId ? `e-sign envelope ${doc.esignEnvelopeId}` : undefined}
                  right={<StatusChip status={doc.status} />}>
                  <div className="row small">
                    <span>Source document</span>
                    {/^\d+$/.test(doc.docRef)
                      ? <NavLink to="docgen" opts={{ focus: `doc:${doc.docRef}` }}><span className="ref">#{doc.docRef}</span></NavLink>
                      : <span className="ref">{doc.docRef}</span>}
                    <Unchanged label="SOURCE DOCUMENT · UNCHANGED" />
                  </div>
                  <div className="exec-stepper mt-8">
                    {STATUS_STEPS.map((s, i) => (
                      <span key={s} className={`exec-step${i <= activeIdx ? " done" : ""}${s === doc.status ? " current" : ""}`}>
                        {i > 0 && <span className="exec-step-sep" aria-hidden="true">→</span>}
                        {s}
                      </span>
                    ))}
                  </div>
                  <div className="btnrow mt-8">
                    {doc.status === "PENDING" && (
                      <Button kind="subtle" size="sm" busy={busy} onClick={() => setStatus(doc, "SENT", "Send for signature")}>Send for signature</Button>
                    )}
                    {doc.status === "SENT" && (
                      <Button kind="subtle" size="sm" busy={busy}
                        onClick={() => setStatus(doc, "SIGNED", "Mark document signed", "Records that every party has signed this document.")}>Mark document signed</Button>
                    )}
                    {doc.status !== "RECEIVED" && (doc.status === "SIGNED" || tagged) && (
                      <Button kind="subtle" size="sm" busy={busy}
                        onClick={() => setStatus(doc, "RECEIVED", "Mark received", "Records receipt of the executed document.")}>Mark received</Button>
                    )}
                    {doc.status !== "RECEIVED" && (
                      <>
                        <Button kind="ghost" size="sm" busy={busy} onClick={() => tag(doc, "defer")}>Defer…</Button>
                        <Button kind="ghost" size="sm" busy={busy} onClick={() => tag(doc, "waive")}>Waive…</Button>
                      </>
                    )}
                  </div>
                  {tagged && (
                    <div className="row gap-6 mt-8">
                      {doc.deferralTag && <StatusChip status="DEFERRED" label={`DEFERRED · ${doc.deferralTag}`} />}
                      {doc.waiverTag && <StatusChip status="WAIVED" label={`WAIVED · ${doc.waiverTag}`} />}
                    </div>
                  )}
                  <h4 className="exec-matrix-title">Signatory matrix</h4>
                  <DataTable<Signatory> id={`execution-sigs-${doc.id}`} minimal rows={signatories} rowKey={(s) => String(s.id)}
                    empty={doc.status === "RECEIVED" ? "No signatory was recorded on this document." : "No signatories yet — add the parties expected to sign below."}
                    columns={[
                      { key: "signatoryName", header: "Signatory" },
                      { key: "signatoryRole", header: "Role", render: (s) => <span className="muted">{s.signatoryRole ?? "—"}</span> },
                      { key: "side", header: "Side", render: (s) => <span className="badge info nowrap">{s.side}</span> },
                      { key: "status", header: "Status", render: (s) => <StatusChip status={s.status} /> },
                      { key: "signedAt", header: "Signed", nowrap: true, render: (s) => (s.signedAt ? fmt.dateTime(s.signedAt) : "—") },
                      {
                        key: "act", header: "", sortable: false, filterable: false, csv: false,
                        render: (s) => (s.status === "PENDING"
                          ? <Button kind="subtle" size="sm" busy={busy} onClick={() => sign(doc, s)}>Record signatory signature</Button>
                          : null),
                      },
                    ]} />
                  {doc.status !== "RECEIVED" && <AddSignatory execRef={execRef} docId={doc.id} onAdded={reload} />}
                </Card>
              );
            })}
          </>
        );
      }}
    </AsyncState>
  );
}

function AddSignatory({ execRef, docId, onAdded }: { execRef: string; docId: number; onAdded: () => void }) {
  const ctx = useApp();
  const { run, busy } = useAction();
  const [name, setName] = useState("");
  const [role, setRole] = useState("");
  const [side, setSide] = useState("");
  const submit = () => run(() => execution.addSignatory(execRef, docId, { name: name.trim(), role: role.trim() || undefined, side }, ctx.actor), {
    success: "Signatory added", onDone: () => { setName(""); setRole(""); setSide(""); onAdded(); },
  });
  return (
    <div className="mt-8">
      <div className="form-grid">
        <Field label="Signatory name" required>
          <input value={name} onChange={(e) => setName(e.target.value)} />
        </Field>
        <Field label="Role (optional)">
          <input value={role} onChange={(e) => setRole(e.target.value)} />
        </Field>
        <Field label="Side" required>
          <Select value={side} onChange={setSide} placeholder="Select…" autoSingle={false}
            options={[{ code: "CUSTOMER", label: "Customer" }, { code: "INTERNAL", label: "Internal" }]} />
        </Field>
      </div>
      <Button kind="subtle" size="sm" busy={busy} disabled={!name.trim() || !side} onClick={submit}>Add signatory</Button>
    </div>
  );
}
