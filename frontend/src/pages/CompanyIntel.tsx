/**
 * Company intelligence (F3) — counterparty-scoped.
 *
 *  - Company: the counterparty master, borrower profile, ownership graph, group, screening and news, external ratings,
 *    bureau, filings / charges / litigation (from the external data hub's MCA and LITIGATION domains: READ, NO RECORD,
 *    STALE or NOT STATED with the hub's reason), value chain and project
 *    milestones. Every section names the read it was quoted from; a section Helix does not hold is NOT STATED with
 *    the reason — never a 0, never an estimate.
 *  - Industry: the sector's line in the book's concentration view, the early-warning signals on its booked exposures,
 *    the book's peer cohort, the sector guide AI CAM accepted and the bank's own INDUSTRY_OUTLOOK notes (quoted verbatim).
 *  - Narrative: AI-drafted ONLY from the numbered facts (each cited), advisory; a named person other than the requester
 *    confirms or rejects it. Nothing here moves a figure, a rating or a status.
 */
import { useState } from "react";
import { companyIntel, fmt } from "../api";
import { useApp } from "../app-context";
import { sameActor } from "../authz";
import { CAPABILITY_CONTROLS } from "../screens";
import {
  Button, Card, DataTable, DeterministicBadge, EmptyState, GateButton, GovFlow, HumanBadge, KeyValue, Notice, PageHeader, Panel,
  ProvenanceBadge, RefusalNotice, RequireCounterparty, SafetyFlags, StatusChip, Tabs, ValueView, useAction,
  useAiCapability, useAsync,
} from "../ui";

const CAPABILITY = CAPABILITY_CONTROLS["companyintel.narrative"];
const RULE = "REVIEWER ≠ REQUESTER";

const SECTION_LABEL: Record<string, string> = { READ: "READ", NO_RECORD: "NO RECORD", STALE: "STALE", NOT_STATED: "NOT STATED" };

/** A gateway path a value was quoted from, as the section states it. */
function SourcePath({ path }: { path: string }) {
  return <span className="mono">{path}</span>;
}

/**
 * The provider and landing of a section read from the external data hub (D3), when it states one, with the landed
 * record's own path (`recordSource`): the section's `source` names the hub panel it was read through, which the
 * litigation section replaces with the borrower profile's path when the profile states a suit.
 */
function HubProvenance({ sec }: { sec?: any }) {
  if (!sec?.providerCode) return null;
  return (
    <KeyValue items={[["Provider", `${sec.providerName ?? sec.providerCode} (${sec.providerCode})`],
      ["Licence", sec.licenceReference ?? "Not stated"], ["Fetched", sec.fetchedAt ?? "Not stated"],
      ["Freshness", sec.freshness?.status ?? "Not stated"],
      ...(sec.recordSource ? [["Record read from", <SourcePath path={sec.recordSource} />] as [string, React.ReactNode]] : [])]} />
  );
}

/**
 * Litigation quotes up to three reads: the hub's court-registry record (HubProvenance), the borrower profile
 * (`profileSource`) and the news feed (the screening section's `newsSource`). Each value names its own; the registry's
 * reason is shown beside its status when the section reads the profile instead (the section's notice is then hidden).
 */
function LitigationSources({ lit, newsSource }: { lit: any; newsSource?: string | null }) {
  const items: [string, React.ReactNode][] = [
    ["Stated in the borrower profile", lit.statedInProfile ?? "—"],
  ];
  if (lit.profileSource) items.push(["Borrower profile read from", <SourcePath path={lit.profileSource} />]);
  const registry = SECTION_LABEL[lit.registry] ?? "Not stated";
  items.push(["Court registry", lit.status === "READ" && lit.registry !== "READ" && lit.registryReason
    ? `${registry}: ${lit.registryReason}` : registry]);
  if ((lit.newsSignals ?? []).length > 0 && newsSource) items.push(["News signals read from", <SourcePath path={newsSource} />]);
  return <KeyValue items={items} />;
}

