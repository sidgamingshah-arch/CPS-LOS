/**
 * DecisionBrief — what is being decided, by whom, and where the decision stands: the decision surface before
 * the memo (docs/CASE-NAV-PLAN.md §0 goal 6, §6.3; unit U3 case-nav-hubs-pre-sanction). The Review & sanction
 * stage summary renders it (in the stage summary strip, expanded); it is exported as `DecisionBrief({ reference, cs })` so the Decision Cockpit can host it later.
 *
 *   1 Request         as routed (the decision's routingBasis: facility count, the deal total in the DoA matrix
 *                     currency, what it was routed on), else the envelope's main line; existing → proposed via the
 *                     case header's quoted figures. Nothing is added across currencies.
 *   2 What changed    proposal versions; covenants with ADDED / CHANGED AFTER SANCTION against the sanction of
 *                     record; a prior sanction that a re-route leaves on record. The decision pins no proposal
 *                     version (CR-04): figures are read live.
 *   3 Key risks       grade of record vs the decision's grade, below hurdle, a pending rating override, pending
 *                     concessions, an expired validity — each quoted, none scored.
 *   4 Deviations      decision.deviations[] verbatim as routed, else "computed at routing — not routed yet".
 *   5 Conditions      decision.conditions[] verbatim; free-text conditions do not create CP register items (CR-06).
 *   6 Routing record  authority, decision mode (LEGACY · SINGLE SIGNATORY for a legacy single-signatory row),
 *                     quorum, committee label, rule applied, DoA pack + version, routed by, routed exposure, votes
 *                     (committee only), decided by / at / role.
 *   7 Memo            Credit Proposal latest vN; commentary counts by status.
 *
 * Hub-only reads, each under the shared case key (pages/hub-pre-common.tsx useHubRead): the decision history
 * (the full latest row — deviations and conditions verbatim — and the sanction of record), the committee votes
 * (committee mode only), the covenants (pre-sanction too: the proposed covenants), and the envelope only for an
 * unrouted or legacy deal (the same read the case state makes then). It never writes (lint nba-no-write): its
 * only controls are links.
 */
import { fmt, decision, origination } from "../api";
import { authorityLabel } from "../authz";
import { existingExposure, proposedExposure } from "../case-header";
import { isRouted, isSanctioned } from "../case-rules";
import type { CaseStateResult } from "../case-state";
import { Card, DataTable, DegradedNotice, KeyValue, NavLink, Panel, StatusChip, type Col } from "../ui";
import { DecisionModeChip, decisionModeOf } from "./Committee";
import { outcomeLabel } from "./DecisionOutcome";
import { AddedAfterSanctionChip, ChangedAfterSanctionChip, addedAfterSanction, changedAfterSanction, statesChanges } from "./covenant-sanction";
import { sanctionOf } from "./rating-grades";
import {
  FigureText, Facts, NotStated, Reading, StageLine, arr, decisionRowOf, failedText, human, num, okv, str, up, useHubRead,
} from "./hub-pre-common";

const PENDING_PEX = new Set(["PENDING_L1", "PENDING_L2"]);

/** "Approve" / "Conditional approve" … from the outcome code (DecisionOutcome's own labels). */
const outcomeText = (o: unknown) => (str(o) ? outcomeLabel(String(o)) : "");

type CovRow = { id: number; row: any; added: ReturnType<typeof addedAfterSanction>; changed: ReturnType<typeof changedAfterSanction> };
const COV_COLS: Col<CovRow>[] = [
  { key: "covenant", header: "Covenant", render: (c) => (
    <span className="stack">
      <span>{human(c.row.metric) || "metric not stated"} <span className="mono">{str(c.row.operator) ?? "?"} {c.row.threshold ?? "?"}</span></span>
      <span className="small muted">{human(c.row.covenantType) || "type not stated"} · {c.row.testFrequency ? human(c.row.testFrequency) : "frequency not stated"}</span>
    </span>
  ), value: (c) => String(c.row.metric ?? "") },
  { key: "since", header: "Since the sanction", render: (c) => (c.added ? <AddedAfterSanctionChip a={c.added} showDate={false} /> : c.changed ? <ChangedAfterSanctionChip a={c.changed} />
    : <span className="muted small">as of record</span>), value: (c) => (c.added ? "ADDED" : c.changed ? "CHANGED" : "") },
];

