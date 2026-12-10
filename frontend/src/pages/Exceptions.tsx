import { useMemo, useState } from "react";
import { cad, exceptions, fmt, mer, ratingReview } from "../api";
import { useApp } from "../app-context";
import { sodReason } from "../authz";
import { screenMeta } from "../screens";
import {
  Badge, Button, Card, type Col, DataTable, DatePicker, DegradedNotice, DeterministicBadge, EmptyState, EntityPicker,
  ErrorState, Field, GateButton, HumanBadge, LoadingState, NavLink, PageHeader, ProvenanceBadge, RefusalNotice,
  RequireDeal, Select, Stat, StatGrid, StatusChip, SubjectLink, Tabs, useAction, useAsync, useCanOpen, useDeals,
  useFocus,
} from "../ui";
import { OPEN_REVIEW_STATUSES, RatingReviewQueue, useRatingReviewSweep } from "./RatingReviewQueue";

/**
 * Exceptions & Reminders (contract §12, §13.2): a READ-ONLY roll-up of open covenant / MER / CAD /
 * limit / EWS items (it never mutates a source of record; an unreachable source degrades to a
 * notice), open rating reviews, light manual ticklers resolved maker-checker (resolver ≠ owner),
 * and the rating-review queue. Every rolled-up row links to the screen that resolves it.
 */

type TabKey = "deal" | "book" | "ticklers" | "rating-reviews";
const TABS: { key: TabKey; label: string }[] = [
  { key: "deal", label: "This deal" },
  { key: "book", label: "Whole book" },
  { key: "ticklers", label: "Ticklers" },
  { key: "rating-reviews", label: "Rating reviews" },
];

const SOURCE_LABEL: Record<string, string> = {
  COVENANT: "Covenant", MER: "MER", CAD: "CAD", LIMIT: "Limit", EWS: "EWS", RATING_REVIEW: "Rating review",
};

/** Where each source's finding is resolved (contract §13.2). */
const RESOLVER: Record<string, { view: string; focus?: (r: any) => string | undefined }> = {
  COVENANT: { view: "covenants" },
  MER: { view: "monitoring" },
  CAD: { view: "cad" },
  LIMIT: { view: "limits" },
  EWS: { view: "workspace", focus: () => "section:monitor" },
  RATING_REVIEW: { view: "risklab", focus: () => "tab:rating" },
};

export default function Exceptions() {
  const [tab, setTab] = useState<TabKey>("deal");
  const [reloadKey, setReloadKey] = useState(0);
  useFocus("tab", (v) => { if (TABS.some((t) => t.key === v)) setTab(v as TabKey); });
  const sweep = useRatingReviewSweep(() => setReloadKey((k) => k + 1));
  return (
    <div className="stack">
      <PageHeader lanes={["human", "det"]} context="deal"
        actions={tab === "rating-reviews"
          ? <Button onClick={sweep.run} busy={sweep.busy}>Run rating-review sweep…</Button>
          : undefined} />
      <Tabs tabs={TABS} active={tab} onChange={(k) => setTab(k as TabKey)} />
      {tab === "deal" && (
        <RequireDeal sub="Choose a deal in the Deal picker above to see its open exceptions, or open Whole book.">
          {(ref) => <Rollup subjectRef={ref} reloadKey={reloadKey} />}
        </RequireDeal>
      )}
      {tab === "book" && <Rollup reloadKey={reloadKey} />}
      {tab === "ticklers" && <Ticklers />}
      {tab === "rating-reviews" && <RatingReviewQueue reloadKey={reloadKey} sweep={sweep} />}
    </div>
  );
}

/* ------------------------------------------------------------------ the roll-up */

/**
 * Row identity (contract §13.4). The roll-up item carries no source record id, so an MER item or a
 * CAD case is matched back to its own record on every field the roll-up quotes. Only a UNIQUE match
 * focuses the record (`item:<id>` / `case:<id>`); anything else opens the resolving screen on the
 * deal without preselecting a row.
 */
function sourceFocus(r: any, merItems: any[], cadCases: any[]): string | undefined {
  const one = (xs: any[]) => (xs.length === 1 ? xs[0] : undefined);
  if (r.source === "MER") {
    const m = one(merItems.filter((m) => m.applicationReference === r.subjectRef && m.itemType === r.type
      && m.status === r.status && (m.dueDate ?? null) === (r.dueAt ?? null) && (m.description || "—") === r.description));
    return m ? `item:${m.id}` : undefined;
  }
  if (r.source === "CAD") {
    const c = one(cadCases.filter((c) => c.applicationRef === r.subjectRef && `CAD_${c.status}` === r.type
      && (c.createdBy ?? null) === (r.owner ?? null)));
    return c ? `case:${c.id}` : undefined;
  }
  return undefined;
}

