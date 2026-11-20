/**
 * Syndication IM (gap #80) — author, circulate and finalise the Information Memorandum for a
 * syndicated deal.
 *
 * Lifecycle: DRAFT → CIRCULATED → FINAL (or WITHDRAWN). A new IM is seeded server-side with the
 * standard sections composed deterministically from deal data; a named human edits them (markdown)
 * via the shared RichText editor while the IM is DRAFT or CIRCULATED.
 * Circulating shares it with invitees; finalising locks it and is human-gated with segregation of
 * duties — the server returns 403 if the finaliser is the same person who created the IM.
 *
 * Every version bumps as the IM moves through its states, so the desk always has an audit-clean
 * record of what was circulated versus what was finalised.
 */
import { useEffect, useMemo, useState } from "react";
import { syndicationIm, fmt, type SyndicationIm as Im } from "../api";
import { useApp } from "../app-context";
import { sodReason } from "../authz";
import {
  Badge, Button, Card, type Col, DataTable, DegradedNotice, EmptyState, ErrorState, GateButton, GovFlow, HumanBadge,
  LoadingState, MarkdownView, NavLink, Notice, PageHeader, QuickCreate, RefusalNotice, RequireDeal, RichText,
  StatusChip, Tabs, humanize, useAction, useAsync, useSyndicatedDeals,
} from "../ui";

// The standard IM sections, keyed exactly as the server stores them (InformationMemorandumService
// STANDARD_SECTIONS: it seeds these on create and upper-cases every key it is sent). Any other
// section already on the IM is merged in below, so nothing authored elsewhere is ever hidden.
const IM_SECTIONS: { key: string; label: string }[] = [
  { key: "EXECUTIVE_SUMMARY", label: "Executive Summary" },
  { key: "TRANSACTION_OVERVIEW", label: "Transaction Overview" },
  { key: "BORROWER_PROFILE", label: "Counterparty Profile" },
  { key: "FACILITY_AND_SECURITY", label: "Facility & Security" },
  { key: "FINANCIALS_SUMMARY", label: "Financials Summary" },
  { key: "RISK_FACTORS", label: "Risk Factors" },
  { key: "SYNDICATION_TERMS", label: "Syndication Terms" },
];
/** The server's own normalisation of a section key (trim, upper-case, spaces → underscores). */
const sectionKey = (k: string) => k.trim().toUpperCase().replace(/ /g, "_");
/** Sections can be edited while the IM is DRAFT or CIRCULATED (the server refuses FINAL / WITHDRAWN). */
const EDITABLE = new Set(["DRAFT", "CIRCULATED"]);

/** The inbox (All open, contract §2.4): memoranda still being drafted or circulated. */
const isOpenIm = (m: Im) => m.status === "DRAFT" || m.status === "CIRCULATED";

export default function SyndicationIm() {
  const ctx = useApp();
  const synd = useSyndicatedDeals();
  const [tab, setTab] = useState<"deal" | "all">("deal");
  const [picked, setPicked] = useState<{ ref: string; id: number } | null>(null);
  // No book-wide IM read exists: the inbox reads each syndicated deal's memoranda.
  const refs = useMemo(() => [...synd.refs].sort(), [synd.refs]);
  const inbox = useAsync<{ rows: Im[]; failed: number }>(async () => {
    if (synd.loading) return { rows: [], failed: 0 };
    const per = await Promise.all(refs.map((r) => syndicationIm.list(r).then((l) => ({ ok: true, l })).catch(() => ({ ok: false, l: [] as Im[] }))));
    return { rows: per.flatMap((p) => p.l).filter(isOpenIm), failed: per.filter((p) => !p.ok).length };
  }, [refs.join(","), synd.loading]);
  const openFromInbox = (m: Im) => {
    if (m.applicationRef && m.applicationRef !== ctx.ref) ctx.setDeal(m.applicationRef);
    setPicked({ ref: m.applicationRef, id: m.id });
    setTab("deal");
  };
  const inboxCols: Col<Im>[] = [
    { key: "applicationRef", header: "Deal", nowrap: true, render: (m) => <span className="ref">{m.applicationRef}</span> },
    { key: "imRef", header: "IM reference", nowrap: true, render: (m) => <span className="ref">{m.imRef}</span> },
    { key: "version", header: "Ver.", align: "right", render: (m) => `v${m.version}`, value: (m) => m.version },
    { key: "status", header: "Status", render: (m) => <StatusChip status={m.status} />, value: (m) => m.status },
    { key: "createdBy", header: "Created by", render: (m) => <span className="ref">{m.createdBy}</span> },
  ];
  return (
    <div className="grid">
      <PageHeader lanes={["human"]} context="deal" dealFilter={synd.loading ? undefined : synd.filter} dealFilterLabel={synd.label} />
      {synd.error && (
        <DegradedNotice source="Syndicated-deal list" error={synd.error}>
          the picker cannot tell which deals are syndicated — the memoranda below are read for the active deal as-is
        </DegradedNotice>
      )}
      <Tabs active={tab} onChange={(k) => setTab(k as "deal" | "all")}
        tabs={[{ key: "deal", label: "This deal" }, { key: "all", label: `All open${inbox.data ? ` (${inbox.data.rows.length})` : ""}` }]} />
      {synd.loading ? <LoadingState label="Loading syndicated deals" /> : tab === "all" ? (
        <Card title="Open information memoranda" sub="Every syndicated deal's memoranda still in DRAFT or CIRCULATED. Click one to open it on its deal.">
          {inbox.data && inbox.data.failed > 0 && (
            <DegradedNotice source="Information memoranda" error={`${inbox.data.failed} deal(s) could not be read`}>
              the list may be incomplete
            </DegradedNotice>
          )}
          <DataTable<Im> id="synd-im-inbox" columns={inboxCols} rows={inbox.data?.rows ?? []} rowKey={(m) => String(m.id)}
            loading={inbox.loading && !inbox.data} error={inbox.error} onRowClick={openFromInbox}
            empty={<EmptyState glyph="◫" title="No open information memoranda" sub="Final and withdrawn memoranda stay on their deal's This deal tab." />} />
        </Card>
      ) : (
        <RequireDeal filter={synd.error ? undefined : synd.filter} filterLabel={synd.label}
          sub="Choose a syndicated deal in the Deal picker above. Set a deal's structure to SYNDICATION on Deal Structuring to make it one.">
          {(ref) => <ImBody key={ref} refId={ref} preselect={picked?.ref === ref ? picked.id : undefined} />}
        </RequireDeal>
      )}
    </div>
  );
}

