/**
 * Disbursement & CPs — the pre-disbursement gate of one approved deal (contract §2.2).
 *
 *   1. The drawdown gate per facility: every mandatory condition precedent CLEARED or WAIVED.
 *   2. The CP register seeded from CP_MASTER, with its governance: add, amend (only where the
 *      template declares the condition editable), withdraw (never a mandatory, non-editable or
 *      self-authored one), clear with evidence, waive and reject with a reason, the resolution
 *      trace ("Why this register?") and a nudge to the desk.
 *   3. Drawdown tranches: request → authorize (CP gate) → release, with three distinct humans.
 *   4. Project-finance milestones / reserves / waterfall, and the repayment leg (maker-checker).
 *
 * The gate is enforced server-side; the GateButtons state the SoD rule before the click, and every
 * amount, reason, purpose and evidence reference is typed by the human in the confirm dialog.
 */
import { useCallback, useEffect, useMemo, useState, type ReactNode } from "react";
import { policyAskFields } from "../policy-field";
import { useFieldPolicy } from "../field-policy";
import { cps as cpApi, disbursement, fmt, origination, pf as pfApi, repayments as rpmtApi } from "../api";
import { useApp } from "../app-context";
import { sameActor } from "../authz";
import { isSanctionedDeal, SANCTIONED_LABEL } from "../screens";
import { ReleaseStatusBlock, useReleaseStatus } from "./LimitReleaseStatus";
import { drawdownAuthorizeConsequence, drawdownReleaseConsequence } from "./gate-consequence";
import {
  AsyncState, Badge, Button, Card, DataTable, DeterministicBadge, EmptyState, Field, Fold, GateButton, HumanBadge, KeyValue,
  Modal, NavLink, Notice, PageHeader, Panel, RefusalNotice, RequireDeal, Select, SourceBadge, Stat, StatGrid,
  StatusChip, humanize, useAction, useAsync, useDeal, useFocus, type AskField, type AsyncResult, type Col, type Tone,
} from "../ui";

// Drawdown / PF statuses the shared vocabulary does not list yet (foundation follow-up). Everything
// else falls through to statusTone.
const LOCAL_TONE: Record<string, Tone> = {
  AUTHORIZED: "ok", REVERSED: "neutral", PLANNED: "info", LIE_CERTIFIED: "ok", DRAWN: "ok", FUNDED: "ok",
};
function Status({ status, label }: { status?: string | null; label?: string }) {
  // tone override: disbursement-local statuses missing from the shared vocabulary (see LOCAL_TONE)
  return <StatusChip status={status} label={label} tone={LOCAL_TONE[String(status ?? "")]} />;
}

const money = (v: any, ccy?: string | null) => fmt.money(v == null ? (v as any) : Number(v), ccy ?? undefined);
/** Banker label for a facility pick: "Facility <ordinal> — <type> · <amount ccy>" (the reference rides in the code). */
const facilityOptions = (facilities: any[]) => facilities.map((f: any, i: number) => ({
  code: String(f.reference),
  label: `Facility ${i + 1} — ${f.facilityType ? humanize(f.facilityType) : "type not stated"} · ${money(f.amount, f.currency)}`,
}));
const positive = (v: string | boolean) => (Number(v) > 0 ? null : "Enter a positive amount");
const nonNegativeInt = (v: string | boolean) =>
  String(v).trim() === "" || (Number.isInteger(Number(v)) && Number(v) >= 0) ? null : "Enter a whole number of days";

export default function Disbursement() {
  const [focusFacility, setFocusFacility] = useState<string | null>(null);
  useFocus("facility", (f) => setFocusFacility(f));
  const focusUsed = useCallback(() => setFocusFacility(null), []);
  return (
    <div className="grid">
      <PageHeader lanes={["human", "det"]} context="deal" dealFilter={isSanctionedDeal} dealFilterLabel={SANCTIONED_LABEL} />
      <RequireDeal filter={isSanctionedDeal} filterLabel={SANCTIONED_LABEL}>
        {(ref) => <DisbursementBody key={ref} reference={ref} focusFacility={focusFacility} onFocusUsed={focusUsed} />}
      </RequireDeal>
    </div>
  );
}

function DisbursementBody({ reference, focusFacility, onFocusUsed }: {
  reference: string; focusFacility: string | null; onFocusUsed: () => void;
}) {
  const facs = useAsync(() => origination.facilities(reference), [reference]);
  const facilities: any[] = useMemo(() => facs.data ?? [], [facs.data]);
  const [facilityRef, setFacilityRef] = useState("");
  const [missing, setMissing] = useState<string | null>(null);

  // {focus facility:<ref>} wins; otherwise a deal with exactly ONE facility opens on it. With several,
  // nothing is pre-selected (P1-CTX-b): the conditions and drawdowns belong to the facility a human
  // picks, never silently to whichever the list returned first.
  useEffect(() => {
    if (!facs.data) return;
    if (focusFacility) {
      if (facilities.some((f) => f.reference === focusFacility)) { setFacilityRef(focusFacility); setMissing(null); } else setMissing(focusFacility);
      onFocusUsed();
      return;
    }
    if (!facilityRef && facilities.length === 1) setFacilityRef(facilities[0].reference);
  }, [facs.data, facilities, focusFacility, facilityRef, onFocusUsed]);

  const facility = facilities.find((f) => f.reference === facilityRef) ?? null;
  const options = facilityOptions(facilities);
  // Deal-level, so it shows before a facility is picked as well as after — beside the drawdowns whose release it governs.
  const releaseCard = <LimitReleaseCard reference={reference} reloadKey={facs.data} />;

  return (
    <AsyncState q={facs} what="facilities" isEmpty={(d) => (d ?? []).length === 0}
      empty={{ title: `No facilities on ${reference}`, sub: "Propose the facilities in Deal Structuring first.", action: <NavLink to="structuring" kind="button">Open Deal Structuring →</NavLink> }}>
      {() => (
        <>
          {missing && <Notice kind="warn">Record {missing} not found on {reference}.</Notice>}
          {facility
            ? <FacilityWorkspace key={facility.reference} reference={reference} facility={facility} facilities={facilities} onFacility={setFacilityRef} releaseCard={releaseCard} />
            : (
              <>
              <Card>
                <EmptyState glyph="◯" title="Choose a facility"
                  sub={`${reference} has ${facilities.length} facilities. Pick the facility whose conditions and drawdowns you want to work on.`}
                  action={
                    <Field label="Facility" required>
                      <Select value={facilityRef} onChange={setFacilityRef} options={options} placeholder="Choose a facility…" ariaLabel="Facility" />
                    </Field>
                  } />
              </Card>
              {releaseCard}
              </>
            )}
        </>
      )}
    </AsyncState>
  );
}

/**
 * The deal's LIMIT release posture (limit-service release-status) — not a drawdown release. With
 * release_required_for_utilisation off (the default) the limit lines were built ACTIVE and a released
 * drawdown books utilisation without any limit release; the card says which is true for this deal.
 */
