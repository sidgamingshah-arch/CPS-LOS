/**
 * RarocCase — the STANDALONE RAROC workflow.
 *
 * Everything RAROC used to be reachable only through a booked deal. This screen prices a
 * prospective transaction that has no deal yet: a pricer captures the facility, cover, limit
 * context, guarantor, group, an assumed / quoted rating and a repayment profile, and the case is
 * priced by the SAME deterministic engines the deal path calls (CapitalEngine · FtpService ·
 * PricingEngine · the RATING_PD_MAP / LGD_MAP / CAPITAL_SA / ECRA_MAPPING / PRICING packs).
 *
 * Governance (contract §3): every figure here is DETERMINISTIC — no model touches this screen, so
 * the header declares only the det and human lanes. A case may be seeded from an existing deal,
 * which records provenance only: pricing a case never creates or moves a booked deal's pricing or
 * capital of record, and attaching a case to a deal is a named-human transition (confirmed in a
 * dialog). RAROC cases are not deal-owned records (§2.4), so the header carries a labelled case
 * picker, pre-filtered to the active deal when there is one.
 */
import { useEffect, useMemo, useState } from "react";
import type { ReactNode } from "react";
import { config, fmt, rarocCases, risk } from "../api";
import type { RarocCaseInputs, RarocCaseRow } from "../api";
import { useApp } from "../app-context";
import { useCodes } from "../code-values";
import {
  Badge, Button, Card, DataTable, DegradedNotice, DeterministicBadge, EmptyState, EntityPicker,
  ErrorState, Field, GateButton, GovSplit, GradeBadge, HumanBadge, InfoDot, KeyValue, LoadingState,
  NavLink, Notice, PageHeader, Panel, RefusalNotice, Select, Stat, StatGrid, StatusChip, SubjectLink,
  Tabs, useAction, useAsync, useCanOpen, useDeals, useFocus,
} from "../ui";
import type { Col, EntityPickerItem, SelectOption } from "../ui";
import { CapitalTraceView, PricingBreakdownView, ratioPct } from "./engine-trace";

/*
 * GOVERNED VOCABULARIES come from their masters, never from a literal in this file.
 *   grade        -> CODE_VALUE GRADE_SCALE    (useCodes)
 *   segment      -> CODE_VALUE SEGMENT
 *   sector       -> CODE_VALUE SECTOR
 *   currency     -> CODE_VALUE CURRENCY
 *   facilityType -> CODE_VALUE FACILITY_TYPE  (the ONE canonical facility-type vocabulary; a local
 *                                              list here is how three of them drifted apart before)
 *   collateralType -> CODE_VALUE COLLATERAL_TYPE (it reaches RatingEngine.lgd and CapitalEngine's
 *                                              CRM, so a local list here moves LGD and RWA)
 *   jurisdiction -> the JurisdictionProfile master via config.jurisdictions()
 * An admin re-orders / renames / extends these under maker-checker, and this screen follows —
 * which is also why there is no hardcoded fallback: a built-in list would quietly disagree with the
 * server that validates against the master. See `governed()` for what happens when a master has not
 * loaded, or holds a different vocabulary than a stored case row does.
 *
 * The two lists BELOW are deliberately NOT masters, each for its own reason: RATING_SOURCES is the
 * RarocCase.RatingSource enum and REPAYMENT_PROFILES is RarocCaseService.REPAYMENT_PROFILES — both
 * code-level vocabularies the server validates against its own constants, so a master would be a
 * second source of truth.
 *
 * NO DEFAULTS ON FIGURE INPUTS (contract §7.3 / §2.9): amount, tenor, DSCR, jurisdiction, segment,
 * facility type, currency and grade all start EMPTY and are required. A pre-typed amount or an
 * assumed "BBB" is a fabricated figure input that a hurried pricer would submit unread.
 */
// ui-contract: allow raw-vocab — RarocCaseService.REPAYMENT_PROFILES, server-side constant, no CODE_VALUE domain
const REPAYMENT_PROFILES = ["BULLET", "AMORTISING", "STRUCTURED", "REVOLVING",
  "MORATORIUM_THEN_AMORTISING"];
// ui-contract: allow raw-vocab — RarocCase.RatingSource enum, server-side constant, no CODE_VALUE domain
const RATING_SOURCES = ["ASSUMED", "QUOTED", "DEAL_RATING"];

/** Every input is held as a string so a half-typed number never coerces to a silent zero. */
type Form = Record<string, string> & { secured: string; dueDiligenceDone: string };

const BLANK: Form = {
  counterpartyName: "", counterpartyRef: "",
  jurisdiction: "", segment: "", sector: "",
  facilityType: "", requestedAmount: "", currency: "", tenorMonths: "",
  collateralType: "", collateralValue: "", secured: "",
  repaymentProfile: "", moratoriumMonths: "",
  limitReference: "", limitHeadroom: "",
  guarantorName: "", guaranteeAmount: "",
  groupReference: "", groupName: "",
  // ASSUMED is the honest provenance of a grade a pricer types; it is a label, not a figure.
  assumedGrade: "", ratingSource: "ASSUMED", assumedDscr: "",
  // "No" is the conservative declaration (the DD uplift applies until evidence is declared).
  dueDiligenceDone: "no", notes: "",
};

/** A blank / malformed number must surface as an error, never as 0. */
function num(raw: string): number | null {
  const t = (raw ?? "").trim();
  if (t === "") return null;
  const n = Number(t);
  return Number.isFinite(n) ? n : null;
}
/** An OPTIONAL amount / count: blank declares "none" (0) — the hint says so; garbage stays an error. */
function optNum(raw: string): number | null {
  return (raw ?? "").trim() === "" ? 0 : num(raw);
}

/** "" for a null/undefined field, so a loaded case never puts "null" in an input box. */
const s = (v: unknown) => (v === null || v === undefined ? "" : String(v));

/**
 * A governed dropdown's option list: the master's vocabulary, PLUS the value the form is actually
 * holding whenever the master does not contain it.
 *
 * Without that second part the screen can show one thing and send another. `useCodes` negative-caches
 * an empty list when config-service is unreachable, and a stored case can legitimately carry a code
 * an admin has since retired (FACILITY_TYPE deliberately no longer offers the PROJECT_FINANCE alias,
 * for instance) — in both cases a bare master list renders blank while the form still submits the
 * value underneath. Surfacing it, labelled for what it is, keeps the control honest: the pricer sees
 * exactly what will be sent and can change it deliberately.
 */
