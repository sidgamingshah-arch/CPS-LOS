/**
 * RarocCase — the STANDALONE RAROC workflow.
 *
 * Everything RAROC used to be reachable only through a booked deal. This screen prices a
 * prospective transaction that has no deal yet: a pricer captures the facility, cover, limit
 * context, guarantor, group, an assumed / quoted rating and a repayment profile, and the case is
 * priced by the SAME deterministic engines the deal path calls (CapitalEngine · FtpService ·
 * PricingEngine · the RATING_PD_MAP / LGD_MAP / CAPITAL_SA / ECRA_MAPPING / PRICING packs).
 *
 * Governance: every figure here is DETERMINISTIC — there is no AI anywhere in this screen, and it
 * is deliberately NOT registered in AI_BY_NAV. A case may be seeded from an existing application
 * ("from CP"), which records provenance only: pricing a case never creates or moves a booked
 * deal's pricing or capital of record, and attaching a case to a deal is a named-human transition.
 */
import { useState } from "react";
import { config, fmt, origination, rarocCases } from "../api";
import type { RarocCaseInputs, RarocCaseRow } from "../api";
import { useApp } from "../app-context";
import { useCodes } from "../code-values";
import {
  Badge, Button, Card, DeterministicBadge, EmptyState, Field, GradeBadge, HumanBadge,
  InfoDot, Select, Stat, Unchanged, useAsync,
} from "../ui";
import type { SelectOption } from "../ui";

/*
 * GOVERNED VOCABULARIES come from their masters, never from a literal in this file.
 *   grade        -> CODE_VALUE GRADE_SCALE    (useCodes)
 *   segment      -> CODE_VALUE SEGMENT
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
 * The lists BELOW are deliberately NOT masters, and each one has its own reason — a blanket claim
 * is what let COLLATERAL_TYPES hide here. RATING_SOURCES is the RarocCase.RatingSource enum and
 * REPAYMENT_PROFILES is RarocCaseService.REPAYMENT_PROFILES: both are code-level vocabularies the
 * server validates against its own constants, so a master would be a second source of truth.
 * CURRENCIES is not a CODE_VALUE domain at all (see e2e_codevalue.py's EXPECTED_DOMAINS) — FX lives
 * in the FX_RATE master keyed by code, not in a dropdown vocabulary.
 *
 * COLLATERAL_TYPES used to sit in this block under that blanket claim, and it was FALSE: it is a
 * CODE_VALUE domain, the local list offered four codes the master does not contain
 * (PLANT_MACHINERY, SECURITIES, VEHICLE, STOCK) and hid two it does (GOVT_SECURITIES,
 * EQUITY_LISTED), and collateralType flows through inputsOf into RatingEngine.lgd and CapitalEngine
 * CRM. A stale comment asserting safety is worse than no comment, because it stops the next reader
 * checking.
 */
const REPAYMENT_PROFILES = ["BULLET", "AMORTISING", "STRUCTURED", "REVOLVING",
  "MORATORIUM_THEN_AMORTISING"];
const RATING_SOURCES = ["ASSUMED", "QUOTED", "DEAL_RATING"];
const CURRENCIES = ["INR", "USD", "AED", "EUR", "GBP"];

/** Every input is held as a string so a half-typed number never coerces to a silent zero. */
type Form = Record<string, string> & { secured: string; dueDiligenceDone: string };

const BLANK: Form = {
  counterpartyName: "", counterpartyRef: "",
  jurisdiction: "IN-RBI", segment: "MID_CORPORATE", sector: "MANUFACTURING",
  facilityType: "TERM_LOAN", requestedAmount: "250000000", currency: "INR", tenorMonths: "60",
  collateralType: "PROPERTY", collateralValue: "250000000", secured: "yes",
  repaymentProfile: "AMORTISING", moratoriumMonths: "6",
  limitReference: "", limitHeadroom: "0",
  guarantorName: "", guaranteeAmount: "0",
  groupReference: "", groupName: "",
  assumedGrade: "BBB", ratingSource: "ASSUMED", assumedDscr: "1.8",
  dueDiligenceDone: "no", notes: "",
};