function LimitReleaseCard({ reference, reloadKey }: { reference: string; reloadKey: unknown }) {
  const q = useReleaseStatus(reference, [reloadKey]);
  return (
    <Card title="Limit release status" right={<DeterministicBadge label="LIMIT-SERVICE · OF RECORD" />}>
      <ReleaseStatusBlock reference={reference} q={q} />
    </Card>
  );
}

function FacilityWorkspace({ reference, facility, facilities, onFacility, releaseCard }: {
  reference: string; facility: any; facilities: any[]; onFacility: (f: string) => void; releaseCard: ReactNode;
}) {
  const facilityRef: string = facility.reference;
  const ccy: string | undefined = facility.currency ?? undefined;
  const register = useAsync(() => cpApi.register(reference, facilityRef), [reference, facilityRef]);
  const gate = useAsync(() => cpApi.gate(reference, facilityRef), [reference, facilityRef, register.data]);
  const history = useAsync(() => disbursement.history(reference, facilityRef), [reference, facilityRef]);
  const milestones = useAsync(() => pfApi.milestones(reference, facilityRef), [reference, facilityRef]);
  const reserves = useAsync(() => pfApi.reserves(reference), [reference]);
  const [highlightCp, setHighlightCp] = useState<number | null>(null);

  const isPf = (milestones.data ?? []).length > 0 || (reserves.data ?? []).length > 0;
  const released = (history.data ?? []).some((d: any) => d.status === "RELEASED");

  const showCp = (code: string) => {
    const cp = (register.data ?? []).find((c: any) => c.code === code);
    if (!cp) return;
    setHighlightCp(cp.id);
    // Two frames: the register's fold opens on the highlight (an effect) before the row is scrolled to.
    requestAnimationFrame(() => requestAnimationFrame(() => document.getElementById(`cp-row-${cp.id}`)?.scrollIntoView({ block: "center", behavior: "smooth" })));
  };

  return (
    <>
      <GateCard reference={reference} facility={facility} facilities={facilities} onFacility={onFacility}
        gate={gate} register={register} onShowCp={showCp} />
      <CpRegisterCard reference={reference} facility={facility} register={register} highlight={highlightCp} />
      {isPf && <MilestonesCard milestones={milestones} />}
      {isPf && (reserves.data ?? []).length > 0 && <ReservesCard reserves={reserves} />}
      <DrawdownsCard reference={reference} facility={facility} history={history} milestones={milestones.data ?? []} isPf={isPf} />
      {releaseCard}
      {isPf && released && <WaterfallCard reference={reference} facilityRef={facilityRef} currency={ccy} />}
      {released && <RepaymentsCard reference={reference} facility={facility} history={history} />}
    </>
  );
}

// ── 1. The drawdown gate ────────────────────────────────────────────────────────────────────
function GateCard({ reference, facility, facilities, onFacility, gate, register, onShowCp }: {
  reference: string; facility: any; facilities: any[]; onFacility: (f: string) => void;
  gate: AsyncResult<any>; register: AsyncResult<any[]>; onShowCp: (code: string) => void;
}) {
  const ctx = useApp();
  const { run, busy } = useAction();
  const g = gate.data;
  const seed = () => run(() => cpApi.seed(reference, ctx.actor), {
    success: (r: any[]) => `Seeded ${r?.length ?? 0} condition(s) from CP_MASTER`,
    reload: register.reload,
  });
  return (
    <Card title="Drawdown gate"
      sub="Every mandatory condition precedent must be CLEARED or WAIVED before a drawdown on this facility can be authorized."
      right={
        <div className="row gap-6">
          <DeterministicBadge label="CP GATE · DETERMINISTIC" />
          {g && (g.canDrawdown
            ? <StatusChip status="CLEARED" label="GATE OPEN" />
            : <StatusChip status="BLOCKED" label={`GATE CLOSED · ${(g.blockers ?? []).length} BLOCKER(S)`} />)}
        </div>
      }>
      <div className="form-grid">
        <Field label="Facility" required>
          <Select value={facility.reference} onChange={onFacility} options={facilityOptions(facilities)} ariaLabel="Facility" />
        </Field>
      </div>
      <AsyncState q={gate} what="the drawdown gate">
        {(gd) => (
          <>
            <KeyValue items={[
              ["Facility", <span><span className="ref">{facility.reference}</span> · {facility.facilityType}</span>],
              ["Sanctioned", <span className="mono">{money(facility.amount, facility.currency)}</span>],
              ["Mandatory conditions", `${(gd.mandatoryTotal ?? 0) - (gd.mandatoryOpen ?? 0)} of ${gd.mandatoryTotal ?? 0} cleared or waived`],
            ]} />
            {!gd.canDrawdown && (gd.blockers ?? []).length > 0 && (
              <div className="mt-8">
                <Notice kind="warn" title="Open blockers">
                  <ul className="mt-4">
                    {gd.blockers.map((b: any) => {
                      const inRegister = (register.data ?? []).some((c: any) => c.code === b.code);
                      return (
                        <li key={b.code}>
                          <span className="ref">{b.code}</span> — {b.title}{" "}
                          {inRegister && <Button kind="ghost" size="sm" onClick={() => onShowCp(b.code)}>Show in register ↓</Button>}
                          {b.code === "CP_REGISTER_NOT_SEEDED" && <Button kind="subtle" size="sm" busy={busy} onClick={seed}>Seed from CP_MASTER</Button>}
                        </li>
                      );
                    })}
                  </ul>
                  <div className="small mt-4">
                    Documentation items that satisfy a condition are complied in{" "}
                    <NavLink to="cad" showDisabled>CAD Checklist</NavLink>.
                  </div>
                </Notice>
              </div>
            )}
          </>
        )}
      </AsyncState>
    </Card>
  );
}