function Rollup({ subjectRef, reloadKey }: { subjectRef?: string; reloadKey: number }) {
  const roll = useAsync(() => exceptions.rollup(subjectRef), [subjectRef, reloadKey]);
  const reviews = useAsync(() => ratingReview.list({ reference: subjectRef }), [subjectRef, reloadKey]);
  // Optional enrichment: the source registers, read only to focus each row's own record.
  const merItems = useAsync(() => (subjectRef ? mer.forApp(subjectRef) : mer.inbox()), [subjectRef, reloadKey]);
  const cadCases = useAsync(() => cad.inbox(), [reloadKey]);
  const data = roll.data as any;
  const openReviews = useMemo(() => (reviews.data ?? []).filter((r: any) => OPEN_REVIEW_STATUSES.includes(r.status)), [reviews.data]);
  const rows = useMemo(() => {
    const items = ((data?.items ?? []) as any[]).map((r, i) => ({
      ...r, _k: `x${i}`, _focus: sourceFocus(r, merItems.data ?? [], cadCases.data ?? []),
    }));
    const rv = openReviews.map((r: any) => ({
      source: "RATING_REVIEW", type: "RATING_VALIDITY", subjectRef: r.applicationReference,
      description: `Rating #${r.ratingId} validity review (grade ${r.gradeSnapshot ?? "—"})`,
      owner: null, dueAt: r.dueDate, severity: null, status: r.status, _reviewId: r.id, _k: `r${r.id}`,
    }));
    return [...items, ...rv];
  }, [data, openReviews, merItems.data, cadCases.data]);
  const bySource = (data?.bySource ?? {}) as Record<string, number>;
  const warnings = (data?.warnings ?? []) as string[];

  const cols: Col<any>[] = [
    { key: "source", header: "Source", nowrap: true, value: (r) => r.source,
      render: (r) => <Badge kind="info">{SOURCE_LABEL[r.source] ?? r.source}</Badge> },
    { key: "type", header: "Type", value: (r) => r.type ?? "", render: (r) => <span className="small">{String(r.type ?? "—").replace(/_/g, " ")}</span> },
    { key: "subjectRef", header: "Resolve in", nowrap: true, value: (r) => r.subjectRef ?? "",
      render: (r) => <ResolveLink row={r} /> },
    { key: "description", header: "Finding", value: (r) => r.description ?? "", render: (r) => (
      <div>
        <div>{r.description}</div>
        {r.source === "EWS" && <div className="mt-4"><ProvenanceBadge /></div>}
      </div>
    ) },
    { key: "owner", header: "Owner", nowrap: true, value: (r) => r.owner ?? "", render: (r) => r.owner ?? <span className="muted">—</span> },
    { key: "dueAt", header: "Due", nowrap: true, value: (r) => r.dueAt ?? "", render: (r) => (r.dueAt ? fmt.date(r.dueAt) : <span className="muted">—</span>) },
    { key: "severity", header: "Severity", nowrap: true, value: (r) => r.severity ?? "", render: (r) => (
      !r.severity ? <span className="muted">—</span>
        : r.source === "EWS" ? <DeterministicBadge label={`${r.severity} · DETERMINISTIC`} />
          : <StatusChip status={r.severity} />
    ) },
    { key: "status", header: "Status", value: (r) => r.status ?? "", render: (r) => <StatusChip status={r.status} /> },
  ];

  return (
    <Card title={subjectRef ? `Open exceptions · ${subjectRef}` : "Open exceptions · whole book"}
      sub="Aggregated best-effort from each owning service. Surfacing an item never mutates its source of record."
      right={<DeterministicBadge label="READ-ONLY · AGGREGATED" />}>
      {roll.error ? <ErrorState what="the exception roll-up" error={roll.error} status={roll.errorStatus} onRetry={roll.reload} />
        : roll.loading && !data ? <LoadingState label="Loading the exception roll-up" />
        : (
          <div className="stack">
            <StatGrid>
              <Stat label="Total open" value={data?.totalOpen ?? "—"} />
              {["COVENANT", "MER", "CAD", "LIMIT", "EWS"].map((s) => (
                <Stat key={s} label={SOURCE_LABEL[s]} value={bySource[s] ?? 0} />
              ))}
              <Stat label="Rating reviews" value={reviews.data ? openReviews.length : "—"} />
            </StatGrid>
            {warnings.map((w, i) => <DegradedNotice key={i} source="A roll-up source">{w}</DegradedNotice>)}
            {reviews.error && <DegradedNotice source="Rating reviews" error={reviews.error}>open rating reviews are not shown</DegradedNotice>}
            {merItems.error && <DegradedNotice source="The MER register" error={merItems.error}>MER rows open Deferrals & Conditions (MER) without selecting the item</DegradedNotice>}
            {cadCases.error && <DegradedNotice source="The CAD case list" error={cadCases.error}>CAD rows open CAD without selecting the case</DegradedNotice>}
            {!subjectRef && <div className="small muted">Expiring limits are listed per deal; open a deal&apos;s tab to include them.</div>}
            <DataTable id={subjectRef ? "exceptions-rollup-deal" : "exceptions-rollup-book"} columns={cols} rows={rows}
              rowKey={(r: any) => String(r._k)}
              empty={<EmptyState glyph="◔" title="No open exceptions" sub={subjectRef ? `Nothing to action for ${subjectRef}.` : "Nothing to action across the book."} />} />
          </div>
        )}
    </Card>
  );
}

