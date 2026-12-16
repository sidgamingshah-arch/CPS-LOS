/**
 * Borrower Groups — the borrower-group workspace (contract §1, §2.4 record-scoped screen).
 *
 *  • Group identification: a deterministic name / identifier / RM / sector matcher suggests the
 *    parent group and ungrouped siblings; a configured model may only append a sentence of rationale
 *    (the suggestion's own `llmDrafted`). A named human still tags.
 *  • Group insights: an exposure-weighted rollup of every tagged member's figures of record, quoted
 *    verbatim. Aggregates, concentrations and callouts are deterministic; only the narrative can be
 *    a model's (`narrativeLlmDrafted`).
 *  • Combined credit proposal: one advisory, versioned rollup across the members' proposals. There
 *    is no group sign-off endpoint — the decision is taken per member deal.
 *
 * Member-level grades, capital and pricing are never mutated here.
 */
import { useMemo, useState } from "react";
import { fmt, groups as groupsApi, initiation } from "../api";
import { useApp } from "../app-context";
import {
  AsyncState, Badge, Button, Card, CodeSelect, type Col, DataTable, DeterministicBadge, DocumentFrame, EmptyState,
  EntityPicker, ErrorState, Field, GateButton, GovFlow, GradeBadge, humanize, KeyValue, MarkdownView, Modal, NavLink,
  Notice, PageHeader, Panel, ProvenanceBadge, RefusalNotice, reloadCounterparties, Select, Stat, StatGrid, StatusChip, SubjectLink,
  Unchanged, useAction, useAiCapability, useAsync, useCounterparties, useCounterparty, useFocus,
} from "../ui";
import { useRmDirectory } from "./onboarding-shared";

const CAPABILITY = "group-suggest";

type CreateInit = { tagId?: number; tagLabel?: string; defaultName?: string };

export default function Groups() {
  const groupsQ = useAsync<any[]>(() => initiation.listGroups(), []);
  const { cp } = useCounterparty();
  // The group a human chose here (picker, a `group:<ref>` focus, or a group just created / tagged).
  // Until one is chosen, the active counterparty's own group is shown — never the first in the list.
  const [picked, setPicked] = useState("");
  const focused = useFocus("group", (v) => setPicked(v));
  const [creating, setCreating] = useState<CreateInit | null>(null);

  const groupList: any[] = groupsQ.data ?? [];
  const cpGroup = cp?.groupId != null ? groupList.find((g) => g.id === cp.groupId) : undefined;
  const selectedRef = picked || cpGroup?.reference || "";
  const selected = groupList.find((g) => g.reference === selectedRef);
  const focusMissing = !!focused && picked === focused && !groupsQ.loading && !selected;

  const items = useMemo(() => groupList.map((g) => ({
    id: String(g.reference), label: String(g.name ?? g.reference), sublabel: g.reference,
    meta: [g.groupRmId ? `RM ${g.groupRmId}` : "", g.multiCountry ? "multi-country" : ""].filter(Boolean).join(" · ") || undefined,
  })), [groupList]);

  const afterWrite = (ref?: string) => {
    groupsQ.reload();
    reloadCounterparties();
    if (ref) setPicked(ref);
  };

  const context = (
    <div className="deal-bar-row">
      <EntityPicker label="Borrower group" items={items} value={selected?.reference ?? null} onChange={setPicked}
        loading={groupsQ.loading} placeholder="Select a borrower group" className="deal-bar-picker" />
      {selected && (
        <div className="deal-bar-facts">
          <span className="ref">{selected.reference}</span>
          {selected.groupRmId && <span className="small muted">RM {selected.groupRmId}</span>}
          {selected.country && <span className="small muted">{selected.country}</span>}
          {selected.multiCountry && <Badge kind="info">MULTI-COUNTRY</Badge>}
          {!picked && cpGroup && cp && (
            <span className="small muted">group of <span className="ref">{cp.reference}</span></span>
          )}
        </div>
      )}
      {selected && (
        <div className="deal-bar-links">
          <NavLink kind="chip" to="globalcashflow" opts={{ focus: `group:${selected.reference}` }}>Global Cash-flow</NavLink>
        </div>
      )}
    </div>
  );

  return (
    <div className="grid">
      <PageHeader
        lanes={["ai", "human", "det"]}
        aiCapability={CAPABILITY}
        context={context}
        actions={<Button onClick={() => setCreating({})}>+ New group</Button>}
      />

      {groupsQ.error && <ErrorState what="borrower groups" error={groupsQ.error} status={groupsQ.errorStatus} onRetry={groupsQ.reload} />}
      {focusMissing && <Notice kind="warn">Record {focused} not found</Notice>}

      {!selected && !groupsQ.loading && !groupsQ.error && (
        <Card>
          {groupList.length === 0 ? (
            <EmptyState glyph="◌" title="No borrower groups yet"
              sub="Create one with + New group. Once counterparties are tagged, their figures roll up here for the combined credit proposal."
              action={<Button kind="subtle" onClick={() => setCreating({})}>+ New group</Button>} />
          ) : (
            <EmptyState glyph="◌" title="Pick a borrower group"
              sub="Choose a group in the Borrower group picker above, or identify a counterparty's group below." />
          )}
        </Card>
      )}

      <IdentificationCard groupList={groupList} onTagged={afterWrite} onCreateNew={setCreating} />

      {selected && <GroupInsightsCard key={`gi-${selected.reference}`} groupRef={selected.reference} />}
      {selected && <CombinedProposalCard key={`cp-${selected.reference}`} groupRef={selected.reference} />}

      {creating && (
        <CreateGroupModal
          init={creating}
          onClose={() => setCreating(null)}
          onCreated={(g) => { setCreating(null); afterWrite(g.reference); }}
        />
      )}
    </div>
  );
}