// ── 2. The CP register and its governance ───────────────────────────────────────────────────
function CpRegisterCard({ reference, facility, register, highlight }: {
  reference: string; facility: any; register: AsyncResult<any[]>; highlight: number | null;
}) {
  const ctx = useApp();
  const { run, busy, refusal, refusalKind } = useAction();
  const docs = useAsync(() => origination.docs(reference), [reference]);
  const [showConfig, setShowConfig] = useState(false);
  const rows: any[] = register.data ?? [];

  const docOptions = (docs.data ?? []).map((d: any) => ({
    code: `Document #${d.id} · ${d.fileName}`, label: `${d.fileName} (${d.classifiedType ?? d.declaredType ?? "document"} · #${d.id})`,
  }));

  const seed = () => run(() => cpApi.seed(reference, ctx.actor), {
    success: (r: any[]) => `Seeded ${r?.length ?? 0} condition(s) from CP_MASTER`, reload: register.reload,
  });
  const nudge = () => run(() => cpApi.nudge(reference, ctx.actor), {
    success: (r: any) => `Nudged the desk on ${r?.nudged ?? 0} facility register(s) with open mandatory conditions`,
  });
  const add = () => run((input) => cpApi.add(reference, {
    facilityRef: facility.reference,
    code: String(input?.code ?? "").trim(),
    title: String(input?.title ?? "").trim(),
    description: String(input?.description ?? "").trim() || undefined,
    mandatory: input?.mandatory === true,
    targetDays: String(input?.targetDays ?? "").trim() === "" ? undefined : Number(input?.targetDays),
  }, ctx.actor), {
    confirm: {
      title: `Add a condition to ${facility.reference}`,
      body: "A custom condition joins this facility's register. A mandatory one blocks the drawdown gate until it is cleared or waived.",
      confirmLabel: "Add condition",
      fields: [
        { name: "code", label: "Code", required: true, placeholder: "CP-…" },
        { name: "title", label: "Title", required: true },
        { name: "description", label: "Description (optional)", kind: "textarea" },
        { name: "mandatory", label: "Mandatory — blocks the drawdown gate", kind: "checkbox", initial: true },
        { name: "targetDays", label: "Target (days, optional)", kind: "number", min: 0, validate: nonNegativeInt },
      ],
    },
    success: "Condition added", reload: register.reload,
  });
  const clear = (cp: any) => run((input) => cpApi.clear(cp.id, {
    evidenceRef: String(input?.evidenceDoc || input?.evidenceRef || "").trim(),
    note: String(input?.note ?? "").trim() || undefined,
  }, ctx.actor), {
    confirm: {
      title: `Clear ${cp.code}`, body: cp.title, confirmLabel: "Clear condition",
      fields: [
        ...(docOptions.length > 0 ? [{
          name: "evidenceDoc", label: "Evidence document (this deal's DMS)", kind: "select" as const, options: docOptions,
        }] : []),
        {
          name: "evidenceRef", label: docOptions.length > 0 ? "Or another evidence reference" : "Evidence reference",
          hint: "The reference of the document or confirmation that satisfies this condition.",
          validate: (v, all) => (String(v ?? "").trim() || String(all.evidenceDoc ?? "").trim() ? null : "Name the evidence that satisfies this condition"),
        },
        { name: "note", label: "Note (optional)", kind: "textarea" },
      ],
    },
    success: `${cp.code} cleared`, reload: register.reload,
  });
  const waive = (cp: any) => run((input) => cpApi.waive(cp.id, {
    reason: String(input?.reason ?? "").trim(), note: String(input?.note ?? "").trim() || undefined,
  }, ctx.actor), {
    confirm: {
      title: `Waive ${cp.code}`, body: cp.title, confirmLabel: "Waive condition",
      fields: [
        { name: "reason", label: "Waiver reason", kind: "textarea", required: true },
        { name: "note", label: "Note (optional)", kind: "textarea" },
      ],
    },
    success: `${cp.code} waived`, reload: register.reload,
  });
  const reject = (cp: any) => run((input) => cpApi.reject(cp.id, { reason: String(input?.reason ?? "").trim() }, ctx.actor), {
    confirm: {
      title: `Reject ${cp.code}`, tone: "danger", body: cp.title, confirmLabel: "Reject condition",
      fields: [{ name: "reason", label: "Reason", kind: "textarea", required: true }],
    },
    success: `${cp.code} rejected`, reload: register.reload,
  });
  const amend = (cp: any) => {
    const fields: AskField[] = [
      {
        name: "title", label: "Title", required: true, initial: cp.title ?? "",
        validate: (_v, all) => (String(all.title ?? "").trim() === String(cp.title ?? "")
          && String(all.description ?? "").trim() === String(cp.description ?? "")
          && String(all.targetDays ?? "").trim() === String(cp.targetDays ?? "")
          ? "Change the title, description or target" : null),
      },
      { name: "description", label: "Description", kind: "textarea", initial: cp.description ?? "" },
      { name: "targetDays", label: "Target (days)", kind: "number", min: 0, initial: cp.targetDays == null ? "" : String(cp.targetDays), validate: nonNegativeInt },
      { name: "note", label: "Why the amendment (optional)", kind: "textarea" },
    ];
    return run((input) => {
      const body: any = { note: String(input?.note ?? "").trim() || undefined };
      const t = String(input?.title ?? "").trim();
      const d = String(input?.description ?? "").trim();
      const days = String(input?.targetDays ?? "").trim();
      if (t !== String(cp.title ?? "")) body.title = t;
      if (d !== String(cp.description ?? "")) body.description = d;
      if (days !== String(cp.targetDays ?? "") && days !== "") body.targetDays = Number(days);
      return cpApi.amend(cp.id, body, ctx.actor);
    }, {
      confirm: { title: `Amend ${cp.code}`, body: "The mandatory axis is configuration and cannot be amended here.", confirmLabel: "Amend condition", fields },
      success: `${cp.code} amended`, reload: register.reload,
    });
  };
  const withdraw = (cp: any) => run((input) => cpApi.withdraw(cp.id, { reason: String(input?.reason ?? "").trim() }, ctx.actor), {
    confirm: {
      title: `Withdraw ${cp.code}`, tone: "danger", body: `${cp.title} leaves this facility's register.`, confirmLabel: "Withdraw condition",
      fields: [{ name: "reason", label: "Reason", kind: "textarea", required: true }],
    },
    success: `${cp.code} withdrawn`, reload: register.reload,
  });

  const withdrawBlock = (cp: any): string | null =>
    cp.mandatory ? "Mandatory — cannot be withdrawn"
      : cp.editable === false ? "Non-editable per CP_MASTER"
      : sameActor(ctx.actor, cp.addedBy) ? "You added it — a different person withdraws (SoD)"
      : null;

  const cols: Col<any>[] = [
    {
      key: "code", header: "Code", nowrap: true,
      render: (cp) => <span id={`cp-row-${cp.id}`} className="ref">{cp.code}</span>,
    },
    {
      key: "title", header: "Condition", render: (cp) => (
        <div>
          <div>{cp.title}</div>
          {cp.description && <div className="small muted">{cp.description}</div>}
          {cp.targetDays != null && <div className="small muted">target {cp.targetDays} day(s)</div>}
        </div>
      ),
    },
    {
      key: "mandatory", header: "Required", value: (cp) => (cp.mandatory ? "MANDATORY" : "OPTIONAL"),
      // tone override: MANDATORY is a requirement flag, not a workflow status
      render: (cp) => (cp.mandatory ? <StatusChip status="MANDATORY" tone="info" /> : <StatusChip status="OPTIONAL" />),
    },
    {
      key: "source", header: "Configuration", sortable: false, value: (cp) => `${cp.source} ${cp.editable === false ? "NON-EDITABLE" : ""} ${cp.populateMode ?? ""}`,
      render: (cp) => (
        <div className="row gap-6">
          <Badge kind="info">{cp.source === "TEMPLATE" ? "TEMPLATE" : "CUSTOM"}</Badge>
          {cp.editable === false && <Badge kind="info">NON-EDITABLE</Badge>}
          {cp.populateMode && cp.populateMode !== "NOT_APPLICABLE" && <Badge kind="info">{humanize(cp.populateMode).toUpperCase()}</Badge>}
        </div>
      ),
    },
    { key: "status", header: "Status", render: (cp) => <Status status={cp.status} /> },
    {
      key: "by", header: "Decided by", sortable: false,
      value: (cp) => [cp.clearedBy, cp.waivedBy, cp.rejectedBy, cp.withdrawnBy, cp.amendedBy].filter(Boolean).join(" "),
      render: (cp) => (
        <div className="small muted">
          {cp.addedBy && cp.source !== "TEMPLATE" && <div>added by {cp.addedBy}</div>}
          {cp.clearedBy && <div>cleared by {cp.clearedBy}{cp.evidenceRef && <> · {cp.evidenceRef}</>}</div>}
          {cp.waivedBy && <div>waived by {cp.waivedBy}{cp.waivedReason && <> — “{cp.waivedReason}”</>}</div>}
          {cp.rejectedBy && <div>rejected by {cp.rejectedBy}{cp.rejectedReason && <> — “{cp.rejectedReason}”</>}</div>}
          {cp.withdrawnBy && <div>withdrawn by {cp.withdrawnBy}{cp.withdrawnReason && <> — “{cp.withdrawnReason}”</>}</div>}
          {cp.amendedBy && <div>amended by {cp.amendedBy}{cp.amendedNote && <> — “{cp.amendedNote}”</>}</div>}
        </div>
      ),
    },
    {
      key: "act", header: "Actions", sortable: false, filterable: false, csv: false, render: (cp) => cp.status !== "OPEN" ? null : (
        <div className="btnrow">
          <Button kind="subtle" size="sm" busy={busy} onClick={() => clear(cp)}>Clear…</Button>
          <Button kind="subtle" size="sm" busy={busy} onClick={() => waive(cp)}>Waive…</Button>
          <Button kind="danger" size="sm" busy={busy} onClick={() => reject(cp)}>Reject…</Button>
          <GateButton kind="ghost" size="sm" busy={busy} allowed={cp.editable !== false} reason="Non-editable per CP_MASTER" onClick={() => amend(cp)}>Amend…</GateButton>
          <GateButton kind="ghost" size="sm" busy={busy} allowed={!withdrawBlock(cp)} reason={withdrawBlock(cp)} onClick={() => withdraw(cp)}>Withdraw…</GateButton>
        </div>
      ),
    },
  ];

  // Rows grouped by the template's screen / section (a FLAT template seeds DEFAULT · DEFAULT).
  const groups = useMemo(() => {
    const m = new Map<string, any[]>();
    for (const cp of rows) {
      const k = `${cp.screenKey ?? "DEFAULT"} · ${cp.sectionKey ?? "DEFAULT"}`;
      m.set(k, [...(m.get(k) ?? []), cp]);
    }
    return [...m.entries()];
  }, [rows]);
  const flat = groups.length <= 1 && (groups[0]?.[0] ?? "DEFAULT · DEFAULT") === "DEFAULT · DEFAULT";

  return (
    <Card title="Conditions precedent register"
      sub={`Seeded from CP_MASTER for ${facility.facilityType} on ${facility.reference}.`}
      right={
        <div className="row gap-6">
          <HumanBadge label="NAMED HUMAN DECIDES" />
          <Button kind="ghost" size="sm" onClick={() => setShowConfig(true)}>Why this register?</Button>
        </div>
      }>
      <div className="btnrow">
        <Button size="sm" busy={busy} onClick={add}>+ Add condition…</Button>
        <Button kind="subtle" size="sm" busy={busy} onClick={seed}>Seed from CP_MASTER</Button>
        <Button kind="ghost" size="sm" busy={busy} disabled={!rows.some((c) => c.status === "OPEN" && c.mandatory)} onClick={nudge}>Nudge the desk</Button>
      </div>
      {refusal && <div className="mt-8"><RefusalNotice message={refusal} kind={refusalKind ?? undefined} /></div>}
      <div className="mt-12">
        <AsyncState q={register} what="the CP register" isEmpty={(d) => (d ?? []).length === 0}
          empty={{ title: "No conditions yet", sub: "Seed the register from CP_MASTER, or add a custom condition.", action: <Button kind="ghost" busy={busy} onClick={seed}>Seed from CP_MASTER</Button> }}>
          {() => (
            // Open while a condition awaits a decision; once every one is decided the register is the record.
            <Fold label="Show the conditions" count={rows.length} defaultOpen={rows.some((c) => c.status === "OPEN")} forceOpen={highlight != null}>
              {groups.map(([k, list]) => {
                const table = (
                  <DataTable<any> id={flat ? "disbursement-cp-register" : `disbursement-cp-register-${k}`} key={k} rows={list} rowKey={(cp) => String(cp.id)} columns={cols}
                    minimal={list.length <= 12} rowClassName={(cp) => (cp.id === highlight ? "is-selected" : undefined)} />
                );
                return flat ? table : <Panel key={k} title={k}>{table}</Panel>;
              })}
            </Fold>
          )}
        </AsyncState>
      </div>
      {showConfig && <CpConfigModal reference={reference} facilityRef={facility.reference} onClose={() => setShowConfig(false)} />}
    </Card>
  );
}