function governed(values: { code: string; label: string }[], current: string): SelectOption[] {
  const opts = values.map((v) => ({ code: v.code, label: v.label || v.code }));
  if (!current || opts.some((o) => o.code === current)) return opts;
  return [...opts, {
    code: current,
    label: `${current} — ${opts.length ? "not in master" : "master unavailable"}`,
  }];
}
const humanise = (list: string[]): SelectOption[] =>
  list.map((c) => ({ code: c, label: c.replace(/_/g, " ").toLowerCase().replace(/^\w/, (x) => x.toUpperCase()) }));

/** Hint shown under a governed dropdown whose master did not load. */
const MASTER_DOWN = "Master unavailable — only the current value is offered; reload once "
  + "config-service is reachable.";

/**
 * Load a case row INTO the form. Without this the form and the selected case drift apart, and a
 * "Re-quote" would merge the form's (unrelated) values over the case's captured inputs and
 * silently rewrite the quote.
 */
function formFromRow(r: RarocCaseRow): Form {
  return {
    counterpartyName: s(r.counterpartyName), counterpartyRef: s(r.counterpartyRef),
    jurisdiction: s(r.jurisdiction), segment: s(r.segment), sector: s(r.sector),
    facilityType: s(r.facilityType), requestedAmount: s(r.requestedAmount),
    currency: s(r.currency), tenorMonths: s(r.tenorMonths),
    collateralType: s(r.collateralType), collateralValue: s(r.collateralValue),
    secured: r.secured ? "yes" : "no",
    repaymentProfile: s(r.repaymentProfile), moratoriumMonths: s(r.moratoriumMonths),
    limitReference: s(r.limitReference), limitHeadroom: s(r.limitHeadroom),
    guarantorName: s(r.guarantorName), guaranteeAmount: s(r.guaranteeAmount),
    groupReference: s(r.groupReference), groupName: s(r.groupName),
    assumedGrade: s(r.assumedGrade), ratingSource: s(r.ratingSource),
    assumedDscr: s(r.assumedDscr),
    dueDiligenceDone: r.dueDiligenceDone ? "yes" : "no",
    notes: s(r.notes),
  };
}

/** A case relates to a deal when it is attached to it or was seeded from it. */
const relatesTo = (r: RarocCaseRow, ref?: string) =>
  !!ref && (r.applicationReference === ref || r.seededFromReference === ref);

/**
 * Copy that names another screen: a NavLink where this identity can open it, else the same words
 * as plain text — NavLink renders nothing for an out-of-scope screen, which would leave a sentence
 * (or a rule-pack name) with a hole in it.
 */
function ScreenRef({ to, opts, children }: { to: string; opts?: { focus?: string }; children: ReactNode }) {
  return useCanOpen(to) ? <NavLink to={to} opts={opts}>{children}</NavLink> : <>{children}</>;
}

/* ------------------------------------------------------------------ deal picker (seed / attach) */

/**
 * The DealContextBar's picker shape (contract §2.2 — `HLX-… · <Counterparty> · <STATUS>`, recent
 * deals first) for a write PARAMETER: the deal to seed from, or the deal to attach to. It defaults to
 * the active deal but never changes it — choosing here selects the target of one write only.
 */
function DealPick({ label, value, onChange, hint }: {
  label: string; value: string; onChange: (ref: string) => void; hint?: string;
}) {
  const { recentDeals } = useApp();
  const { deals, loading, error } = useDeals();
  const items = useMemo<EntityPickerItem[]>(() => deals.map((d: any) => ({
    id: String(d.reference), label: String(d.reference),
    sublabel: d.counterpartyName ?? undefined, meta: d.status ?? undefined,
  })), [deals]);
  return (
    <div className="stack gap-6">
      <EntityPicker label={label} items={items} value={value || null} onChange={onChange}
        loading={loading && deals.length === 0} recentIds={recentDeals} placeholder="Select a deal" />
      {hint && <div className="small muted">{hint}</div>}
      {error && <DegradedNotice source="Deal list" error={error}>the picker cannot list deals</DegradedNotice>}
    </div>
  );
}

/* ------------------------------------------------------------------ the deal's pricing of record */

/**
 * Beside an ATTACHED case: the deal's own pricing of record, which attaching did not write (the
 * server stamps `authoritativeFiguresTouched: false` on the attach trail). GovSplit puts the quote
 * (deterministic, but not of record for the deal) on the left and the figure of record on the right.
 */
function AttachedBeside({ row }: { row: RarocCaseRow }) {
  const dealRef = row.applicationReference as string;
  const q = useAsync(() => risk.summary(dealRef), [dealRef]);
  const pricing = q.data?.pricing ?? null;
  if (q.loading && !q.data) return <LoadingState label={`Loading ${dealRef}'s pricing of record`} rows={2} />;
  if (q.error && q.errorStatus !== 404) {
    return <ErrorState what={`${dealRef}'s pricing of record`} error={q.error} status={q.errorStatus} onRetry={q.reload} />;
  }
  if (!pricing) {
    return (
      <EmptyState glyph="◎" title={`${dealRef} has no pricing of record yet`}
        sub="The deal is priced by the deterministic engine after rating and capital — attaching this quote did not price it."
        action={<NavLink to="pricinglab" deal={dealRef} kind="button">Open Pricing Lab →</NavLink>} />
    );
  }
  return (
    <GovSplit
      advisoryLane="det"
      advisoryLabel={`Case quote · ${row.caseRef}`}
      advisory={<KeyValue keyPrefix="quote" items={[
        ["Recommended rate", <span className="num">{ratioPct(row.recommendedRate)}</span>],
        ["RAROC", <span className="num">{fmt.pct(row.raroc, 1)}</span>],
        ["Hurdle", <StatusChip status={row.belowHurdle ? "BELOW_HURDLE" : "MEETS_HURDLE"} />],
      ]} />}
      authLabel={`Pricing of record · ${dealRef}`}
      authBadgeLabel="OF RECORD"
      unchangedLabel="PRICING OF RECORD · PRESERVED"
      auth={<>
        <KeyValue keyPrefix="record" items={[
          ["Recommended rate", <span className="num">{ratioPct(pricing.recommendedRate)}</span>],
          ["RAROC", <span className="num">{fmt.pct(pricing.raroc, 1)}</span>],
          ["Hurdle", <StatusChip status={pricing.belowHurdle ? "BELOW_HURDLE" : "MEETS_HURDLE"} />],
        ]} />
        <div className="mt-8"><NavLink to="pricinglab" deal={dealRef} kind="chip">Pricing Lab →</NavLink></div>
      </>}
    />
  );
}