/* ---------------------------------------------------------------- group identification */

function IdentificationCard({ groupList, onTagged, onCreateNew }: {
  groupList: any[]; onTagged: (ref?: string) => void; onCreateNew: (init: CreateInit) => void;
}) {
  const { actor } = useApp();
  const aiOn = useAiCapability(CAPABILITY);
  const { counterparties, loading: cpLoading, error: cpError } = useCounterparties();
  const { cp } = useCounterparty();
  const { run, busy } = useAction();
  // The counterparty under identification: a human's pick, else the active counterparty.
  const [pick, setPick] = useState("");
  const subjectId = pick || (cp?.id != null ? String(cp.id) : "");
  const subject = counterparties.find((c: any) => String(c.id) === subjectId);
  const [result, setResult] = useState<{ forId: string; data: any } | null>(null);
  const suggestion = result && result.forId === subjectId ? result.data : null;

  const groupRefById = useMemo(() => new Map(groupList.map((g: any) => [g.id, g.reference])), [groupList]);
  const options = counterparties.map((c: any) => ({
    code: String(c.id),
    label: `${c.reference} · ${c.legalName}${c.groupId != null ? ` · group ${groupRefById.get(c.groupId) ?? `#${c.groupId}`}` : ""}`,
  }));
  const subjectLabel = subject ? `${subject.legalName} (${subject.reference})` : "this counterparty";

  const suggest = () => run(() => initiation.suggestGroup(Number(subjectId), actor), {
    success: (s: any) => `Recommendation: ${humanize(String(s?.recommendation ?? ""))} · top score ${(s?.topScore ?? 0).toFixed(3)}`,
    onDone: (s: any) => setResult({ forId: subjectId, data: s }),
  });
  const tag = (g: any) => run(() => initiation.tagToGroup(Number(subjectId), g.groupId, actor), {
    confirm: {
      title: `Tag ${subjectLabel} to ${g.name}?`,
      body: "Tagging is a named-human write, recorded under your name. The match score is advisory; no member figure moves.",
      confirmLabel: "Tag to group",
    },
    success: `Tagged to ${g.reference}`,
    onDone: () => { setResult(null); onTagged(g.reference); },
  });

  const matchCols: Col<any>[] = [
    {
      key: "name", header: "Group", value: (g) => g.name ?? "",
      render: (g) => <span><b>{g.name}</b> <SubjectLink type="Group" id={g.reference} /></span>,
    },
    { key: "groupRm", header: "Group RM", render: (g) => g.groupRm ?? "—" },
    { key: "memberCount", header: "Members", align: "right", value: (g) => g.memberCount ?? 0, render: (g) => g.memberCount ?? 0 },
    { key: "score", header: "Score", align: "right", nowrap: true, value: (g) => g.score ?? 0, render: (g) => (g.score ?? 0).toFixed(3) },
    { key: "signals", header: "Signals", value: (g) => (g.signals ?? []).join(" · "), render: (g) => <span className="small muted">{(g.signals ?? []).join(" · ") || "—"}</span> },
    {
      key: "act", header: "Human gate", sortable: false, filterable: false, csv: false,
      render: (g) => <Button size="sm" kind="subtle" busy={busy} onClick={() => tag(g)}>Tag to this group</Button>,
    },
  ];
  const siblingCols: Col<any>[] = [
    {
      key: "legalName", header: "Counterparty", value: (s) => s.legalName ?? "",
      render: (s) => <span><b>{s.legalName}</b> <SubjectLink type="Counterparty" id={s.reference} /></span>,
    },
    { key: "country", header: "Country", render: (s) => s.country ?? "—" },
    { key: "sector", header: "Sector", render: (s) => s.sector ?? "—" },
    { key: "score", header: "Score", align: "right", nowrap: true, value: (s) => s.score ?? 0, render: (s) => (s.score ?? 0).toFixed(3) },
    { key: "signals", header: "Signals", value: (s) => (s.signals ?? []).join(" · "), render: (s) => <span className="small muted">{(s.signals ?? []).join(" · ") || "—"}</span> },
  ];

  return (
    <Card
      title="Group identification"
      sub="Suggests the parent group and ungrouped siblings from name, identifier, RM and sector similarity. A human still tags."
      right={
        /* The candidates, every similarity score, the recommendation and topScore are DETERMINISTIC
           name/identifier/RM/sector fuzziness on both branches; a configured model only appends one
           sentence of rationale to a candidate's signals. So the lane follows the suggestion's own
           published llmDrafted, and before a suggestion exists it names the matcher. */
        <GovFlow
          lane="det"
          modelDrafted={suggestion ? suggestion.llmDrafted : undefined}
          ai="MATCHER SUGGESTS"
          aiLabel="AI RATIONALE · MATCHER SUGGESTS"
          human="HUMAN TAGS"
          note="reasoning shown per candidate"
        />
      }
    >
      <div className="form-grid">
        <Field label="Counterparty" hint={!pick && cp ? "The active counterparty — pick another to identify its group." : undefined}>
          <Select value={subjectId} onChange={(v) => setPick(v)} placeholder={cpLoading ? "Loading counterparties…" : "Select a counterparty"}
            options={options} autoSingle={false} ariaLabel="Counterparty to identify" />
        </Field>
      </div>
      {cpError && <ErrorState what="counterparties" error={cpError} />}
      <div className="row mt-8">
        <GateButton allowed={aiOn && !!subjectId} busy={busy} onClick={suggest}
          reason={!aiOn ? `AI capability ${CAPABILITY} is switched off — see AI Governance` : "Pick a counterparty first"}>
          Suggest group
        </GateButton>
        {!aiOn && <NavLink kind="chip" to="governance" opts={{ focus: `capability:${CAPABILITY}` }}>AI Governance</NavLink>}
      </div>

      {suggestion && (
        <div className="stack mt-12">
          <div className="row">
            <ProvenanceBadge modelDrafted={suggestion.llmDrafted}
              aiLabel="AI RATIONALE · advisory" engineLabel="DETERMINISTIC MATCH · advisory" />
            <StatusChip status={suggestion.recommendation} />
          </div>
          <StatGrid>
            <Stat label="Top score" value={(suggestion.topScore ?? 0).toFixed(3)} />
            <Stat label="Group matches" value={(suggestion.groupMatches ?? []).length} />
            <Stat label="Ungrouped siblings" value={(suggestion.ungroupedSiblings ?? []).length} />
          </StatGrid>
          {suggestion.currentGroupReference && (
            <Notice kind="info">
              {subjectLabel} is already tagged to <SubjectLink type="Group" id={suggestion.currentGroupReference} />.
            </Notice>
          )}

          {suggestion.recommendation === "CREATE_NEW_GROUP" && (
            <Notice kind="gate" lane="human" laneLabel="HUMAN CONFIRMS">
              <div className="row">
                <span className="grow">No existing group is a strong match. Create a new group and tag this counterparty in one step.</span>
                <Button kind="subtle" size="sm" onClick={() => onCreateNew({
                  tagId: Number(subjectId), tagLabel: subjectLabel, defaultName: deriveGroupName(suggestion.subjectLegalName),
                })}>Create group and tag</Button>
              </div>
            </Notice>
          )}

          <Panel title="Existing-group matches">
            <DataTable minimal id="groups-ident-matches" columns={matchCols} rows={suggestion.groupMatches ?? []}
              rowKey={(g: any) => String(g.groupId)}
              empty={<EmptyState glyph="◌" title="No existing group matched above the floor" />} />
          </Panel>
          <Panel title="Ungrouped sibling counterparties">
            <DataTable minimal id="groups-ident-siblings" columns={siblingCols} rows={suggestion.ungroupedSiblings ?? []}
              rowKey={(s: any) => String(s.counterpartyId)}
              empty={<EmptyState glyph="◌" title="No ungrouped sibling candidates" />} />
          </Panel>
        </div>
      )}
    </Card>
  );
}

