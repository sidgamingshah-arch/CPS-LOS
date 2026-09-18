/**
 * Rating modifiers — parent / government / guarantee support uplift and the credit-policy notch
 * up/down. This is the ONE screen in the platform where a human can move the grade of record other
 * than through an override, so the governance story is the screen:
 *
 *   DETERMINISTIC (the notch is computed from the RATING_MODIFIER_POLICY master + the deal's own
 *   captured data — no AI anywhere on this path)
 *     → HUMAN-GATED (a PROPOSED modifier moves nothing; a DIFFERENT named human must confirm)
 *       → the MODEL GRADE stays UNCHANGED, always.
 *
 * The GovSplit frame therefore pairs the proposed movement with the model grade the model itself
 * produced, tagged UNCHANGED — the visual proof of the e2e's byte-identical assertion.
 */
import { Fragment, useEffect, useState } from "react";
import {
  origination, ratingModifiers, RatingModifierBoard, RatingModifierRow, RatingModifierWithdrawal,
} from "../api";
import { useApp } from "../app-context";
import {
  Badge, Button, Card, DeterministicBadge, EmptyState, Field, GradeBadge, HumanBadge, InfoDot,
  Select, Unchanged, useAsync,
} from "../ui";

const KINDS = [
  { code: "PARENT_SUPPORT", label: "Parent / group support" },
  { code: "GOVERNMENT_SUPPORT", label: "Government / sovereign support" },
  { code: "GUARANTEE_SUPPORT", label: "Third-party guarantee support" },
  { code: "CREDIT_POLICY", label: "Credit-policy notch up/down" },
];

const pct = (v: any) => (typeof v === "number" ? `${(v * 100).toFixed(2)}%` : "—");
const signed = (n: any) => (typeof n === "number" ? (n > 0 ? `+${n}` : `${n}`) : "—");
/** Canonical convention: positive = DOWNGRADE. Say so in words so nobody mis-reads the sign. */
const movement = (n: number) =>
  n === 0 ? "no movement" : n < 0 ? `${Math.abs(n)}-notch UPGRADE` : `${n}-notch DOWNGRADE`;

/**
 * `Rating.overrideNotches` carries the platform's LEGACY, INVERTED sign (positive = UPGRADE,
 * measured from the MODEL grade) — the opposite of the canonical convention `movement` above speaks.
 * Rendering it through `signed`/`movement` beside a canonical figure would read as exactly the wrong
 * direction, so it is spelled out in words instead of shown as a bare signed number.
 */
const overrideText = (legacyNotches: number) =>
  legacyNotches === 0
    ? "override (no deviation from the model grade)"
    : `override ${Math.abs(legacyNotches)} notch(es) ${legacyNotches > 0 ? "BETTER" : "WORSE"} than the model grade`;

/** CONFIRMED is applied; REJECTED never was; PROPOSED and SUPERSEDED both want attention. */
const statusTone = (s: string) =>
  s === "CONFIRMED" ? "ok" : s === "REJECTED" ? "bad" : "warn";

/**
 * The BEFORE-THE-LOSS warning. A re-score or an override sets the grade of record absolutely, so it
 * withdraws every CONFIRMED modifier on the row — and a re-score is exactly what the platform asks
 * for after a segment reclassification, so an analyst following the instruction can lose uplift two
 * named humans signed off without ever being told. `withdrawalAtRisk` comes from the server (the
 * same summary the RATING_MODIFIER_SUPERSEDED audit event carries); nothing here is derived
 * client-side, and the warning never blocks anything — visibility, not a gate.
 *
 * It speaks for the CONFIRMED rows only, which is what the server measures: a PROPOSED modifier has
 * moved nothing, so nothing is withdrawn from it (a re-score refuses its confirm instead, in the
 * queue). No banner therefore means "no confirmed adjustment is at stake", not "no modifier exists".
 */
