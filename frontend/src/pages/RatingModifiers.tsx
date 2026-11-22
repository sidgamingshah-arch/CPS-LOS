/**
 * Rating modifiers — parent / government / guarantee support uplift and the credit-policy notch
 * up/down. This is the ONE screen in the platform where a human can move the grade of record other
 * than through an override, so the governance story is the screen:
 *
 *   DETERMINISTIC (the notch is computed from the RATING_MODIFIER_POLICY master + the deal's own
 *   captured data — no model anywhere on this path)
 *     → HUMAN-GATED (a PROPOSED modifier moves nothing; a DIFFERENT named human must confirm)
 *       → the MODEL GRADE stays UNCHANGED, always.
 *
 * The GovSplit frame therefore pairs the policy-computed grade of record with the model grade the
 * model itself produced, tagged UNCHANGED — the visual proof of the e2e's byte-identical assertion.
 */
import { useState, type ReactNode } from "react";
import { ratingModifiers, fmt, type RatingModifierRow, type RatingModifierWithdrawal } from "../api";
import { useApp } from "../app-context";
import { sameActor } from "../authz";
import {
  Button, Card, DataTable, DeterministicBadge, EmptyState, EntityPicker, ErrorState, Field, GateButton, GovSplit,
  GradeBadge, HumanBadge, LoadingState, NavLink, Notice, PageHeader, Panel, RefusalNotice, RequireDeal,
  Select, StatusChip, SubjectLink, ValueView, formatScalar, humanize, humanizeKey, useAction, useAsync, useDeal, useDeals,
  type Col,
} from "../ui";
import { Readout, type ReadoutItem } from "./readout";

// ui-contract: allow raw-vocab — the modifier kinds are the RatingModifierKind enum, not a CODE_VALUE domain
const KINDS = [
  { code: "PARENT_SUPPORT", label: "Parent / group support" },
  { code: "GOVERNMENT_SUPPORT", label: "Government / sovereign support" },
  { code: "GUARANTEE_SUPPORT", label: "Third-party guarantee support" },
  { code: "CREDIT_POLICY", label: "Credit-policy notch up/down" },
];

/** A canonical notch figure (POSITIVE = DOWNGRADE) through the one notch formatter. */
const notch = (n?: number | null) => fmt.notchMovement({ overrideNotchMovement: typeof n === "number" ? n : undefined });
/** The same, in words, so nobody mis-reads a sign. */
const movement = (n: number) =>
  n === 0 ? "no movement" : n < 0 ? `${Math.abs(n)}-notch UPGRADE` : `${n}-notch DOWNGRADE`;

/**
 * The BEFORE-THE-LOSS warning. A re-score or an override sets the grade of record absolutely, so it
 * withdraws every CONFIRMED modifier on the row. `withdrawalAtRisk` comes from the server (the same
 * summary the RATING_MODIFIER_SUPERSEDED audit event carries); nothing here is derived client-side,
 * and the warning never blocks anything — visibility, not a gate. It speaks for CONFIRMED rows only.
 */
function WithdrawalWarning({ w }: { w?: RatingModifierWithdrawal | null }) {
  if (!w || !w.count) return null;
  // A withdrawal is only a LOSS when there is uplift in it: a confirmed credit-policy DOWNGRADE that
  // a re-score removes makes the grade of record BETTER, so it is stated plainly, not as a loss.
  const losesUplift = w.upliftNotches < 0;
  return (
    <Notice kind={losesUplift ? "warn" : "info"} lane="human" laneLabel="MAKER-CHECKER"
      title={losesUplift ? "Confirmed uplift at risk" : "A confirmed modifier will be withdrawn"}>
      <div>
        <b>{w.count} CONFIRMED modifier{w.count === 1 ? "" : "s"}</b>{" "}
        ({notch(w.notches)}{losesUplift ? `, of which ${notch(w.upliftNotches)} uplift` : ""}
        {w.kinds.length ? ` · ${w.kinds.join(", ")}` : ""}) will be <b>WITHDRAWN</b> the moment this
        deal is <b>re-scored or overridden</b> — both set the grade of record absolutely, so the rows
        go SUPERSEDED and {losesUplift ? "the uplift" : "the adjustment"} stops applying to any figure.
      </div>
      <div className="small mt-4">
        Sign-off set aside: <b>{w.confirmedBy.length ? w.confirmedBy.join(", ") : "—"}</b>
        {w.parties.length ? <> · credit enhancement from <b>{w.parties.join(", ")}</b> stops counting
          (and becomes re-bankable by a new modifier)</> : null}
        . Nothing is deleted: the rows are retained SUPERSEDED with their reason, the movement stays
        on the append-only rating history, and the withdrawal is stamped to the human who caused it.
      </div>
    </Notice>
  );
}