function Section({ title, sec, children }: { title: string; sec?: any; children?: React.ReactNode }) {
  if (!sec) return null;
  return (
    <Panel title={title} right={<StatusChip status={sec.status} label={SECTION_LABEL[sec.status] ?? "NOT STATED"} />}>
      <div className="stack">
        {sec.status !== "READ" && sec.reason && <Notice kind="info">{sec.reason}</Notice>}
        {sec.status !== "NOT_STATED" && children}
        {sec.source && <span className="muted small">Read from <span className="mono">{sec.source}</span></span>}
      </div>
    </Panel>
  );
}

/* ------------------------------------------------------------------ company */

function CompanyTab({ p }: { p: any }) {
  const own = p.ownership ?? {};
  const scr = p.screening ?? {};
  const vc = p.valueChain ?? {};
  const scf = vc.supplyChainProgrammes ?? {};
  const proj = p.projects ?? {};
  return (
    <div className="stack">
      <Section title="Company master" sec={p.company}><ValueView value={p.company?.facts} /></Section>
      <Section title="Borrower profile" sec={p.profile}><ValueView value={p.profile?.facts} /></Section>
      <Section title="Ownership" sec={own}>
        <DataTable id="ci-ubo" minimal rows={own.nodes ?? []} rowKey={(n: any, i?: number) => `${n.name}-${i}`}
          columns={[
            { key: "name", header: "Name" },
            { key: "nodeType", header: "Type", render: (n: any) => String(n.nodeType ?? "").toLowerCase() },
            { key: "effectiveOwnership", header: "Effective ownership", align: "right",
              render: (n: any) => n.effectiveOwnership == null ? <span className="muted">Not stated</span> : `${Math.round(n.effectiveOwnership * 10000) / 100}%` },
            { key: "ubo", header: "UBO", render: (n: any) => n.ubo ? <StatusChip status="VERIFIED" label="UBO" /> : <span className="muted">—</span> },
            { key: "country", header: "Country", render: (n: any) => n.country ?? "—" },
          ]} empty={<span className="muted">No ownership node.</span>} />
        {own.uboThresholdPct != null && <span className="muted small">UBO threshold {own.uboThresholdPct}% ({own.uboThresholdSource})</span>}
      </Section>
      {own.status !== "READ" && (own.shareholding || own.keyPersons) && (
        <Panel title="Shareholding and key persons (borrower profile)"><ValueView value={{ shareholding: own.shareholding, keyPersons: own.keyPersons }} /></Panel>
      )}
      <Section title="Group" sec={p.group}>
        <KeyValue items={[["Group", `${p.group?.group?.name ?? "—"} (${p.group?.group?.reference ?? "—"})`]]} />
        {p.group?.exposure ? <ValueView value={p.group.exposure} /> : <Notice kind="info">Group exposure not stated{p.group?.exposureReason ? `: ${p.group.exposureReason}` : ""}.</Notice>}
      </Section>
      <Section title="Screening and adverse media" sec={scr}>
        <DataTable id="ci-screening" minimal rows={scr.hits ?? []} rowKey={(h: any, i?: number) => String(h.id ?? i)}
          columns={[
            { key: "listSource", header: "List" },
            { key: "matchedName", header: "Matched name" },
            { key: "severity", header: "Severity", render: (h: any) => <StatusChip status={h.severity} /> },
            { key: "disposition", header: "Disposition", render: (h: any) => h.disposition ? <StatusChip status={h.disposition} /> : <StatusChip status="OPEN" label="NOT DISPOSITIONED" /> },
          ]} empty={<span className="muted">{scr.note ?? "No hit."}</span>} />
        <KeyValue items={[["Adverse-media flag", scr.adverseMediaFlag == null ? "Not stated" : scr.adverseMediaFlag ? "yes" : "no"]]} />
        {scr.news ? (
          <DataTable id="ci-news" minimal rows={scr.news} rowKey={(n: any, i?: number) => `${n.headline}-${i}`}
            columns={[
              { key: "publishedOn", header: "Published", nowrap: true },
              { key: "headline", header: "Headline" },
              { key: "category", header: "Category", render: (n: any) => String(n.category ?? "").toLowerCase() },
              { key: "reviewStatus", header: "Review", render: (n: any) => <StatusChip status={n.reviewStatus} /> },
              { key: "simulated", header: "", render: (n: any) => n.simulated ? <StatusChip status="WARNING" label="SIMULATED FEED" /> : null },
            ]} empty={<span className="muted">No news signal held.</span>} />
        ) : <Notice kind="info">News: {scr.newsReason}</Notice>}
      </Section>
      <Section title="External ratings" sec={p.externalRatings}>
        <DataTable id="ci-ratings" minimal rows={p.externalRatings?.ratings ?? []} rowKey={(r: any, i?: number) => `${r.agencyCode}-${i}`}
          columns={[
            { key: "agencyName", header: "Agency" },
            { key: "agencyScaleValue", header: "Rating" },
            { key: "outlook", header: "Outlook", render: (r: any) => r.outlook ?? "—" },
            { key: "ratingAsOf", header: "As of", nowrap: true },
            { key: "acceptanceStatus", header: "Accepted", render: (r: any) => <StatusChip status={r.acceptanceStatus} /> },
            { key: "internalEquivalentGrade", header: "Internal equivalent", render: (r: any) => r.internalEquivalentGrade ?? <span className="muted">{String(r.equivalenceStatus ?? "").toLowerCase() || "—"}</span> },
          ]} />
      </Section>
      <Section title="Credit bureau" sec={p.bureau}><ValueView value={p.bureau?.facts} /></Section>
      <Section title="Filings" sec={p.filings}><HubProvenance sec={p.filings} /><ValueView value={p.filings?.company} /></Section>
      <Section title="Charges" sec={p.charges}><HubProvenance sec={p.charges} /><ValueView value={{ summary: p.charges?.summary, charges: p.charges?.charges }} /></Section>
      <Section title="Litigation" sec={p.litigation}>
        <LitigationSources lit={p.litigation ?? {}} newsSource={scr.newsSource} />
        <HubProvenance sec={p.litigation} />
        {p.litigation?.cases && <ValueView value={{ summary: p.litigation.summary, cases: p.litigation.cases }} />}
        {(p.litigation?.newsSignals ?? []).length > 0 && <ValueView value={p.litigation.newsSignals} />}
      </Section>
      <Section title="Value chain · named in the profile" sec={vc.named}>
        <KeyValue items={[["Key customers", (vc.named?.keyCustomers ?? []).join(", ") || "—"], ["Key suppliers", (vc.named?.keySuppliers ?? []).join(", ") || "—"],
          ["Share of revenue", "Not stated"]]} />
        <span className="muted small">{vc.named?.shareNote}</span>
      </Section>
      <Section title="Value chain · supply-chain programmes" sec={scf}>
        {(scf.asAnchor ?? []).map((m: any) => (
          <Panel key={m.scfRef} title={`${m.scfRef} · anchor · ${String(m.relation ?? "").toLowerCase()}`} right={<StatusChip status={m.status} />}>
            <DataTable id={`ci-scf-${m.scfRef}`} minimal rows={m.spokes ?? []} rowKey={(s: any, i?: number) => `${s.spokeRef}-${i}`}
              columns={[
                { key: "spokeName", header: "Spoke" },
                { key: "requestedAmount", header: "Requested", align: "right", render: (s: any) => s.requestedAmount == null ? "Not stated" : fmt.money(s.requestedAmount, m.currency) },
                { key: "shareOfProgramLimitPct", header: "Share of programme limit", align: "right", render: (s: any) => s.shareOfProgramLimitPct == null ? "Not stated" : `${s.shareOfProgramLimitPct}%` },
                { key: "eligibilityResult", header: "Eligibility", render: (s: any) => <StatusChip status={s.eligibilityResult} /> },
              ]} />
            <span className="muted small">{m.concentrationBasis}</span>
          </Panel>
        ))}
        {(scf.asSpoke ?? []).map((m: any) => (
          <KeyValue key={m.scfRef} items={[[`${m.scfRef}`, `${String(m.relation).toLowerCase()} ${m.anchorName} (${m.anchorRef})`]]} />
        ))}
      </Section>
      <Section title="Projects (project-finance milestones)" sec={proj}>
        {(proj.projects ?? []).map((pr: any) => (
          <Panel key={pr.applicationReference} title={pr.applicationReference}>
            <DataTable id={`ci-pf-${pr.applicationReference}`} minimal rows={pr.milestones ?? []} rowKey={(m: any) => `${m.facilityRef}-${m.sequence}`}
              columns={[
                { key: "sequence", header: "#", align: "right" },
                { key: "name", header: "Milestone" },
                { key: "plannedAmount", header: "Planned", align: "right", render: (m: any) => fmt.money(Number(m.plannedAmount), m.currency) },
                { key: "plannedDate", header: "Planned date", nowrap: true },
                { key: "status", header: "Status", render: (m: any) => <StatusChip status={m.status} /> },
                { key: "time", header: "Time", render: (m: any) => m.certifiedDaysAfterPlan != null ? `certified ${m.certifiedDaysAfterPlan} days after plan`
                  : m.overdueDays != null ? <StatusChip status="OVERDUE" label={`${m.overdueDays} DAYS OVERDUE`} /> : "—" },
              ]} />
            <KeyValue items={[["Certified share of planned amounts", <ValueView value={pr.financialProgress} compact />],
              ["Physical progress", "Not stated"], ["Cost overrun", "Not stated"]]} />
            <span className="muted small">{pr.financialProgressBasis} {pr.lieReportNote}</span>
          </Panel>
        ))}
      </Section>
      <Section title="Decision memory (within your scope)" sec={p.decisionMemory}>
        <DataTable id="ci-memory" minimal rows={p.decisionMemory?.results ?? []} rowKey={(r: any) => r.entryKey}
          columns={[
            { key: "decidedAt", header: "Decided", nowrap: true, render: (r: any) => String(r.decidedAt ?? "").slice(0, 10) || "—" },
            { key: "outcome", header: "Outcome", render: (r: any) => <StatusChip status={r.outcome} /> },
            { key: "applicationReference", header: "Deal", render: (r: any) => r.applicationReference ?? "—" },
            { key: "authority", header: "Authority", render: (r: any) => String(r.authority ?? "").toLowerCase() || "—" },
          ]} empty={<span className="muted">No past decision in your scope.</span>} />
      </Section>
    </div>
  );
}