/* ---------------------------------------------------------------- group insights */

function GroupInsightsCard({ groupRef }: { groupRef: string }) {
  const { actor } = useApp();
  const insights = useAsync<any>(() => groupsApi.insights(groupRef, actor), [groupRef]);
  const gi = insights.data;

  const memberCols: Col<any>[] = [
    {
      key: "counterpartyName", header: "Counterparty", value: (m) => m.counterpartyName ?? "",
      render: (m) => (
        <span>
          <b>{m.counterpartyName}</b>
          <div><SubjectLink type="Counterparty" id={m.counterpartyRef} /></div>
        </span>
      ),
    },
    { key: "segment", header: "Segment", render: (m) => m.segment ?? "—" },
    {
      key: "latestApplicationReference", header: "Deal", value: (m) => m.latestApplicationReference ?? "",
      render: (m) => m.latestApplicationReference ? (
        <span>
          <SubjectLink type="Application" id={m.latestApplicationReference} deal={m.latestApplicationReference} />
          {m.applicationStatus && <div><StatusChip status={m.applicationStatus} /></div>}
          {/* Each member is decided on its own deal: these carry the member's deal, never the active one. */}
          <div className="row gap-6 small">
            <NavLink to="creditproposal" deal={m.latestApplicationReference}>Credit Proposal</NavLink>
            <NavLink to="committee" deal={m.latestApplicationReference}>Committee Room</NavLink>
          </div>
        </span>
      ) : <span className="muted">—</span>,
    },
    {
      key: "finalGrade", header: "Grade of record", value: (m) => m.finalGrade ?? "",
      render: (m) => m.finalGrade ? (
        <span className="row gap-6">
          <GradeBadge grade={m.finalGrade} />
          <Unchanged />
          {m.ratingOverridden && <Badge kind="info">OVERRIDE</Badge>}
        </span>
      ) : <span className="muted">—</span>,
    },
    {
      key: "exposure", header: "Exposure", align: "right", nowrap: true, value: (m) => m.exposure ?? 0,
      render: (m) => m.exposure == null ? "—" : m.currency ? fmt.money(m.exposure, m.currency) : <span title="Currency not stated">{m.exposure}</span>,
    },
    { key: "raroc", header: "RAROC", align: "right", nowrap: true, value: (m) => m.raroc ?? 0, render: (m) => m.raroc == null ? "—" : fmt.pct(m.raroc) },
    {
      key: "belowHurdle", header: "Hurdle", value: (m) => (m.belowHurdle ? "BELOW_HURDLE" : m.raroc == null ? "" : "MEETS_HURDLE"),
      render: (m) => m.raroc == null && !m.belowHurdle ? <span className="muted">—</span>
        : <StatusChip status={m.belowHurdle ? "BELOW_HURDLE" : "MEETS_HURDLE"} />,
    },
    {
      key: "open", header: "Open", sortable: false, filterable: false, csv: false,
      render: (m) => m.latestApplicationReference
        ? <NavLink to="projections" deal={m.latestApplicationReference} opts={{ focus: "tab:consolidated" }}>Consolidated projections</NavLink>
        : <span className="muted">—</span>,
    },
  ];

  const byCcy = Object.entries<number>(gi?.totalExposureByCurrency ?? {});

  return (
    <Card
      title="Group insights"
      sub="Exposure-weighted rollup of every tagged member, quoted from each member's figures of record."
      /* GroupInsights publishes `narrativeLlmDrafted` — the flag the GROUP_INSIGHTS_GENERATED stamp
         follows. Every aggregate, the derived group grade and each member figure are deterministic
         on both branches; only the narrative can be a model's. */
      right={gi
        ? <ProvenanceBadge modelDrafted={gi.narrativeLlmDrafted}
            aiLabel="AI NARRATIVE · ADVISORY rollup" engineLabel="DETERMINISTIC · ADVISORY rollup" />
        : undefined}
    >
      <AsyncState q={insights} what="group insights">
        {(g: any) => (
          <div className="stack">
            <Panel title="Aggregates" right={<DeterministicBadge label="DETERMINISTIC · ADVISORY" />}>
              <StatGrid>
                <Stat label="Members tagged" value={g.memberCount} />
                <Stat label="Active obligors" value={g.obligorCount} />
                <Stat label="With live deal" value={g.membersWithApplication} />
                <Stat label="Weighted-avg RAROC" value={g.weightedAverageRaroc == null ? "—" : fmt.pct(g.weightedAverageRaroc)} />
                <Stat label="Weighted-avg PD" value={g.weightedAveragePd == null ? "—" : fmt.pct(g.weightedAveragePd, 3)} />
                <Stat label="Group grade" value={g.groupGrade ?? "—"} />
                <Stat label="Below hurdle" value={g.membersBelowHurdle} tone={g.membersBelowHurdle > 0 ? "warn" : undefined} />
                <Stat label="Rating overrides" value={g.membersOverridden} />
              </StatGrid>
              <div className="mt-12">
                <KeyValue keyPrefix="gi" items={[
                  ["Grade band", g.highestGrade && g.lowestGrade ? `${g.highestGrade} → ${g.lowestGrade}` : "—"],
                  ["Group grade method", g.groupGradeMethod ? humanize(g.groupGradeMethod) : "—"],
                  ...(g.groupGradeBasis ? [["Group grade basis", g.groupGradeBasis] as [string, string]] : []),
                  ...(byCcy.length === 0
                    ? [["Total proposed exposure", "—"] as [string, string]]
                    : byCcy.map(([ccy, amt]) => [`Total proposed exposure · ${ccy}`, fmt.money(amt, ccy)] as [string, string])),
                ]} />
              </div>
              {byCcy.length > 1 && (
                <Notice kind="warn">Mixed-currency total — not quoted as one figure; each currency is shown on its own line.</Notice>
              )}
            </Panel>

            {((g.concentrations ?? []).length > 0 || (g.riskCallouts ?? []).length > 0) && (
              <Panel title="Concentrations and risk callouts"
                right={<DeterministicBadge label="DETERMINISTIC · ADVISORY" />}>
                {(g.concentrations ?? []).length > 0 && (
                  <ul className="mt-4">{g.concentrations.map((c: string, i: number) => <li key={`c${i}`}>{c}</li>)}</ul>
                )}
                {(g.riskCallouts ?? []).length > 0 && (
                  <ul className="mt-4">{g.riskCallouts.map((c: string, i: number) => <li key={`r${i}`}>{c}</li>)}</ul>
                )}
              </Panel>
            )}

            {g.narrative && (
              <Panel title="Narrative"
                right={<ProvenanceBadge modelDrafted={g.narrativeLlmDrafted} aiLabel="AI NARRATIVE · advisory" engineLabel="DETERMINISTIC · advisory" />}>
                <MarkdownView md={g.narrative} />
              </Panel>
            )}

            <Panel title="Members">
              <DataTable id="groups-members" minimal={(g.members ?? []).length <= 12} columns={memberCols} rows={g.members ?? []}
                rowKey={(m: any) => String(m.counterpartyRef)}
                empty={<EmptyState glyph="◌" title="No members tagged yet"
                  sub="Tag a counterparty with Group identification above." />} />
            </Panel>
          </div>
        )}
      </AsyncState>
    </Card>
  );
}