/** The superseded row's own explanation, so a reader is not left guessing why it stopped mattering. */
const supersedeHint = (m: RatingModifierRow) =>
  m.status === "SUPERSEDED"
    ? m.supersededReason || "A later override set the grade of record absolutely."
    : null;

/* ------------------------------------------------------------------ modifier inputs (contract §8A)
   The inputs a modifier was computed from, read for a human: grades as grade badges, PD / coverage as
   %, money in the deal currency, notches in words, the policy record as one chip, the guarantors as a
   table, the credit-policy reason as a sentence. A key this list does not know is shown under its
   humanised key through ValueView — never JSON, and no field is dropped. */

const GRADE_KEYS = new Set(["gradeOfRecord", "modelGrade", "gradeAfter", "anchorGrade", "minParentGrade", "finalGrade"]);
const RATIO_KEYS = new Set(["pdBefore", "pd", "coverageRatio"]);
const MONEY_KEYS = new Set(["weightedCover", "exposureBase", "obligationAmount", "ead"]);
const SIGNED_NOTCH_KEYS = new Set(["requestedNotches", "grantedNotches"]);
const NOTCH_COUNT_KEYS = new Set([
  "supportNotches", "coverageNotches", "publicSectorNotches", "policyNotches", "maxUpliftNotches", "maxDowngradeNotches",
  "maxTotalUpliftNotches", "maxTotalNotchesFromModelGrade", "kindAlreadyApplied", "upliftAlreadyApplied",
  "currentDistanceFromModelGrade",
]);
const CODE_KEYS = new Set(["segment", "method", "rounding", "structureType", "direction", "liabilityType", "role", "sector"]);
const CHIP_LIST_KEYS = new Set(["creditedParties", "catalogue", "sovereignPatterns"]);

const INPUT_LABEL: Record<string, string> = {
  kind: "Kind", gradeOfRecord: "Grade of record (before)", gradeAfter: "Grade after", modelGrade: "Model grade",
  pdBefore: "PD before", segment: "Segment", jurisdiction: "Jurisdiction", policy: "Policy record", basis: "Basis",
  creditedParties: "Credited parties", guaranteeSupport: "Guarantee support", governmentSupport: "Government support",
  parent: "Parent rating of record", parentSupport: "Parent support", creditPolicy: "Credit policy", caps: "Caps applied",
  matchedThreshold: "Matched threshold", thresholds: "Coverage thresholds", weightedCover: "Weighted cover",
  coverageRatio: "Coverage of exposure", exposureBase: "Exposure base", liabilityWeights: "Liability weights",
  guarantors: "Guarantors", sovereignGuarantors: "Sovereign guarantors", sovereignPatterns: "Sovereign name patterns",
  matchedSovereignPatterns: "Matched sovereign patterns", coverageMeasurable: "Coverage measurable",
  coverageNotches: "Coverage notches", publicSector: "Public sector", publicSectorNotches: "Public-sector notches",
  sector: "Sector", pd: "Parent PD", ratingConfirmed: "Parent rating confirmed", ead: "Parent EAD",
  finalGrade: "Parent grade of record", applicationReference: "Parent deal", supportNotches: "Support notches",
  anchorGrade: "Anchor grade", method: "Method", rounding: "Rounding", structureType: "Structure type",
  groupReference: "Group", minParentGrade: "Minimum parent grade", direction: "Direction", label: "Reason",
  reasonCode: "Reason code", policyNotches: "Policy notches", catalogue: "Reason catalogue",
  maxUpliftNotches: "Per-kind uplift cap", maxDowngradeNotches: "Per-kind downgrade cap",
  kindAlreadyApplied: "Already applied (this kind)", maxTotalUpliftNotches: "Cumulative uplift cap",
  upliftAlreadyApplied: "Uplift already applied", maxTotalNotchesFromModelGrade: "Max distance from the model grade",
  currentDistanceFromModelGrade: "Current distance from the model grade",
  allowCrossInvestmentGrade: "Uplift may cross investment grade", requestedNotches: "Computed (requested)",
  grantedNotches: "Granted", capReasons: "Cap reasons",
};
const inputLabel = (k: string) => INPUT_LABEL[k] ?? humanizeKey(k);
const notchCount = (n: unknown) => {
  const v = Number(n);
  return Number.isFinite(v) ? `${v} notch${Math.abs(v) === 1 ? "" : "es"}` : formatScalar(n);
};

