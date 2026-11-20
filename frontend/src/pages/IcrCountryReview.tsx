import { type ReactNode, useEffect, useMemo, useState } from "react";
import { config, fmt, icrCountryReview } from "../api";
import { useApp } from "../app-context";
import { sodReason } from "../authz";
import {
  Badge, Button, Card, CodeSelect, type Col, DataTable, DatePicker, DeterministicBadge, EmptyState, EntityPicker,
  ErrorState, Field, GateButton, GovFlow, GovSplit, GradeBadge, HumanBadge, KeyValue, LoadingState, Modal, NavLink,
  Notice, PageHeader, Panel, RefusalNotice, Select, Stat, StatGrid, StatusChip, SubjectLink, useAction,
  useAsync, useFocus,
} from "../ui";

/**
 * Country ICR review — the institutional-credit-risk review of ONE country across EVERY financial
 * institution tagged to it, and the single governed vehicle through which those FI lines are
 * renewed SIMULTANEOUSLY.
 *
 * Governance the screen makes visible:
 *  · Tagging uses signals that already exist — the FI_ICR deal structure tag AND the FI
 *    counterparty's country of record. Each row shows which pair put it in the review.
 *  · Every figure (country limit, per-FI line, utilisation, rating, expiry) is DETERMINISTIC and
 *    quoted from limit-service / risk-service. Running a review moves nothing.
 *  · The narrative is engine-assembled (a deterministic template — this service injects no model
 *    client, so no model is called under any configuration), advisory and human-confirmed, beside
 *    the unchanged figures. Its lane is therefore DETERMINISTIC · ADVISORY, never AI.
 *  · The renewal is proposed by one named human and sanctioned by another (maker-checker), at the
 *    authority the DOA pack resolves for the COMBINED exposure, floored at the highest single-FI
 *    band so a bulk action can never bypass a line's own authority.
 *  · Partial failure is explicit: an FI that fails its own gate is BLOCKED with its reason and the
 *    rest proceed; the review lands PARTIAL, never COMPLETED.
 */

type Outcome = "RENEW" | "REPRICE" | "REDUCE" | "DECLINE";
type Draft = { outcome: Outcome; amount: string; rate: string; tenor: string; expiry: string; note: string };

// ui-contract: allow raw-vocab — no CODE_VALUE domain ICR_RENEWAL_OUTCOME (the ICR API takes RENEW | REPRICE | REDUCE | DECLINE)
const OUTCOMES: { code: Outcome; label: string }[] = [
  { code: "RENEW", label: "Renew" }, { code: "REPRICE", label: "Reprice" },
  { code: "REDUCE", label: "Reduce" }, { code: "DECLINE", label: "Decline" },
];

const num = (v: any): number | null =>
  v === null || v === undefined || v === "" || Number.isNaN(Number(v)) ? null : Number(v);

/** Quote a figure in its stated currency; an unreadable figure says so rather than printing a zero. */
const money = (v: any, ccy?: string | null) => (num(v) === null ? "not readable" : fmt.money(Number(v), ccy ?? ""));

