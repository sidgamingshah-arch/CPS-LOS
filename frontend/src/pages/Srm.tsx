import { useMemo, useState } from "react";
import { fmt, masters, srm } from "../api";
import { useApp } from "../app-context";
import {
  Button, Card, DegradedNotice, EmptyState, EntityPicker, ErrorState, Field, KeyValue, LoadingState, Modal, NavLink,
  Notice, PageHeader, RefusalNotice, Select, StatusChip, useAction, useAsync, useCounterparties, useCounterparty,
  useDeals, useFocus,
} from "../ui";
import { SubjectPicker, SubjectRef, type SubjectType, useContextSubject } from "./monitor-subject";

/**
 * Reviews & Renewals (SRM) — a structured renewal review built ON the Noting engine: creating a review
 * materialises the SRM_CHECKLIST (config-as-data) and raises a linked SRM_RENEWAL noting. The
 * governed decision runs through that noting on Notings (routed authority + SoD, server-enforced);
 * once it is AUTHORIZED, a refresh here advances the subject's MER next-review date. A review is a
 * RECORD — it never moves a limit, exposure, rating or price.
 */

const SRM_SUBJECTS: SubjectType[] = [
  { code: "Counterparty", kind: "counterparty" },
  { code: "Application", kind: "deal" },
  { code: "Facility", kind: "facility" },
];

export default function Srm() {
  const ctx = useApp();
  const { cpRef } = useCounterparty();
  const list = useAsync(() => srm.list(), []);
  const [selected, setSelected] = useState<number | null>(null);
  const [showAll, setShowAll] = useState(false);
  const [showCreate, setShowCreate] = useState(false);
  useFocus("review", (id) => { setSelected(Number(id)); setShowAll(true); });

  const all = (list.data ?? []) as any[];
  const scope = [ctx.ref, cpRef].filter(Boolean) as string[];
  const scoped = scope.length > 0 && !showAll
    ? all.filter((r) => scope.includes(r.subjectRef) || scope.includes(r.applicationRef))
    : all;
  const pickerItems = scoped.map((r) => ({
    id: String(r.id), label: String(r.title || r.srmRef), sublabel: `${r.srmRef} · ${r.subjectRef}`,
    meta: String(r.status ?? "").replace(/_/g, " "),
  }));

  return (
    <div className="grid">
      <PageHeader lanes={["human"]}
        context={
          <div className="stack">
            <EntityPicker label="SRM review" items={pickerItems} value={selected != null ? String(selected) : null}
              onChange={(id) => setSelected(Number(id))} loading={list.loading && all.length === 0} placeholder="Select an SRM review" />
            {scope.length > 0 && (
              <div className="row small muted">
                <span>{showAll ? `Showing all ${all.length} review(s)` : `Showing reviews for ${scope.join(" · ")}`}</span>
                <Button kind="subtle" size="sm" onClick={() => setShowAll((v) => !v)}>{showAll ? "Show this context only" : "Show all"}</Button>
              </div>
            )}
          </div>
        }
        actions={<Button onClick={() => setShowCreate(true)}>+ New review</Button>} />

      {list.error ? (
        <ErrorState what="SRM reviews" error={list.error} status={list.errorStatus} onRetry={list.reload} />
      ) : selected != null ? (
        <SrmDetail reviewId={selected} onChange={list.reload} />
      ) : (
        <Card title="Structured reviews">
          <EmptyState glyph="◳" title={list.loading ? "Loading SRM reviews" : scoped.length ? "Select an SRM review" : "No SRM review in this context"}
            sub={scoped.length
              ? "Pick a review in the SRM review picker above to mark checklist items, submit the renewal noting and refresh its status."
              : "Open one with + New review. The checklist comes from the SRM_CHECKLIST master and the decision is a SRM_RENEWAL noting."}
            action={<Button kind="ghost" onClick={() => setShowCreate(true)}>+ New review</Button>} />
        </Card>
      )}

      {showCreate && (
        <Modal title="Open an SRM review"
          sub="Materialises the checklist and raises a linked SRM_RENEWAL noting under your name."
          onClose={() => setShowCreate(false)}>
          <CreateSrm onDone={(id) => { list.reload(); setSelected(id); setShowCreate(false); }} />
        </Modal>
      )}
    </div>
  );
}