function CpConfigModal({ reference, facilityRef, onClose }: { reference: string; facilityRef: string; onClose: () => void }) {
  const cfg = useAsync(() => cpApi.config(reference, facilityRef), [reference, facilityRef]);
  return (
    <Modal title="Why this register?" sub={`The CP_MASTER configuration behind ${facilityRef}`} onClose={onClose} wide>
      <AsyncState q={cfg} what="the CP configuration">
        {(c) => (
          <>
            <div className="row gap-6"><DeterministicBadge label="RESOLUTION TRACE · DETERMINISTIC" /><StatusChip status={c.resolution} tone={c.resolution === "NONE" ? "bad" : "info"} /></div>
            <div className="mt-8">
              <KeyValue items={[
                ["Facility type", c.facilityType ?? "—"],
                ["Counterparty type", c.counterpartyType ?? "—"],
                ["Jurisdiction", c.jurisdiction ?? "—"],
                ["CP_MASTER record", <span className="ref">{c.resolvedRecordKey ?? "—"}</span>],
                ["Resolved under", c.resolvedJurisdiction ?? "—"],
                ["Resolution", c.resolution === "LITERAL" ? "Authored for this facility type" : c.resolution === "CANONICAL" ? "Through the canonical alias fallback" : "No template declares a condition"],
                ["Shape", humanize(c.shape)],
                ["Conditions", `${c.applicableItems} of ${c.declaredItems} declared apply to this counterparty type`],
              ]} />
            </div>
            <div className="mt-12">
              <DataTable<any> id="cp-config-items" rows={c.items ?? []} rowKey={(i) => `${i.screenKey}-${i.sectionKey}-${i.code}`}
                minimal={(c.items ?? []).length <= 12} empty="The template declares no conditions."
                columns={[
                  { key: "code", header: "Code", nowrap: true, render: (i) => <span className="ref">{i.code}</span> },
                  { key: "title", header: "Condition" },
                  { key: "section", header: "Screen · section", value: (i) => `${i.screenKey} · ${i.sectionKey}`, render: (i) => `${i.screenKey} · ${i.sectionKey}` },
                  { key: "mandatory", header: "Mandatory", value: (i) => (i.mandatory ? "yes" : "no"), render: (i) => (i.mandatory ? "Yes" : "No") },
                  { key: "editable", header: "Editable", value: (i) => (i.editable ? "yes" : "no"), render: (i) => (i.editable ? "Yes" : "No") },
                  { key: "populateMode", header: "Populate", render: (i) => humanize(i.populateMode) },
                  { key: "targetDays", header: "Target (days)", align: "right", render: (i) => i.targetDays ?? "—" },
                ]} />
            </div>
          </>
        )}
      </AsyncState>
    </Modal>
  );
}