export default function IcrCountryReview() {
  const countries = useAsync(() => icrCountryReview.countries(), []);
  const list = useAsync(() => icrCountryReview.list(), []);
  const [selected, setSelected] = useState<string | null>(null);
  const [createFor, setCreateFor] = useState<string | null>(null);
  useFocus("review", (ref) => setSelected(ref));

  const reviews = (list.data ?? []) as any[];
  const pickerItems = reviews.map((r) => ({
    id: String(r.reviewRef),
    label: `${r.country} · ${r.reviewRef}`,
    sublabel: `${r.fiCount} FI(s) · as of ${fmt.date(r.asOfDate)}`,
    meta: String(r.status ?? "").replace(/_/g, " "),
  }));
  const known = selected == null || list.loading || reviews.some((r) => r.reviewRef === selected);

  return (
    <div className="grid">
      <PageHeader lanes={["det", "human"]}
        context={
          <EntityPicker label="Country review" items={pickerItems} value={selected} onChange={(id) => setSelected(id)}
            loading={list.loading && reviews.length === 0} placeholder="Select a country review" />
        }
        actions={<Button onClick={() => setCreateFor("")}>Run a country review…</Button>} />

      {list.error && <ErrorState what="country ICR reviews" error={list.error} status={list.errorStatus} onRetry={list.reload} />}

      {selected && !known && <Notice kind="warn">Record {selected} not found.</Notice>}

      {selected && known ? (
        <ReviewDetail reviewRef={selected} onChanged={list.reload} />
      ) : (
        <Card title="Tagged countries"
          sub="Countries with FI_ICR-tagged institutions (the deal structure tag plus the counterparty's country of record). Select a country to run its review."
          right={<DeterministicBadge label="OF RECORD" />}>
          {countries.error ? (
            <ErrorState what="the tagged-country lookup" error={countries.error} status={countries.errorStatus} onRetry={countries.reload} />
          ) : countries.loading && !countries.data ? (
            <LoadingState label="Loading tagged countries" />
          ) : (countries.data ?? []).length === 0 ? (
            <EmptyState glyph="◎" title="No country has an FI_ICR-tagged institution"
              sub="An FI joins a country review through the FI_ICR structure tag on its deal plus its counterparty country of record."
              action={<NavLink to="structuring" kind="button">Open Deal Structuring</NavLink>} />
          ) : (
            <div className="stack">
              <StatGrid>
                {((countries.data ?? []) as any[]).map((c) => (
                  <Stat key={c.country} label={String(c.country)} value={c.fiCount}
                    delta={c.dealCount != null && c.dealCount !== c.fiCount ? `${c.dealCount} tagged deals` : "FI_ICR-tagged FI(s)"}
                    title={`Run a review for ${c.country}`} onClick={() => setCreateFor(String(c.country))} />
                ))}
              </StatGrid>
              <div className="small muted">
                A review quotes every tagged FI&apos;s line, utilisation, rating and expiry from its source of record and moves
                nothing; the simultaneous renewal that follows is the governed, maker-checker action.
              </div>
            </div>
          )}
        </Card>
      )}

      {createFor != null && (
        <Modal title="Run a country ICR review"
          sub="Gathers every FI_ICR-tagged institution whose counterparty country matches, and quotes their figures of record."
          onClose={() => setCreateFor(null)}>
          <CreateReview initialCountry={createFor} countries={((countries.data ?? []) as any[]).map((c) => String(c.country))}
            onDone={(ref) => { list.reload(); setSelected(ref); setCreateFor(null); }} />
        </Modal>
      )}
    </div>
  );
}

function CreateReview({ initialCountry, countries, onDone }: {
  initialCountry: string; countries: string[]; onDone: (ref: string) => void;
}) {
  const ctx = useApp();
  const act = useAction();
  const jurisdictions = useAsync(() => config.jurisdictions(), []);
  const [country, setCountry] = useState(initialCountry);
  const [jurisdiction, setJurisdiction] = useState("");
  const [asOf, setAsOf] = useState("");
  const [tried, setTried] = useState(false);
  const countryError = country ? null : "Choose the country to review";

  const submit = () => {
    setTried(true);
    if (countryError) return;
    act.run(() => icrCountryReview.create({ country, jurisdiction: jurisdiction || undefined, asOf: asOf || undefined }, ctx.actor), {
      success: (v: any) => `Review ${v.review.reviewRef} run for ${country} — ${v.review.fiCount} FI(s) tagged`,
      onDone: (v: any) => { if (v?.review?.reviewRef) onDone(v.review.reviewRef); },
    });
  };

  return (
    <div className="stack">
      {act.refusal && <RefusalNotice message={act.refusal} />}
      <div className="form-grid">
        <Field label="Country" required error={tried ? countryError : null}
          hint={countries.length ? "Countries with FI_ICR-tagged institutions" : "As held on the FI counterparty record"}>
          {countries.length > 0
            ? <Select value={country} onChange={setCountry} options={countries} placeholder="Select a tagged country" autoSingle={false} />
            : <CodeSelect domain="COUNTRY" value={country} onChange={setCountry} placeholder="Select a country" applyMasterDefault={false} autoSingle={false} />}
        </Field>
        <Field label="Jurisdiction" hint="Selects the DOA_MATRIX pack that routes the renewal. Blank: taken from the tagged deals."
          error={jurisdictions.error ? `Couldn't load jurisdictions — ${jurisdictions.error}` : null}>
          <Select value={jurisdiction} onChange={setJurisdiction} placeholder="From the tagged deals" autoSingle={false}
            options={((jurisdictions.data ?? []) as any[]).map((j) => ({ code: String(j.code), label: `${j.code} · ${j.name ?? ""}` }))} />
        </Field>
        <Field label="As of" hint="The date the figures are quoted at. Blank: today.">
          <DatePicker value={asOf} onChange={setAsOf} />
        </Field>
      </div>
      <div className="row">
        <Button onClick={submit} busy={act.busy}>Run review</Button>
      </div>
    </div>
  );
}