/* ------------------------------------------------------------------ the screen */

type Mode = "inputs" | "seed";

export default function RarocCase() {
  const ctx = useApp();
  const { actor } = ctx;
  const list = useAsync(() => rarocCases.list(), []);
  const action = useAction();
  // The governed vocabularies. Jurisdiction comes from the JurisdictionProfile master (the same
  // source Governance / RulePacks / Counterparties read) — those are the profiles whose CAPITAL_SA /
  // ECRA / PRICING / PD / LGD packs the case is actually priced on, so offering anything else would
  // offer a jurisdiction with no packs behind it. The rest come from CODE_VALUE.
  const jurisdictions = useAsync<any[]>(() => config.jurisdictions(), []);
  const jurisdictionMaster = (jurisdictions.data ?? []).map((j: any) => ({
    code: String(j.code), label: `${j.code} · ${j.name ?? ""}`.trim(),
  }));
  const segmentMaster = useCodes("SEGMENT");
  const sectorMaster = useCodes("SECTOR");
  const currencyMaster = useCodes("CURRENCY");
  const facilityTypeMaster = useCodes("FACILITY_TYPE");
  const gradeMaster = useCodes("GRADE_SCALE");
  const collateralTypeMaster = useCodes("COLLATERAL_TYPE");

  const [mode, setMode] = useState<Mode>("inputs");
  // Write PARAMETERS that default to the active deal (derived, never seeded from it — §2.1).
  const [seedPick, setSeedPick] = useState<string | null>(null);
  const [attachPick, setAttachPick] = useState<string | null>(null);
  const seedRef = (seedPick ?? ctx.ref ?? "").trim();
  const attachRef = (attachPick ?? ctx.ref ?? "").trim();

  const [form, setForm] = useState<Form>(BLANK);
  const [selected, setSelected] = useState<RarocCaseRow | null>(null);
  const [showTrace, setShowTrace] = useState(false);
  const [showAll, setShowAll] = useState(false);
  const [missing, setMissing] = useState<string | null>(null);

  const set = (k: keyof Form, v: string) => setForm((f) => ({ ...f, [k]: v }));

  const rows = list.data ?? [];
  const scoped = !!ctx.ref && !showAll;
  const visible = scoped ? rows.filter((r) => relatesTo(r, ctx.ref)) : rows;
  // A new active deal re-applies the deal scope (the "Show all" choice was for the previous deal).
  useEffect(() => { setShowAll(false); }, [ctx.ref]);

  /** Adopt a server row as the selected case AND as the form, so the two never drift apart. */
  function adopt(r: RarocCaseRow) {
    setSelected(r);
    setForm(formFromRow(r));
    setMode("inputs");
  }

  /** Load a case into the detail panes and the form. A focused case on another deal re-scopes. */
  async function openCase(caseRef: string, fromFocus = false) {
    try {
      const r = await rarocCases.get(caseRef);
      setMissing(null);
      if (fromFocus && r.applicationReference && r.applicationReference !== ctx.ref) {
        ctx.setDeal(r.applicationReference);           // §2.6: focus wins; the record's deal first
      } else if (ctx.ref && !relatesTo(r, ctx.ref)) {
        setShowAll(true);                              // a standalone case is listed under "all"
      }
      adopt(r);
    } catch (e: any) {
      if (e?.status === 404) setMissing(caseRef);
      else ctx.notify(e?.message ?? "Could not load the case", "err");
    }
  }
  useFocus("case", (id) => { void openCase(id, true); });

  function newCase() {
    setSelected(null);
    setForm(BLANK);
    setMode("inputs");
    setShowTrace(false);
  }

  /*
   * DEAL_RATING is a factual claim — "this grade was copied from the seed deal's rating of record"
   * — and the server REFUSES it outright when there is no seed deal to copy from. So the option is
   * offered only when something could make it true: the Seed tab with a deal chosen, or a loaded
   * case that is itself seeded (its re-quote may re-assert the claim it earned). The current value is
   * always kept in the list so a loaded row never shows a value the dropdown does not contain.
   * "Open as a new case" from a seeded row with DEAL_RATING still earns the server's 400 — by design:
   * this gate is a convenience, the server-side rule is the guarantee.
   */
  const seeded = mode === "seed" ? !!seedRef : !!selected?.seededFromReference;
  const ratingSourceOptions = humanise(seeded || form.ratingSource === "DEAL_RATING"
    ? RATING_SOURCES
    : RATING_SOURCES.filter((r) => r !== "DEAL_RATING"));

  // Required inputs that are still blank — listed on the gate, not shouted on a pristine form.
  const required: Array<[string, string]> = [
    ["jurisdiction", "Jurisdiction"], ["segment", "Segment"], ["facilityType", "Facility type"],
    ["requestedAmount", "Amount"], ["currency", "Currency"], ["tenorMonths", "Tenor"],
    ["secured", "Secured"], ["assumedGrade", "Grade"], ["assumedDscr", "Assumed DSCR"],
  ];
  const blanks = required.filter(([k]) => !String(form[k] ?? "").trim()).map(([, l]) => l);

  // Format errors only on what was typed (a blank required field is reported by `blanks`).
  const typed = (k: keyof Form) => !!String(form[k] ?? "").trim();
  const amountErr = !typed("requestedAmount") ? null
    : num(form.requestedAmount) === null ? "Enter a plain number (no commas)."
      : (num(form.requestedAmount) as number) <= 0 ? "Amount must be positive." : null;
  const tenorErr = !typed("tenorMonths") ? null
    : num(form.tenorMonths) === null ? "Enter a plain number of months."
      : (num(form.tenorMonths) as number) <= 0 ? "Tenor must be positive." : null;
  const collateralErr = optNum(form.collateralValue) === null ? "Enter a plain number."
    : form.secured === "yes" && ((optNum(form.collateralValue) ?? 0) <= 0 || !form.collateralType)
      ? "A secured case needs a collateral type and a positive value." : null;
  const moratoriumErr = optNum(form.moratoriumMonths) === null ? "Enter a plain number."
    : (optNum(form.moratoriumMonths) as number) < 0 ? "Moratorium cannot be negative."
      : num(form.tenorMonths) !== null && (optNum(form.moratoriumMonths) as number) > (num(form.tenorMonths) as number)
        ? "Moratorium cannot exceed the tenor." : null;
  // These are figure- or record-affecting and must NOT be silently dropped on a typo. A bad
  // assumedDscr in particular changes the supervisory slot (and therefore the risk weight) for
  // specialised lending, so it gets a hard error rather than a quiet omission.
  const nonNeg = (v: number | null, label: string) =>
    v === null ? "Enter a plain number." : v < 0 ? `${label} cannot be negative.` : null;
  const dscrErr = !typed("assumedDscr") ? null : nonNeg(num(form.assumedDscr), "DSCR");
  const headroomErr = nonNeg(optNum(form.limitHeadroom), "Headroom");
  const guaranteeErr = nonNeg(optNum(form.guaranteeAmount), "Guarantee");
  const formatInvalid = !!(amountErr || tenorErr || collateralErr || moratoriumErr
    || dscrErr || headroomErr || guaranteeErr);
  const formReason = blanks.length ? `Required: ${blanks.join(", ")}.`
    : formatInvalid ? "Correct the highlighted inputs first." : null;

  /**
   * The form as an inputs payload. Empty strings are sent as "" (not omitted) for the optional
   * descriptive fields, because the server reads ABSENT as "keep" and BLANK as "clear" — so
   * clearing a collateral type or guarantor on a re-quote actually clears it. An optional amount left
   * blank is sent as 0 (none), which is what its hint says.
   */
  function inputsFromForm(): RarocCaseInputs {
    return {
      counterpartyRef: form.counterpartyRef.trim(),
      counterpartyName: form.counterpartyName.trim(),
      jurisdiction: form.jurisdiction,
      segment: form.segment,
      sector: form.sector.trim(),
      facilityType: form.facilityType,
      requestedAmount: num(form.requestedAmount) ?? undefined,
      currency: form.currency,
      tenorMonths: num(form.tenorMonths) ?? undefined,
      collateralType: form.collateralType,
      collateralValue: optNum(form.collateralValue) ?? undefined,
      secured: form.secured === "yes",
      repaymentProfile: form.repaymentProfile,
      moratoriumMonths: optNum(form.moratoriumMonths) ?? undefined,
      limitReference: form.limitReference.trim(),
      limitHeadroom: optNum(form.limitHeadroom) ?? undefined,
      guarantorName: form.guarantorName.trim(),
      guaranteeAmount: optNum(form.guaranteeAmount) ?? undefined,
      groupReference: form.groupReference.trim(),
      groupName: form.groupName.trim(),
      assumedGrade: form.assumedGrade,
      ratingSource: (form.ratingSource || "ASSUMED") as RarocCaseInputs["ratingSource"],
      assumedDscr: num(form.assumedDscr) ?? undefined,
      dueDiligenceDone: form.dueDiligenceDone === "yes",
      notes: form.notes.trim(),
    };
  }

  /**
   * Open the case, then price it — two governed calls (human open → deterministic price).
   *
   * The two paths are kept STRICTLY separate. Sending a seed reference AND a full inputs payload
   * would let the form's values overwrite everything the seed just copied (including the deal's
   * rating of record), leaving a case stamped "seeded from HLX-x" whose figures came from the form.
   * So: seeding sends ONLY the seed reference, and the seeded row is then loaded into the form for
   * the pricer to adjust and re-quote deliberately.
   */
  function openAndPrice(seeding: boolean) {
    const from = seedRef;
    return action.run(async () => {
      const opened = await rarocCases.open(
        seeding ? { seedFromApplicationReference: from } : { inputs: inputsFromForm() }, actor);
      return rarocCases.price(opened.caseRef, actor);
    }, {
      success: (p) => seeding
        ? `RAROC case ${p.caseRef} seeded from ${from} and priced — adjust and re-quote if needed`
        : `RAROC case ${p.caseRef} priced deterministically`,
      onDone: (p) => adopt(p),
      reload: list.reload,
    });
  }

  /** Re-quote the selected case with the current form inputs, then re-price it. */
  function requote() {
    if (!selected) return;
    const ref = selected.caseRef;
    return action.run(async () => {
      await rarocCases.updateInputs(ref, inputsFromForm(), actor);
      return rarocCases.price(ref, actor);
    }, { success: (p) => `RAROC case ${p.caseRef} re-priced`, onDone: (p) => adopt(p), reload: list.reload });
  }

  function attach() {
    if (!selected) return;
    const ref = selected.caseRef;
    const to = attachRef;
    return action.run((input) => rarocCases.attach(ref,
      { applicationReference: to, note: String(input?.note ?? "").trim() || undefined }, actor), {
      confirm: {
        title: `Attach ${ref} to ${to}?`,
        body: <>The case is linked to <span className="ref">{to}</span> for context. The deal's rating,
          capital and pricing of record are not written to, and an attached quote can no longer be
          re-quoted or withdrawn. You ({actor}) are recorded as the attaching human.</>,
        confirmLabel: "Attach",
        fields: [{ name: "note", label: "Attach note (optional)", kind: "textarea",
          hint: "Recorded separately from the pricer's own note." }],
      },
      success: (r) => `${r.caseRef} attached to ${r.applicationReference} — deal figures unchanged`,
      onDone: (r) => adopt(r),
      reload: list.reload,
    });
  }

  function withdraw() {
    if (!selected) return;
    const ref = selected.caseRef;
    return action.run((input) => rarocCases.withdraw(ref, String(input?.reason ?? "").trim(), actor), {
      confirm: {
        title: `Withdraw ${ref}?`,
        body: "A lost or abandoned quote is closed, never deleted — the row and its trail are kept.",
        confirmLabel: "Withdraw", tone: "danger",
        fields: [{ name: "reason", label: "Reason", kind: "textarea", required: true,
          placeholder: "Why is this quote closed?" }],
      },
      success: (r) => `${r.caseRef} withdrawn`,
      onDone: (r) => adopt(r),
      reload: list.reload,
    });
  }

  // A DRAFT case has NO price: its figure columns are zeroed (on open, and again by the server
  // whenever the inputs change). Rendering them as a price would show "0.00% · MEETS HURDLE".
  const isPriced = !!selected && selected.status !== "DRAFT";
  const closed = !!selected && (selected.status === "ATTACHED" || selected.status === "WITHDRAWN");
  const detail = selected?.pricingDetail ?? null;
  const prov = detail?.provenance ?? null;
  const captured = detail?.capturedInputs ?? null;
  const peer = detail?.peer ?? null;
  const hurdle = detail?.hurdle ?? null;
  const ccy = selected?.currency || undefined;

  const pickerItems = useMemo<EntityPickerItem[]>(() => visible.map((r) => ({
    id: r.caseRef, label: r.caseRef,
    sublabel: r.counterpartyName || (r.applicationReference ? `attached · ${r.applicationReference}` : "standalone"),
    meta: r.status,
  })), [visible]);

  const header = (
    <div className="row">
      <EntityPicker label="RAROC case" items={pickerItems} value={selected?.caseRef ?? null}
        onChange={(id) => { void openCase(id); }} placeholder="Select a case"
        loading={list.loading && !list.data} />
      {ctx.ref && (scoped ? (
        <span className="small muted">Showing records for <span className="ref">{ctx.ref}</span> ·{" "}
          <Button kind="subtle" size="sm" onClick={() => setShowAll(true)}>Show all</Button></span>
      ) : (
        <span className="small muted">Showing every case ·{" "}
          <Button kind="subtle" size="sm" onClick={() => setShowAll(false)}>Only {ctx.ref}</Button></span>
      ))}
    </div>
  );

  const columns: Col<RarocCaseRow>[] = [
    { key: "caseRef", header: "Case", render: (r) => <span className="ref">{r.caseRef}</span> },
    {
      key: "status", header: "Status",
      // ATTACHED is not in the shared vocabulary: for a quote it is the terminal, recorded outcome.
      render: (r) => <StatusChip status={r.status} tone={r.status === "ATTACHED" ? "ok" : undefined} />,
    },
    {
      key: "seededFromReference", header: "Source",
      value: (r) => r.seededFromReference ?? "standalone",
      render: (r) => r.inputSource === "APPLICATION" && r.seededFromReference
        ? <SubjectLink type="Application" id={r.seededFromReference} deal={r.seededFromReference}
            label={`from ${r.seededFromReference}`} title={`Seeded from ${r.seededFromReference}`} />
        : <span className="muted">standalone</span>,
    },
    {
      key: "applicationReference", header: "Deal",
      value: (r) => r.applicationReference ?? "",
      render: (r) => r.applicationReference
        ? <SubjectLink type="Application" id={r.applicationReference} deal={r.applicationReference} />
        : <span className="muted">—</span>,
    },
    { key: "facilityType", header: "Facility" },
    {
      key: "requestedAmount", header: "Amount", align: "right",
      render: (r) => <span className="num">{fmt.money(r.requestedAmount, r.currency)}</span>,
    },
    { key: "assumedGrade", header: "Grade", render: (r) => <GradeBadge grade={r.assumedGrade} /> },
    {
      key: "recommendedRate", header: "Rate", align: "right",
      render: (r) => r.status === "DRAFT" ? <span className="muted">—</span> : <span className="num">{ratioPct(r.recommendedRate)}</span>,
    },
    {
      key: "raroc", header: "RAROC", align: "right",
      render: (r) => r.status === "DRAFT" ? <span className="muted">—</span> : <span className="num">{fmt.pct(r.raroc, 1)}</span>,
    },
    {
      key: "belowHurdle", header: "Hurdle",
      value: (r) => (r.status === "DRAFT" ? "" : r.belowHurdle ? "BELOW_HURDLE" : "MEETS_HURDLE"),
      render: (r) => r.status === "DRAFT" ? <span className="muted">—</span>
        : <StatusChip status={r.belowHurdle ? "BELOW_HURDLE" : "MEETS_HURDLE"} />,
    },
    {
      key: "rwa", header: "RWA", align: "right",
      render: (r) => r.status === "DRAFT" ? <span className="muted">—</span> : <span className="num">{fmt.money(r.rwa, r.currency)}</span>,
    },
  ];

  const formCard = (
    <Card
      title={selected && mode === "inputs" ? `Inputs · ${selected.caseRef}` : "Open a RAROC case"}
      sub={selected && mode === "inputs"
        ? "The selected case's captured inputs. Re-quote re-prices this case; Open as a new case keeps it unchanged."
        : "Price from typed inputs, or seed the inputs from an existing deal. A standalone case carries no deal reference."}
      right={<span className="gov-chips"><DeterministicBadge label="SAME ENGINES AS THE DEAL PATH" /></span>}
    >
      <Tabs active={mode} onChange={(k) => setMode(k as Mode)} tabs={[
        { key: "inputs", label: selected ? "Inputs" : "Standalone inputs" },
        { key: "seed", label: "Seed from a deal" },
      ]} />

      {mode === "seed" ? (
        <div className="mt-12">
          <div className="form-grid">
            <DealPick label="Deal" value={seedRef} onChange={setSeedPick}
              hint="Copies the deal's terms and rating of record as a starting point. Provenance only — the case stays unattached." />
          </div>
          <Notice kind="info">
            Seeding from a deal copies its terms and rating of record verbatim — no typed input is sent,
            so nothing can overwrite the seeded values or their provenance. The seeded case then loads
            into the Inputs tab, where you can adjust it and re-quote deliberately.
          </Notice>
          <div className="row mt-8">
            <GateButton allowed={!!seedRef && !!actor} reason={!seedRef ? "Choose the deal to seed from." : null}
              busy={action.busy} onClick={() => { void openAndPrice(true); }}>
              Seed from deal &amp; price
            </GateButton>
          </div>
        </div>
      ) : (
        <div className="mt-12">
          <div className="form-grid">
            <Field label="Counterparty / prospect">
              <input value={form.counterpartyName} onChange={(e) => set("counterpartyName", e.target.value)}
                placeholder="Prospect name" />
            </Field>
            <Field label="Jurisdiction" required hint={jurisdictions.error ? MASTER_DOWN : undefined}>
              <Select value={form.jurisdiction} onChange={(v) => set("jurisdiction", v)} placeholder="Choose…"
                autoSingle={false} options={governed(jurisdictionMaster, form.jurisdiction)} />
            </Field>
            <Field label="Segment" required hint={segmentMaster.length ? undefined : MASTER_DOWN}>
              <Select value={form.segment} onChange={(v) => set("segment", v)} placeholder="Choose…"
                autoSingle={false} options={governed(segmentMaster, form.segment)} />
            </Field>
            <Field label="Sector" hint={sectorMaster.length ? undefined : MASTER_DOWN}>
              <Select value={form.sector} onChange={(v) => set("sector", v)} placeholder="— none —"
                autoSingle={false} options={governed(sectorMaster, form.sector)} />
            </Field>
            <Field label="Facility type" required hint={facilityTypeMaster.length ? undefined : MASTER_DOWN}>
              <Select value={form.facilityType} onChange={(v) => set("facilityType", v)} placeholder="Choose…"
                autoSingle={false} options={governed(facilityTypeMaster, form.facilityType)} />
            </Field>
            <Field label="Amount" required error={amountErr}>
              <input inputMode="decimal" value={form.requestedAmount}
                onChange={(e) => set("requestedAmount", e.target.value)} placeholder="e.g. 250000000" />
            </Field>
            <Field label="Currency" required hint={currencyMaster.length ? undefined : MASTER_DOWN}>
              <Select value={form.currency} onChange={(v) => set("currency", v)} placeholder="Choose…"
                autoSingle={false} options={governed(currencyMaster, form.currency)} />
            </Field>
            <Field label="Tenor (months)" required error={tenorErr}>
              <input inputMode="numeric" value={form.tenorMonths}
                onChange={(e) => set("tenorMonths", e.target.value)} />
            </Field>
            <Field label="Repayment profile">
              <Select value={form.repaymentProfile} onChange={(v) => set("repaymentProfile", v)}
                placeholder="— not stated —" autoSingle={false} options={humanise(REPAYMENT_PROFILES)} />
            </Field>
            <Field label="Moratorium (months)" error={moratoriumErr} hint="Blank = no moratorium.">
              <input inputMode="numeric" value={form.moratoriumMonths}
                onChange={(e) => set("moratoriumMonths", e.target.value)} />
            </Field>
            <Field label="Secured" required>
              <Select value={form.secured} onChange={(v) => set("secured", v)} autoSingle={false}
                placeholder="Choose…" options={[{ code: "yes", label: "Yes" }, { code: "no", label: "No" }]} />
            </Field>
            <Field label="Collateral type" hint={collateralTypeMaster.length ? undefined : MASTER_DOWN}>
              <Select value={form.collateralType} onChange={(v) => set("collateralType", v)}
                autoSingle={false} placeholder="— none —"
                options={governed(collateralTypeMaster, form.collateralType)} />
            </Field>
            <Field label="Collateral value" error={collateralErr} hint="Blank = no cover.">
              <input inputMode="decimal" value={form.collateralValue}
                onChange={(e) => set("collateralValue", e.target.value)} />
            </Field>
            <Field label="Limit node (context)">
              <input value={form.limitReference} onChange={(e) => set("limitReference", e.target.value)}
                placeholder="LMT-…" />
            </Field>
            <Field label="Limit headroom" error={headroomErr} hint="Blank = not stated.">
              <input inputMode="decimal" value={form.limitHeadroom}
                onChange={(e) => set("limitHeadroom", e.target.value)} />
            </Field>
            <Field label="Guarantor">
              <input value={form.guarantorName} onChange={(e) => set("guarantorName", e.target.value)} />
            </Field>
            <Field label="Guarantee amount" error={guaranteeErr} hint="Blank = no guarantee.">
              <input inputMode="decimal" value={form.guaranteeAmount}
                onChange={(e) => set("guaranteeAmount", e.target.value)} />
            </Field>
            <Field label="Group ref">
              <input value={form.groupReference} onChange={(e) => set("groupReference", e.target.value)} />
            </Field>
            <Field label="Group name">
              <input value={form.groupName} onChange={(e) => set("groupName", e.target.value)} />
            </Field>
            <Field label="Assumed / quoted grade" required hint={gradeMaster.length ? undefined : MASTER_DOWN}>
              <Select value={form.assumedGrade} onChange={(v) => set("assumedGrade", v)} placeholder="Choose…"
                autoSingle={false} options={governed(gradeMaster, form.assumedGrade)} />
            </Field>
            <Field label="Rating source"
              hint={seeded
                ? "Deal rating holds only while the grade IS the seed deal's rating of record; change the grade and it is corrected to Assumed."
                : "No seed deal, so there is no deal rating to copy — Assumed or Quoted."}>
              <Select value={form.ratingSource} onChange={(v) => set("ratingSource", v)}
                autoSingle={false} options={ratingSourceOptions} />
            </Field>
            <Field label="Assumed DSCR" required error={dscrErr}
              hint="Drives supervisory slotting (specialised lending).">
              <input inputMode="decimal" value={form.assumedDscr}
                onChange={(e) => set("assumedDscr", e.target.value)} />
            </Field>
            <Field label="Due-diligence evidence">
              <Select value={form.dueDiligenceDone} onChange={(v) => set("dueDiligenceDone", v)}
                autoSingle={false}
                options={[{ code: "no", label: "No (uplift applies)" }, { code: "yes", label: "Yes" }]} />
            </Field>
          </div>
          <div className="row mt-8">
            {selected && !closed ? (
              <>
                <GateButton allowed={!formReason && !!actor} reason={formReason} busy={action.busy}
                  onClick={() => { void requote(); }}>
                  Re-quote {selected.caseRef}
                </GateButton>
                <Button kind="ghost" busy={action.busy} disabled={!!formReason || !actor}
                  onClick={() => { void openAndPrice(false); }}>
                  Open as a new case
                </Button>
              </>
            ) : (
              <GateButton allowed={!formReason && !!actor} reason={formReason} busy={action.busy}
                onClick={() => { void openAndPrice(false); }}>
                {selected ? "Open as a new case" : "Open & price"}
              </GateButton>
            )}
          </div>
        </div>
      )}
      {action.refusal && <div className="mt-8"><RefusalNotice message={action.refusal} /></div>}
    </Card>
  );

  return (
    <div className="grid">
      <PageHeader lanes={["det", "human"]} context={header}
        actions={<>
          {selected && <Button kind="ghost" onClick={newCase}>+ New RAROC case</Button>}
          <NavLink to="pricinglab" kind="chip">Pricing Lab →</NavLink>
          <NavLink to="rarocrollup" kind="chip">RAROC Roll-ups →</NavLink>
        </>} />

      {missing && <Notice kind="warn">Record {missing} not found.</Notice>}

      {formCard}

      {selected && !isPriced && (
        <Card title={`${selected.caseRef} · not priced`}
          sub="Inputs captured; no price has been struck on them yet."
          right={<span className="gov-chips"><StatusChip status="DRAFT" /></span>}>
          <EmptyState glyph="◴" title="No deterministic price yet"
            sub={"This case is a DRAFT — its figure columns are empty, so nothing is shown as a price. "
              + "Re-quote it to strike one. A case is also returned to DRAFT whenever its inputs change, "
              + "so a figure can never sit beside inputs it was not computed from."} />
        </Card>
      )}

      {selected && isPriced && (
        <Card
          title={`Deterministic price · ${selected.caseRef}`}
          sub={`${fmt.money(selected.requestedAmount, selected.currency)} ${selected.facilityType.replace(/_/g, " ").toLowerCase()} · ${selected.tenorMonths}m · grade ${selected.assumedGrade} (${selected.ratingSource.replace(/_/g, " ").toLowerCase()}). A quote never writes to a deal's pricing or capital of record.`}
          right={<span className="gov-chips">
            <DeterministicBadge />
            <StatusChip status={selected.belowHurdle ? "BELOW_HURDLE" : "MEETS_HURDLE"} />
            <Badge kind="info">{selected.applicationReference ? `ATTACHED · ${selected.applicationReference}` : "STANDALONE · NO DEAL"}</Badge>
          </span>}
        >
          <StatGrid>
            <Stat label="Recommended rate" value={ratioPct(selected.recommendedRate)} />
            <Stat label="RAROC" value={fmt.pct(selected.raroc, 1)}
              tone={selected.belowHurdle ? "bad" : "ok"}
              delta={`hurdle ${fmt.pct(selected.hurdleRaroc, 1)}`} />
            <Stat label="Pricing EAD" value={fmt.money(selected.pricingEad, selected.currency)} />
            <Stat label="Post-CCF EAD" value={fmt.money(selected.capitalEad, selected.currency)} />
            <Stat label="RWA" value={fmt.money(selected.rwa, selected.currency)}
              delta={`${selected.exposureClass ?? ""} · RW ${fmt.pct(selected.appliedRiskWeight, 0)}`} />
            <Stat label="Capital required" value={fmt.money(selected.capitalRequired, selected.currency)}
              delta={`ratio ${fmt.pct(selected.capitalRatio, 1)}`} />
            <Stat label="Expected loss" value={fmt.money(selected.expectedLoss, selected.currency)}
              delta={`PD ${fmt.pct(selected.pd, 2)} · LGD ${fmt.pct(selected.lgd, 0)}`} />
            <Stat label="Cost of funds" value={fmt.money(selected.costOfFundsAmount, selected.currency)} />
            <Stat label="Operating cost" value={fmt.money(selected.opexAmount, selected.currency)} />
            <Stat label="Capital charge" value={fmt.money(selected.capitalCharge, selected.currency)} />
          </StatGrid>

          {peer && (
            <div className="small mt-12">
              <DeterministicBadge label="PEER VIEW · DETERMINISTIC · ADVISORY" />{" "}
              {peer.available
                ? <>Peer benchmark ({String(peer.matchedKey ?? "")}): {fmt.pct(Number(peer.peerRate))} — the
                  RAROC price is {String(peer.rarocMinusPeerBps ?? "?")} bps
                  {" "}{Number(peer.rarocMinusPeerBps ?? 0) >= 0 ? "above" : "below"} peer. Shown alongside,
                  never blended into the deterministic price.</>
                : <>No PEER_PRICING benchmark matched — the RAROC price stands alone.</>}
            </div>
          )}
          {hurdle && (
            <div className="small muted mt-8">
              Hurdle {fmt.pct(Number(hurdle.resolvedHurdle ?? 0), 1)} from the pricing pack{" "}
              <ScreenRef to="rulepacks">{String(hurdle.pricingPack ?? "")}</ScreenRef>
              {hurdle.perSegmentOverride ? ` (per-segment override for ${selected.segment})` : " (flat pack hurdle)"}.
            </div>
          )}
        </Card>
      )}

      {selected && prov && (
        <Card title="Provenance"
          sub="Where the inputs came from, and exactly which engines and rule-pack versions produced each figure."
          right={<span className="gov-chips"><DeterministicBadge label="ENGINE-TRACED" /></span>}>
          <KeyValue keyPrefix="prov" items={[
            ["Input source", <b>{String(prov.inputSource)}</b>],
            ["Seeded from", prov.seededFromReference
              ? <SubjectLink type="Application" id={String(prov.seededFromReference)} deal={String(prov.seededFromReference)} />
              : <span className="muted">—</span>],
            ["Deal attached (at pricing)", prov.applicationReference
              ? <SubjectLink type="Application" id={String(prov.applicationReference)} deal={String(prov.applicationReference)} />
              : <span className="muted">none (standalone)</span>],
            ["Rating", <><GradeBadge grade={String(prov.assumedGrade)} /> {String(prov.ratingSource)}</>],
            // What the label rests on. A bare "DEAL_RATING" is a claim; this is the evidence.
            ["Rating basis", String(prov.ratingSourceBasis ?? "—")],
            ["PD pack", String(prov.pdSource)],
            ["LGD pack", String(prov.lgdSource)],
            ["Capital pack", String(prov.capitalPack)],
            ["ECRA pack", String(prov.ecraPack)],
            ["Pricing pack", String(prov.pricingPack)],
          ]} />
          <ul className="small mt-8">
            {((prov.engines ?? []) as string[]).map((e) => <li key={e}>{e}</li>)}
          </ul>
          {prov.note && <Notice kind="info">{String(prov.note)}</Notice>}
          <div className="small muted mt-8">
            Packs are governed in <ScreenRef to="rulepacks">Jurisdictions &amp; Rule Packs</ScreenRef>; every
            transition on this case is in the <ScreenRef to="audit" opts={{ focus: `subject:RarocCase:${selected.caseRef}` }}>Audit Trail</ScreenRef>.
          </div>

          {captured && (
            <div className="mt-12">
              <Panel title={<>Captured for the record <InfoDot text={String(captured.figureImpact ?? "")} /></>}>
                <KeyValue keyPrefix="cap" items={[
                  ["Repayment", <>{String(captured.repaymentProfile || "—")}
                    {Number(captured.moratoriumMonths) > 0 && ` · ${captured.moratoriumMonths}m moratorium`}</>],
                  ["Limit node", <>
                    <span className="ref">{String(captured.limitReference || "—")}</span>
                    {Number(captured.limitHeadroom) > 0 && (
                      <> · headroom {fmt.money(Number(captured.limitHeadroom), ccy)}{" "}
                        {/* the server's own comparison (headroom ≥ amount), not a browser check */}
                        <StatusChip label={captured.limitHeadroomSufficient ? "HEADROOM SUFFICIENT" : "HEADROOM SHORT"}
                          tone={captured.limitHeadroomSufficient ? "ok" : "warn"} /></>
                    )}</>],
                  ["Guarantor", <>{String(captured.guarantorName || "—")}
                    {Number(captured.guaranteeAmount) > 0 && ` · ${fmt.money(Number(captured.guaranteeAmount), ccy)}`}</>],
                  ["Group", String(captured.groupName || captured.groupReference || "—")],
                  // A DSCR is a multiple; 0 / absent is the server default for "none stated", never a DSCR of 0.
                  ["Assumed DSCR", Number(captured.assumedDscr) > 0
                    ? <span className="num" title={String(captured.assumedDscr)}>{Number(captured.assumedDscr).toFixed(2)}x</span>
                    : <span className="muted" title={`Stored as ${String(captured.assumedDscr ?? "nothing")} — no DSCR was stated for this quote`}>Not stated</span>],
                  ["DD evidence", captured.dueDiligenceDone ? "Yes" : "No"],
                ]} />
              </Panel>
            </div>
          )}

          <div className="row mt-12">
            <Button kind="ghost" onClick={() => setShowTrace((open) => !open)}>
              {showTrace ? "Hide" : "Show"} engine trace
            </Button>
          </div>
          {showTrace && (
            <div className="grid cols-2 mt-8">
              <Panel title="Capital computation" right={<DeterministicBadge label="CAPITAL ENGINE" />}>
                <CapitalTraceView trace={selected.capitalTrace as Record<string, unknown> | null} ccy={ccy} />
              </Panel>
              <Panel title="Pricing build-up" right={<DeterministicBadge label="PRICING ENGINE" />}>
                <PricingBreakdownView breakdown={selected.pricingBreakdown as Record<string, unknown> | null} ccy={ccy} />
              </Panel>
            </div>
          )}
        </Card>
      )}

      {selected && (
        <Card title="Close the case"
          sub="Carrying a quote into a real deal — or closing a lost one — is a named-human transition. Attaching links the case only; the deal's rating, capital and pricing of record are never rewritten."
          right={<span className="gov-chips"><HumanBadge label="NAMED HUMAN DECIDES" /></span>}>
          {selected.status === "ATTACHED" ? (
            <>
              <Notice kind="ok">
                {selected.caseRef} was attached to{" "}
                <SubjectLink type="Application" id={String(selected.applicationReference)} deal={selected.applicationReference} />{" "}
                by <b>{selected.attachedBy}</b>{selected.attachedAt ? ` on ${fmt.dateTime(selected.attachedAt)}` : ""}.
                An attached quote is a record — it cannot be re-priced, re-quoted or withdrawn.
                {selected.attachNote && <> Note: “{selected.attachNote}”</>}
              </Notice>
              <div className="mt-12"><AttachedBeside row={selected} /></div>
            </>
          ) : selected.status === "WITHDRAWN" ? (
            <Notice kind="info">
              {selected.caseRef} was withdrawn: “{selected.withdrawReason}”. The row and its trail are
              kept; the pricer's own note is untouched.
            </Notice>
          ) : (
            <>
              <div className="form-grid">
                <DealPick label="Deal to attach to" value={attachRef} onChange={setAttachPick}
                  hint="Defaults to the active deal. The quote-vs-deal comparison is recorded in the audit trail." />
              </div>
              <div className="row mt-8">
                <GateButton
                  allowed={selected.status === "PRICED" && !!attachRef && !!actor}
                  reason={selected.status !== "PRICED" ? "Price the case before attaching it."
                    : !attachRef ? "Choose the deal to attach to." : null}
                  busy={action.busy} onClick={() => { void attach(); }}>
                  Attach {selected.caseRef}
                </GateButton>
                <Button kind="danger" busy={action.busy} disabled={!actor} onClick={() => { void withdraw(); }}>
                  Withdraw {selected.caseRef}
                </Button>
              </div>
            </>
          )}
        </Card>
      )}

      <Card title="Cases"
        sub={scoped
          ? `${visible.length} case(s) seeded from or attached to ${ctx.ref}`
          : `${rows.length} case(s) — standalone quotes and attached ones`}
        right={<span className="gov-chips"><DeterministicBadge /></span>}>
        {list.error ? (
          <ErrorState what="RAROC cases" error={list.error} status={list.errorStatus} onRetry={list.reload} />
        ) : (
          <DataTable id="raroc-cases" columns={columns} rows={visible} rowKey={(r) => r.caseRef}
            loading={list.loading} onRowClick={(r) => { void openCase(r.caseRef); }}
            rowClassName={(r) => (r.caseRef === selected?.caseRef ? "is-selected" : undefined)}
            initialSort={{ key: "id", dir: "desc" }}
            empty={scoped ? (
              <EmptyState glyph="◴" title={`No RAROC cases for ${ctx.ref}`}
                sub="No case was seeded from or attached to this deal. Open one above, or list every case."
                action={<Button kind="ghost" onClick={() => setShowAll(true)}>Show all cases</Button>} />
            ) : (
              <EmptyState glyph="◴" title="No RAROC cases yet"
                sub="Open one above to price a transaction that has no deal." />
            )} />
        )}
      </Card>
    </div>
  );
}
