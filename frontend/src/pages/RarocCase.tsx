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
import { fmt, origination, rarocCases } from "../api";
import type { RarocCaseInputs, RarocCaseRow } from "../api";
import { useApp } from "../app-context";
import {
  Badge, Button, Card, DeterministicBadge, EmptyState, Field, GradeBadge, HumanBadge,
  InfoDot, Select, Stat, Unchanged, useAsync,
} from "../ui";

const GRADES = ["AAA", "AA", "A", "BBB", "BB", "B", "CCC", "CC", "C", "D"];
const JURISDICTIONS = ["IN-RBI", "AE-CBUAE"];
const SEGMENTS = ["LARGE_CORPORATE", "MID_CORPORATE", "SME", "FINANCIAL_INSTITUTION",
  "PROJECT_FINANCE", "TRADE_FINANCE"];
const FACILITY_TYPES = ["TERM_LOAN", "REVOLVING_CREDIT", "WORKING_CAPITAL", "GUARANTEE",
  "TRADE_LINE", "LETTER_OF_CREDIT", "PROJECT_FINANCE"];
const COLLATERAL_TYPES = ["PROPERTY", "CASH", "RECEIVABLES", "PLANT_MACHINERY", "SECURITIES",
  "VEHICLE", "STOCK"];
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