function ResolveLink({ row }: { row: any }) {
  const rule = RESOLVER[row.source];
  const can = useCanOpen(rule?.view ?? "workspace");
  const { deals } = useDeals();
  const ref = row.subjectRef as string | undefined;
  if (!ref) return <span className="muted">—</span>;
  // The roll-up's subjectRef is the deal reference by contract; a source that stored another
  // reference (a test CAD case, say) opens the resolving screen without re-pointing the active deal.
  const isDeal = deals.some((d) => d.reference === ref);
  if (!rule || !can) return isDeal ? <SubjectLink type="Application" id={ref} /> : <span className="ref">{ref}</span>;
  const focus = row._focus ?? rule.focus?.(row);
  return (
    <NavLink to={rule.view} deal={isDeal ? ref : undefined} opts={focus ? { focus } : undefined}
      title={`Resolve in ${screenMeta(rule.view)?.label ?? rule.view}`}>
      <span className="ref">{ref}</span> <span className="small">→ {screenMeta(rule.view)?.label ?? rule.view}</span>
    </NavLink>
  );
}

/* ------------------------------------------------------------------ ticklers */

// ui-contract: allow raw-vocab — no CODE_VALUE domain TICKLER_PRIORITY (the tickler API takes HIGH | MEDIUM | LOW)
const PRIORITIES = [{ code: "HIGH", label: "High" }, { code: "MEDIUM", label: "Medium" }, { code: "LOW", label: "Low" }];