function ImBody({ refId, preselect }: { refId: string; preselect?: number }) {
  const ctx = useApp();
  const { run } = useAction();
  const ims = useAsync<Im[]>(() => syndicationIm.list(refId), [refId]);
  const [selId, setSelId] = useState<number | null>(preselect ?? null);
  useEffect(() => { if (preselect != null) setSelId(preselect); }, [preselect]);
  const list = ims.data ?? [];
  // The deal's single IM auto-selects (contract §2.4).
  useEffect(() => { if (selId == null && list.length === 1) setSelId(list[0].id); }, [list, selId]);
  const selected = list.find((m) => m.id === selId) ?? null;

  const cols: Col<Im>[] = [
    { key: "imRef", header: "IM reference", nowrap: true, render: (m) => <span className="ref">{m.imRef}</span> },
    { key: "version", header: "Ver.", align: "right", render: (m) => `v${m.version}`, value: (m) => m.version },
    { key: "status", header: "Status", render: (m) => <StatusChip status={m.status} />, value: (m) => m.status },
    { key: "createdBy", header: "Created by", render: (m) => <span className="ref">{m.createdBy}</span> },
    { key: "finalisedBy", header: "Finalised by", render: (m) => (m.finalisedBy ? <span className="ref">{m.finalisedBy}</span> : "—") },
    { key: "createdAt", header: "Created", nowrap: true, render: (m) => fmt.dateTime(m.createdAt), value: (m) => m.createdAt ?? "" },
  ];

  return (
    <>
      <Card title="Information memoranda" sub={`${list.length} IM(s) for ${refId}`}
        right={
          <QuickCreate
            buttonLabel="+ New IM (DRAFT)"
            title="New information memorandum"
            sub="Starts as a DRAFT. Add sections, then circulate and finalise."
            fields={[{ name: "title", label: "Title", hint: "Optional — a default title is used if left blank." }]}
            submitLabel="Create draft"
            onSubmit={async (v) => {
              let failure: any = null;
              const created = await run(() => syndicationIm.create(refId, { title: v.title?.trim() || undefined }, ctx.actor), {
                success: (x: any) => `IM ${x.imRef} created (DRAFT)`, reload: ims.reload, onError: (e) => { failure = e; },
              });
              if (!created) throw failure ?? new Error("The IM was not created");
              setSelId(created.id);
            }}
          />
        }>
        <GovFlow lane="human" ai="DESK AUTHORS" human="NAMED HUMAN FINALISES" note="finaliser ≠ creator (SoD)" />
        <p className="muted small mt-8">
          A new IM is seeded with the standard sections, composed deterministically from the deal's own data (no model is
          called); the desk edits them before circulating. Participants and commitments come from <NavLink to="structuring">Deal Structuring</NavLink>; the syndicate book and fee
          waterfall are on <NavLink to="syndication">Syndication</NavLink>.
        </p>
        {ims.error && !ims.data ? (
          <ErrorState what="information memoranda" error={ims.error} status={ims.errorStatus} onRetry={ims.reload} />
        ) : (
          <DataTable id={`syndication-im-${refId}`} columns={cols} rows={list} rowKey={(m) => String(m.id)}
            loading={ims.loading && !ims.data}
            onRowClick={(m) => setSelId(m.id === selId ? null : m.id)}
            rowClassName={(m) => (m.id === selId ? "is-selected" : undefined)}
            empty={<EmptyState glyph="◫" title="No IM on this deal yet" sub="Start one with + New IM (DRAFT)." />} />
        )}
      </Card>

      {selected && <ImDetail key={selected.id} im={selected} onChange={ims.reload} />}
    </>
  );
}