// ── PF: milestones and reserves ────────────────────────────────────────────────────────────
function MilestonesCard({ milestones }: { milestones: AsyncResult<any[]> }) {
  const ctx = useApp();
  const { run, busy } = useAction();
  const certify = (m: any) => run((input) => pfApi.certify(m.id, { certificationRef: String(input?.certificationRef ?? "").trim() }, ctx.actor), {
    confirm: {
      title: `LIE-certify milestone #${m.sequence} · ${m.name}`, confirmLabel: "Certify",
      fields: [{ name: "certificationRef", label: "LIE certification reference", required: true, hint: "The reference the Lender's Independent Engineer issued." }],
    },
    success: "Milestone LIE-certified", reload: milestones.reload,
  });
  return (
    <Card title="Construction milestones" sub="A drawdown against a milestone is blocked until the milestone is LIE-certified.">
      <AsyncState q={milestones} what="milestones">
        {(rows) => (
          <DataTable<any> id="disbursement-milestones" rows={rows} rowKey={(m) => String(m.id)} minimal={rows.length <= 12}
            columns={[
              { key: "sequence", header: "#", align: "right", render: (m) => `#${m.sequence}` },
              { key: "name", header: "Milestone" },
              { key: "plannedAmount", header: "Planned", align: "right", nowrap: true, render: (m) => money(m.plannedAmount, m.currency) },
              { key: "plannedDate", header: "Planned date", nowrap: true, render: (m) => fmt.date(m.plannedDate) },
              { key: "status", header: "Status", render: (m) => <Status status={m.status} /> },
              { key: "cert", header: "LIE certificate", value: (m) => m.certificationRef ?? "", render: (m) => (m.certificationRef ? <span className="small">{m.certificationRef} · {m.lieCertifiedBy}</span> : "—") },
              {
                key: "act", header: "", sortable: false, filterable: false, csv: false,
                render: (m) => (m.status === "PLANNED" ? <Button kind="subtle" size="sm" busy={busy} onClick={() => certify(m)}>LIE certify…</Button> : null),
              },
            ]} />
        )}
      </AsyncState>
    </Card>
  );
}

function ReservesCard({ reserves }: { reserves: AsyncResult<any[]> }) {
  const ctx = useApp();
  const { run, busy } = useAction();
  const fund = (r: any) => run((input) => pfApi.fund(r.id, { amount: Number(input?.amount) }, ctx.actor), {
    confirm: {
      title: `Fund the ${r.accountType} reserve`, confirmLabel: "Fund reserve",
      body: `Required ${money(r.requiredAmount, r.currency)} · balance ${money(r.currentBalance, r.currency)}.`,
      fields: [{ name: "amount", label: `Funding amount (${r.currency ?? "—"})`, kind: "number", required: true, min: 0, validate: positive }],
    },
    success: "Reserve funded", reload: reserves.reload,
  });
  return (
    <Card title="Reserve accounts · DSRA / TRA" sub="Required reserves must be funded before drawdowns proceed — a shortfall blocks the PF gate.">
      <AsyncState q={reserves} what="reserve accounts">
        {(rows) => (
          <DataTable<any> id="disbursement-reserves" rows={rows} rowKey={(r) => String(r.id)} minimal={rows.length <= 12}
            columns={[
              { key: "accountType", header: "Account", render: (r) => <span className="ref">{r.accountType}</span> },
              { key: "requiredAmount", header: "Required", align: "right", nowrap: true, render: (r) => money(r.requiredAmount, r.currency) },
              { key: "currentBalance", header: "Balance", align: "right", nowrap: true, render: (r) => money(r.currentBalance, r.currency) },
              { key: "status", header: "Status", render: (r) => <Status status={r.status} /> },
              { key: "act", header: "", sortable: false, filterable: false, csv: false, render: (r) => <Button kind="subtle" size="sm" busy={busy} onClick={() => fund(r)}>Fund…</Button> },
            ]} />
        )}
      </AsyncState>
    </Card>
  );
}