/** The policy record that bounded the modifier: "RATING_MODIFIER_POLICY · IN-RBI · v1 (default)". */
function PolicyChip({ policy }: { policy: Record<string, any> }) {
  const known = new Set(["masterType", "jurisdiction", "version", "recordKey"]);
  const rest = Object.fromEntries(Object.entries(policy).filter(([k, v]) => !known.has(k) && v != null && v !== ""));
  const text = [
    policy.masterType || "RATING_MODIFIER_POLICY",
    policy.jurisdiction || "default line",
    policy.version != null ? `v${policy.version}` : "",
  ].filter(Boolean).join(" · ") + (policy.recordKey ? ` (${policy.recordKey})` : "");
  // The PackChip pattern: a short label is the chip and the record id is plain mono text beside it, so a long
  // id wraps on a phone instead of being cut by the chip's nowrap ellipsis.
  return (
    <span className="row gap-6" title={text}>
      <span className="badge neutral">Policy record</span>
      <span className="ref ref-wrap">{text}</span>
      {Object.keys(rest).length > 0 && <ValueView value={rest} compact />}
    </span>
  );
}

/** A list of guarantor / party objects as a small table (columns from the data, humanised). */
function PartyTable({ id, rows, ccy }: { id: string; rows: any[]; ccy?: string }) {
  const order = ["name", "externalRef", "role", "liabilityType", "sharePct", "obligationAmount", "partyKey"];
  const rank = (k: string) => (order.indexOf(k) < 0 ? 99 : order.indexOf(k));
  const keys: string[] = [];
  for (const r of rows) for (const k of Object.keys(r ?? {})) if (!keys.includes(k)) keys.push(k);
  keys.sort((a, b) => rank(a) - rank(b));
  const header: Record<string, string> = {
    name: "Name", externalRef: "Reference", role: "Role", liabilityType: "Liability", sharePct: "Share",
    obligationAmount: "Obligation", partyKey: "Party key",
  };
  const data = rows.map((r, i) => ({ ...(r ?? {}), __i: i }));
  const cols: Col<any>[] = keys.map((k) => ({
    key: k, header: header[k] ?? humanizeKey(k), title: k,
    align: k === "sharePct" || k === "obligationAmount" ? "right" : undefined,
    // sharePct is a percentage (0-100) already; 0 means "no share stated" (the obligation amount counts)
    render: (r: any) => (k === "sharePct"
      ? <span className="num">{Number(r.sharePct) > 0 ? `${formatScalar(Number(r.sharePct))}%` : "—"}</span>
      : modValue(k, r[k], ccy)),
  }));
  return <DataTable minimal id={id} columns={cols} rows={data} rowKey={(r) => String(r.partyKey ?? r.externalRef ?? r.__i)} />;
}