function Ticklers() {
  const ctx = useApp();
  const act = useAction();
  const list = useAsync(() => exceptions.ticklers(), []);
  const { deals, loading: dealsLoading } = useDeals();
  const [subjectPick, setSubjectPick] = useState<string | null>(null);
  const subject = subjectPick ?? ctx.ref ?? null;
  const [title, setTitle] = useState("");
  const [description, setDescription] = useState("");
  const [ownerEdit, setOwner] = useState<string | null>(null);
  const owner = ownerEdit ?? ctx.actor;
  const [due, setDue] = useState("");
  const [priority, setPriority] = useState("MEDIUM");
  const [tried, setTried] = useState(false);
  const errors = { subject: subject ? null : "Pick the deal this tickler tracks", title: title.trim() ? null : "Give the tickler a title" };
  const valid = !errors.subject && !errors.title;

  const raise = () => {
    setTried(true);
    if (!valid) return;
    act.run(() => exceptions.create({
      subjectRef: subject, title: title.trim(), description: description.trim() || undefined,
      owner: owner.trim() || undefined, dueAt: due || undefined, priority,
    }, ctx.actor), {
      success: (t: any) => `Tickler ${t.ticklerRef} raised`,
      reload: list.reload,
      onDone: () => { setTitle(""); setDescription(""); setDue(""); setTried(false); },
    });
  };

  const assign = (t: any) => act.run((v) => exceptions.assign(t.ticklerRef, String(v!.toActor).trim(), ctx.actor), {
    confirm: {
      title: `Assign ${t.ticklerRef}`, confirmLabel: "Assign",
      body: "The owner is accountable for the follow-up; a different person resolves it.",
      fields: [{ name: "toActor", label: "Owner", required: true, initial: t.owner ?? ctx.actor }],
    },
    success: (r: any) => `Tickler ${r.ticklerRef} assigned to ${r.owner}`,
    reload: list.reload,
  });
  const resolve = (t: any) => act.run((v) => exceptions.resolve(t.ticklerRef, String(v?.note ?? "").trim(), ctx.actor), {
    confirm: {
      title: `Resolve ${t.ticklerRef}`, confirmLabel: "Resolve",
      body: <>&ldquo;{t.title}&rdquo; on <span className="ref">{t.subjectRef}</span>. The resolver must differ from the owner{t.owner ? ` (${t.owner})` : ""}.</>,
      fields: [{ name: "note", label: "Resolution note (optional)", kind: "textarea" }],
    },
    success: (r: any) => `Tickler ${r.ticklerRef} resolved`,
    reload: list.reload,
    conflict: "This tickler was already resolved — reload.",
  });

  const cols: Col<any>[] = [
    { key: "ticklerRef", header: "Ref", nowrap: true, render: (t) => <span className="ref">{t.ticklerRef}</span> },
    { key: "subjectRef", header: "Deal", nowrap: true, render: (t) => <SubjectLink type="Application" id={t.subjectRef} /> },
    { key: "title", header: "Title", render: (t) => (
      <div><div>{t.title}</div>{t.description && <div className="small muted">{t.description}</div>}</div>
    ) },
    { key: "priority", header: "Priority", render: (t) => <StatusChip status={t.priority} />, value: (t) => t.priority ?? "" },
    { key: "owner", header: "Owner", nowrap: true, render: (t) => t.owner ?? <span className="muted">unassigned</span> },
    { key: "dueAt", header: "Due", nowrap: true, render: (t) => (t.dueAt ? fmt.date(t.dueAt) : "—"), value: (t) => t.dueAt ?? "" },
    { key: "status", header: "Status", render: (t) => <StatusChip status={t.status} />, value: (t) => t.status ?? "" },
    { key: "createdBy", header: "Raised by", nowrap: true, render: (t) => t.createdBy ?? "—" },
    { key: "actions", header: "Actions", sortable: false, filterable: false, csv: false, render: (t) => {
      if (t.status === "RESOLVED") return <span className="small muted">by {t.resolvedBy}{t.resolvedNote ? ` · ${t.resolvedNote}` : ""}</span>;
      const reason = sodReason(ctx.actor, { maker: t.owner, rule: "RESOLVER ≠ OWNER", makerRole: "owner" });
      return (
        <div className="row nowrap">
          <Button kind="subtle" size="sm" onClick={() => assign(t)} busy={act.busy}>Assign…</Button>
          <GateButton kind="subtle" size="sm" allowed={!reason} reason={reason} onClick={() => resolve(t)} busy={act.busy}>Resolve…</GateButton>
        </div>
      );
    } },
  ];

  const items = deals.map((d) => ({ id: d.reference, label: d.reference, sublabel: d.counterpartyName ?? undefined, meta: String(d.status ?? "").replace(/_/g, " ") }));
  return (
    <>
      <Card title="Ticklers" sub="Light, human-owned follow-ups. Resolution is maker-checker: the resolver must differ from the owner."
        right={<HumanBadge label="SoD · RESOLVER ≠ OWNER" />}>
        {act.refusal && <RefusalNotice message={act.refusal} rule="RESOLVER ≠ OWNER" />}
        {list.error ? <ErrorState what="ticklers" error={list.error} status={list.errorStatus} onRetry={list.reload} />
          : list.loading && !list.data ? <LoadingState label="Loading ticklers" />
          : (
            <DataTable id="exceptions-ticklers" columns={cols} rows={list.data ?? []} rowKey={(t) => String(t.ticklerRef)}
              initialSort={{ key: "dueAt", dir: "asc" }}
              empty={<EmptyState glyph="◔" title="No ticklers yet" sub="Raise one below." />} />
          )}
      </Card>
      <Card title="Raise a tickler" sub="Tracks a follow-up on a deal; the owner defaults to you.">
        <div className="stack">
          <div className="form-grid">
            <div>
              <EntityPicker label="Deal" items={items} value={subject} onChange={(id) => setSubjectPick(id)}
                loading={dealsLoading && deals.length === 0} recentIds={ctx.recentDeals} placeholder="Select a deal" />
              {tried && errors.subject && <span className="field-error" role="alert">{errors.subject}</span>}
            </div>
            <Field label="Title" required error={tried ? errors.title : null}>
              <input value={title} onChange={(e) => setTitle(e.target.value)} placeholder="e.g. Chase stock statement" />
            </Field>
            <Field label="Owner" hint="Accountable for the follow-up">
              <input value={owner} onChange={(e) => setOwner(e.target.value)} />
            </Field>
            <Field label="Due"><DatePicker value={due} onChange={setDue} /></Field>
            <Field label="Priority">
              <Select value={priority} onChange={setPriority} options={PRIORITIES} autoSingle={false} />
            </Field>
          </div>
          <Field label="Description">
            <textarea rows={3} value={description} onChange={(e) => setDescription(e.target.value)} placeholder="What needs doing" />
          </Field>
          <div className="row">
            <Button onClick={raise} busy={act.busy}>Raise tickler</Button>
          </div>
        </div>
      </Card>
    </>
  );
}