function WithdrawalWarning({ w }: { w?: RatingModifierWithdrawal | null }) {
  if (!w || !w.count) return null;
  // A withdrawal is only a LOSS when there is uplift in it. A confirmed credit-policy DOWNGRADE that
  // a re-score removes makes the grade of record BETTER, so it is stated plainly and not dressed as
  // a red loss warning — the same reason the server splits `upliftNotches` out from `notches`.
  const losesUplift = w.upliftNotches < 0;
  return (
    <div className={losesUplift ? "alert err" : "alert info"} style={{ marginTop: 12, marginBottom: 0 }}>
      <span className="btnrow" style={{ gap: 6, marginBottom: 6 }}>
        <Badge kind={losesUplift ? "warn" : ""}>
          {losesUplift ? "CONFIRMED UPLIFT AT RISK" : "CONFIRMED MODIFIER WILL BE WITHDRAWN"}
        </Badge>
        <HumanBadge label="MAKER ≠ CHECKER SIGN-OFF" />
      </span>
      <div>
        <b>{w.count} CONFIRMED modifier{w.count === 1 ? "" : "s"}</b>{" "}
        ({signed(w.notches)} notch{losesUplift ? `, of which ${signed(w.upliftNotches)} uplift` : ""}
        {w.kinds.length ? ` · ${w.kinds.join(", ")}` : ""}) will be <b>WITHDRAWN</b> the moment this
        deal is <b>re-scored or overridden</b> — both set the grade of record absolutely, so the rows
        go SUPERSEDED and {losesUplift ? "the uplift" : "the adjustment"} stops applying to any figure.
      </div>
      <div className="prov" style={{ marginTop: 6 }}>
        Sign-off set aside: <b>{w.confirmedBy.length ? w.confirmedBy.join(", ") : "—"}</b>
        {w.parties.length ? <> · credit enhancement from <b>{w.parties.join(", ")}</b> stops counting
          (and becomes re-bankable by a new modifier)</> : null}
        . Nothing is deleted: the rows are retained SUPERSEDED with their reason, the movement stays
        on the append-only rating history, and the withdrawal is stamped to the human who caused it.
      </div>
    </div>
  );
}

/** The superseded row's own explanation, so a reader is not left guessing why it stopped mattering. */
const supersedeHint = (m: RatingModifierRow) =>
  m.status === "SUPERSEDED"
    ? m.supersededReason || "A later override set the grade of record absolutely."
    : null;