/** Hoisted (contract §9.4): it no longer remounts on a save or a toast, so unsaved section text survives. */
function ImDetail({ im, onChange }: { im: Im; onChange: () => void }) {
  const ctx = useApp();
  const { run, busy, refusal, refusalKind } = useAction();
  const isDraft = im.status === "DRAFT";
  const editable = EDITABLE.has(im.status);
  const finaliseBlock = sodReason(ctx.actor, { maker: im.createdBy, rule: "FINALISER ≠ CREATOR", makerRole: "creator" });

  // Merge standard sections with any extra keys already stored on the IM.
  const extraKeys = Object.keys(im.sections ?? {}).filter((k) => !IM_SECTIONS.some((s) => s.key === sectionKey(k)));
  const allSections = [...IM_SECTIONS, ...extraKeys.map((k) => ({ key: k, label: humanize(k) }))];

  const circulate = () => run(() => syndicationIm.circulate(im.id, ctx.actor), { success: "IM circulated to invitees", reload: onChange });
  const finalise = () => run(() => syndicationIm.finalise(im.id, ctx.actor), {
    confirm: {
      title: `Finalise ${im.imRef}?`, confirmLabel: "Finalise IM",
      body: "Finalising locks this version of the memorandum as the one of record. You must differ from its creator.",
    },
    success: "IM finalised", reload: onChange,
  });
  const withdraw = () => run(() => syndicationIm.withdraw(im.id, ctx.actor), {
    confirm: {
      title: `Withdraw ${im.imRef}?`, tone: "danger", confirmLabel: "Withdraw IM",
      body: "A withdrawn IM can no longer be circulated or finalised.",
    },
    success: "IM withdrawn", reload: onChange,
  });

  return (
    <>
      <Card title={im.imRef}
        sub={`Created by ${im.createdBy} · ${fmt.dateTime(im.createdAt)}${im.finalisedBy ? ` · Finalised by ${im.finalisedBy}` : ""}`}
        right={<span className="row gap-6"><Badge kind="info">v{im.version}</Badge><StatusChip status={im.status} /><HumanBadge label="SoD · FINALISER ≠ CREATOR" /></span>}>
        <Notice kind="gate">
          Finalising the IM requires a named human who differs from its creator (enforced by the server). Sections can be edited
          while the IM is DRAFT or CIRCULATED; editing is locked once it is FINAL or WITHDRAWN.
        </Notice>
        {refusal && <RefusalNotice message={refusal} kind={refusalKind ?? undefined} rule="FINALISER ≠ CREATOR" />}
        <div className="row mt-8">
          {isDraft && <Button busy={busy} onClick={circulate}>Circulate</Button>}
          {im.status === "CIRCULATED" && (
            <GateButton allowed={!finaliseBlock} reason={finaliseBlock} busy={busy} onClick={finalise}>Finalise</GateButton>
          )}
          {(isDraft || im.status === "CIRCULATED") && <Button kind="danger" busy={busy} onClick={withdraw}>Withdraw</Button>}
        </div>
      </Card>

      <div className="grid cols-2">
        {allSections.map((s) => (
          <SectionEditor key={`${im.id}:${s.key}`} im={im} sectionKey={s.key} label={s.label} editable={editable} onSaved={onChange} />
        ))}
      </div>
    </>
  );
}

function SectionEditor({ im, sectionKey, label, editable, onSaved }: {
  im: Im; sectionKey: string; label: string; editable: boolean; onSaved: () => void;
}) {
  const ctx = useApp();
  const { run, busy } = useAction();
  const stored = im.sections?.[sectionKey] ?? "";
  const [content, setContent] = useState<string>(stored);
  const dirty = content !== stored;

  const save = () => run(() => syndicationIm.section(im.id, { key: sectionKey, content }, ctx.actor), {
    success: `Section “${label}” saved`, reload: onSaved,
  });

  return (
    <Card title={label}>
      {editable ? (
        <>
          <RichText value={content} onChange={setContent} rows={6} ariaLabel={`${label} content`}
            placeholder={`Draft the ${label.toLowerCase()} section…`} />
          <div className="row mt-8">
            <Button onClick={save} busy={busy} disabled={!dirty}>Save section</Button>
            {dirty && <span className="small muted">Unsaved changes</span>}
          </div>
        </>
      ) : (
        <MarkdownView md={stored} empty={<span className="muted">Not authored.</span>} />
      )}
    </Card>
  );
}