type VoteRow = any;
const VOTE_COLS: Col<VoteRow>[] = [
  { key: "voter", header: "Voter", render: (v) => (
    <span className="stack">
      <span className="ref">{v.voter ?? "not stated"}</span>
      <span className="small muted">{v.voterRole ? human(v.voterRole) : "role not stated"}</span>
    </span>
  ), value: (v) => String(v.voter ?? "") },
  { key: "voteOutcome", header: "Vote", render: (v) => (
    <span className="stack">
      {v.voteOutcome ? <StatusChip status={v.voteOutcome} label={outcomeText(v.voteOutcome).toUpperCase()} /> : <span className="muted">not stated</span>}
      <span className="small muted">{v.castAt ? fmt.dateTime(v.castAt) : "cast time not stated"}{v.dissent === true ? " · dissent" : v.dissent === false ? " · no dissent" : ""}</span>
    </span>
  ), value: (v) => String(v.voteOutcome ?? "") },
];

/** The decision mode as recorded; a legacy row with none reads LEGACY · SINGLE SIGNATORY unless it was a committee round. */
function ModeValue({ d }: { d: any }) {
  if (decisionModeOf(d)) return <DecisionModeChip d={d} />;
  if (d?.committeeMode === true) {
    return <span>{/* tone override: a recorded committee round without the V99.1 mode field */}<StatusChip status="COMMITTEE" label="COMMITTEE" tone="neutral" /> <span className="hub-note">mode not recorded (a legacy row)</span></span>;
  }
  return (
    <span title="Routed before the decision mode was recorded: one signatory decides">
      {/* tone override: a legacy single-signatory row is a caution, not a failure */}
      <StatusChip status="LEGACY_SINGLE_SIGNATORY" label="LEGACY · SINGLE SIGNATORY" tone="warn" /> <span className="hub-note">decision mode not recorded (a legacy row)</span>
    </span>
  );
}