function CreateSrm({ onDone }: { onDone: (id: number) => void }) {
  const ctx = useApp();
  const act = useAction();
  const checklistRows = useAsync(() => masters.list("SRM_CHECKLIST"), []);
  const checklistKeys = useMemo(
    () => ((checklistRows.data ?? []) as any[]).map((r) => r.recordKey).filter(Boolean) as string[],
    [checklistRows.data],
  );
  const { deals } = useDeals();
  const { counterparties } = useCounterparties();
  const [subjectType, setSubjectType] = useState("Counterparty");
  const kind = SRM_SUBJECTS.find((t) => t.code === subjectType)?.kind;
  const [subjectPick, setSubjectPick] = useState<string | null>(null);
  const contextSubject = useContextSubject(kind);
  const subjectRef = subjectPick ?? contextSubject;
  const [merPick, setMerPick] = useState<string | null>(null);
  const merRef = kind === "counterparty" ? (merPick ?? ctx.ref ?? null) : null;
  const [title, setTitle] = useState("");
  const [checklistKey, setChecklistKey] = useState("");
  const [tried, setTried] = useState(false);

  const counterpartyName = kind === "counterparty"
    ? counterparties.find((c) => String(c.reference ?? c.id) === subjectRef)?.legalName
    : kind === "deal" ? deals.find((d) => d.reference === subjectRef)?.counterpartyName : undefined;
  const subjectError = subjectRef ? null : "Choose the subject this renewal is about";

  const submit = () => {
    setTried(true);
    if (subjectError || !subjectRef) return;
    act.run(() => srm.create({
      subjectType, subjectRef, applicationRef: merRef ?? undefined, counterpartyName: counterpartyName ?? undefined,
      title: title.trim() || undefined, checklistKey: checklistKey || undefined,
    }, ctx.actor), {
      success: (r: any) => `SRM ${r.srmRef} opened — noting ${r.notingRef} raised (DRAFT)`,
      onDone: (r: any) => { if (r?.id != null) onDone(r.id); },
    });
  };

  return (
    <div className="stack">
      {act.refusal && <RefusalNotice message={act.refusal} />}
      <div className="form-grid">
        <SubjectPicker types={SRM_SUBJECTS} type={subjectType} onType={setSubjectType} value={subjectRef}
          onValue={setSubjectPick} error={tried ? subjectError : null} />
        {kind === "counterparty" && (
          <div className="field">
            <EntityPicker label="Deal whose MER review advances (optional)" items={deals.map((d) => ({
              id: String(d.reference), label: String(d.reference), sublabel: d.counterpartyName ?? undefined,
              meta: d.status ? String(d.status).replace(/_/g, " ") : undefined,
            }))} value={merRef} onChange={(id) => setMerPick(id)} recentIds={ctx.recentDeals} placeholder="Resolved from the counterparty's deals" />
            <span className="field-hint">Left blank, the counterparty&apos;s deals are resolved when the review is refreshed.</span>
          </div>
        )}
        <Field label="Title" hint="Optional — e.g. FY2026 structured review">
          <input value={title} onChange={(e) => setTitle(e.target.value)} />
        </Field>
        <Field label="Checklist" hint="From the SRM_CHECKLIST master; blank uses the first active row">
          <Select value={checklistKey} onChange={setChecklistKey} placeholder="Default (first active)" autoSingle={false}
            options={checklistKeys.map((k) => ({ code: k, label: k }))} />
        </Field>
      </div>
      {checklistRows.error && (
        <DegradedNotice source="SRM_CHECKLIST master" error={checklistRows.error}>
          the checklist list is not shown — the server materialises its default checklist
        </DegradedNotice>
      )}
      <div className="row">
        <Button onClick={submit} busy={act.busy}>Open review</Button>
      </div>
    </div>
  );
}