export default function RatingModifiers() {
  const { actor, notify, ref: ctxRef } = useApp();
  const apps = useAsync(() => origination.list(), []);
  const [ref, setRef] = useState(ctxRef ?? "");
  const [board, setBoard] = useState<RatingModifierBoard | null>(null);
  const [kind, setKind] = useState("GUARANTEE_SUPPORT");
  const [reasonCode, setReasonCode] = useState("");
  const [parentRef, setParentRef] = useState("");
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [open, setOpen] = useState<number | null>(null);

  const load = async (r: string) => {
    if (!r) { setBoard(null); return; }
    try { setBoard(await ratingModifiers.board(r)); }
    catch (e: any) { notify(e.message, true); setBoard(null); }
  };
  useEffect(() => { load(ref); /* eslint-disable-next-line */ }, [ref]);

  const policy = board?.policy ?? null;
  const payload: Record<string, any> = policy?.payload ?? {};
  const upliftCaps: Record<string, any> = payload.maxUpliftNotches ?? {};
  const downCaps: Record<string, any> = payload.maxDowngradeNotches ?? {};
  const reasons: any[] = payload.creditPolicy?.reasons ?? [];
  const rating = board?.rating ?? null;

  const propose = async () => {
    try {
      setBusy(true);
      const m = await ratingModifiers.propose(ref, {
        kind,
        reasonCode: kind === "CREDIT_POLICY" ? reasonCode : undefined,
        parentApplicationReference: kind === "PARENT_SUPPORT" ? parentRef : undefined,
        note: note || undefined,
      }, actor);
      notify(`${m.kind} proposed — ${movement(m.notchAdjustment)} (nothing has moved yet)`);
      setNote("");
      await load(ref);
    } catch (e: any) { notify(e.message, true); } finally { setBusy(false); }
  };

  const decide = async (m: RatingModifierRow, action: "confirm" | "reject") => {
    try {
      setBusy(true);
      if (action === "confirm") {
        const done = await ratingModifiers.confirm(m.id, note || undefined, actor);
        notify(`Confirmed — grade of record is now ${done.gradeAfter} (model grade unchanged)`);
      } else {
        await ratingModifiers.reject(m.id, note || undefined, actor);
        notify("Rejected — the grade of record is unchanged");
      }
      setNote("");
      await load(ref);
    } catch (e: any) { notify(e.message, true); } finally { setBusy(false); }
  };

  return (
    <div className="grid">
      <div className="gov-banner">
        <strong>RATING MODIFIERS <InfoDot text={<>
          Parent / government / guarantee support and the credit-policy notch. The notch is
          <b> computed</b> from the RATING_MODIFIER_POLICY master and the deal's own captured data —
          no AI is involved. A proposed modifier moves <b>nothing</b>; only a confirm by a
          <b> different named human</b> (who must hold the same notch authority an override of that
          size needs) moves the grade of record. The <b>model grade is never touched</b>.
        </>} /></strong>
        <span style={{ marginLeft: 16 }} className="btnrow">
          <DeterministicBadge label="DETERMINISTIC · POLICY-BOUNDED" />
          <HumanBadge label="HUMAN CONFIRMS · MAKER ≠ CHECKER" />
          <Unchanged label="MODEL GRADE UNCHANGED" />
        </span>
      </div>

      <Card title="Deal">
        <Field label="Application">
          <Select value={ref} onChange={setRef} placeholder="— select a deal —"
            options={(apps.data || []).map((a: any) => ({
              code: a.reference, label: `${a.reference} · ${a.counterpartyName}`,
            }))} />
        </Field>
      </Card>

      {!ref && <EmptyState glyph="◎" title="Select a rated deal"
        sub="A modifier attaches to the deal's rating of record — rate the deal first." />}

      {board && rating && (
        <>
          <Card title="Grade of record" sub="Read verbatim from the rating — never recomputed here."
            right={<span className="btnrow" style={{ gap: 6 }}>
              <Badge kind={rating.confirmed ? "ok" : "warn"}>
                {rating.confirmed ? "CONFIRMED" : "CONFIRMATION OPEN"}
              </Badge>
              <DeterministicBadge />
            </span>}>
            {/* The signature split, used here for its DETERMINISTIC → UNCHANGED reading: the
                movement the policy computed on the left, the model's own grade on the right. */}
            <div className="gov-split">
              <div className="gov-pane">
                <div className="gov-pane-head">
                  <DeterministicBadge label="POLICY-COMPUTED" /> <span>grade of record</span>
                </div>
                <div className="gov-pane-body">
                  <div style={{ fontSize: 26, fontWeight: 700 }}>
                    <GradeBadge grade={rating.finalGrade} />
                  </div>
                  <div className="prov">
                    PD {pct(rating.pd)} · LGD {pct(rating.lgd)} · EAD {rating.ead.toLocaleString()}
                  </div>
                  <div className="prov">
                    modifier notches applied: <b>{signed(rating.modifierNotches ?? 0)}</b>
                    {" "}({movement(rating.modifierNotches ?? 0)})
                    {rating.overridden ? ` · ${overrideText(rating.overrideNotches)}` : ""}
                  </div>
                </div>
              </div>
              <div className="gov-arrow" aria-hidden="true">→</div>
              <div className="gov-pane auth">
                <div className="gov-pane-head"><DeterministicBadge label="MODEL" /> <Unchanged /></div>
                <div className="gov-pane-body">
                  <div className="gov-auth-label">model grade (never touched by a modifier)</div>
                  <div style={{ fontSize: 26, fontWeight: 700 }}>
                    <GradeBadge grade={rating.modelGrade} />
                  </div>
                  <div className="prov">score {rating.modelScore.toFixed(1)} · rating #{rating.ratingId}</div>
                </div>
              </div>
            </div>
            <WithdrawalWarning w={board.withdrawalAtRisk} />
          </Card>

          <Card title="Policy in force"
            sub={policy
              ? `${policy.masterType} · ${policy.recordKey}${policy.jurisdiction ? ` @ ${policy.jurisdiction}` : " (default line)"} · v${policy.version}`
              : "No RATING_MODIFIER_POLICY record resolved — a modifier cannot be computed."}
            right={policy ? <Badge kind="ok">v{policy.version}</Badge> : <Badge kind="bad">absent</Badge>}>
            {policy ? (
              <div style={{ overflowX: "auto" }}>
                <table>
                  <thead><tr><th>Kind</th><th className="num">Max uplift</th>
                    <th className="num">Max downgrade</th><th>Notes</th></tr></thead>
                  <tbody>
                    {KINDS.map((k) => (
                      <tr key={k.code}>
                        <td>{k.label} <small className="prov mono">{k.code}</small></td>
                        <td className="num">{upliftCaps[k.code] ?? 0}</td>
                        <td className="num">{downCaps[k.code] ?? 0}</td>
                        <td className="prov">
                          {k.code === "PARENT_SUPPORT"
                            ? `method ${payload.parentSupport?.method ?? "—"} · min parent grade ${payload.parentSupport?.minParentGrade ?? "—"}`
                            : k.code === "GUARANTEE_SUPPORT"
                              ? (payload.guaranteeSupport?.coverageThresholds ?? [])
                                .map((t: any) => `≥${Math.round((t.minCoverage ?? 0) * 100)}% → ${t.notches}`).join(" · ")
                              : k.code === "GOVERNMENT_SUPPORT"
                                ? `public-sector ${payload.governmentSupport?.publicSectorNotches ?? 0} notch · ${(payload.governmentSupport?.coverageThresholds ?? []).map((t: any) => `≥${Math.round((t.minCoverage ?? 0) * 100)}% → ${t.notches}`).join(" · ")}`
                                : reasons.map((r: any) => `${r.code} ${r.direction === "UPGRADE" ? "-" : "+"}${r.notches}`).join(" · ")}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
                <div className="prov" style={{ marginTop: 6 }}>
                  Cumulative uplift cap {payload.maxTotalUpliftNotches ?? "—"} ·
                  {" "}max distance from the model grade {payload.maxTotalNotchesFromModelGrade ?? "—"} ·
                  {" "}uplift may cross investment grade: <b>{payload.allowCrossInvestmentGrade ? "yes" : "no"}</b>
                </div>
              </div>
            ) : (
              <EmptyState glyph="⚠" title="No policy resolved"
                sub="Seed or author a RATING_MODIFIER_POLICY master record for this jurisdiction / segment." />
            )}
          </Card>

          <Card title="Propose a modifier"
            sub="The engine computes the notch; you choose only the kind, the parent, or the catalogued reason.">
            <div className="grid cols-3">
              <Field label="Kind">
                <Select value={kind} onChange={setKind} options={KINDS} autoSingle={false} />
              </Field>
              {kind === "PARENT_SUPPORT" && (
                <Field label="Parent application" hint="The uplift anchors on the parent's rating of record.">
                  <Select value={parentRef} onChange={setParentRef} placeholder="— select the parent deal —"
                    options={(apps.data || [])
                      .filter((a: any) => a.reference !== ref)
                      .map((a: any) => ({ code: a.reference, label: `${a.reference} · ${a.counterpartyName}` }))} />
                </Field>
              )}
              {kind === "CREDIT_POLICY" && (
                <Field label="Policy reason" hint="Direction and magnitude come from the policy, not from you.">
                  <Select value={reasonCode} onChange={setReasonCode} placeholder="— select a reason —"
                    options={reasons.map((r: any) => ({
                      code: r.code,
                      label: `${r.label ?? r.code} (${r.direction === "UPGRADE" ? "-" : "+"}${r.notches})`,
                    }))} />
                </Field>
              )}
              <Field label="Note (optional)">
                <input value={note} onChange={(e) => setNote(e.target.value)} placeholder="Rationale for the file" />
              </Field>
            </div>
            <div className="btnrow" style={{ marginTop: 8 }}>
              <Button kind="primary" busy={busy} disabled={!policy} onClick={propose}>
                Compute &amp; propose
              </Button>
              <span className="prov">
                Proposing persists a PROPOSED row and moves nothing — the grade of record stays
                {" "}<b>{rating.finalGrade}</b> until a different human confirms.
              </span>
            </div>
          </Card>

          <Card title="Modifiers" sub="Newest first. Only a CONFIRMED row has moved the grade of record."
            right={<Badge kind="">{board.modifiers.length} row(s)</Badge>}>
            {board.modifiers.length === 0 ? (
              <EmptyState glyph="◌" title="No modifiers on this deal"
                sub="Propose one above; nothing moves until it is confirmed." />
            ) : (
              <div style={{ overflowX: "auto" }}>
                <table>
                  <thead><tr>
                    <th>Kind</th><th>Status</th><th>Movement</th><th className="num">Computed</th>
                    <th className="num">Granted</th><th>Grade</th><th>PD</th><th>Policy</th>
                    <th>Humans</th><th></th>
                  </tr></thead>
                  <tbody>
                    {board.modifiers.map((m) => (
                      <Fragment key={m.id}>
                        <tr>
                          <td>{m.kind}{m.reasonCode && m.reasonCode !== m.kind
                            ? <small className="prov mono"> {m.reasonCode}</small> : null}</td>
                          <td><Badge kind={statusTone(m.status)}>{m.status}</Badge></td>
                          <td>{movement(m.notchAdjustment)}</td>
                          <td className="num">{signed(m.requestedNotches)}</td>
                          <td className="num">
                            {signed(m.notchAdjustment)}
                            {m.capApplied ? <Badge kind="warn">CAPPED</Badge> : null}
                          </td>
                          <td>
                            <GradeBadge grade={m.gradeBefore} /> → <GradeBadge grade={m.gradeAfter} />
                            {/* A SUPERSEDED row DID move the grade once — a later override then set
                                the grade of record absolutely. Tagging it "NOT APPLIED" would
                                contradict the rating history that records the movement it made. */}
                            {m.status === "PROPOSED" || m.status === "REJECTED"
                              ? <Unchanged label="NOT APPLIED" /> : null}
                            {m.status === "SUPERSEDED"
                              ? <Badge kind="warn">NO LONGER APPLIED</Badge> : null}
                          </td>
                          <td className="prov">
                            {pct(m.pdBefore)}{m.pdAfter != null ? ` → ${pct(m.pdAfter)}` : ""}
                          </td>
                          <td className="prov mono">{m.policyRecordKey} v{m.policyVersion}</td>
                          <td className="prov">
                            proposed {m.proposedBy}
                            {m.confirmedBy ? <> · confirmed <b>{m.confirmedBy}</b></> : null}
                            {m.rejectedBy ? <> · rejected {m.rejectedBy}</> : null}
                          </td>
                          <td>
                            <span className="btnrow" style={{ gap: 4 }}>
                              <Button kind="subtle" onClick={() => setOpen(open === m.id ? null : m.id)}>
                                {open === m.id ? "Hide inputs" : "Inputs"}
                              </Button>
                              {m.status === "PROPOSED" && (
                                <>
                                  <Button kind="primary" busy={busy} onClick={() => decide(m, "confirm")}>
                                    Confirm
                                  </Button>
                                  <Button kind="subtle" busy={busy} onClick={() => decide(m, "reject")}>
                                    Reject
                                  </Button>
                                </>
                              )}
                            </span>
                          </td>
                        </tr>
                        {open === m.id && (
                          <tr>
                            <td colSpan={10}>
                              <div className="prov" style={{ marginBottom: 4 }}>
                                Deterministic inputs the notch was computed from, and the policy record
                                that bounded it — model grade at propose <b>{m.modelGradeAtPropose}</b>.
                              </div>
                              {supersedeHint(m) && (
                                <div className="prov" style={{ marginBottom: 4 }}>
                                  <b>Superseded:</b> {supersedeHint(m)} The movement it made is still on
                                  the rating history; it no longer affects any figure.
                                </div>
                              )}
                              <pre className="mono" style={{ whiteSpace: "pre-wrap", margin: 0 }}>
                                {JSON.stringify(m.inputs ?? {}, null, 2)}
                              </pre>
                            </td>
                          </tr>
                        )}
                      </Fragment>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </Card>
        </>
      )}
    </div>
  );
}