/* ---------------------------------------------------------------- combined credit proposal */

function CombinedProposalCard({ groupRef }: { groupRef: string }) {
  const { actor } = useApp();
  const latestProposal = useAsync<any>(() => groupsApi.combinedProposal(groupRef), [groupRef]);
  const versions = useAsync<any[]>(() => groupsApi.combinedVersions(groupRef), [groupRef]);
  const { run, busy } = useAction();

  const generate = () => run(() => groupsApi.generateCombinedProposal(groupRef, actor), {
    success: (p: any) => `Combined proposal v${p?.version ?? "?"} generated`,
    reload: () => { latestProposal.reload(); versions.reload(); },
  });

  const versionCols: Col<any>[] = [
    { key: "version", header: "Version", align: "right", value: (v) => v.version ?? 0, render: (v) => `v${v.version}` },
    { key: "generatedAt", header: "Generated", nowrap: true, value: (v) => v.generatedAt ?? "", render: (v) => fmt.dateTime(v.generatedAt) },
    { key: "generatedBy", header: "By", render: (v) => v.generatedBy ?? "—" },
    {
      key: "llmDrafted", header: "Provenance", value: (v) => (v.llmDrafted ? "AI" : "DETERMINISTIC"),
      render: (v) => <ProvenanceBadge modelDrafted={v.llmDrafted} aiLabel="AI NARRATIVE · advisory" engineLabel="DETERMINISTIC · advisory" />,
    },
  ];

  return (
    <Card
      title="Combined credit proposal"
      sub="One advisory rollup across every member's proposal. Each generation is a new, immutable version."
      right={
        /* The combined proposal EMBEDS group-insights' narrative verbatim and persists llmDrafted
           with it, so the lane follows the proposal on file. Before one is generated nothing has
           been drafted, which the deterministic default says. */
        <GovFlow
          lane="det"
          modelDrafted={latestProposal.data ? latestProposal.data.llmDrafted : undefined}
          ai="ENGINE DRAFTS"
          aiLabel="AI DRAFTS"
          human="HUMAN REVIEWS"
          note="figures quoted from each member service — never recomputed"
        />
      }
    >
      <div className="row">
        <Button onClick={generate} busy={busy}>Generate combined proposal</Button>
        {latestProposal.data && (
          <>
            <Badge kind="info">v{latestProposal.data.version} on file</Badge>
            <ProvenanceBadge modelDrafted={latestProposal.data.llmDrafted}
              aiLabel="AI NARRATIVE · advisory" engineLabel="DETERMINISTIC · advisory" />
          </>
        )}
      </div>
      <Notice kind="info">
        This rollup has no group sign-off. Each member deal is decided on its own — open its Credit Proposal or
        Committee Room from the member&apos;s row in the group insights above.
      </Notice>
      <div className="mt-12">
        <AsyncState q={latestProposal} what="the combined proposal" notFoundIsEmpty
          empty={{ title: "No combined proposal yet", sub: "Generate one above. It quotes every member's figures of record verbatim." }}>
          {(p: any) => <DocumentFrame html={String(p?.html ?? "")} title={`Combined credit proposal v${p?.version ?? ""}`} maxHeight={480} />}
        </AsyncState>
      </div>
      <Panel title="Version history" className="mt-12">
        <DataTable minimal id="groups-combined-versions" columns={versionCols} rows={versions.data ?? []}
          loading={versions.loading} error={versions.errorStatus === 404 ? null : versions.error}
          rowKey={(v: any) => String(v.id ?? v.version)} initialSort={{ key: "version", dir: "desc" }}
          empty={<EmptyState glyph="◌" title="No versions yet" />} />
      </Panel>
    </Card>
  );
}