/* ------------------------------------------------------------------ industry */

function IndustryTab({ sector, jurisdiction, segment }: { sector?: string; jurisdiction?: string; segment?: string }) {
  const { actor } = useApp();
  const ind = useAsync<any>(() => sector ? companyIntel.industry(sector, jurisdiction, segment, actor) : Promise.resolve(null), [sector, jurisdiction, segment, actor]);
  if (!sector) return <EmptyState title="No sector stated" sub="The counterparty states no sector, so there is no industry view." />;
  const d = ind.data;
  return (
    <div className="stack">
      {ind.error && <RefusalNotice message={ind.error} />}
      {d && (
        <>
          <Section title={`Book concentration · ${d.sector}`} sec={d.bookConcentration}>
            <KeyValue items={[
              ["Exposure", d.bookConcentration?.line?.exposure == null ? "Not stated" : fmt.money(d.bookConcentration.line.exposure, d.bookConcentration.currency)],
              ["Share of the book", d.bookConcentration?.line?.share == null ? "Not stated" : `${Math.round(d.bookConcentration.line.share * 10000) / 100}%`],
              ["Band", <StatusChip status={d.bookConcentration?.line?.band} />],
              ["Basis", `${d.bookConcentration?.basis ?? "—"} (${d.bookConcentration?.currency ?? "—"}, ${d.bookConcentration?.currencySource ?? "—"})`],
            ]} />
          </Section>
          <Section title="Early-warning signals in the sector" sec={d.ews}>
            <KeyValue items={[["Booked exposures", d.ews?.bookedExposures], ["EAD per currency", <ValueView value={d.ews?.exposureByCurrency} compact />],
              ["Signals by severity", <ValueView value={d.ews?.signalsBySeverity} compact />], ["Signals by type", <ValueView value={d.ews?.signalsByType} compact />]]} />
            <span className="muted small">{d.ews?.exposureBasis} {d.ews?.basis}</span>
          </Section>
          <Section title="The book's peer cohort" sec={d.bookPeers}>
            <KeyValue items={[["Cohort size", d.bookPeers?.cohortSize], ["Grade mix", <ValueView value={d.bookPeers?.gradeMix} compact />]]} />
            <ValueView value={d.bookPeers?.metrics} />
          </Section>
          <Section title="Sector guide accepted in AI CAM" sec={d.aiCamGuide}>
            {(d.aiCamGuide?.guides ?? []).map((g: any) => (
              <Panel key={g.guideId} title={`${g.name} · v${g.versionNo}`} right={<StatusChip status="ACCEPTED" />}>
                {g.overview && <p>{g.overview}</p>}
                {(g.sections ?? []).map((s: any) => <KeyValue key={s.code} items={[[s.name, s.text]]} />)}
              </Panel>
            ))}
            <span className="muted small">{d.aiCamGuide?.note}</span>
          </Section>
          <Section title="Industry outlook notes" sec={d.industryOutlook}>
            {(d.industryOutlook?.notes ?? []).map((n: any) => (
              <Panel key={`${n.scope}-${n.noteCode}`} title={n.headline}
                right={<>{n.reviewOverdue && <StatusChip status="OVERDUE" label="REVIEW OVERDUE" />} <StatusChip status={n.outlook} /></>}>
                <ProvenanceBadge modelDrafted={n.modelDrafted} engineLabel="AUTHORED NOTE · QUOTED VERBATIM" />
                <p>{n.text}</p>
                <KeyValue items={[["Source", n.source], ["Source date", n.sourceDate], ["Scope", n.scope], ["Review by", n.reviewBy ?? "Not stated"]]} />
              </Panel>
            ))}
          </Section>
          {(d.industryOutlook?.held ?? []).map((h: any) => (
            <Notice key={`${h.scope}-${h.noteCode}`} kind="warn">Note {h.noteCode} ({h.scope}) is held and not quoted: {(h.problems ?? []).join("; ")}</Notice>
          ))}
          <Section title="AI CAM peer figures from signed memos" sec={d.aiCamPeers} />
        </>
      )}
    </div>
  );
}