// ── 3. Drawdown tranches ───────────────────────────────────────────────────────────────────
function DrawdownsCard({ reference, facility, history, milestones, isPf }: {
  reference: string; facility: any; history: AsyncResult<any[]>; milestones: any[]; isPf: boolean;
}) {
  const ctx = useApp();
  // Limits is counterparty-scoped: the link carries THIS deal's counterparty, never an earlier explicit cp.
  const { deal } = useDeal();
  const dealCp: string | undefined = deal?.reference === reference ? deal?.counterpartyRef : undefined;
  const { run, busy, refusal, refusalKind } = useAction();
  const ccy: string = facility.currency;
  const me = (who?: string | null) => sameActor(ctx.actor, who);
  // The deal's release posture, so the release dialog can say when limit-service would refuse it.
  const releaseQ = useReleaseStatus(reference, [history.data]);
  const authorizeConsequence = (d: any) => drawdownAuthorizeConsequence(d, money(d.amount, d.currency), facility.reference, isPf);
  const releaseConsequence = (d: any) =>
    drawdownReleaseConsequence(d, money(d.amount, d.currency), facility.reference, releaseQ.data, !!releaseQ.error);

  const drawdownPolicy = useFieldPolicy("DRAWDOWN_REQUEST");
  const request = () => run((input) => disbursement.request(reference, {
    facilityRef: facility.reference, amount: Number(input?.amount), currency: ccy,
    purpose: String(input?.purpose ?? "").trim(),
    narrative: String(input?.narrative ?? "").trim() || undefined,
    milestoneSequence: String(input?.milestone ?? "").trim() === "" ? undefined : Number(input?.milestone),
  }, ctx.actor), {
    confirm: {
      title: `Request a drawdown on ${facility.reference}`, confirmLabel: "Request drawdown",
      body: "A different person authorizes it against the CP gate, and a third person releases it.",
      // FIELD_POLICY form DRAWDOWN_REQUEST (Master Data → Field rules): labels, help, hide / required per field.
      fields: policyAskFields(drawdownPolicy, [
        { name: "amount", label: `Drawdown amount (${ccy})`, kind: "number", required: true, min: 0, validate: positive },
        { name: "purpose", label: "Purpose", required: true, hint: "What this tranche funds." },
        { name: "narrative", label: "Narrative (optional)", kind: "textarea" },
        ...(isPf ? [milestones.length > 0
          ? { name: "milestone", label: "Milestone this tranche draws against (optional)", kind: "select" as const,
            options: milestones.map((m: any) => ({ code: String(m.sequence), label: `#${m.sequence} · ${m.name} · ${humanize(m.status)}` })),
            hint: "The PF gate blocks the draw until this milestone is LIE-certified." }
          : { name: "milestone", label: "Milestone sequence (optional)", kind: "number" as const, min: 1 }] : []),
      ], { milestone: "milestoneSequence" }),
    },
    success: "Drawdown requested — a different person must authorize it", reload: history.reload,
  });
  const authorize = (d: any) => run((input) => disbursement.authorize(d.id, { note: String(input?.note ?? "").trim() || undefined }, ctx.actor), {
    confirm: {
      title: `Authorize drawdown #${d.drawdownNo}`, confirmLabel: "Authorize",
      body: `${money(d.amount, d.currency)} requested by ${d.requestedBy ?? "—"}${d.purpose ? ` for ${d.purpose}` : ""}. The server checks the CP gate.`,
      ...authorizeConsequence(d),
      fields: [{ name: "note", label: "Note (optional)", kind: "textarea" }],
    },
    success: "Drawdown authorized — a third person releases it", reload: history.reload,
  });
  const release = (d: any) => run(() => disbursement.release(d.id, ctx.actor), {
    confirm: {
      title: `Release drawdown #${d.drawdownNo}`, confirmLabel: "Release",
      body: `Releases ${money(d.amount, d.currency)} and books the utilisation on the limit ledger. Undoing it needs a reversal.`,
      ...releaseConsequence(d),
    },
    success: "Drawdown released — utilisation booked on the limit ledger", reload: history.reload,
  });
  const reject = (d: any) => run((input) => disbursement.reject(d.id, { reason: String(input?.reason ?? "").trim() }, ctx.actor), {
    confirm: {
      title: `Reject drawdown #${d.drawdownNo}`, tone: "danger", confirmLabel: "Reject",
      fields: [{ name: "reason", label: "Reason", kind: "textarea", required: true }],
    },
    success: "Drawdown rejected", reload: history.reload,
  });
  const cancel = (d: any) => run((input) => disbursement.cancel(d.id, { reason: String(input?.reason ?? "").trim() }, ctx.actor), {
    confirm: {
      title: `Cancel drawdown #${d.drawdownNo}`, tone: "danger", confirmLabel: "Cancel drawdown", cancelLabel: "Keep it",
      fields: [{ name: "reason", label: "Reason", kind: "textarea", required: true }],
    },
    success: "Drawdown cancelled", reload: history.reload,
  });
  const reverse = (d: any) => run((input) => disbursement.reverse(d.id, { reason: String(input?.reason ?? "").trim() }, ctx.actor), {
    confirm: {
      title: `Reverse drawdown #${d.drawdownNo}`, tone: "danger", confirmLabel: "Reverse",
      body: `Undoes the ${money(d.amount, d.currency)} limit booking.`,
      fields: [{ name: "reason", label: "Reason", kind: "textarea", required: true }],
    },
    success: "Drawdown reversed — limit ledger restored", reload: history.reload,
  });
  const amend = (d: any) => run((input) => disbursement.amend(d.id, {
    amount: Number(input?.amount),
    purpose: String(input?.purpose ?? "").trim() && String(input?.purpose ?? "").trim() !== (d.purpose ?? "") ? String(input?.purpose).trim() : null,
  }, ctx.actor), {
    confirm: {
      title: `Amend drawdown #${d.drawdownNo}`, confirmLabel: "Amend",
      fields: [
        { name: "amount", label: `New amount (${d.currency})`, kind: "number", required: true, min: 0, validate: positive, hint: `Current ${money(d.amount, d.currency)}` },
        { name: "purpose", label: "Purpose", initial: d.purpose ?? "", hint: "Unchanged = keep the current purpose." },
      ],
    },
    success: "Drawdown amended", reload: history.reload,
  });

  const actions = (d: any) => {
    if (d.status === "DRAFT") {
      return me(d.requestedBy) ? (
        <div className="btnrow">
          <GateButton size="sm" allowed={false} reason="You requested this — a different person authorizes (SoD)"
            consequence={authorizeConsequence(d).consequence} nextOwner={authorizeConsequence(d).nextOwner}>Authorize…</GateButton>
          <Button kind="subtle" size="sm" busy={busy} onClick={() => amend(d)}>Amend…</Button>
          <Button kind="ghost" size="sm" busy={busy} onClick={() => cancel(d)}>Cancel…</Button>
        </div>
      ) : (
        <div className="btnrow">
          <Button size="sm" busy={busy} onClick={() => authorize(d)}>Authorize…</Button>
          <Button kind="danger" size="sm" busy={busy} onClick={() => reject(d)}>Reject…</Button>
        </div>
      );
    }
    if (d.status === "AUTHORIZED") {
      const block = me(d.authorizedBy) ? "You authorized this — a different person releases (SoD)"
        : me(d.requestedBy) ? "You requested this — a third person releases (SoD)" : null;
      return (
        <div className="btnrow">
          <GateButton size="sm" busy={busy} allowed={!block} reason={block} onClick={() => release(d)}
            consequence={releaseConsequence(d).consequence} nextOwner={releaseConsequence(d).nextOwner}>Release…</GateButton>
          {me(d.authorizedBy) && <Button kind="ghost" size="sm" busy={busy} onClick={() => cancel(d)}>Cancel…</Button>}
        </div>
      );
    }
    if (d.status === "RELEASED") {
      return (
        <GateButton kind="ghost" size="sm" busy={busy} allowed={!me(d.releasedBy)} reason="You released this — a different person reverses (SoD)"
          onClick={() => reverse(d)}>Reverse…</GateButton>
      );
    }
    return null;
  };

  const rows: any[] = history.data ?? [];
  return (
    <Card title="Drawdown tranches"
      sub="One row per draw. Request, authorize and release are three different people; the server enforces it."
      right={
        <div className="row gap-6">
          <HumanBadge label="SoD · REQUESTER ≠ AUTHORIZER ≠ RELEASER" />
          <Button size="sm" busy={busy} onClick={request}>Request drawdown…</Button>
        </div>
      }>
      <AsyncState q={history} what="drawdowns" isEmpty={(d) => (d ?? []).length === 0}
        empty={{ title: "No drawdowns yet", sub: "Request the first tranche once the gate is open." }}>
        {() => (
          <DataTable<any> id="disbursement-tranches" rows={rows} rowKey={(d) => String(d.id)} initialSort={{ key: "drawdownNo", dir: "desc" }}
            columns={[
              { key: "drawdownNo", header: "#", align: "right", render: (d) => `#${d.drawdownNo}` },
              { key: "amount", header: "Amount", align: "right", nowrap: true, render: (d) => money(d.amount, d.currency) },
              {
                key: "requestedAmount", header: "Requested (orig.)", align: "right", nowrap: true,
                render: (d) => (d.fxRate ? <div>{money(d.requestedAmount, d.requestedCurrency)}<div className="small muted">FX @ {fmt.num(Number(d.fxRate), 4)}</div></div> : "—"),
              },
              { key: "purpose", header: "Purpose", render: (d) => d.purpose || "—" },
              { key: "status", header: "Status", render: (d) => <Status status={d.status} /> },
              { key: "requestedBy", header: "Requested by", render: (d) => d.requestedBy ?? "—" },
              { key: "authorizedBy", header: "Authorized by", render: (d) => d.authorizedBy ?? "—" },
              { key: "closedBy", header: "Released / closed by", value: (d) => d.releasedBy ?? d.cancelledBy ?? d.rejectedBy ?? "", render: (d) => d.releasedBy ?? d.cancelledBy ?? d.rejectedBy ?? "—" },
              { key: "utilisationRef", header: "Utilisation ref", nowrap: true, render: (d) => (d.utilisationRef ? <span className="ref">{d.utilisationRef}</span> : "—") },
              { key: "act", header: "Actions", sortable: false, filterable: false, csv: false, render: actions },
            ]} />
        )}
      </AsyncState>
      {refusal && <div className="mt-8"><RefusalNotice message={refusal} kind={refusalKind ?? undefined} /></div>}
      {rows.some((d) => d.status === "RELEASED") && (
        <div className="small muted mt-8">
          Released drawdowns are booked as utilisation on the limit ledger — <NavLink to="limits" opts={dealCp ? { cp: dealCp } : undefined} showDisabled>open Limits →</NavLink>
        </div>
      )}
    </Card>
  );
}