/* ---------------------------------------------------------------- create group */

/**
 * Create a borrower group (name · group RM · country · multi-country) — POST /api/initiation/groups.
 * With `init.tagId` (from a CREATE_NEW_GROUP recommendation) it also tags that counterparty in the
 * same named-human step. Declared at module level so typed input survives a refused write.
 */
function CreateGroupModal({ init, onClose, onCreated }: {
  init: CreateInit; onClose: () => void; onCreated: (g: any) => void;
}) {
  const { actor } = useApp();
  const { rms, loading: rmLoading, error: rmError } = useRmDirectory();
  const { run, busy, refusal } = useAction();
  const [name, setName] = useState(init.defaultName || "");
  const [rmPick, setRmPick] = useState<string | null>(null);
  const [country, setCountry] = useState("");
  const [multiCountry, setMultiCountry] = useState(false);
  // The group RM defaults to you when you hold an RM role; anyone else picks from the directory.
  const groupRmId = rmPick ?? (rms.includes(actor) ? actor : "");

  const submit = () => run(async () => {
    const g = await initiation.createGroup({
      name: name.trim(),
      groupRmId: groupRmId || undefined,
      country: country || undefined,
      multiCountry,
    }, actor);
    if (init.tagId) await initiation.tagToGroup(init.tagId, g.id, actor);
    return g;
  }, {
    success: (g: any) => init.tagId ? `Created ${g.reference} and tagged ${init.tagLabel ?? "the counterparty"}` : `Created group ${g.reference}`,
    onDone: (g: any) => onCreated(g),
  });

  return (
    <Modal
      title={init.tagId ? "Create group and tag counterparty" : "Create borrower group"}
      sub="A borrower group anchors the combined credit rollup."
      onClose={onClose}
      footer={
        <>
          <Button kind="subtle" onClick={onClose}>Cancel</Button>
          <Button onClick={submit} busy={busy} disabled={!name.trim()}>Create group</Button>
        </>
      }
    >
      <div className="form-grid">
        <Field label="Group name" required>
          <input value={name} onChange={(e) => setName(e.target.value)} placeholder="e.g. Meridian Group" />
        </Field>
        <Field label="Group RM" hint={rmError ? undefined : "From the RM directory (ACTOR_ROLE)"}
          error={rmError ? `RM directory unavailable — ${rmError}` : null}>
          <Select value={groupRmId} onChange={(v) => setRmPick(v)} options={rms} autoSingle={false}
            placeholder={rmLoading ? "Loading RMs…" : "Select the group RM"} ariaLabel="Group RM" />
        </Field>
        <Field label="Country" hint="Primary country (optional)">
          <CodeSelect domain="COUNTRY" value={country} onChange={setCountry} placeholder="Not stated"
            applyMasterDefault={false} autoSingle={false} ariaLabel="Country" />
        </Field>
      </div>
      <div className="ask-check">
        <label>
          <input type="checkbox" checked={multiCountry} onChange={(e) => setMultiCountry(e.target.checked)} />
          <span>Multi-country group</span>
        </label>
      </div>
      {init.tagId != null && (
        <Notice kind="gate" lane="human" laneLabel="HUMAN CONFIRMS">
          On create, {init.tagLabel ?? "this counterparty"} is tagged to the new group — a named-human action, recorded under your name.
        </Notice>
      )}
      {refusal && <RefusalNotice message={refusal} />}
    </Modal>
  );
}

/** A default group name from a counterparty's legal name (strips the legal form). */
function deriveGroupName(subjectLegalName?: string): string {
  const base = (subjectLegalName || "")
    .replace(/\b(Private|Public|Pvt|Ltd|Limited|LLP|LLC|Inc|Co|Corp|PLC)\b\.?/gi, "")
    .replace(/\s+/g, " ")
    .trim();
  return `${base || "New"} Group`;
}