/* ------------------------------------------------------------------ narrative */

function NarrativeTab({ cpRef }: { cpRef: string }) {
  const { actor } = useApp();
  const aiOn = useAiCapability(CAPABILITY);
  const { run, busy, refusal } = useAction();
  const list = useAsync<any[]>(() => companyIntel.narratives(cpRef, actor), [cpRef, actor]);
  const [shown, setShown] = useState<any | null>(null);
  const n = shown ?? (list.data ?? [])[0];
  const mine = n && sameActor(actor, n.requestedBy);
  const sod = n ? `You (${actor}) requested narrative ${n.id}; a different person reviews it (SoD · ${RULE})` : "";
  return (
    <div className="stack">
      <Card title="Company narrative" sub="Drafted only from the numbered facts Helix holds; every sentence cites its fact, or it abstains."
        right={<HumanBadge label={`SoD · ${RULE}`} />}>
        <span className="row">
          <Button busy={busy} onClick={() => run(() => companyIntel.narrative(cpRef, true, actor), { onDone: (r) => { setShown(r); list.reload(); } })}>Draft a narrative</Button>
          {!aiOn && <span className="muted small">AI suggestions are off: the facts are shown with their sources and no drafted prose.</span>}
        </span>
        {refusal && <RefusalNotice message={refusal} />}
      </Card>
      {n && (
        <Card title={`Narrative ${n.id} · ${n.mode}`} sub={n.statement} right={<span className="row gap-6">
          {n.mode === "DRAFTED" ? <ProvenanceBadge modelDrafted={n.llmDrafted} aiLabel="AI · DRAFTED FROM CITED FACTS" /> : <DeterministicBadge label="FACTS · NO DRAFTED PROSE" />}
          <StatusChip status={n.status} /></span>}>
          <div className="stack">
            <GovFlow modelDrafted={n.llmDrafted} ai="AI DRAFTS FROM CITED FACTS" human="A SECOND PERSON CONFIRMS" />
            <Notice kind={n.mode === "ABSTAINED" ? "warn" : "info"}>{n.modeLabel}</Notice>
            <SafetyFlags safety={n.promptSafety} />
            {(n.narrative ?? []).map((s: any, i: number) => (
              <div key={i} className="stack"><span>{s.text}</span>
                <span className="row gap-6">{(s.citations ?? []).map((c: any, j: number) => <span key={j} className="badge" title={c.quote}>[{c.marker}] {c.label}</span>)}</span>
              </div>
            ))}
            <DataTable id="ci-facts" minimal rows={n.facts ?? []} rowKey={(f: any) => f.marker}
              columns={[
                { key: "marker", header: "", render: (f: any) => <span className="mono">{f.marker}</span> },
                { key: "label", header: "Fact" },
                { key: "quote", header: "Text", render: (f: any) => <span className="small">{f.quote}</span> },
                { key: "source", header: "Read from", render: (f: any) => <span className="mono small">{f.source ?? "—"}</span> },
              ]} />
            {n.status === "DRAFT" && (
              <span className="row">
                <GateButton allowed={!mine} reason={sod} busy={busy} consequence="the narrative is marked confirmed; no figure, rating or status moves"
                  onClick={() => run((i) => companyIntel.review(n.id, "CONFIRM", String(i?.note ?? ""), actor), {
                    confirm: { title: `Confirm narrative ${n.id}`, confirmLabel: "Confirm", fields: [{ name: "note", label: "Note", kind: "textarea" }] },
                    success: "Confirmed", onDone: (r) => { setShown(r); list.reload(); } })}>Confirm</GateButton>
                <GateButton kind="danger" allowed={!mine} reason={sod} busy={busy}
                  onClick={() => run((i) => companyIntel.review(n.id, "REJECT", String(i?.note ?? ""), actor), {
                    confirm: { title: `Reject narrative ${n.id}`, confirmLabel: "Reject", tone: "danger", fields: [{ name: "note", label: "Reason", kind: "textarea", required: true }] },
                    success: "Rejected", onDone: (r) => { setShown(r); list.reload(); } })}>Reject</GateButton>
              </span>
            )}
            {n.reviewedBy && <KeyValue items={[["Reviewed", `${n.status} by ${n.reviewedBy} at ${n.reviewedAt}${n.reviewNote ? ` — ${n.reviewNote}` : ""}`]]} />}
          </div>
        </Card>
      )}
      <Card title="Earlier narratives">
        <DataTable id="ci-narratives" minimal rows={list.data ?? []} loading={list.loading} error={list.error} rowKey={(x: any) => String(x.id)}
          columns={[
            { key: "requestedAt", header: "Requested", nowrap: true },
            { key: "requestedBy", header: "By" },
            { key: "mode", header: "Mode", render: (x: any) => <StatusChip status={x.mode} /> },
            { key: "status", header: "Status", render: (x: any) => <StatusChip status={x.status} /> },
            { key: "show", header: "", sortable: false, csv: false, render: (x: any) => <Button size="sm" kind="ghost" onClick={() => setShown(x)}>Show</Button> },
          ]} empty={<span className="muted">No narrative yet.</span>} />
      </Card>
    </div>
  );
}