/** A blank / malformed number must surface as an error, never as 0. */
function num(raw: string): number | null {
  const t = (raw ?? "").trim();
  if (t === "") return null;
  const n = Number(t);
  return Number.isFinite(n) ? n : null;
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

export default function RarocCase() {
  const { actor, notify } = useApp();
  const apps = useAsync(() => origination.list().catch(() => [] as any[]), []);
  const list = useAsync(() => rarocCases.list(), []);
  // The governed vocabularies. Jurisdiction comes from the JurisdictionProfile master (the same
  // source Governance / RulePacks / Counterparties read) — those are the profiles whose CAPITAL_SA /
  // ECRA / PRICING / PD / LGD packs the case is actually priced on, so offering anything else would
  // offer a jurisdiction with no packs behind it. The other three come from CODE_VALUE.
  const jurisdictions = useAsync<any[]>(() => config.jurisdictions(), []);
  const jurisdictionMaster = (jurisdictions.data ?? []).map((j: any) => ({
    code: String(j.code), label: `${j.code} · ${j.name ?? ""}`.trim(),
  }));
  const segmentMaster = useCodes("SEGMENT");
  const facilityTypeMaster = useCodes("FACILITY_TYPE");
  const gradeMaster = useCodes("GRADE_SCALE");
  const collateralTypeMaster = useCodes("COLLATERAL_TYPE");

  const [seedRef, setSeedRef] = useState("");
  const [form, setForm] = useState<Form>(BLANK);
  const [busy, setBusy] = useState(false);
  const [selected, setSelected] = useState<RarocCaseRow | null>(null);
  const [attachRef, setAttachRef] = useState("");
  const [attachNote, setAttachNote] = useState("");
  const [withdrawReason, setWithdrawReason] = useState("");
  const [showTrace, setShowTrace] = useState(false);

  const set = (k: keyof Form, v: string) => setForm((f) => ({ ...f, [k]: v }));

  /**
   * DEAL_RATING is a factual claim — "this grade was copied from the seed deal's rating of record"
   * — and the server REFUSES it outright when there is no seed deal to copy from. So the option is
   * hidden when nothing could make it true, and the current value is always kept in the list so a
   * loaded row can never show a value the dropdown does not contain.
   *
   * This one form drives BOTH actions, so the condition is the union of the two: a new seed selected
   * (the "Open & price" path) OR a loaded case that is itself seeded (the "Re-quote" path). In the
   * overlap — a seeded case loaded while the seed selector is clear — the option stays offered for
   * the re-quote it is valid for, so choosing it and then opening a fresh standalone case instead
   * still earns the server's 400. That is by design: this gate is a convenience, the server-side
   * rule is the guarantee, and narrowing the gate further would silently strip a legitimate
   * re-quote's only way to re-assert an earned claim.
   */
  const seeded = !!(seedRef.trim() || selected?.seededFromReference);
  const ratingSourceOptions = seeded || form.ratingSource === "DEAL_RATING"
    ? RATING_SOURCES
    : RATING_SOURCES.filter((r) => r !== "DEAL_RATING");

  const amountErr = num(form.requestedAmount) === null ? "Enter a plain number (no commas)."
    : (num(form.requestedAmount) as number) <= 0 ? "Amount must be positive." : null;
  const tenorErr = num(form.tenorMonths) === null ? "Enter a plain number of months."
    : (num(form.tenorMonths) as number) <= 0 ? "Tenor must be positive." : null;
  const collateralErr = form.secured === "yes" && ((num(form.collateralValue) ?? 0) <= 0
    || !form.collateralType)
    ? "A secured case needs a collateral type and a positive value."
    : num(form.collateralValue) === null ? "Enter a plain number." : null;
  const moratoriumErr = num(form.moratoriumMonths) === null ? "Enter a plain number."
    : (num(form.moratoriumMonths) as number) > (num(form.tenorMonths) ?? 0)
      ? "Moratorium cannot exceed the tenor." : null;
  // These three are figure- or record-affecting and must NOT be silently dropped on a typo.
  // A bad assumedDscr in particular changes the supervisory slot (and therefore the risk weight)
  // for specialised lending, so it gets a hard error rather than a quiet omission.
  const nonNeg = (raw: string, label: string) =>
    num(raw) === null ? "Enter a plain number."
      : (num(raw) as number) < 0 ? `${label} cannot be negative.` : null;
  const dscrErr = nonNeg(form.assumedDscr, "DSCR");
  const headroomErr = nonNeg(form.limitHeadroom, "Headroom");
  const guaranteeErr = nonNeg(form.guaranteeAmount, "Guarantee");
  const formInvalid = !!(amountErr || tenorErr || collateralErr || moratoriumErr
    || dscrErr || headroomErr || guaranteeErr);

  /**
   * The form as an inputs payload. Empty strings are sent as "" (not omitted) for the optional
   * descriptive fields, because the server reads ABSENT as "keep" and BLANK as "clear" — so
   * clearing a collateral type or guarantor on a re-quote actually clears it.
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
      collateralValue: num(form.collateralValue) ?? undefined,
      secured: form.secured === "yes",
      repaymentProfile: form.repaymentProfile,
      moratoriumMonths: num(form.moratoriumMonths) ?? undefined,
      limitReference: form.limitReference.trim(),
      limitHeadroom: num(form.limitHeadroom) ?? undefined,
      guarantorName: form.guarantorName.trim(),
      guaranteeAmount: num(form.guaranteeAmount) ?? undefined,
      groupReference: form.groupReference.trim(),
      groupName: form.groupName.trim(),
      assumedGrade: form.assumedGrade,
      ratingSource: (form.ratingSource || "ASSUMED") as RarocCaseInputs["ratingSource"],
      assumedDscr: num(form.assumedDscr) ?? undefined,
      dueDiligenceDone: form.dueDiligenceDone === "yes",
      notes: form.notes.trim(),
    };
  }

  /** Adopt a server row as the selected case AND as the form, so the two never drift apart. */
  function adopt(r: RarocCaseRow) {
    setSelected(r);
    setForm(formFromRow(r));
    setAttachRef(r.applicationReference ?? "");
  }

  /**
   * Open the case, then price it — two governed calls (human open → deterministic price).
   *
   * The two paths are kept STRICTLY separate. Sending a seed reference AND a full inputs payload
   * would let the form's values overwrite everything the seed just copied (including the deal's
   * rating of record), leaving a case stamped "seeded from APP-x" whose figures came from the form.
   * So: seeding sends ONLY the seed reference, and the seeded row is then loaded into the form for
   * the pricer to adjust and re-quote deliberately.
   */
  async function openAndPrice() {
    const seeding = !!seedRef.trim();
    setBusy(true);
    try {
      const opened = await rarocCases.open(
        seeding
          ? { seedFromApplicationReference: seedRef.trim() }
          : { inputs: inputsFromForm() },
        actor,
      );
      const priced = await rarocCases.price(opened.caseRef, actor);
      adopt(priced);
      list.reload();
      notify(seeding
        ? `RAROC case ${priced.caseRef} seeded from ${seedRef.trim()} and priced — adjust and re-quote if needed`
        : `RAROC case ${priced.caseRef} priced deterministically`);
    } catch (e: any) {
      notify(e?.message ?? "Could not price the case", true);
    } finally {
      setBusy(false);
    }
  }

  /** Re-quote the selected case with the current form inputs, then re-price it. */
  async function requote() {
    if (!selected) return;
    setBusy(true);
    try {
      await rarocCases.updateInputs(selected.caseRef, inputsFromForm(), actor);
      const priced = await rarocCases.price(selected.caseRef, actor);
      adopt(priced);
      list.reload();
      notify(`RAROC case ${priced.caseRef} re-priced`);
    } catch (e: any) {
      notify(e?.message ?? "Could not re-price the case", true);
    } finally {
      setBusy(false);
    }
  }

  async function attach() {
    if (!selected) return;
    setBusy(true);
    try {
      const r = await rarocCases.attach(selected.caseRef,
        { applicationReference: attachRef.trim(), note: attachNote.trim() || undefined }, actor);
      adopt(r);
      list.reload();
      notify(`${r.caseRef} attached to ${r.applicationReference} — deal figures unchanged`);
    } catch (e: any) {
      notify(e?.message ?? "Could not attach the case", true);
    } finally {
      setBusy(false);
    }
  }

  async function withdraw() {
    if (!selected) return;
    setBusy(true);
    try {
      const r = await rarocCases.withdraw(selected.caseRef, withdrawReason.trim(), actor);
      adopt(r);
      setWithdrawReason("");
      list.reload();
      notify(`${r.caseRef} withdrawn`);
    } catch (e: any) {
      notify(e?.message ?? "Could not withdraw the case", true);
    } finally {
      setBusy(false);
    }
  }

  /** Load a case from the list into BOTH the detail panes and the form (see `adopt`). */
  async function openCase(caseRef: string) {
    try {
      adopt(await rarocCases.get(caseRef));
      setSeedRef("");   // an existing case is no longer "seed a new one from a deal"
    } catch (e: any) {
      notify(e?.message ?? "Could not load the case", true);
    }
  }

  // Seeding and typing inputs are mutually exclusive (see `openAndPrice`).
  const seeding = !!seedRef.trim();
  // A DRAFT case has NO price: its figure columns are zeroed (on open, and again by the server
  // whenever the inputs change). Rendering them as a price would show "0.00% · MEETS HURDLE".
  const isPriced = !!selected && selected.status !== "DRAFT";
  const detail = selected?.pricingDetail ?? null;
  const prov = detail?.provenance ?? null;
  const captured = detail?.capturedInputs ?? null;
  const peer = detail?.peer ?? null;
  const hurdle = detail?.hurdle ?? null;
  const rows = list.data ?? [];

  return (
    <div className="stack">
      <div className="gov-banner">
        <h3>Price a transaction before there is a deal. <InfoDot text={<>
          A RAROC case exists <b>without</b> a loan application. It is priced by the very same
          engines a booked facility uses — CapitalEngine, FtpService, PricingEngine, on the
          jurisdiction's CAPITAL_SA / ECRA / PRICING / PD / LGD packs — so the quote and the deal it
          may become agree to the last decimal. No AI touches a figure on this screen, and a
          standalone quote never writes to any application's pricing or capital of record.
        </>} /></h3>
        <div className="gb-chips">
          <span className="gb-chip"><b>Deterministic</b> · same engines as the deal path</span>
          <span className="gb-chip"><b>Human</b> · opens, re-quotes, attaches</span>
          <span className="gb-chip"><b>No deal required</b> · application reference stays null</span>
        </div>
      </div>

      <Card
        title="Open a RAROC case"
        sub="Initiate independently, or seed the inputs from an existing deal. A standalone case carries NO application reference."
        right={<div className="gov-chips"><DeterministicBadge /><HumanBadge label="HUMAN-INITIATED" /></div>}
      >
        <div className="btnrow" style={{ alignItems: "flex-end", gap: 12, flexWrap: "wrap" }}>
          <Field label="Seed from deal (optional)"
            hint="Copies the deal's terms + rating of record as a starting point. Provenance only — the case stays unattached.">
            <Select value={seedRef} onChange={setSeedRef} placeholder="— none (standalone) —"
              autoSingle={false}
              options={(apps.data ?? []).map((a: any) => ({
                code: String(a.reference),
                label: `${a.reference} · ${a.counterpartyName ?? ""}`,
              }))} />
          </Field>
          <Field label="Counterparty / prospect">
            <input value={form.counterpartyName} onChange={(e) => set("counterpartyName", e.target.value)}
              placeholder="Prospect name" />
          </Field>
          <Field label="Jurisdiction" hint={jurisdictionMaster.length ? undefined : MASTER_DOWN}>
            <Select value={form.jurisdiction} onChange={(v) => set("jurisdiction", v)}
              autoSingle={false} options={governed(jurisdictionMaster, form.jurisdiction)} />
          </Field>
          <Field label="Segment" hint={segmentMaster.length ? undefined : MASTER_DOWN}>
            <Select value={form.segment} onChange={(v) => set("segment", v)}
              autoSingle={false} options={governed(segmentMaster, form.segment)} />
          </Field>
          <Field label="Sector">
            <input value={form.sector} onChange={(e) => set("sector", e.target.value)} />
          </Field>
        </div>

        <div className="btnrow" style={{ alignItems: "flex-end", gap: 12, flexWrap: "wrap", marginTop: 4 }}>
          <Field label="Facility type" hint={facilityTypeMaster.length ? undefined : MASTER_DOWN}>
            <Select value={form.facilityType} onChange={(v) => set("facilityType", v)}
              autoSingle={false} options={governed(facilityTypeMaster, form.facilityType)} />
          </Field>
          <Field label="Amount" error={amountErr}>
            <input inputMode="decimal" value={form.requestedAmount}
              onChange={(e) => set("requestedAmount", e.target.value)} />
          </Field>
          <Field label="Currency">
            <Select value={form.currency} onChange={(v) => set("currency", v)}
              autoSingle={false} options={CURRENCIES} />
          </Field>
          <Field label="Tenor (months)" error={tenorErr}>
            <input inputMode="numeric" value={form.tenorMonths}
              onChange={(e) => set("tenorMonths", e.target.value)} />
          </Field>
          <Field label="Repayment profile">
            <Select value={form.repaymentProfile} onChange={(v) => set("repaymentProfile", v)}
              autoSingle={false} options={REPAYMENT_PROFILES} />
          </Field>
          <Field label="Moratorium (months)" error={moratoriumErr}>
            <input inputMode="numeric" value={form.moratoriumMonths}
              onChange={(e) => set("moratoriumMonths", e.target.value)} />
          </Field>
        </div>

        <div className="btnrow" style={{ alignItems: "flex-end", gap: 12, flexWrap: "wrap", marginTop: 4 }}>
          <Field label="Secured">
            <Select value={form.secured} onChange={(v) => set("secured", v)} autoSingle={false}
              options={[{ code: "yes", label: "Yes" }, { code: "no", label: "No" }]} />
          </Field>
          <Field label="Collateral type"
                 hint={collateralTypeMaster.length ? undefined : MASTER_DOWN}>
            <Select value={form.collateralType} onChange={(v) => set("collateralType", v)}
              autoSingle={false} placeholder="— none —"
              options={governed(collateralTypeMaster, form.collateralType)} />
          </Field>
          <Field label="Collateral value" error={collateralErr}>
            <input inputMode="decimal" value={form.collateralValue}
              onChange={(e) => set("collateralValue", e.target.value)} />
          </Field>
          <Field label="Limit node (context)">
            <input value={form.limitReference} onChange={(e) => set("limitReference", e.target.value)}
              placeholder="LMT-…" />
          </Field>
          <Field label="Limit headroom">
            <input inputMode="decimal" value={form.limitHeadroom}
              onChange={(e) => set("limitHeadroom", e.target.value)} />
          </Field>
        </div>

        <div className="btnrow" style={{ alignItems: "flex-end", gap: 12, flexWrap: "wrap", marginTop: 4 }}>
          <Field label="Guarantor">
            <input value={form.guarantorName} onChange={(e) => set("guarantorName", e.target.value)} />
          </Field>
          <Field label="Guarantee amount">
            <input inputMode="decimal" value={form.guaranteeAmount}
              onChange={(e) => set("guaranteeAmount", e.target.value)} />
          </Field>
          <Field label="Group ref">
            <input value={form.groupReference} onChange={(e) => set("groupReference", e.target.value)} />
          </Field>
          <Field label="Group name">
            <input value={form.groupName} onChange={(e) => set("groupName", e.target.value)} />
          </Field>
        </div>

        <div className="btnrow" style={{ alignItems: "flex-end", gap: 12, flexWrap: "wrap", marginTop: 4 }}>
          <Field label="Assumed / quoted grade" hint={gradeMaster.length ? undefined : MASTER_DOWN}>
            <Select value={form.assumedGrade} onChange={(v) => set("assumedGrade", v)}
              autoSingle={false} options={governed(gradeMaster, form.assumedGrade)} />
          </Field>
          <Field label="Rating source"
            hint={seeded
              ? "DEAL_RATING holds only while the grade IS the seed deal's rating of record; change the grade and it is corrected to ASSUMED."
              : "No seed deal, so there is no deal rating to copy — ASSUMED or QUOTED."}>
            <Select value={form.ratingSource} onChange={(v) => set("ratingSource", v)}
              autoSingle={false} options={ratingSourceOptions} />
          </Field>
          <Field label="Assumed DSCR" error={dscrErr}
            hint="Drives supervisory slotting (specialised lending).">
            <input inputMode="decimal" value={form.assumedDscr}
              onChange={(e) => set("assumedDscr", e.target.value)} />
          </Field>
          <Field label="Due-diligence evidence">
            <Select value={form.dueDiligenceDone} onChange={(v) => set("dueDiligenceDone", v)}
              autoSingle={false}
              options={[{ code: "no", label: "No (uplift applies)" }, { code: "yes", label: "Yes" }]} />
          </Field>
          <Button onClick={openAndPrice} busy={busy}
            disabled={busy || !actor || (!seeding && formInvalid)}>
            {seeding ? "Seed from deal & price" : "Open & price"}
          </Button>
          {selected && selected.status !== "ATTACHED" && selected.status !== "WITHDRAWN" && (
            <Button kind="ghost" onClick={requote} busy={busy} disabled={busy || formInvalid || !actor}>
              Re-quote {selected.caseRef}
            </Button>
          )}
        </div>
        {seeding && (
          <div className="alert info" style={{ marginTop: 8 }}>
            Seeding from <b className="mono">{seedRef}</b>: the deal's terms and its rating of record
            are copied verbatim, so the form below is <b>not</b> sent — nothing here can overwrite
            the seeded values or the provenance. The seeded case loads into the form afterwards, so
            you can adjust it and re-quote deliberately. Clear the deal selector to price a fully
            standalone case from these inputs instead.
          </div>
        )}
      </Card>

      {selected && !isPriced && (
        <Card title={`${selected.caseRef} · not priced`}
          sub="Inputs captured; no price has been struck on them yet."
          right={<div className="gov-chips"><Badge kind="warn">DRAFT</Badge></div>}>
          <EmptyState glyph="◴" title="No deterministic price yet"
            sub={"This case is a DRAFT — its figure columns are empty, so nothing is shown as a price. "
              + "Re-quote (or price) it to strike one. A case is also returned to DRAFT whenever its "
              + "inputs change, so a figure can never sit beside inputs it was not computed from."} />
        </Card>
      )}

      {selected && isPriced && (
        <Card
          title={`Deterministic price · ${selected.caseRef}`}
          sub={`${selected.currency} ${fmt.moneyFull(selected.requestedAmount, "")} ${selected.facilityType} · ${selected.tenorMonths}m · grade ${selected.assumedGrade} (${selected.ratingSource})`}
          right={<div className="gov-chips">
            <DeterministicBadge />
            <Unchanged label="NO DEAL FIGURE TOUCHED" />
            <Badge kind={selected.belowHurdle ? "bad" : "ok"}>
              {selected.belowHurdle ? "BELOW HURDLE" : "MEETS HURDLE"}
            </Badge>
            <Badge kind={selected.applicationReference ? "info" : "warn"}>
              {selected.applicationReference ? `ATTACHED · ${selected.applicationReference}` : "STANDALONE · NO DEAL"}
            </Badge>
          </div>}
        >
          <div className="statgrid">
            <Stat label="Recommended rate" value={fmt.pct(selected.recommendedRate)} />
            <Stat label="RAROC" value={fmt.pct(selected.raroc, 1)}
              tone={selected.belowHurdle ? "var(--bad)" : "var(--ok)"}
              delta={`hurdle ${fmt.pct(selected.hurdleRaroc, 1)}`} />
            <Stat label="Pricing EAD" value={fmt.money(selected.pricingEad, selected.currency)} />
            <Stat label="Post-CCF EAD" value={fmt.money(selected.capitalEad, selected.currency)} />
            <Stat label="RWA" value={fmt.money(selected.rwa, selected.currency)}
              delta={`${selected.exposureClass ?? ""} · RW ${(selected.appliedRiskWeight * 100).toFixed(0)}%`} />
            <Stat label="Capital required" value={fmt.money(selected.capitalRequired, selected.currency)}
              delta={`ratio ${(selected.capitalRatio * 100).toFixed(1)}%`} />
            <Stat label="Expected loss" value={fmt.money(selected.expectedLoss, selected.currency)}
              delta={`PD ${(selected.pd * 100).toFixed(2)}% · LGD ${(selected.lgd * 100).toFixed(0)}%`} />
            <Stat label="Cost of funds" value={fmt.money(selected.costOfFundsAmount, selected.currency)} />
            <Stat label="Operating cost" value={fmt.money(selected.opexAmount, selected.currency)} />
            <Stat label="Capital charge" value={fmt.money(selected.capitalCharge, selected.currency)} />
          </div>

          {peer && (
            <div className="sub" style={{ marginTop: 8 }}>
              {peer.available
                ? <>Peer benchmark ({String(peer.matchedKey ?? "")}): {fmt.pct(Number(peer.peerRate))} —
                  RAROC price is {String(peer.rarocMinusPeerBps ?? "?")} bps
                  {" "}{Number(peer.rarocMinusPeerBps ?? 0) >= 0 ? "above" : "below"} peer.
                  Shown alongside, never blended into the deterministic price.</>
                : <>No PEER_PRICING benchmark matched — the RAROC price stands alone.</>}
            </div>
          )}
          {hurdle && (
            <div className="sub">
              Hurdle {fmt.pct(Number(hurdle.resolvedHurdle ?? 0), 1)} from {String(hurdle.pricingPack ?? "")}
              {hurdle.perSegmentOverride ? ` (per-segment override for ${selected.segment})` : " (flat pack hurdle)"}.
            </div>
          )}
        </Card>
      )}

      {selected && prov && (
        <Card title="Provenance"
          sub="Where the inputs came from, and exactly which engines and rule-pack versions produced each figure."
          right={<div className="gov-chips"><DeterministicBadge label="ENGINE-TRACED" /></div>}>
          <div className="kv">
            <div className="k">Input source</div><div className="v"><b>{String(prov.inputSource)}</b></div>
            <div className="k">Seeded from</div>
            <div className="v mono">{String(prov.seededFromReference || "—")}</div>
            <div className="k">Deal attached</div>
            <div className="v mono">{String(prov.applicationReference || "— none (standalone) —")}</div>
            <div className="k">Rating</div>
            <div className="v"><GradeBadge grade={String(prov.assumedGrade)} /> {String(prov.ratingSource)}</div>
            {/* What the label rests on. A bare "DEAL_RATING" is a claim; this is the evidence. */}
            <div className="k">Rating basis</div>
            <div className="v">{String(prov.ratingSourceBasis ?? "—")}</div>
            <div className="k">PD pack</div><div className="v">{String(prov.pdSource)}</div>
            <div className="k">LGD pack</div><div className="v">{String(prov.lgdSource)}</div>
            <div className="k">Capital pack</div><div className="v">{String(prov.capitalPack)}</div>
            <div className="k">ECRA pack</div><div className="v">{String(prov.ecraPack)}</div>
            <div className="k">Pricing pack</div><div className="v">{String(prov.pricingPack)}</div>
          </div>
          <ul className="sub" style={{ marginTop: 8 }}>
            {((prov.engines ?? []) as string[]).map((e) => <li key={e}>{e}</li>)}
          </ul>
          <div className="alert info" style={{ marginTop: 8 }}>{String(prov.note)}</div>

          {captured && (
            <>
              <div className="sub" style={{ marginTop: 10, fontWeight: 600 }}>
                Captured for the record
                <InfoDot text={String(captured.figureImpact)} />
              </div>
              <div className="kv">
                <div className="k">Repayment</div>
                <div className="v">{String(captured.repaymentProfile || "—")}
                  {Number(captured.moratoriumMonths) > 0 && ` · ${captured.moratoriumMonths}m moratorium`}</div>
                <div className="k">Limit node</div>
                <div className="v">
                  <span className="mono">{String(captured.limitReference || "—")}</span>
                  {Number(captured.limitHeadroom) > 0 && (
                    <> · headroom {fmt.money(Number(captured.limitHeadroom), selected.currency)}{" "}
                      <Badge kind={captured.limitHeadroomSufficient ? "ok" : "warn"}>
                        {captured.limitHeadroomSufficient ? "sufficient" : "short"}
                      </Badge></>
                  )}</div>
                <div className="k">Guarantor</div>
                <div className="v">{String(captured.guarantorName || "—")}
                  {Number(captured.guaranteeAmount) > 0
                    && ` · ${fmt.money(Number(captured.guaranteeAmount), selected.currency)}`}</div>
                <div className="k">Group</div>
                <div className="v">{String(captured.groupName || captured.groupReference || "—")}</div>
                <div className="k">Assumed DSCR</div><div className="v">{String(captured.assumedDscr)}</div>
                <div className="k">DD evidence</div>
                <div className="v">{captured.dueDiligenceDone ? "yes" : "no"}</div>
              </div>
            </>
          )}

          <div className="btnrow" style={{ marginTop: 10 }}>
            <Button kind="ghost" onClick={() => setShowTrace((open) => !open)}>
              {showTrace ? "Hide" : "Show"} engine trace
            </Button>
          </div>
          {showTrace && (
            <pre className="trace" style={{ marginTop: 6, maxHeight: 320, overflow: "auto" }}>
{JSON.stringify({ capitalTrace: selected.capitalTrace, pricingBreakdown: selected.pricingBreakdown }, null, 2)}
            </pre>
          )}
        </Card>
      )}

      {selected && (
        <Card title="Close the case"
          sub="Carrying a quote into a real deal — or closing a lost one — is a named-human transition. Attaching links the case only; the deal's rating, capital and pricing of record are never rewritten."
          right={<div className="gov-chips">
            <HumanBadge label="HUMAN-GATED" />
            <Unchanged label="DEAL FIGURES PRESERVED" />
          </div>}>
          {selected.status === "ATTACHED" ? (
            <div className="alert ok">
              {selected.caseRef} attached to <b className="mono">{selected.applicationReference}</b>{" "}
              by <b>{selected.attachedBy}</b>. The deal's own rating / capital / pricing of record
              were not written to. An attached quote is a record — it cannot be re-priced,
              re-quoted or withdrawn.
              {selected.attachNote && <> Note: “{selected.attachNote}”</>}
            </div>
          ) : selected.status === "WITHDRAWN" ? (
            <div className="alert info">
              {selected.caseRef} was withdrawn: “{selected.withdrawReason}”. The row and its trail
              are kept; the pricer's own note is untouched.
            </div>
          ) : (
            <>
              <div className="btnrow" style={{ alignItems: "flex-end", gap: 12, flexWrap: "wrap" }}>
                <Field label="Deal">
                  <Select value={attachRef} onChange={setAttachRef} placeholder="— select deal —"
                    autoSingle={false}
                    options={(apps.data ?? []).map((a: any) => ({
                      code: String(a.reference),
                      label: `${a.reference} · ${a.counterpartyName ?? ""}`,
                    }))} />
                </Field>
                <Field label="Attach note" hint="Recorded separately from the pricer's own note.">
                  <input value={attachNote} onChange={(e) => setAttachNote(e.target.value)} />
                </Field>
                <Button onClick={attach} busy={busy}
                  disabled={busy || !attachRef.trim() || !actor || selected.status !== "PRICED"}>
                  Attach {selected.caseRef}
                </Button>
                {selected.status === "DRAFT" && (
                  <span className="sub">Price the case before attaching it.</span>
                )}
              </div>
              <div className="btnrow" style={{ alignItems: "flex-end", gap: 12, flexWrap: "wrap", marginTop: 4 }}>
                <Field label="Withdraw reason" required
                  hint="A lost or abandoned quote is closed, never deleted.">
                  <input value={withdrawReason} onChange={(e) => setWithdrawReason(e.target.value)}
                    placeholder="Why is this quote closed?" />
                </Field>
                <Button kind="ghost" onClick={withdraw} busy={busy}
                  disabled={busy || !withdrawReason.trim() || !actor}>
                  Withdraw {selected.caseRef}
                </Button>
              </div>
            </>
          )}
        </Card>
      )}

      <Card title="RAROC cases" sub={`${rows.length} case(s) — standalone quotes and attached ones`}>
        {rows.length === 0 ? (
          <EmptyState glyph="◴" title="No RAROC cases yet"
            sub="Open one above to price a transaction that has no deal." />
        ) : (
          <div className="table-scroll">
            <table>
              <thead>
                <tr>
                  <th>Case</th><th>Status</th><th>Source</th><th>Deal</th><th>Facility</th>
                  <th>Amount</th><th>Grade</th><th>Rate</th><th>RAROC</th><th>RWA</th><th></th>
                </tr>
              </thead>
              <tbody>
                {rows.map((r) => (
                  <tr key={r.id}>
                    <td className="mono">{r.caseRef}</td>
                    <td><Badge kind={r.status === "PRICED" ? "ok" : r.status === "ATTACHED" ? "info"
                      : r.status === "WITHDRAWN" ? "bad" : "warn"}>{r.status.toLowerCase()}</Badge></td>
                    <td>{r.inputSource === "APPLICATION"
                      ? <span className="mono" title={`seeded from ${r.seededFromReference}`}>
                          from {r.seededFromReference}
                        </span>
                      : <span className="muted">standalone</span>}</td>
                    <td className="mono">{r.applicationReference ?? <span className="muted">—</span>}</td>
                    <td>{r.facilityType}</td>
                    <td>{fmt.money(r.requestedAmount, r.currency)}</td>
                    <td><GradeBadge grade={r.assumedGrade} /></td>
                    <td>{r.status === "DRAFT" ? <span className="muted">—</span> : fmt.pct(r.recommendedRate)}</td>
                    <td>{r.status === "DRAFT" ? <span className="muted">—</span> : (
                      <span style={{ color: r.belowHurdle ? "var(--bad)" : undefined }}>
                        {fmt.pct(r.raroc, 1)}
                      </span>)}</td>
                    <td>{fmt.money(r.rwa, r.currency)}</td>
                    <td><Button kind="ghost" onClick={() => openCase(r.caseRef)}>Open</Button></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>
    </div>
  );
}