export default function RarocCase() {
  const { actor, notify } = useApp();
  const apps = useAsync(() => origination.list().catch(() => [] as any[]), []);
  const list = useAsync(() => rarocCases.list(), []);

  const [seedRef, setSeedRef] = useState("");
  const [form, setForm] = useState<Form>(BLANK);
  const [busy, setBusy] = useState(false);
  const [selected, setSelected] = useState<RarocCaseRow | null>(null);
  const [attachRef, setAttachRef] = useState("");
  const [showTrace, setShowTrace] = useState(false);

  const set = (k: keyof Form, v: string) => setForm((f) => ({ ...f, [k]: v }));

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
  const formInvalid = !!(amountErr || tenorErr || collateralErr || moratoriumErr);

  function inputsFromForm(): RarocCaseInputs {
    return {
      counterpartyRef: form.counterpartyRef.trim() || undefined,
      counterpartyName: form.counterpartyName.trim() || undefined,
      jurisdiction: form.jurisdiction || undefined,
      segment: form.segment || undefined,
      sector: form.sector.trim() || undefined,
      facilityType: form.facilityType || undefined,
      requestedAmount: num(form.requestedAmount) ?? undefined,
      currency: form.currency || undefined,
      tenorMonths: num(form.tenorMonths) ?? undefined,
      collateralType: form.collateralType || undefined,
      collateralValue: num(form.collateralValue) ?? undefined,
      secured: form.secured === "yes",
      repaymentProfile: form.repaymentProfile || undefined,
      moratoriumMonths: num(form.moratoriumMonths) ?? undefined,
      limitReference: form.limitReference.trim() || undefined,
      limitHeadroom: num(form.limitHeadroom) ?? undefined,
      guarantorName: form.guarantorName.trim() || undefined,
      guaranteeAmount: num(form.guaranteeAmount) ?? undefined,
      groupReference: form.groupReference.trim() || undefined,
      groupName: form.groupName.trim() || undefined,
      assumedGrade: form.assumedGrade || undefined,
      ratingSource: (form.ratingSource || "ASSUMED") as RarocCaseInputs["ratingSource"],
      assumedDscr: num(form.assumedDscr) ?? undefined,
      dueDiligenceDone: form.dueDiligenceDone === "yes",
      notes: form.notes.trim() || undefined,
    };
  }

  /** Open the case, then price it — two governed calls (human open → deterministic price). */
  async function openAndPrice() {
    setBusy(true);
    try {
      const opened = await rarocCases.open(
        { seedFromApplicationReference: seedRef.trim() || undefined, inputs: inputsFromForm() },
        actor,
      );
      const priced = await rarocCases.price(opened.caseRef, actor);
      setSelected(priced);
      setAttachRef(priced.applicationReference ?? "");
      list.reload();
      notify(`RAROC case ${priced.caseRef} priced deterministically`);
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
      setSelected(priced);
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
      const r = await rarocCases.attach(selected.caseRef, { applicationReference: attachRef.trim() }, actor);
      setSelected(r);
      list.reload();
      notify(`${r.caseRef} attached to ${r.applicationReference} — deal figures unchanged`);
    } catch (e: any) {
      notify(e?.message ?? "Could not attach the case", true);
    } finally {
      setBusy(false);
    }
  }

  async function openCase(caseRef: string) {
    try {
      const r = await rarocCases.get(caseRef);
      setSelected(r);
      setAttachRef(r.applicationReference ?? "");
    } catch (e: any) {
      notify(e?.message ?? "Could not load the case", true);
    }
  }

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
          <Field label="Jurisdiction">
            <Select value={form.jurisdiction} onChange={(v) => set("jurisdiction", v)}
              autoSingle={false} options={JURISDICTIONS} />
          </Field>
          <Field label="Segment">
            <Select value={form.segment} onChange={(v) => set("segment", v)}
              autoSingle={false} options={SEGMENTS} />
          </Field>
          <Field label="Sector">
            <input value={form.sector} onChange={(e) => set("sector", e.target.value)} />
          </Field>
        </div>

        <div className="btnrow" style={{ alignItems: "flex-end", gap: 12, flexWrap: "wrap", marginTop: 4 }}>
          <Field label="Facility type">
            <Select value={form.facilityType} onChange={(v) => set("facilityType", v)}
              autoSingle={false} options={FACILITY_TYPES} />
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
          <Field label="Collateral type">
            <Select value={form.collateralType} onChange={(v) => set("collateralType", v)}
              autoSingle={false} placeholder="— none —" options={COLLATERAL_TYPES} />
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
          <Field label="Assumed / quoted grade">
            <Select value={form.assumedGrade} onChange={(v) => set("assumedGrade", v)}
              autoSingle={false} options={GRADES} />
          </Field>
          <Field label="Rating source">
            <Select value={form.ratingSource} onChange={(v) => set("ratingSource", v)}
              autoSingle={false} options={RATING_SOURCES} />
          </Field>
          <Field label="Assumed DSCR"
            hint="Read only for supervisory slotting (specialised lending).">
            <input inputMode="decimal" value={form.assumedDscr}
              onChange={(e) => set("assumedDscr", e.target.value)} />
          </Field>
          <Field label="Due-diligence evidence">
            <Select value={form.dueDiligenceDone} onChange={(v) => set("dueDiligenceDone", v)}
              autoSingle={false}
              options={[{ code: "no", label: "No (uplift applies)" }, { code: "yes", label: "Yes" }]} />
          </Field>
          <Button onClick={openAndPrice} busy={busy} disabled={busy || formInvalid || !actor}>
            Open &amp; price
          </Button>
          {selected && selected.status !== "ATTACHED" && selected.status !== "WITHDRAWN" && (
            <Button kind="ghost" onClick={requote} busy={busy} disabled={busy || formInvalid || !actor}>
              Re-quote {selected.caseRef}
            </Button>
          )}
        </div>
      </Card>

      {selected && (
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
            <Button kind="ghost" onClick={() => setShowTrace((s) => !s)}>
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
        <Card title="Attach to a deal"
          sub="Carrying a quote into a real deal is a named-human transition. It links the case only — the deal's rating, capital and pricing of record are never rewritten."
          right={<div className="gov-chips">
            <HumanBadge label="HUMAN-GATED" />
            <Unchanged label="DEAL FIGURES PRESERVED" />
          </div>}>
          {selected.status === "ATTACHED" ? (
            <div className="alert ok">
              {selected.caseRef} attached to <b className="mono">{selected.applicationReference}</b>{" "}
              by <b>{selected.attachedBy}</b>. The deal's own rating / capital / pricing of record
              were not written to.
            </div>
          ) : (
            <div className="btnrow" style={{ alignItems: "flex-end", gap: 12, flexWrap: "wrap" }}>
              <Field label="Deal">
                <Select value={attachRef} onChange={setAttachRef} placeholder="— select deal —"
                  autoSingle={false}
                  options={(apps.data ?? []).map((a: any) => ({
                    code: String(a.reference),
                    label: `${a.reference} · ${a.counterpartyName ?? ""}`,
                  }))} />
              </Field>
              <Button onClick={attach} busy={busy}
                disabled={busy || !attachRef.trim() || !actor || selected.status !== "PRICED"}>
                Attach {selected.caseRef}
              </Button>
              {selected.status === "DRAFT" && (
                <span className="sub">Price the case before attaching it.</span>
              )}
            </div>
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