// ── PF waterfall projection (computed view; never persisted) ────────────────────────────────
function WaterfallCard({ reference, facilityRef, currency }: { reference: string; facilityRef: string; currency?: string }) {
  const ctx = useApp();
  const { run, busy } = useAction();
  const [cfads, setCfads] = useState("");
  const [omRatio, setOmRatio] = useState("");
  const [covenant, setCovenant] = useState("");
  const [ramp, setRamp] = useState("1");
  const [proj, setProj] = useState<any>(null);
  const n = (s: string) => (s.trim() === "" ? NaN : Number(s));
  const errs = {
    cfads: cfads.trim() !== "" && !(n(cfads) > 0) ? "Enter a positive amount (no commas)" : null,
    om: omRatio.trim() !== "" && !(n(omRatio) >= 0 && n(omRatio) < 1) ? "A share of CFADS between 0 and 1" : null,
    cov: covenant.trim() !== "" && !(n(covenant) > 0) ? "Enter a positive ratio" : null,
    ramp: ramp.trim() !== "" && !(n(ramp) > 0) ? "Enter a positive factor" : null,
  };
  const ready = n(cfads) > 0 && n(omRatio) >= 0 && n(covenant) > 0 && n(ramp) > 0 && Object.values(errs).every((e) => e === null);
  const project = () => run(() => pfApi.waterfall(reference, {
    facilityRef, baseAnnualCfads: n(cfads), omRatio: n(omRatio), minDscrCovenant: n(covenant), cfadsRampFactor: n(ramp),
  }, ctx.actor), { onDone: setProj });

  const s = proj?.summary;
  return (
    <Card title="Payment waterfall · forward DSCR"
      sub="O&M → senior debt → DSRA top-up → MMRA → distributions. A computed view; nothing is persisted."
      right={<DeterministicBadge label="PROJECTION · DETERMINISTIC · ADVISORY" />}>
      <div className="form-grid">
        <Field label={`Base annual CFADS (${currency ?? "—"})`} required error={errs.cfads}>
          <input inputMode="decimal" value={cfads} onChange={(e) => setCfads(e.target.value)} />
        </Field>
        <Field label="O&M ratio (share of CFADS)" required error={errs.om}>
          <input inputMode="decimal" value={omRatio} onChange={(e) => setOmRatio(e.target.value)} />
        </Field>
        <Field label="Minimum DSCR covenant" required error={errs.cov} hint="As the sanction states it.">
          <input inputMode="decimal" value={covenant} onChange={(e) => setCovenant(e.target.value)} />
        </Field>
        <Field label="CFADS ramp (1 = flat)" required error={errs.ramp}>
          <input inputMode="decimal" value={ramp} onChange={(e) => setRamp(e.target.value)} />
        </Field>
      </div>
      <Button busy={busy} disabled={!ready} onClick={project}>Project waterfall</Button>
      {proj && s && (
        <>
          <div className="mt-12">
            <StatGrid>
              <Stat label="Min DSCR" value={fmt.num(s.minDscr, 3)} tone={s.cushionToCovenantPct > 0 ? "ok" : "bad"}
                delta={`${s.cushionToCovenantPct > 0 ? "+" : ""}${fmt.pct(s.cushionToCovenantPct, 1)} vs covenant`} />
              <Stat label="Avg DSCR" value={fmt.num(s.avgDscr, 3)} />
              <Stat label="Rolling 12 min" value={fmt.num(s.rollingForward12MinDscr, 3)} />
              <Stat label="LLCR" value={fmt.num(s.llcr, 3)} />
              <Stat label="Breach periods" value={String(s.totalBreachPeriods)} tone={s.totalBreachPeriods === 0 ? "ok" : "bad"}
                delta={s.firstBreachPeriod > 0 ? `first at period ${s.firstBreachPeriod}` : undefined} />
            </StatGrid>
          </div>
          <div className="small muted mt-8">{humanize(proj.frequency)} · {proj.periods} periods · covenant {fmt.num(proj.minDscrCovenant, 2)}</div>
          <div className="mt-8">
            <DataTable<any> id="pf-waterfall" rows={proj.rows ?? []} rowKey={(r) => String(r.periodNo)} initialPageSize={12}
              rowClassName={(r) => (r.covenantBreach ? "is-selected" : undefined)}
              columns={[
                { key: "periodNo", header: "#", align: "right" },
                { key: "periodDate", header: "Due", nowrap: true, render: (r) => fmt.date(r.periodDate) },
                { key: "cfads", header: "CFADS", align: "right", nowrap: true, render: (r) => money(r.cfads, currency) },
                { key: "om", header: "O&M", align: "right", nowrap: true, render: (r) => money(r.om, currency) },
                { key: "debtService", header: "Debt service", align: "right", nowrap: true, render: (r) => money(r.debtService, currency) },
                { key: "dsraTopUp", header: "DSRA", align: "right", nowrap: true, render: (r) => money(r.dsraTopUp, currency) },
                { key: "mmraTopUp", header: "MMRA", align: "right", nowrap: true, render: (r) => money(r.mmraTopUp, currency) },
                { key: "distributions", header: "Distributions", align: "right", nowrap: true, render: (r) => money(r.distributions, currency) },
                { key: "dscr", header: "DSCR", align: "right", render: (r) => fmt.num(r.dscr, 3) },
                {
                  key: "flags", header: "Flags", sortable: false, value: (r) => `${r.covenantBreach ? "BREACH" : ""} ${r.cashBreach ? "CASH" : ""}`,
                  render: (r) => (
                    <div className="row gap-6">
                      {r.covenantBreach && <StatusChip status="BREACH" />}
                      {r.cashBreach && <StatusChip status="SHORTFALL" label="CASH SHORTFALL" />}
                    </div>
                  ),
                },
              ]} />
          </div>
        </>
      )}
    </Card>
  );
}

// ── 4. Repayments — the inbound leg ─────────────────────────────────────────────────────────
const SCHEDULE_METHODS = [
  { code: "EMI", label: "EMI (annuity)" }, { code: "EQUAL_PRINCIPAL", label: "Equal principal" }, { code: "BULLET", label: "Bullet" },
];