/** One input value, formatted by what its key names. */
function modValue(k: string, v: any, ccy?: string): ReactNode {
  if (v === null || v === undefined || v === "") return <span className="muted">—</span>;
  if (k === "kind") return <span>{KINDS.find((x) => x.code === v)?.label ?? humanize(String(v))} <small className="muted mono">{String(v)}</small></span>;
  if (k === "policy" && typeof v === "object" && !Array.isArray(v)) return <PolicyChip policy={v} />;
  if (GRADE_KEYS.has(k) && typeof v === "string") return <GradeBadge grade={v} />;
  if (RATIO_KEYS.has(k) && typeof v === "number") return <span className="num">{fmt.pct(v, 2)}</span>;
  if (MONEY_KEYS.has(k) && typeof v === "number") return <span className="num" title={fmt.moneyFull(v, ccy ?? "").trim()}>{fmt.money(v, ccy)}</span>;
  if (SIGNED_NOTCH_KEYS.has(k) && typeof v === "number") return <span className="num">{notch(v)} <span className="muted">({movement(v)})</span></span>;
  if (NOTCH_COUNT_KEYS.has(k) && typeof v === "number") return <span className="num">{notchCount(v)}</span>;
  if (CODE_KEYS.has(k) && typeof v === "string") return <span title={v}>{/^[A-Z][A-Z_]*$/.test(v) ? humanize(v) : v}</span>;
  if (k === "applicationReference" && typeof v === "string") return <SubjectLink type="Application" id={v} deal={v} />;
  if (k === "liabilityWeights" && typeof v === "object" && !Array.isArray(v)) {
    return (
      <span className="chip-row">
        {Object.entries(v).map(([lt, w]) => (
          <span key={lt} className="badge neutral" title={lt}>{humanize(lt)} · {typeof w === "number" ? fmt.pct(w, 0) : formatScalar(w)}</span>
        ))}
      </span>
    );
  }
  if (k === "matchedSovereignPatterns" && typeof v === "object" && !Array.isArray(v)) {
    return (
      <span className="chip-row">
        {Object.entries(v).map(([party, pat]) => (
          <span key={party} className="badge neutral"><span className="mono">{party}</span> → {formatScalar(pat)}</span>
        ))}
      </span>
    );
  }
  if ((k === "guarantors" || k === "sovereignGuarantors") && Array.isArray(v)) {
    return v.length ? <PartyTable id={`rating-modifier-${k}`} rows={v} ccy={ccy} /> : <span className="muted">none</span>;
  }
  if (Array.isArray(v) && v.every((x) => typeof x !== "object")) {
    if (v.length === 0) return <span className="muted">none</span>;
    if (CHIP_LIST_KEYS.has(k)) return <ValueView value={v} k={k} />;
    // one line per item (a list, never run together); no bullets in the right-aligned value column
    return <div className="small">{v.map((x, i) => <div key={i}>{formatScalar(x)}</div>)}</div>;
  }
  return <ValueView value={v} k={k} />;
}

/** The credit-policy reason as one sentence: "Downgrade 2 notches — Group contagion … (GROUP_CONTAGION)." */
function creditPolicySentence(cp: Record<string, any>): string {
  const dir = cp.direction ? humanize(String(cp.direction)) : "Adjust";
  const n = cp.policyNotches != null ? ` ${notchCount(cp.policyNotches)}` : "";
  const why = cp.label ? ` — ${cp.label}` : "";
  const code = cp.reasonCode ? ` (${cp.reasonCode})` : "";
  return `${dir}${n}${why}${code}.`;
}

const isObj = (v: unknown): v is Record<string, any> => v != null && typeof v === "object" && !Array.isArray(v);

function ModifierInputs({ inputs, ccy }: { inputs?: Record<string, any> | null; ccy?: string }) {
  const entries = Object.entries(inputs ?? {}).filter(([, v]) => v !== undefined);
  if (entries.length === 0) return <span className="muted">No inputs were recorded on this row.</span>;
  // the policy record is one chip in the summary; every other nested object is its own labelled section
  const isSection = (k: string, v: unknown) => k !== "policy" && isObj(v);
  const head = entries.filter(([k, v]) => !isSection(k, v));
  const sections = entries.filter(([k, v]) => isSection(k, v)) as Array<[string, Record<string, any>]>;
  // A list of strings or the basis sentence drops under its label, full width (Readout block); a list
  // of parties is a table, which leaves the grid so it scrolls instead of wrapping letter by letter.
  const isBlock = (k: string, v: unknown): boolean | "table" =>
    Array.isArray(v) && v.length > 0 && v.some((x) => x != null && typeof x === "object") ? "table"
      : k === "basis" || (Array.isArray(v) && v.length > 0 && !CHIP_LIST_KEYS.has(k));
  const items = (pairs: Array<[string, any]>): ReadoutItem[] =>
    pairs.filter(([, v]) => v !== undefined)
      .map(([k, v]): ReadoutItem => [<span title={k}>{inputLabel(k)}</span>, modValue(k, v, ccy), isBlock(k, v)]);
  return (
    <>
      <Readout keyPrefix="mod-in" items={items(head)} />
      {sections.map(([k, v]) => (
        <div key={k} className="mt-12">
          <h5 title={k}>{inputLabel(k)}</h5>
          {k === "creditPolicy" && <div className="small">{creditPolicySentence(v)}</div>}
          <Readout keyPrefix={`mod-${k}`} items={items(Object.entries(v))} />
        </div>
      ))}
    </>
  );
}