export function DecisionBrief({ reference, cs }: { reference: string; cs: CaseStateResult }) {
  const f = cs.facts;
  const deal = cs.deal;
  const version = (cs.deal?.status ?? undefined) || undefined;
  const dec = okv(f.decision);
  const routed = isRouted(dec);
  const decErr = failedText(f.decision);

  // ---- hub-only reads (shared case keys)
  const hist = useHubRead<any[]>("hist", reference, version, routed, () => decision.history(reference));
  const histRows = arr(hist.data);
  // The full latest row: the history row with the decision's id (history is newest first), else the case state's row.
  const latest: any | null = routed ? (histRows.find((r) => r?.id === dec!.id) ?? histRows[0] ?? decisionRowOf(cs)) : null;
  const sanction = sanctionOf(hist.error ? null : histRows, latest);
  const priorSanction = sanction && latest && sanction.id !== latest.id && !isSanctioned(latest) ? sanction : null;
  const committee = latest?.committeeMode === true || dec?.committeeMode === true;
  const votes = useHubRead<any[]>("votes", reference, version, routed && committee, () => decision.votes(reference));
  const covs = useHubRead<any[]>("cov", reference, version, true, () => decision.covenants(reference));
  const needEnv = !routed || (dec ? !dec.hasRoutingBasis : true);
  const env = useHubRead<any>("env", reference, version, needEnv && (f.decision.s === "ok" || f.decision.s === "none"), () => origination.envelope(reference));

  // ---- 1 request
  const rb = latest?.routingBasis && typeof latest.routingBasis === "object" ? latest.routingBasis : null;
  const proposed = f.decision.s === "loading" || (needEnv && env.loading) || (routed && hist.loading && !latest)
    ? null : proposedExposure(latest, env.data, deal, { decision: decErr, envelope: env.error });
  const existing = f.decision.s === "loading" || (routed && hist.loading && !latest) ? null : existingExposure(latest, decErr);
  const envMain = arr(env.data?.facilities).length;
  const rbCcy = str(rb?.currency) ?? str(rb?.matrixCurrency);

  // ---- 3 risks
  const sum = okv(f.summary);
  const rating = sum?.rating ?? null;
  const pricing = sum?.pricing ?? null;
  const validity = okv(f.validity);
  const pendingPex = (okv(f.pricingExceptions) ?? []).filter((x) => PENDING_PEX.has(up(x.status)));
  const decisionGrade = sanction ? str(sanction.finalGrade) : latest ? str(latest.finalGrade) : null;
  const gradeWord = sanction ? "at sanction" : "as routed";

  // ---- 2 covenants vs the sanction of record
  const covRows: CovRow[] = arr(covs.data).filter((c) => num(c?.id) != null).map((c) => ({
    id: c.id, row: c, added: addedAfterSanction(c, sanction), changed: changedAfterSanction(c, sanction),
  }));
  const proposals = okv(f.proposals);
  const commentary = okv(f.commentary);
  const round = okv(f.round);

  const deviations: string[] | null = latest && Array.isArray(latest.deviations) ? latest.deviations.map(String) : null;
  const conditions: string[] | null = latest && Array.isArray(latest.conditions) ? latest.conditions.map(String) : null;
  const pending = latest && up(latest.status) === "PENDING_APPROVAL";
  const decided = latest && up(latest.status) === "DECIDED";

  return (
    <Card title="Decision brief" sub="What is being decided, by whom, and where the decision stands — quoted from the records, before the memo.">
      <div className="stack" data-decision-brief={reference} data-routed={decErr ? "not-stated" : routed ? "true" : "false"}>
        <StageLine stage="review" cs={cs} />
        {decErr && <DegradedNotice source="Credit decision" error={decErr}>whether the deal is routed is not stated, so the routing record is not shown</DegradedNotice>}
        {hist.error && routed && <DegradedNotice source="Decision history" error={hist.error}>the sanction of record and a prior decision are read from the latest decision only</DegradedNotice>}
        {priorSanction && (
          <div className="small" data-prior-sanction={priorSanction.id}>
            <b>Decision #{priorSanction.id} ({outcomeText(priorSanction.outcome)}) stays on record</b>
            {priorSanction.decidedAt ? ` — decided ${fmt.date(priorSanction.decidedAt)}` : ""}; decision #{latest!.id} re-routes the deal ({human(latest!.status)}).
          </div>
        )}
        <div className="hub-sections hub-two">
          {/* ---- 1 Request */}
          <Panel title={routed && rb ? "Request as routed" : "Request"}>
            <div className="stack" data-brief-section="request">
              <Facts id="brief-request" items={[
                ["Main-line facilities", routed && rb
                  ? (num(rb.facilityCount) != null ? `${rb.facilityCount} as routed` : <NotStated why="the routing basis states no facility count" />)
                  : decErr ? <NotStated why="the credit decision could not be read, so whether the deal is routed is not stated" />
                  : env.loading || !env.data ? (env.error ? <NotStated why="the deal envelope could not be read" /> : <Reading />) : `${envMain} on the envelope (not routed yet)`],
                ["Existing", existing ? <FigureText f={existing} /> : <Reading />],
                ["Proposed", proposed ? <FigureText f={proposed} /> : <Reading />],
                ...(rb && str(rb.routedOn) ? [["Routed on", <span key="ro">{human(rb.routedOn)}{num(rb.routedExposure) != null && rbCcy ? <> · <span className="num">{fmt.money(rb.routedExposure, rbCcy)}</span></> : null}</span>] as [string, JSX.Element]] : []),
              ]} />
              {routed && !rb && latest && <span className="hub-note">This decision predates the routing basis (a legacy row): the request is the current envelope, not the routed figure.</span>}
            </div>
          </Panel>

          {/* ---- 2 What changed */}
          <Panel title="What changed">
            <div className="stack" data-brief-section="changes">
              <Facts id="brief-changes" items={[
                ["Credit proposal", proposals ? (proposals.count ? `${proposals.count} version${proposals.count === 1 ? "" : "s"} · latest v${proposals.latestVersion ?? proposals.count}` : "none generated yet")
                  : f.proposals.s === "failed" ? <NotStated why={`the proposal versions could not be read (${f.proposals.error})`} /> : <Reading />],
                ["Credit decisions", !routed ? "none routed" : hist.loading ? <Reading /> : hist.error ? <NotStated why="the decision history could not be read" />
                  : `${histRows.length} on record${sanction ? ` · sanction of record #${sanction.id}` : " · no sanction yet"}`],
                ["Covenants", covs.loading ? <Reading /> : covs.error ? <NotStated why="the covenants could not be read" />
                  : `${covRows.length}${sanction ? ` · ${covRows.filter((c) => c.added).length} added after sanction · ${covRows.filter((c) => c.changed).length} changed after sanction` : " proposed — none sanctioned yet"}`],
              ]} />
              <span className="hub-note">The decision pins no proposal version (CR-04); figures are read live.</span>
              {covs.error ? <DegradedNotice source="Covenants" error={covs.error}>the covenant rows are not shown</DegradedNotice>
                : covRows.length > 0 && <DataTable minimal={covRows.length <= 12} id="hub-brief-covenants" rows={covRows} rowKey={(c) => String(c.id)} columns={COV_COLS} />}
              {sanction && covRows.length > 0 && !statesChanges(covs.data) && <span className="hub-note">The covenant read states no update time, so a change after sanction is not stated; only additions are marked.</span>}
            </div>
          </Panel>

          {/* ---- 3 Key risks */}
          <Panel title="Key risks">
            <ul className="hub-quote-list" data-brief-section="risks">
              <li data-risk="grade">
                {f.summary.s === "failed" ? <NotStated why={`the rating could not be read (${f.summary.error})`} />
                  : !rating ? "Not rated yet."
                  : !rating.confirmed ? <>The current grade <b>{rating.finalGrade ?? "—"}</b> is proposed (pending approval), not of record{decisionGrade ? `; the decision carries ${decisionGrade} ${gradeWord}` : ""}.</>
                  : decisionGrade && decisionGrade !== rating.finalGrade ? <>The grade of record <b>{rating.finalGrade}</b> differs from the grade {gradeWord} <b>{decisionGrade}</b>.</>
                  : <>Grade of record <b>{rating.finalGrade ?? "—"}</b>{decisionGrade ? `, the same ${gradeWord}` : ""}.</>}
              </li>
              <li data-risk="hurdle">
                {!pricing ? "Not priced (pricing is not a routing precondition)."
                  : pricing.belowHurdle === true ? <><StatusChip status="BELOW_HURDLE" label="BELOW_HURDLE" tone="warn" /> RAROC {pricing.raroc != null ? fmt.pct(pricing.raroc, 2) : "—"} vs hurdle {pricing.hurdleRaroc != null ? fmt.pct(pricing.hurdleRaroc, 2) : "—"}.</>
                  : pricing.belowHurdle === false ? <><StatusChip status="MEETS_HURDLE" label="MEETS_HURDLE" tone="ok" /> RAROC {pricing.raroc != null ? fmt.pct(pricing.raroc, 2) : "—"} vs hurdle {pricing.hurdleRaroc != null ? fmt.pct(pricing.hurdleRaroc, 2) : "—"}.</>
                  : <NotStated why="the pricing row states no hurdle comparison" />}
              </li>
              {rating && (
                <li data-risk="override">
                  {rating.overridden && up(rating.approvalStatus) === "PENDING_APPROVAL"
                    ? <>A rating override is pending approval{rating.requiredAuthority ? ` at ${human(rating.requiredAuthority)}` : ""}.</>
                    : rating.overridden ? "The rating was overridden (routing records an override as a deviation)." : "No pending rating override."}
                </li>
              )}
              <li data-risk="concessions">
                {f.pricingExceptions.s === "failed" ? <NotStated why="the pricing concessions could not be read" />
                  : pendingPex.length ? <>{pendingPex.length} pricing concession{pendingPex.length === 1 ? "" : "s"} pending ({pendingPex.map((x) => `#${x.id} ${human(x.status)}`).join(", ")}).</> : "No pending pricing concession."}
              </li>
              {validity?.expired && <li data-risk="validity">The rating validity expired{validity.dueDate ? ` ${fmt.date(validity.dueDate)}` : ""}.</li>}
            </ul>
          </Panel>

          {/* ---- 4 Deviations */}
          <Panel title="Deviations">
            <div className="stack" data-brief-section="deviations">
              {!routed ? <span className="small">Computed at routing — not routed yet.</span>
                : hist.loading && !latest ? <Reading />
                : deviations == null ? <NotStated why="the decision row's deviations were not read" />
                : deviations.length === 0 ? <span className="small">None recorded at routing.</span>
                : <ul className="hub-quote-list">{deviations.map((x, i) => <li key={i}>{x}</li>)}</ul>}
              {routed && <span className="hub-note">As routed: the router records a RAROC below hurdle, a rating override and an override escalation; nothing here recomputes them.</span>}
            </div>
          </Panel>

          {/* ---- 5 Conditions */}
          <Panel title="Conditions">
            <div className="stack" data-brief-section="conditions">
              {!routed ? <span className="small">Not routed yet: conditions are recorded with the decision.</span>
                : hist.loading && !latest ? <Reading />
                : conditions == null ? <NotStated why="the decision row's conditions were not read" />
                : conditions.length === 0 ? <span className="small">{pending ? "Recorded with the decision — not decided yet." : "None recorded."}</span>
                : <ul className="hub-quote-list">{conditions.map((x, i) => <li key={i}>{x}</li>)}</ul>}
              {priorSanction && Array.isArray(priorSanction.conditions) && priorSanction.conditions.length > 0 && (
                <div className="stack">
                  <span className="small muted">Decision #{priorSanction.id} (on record):</span>
                  <ul className="hub-quote-list">{priorSanction.conditions.map((x: unknown, i: number) => <li key={i}>{String(x)}</li>)}</ul>
                </div>
              )}
              <span className="hub-note">Quoted verbatim: free-text conditions do not create CP register items (CR-06).</span>
            </div>
          </Panel>

          {/* ---- 7 Memo */}
          <Panel title="Memo">
            <div className="stack" data-brief-section="memo">
              <div className="hub-links">
                <NavLink to="creditproposal" kind="chip">Credit Proposal{proposals?.count ? ` · latest v${proposals.latestVersion ?? proposals.count}` : ""}</NavLink>
                <NavLink to="commentary" kind="chip">AI Commentary{commentary ? ` · ${commentary.total}` : ""}</NavLink>
              </div>
              <Facts id="brief-memo" items={[
                ["Commentary", commentary ? (commentary.total
                  ? Object.entries(commentary.byStatus).map(([k, n]) => `${n} ${human(k).toLowerCase()}`).join(" · ")
                  : "none drafted") : f.commentary.s === "failed" ? <NotStated why="the proposal commentary could not be read" /> : <Reading />],
              ]} />
              <span className="hub-note">The memo follows the decision surface: the decision records no proposal version.</span>
            </div>
          </Panel>

          {/* ---- 6 Routing record */}
          <Panel title="Routing record" className="hub-wide">
            <div className="stack" data-brief-section="routing">
              {!routed ? (
                decErr ? <NotStated why="the credit decision could not be read" /> : (
                  <span className="small" data-routing="not-routed">Not routed yet: the routing record — authority, DoA pack and rule, mode and quorum — is written when the deal is routed for approval.</span>
                )
              ) : !latest ? <Reading /> : (
                <>
                  <div className="case-kv hub-facts" data-routing="routed">
                    <KeyValue keyPrefix="brief-routing" items={[
                      ["Credit decision", <span key="decision" data-routing-field="decision">#{latest.id} · {human(latest.status)}{latest.outcome ? ` · ${outcomeText(latest.outcome)}` : ""}</span>],
                      ["Authority", <span key="authority" data-routing-field="authority">{latest.requiredAuthority ? authorityLabel(latest.requiredAuthority) : <NotStated why="the decision states no authority" />}</span>],
                      ["Decision mode", <span key="mode" data-routing-field="mode"><ModeValue d={latest} /></span>],
                      ["Quorum", <span key="quorum" data-routing-field="quorum">{committee ? (num(latest.quorumRequired) != null ? `${latest.quorumRequired}${round ? ` · ${round.approvals} of ${round.quorum} approving` : ""}` : <NotStated why="the decision states no quorum" />) : "single signatory (no quorum)"}</span>],
                      [committee ? "Committee" : "Tier label", <span key="committee" data-routing-field="committee">{str(latest.committeeLabel) ?? <span className="muted">not recorded</span>}</span>],
                      ["Rule applied", <span key="rule" data-routing-field="rule">{str(latest.ruleApplied) ? <span className="mono">{latest.ruleApplied}</span> : <span className="muted">not recorded (routed before this field existed)</span>}</span>],
                      ["DoA pack", <span key="doaPack" data-routing-field="doaPack">{str(latest.doaPackCode) ? <span className="ref">{latest.doaPackCode} v{latest.doaPackVersion ?? "?"}</span> : <span className="muted">not recorded (routed before this field existed)</span>}</span>],
                      ["Routed by", <span key="routedBy" data-routing-field="routedBy">{str(latest.routedBy) ? <><span className="ref">{latest.routedBy}</span> <span className="hub-note">in a committee round the router may not vote (SoD); a single-signatory decision has no router exclusion</span></> : <NotStated why="the decision states no router" />}</span>],
                      ["Routed exposure", <span key="routedExposure" data-routing-field="routedExposure">{num(latest.routedExposure) != null
                        ? (rbCcy ? <span className="num">{fmt.money(latest.routedExposure, rbCcy)}</span> : <NotStated why="the routing basis states no currency for the routed exposure" />)
                        : <span className="muted">not recorded (routed before this field existed)</span>}</span>],
                      ["Routed at", <span key="routedAt" data-routing-field="routedAt">{latest.createdAt ? fmt.dateTime(latest.createdAt) : <NotStated why="the decision states no creation time" />}</span>],
                      ["Decided", <span key="decided" data-routing-field="decided">{decided
                        ? <span>{latest.decidedBy ? <span className="ref">{latest.decidedBy}</span> : "decider not stated"}{latest.deciderRole ? ` · ${human(latest.deciderRole)}` : ""}{latest.decidedAt ? ` · ${fmt.dateTime(latest.decidedAt)}` : ""}</span>
                        : pending ? <span>pending approval at {latest.requiredAuthority ? authorityLabel(latest.requiredAuthority) : "the routed authority"}</span> : <span className="muted">—</span>}</span>],
                    ]} />
                  </div>
                  {committee && (
                    votes.error ? <DegradedNotice source="Committee votes" error={votes.error}>the votes are not shown</DegradedNotice>
                      : <DataTable minimal={arr(votes.data).length <= 12} id="hub-brief-votes" loading={votes.loading} rows={arr(votes.data)} rowKey={(v: any) => String(v.id ?? `${v.voter}-${v.castAt}`)}
                          columns={VOTE_COLS} empty={<span className="muted">No vote cast yet.</span>} />
                  )}
                  <div className="hub-links">
                    <NavLink to="cockpit" kind="chip">Decision Cockpit</NavLink>
                    {committee && <NavLink to="committee" kind="chip">Committee Room</NavLink>}
                  </div>
                </>
              )}
            </div>
          </Panel>
        </div>
      </div>
    </Card>
  );
}