/* ------------------------------------------------------------------ page */

function Body({ cpRef }: { cpRef: string }) {
  const { actor } = useApp();
  const [tab, setTab] = useState("company");
  const p = useAsync<any>(() => companyIntel.profile(cpRef, actor), [cpRef, actor]);
  return (
    <div className="stack">
      {p.error && <RefusalNotice message={p.error} />}
      {p.data && <Notice kind="info">{p.data.statement}</Notice>}
      <Tabs tabs={[{ key: "company", label: "Company" }, { key: "industry", label: "Industry" }, { key: "narrative", label: "Narrative" }]}
        active={tab} onChange={setTab} />
      {tab === "company" && p.data && <CompanyTab p={p.data} />}
      {tab === "industry" && p.data && <IndustryTab sector={p.data.sector} jurisdiction={p.data.jurisdiction} segment={p.data.segment} />}
      {tab === "narrative" && <NarrativeTab cpRef={cpRef} />}
    </div>
  );
}

export default function CompanyIntel() {
  return (
    <div className="grid">
      <PageHeader lanes={["ai", "human", "det"]} context="counterparty" aiCapability={CAPABILITY} />
      <RequireCounterparty sub="Choose the counterparty whose company and industry view you want, or open a deal to use its counterparty.">
        {(cpRef, cp) => <Body key={String(cp?.reference ?? cpRef)} cpRef={String(cp?.reference ?? cpRef)} />}
      </RequireCounterparty>
    </div>
  );
}