function SrmDetail({ reviewId, onChange }: { reviewId: number; onChange: () => void }) {
  const ctx = useApp();
  const act = useAction();
  const view = useAsync(() => srm.get(reviewId), [reviewId]);

  if (view.errorStatus === 404) return <Notice kind="warn">Record {reviewId} not found.</Notice>;
  if (view.error) return <ErrorState what="the SRM review" error={view.error} status={view.errorStatus} onRetry={view.reload} />;
  if (view.loading && !view.data) return <LoadingState label="Loading the SRM review" />;
  const r = view.data as any;
  if (!r) return null;
  const items: any[] = (r.checklist && r.checklist.items) || [];
  const ns: string | undefined = r.notingStatus || undefined;
  const reload = () => { view.reload(); onChange(); };

  const mark = (code: string, done: boolean) => act.run(() => srm.markItem(reviewId, code, done, ctx.actor), {
    success: `Checklist item ${code} ${done ? "marked done" : "reopened"}`, reload,
  });
  const submitNoting = () => act.run(() => srm.submitNoting(reviewId, ctx.actor), {
    success: "Renewal noting submitted for approval", reload,
  });
  const refresh = () => act.run(() => srm.refresh(reviewId, ctx.actor), { success: "Status refreshed", reload });

  return (
    <>
      <Card title={`SRM · ${r.srmRef}`} sub={r.title} right={<StatusChip status={r.status} />}>
        <div className="stack">
          <KeyValue items={[
            ["Subject", <SubjectRef key="s" type={r.subjectType} id={r.subjectRef} />],
            ["Deal (MER key)", r.applicationRef ? <SubjectRef key="a" type="Application" id={r.applicationRef} /> : <span className="muted">resolved from the counterparty&apos;s deals</span>],
            ["Counterparty name", r.counterpartyName ?? "—"],
            ["Raised by", r.raisedBy ?? "—"],
            ["Checklist", <span key="c" className="mono">{r.checklistKey ?? "—"}</span>],
            ["Linked noting", r.notingRef
              ? <NavLink key="n" to="notings" kind="chip" opts={{ focus: `noting:${r.notingRef}` }}><span className="ref">{r.notingRef}</span></NavLink>
              : "—"],
            ["Noting status", ns ? <StatusChip key="ns" status={ns} /> : "—"],
            ...(r.renewalDueDate ? [["Next review advanced to", fmt.date(r.renewalDueDate)] as [string, string]] : []),
          ]} />
          <Notice kind="gate" lane="human" laneLabel="DoA-ROUTED">
            The renewal decision is the linked SRM_RENEWAL noting, approved and authorized on{" "}
            <NavLink to="notings" opts={r.notingRef ? { focus: `noting:${r.notingRef}` } : undefined}>Notings</NavLink>{" "}
            with routed authority and segregation of duties. This review never moves a limit, exposure, rating or price.
          </Notice>
        </div>
      </Card>

      <Card title="Renewal checklist" sub="Mark each item as the evidence is gathered; the state is saved on the review.">
        {items.length === 0 ? (
          <EmptyState glyph="◴" title="No checklist items" sub="The review materialised no items from its checklist master." />
        ) : (
          <ul className="srm-checklist">
            {items.map((it) => (
              <li key={it.code} className={it.done ? "done" : ""}>
                <label>
                  <input type="checkbox" checked={!!it.done} disabled={act.busy}
                    onChange={(e) => mark(it.code, e.target.checked)} />
                  <span className="mono srm-code">{it.code}</span> {it.label}
                  {it.mandatory && <span className="srm-req">required</span>}
                </label>
              </li>
            ))}
          </ul>
        )}
      </Card>

      <Card title="Renewal workflow">
        <div className="stack">
          {act.refusal && <RefusalNotice message={act.refusal} />}
          <div className="row">
            {ns === "DRAFT" && <Button onClick={submitNoting} busy={act.busy}>Submit for approval</Button>}
            <Button kind="ghost" onClick={refresh} busy={act.busy}>Refresh status</Button>
          </div>
          <div className="small muted">
            Submitting sends the SRM_RENEWAL noting for approval. Once it is AUTHORIZED, a refresh here advances the
            subject&apos;s next review on{" "}
            <NavLink to="monitoring" deal={r.applicationRef ?? undefined}>Deferrals & Conditions (MER)</NavLink>.
          </div>
        </div>
      </Card>
    </>
  );
}