function ReviewDetail({ reviewRef, onChanged }: { reviewRef: string; onChanged: () => void }) {
  const ctx = useApp();
  const act = useAction();
  const view = useAsync(() => icrCountryReview.get(reviewRef), [reviewRef]);
  const [drafts, setDrafts] = useState<Record<string, Draft>>({});
  const [proposalNote, setProposalNote] = useState("");

  const r = view.data?.review;
  const lines: any[] = view.data?.lines || [];

  // Seed one editable draft per reviewed FI from whatever is already proposed (never a default figure).
  useEffect(() => {
    const next: Record<string, Draft> = {};
    for (const l of lines) {
      next[l.applicationReference] = {
        outcome: (l.proposedOutcome as Outcome) || "RENEW",
        amount: l.proposedAmount != null ? String(l.proposedAmount) : "",
        rate: l.proposedRate != null ? String(l.proposedRate) : "",
        tenor: l.proposedTenorMonths != null ? String(l.proposedTenorMonths) : "",
        expiry: l.proposedExpiryDate || "",
        note: l.proposalNote || "",
      };
    }
    setDrafts(next);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [view.data]);

  const ccy = r?.currency || lines.find((l) => l.currency)?.currency || "";
  const assessment = (r?.countryAssessment || {}) as Record<string, any>;
  const isDraft = r?.status === "DRAFT";
  const isProposed = r?.status === "RENEWAL_PROPOSED";
  const decided = r?.status === "COMPLETED" || r?.status === "PARTIAL";
  const reload = () => { view.reload(); onChanged(); };

  const setDraft = (ref: string, patch: Partial<Draft>) =>
    setDrafts((d) => ({ ...d, [ref]: { ...d[ref], ...patch } }));

  const draftNarrative = () => act.run(() => icrCountryReview.draftCommentary(reviewRef, ctx.actor), {
    success: "Narrative drafted (engine-assembled, advisory) — no figure moved", reload,
  });
  const confirmNarrative = () => act.run(() => icrCountryReview.confirmCommentary(reviewRef, ctx.actor), {
    confirm: {
      title: "Confirm the country narrative",
      body: "Records you as the human who confirmed this engine-assembled narrative. It stays advisory; no figure moves.",
      confirmLabel: "Confirm narrative",
    },
    success: `Narrative confirmed by ${ctx.actor}`, reload,
  });

  const propose = () => act.run(() => icrCountryReview.propose(reviewRef, {
    lines: lines.map((l) => {
      const d = drafts[l.applicationReference];
      return {
        counterpartyRef: l.counterpartyRef,
        // The deal reference is the unambiguous line key — an FI can hold more than one
        // FI_ICR-tagged deal, and each gets its own outcome.
        applicationReference: l.applicationReference,
        outcome: d?.outcome || "RENEW",
        proposedAmount: num(d?.amount),
        proposedRate: num(d?.rate),
        proposedTenorMonths: num(d?.tenor),
        proposedExpiryDate: d?.expiry?.trim() || undefined,
        note: d?.note?.trim() || undefined,
      };
    }),
    note: proposalNote.trim() || undefined,
  }, ctx.actor), {
    success: (v: any) => `Simultaneous renewal submitted — combined ${money(v.review.combinedProposedAmount, v.review.currency ?? ccy)} routed to ${v.review.requiredAuthority}`,
    reload,
  });

  const decide = () => act.run((v) => icrCountryReview.decide(reviewRef, String(v?.note ?? "").trim() || undefined, ctx.actor), {
    confirm: {
      title: `Sanction the renewal · ${r?.country} (${r?.requiredAuthority ?? "—"})`,
      body: `Decides every FI on ${reviewRef} at once. An FI that fails its own gate is recorded BLOCKED and the review lands PARTIAL.`,
      confirmLabel: "Sanction renewal",
      fields: [{ name: "note", label: "Decision note (optional — recorded against every FI)", kind: "textarea" }],
    },
    success: (x: any) => `${x.review.status}: ${x.renewedCount} renewed · ${x.declinedCount} declined · ${x.blockedCount} blocked`,
    reload,
  });

  const cols: Col<any>[] = useMemo(() => [
    {
      key: "fi", header: "Financial institution",
      value: (l) => l.counterpartyName || l.counterpartyRef,
      render: (l) => (
        <div>
          <div><b>{l.counterpartyName || l.counterpartyRef}</b></div>
          <div className="small">
            <SubjectLink type="Counterparty" id={l.counterpartyRef} /> · <SubjectLink type="Application" id={l.applicationReference} />
          </div>
          <div className="small muted" title={l.tagSource || ""}>tagged by: {l.tagSource || "—"}</div>
          {(l.applicationStatus || l.limitNodeStatus) && (
            <div className="small muted">
              deal {String(l.applicationStatus ?? "—").replace(/_/g, " ")}
              {l.limitNodeStatus && l.limitNodeStatus !== "ACTIVE" && <> · line <StatusChip status={l.limitNodeStatus} /></>}
            </div>
          )}
        </div>
      ),
    },
    {
      key: "grade", header: "Rating of record",
      value: (l) => l.grade || "",
      render: (l) => (
        <div>
          <div className="row gap-6">
            {/* tone overrides: UNRATED / NOT CONFIRMED are gaps the FI's own gate blocks on, not vocabulary statuses */}
            {l.grade ? <GradeBadge grade={l.grade} /> : <StatusChip status="UNRATED" tone="warn" />}
            {l.ratingConfirmed === true
              ? <StatusChip status="CONFIRMED" />
              : (
                <NavLink to="risklab" deal={l.applicationReference} opts={{ focus: "tab:rating" }} title="Confirm the rating in Risk Lab">
                  <StatusChip status="NOT_CONFIRMED" label="NOT CONFIRMED" tone="warn" /> Risk Lab →
                </NavLink>
              )}
          </div>
          {l.pd != null && <div className="small mono">PD {fmt.pct(l.pd, 2)}</div>}
        </div>
      ),
    },
    { key: "line", header: "Line", align: "right", nowrap: true,
      value: (l) => num(l.sanctionedAmount) ?? -1, render: (l) => money(l.sanctionedAmount, l.currency || ccy) },
    { key: "util", header: "Utilisation", align: "right", nowrap: true,
      value: (l) => num(l.outstanding) ?? -1, render: (l) => money(l.outstanding, l.currency || ccy) },
    { key: "expiry", header: "Expiry", nowrap: true,
      value: (l) => l.expiryDate || "", render: (l) => (l.expiryDate ? fmt.date(l.expiryDate) : <span className="muted">not set</span>) },
    { key: "authority", header: "Authority (this FI)", nowrap: true,
      value: (l) => l.requiredAuthority || "",
      render: (l) => (l.requiredAuthority ? <Badge kind="info">{String(l.requiredAuthority).replace(/_/g, " ")}</Badge> : <span className="muted">not yet routed</span>) },
    {
      key: "outcome", header: "Outcome",
      value: (l) => `${l.proposedOutcome || ""} ${l.outcomeStatus}`,
      render: (l) => (
        <div>
          <div className="row gap-6">
            <StatusChip status={l.outcomeStatus} />
            {l.proposedOutcome && <Badge kind="info">{l.proposedOutcome}</Badge>}
          </div>
          {l.decidedBy && <div className="small muted">by {l.decidedBy} ({l.deciderRole})</div>}
          {l.applyNote && <div className="small muted">{l.applyNote}</div>}
          {/* Anything the sanction instructs that this renewal did NOT push to the line of
              record — never left implied by a bare "applied". */}
          {/* tone override: an instruction not yet pushed to the line of record is a pending gap */}
          {l.outstandingInstruction && (
            <div className="small"><StatusChip status="NOT_APPLIED" label="NOT YET APPLIED" tone="warn" /> {l.outstandingInstruction}</div>
          )}
          {l.outcomeStatus === "BLOCKED" && l.decisionNote && <div className="small">{l.decisionNote}</div>}
        </div>
      ),
    },
  ], [ccy]);

  if (view.errorStatus === 404) return <Notice kind="warn">Record {reviewRef} not found.</Notice>;
  if (view.error) return <ErrorState what={`country review ${reviewRef}`} error={view.error} status={view.errorStatus} onRetry={view.reload} />;
  if (view.loading && !view.data) return <LoadingState label="Reading the sources of record" />;
  if (!r) return null;

  const countryCcy = assessment.currency ?? ccy;
  const decideReason = sodReason(ctx.actor, { maker: r.proposedBy, rule: "SANCTIONER ≠ PROPOSER", makerRole: "proposer" })
    ?? sodReason(ctx.actor, { maker: r.raisedBy, rule: "SANCTIONER ≠ RAISER", makerRole: "raiser" });
  const figures: [string, ReactNode][] = [
    ["Combined line", money(r.combinedLineAmount, ccy)],
    ["Combined utilisation", money(r.combinedUtilisation, ccy)],
    ["Weakest grade", r.worstGrade ? <GradeBadge key="g" grade={r.worstGrade} /> : "—"],
  ];

  return (
    <>
      <Card title={`${r.country} — country ICR review ${r.reviewRef}`}
        sub={`As of ${fmt.date(r.asOfDate)} · jurisdiction ${r.jurisdiction ?? "—"} · raised by ${r.raisedBy ?? "—"}`}
        right={<div className="row gap-6"><StatusChip status={r.status} /><DeterministicBadge label="OF RECORD" /></div>}>
        <div className="stack">
          <StatGrid>
            <Stat label="FIs tagged" value={r.fiCount}
              delta={`FI_ICR tag ∧ country of record${r.dealCount != null && r.dealCount !== r.fiCount ? ` · ${r.dealCount} deals` : ""}`} />
            <Stat label="Combined line" value={money(r.combinedLineAmount, ccy)} delta="sum of quoted lines" />
            <Stat label="Combined utilisation" value={money(r.combinedUtilisation, ccy)} delta="sum of quoted utilisations" />
            <Stat label="Weakest grade" value={r.worstGrade ? <GradeBadge grade={r.worstGrade} /> : "—"} delta="rating of record" />
          </StatGrid>

          <Panel title="Country limit"
            right={<div className="row gap-6"><DeterministicBadge label="OF RECORD" />
              <NavLink to="limits" kind="chip" opts={{ focus: `country:${r.country}` }}>Country limits →</NavLink></div>}>
            {assessment.unavailableReason ? (
              <Notice kind="warn" title="Country assessment not readable">
                {String(assessment.unavailableReason)}. No figure is substituted; nothing here is a zero standing in for an unread source.
              </Notice>
            ) : (
              <div className="stack">
                <KeyValue items={[
                  ["Country limit", money(assessment.overallLimit, countryCcy)],
                  ["Outstanding", money(assessment.outstanding, countryCcy)],
                  ["Available", money(assessment.available, countryCcy)],
                  ["External rating", assessment.externalRating || "not on file"],
                ]} />
                <div className="small muted">{assessment.source ? String(assessment.source) : "limit-service country limit"}</div>
              </div>
            )}
          </Panel>

          {r.degraded && <Notice kind="warn" title="Degraded reads">{r.degradationNote}</Notice>}
          {!r.degraded && (view.data?.findings || []).length > 0 && (
            <Notice kind="info" title="Findings">
              <ul>{(view.data?.findings || []).map((f: string, i: number) => <li key={i}>{f}</li>)}</ul>
            </Notice>
          )}
        </div>
      </Card>

      <Card title="Country narrative"
        sub="Engine-assembled and advisory — no model is called on this path. A named human confirms it. It quotes the figures beside it and moves none of them."
        right={<GovFlow lane="det" ai="ENGINE DRAFTS" human="HUMAN CONFIRMS" note="advisory · non-binding" />}>
        <div className="stack">
          {act.refusal && <RefusalNotice message={act.refusal} />}
          <GovSplit advisoryLane="det"
            advisoryLabel="Country ICR narrative"
            advisory={
              <div className="stack">
                <div className="row gap-6"><StatusChip status={r.commentaryStatus} /></div>
                {r.commentary
                  ? <pre className="mail-body">{r.commentary}</pre>
                  : <div className="small muted">No narrative drafted yet.</div>}
                <div className="row">
                  <Button kind="ghost" onClick={draftNarrative} busy={act.busy}>
                    {r.commentary ? "Re-draft narrative" : "Draft narrative"}
                  </Button>
                  {r.commentaryStatus === "DRAFT" && <Button onClick={confirmNarrative} busy={act.busy}>Confirm narrative…</Button>}
                  {r.commentaryStatus === "CONFIRMED" && <span className="small">Confirmed by <b>{r.commentaryConfirmedBy}</b></span>}
                </div>
              </div>
            }
            authLabel="Figures of record"
            auth={<KeyValue items={figures} />}
            unchangedLabel="OF RECORD · UNCHANGED" />
        </div>
      </Card>

      <Card title={`Tagged financial institutions (${lines.length})`}
        sub="Every figure is quoted from its source of record — limit-service for the line, utilisation and expiry; risk-service for the rating. Nothing on this row was recomputed here."
        right={<DeterministicBadge label="OF RECORD" />}>
        <DataTable id="icr-lines" columns={cols} rows={lines} rowKey={(l: any) => String(l.id)} initialPageSize={25}
          empty={<EmptyState glyph="◎" title="No FI is tagged to this country"
            sub="An FI joins a country review through the FI_ICR structure tag on its deal plus its counterparty country of record." />} />
      </Card>

      {lines.length > 0 && (
        <Card title="Simultaneous renewal"
          sub="One governed action. Every reviewed FI carries an explicit outcome — a proposal that omits an FI is refused."
          right={<HumanBadge label="MAKER-CHECKER" />}>
          <div className="stack">
            {isDraft && (
              <>
                {/* One editor per FI (form-grid), so every field keeps a usable width at 390 px. */}
                {lines.map((l) => {
                  const d = drafts[l.applicationReference];
                  if (!d) return null;
                  const who = l.counterpartyName || l.counterpartyRef;
                  const lineCcy = l.currency || ccy;
                  return (
                    <Panel key={l.id} title={who}
                      right={<span className="small muted nowrap">current {money(l.sanctionedAmount, lineCcy)}</span>}>
                      <div className="form-grid">
                        <Field label="Outcome">
                          <Select value={d.outcome} onChange={(v) => setDraft(l.applicationReference, { outcome: v as Outcome })}
                            options={OUTCOMES} autoSingle={false} ariaLabel={`Outcome for ${who}`} />
                        </Field>
                        <Field label={`Proposed line${lineCcy ? ` (${lineCcy})` : ""}`} hint="Blank keeps the current line">
                          <input inputMode="decimal" value={d.amount}
                            onChange={(e) => setDraft(l.applicationReference, { amount: e.target.value })} />
                        </Field>
                        <Field label="Rate" hint="Decimal, e.g. 0.085">
                          <input inputMode="decimal" value={d.rate}
                            onChange={(e) => setDraft(l.applicationReference, { rate: e.target.value })} />
                        </Field>
                        <Field label="Tenor (months)" hint="Blank uses the server default">
                          <input inputMode="numeric" value={d.tenor}
                            onChange={(e) => setDraft(l.applicationReference, { tenor: e.target.value })} />
                        </Field>
                        <Field label="Expiry" hint="Blank rolls the tenor from the as-of date">
                          <DatePicker value={d.expiry} onChange={(v) => setDraft(l.applicationReference, { expiry: v })}
                            ariaLabel={`Expiry for ${who}`} />
                        </Field>
                        <Field label="Note">
                          <input value={d.note} onChange={(e) => setDraft(l.applicationReference, { note: e.target.value })}
                            placeholder="Rationale" />
                        </Field>
                      </div>
                    </Panel>
                  );
                })}
                <Field label="Proposal note">
                  <textarea rows={2} value={proposalNote} onChange={(e) => setProposalNote(e.target.value)}
                    placeholder="Why this country's FI book is renewed on these terms" />
                </Field>
                <div className="row">
                  <Button onClick={propose} busy={act.busy}>Submit for approval</Button>
                  <span className="small muted">You ({ctx.actor}) will be the proposer — a different person sanctions it.</span>
                </div>
              </>
            )}

            {isProposed && (
              <>
                <KeyValue items={[
                  ["Combined proposed exposure", money(r.combinedProposedAmount, ccy)],
                  ["Required authority", <span key="a">{String(r.requiredAuthority ?? "—").replace(/_/g, " ")}{r.committee ? ` · committee (quorum ${r.quorumRequired})` : ""}</span>],
                  ["Proposed by", r.proposedBy ?? "—"],
                  ["Routing", r.ruleApplied ?? "—"],
                  ...(r.committeeLabel ? [["Committee", (
                    <span key="c">{r.committeeLabel} — {r.committeeComposition} · <NavLink to="committee">Committee Room</NavLink></span>
                  )] as [string, ReactNode]] : []),
                ]} />
                <Notice kind="info" title="Partial-failure rule">
                  Maker-checker and the combined authority band refuse the whole action. An individual FI that fails its own gate
                  (rating of record not confirmed, line unreadable, or its apply fails) is recorded BLOCKED with its reason while the
                  other FIs proceed — the review then lands PARTIAL, never COMPLETED.
                </Notice>
                <div className="row">
                  <GateButton allowed={!decideReason} reason={decideReason} onClick={decide} busy={act.busy}>
                    Sanction the renewal…
                  </GateButton>
                  <span className="small muted">Requires {String(r.requiredAuthority ?? "—").replace(/_/g, " ")}; the server checks your authority.</span>
                </div>
              </>
            )}

            {decided && (
              <>
                {/* tone overrides: these chips are outcome COUNTS, toned by whether the count needs attention */}
                <div className="row gap-6">
                  <StatusChip status={r.status} />
                  <StatusChip status="RENEWED" label={`${view.data?.renewedCount ?? 0} renewed`} tone="ok" />
                  <StatusChip status="DECLINED" label={`${view.data?.declinedCount ?? 0} declined`} tone="neutral" />
                  <StatusChip status="BLOCKED" label={`${view.data?.blockedCount ?? 0} blocked`} tone={(view.data?.blockedCount || 0) > 0 ? "warn" : "neutral"} />
                  <HumanBadge label="NAMED HUMAN DECIDES" />
                </div>
                <div className="small">
                  Sanctioned by <b>{r.decidedBy}</b> ({String(r.deciderRole ?? "—").replace(/_/g, " ")}) · {fmt.dateTime(r.decidedAt)}.{" "}
                  {r.status === "PARTIAL"
                    ? "At least one FI failed its own gate and was NOT renewed; the rest proceeded. Every line above carries its own outcome, decider and reason."
                    : "Every FI on this review was decided and applied. Each line above carries its own named-human decision."}
                </div>
                {r.decisionNote && <div className="small"><b>Note:</b> {r.decisionNote}</div>}
              </>
            )}
          </div>
        </Card>
      )}
    </>
  );
}