export default function RatingModifiers() {
  return (
    <div className="grid">
      <PageHeader context="deal" lanes={["human", "det"]} />
      <RequireDeal title="Pick a rated deal"
        sub="A modifier attaches to the deal's rating of record. Choose a deal in the Deal picker above.">
        {(r) => <ModifierBoard key={r} reference={r} />}
      </RequireDeal>
    </div>
  );
}

function ModifierBoard({ reference: ref }: { reference: string }) {
  const { actor } = useApp();
  const { deal } = useDeal();
  const { deals, loading: dealsLoading } = useDeals();
  const boardQ = useAsync(() => ratingModifiers.board(ref), [ref]);
  const [kind, setKind] = useState("GUARANTEE_SUPPORT");
  const [reasonCode, setReasonCode] = useState("");
  const [parentRef, setParentRef] = useState("");
  const [note, setNote] = useState("");
  const [open, setOpen] = useState<number | null>(null);
  const proposeA = useAction();
  const decideA = useAction();

  if (boardQ.loading && !boardQ.data) return <Card><LoadingState label="Loading the modifier board" /></Card>;
  if (boardQ.error) {
    if (boardQ.errorStatus === 404) {
      return (
        <Card>
          <EmptyState glyph="◎" title="Rate the deal first" sub={boardQ.error}
            action={<NavLink to="risklab" kind="button">Open Risk Lab →</NavLink>} />
        </Card>
      );
    }
    return <Card><ErrorState what="the modifier board" error={boardQ.error} status={boardQ.errorStatus} onRetry={boardQ.reload} /></Card>;
  }
  const board = boardQ.data;
  const rating = board?.rating ?? null;
  if (!board || !rating) {
    return (
      <Card>
        <EmptyState glyph="◎" title="Rate the deal first" sub="This deal has no rating of record for a modifier to attach to."
          action={<NavLink to="risklab" kind="button">Open Risk Lab →</NavLink>} />
      </Card>
    );
  }

  const policy = board.policy ?? null;
  const payload: Record<string, any> = policy?.payload ?? {};
  const upliftCaps: Record<string, any> = payload.maxUpliftNotches ?? {};
  const downCaps: Record<string, any> = payload.maxDowngradeNotches ?? {};
  const reasons: any[] = payload.creditPolicy?.reasons ?? [];
  const ccy: string | undefined = deal?.currency ?? undefined;
  const openRow = board.modifiers.find((m) => m.id === open) ?? null;

  const propose = () => proposeA.run(() => ratingModifiers.propose(ref, {
    kind,
    reasonCode: kind === "CREDIT_POLICY" ? reasonCode : undefined,
    parentApplicationReference: kind === "PARENT_SUPPORT" ? parentRef : undefined,
    note: note || undefined,
  }, actor), {
    success: (m) => `${m.kind} proposed — ${movement(m.notchAdjustment)} (nothing has moved yet)`,
    reload: boardQ.reload,
    onDone: () => setNote(""),
  });

  const confirmRow = (m: RatingModifierRow) => decideA.run((input) => ratingModifiers.confirm(m.id, String(input?.note ?? "") || undefined, actor), {
    confirm: {
      title: `Confirm the ${m.kind} modifier`,
      body: <>Confirming moves the grade of record from <b>{m.gradeBefore}</b> to <b>{m.gradeAfter}</b> ({movement(m.notchAdjustment)}).
        The model grade does not move. You must hold the notch authority an override of this size needs.</>,
      confirmLabel: "Confirm modifier",
      fields: [{ name: "note", label: "Note (optional)", kind: "textarea" }],
    },
    success: (done) => `Confirmed — grade of record is now ${done.gradeAfter} (model grade unchanged)`,
    reload: boardQ.reload,
  });

  const rejectRow = (m: RatingModifierRow) => decideA.run((input) => ratingModifiers.reject(m.id, String(input?.reason ?? ""), actor), {
    confirm: {
      title: `Reject the ${m.kind} modifier`,
      body: "Rejecting moves nothing; the grade of record stays as it is.",
      confirmLabel: "Reject modifier",
      tone: "danger",
      fields: [{ name: "reason", label: "Reason", kind: "textarea", required: true }],
    },
    success: "Rejected — the grade of record is unchanged",
    reload: boardQ.reload,
  });

  const policyRows = KINDS.map((k) => ({
    ...k,
    uplift: upliftCaps[k.code] ?? 0,
    down: downCaps[k.code] ?? 0,
    notes: k.code === "PARENT_SUPPORT"
      ? `method ${payload.parentSupport?.method ?? "—"} · min parent grade ${payload.parentSupport?.minParentGrade ?? "—"}`
      : k.code === "GUARANTEE_SUPPORT"
        ? (payload.guaranteeSupport?.coverageThresholds ?? [])
          .map((t: any) => `≥${Math.round((t.minCoverage ?? 0) * 100)}% → ${t.notches}`).join(" · ")
        : k.code === "GOVERNMENT_SUPPORT"
          ? `public-sector ${payload.governmentSupport?.publicSectorNotches ?? 0} notch · ${(payload.governmentSupport?.coverageThresholds ?? []).map((t: any) => `≥${Math.round((t.minCoverage ?? 0) * 100)}% → ${t.notches}`).join(" · ")}`
          : reasons.map((r: any) => `${r.code} ${r.direction === "UPGRADE" ? "↑" : "↓"}${r.notches}`).join(" · "),
  }));
  const policyCols: Col<typeof policyRows[number]>[] = [
    { key: "label", header: "Kind", render: (k) => <span>{k.label} <small className="muted mono">{k.code}</small></span> },
    { key: "uplift", header: "Max uplift", align: "right" },
    { key: "down", header: "Max downgrade", align: "right" },
    { key: "notes", header: "Notes", render: (k) => <small className="muted">{k.notes || "—"}</small> },
  ];

  const modifierCols: Col<RatingModifierRow>[] = [
    {
      key: "kind", header: "Kind",
      render: (m) => <span>{m.kind}{m.reasonCode && m.reasonCode !== m.kind ? <small className="muted mono"> {m.reasonCode}</small> : null}</span>,
    },
    { key: "status", header: "Status", render: (m) => <StatusChip status={m.status} /> },
    { key: "movement", header: "Movement", value: (m) => m.notchAdjustment, render: (m) => movement(m.notchAdjustment) },
    { key: "requestedNotches", header: "Computed", align: "right", nowrap: true, render: (m) => notch(m.requestedNotches) },
    {
      key: "notchAdjustment", header: "Granted", align: "right", nowrap: true,
      render: (m) => <span className="row gap-6">{notch(m.notchAdjustment)}{m.capApplied ? <StatusChip status="WARNING" label="CAPPED" /> : null}</span>,
    },
    {
      key: "grade", header: "Grade", sortable: false, value: (m) => m.gradeAfter,
      render: (m) => (
        <span className="row gap-6">
          <GradeBadge grade={m.gradeBefore} /> → <GradeBadge grade={m.gradeAfter} />
          {/* A SUPERSEDED row DID move the grade once — a later override then set the grade of
              record absolutely, so it is "no longer applied", never "not applied". */}
          {m.status === "PROPOSED" || m.status === "REJECTED" ? <StatusChip status="NOT_APPLICABLE" label="NOT APPLIED" /> : null}
          {m.status === "SUPERSEDED" ? <StatusChip status="SUPERSEDED" label="NO LONGER APPLIED" /> : null}
        </span>
      ),
    },
    { key: "pd", header: "PD", nowrap: true, value: (m) => m.pdAfter ?? m.pdBefore, render: (m) => <small className="muted">{fmt.pct(m.pdBefore, 2)}{m.pdAfter != null ? ` → ${fmt.pct(m.pdAfter, 2)}` : ""}</small> },
    { key: "policy", header: "Policy", value: (m) => m.policyRecordKey, render: (m) => <small className="muted mono">{m.policyRecordKey} v{m.policyVersion}</small> },
    {
      key: "humans", header: "Humans", value: (m) => m.proposedBy,
      render: (m) => (
        <small className="muted">
          proposed {m.proposedBy}
          {m.confirmedBy ? <> · confirmed <b>{m.confirmedBy}</b></> : null}
          {m.rejectedBy ? <> · rejected {m.rejectedBy}</> : null}
        </small>
      ),
    },
    {
      key: "actions", header: "", sortable: false, filterable: false, csv: false,
      render: (m) => {
        const sod = sameActor(actor, m.proposedBy)
          ? `You (${actor}) proposed this — a different person must decide it (SoD · PROPOSER ≠ CONFIRMER)` : null;
        return (
          <span className="row gap-6">
            <Button kind="ghost" size="sm" onClick={() => setOpen(open === m.id ? null : m.id)}>
              {open === m.id ? "Hide inputs" : "Inputs"}
            </Button>
            {m.status === "PROPOSED" && (
              <>
                <GateButton size="sm" busy={decideA.busy} allowed={!sod} reason={sod} onClick={() => confirmRow(m)}>Confirm</GateButton>
                <GateButton kind="subtle" size="sm" busy={decideA.busy} allowed={!sod} reason={sod ? "SoD · PROPOSER ≠ CONFIRMER" : null} onClick={() => rejectRow(m)}>Reject</GateButton>
              </>
            )}
          </span>
        );
      },
    },
  ];

  const parentItems = deals
    .filter((d: any) => d.reference !== ref)
    .map((d: any) => ({ id: d.reference, label: d.reference, sublabel: d.counterpartyName ?? undefined, meta: d.status ?? undefined }));

  return (
    <>
      <Card title="Grade of record" sub="Read verbatim from the rating — never recomputed here."
        right={<span className="row gap-6">
          <StatusChip status={rating.confirmed ? "CONFIRMED" : "PENDING_CONFIRMATION"} />
          <DeterministicBadge label="OF RECORD" />
        </span>}>
        {/* The signature split, used for its DETERMINISTIC → UNCHANGED reading: the grade of record
            the policy-bounded modifiers produced on the left, the model's own grade on the right. */}
        <GovSplit
          advisoryLane="det"
          advisoryLabel="Modifier movement (policy-computed) → grade of record"
          advisory={
            <div className="stack gap-6">
              <div><GradeBadge grade={rating.finalGrade} /></div>
              <div className="small muted">
                PD {fmt.pct(rating.pd, 2)} · LGD {fmt.pct(rating.lgd, 2)} · EAD {fmt.money(rating.ead, ccy)}
              </div>
              <div className="small muted">
                modifier notches applied: <b>{notch(rating.modifierNotches ?? 0)}</b> ({movement(rating.modifierNotches ?? 0)})
                {rating.overridden ? ` · override ${fmt.notchMovement(rating)} from the model grade` : ""}
              </div>
            </div>
          }
          authLabel="Model grade (never touched by a modifier)"
          auth={
            <div className="stack gap-6">
              <div><GradeBadge grade={rating.modelGrade} /></div>
              <div className="small muted">score {fmt.num(rating.modelScore, 1)} · rating #{rating.ratingId}</div>
            </div>
          }
          authBadgeLabel="MODEL"
        />
        <WithdrawalWarning w={board.withdrawalAtRisk} />
      </Card>

      <Card title="Policy in force"
        sub={policy
          ? `${policy.masterType} · ${policy.recordKey}${policy.jurisdiction ? ` @ ${policy.jurisdiction}` : " (default line)"} · v${policy.version}`
          : "No RATING_MODIFIER_POLICY record resolved — a modifier cannot be computed."}
        right={policy ? <DeterministicBadge label="POLICY IN FORCE" /> : <StatusChip status="NOT_CONFIGURED" label="POLICY ABSENT" />}>
        {policy ? (
          <>
            <DataTable minimal id="rating-modifier-policy" columns={policyCols} rows={policyRows} rowKey={(k) => k.code} />
            <div className="small muted mt-8">
              Cumulative uplift cap {payload.maxTotalUpliftNotches ?? "—"} ·
              {" "}max distance from the model grade {payload.maxTotalNotchesFromModelGrade ?? "—"} ·
              {" "}uplift may cross investment grade: <b>{payload.allowCrossInvestmentGrade ? "yes" : "no"}</b>
            </div>
          </>
        ) : (
          <EmptyState glyph="⚠" title="No policy resolved"
            sub="Author a RATING_MODIFIER_POLICY master record for this jurisdiction / segment."
            action={<NavLink to="masters" opts={{ focus: "type:RATING_MODIFIER_POLICY" }} kind="button">Open Master Data →</NavLink>} />
        )}
      </Card>

      <Card title="Propose a modifier"
        sub="The engine computes the notch; you choose only the kind, the parent, or the catalogued reason.">
        <div className="form-grid">
          <Field label="Kind">
            <Select value={kind} onChange={setKind} options={KINDS} autoSingle={false} />
          </Field>
          {kind === "PARENT_SUPPORT" && (
            <Field label="Parent deal" hint="The uplift anchors on the parent's rating of record.">
              <EntityPicker ariaLabel="Parent deal" items={parentItems} value={parentRef || null} onChange={setParentRef}
                loading={dealsLoading && deals.length === 0} placeholder="Select the parent deal" />
            </Field>
          )}
          {kind === "CREDIT_POLICY" && (
            <Field label="Policy reason" hint="Direction and magnitude come from the policy, not from you.">
              <Select value={reasonCode} onChange={setReasonCode} placeholder="— select a reason —"
                options={reasons.map((r: any) => ({
                  code: r.code,
                  label: `${r.label ?? r.code} (${r.direction === "UPGRADE" ? "↑" : "↓"}${r.notches})`,
                }))} />
            </Field>
          )}
          <Field label="Note (optional)">
            <input value={note} onChange={(e) => setNote(e.target.value)} placeholder="Rationale for the file" />
          </Field>
        </div>
        <div className="row mt-8">
          <GateButton busy={proposeA.busy} allowed={!!policy} reason={policy ? null : "No RATING_MODIFIER_POLICY resolved"} onClick={propose}>
            Compute &amp; propose
          </GateButton>
          <span className="small muted">
            Proposing persists a PROPOSED row and moves nothing — the grade of record stays
            {" "}<b>{rating.finalGrade}</b> until a different human confirms.
          </span>
        </div>
        {proposeA.refusal && <RefusalNotice message={proposeA.refusal} />}
      </Card>

      <Card title="Modifiers" sub="Newest first. Only a CONFIRMED row has moved the grade of record; a different named human confirms."
        right={<span className="row gap-6">
          <HumanBadge label="SoD · PROPOSER ≠ CONFIRMER" />
          <span className="badge neutral nowrap">{board.modifiers.length} row(s)</span>
        </span>}>
        {decideA.refusal && <RefusalNotice message={decideA.refusal} rule="PROPOSER ≠ CONFIRMER" />}
        {board.modifiers.length === 0 ? (
          <EmptyState glyph="◌" title="No modifiers on this deal"
            sub="Propose one above; nothing moves until it is confirmed." />
        ) : (
          <DataTable id="rating-modifier-rows" columns={modifierCols} rows={board.modifiers} rowKey={(m) => String(m.id)}
            rowClassName={(m) => (m.id === open ? "is-selected" : undefined)} />
        )}
        {openRow && (
          <div className="mt-12">
            <Panel title={`Inputs · ${openRow.kind} #${openRow.id}`} right={<DeterministicBadge label="INPUTS · DETERMINISTIC" />}>
              <div className="small muted">
                The inputs the notch was computed from, and the policy record that bounded it — model grade at
                propose <b>{openRow.modelGradeAtPropose}</b>.
              </div>
              {supersedeHint(openRow) && (
                <div className="small muted mt-4">
                  <b>Superseded:</b> {supersedeHint(openRow)} The movement it made is still on the rating
                  history; it no longer affects any figure.
                </div>
              )}
              <div className="mt-8">
                <ModifierInputs inputs={openRow.inputs} ccy={ccy} />
              </div>
            </Panel>
          </div>
        )}
      </Card>
    </>
  );
}
