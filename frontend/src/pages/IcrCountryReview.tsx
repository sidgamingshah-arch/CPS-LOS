import { useEffect, useMemo, useState } from "react";
import { fmt, icrCountryReview } from "../api";
import { useApp } from "../app-context";
import {
  Badge, Button, Card, DataTable, DeterministicBadge, EmptyState, EntityPicker, Field,
  GovFlow, GovSplit, GradeBadge, HumanBadge, Modal, Select, Unchanged, statusTone, useAsync, Workspace,
  type Col,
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
 *  · The narrative is engine-assembled (deterministic StringBuilder - this service injects no
 *    LlmClient, so no model is called under any configuration), ADVISORY, and human-confirmed —
 *    beside the unchanged figures.
 *  · The renewal is proposed by one named human and sanctioned by another (maker-checker), at the
 *    authority the DOA pack resolves for the COMBINED exposure, floored at the highest single-FI
 *    band so a bulk action can never bypass a line's own authority.
 *  · Partial failure is explicit: an FI that fails its own gate is BLOCKED with its reason and the
 *    rest proceed; the review lands PARTIAL, never COMPLETED.
 */

type Outcome = "RENEW" | "REPRICE" | "REDUCE" | "DECLINE";
type Draft = { outcome: Outcome; amount: string; rate: string; tenor: string; expiry: string; note: string };

const OUTCOMES: Outcome[] = ["RENEW", "REPRICE", "REDUCE", "DECLINE"];

const num = (v: any): number | null =>
  v === null || v === undefined || v === "" || Number.isNaN(Number(v)) ? null : Number(v);

const money = (v: any, ccy?: string) => (num(v) === null ? "not readable" : fmt.money(Number(v), ccy || "INR"));

export default function IcrCountryReview() {
  const { actor, notify } = useApp();
  const countries = useAsync(() => icrCountryReview.countries(), []);
  const list = useAsync(() => icrCountryReview.list(), []);
  const [selected, setSelected] = useState<string | null>(null);
  const [showCreate, setShowCreate] = useState(false);

  const pickerItems = (list.data || []).map((r: any) => ({
    id: String(r.reviewRef),
    label: `${r.country} · ${r.reviewRef}`,
    sublabel: `${r.status} · ${r.fiCount} FI(s) · as of ${r.asOfDate}`,
    meta: r.requiredAuthority || "not yet routed",
  }));

  return (
    <>
      <Workspace
        picker={
          <EntityPicker
            items={pickerItems}
            value={selected}
            onChange={(id) => setSelected(id)}
            placeholder="Search country ICR reviews"
            ariaLabel="Country ICR review"
            loading={list.loading}
          />
        }
        actions={
          <>
            <DeterministicBadge label="FIGURES QUOTED" />
            <HumanBadge label="SANCTION PER FI" />
            <Button kind="primary" onClick={() => setShowCreate(true)}>Run a country review</Button>
          </>
        }
      >
        <div className="gov-banner" style={{ marginBottom: 16 }}>
          <h3>One country. Every FI tagged to it. One governed renewal.</h3>
          <div style={{ fontSize: 13.5, lineHeight: 1.55, color: "#d7e4e7" }}>
            A country ICR review gathers the financial institutions tagged to a country by the{" "}
            <b>FI_ICR deal structure tag</b> and their <b>counterparty country of record</b> — no parallel
            tag — quotes each one's line, utilisation, rating and expiry from its source of record, and
            renews them <b>together</b> with an individual outcome and a named human decision per FI.
          </div>
          <div className="gb-chips">
            <span className="gb-chip"><b>Deterministic</b> figures quoted, never recomputed</span>
            <span className="gb-chip"><b>Maker-checker</b> — the raiser/proposer cannot sanction</span>
            <span className="gb-chip"><b>Per-FI authority</b> — the combined band never sits below it</span>
            <span className="gb-chip"><b>PARTIAL</b> — a blocked FI can never read as clean</span>
          </div>
        </div>

        {selected ? (
          <ReviewDetail reviewRef={selected} onChanged={() => list.reload()} />
        ) : (
          <Card
            title="Country ICR reviews"
            sub="Pick a review above, or run a new one for a country that has FI_ICR-tagged institutions."
          >
            {countries.loading && <div className="sub">Loading tagged countries…</div>}
            {countries.error && (
              <div className="sub" style={{ color: "var(--warn)" }}>
                Tagged-country lookup unavailable: {String(countries.error)}. This read refuses rather
                than reporting an empty world — nothing is being hidden.
              </div>
            )}
            {!countries.loading && (countries.data || []).length > 0 && (
              <div className="grid cols-4" style={{ marginBottom: 12 }}>
                {(countries.data || []).map((c: any) => (
                  <div className="card" key={c.country}>
                    <div className="label" style={{ fontWeight: 600 }}>{c.country}</div>
                    <div className="value mono" style={{ fontSize: 22 }}>{c.fiCount}</div>
                    <div className="sub" style={{ marginBottom: 0 }}>
                      FI_ICR-tagged institution(s)
                      {c.dealCount != null && c.dealCount !== c.fiCount && (
                        <> · {c.dealCount} tagged deals</>
                      )}
                    </div>
                  </div>
                ))}
              </div>
            )}
            <EmptyState
              glyph="◎"
              title="Select or run a country ICR review"
              sub="The review is a read over the sources of record; the simultaneous renewal that follows is the governed action."
            />
          </Card>
        )}
      </Workspace>

      {showCreate && (
        <Modal
          title="Run a country ICR review"
          sub="Gathers every FI_ICR-tagged institution whose counterparty country matches, and quotes their figures of record."
          onClose={() => setShowCreate(false)}
        >
          <CreateReview
            countries={(countries.data || []).map((c: any) => String(c.country))}
            actor={actor}
            notify={notify}
            onDone={(ref) => { list.reload(); setSelected(ref); setShowCreate(false); }}
          />
        </Modal>
      )}
    </>
  );
}

function CreateReview({ countries, actor, notify, onDone }: {
  countries: string[]; actor: string; notify: (t: string, e?: boolean) => void; onDone: (ref: string) => void;
}) {
  const [country, setCountry] = useState(countries.length === 1 ? countries[0] : "");
  const [jurisdiction, setJurisdiction] = useState("");
  const [asOf, setAsOf] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  const submit = async () => {
    const c = country.trim().toUpperCase();
    if (!c) { setErr("A country (ISO code) is required"); return; }
    setErr(null); setBusy(true);
    try {
      const v = await icrCountryReview.create(
        { country: c, jurisdiction: jurisdiction.trim() || undefined, asOf: asOf.trim() || undefined },
        actor,
      );
      notify(`Review ${v.review.reviewRef} run for ${c} — ${v.review.fiCount} FI(s) tagged`);
      onDone(v.review.reviewRef);
    } catch (e: any) { notify(e.message, true); }
    finally { setBusy(false); }
  };

  return (
    <>
      <Field label="Country" required hint="ISO code as held on the FI counterparty record (e.g. SG, AE, IN)"
        error={err}>
        {countries.length > 0
          ? <Select value={country} onChange={setCountry} options={countries} placeholder="Pick a tagged country"
              ariaLabel="Country" />
          : <input value={country} onChange={(e) => setCountry(e.target.value)} placeholder="e.g. SG" />}
      </Field>
      <Field label="Jurisdiction" hint="Selects the DOA_MATRIX pack that routes the renewal. Blank = taken from the tagged deals.">
        <input value={jurisdiction} onChange={(e) => setJurisdiction(e.target.value)} placeholder="e.g. IN-RBI" />
      </Field>
      <Field label="As of" hint="ISO date the figures are quoted at. Blank = today.">
        <input value={asOf} onChange={(e) => setAsOf(e.target.value)} placeholder="yyyy-mm-dd" />
      </Field>
      <div className="btnrow">
        <Button kind="primary" onClick={submit} busy={busy} disabled={busy}>Run review</Button>
      </div>
    </>
  );
}

function ReviewDetail({ reviewRef, onChanged }: { reviewRef: string; onChanged: () => void }) {
  const { actor, notify } = useApp();
  const view = useAsync(() => icrCountryReview.get(reviewRef), [reviewRef]);
  const [drafts, setDrafts] = useState<Record<string, Draft>>({});
  const [proposalNote, setProposalNote] = useState("");
  const [decisionNote, setDecisionNote] = useState("");
  const [busy, setBusy] = useState<string | null>(null);

  const r = view.data?.review;
  const lines: any[] = view.data?.lines || [];

  // Seed one editable draft per reviewed FI from whatever is already proposed.
  useEffect(() => {
    const next: Record<string, Draft> = {};
    for (const l of lines) {
      next[l.applicationReference] = {
        outcome: (l.proposedOutcome as Outcome) || "RENEW",
        amount: l.proposedAmount != null ? String(l.proposedAmount) : "",
        rate: l.proposedRate != null ? String(l.proposedRate) : "",
        tenor: l.proposedTenorMonths != null ? String(l.proposedTenorMonths) : "12",
        expiry: l.proposedExpiryDate || "",
        note: l.proposalNote || "",
      };
    }
    setDrafts(next);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [view.data]);

  const ccy = r?.currency || lines.find((l) => l.currency)?.currency || "INR";
  const assessment = (r?.countryAssessment || {}) as Record<string, any>;
  const isDraft = r?.status === "DRAFT";
  const isProposed = r?.status === "RENEWAL_PROPOSED";
  const decided = r?.status === "COMPLETED" || r?.status === "PARTIAL";

  const setDraft = (ref: string, patch: Partial<Draft>) =>
    setDrafts((d) => ({ ...d, [ref]: { ...d[ref], ...patch } }));

  const run = async (key: string, fn: () => Promise<any>, ok: (v: any) => string) => {
    setBusy(key);
    try {
      const v = await fn();
      notify(ok(v));
      view.reload();
      onChanged();
    } catch (e: any) { notify(e.message, true); }
    finally { setBusy(null); }
  };

  const propose = () =>
    run("propose", () => icrCountryReview.propose(reviewRef, {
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
    }, actor),
      (v) => `Simultaneous renewal proposed — combined ${money(v.review.combinedProposedAmount, ccy)} routed to ${v.review.requiredAuthority}`);

  const decide = () =>
    run("decide", () => icrCountryReview.decide(reviewRef, decisionNote.trim() || undefined, actor),
      (v) => `${v.review.status}: ${v.renewedCount} renewed · ${v.declinedCount} declined · ${v.blockedCount} BLOCKED`);

  const cols: Col<any>[] = useMemo(() => [
    {
      key: "fi", header: "Financial institution", width: "22%",
      value: (l) => l.counterpartyName || l.counterpartyRef,
      render: (l) => (
        <div>
          <div style={{ fontWeight: 600 }}>{l.counterpartyName || l.counterpartyRef}</div>
          <div className="sub mono" style={{ marginBottom: 0 }}>{l.counterpartyRef} · {l.applicationReference}</div>
          <div className="sub" style={{ marginBottom: 0, fontSize: 11 }} title={l.tagSource || ""}>
            tagged by: {l.tagSource || "—"}
          </div>
          {(l.applicationStatus || l.limitNodeStatus) && (
            <div className="sub" style={{ marginBottom: 0, fontSize: 11 }}>
              deal {l.applicationStatus || "—"}
              {l.limitNodeStatus && l.limitNodeStatus !== "ACTIVE" && (
                <> · line <b style={{ color: "var(--warn)" }}>{l.limitNodeStatus}</b></>
              )}
            </div>
          )}
        </div>
      ),
    },
    {
      key: "grade", header: "Rating of record", align: "left",
      value: (l) => l.grade || "",
      render: (l) => (
        <div>
          {l.grade ? <GradeBadge grade={l.grade} /> : <Badge kind="warn">unrated</Badge>}{" "}
          {l.ratingConfirmed === true
            ? <Badge kind="ok">confirmed</Badge>
            : <Badge kind="warn">NOT confirmed</Badge>}
          {l.pd != null && <div className="sub mono" style={{ marginBottom: 0 }}>PD {(l.pd * 100).toFixed(2)}%</div>}
        </div>
      ),
    },
    {
      key: "line", header: "Line", align: "right",
      value: (l) => num(l.sanctionedAmount) ?? -1,
      render: (l) => <span className="mono">{money(l.sanctionedAmount, l.currency || ccy)}</span>,
    },
    {
      key: "util", header: "Utilisation", align: "right",
      value: (l) => num(l.outstanding) ?? -1,
      render: (l) => <span className="mono">{money(l.outstanding, l.currency || ccy)}</span>,
    },
    {
      key: "expiry", header: "Expiry",
      value: (l) => l.expiryDate || "",
      render: (l) => <span className="mono">{l.expiryDate ? fmt.date(l.expiryDate) : "not set"}</span>,
    },
    {
      key: "authority", header: "Authority (this FI)",
      value: (l) => l.requiredAuthority || "",
      render: (l) => (l.requiredAuthority
        ? <Badge>{l.requiredAuthority}</Badge>
        : <span className="sub">not yet routed</span>),
    },
    {
      key: "outcome", header: "Outcome",
      value: (l) => `${l.proposedOutcome || ""} ${l.outcomeStatus}`,
      render: (l) => (
        <div>
          <Badge kind={statusTone(l.outcomeStatus)}>{l.outcomeStatus}</Badge>{" "}
          {l.proposedOutcome && <Badge>{l.proposedOutcome}</Badge>}
          {l.decidedBy && (
            <div className="sub" style={{ marginBottom: 0 }}>by {l.decidedBy} ({l.deciderRole})</div>
          )}
          {l.applyNote && <div className="sub" style={{ marginBottom: 0, fontSize: 11 }}>{l.applyNote}</div>}
          {/* Anything the sanction instructs that this renewal did NOT push to the line of
              record — never left implied by a bare "applied". */}
          {l.outstandingInstruction && (
            <div className="sub" style={{ marginBottom: 0, fontSize: 11, color: "var(--warn)" }}>
              NOT YET APPLIED — {l.outstandingInstruction}
            </div>
          )}
          {l.outcomeStatus === "BLOCKED" && l.decisionNote && (
            <div className="sub" style={{ marginBottom: 0, fontSize: 11, color: "var(--warn)" }}>{l.decisionNote}</div>
          )}
        </div>
      ),
    },
  ], [ccy]);

  if (view.loading && !view.data) return <Card title="Loading review…"><div className="sub">Reading the sources of record…</div></Card>;
  if (view.error) return <Card title="Review unavailable"><div className="sub">{String(view.error)}</div></Card>;
  if (!r) return null;

  return (
    <>
      <Card
        title={`${r.country} — country ICR review ${r.reviewRef}`}
        sub={`As of ${r.asOfDate} · jurisdiction ${r.jurisdiction} · raised by ${r.raisedBy}`}
        right={<><Badge kind={statusTone(r.status)}>{r.status}</Badge> <DeterministicBadge /></>}
      >
        <div className="grid cols-4" style={{ marginBottom: 14 }}>
          <div className="card stat">
            <div className="label">FIs tagged</div>
            <div className="value">{r.fiCount}</div>
            <div className="delta">
              FI_ICR tag ∧ country of record
              {r.dealCount != null && r.dealCount !== r.fiCount && <> · {r.dealCount} deals</>}
            </div>
          </div>
          <div className="card stat">
            <div className="label">Combined line</div>
            <div className="value mono" style={{ fontSize: 22 }}>{money(r.combinedLineAmount, ccy)}</div>
            <div className="delta">sum of quoted lines</div>
          </div>
          <div className="card stat">
            <div className="label">Combined utilisation</div>
            <div className="value mono" style={{ fontSize: 22 }}>{money(r.combinedUtilisation, ccy)}</div>
            <div className="delta">sum of quoted utilisations</div>
          </div>
          <div className="card stat">
            <div className="label">Weakest rating</div>
            <div className="value">{r.worstGrade || "—"}</div>
            <div className="delta">rating of record</div>
          </div>
        </div>

        <div className="btnrow" style={{ marginBottom: 10 }}>
          <DeterministicBadge label="COUNTRY LIMIT · QUOTED" />
          <Unchanged label="SOURCES UNCHANGED" />
          <span className="sub" style={{ marginBottom: 0 }}>
            {assessment.source ? String(assessment.source) : "limit-service country limit"}
          </span>
        </div>
        {assessment.unavailableReason ? (
          <div className="sub" style={{ color: "var(--warn)" }}>
            Country assessment not readable — {String(assessment.unavailableReason)}. No figure is
            substituted; nothing here is a zero standing in for an unread source.
          </div>
        ) : (
          <div className="grid cols-4">
            <div><div className="label">Country limit</div><div className="mono">{money(assessment.overallLimit, ccy)}</div></div>
            <div><div className="label">Outstanding</div><div className="mono">{money(assessment.outstanding, ccy)}</div></div>
            <div><div className="label">Available</div><div className="mono">{money(assessment.available, ccy)}</div></div>
            <div><div className="label">External rating</div><div className="mono">{assessment.externalRating || "not on file"}</div></div>
          </div>
        )}

        {r.degraded && (
          <div className="sub" style={{ marginTop: 12, color: "var(--warn)" }}>
            <b>DEGRADED READS.</b> {r.degradationNote}
          </div>
        )}
        {!r.degraded && (view.data?.findings || []).length > 0 && (
          <ul className="sub" style={{ marginTop: 12, paddingLeft: 18 }}>
            {(view.data?.findings || []).map((f: string, i: number) => <li key={i}>{f}</li>)}
          </ul>
        )}
      </Card>

      <Card
        title="Country narrative"
        sub="Engine-assembled, advisory, human-confirmed — no model is called on this path. It quotes the figures beside it and moves none of them."
        right={<GovFlow lane="deterministic" ai="ENGINE DRAFTS" human="HUMAN CONFIRMS" note="advisory · non-binding" />}
      >
        <GovSplit
          advisoryLabel={`Country ICR narrative — ${r.commentaryStatus}`}
          advisory={
            <>
              {r.commentary
                ? <div style={{ whiteSpace: "pre-wrap", fontSize: 12.5, lineHeight: 1.55 }}>{r.commentary}</div>
                : <div className="sub" style={{ marginBottom: 0 }}>No narrative drafted yet.</div>}
              <div className="btnrow" style={{ marginTop: 12 }}>
                <Button onClick={() => run("draft", () => icrCountryReview.draftCommentary(reviewRef, actor),
                  () => "Advisory narrative drafted — no figure moved")}
                  busy={busy === "draft"} disabled={!!busy}>
                  {r.commentary ? "Re-draft (advisory)" : "Draft narrative (advisory)"}
                </Button>
                {r.commentaryStatus === "DRAFT" && (
                  <Button kind="primary"
                    onClick={() => run("confirm", () => icrCountryReview.confirmCommentary(reviewRef, actor),
                      () => "Narrative confirmed by " + actor)}
                    busy={busy === "confirm"} disabled={!!busy}>
                    Confirm narrative
                  </Button>
                )}
                {r.commentaryStatus === "CONFIRMED" && (
                  <Badge kind="ok">confirmed by {r.commentaryConfirmedBy}</Badge>
                )}
                <DeterministicBadge label="ADVISORY ONLY" />
              </div>
            </>
          }
          authLabel="Figures of record — combined line / utilisation / weakest grade"
          auth={
            <div className="grid cols-3">
              <div><div className="label">Combined line</div><div className="mono">{money(r.combinedLineAmount, ccy)}</div></div>
              <div><div className="label">Combined utilisation</div><div className="mono">{money(r.combinedUtilisation, ccy)}</div></div>
              <div><div className="label">Weakest grade</div><div className="mono">{r.worstGrade || "—"}</div></div>
            </div>
          }
        />
      </Card>

      <Card
        title={`Tagged financial institutions (${lines.length})`}
        sub="Every figure quoted from its source of record — limit-service for the line, utilisation and expiry; risk-service for the rating. Nothing on this row was recomputed here."
        right={<><DeterministicBadge /> <Unchanged label="UNCHANGED BY THIS REVIEW" /></>}
      >
        <DataTable
          id="icr-lines"
          columns={cols}
          rows={lines}
          rowKey={(l: any) => String(l.id)}
          initialPageSize={25}
          empty={<EmptyState glyph="◎" title="No FI is tagged to this country"
            sub="An FI joins a country review through the FI_ICR structure tag on its deal plus its counterparty country of record." />}
        />
      </Card>

      {lines.length > 0 && (
        <Card
          title="Simultaneous renewal"
          sub="One governed action. Every reviewed FI must carry an explicit outcome — a proposal that omits an FI is refused."
          right={<HumanBadge label="MAKER-CHECKER" />}
        >
          {isDraft && (
            <>
              <table className="table" style={{ width: "100%" }}>
                <thead>
                  <tr>
                    <th>Financial institution</th><th>Outcome</th>
                    <th className="num">Proposed line</th><th className="num">Rate</th>
                    <th className="num">Tenor (m)</th><th>Expiry</th><th>Note</th>
                  </tr>
                </thead>
                <tbody>
                  {lines.map((l) => {
                    const d = drafts[l.applicationReference];
                    if (!d) return null;
                    return (
                      <tr key={l.id}>
                        <td>
                          <div style={{ fontWeight: 600 }}>{l.counterpartyName || l.counterpartyRef}</div>
                          <div className="sub mono" style={{ marginBottom: 0 }}>
                            current {money(l.sanctionedAmount, l.currency || ccy)}
                          </div>
                        </td>
                        <td>
                          <Select value={d.outcome} onChange={(v) => setDraft(l.applicationReference, { outcome: v as Outcome })}
                            options={OUTCOMES} autoSingle={false} ariaLabel={`Outcome for ${l.counterpartyRef}`} />
                        </td>
                        <td className="num">
                          <input value={d.amount} onChange={(e) => setDraft(l.applicationReference, { amount: e.target.value })}
                            placeholder="blank = keep line" style={{ width: 130 }} />
                        </td>
                        <td className="num">
                          <input value={d.rate} onChange={(e) => setDraft(l.applicationReference, { rate: e.target.value })}
                            placeholder="e.g. 0.085" style={{ width: 90 }} />
                        </td>
                        <td className="num">
                          <input value={d.tenor} onChange={(e) => setDraft(l.applicationReference, { tenor: e.target.value })}
                            style={{ width: 70 }} />
                        </td>
                        <td>
                          <input value={d.expiry} onChange={(e) => setDraft(l.applicationReference, { expiry: e.target.value })}
                            placeholder="yyyy-mm-dd" style={{ width: 120 }} />
                        </td>
                        <td>
                          <input value={d.note} onChange={(e) => setDraft(l.applicationReference, { note: e.target.value })}
                            placeholder="rationale" style={{ width: 160 }} />
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
              <Field label="Proposal note">
                <input value={proposalNote} onChange={(e) => setProposalNote(e.target.value)}
                  placeholder="Why this country's FI book is renewed on these terms" />
              </Field>
              <div className="btnrow">
                <Button kind="primary" onClick={propose} busy={busy === "propose"} disabled={!!busy}>
                  Propose simultaneous renewal
                </Button>
                <span className="sub" style={{ marginBottom: 0 }}>
                  Proposed as <b>{actor}</b> — you will not be able to sanction it.
                </span>
              </div>
            </>
          )}

          {isProposed && (
            <>
              <div className="grid cols-3" style={{ marginBottom: 12 }}>
                <div><div className="label">Combined proposed exposure</div>
                  <div className="mono">{money(r.combinedProposedAmount, ccy)}</div></div>
                <div><div className="label">Required authority</div>
                  <div className="mono">{r.requiredAuthority}{r.committee ? ` · committee (quorum ${r.quorumRequired})` : ""}</div></div>
                <div><div className="label">Proposed by</div><div className="mono">{r.proposedBy}</div></div>
              </div>
              <div className="sub">
                <b>Routing:</b> {r.ruleApplied}
                {r.committeeLabel && <> · <b>{r.committeeLabel}</b> — {r.committeeComposition}</>}
              </div>
              <div className="sub">
                <b>Partial-failure rule.</b> Maker-checker and the combined authority band refuse the whole
                action. An individual FI that fails its own gate (rating of record not approver-confirmed,
                line unreadable, or its apply fails) is recorded <b>BLOCKED</b> with its reason while the
                other FIs proceed — the review then lands <b>PARTIAL</b>, never COMPLETED.
              </div>
              <Field label="Decision note">
                <input value={decisionNote} onChange={(e) => setDecisionNote(e.target.value)}
                  placeholder="Sanction rationale (recorded against every FI)" />
              </Field>
              <div className="btnrow">
                <Button kind="primary" onClick={decide} busy={busy === "decide"} disabled={!!busy}>
                  Sanction the renewal ({r.requiredAuthority})
                </Button>
                <span className="sub" style={{ marginBottom: 0 }}>
                  Sanctioning as <b>{actor}</b>. Refused (403) if you raised or proposed it, or hold less
                  than {r.requiredAuthority}.
                </span>
              </div>
            </>
          )}

          {decided && (
            <div>
              <div className="btnrow" style={{ marginBottom: 8 }}>
                <Badge kind={r.status === "PARTIAL" ? "warn" : "ok"}>{r.status}</Badge>
                <Badge kind="ok">{view.data?.renewedCount} renewed</Badge>
                <Badge>{view.data?.declinedCount} declined</Badge>
                <Badge kind={(view.data?.blockedCount || 0) > 0 ? "warn" : ""}>
                  {view.data?.blockedCount} blocked
                </Badge>
                <HumanBadge label={`SANCTIONED BY ${r.decidedBy} (${r.deciderRole})`} />
              </div>
              <div className="sub">
                {r.status === "PARTIAL"
                  ? "At least one FI failed its own gate and was NOT renewed; the rest proceeded. Every line above carries its own outcome, decider and reason."
                  : "Every FI on this review was decided and applied. Each line above carries its own named-human decision."}
              </div>
              {r.decisionNote && <div className="sub"><b>Note:</b> {r.decisionNote}</div>}
            </div>
          )}
        </Card>
      )}
    </>
  );
}