function RepaymentsCard({ reference, facility, history }: { reference: string; facility: any; history: AsyncResult<any[]> }) {
  const ctx = useApp();
  const { run, busy, refusal, refusalKind } = useAction();
  const facilityRef: string = facility.reference;
  const ccy: string = facility.currency;
  const [method, setMethod] = useState("EMI");
  const rpmts = useAsync(() => rpmtApi.history(reference, facilityRef), [reference, facilityRef, history.data]);
  const schedule = useAsync(() => rpmtApi.schedule(reference, facilityRef, method), [reference, facilityRef, method, history.data, rpmts.data]);
  const me = (who?: string | null) => sameActor(ctx.actor, who);

  const record = () => run((input) => {
    const amount = Number(input?.amount);
    const body: any = { facilityRef, amount };
    const p = String(input?.principal ?? "").trim();
    if (p !== "" && Number(p) !== amount) {
      body.principalComponent = Number(p);
      body.interestComponent = Math.round((amount - Number(p)) * 100) / 100;
    }
    return rpmtApi.record(reference, body, ctx.actor);
  }, {
    confirm: {
      title: "Record a repayment", confirmLabel: "Record repayment",
      body: "A different person confirms it; confirmation releases the principal on the limit ledger.",
      fields: [
        { name: "amount", label: `Repayment amount (${ccy})`, kind: "number", required: true, min: 0, validate: positive },
        {
          name: "principal", label: `Principal component (${ccy}, optional)`, kind: "number", min: 0,
          hint: "Blank = all principal; the remainder books as interest.",
          validate: (v, all) => (String(v ?? "").trim() !== "" && Number(v) > Number(all.amount) ? "Cannot exceed the repayment amount" : null),
        },
      ],
    },
    success: "Repayment recorded — a different person must confirm it", reload: rpmts.reload,
  });
  const confirmRp = (p: any) => run(() => rpmtApi.confirm(p.id, ctx.actor), {
    confirm: {
      title: `Confirm repayment #${p.id}`, confirmLabel: "Confirm repayment",
      body: `${money(p.amount, p.currency ?? ccy)} recorded by ${p.recordedBy ?? "—"}. Confirming releases the principal on the limit ledger.`,
    },
    success: "Repayment confirmed — principal released on the limit ledger", reload: rpmts.reload,
  });
  const rejectRp = (p: any) => run((input) => rpmtApi.reject(p.id, { reason: String(input?.reason ?? "").trim() }, ctx.actor), {
    confirm: {
      title: `Reject repayment entry #${p.id}`, tone: "danger", confirmLabel: "Reject",
      fields: [{ name: "reason", label: "Reason", kind: "textarea", required: true }],
    },
    success: "Repayment entry rejected", reload: rpmts.reload,
  });

  return (
    <Card title="Repayments — the inbound leg"
      sub="Record (maker) → confirm (a different person) books a limit RELEASE for the principal. Core-banking events arrive through the connector."
      right={<HumanBadge label="MAKER-CHECKER" />}>
      <div className="btnrow">
        <Button size="sm" busy={busy} onClick={record}>Record repayment…</Button>
      </div>
      {refusal && <div className="mt-8"><RefusalNotice message={refusal} kind={refusalKind ?? undefined} /></div>}

      <div className="mt-12">
        <Panel title="Repayment schedule" right={<DeterministicBadge label="SCHEDULE · DETERMINISTIC" />}>
          <div className="form-grid">
            <Field label="Schedule method">
              <Select value={method} onChange={setMethod} options={SCHEDULE_METHODS} />
            </Field>
          </div>
          <AsyncState q={schedule} what="the repayment schedule" notFoundIsEmpty isEmpty={(d) => !d || (d.rows ?? []).length === 0}
            empty={{ title: "No schedule yet", sub: "Release a drawdown to generate the repayment plan." }}>
            {(sd) => (
              <>
                <div className="small muted">
                  Outstanding <b>{money(sd.principal, ccy)}</b> · rate <b>{fmt.pct(sd.annualRate, 2)}</b> <span className="ref">({sd.rateSource})</span>
                  {" "}· {sd.periods} periods · total interest {money(sd.totalInterest, ccy)}
                </div>
                <div className="mt-8">
                  <Fold label="Show the schedule" count={(sd.rows ?? []).length}>
                    <DataTable<any> id="repayment-schedule" rows={sd.rows ?? []} rowKey={(r) => String(r.periodNo)} initialPageSize={12}
                      columns={[
                        { key: "periodNo", header: "#", align: "right" },
                        { key: "dueDate", header: "Due", nowrap: true, render: (r) => fmt.date(r.dueDate) },
                        { key: "payment", header: "Payment", align: "right", nowrap: true, render: (r) => money(r.payment, ccy) },
                        { key: "principal", header: "Principal", align: "right", nowrap: true, render: (r) => money(r.principal, ccy) },
                        { key: "interest", header: "Interest", align: "right", nowrap: true, render: (r) => money(r.interest, ccy) },
                        { key: "closingBalance", header: "Balance", align: "right", nowrap: true, render: (r) => money(r.closingBalance, ccy) },
                      ]} />
                  </Fold>
                </div>
              </>
            )}
          </AsyncState>
        </Panel>
      </div>

      <div className="mt-12">
        <Panel title="Repayments">
          <AsyncState q={rpmts} what="repayments" isEmpty={(d) => (d ?? []).length === 0}
            empty={{ title: "No repayments yet", sub: "Record a repayment, or let the core-banking connector feed one in." }}>
            {(rows) => (
              // Open while an entry awaits its confirmation (the checker's gate); otherwise the entries are the record.
              <Fold label="Show the repayment entries" count={rows.length} defaultOpen={rows.some((p) => p.status === "RECORDED")}>
                <DataTable<any> id="repayments" rows={rows} rowKey={(p) => String(p.id)} initialSort={{ key: "id", dir: "desc" }}
                  columns={[
                    { key: "id", header: "#", align: "right" },
                    { key: "amount", header: "Amount", align: "right", nowrap: true, render: (p) => money(p.amount, p.currency ?? ccy) },
                    { key: "principalComponent", header: "Principal", align: "right", nowrap: true, render: (p) => money(p.principalComponent, p.currency ?? ccy) },
                    {
                      key: "source", header: "Source",
                      render: (p) => (p.source === "CORE_BANKING" ? <SourceBadge source="CORE BANKING" /> : <span>{humanize(p.source)}</span>),
                    },
                    { key: "status", header: "Status", render: (p) => <Status status={p.status} /> },
                    { key: "recordedBy", header: "Recorded by", render: (p) => p.recordedBy ?? "—" },
                    { key: "confirmedBy", header: "Confirmed / rejected by", value: (p) => p.confirmedBy ?? p.rejectedBy ?? "", render: (p) => p.confirmedBy ?? p.rejectedBy ?? "—" },
                    {
                      key: "act", header: "Actions", sortable: false, filterable: false, csv: false, render: (p) => (p.status !== "RECORDED" ? null : (
                        <div className="btnrow">
                          <GateButton size="sm" busy={busy} allowed={!me(p.recordedBy)} reason="You recorded this — a different person confirms (SoD)" onClick={() => confirmRp(p)}>Confirm…</GateButton>
                          {!me(p.recordedBy) && <Button kind="danger" size="sm" busy={busy} onClick={() => rejectRp(p)}>Reject…</Button>}
                        </div>
                      )),
                    },
                  ]} />
              </Fold>
            )}
          </AsyncState>
        </Panel>
      </div>
    </Card>
  );
}
