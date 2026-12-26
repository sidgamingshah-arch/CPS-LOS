import React, {
  forwardRef, useCallback, useContext, useEffect, useId, useLayoutEffect, useMemo, useRef, useState, useSyncExternalStore,
} from "react";
import { useQuery } from "@tanstack/react-query";
import * as RDialog from "@radix-ui/react-dialog";
import {
  getCoreRowModel, getFilteredRowModel, getPaginationRowModel, getSortedRowModel, useReactTable,
  type ColumnDef, type FilterFn, type SortingFn,
} from "@tanstack/react-table";
import { useCodes } from "./code-values";
import { term, termNode, useNomenclature } from "./nomenclature";
import { activeLanguage, controlDir, isRtl } from "./i18n";
import {
  AppContext, useApp, canOpen, cannotOpenReason, buildHash, routeFor, type NavOpts,
} from "./app-context";
import { screenMeta, isSyndicatedDeal, stageEntry, SANCTIONED_LABEL, SYNDICATED_LABEL, type StageKey } from "./screens";
import { counterparty as counterpartyApi, fmt, origination, printing, syndication } from "./api";
import { CSV_BOM, dayStamp, printHtml, XLSX_MIME, xlsxBytes, type ExportCell } from "./table-export";
import { isUnmasked, maskValue, piiRuleFor, usePiiPolicy } from "./pii";
import {
  INCREMENTAL_NOT_STATED, caseRating, existingExposure, invalidateCaseHeader, proposedExposure, useCaseHeader, validityText,
  type CaseFigure,
} from "./case-header";
import { useCaseFrame, useCaseTabs } from "./case-frame-context";
import { workbenchOf } from "./workbenches";
import { usePane } from "./pane-context";

/** The governance lanes (contract §3.1). One type for every lane prop (critic correction 17). */
export type Lane = "ai" | "human" | "det" | "source";
/** A lane prop also accepts the deprecated alias "deterministic" (flagged by the lint). */
export type LaneProp = Lane | "deterministic";
const normLane = (l?: LaneProp | null): Lane | undefined => (l === "deterministic" ? "det" : l ?? undefined);

export function Card({ title, sub, right, children, id }: {
  title?: string; sub?: string; right?: React.ReactNode; children: React.ReactNode;
  /** Optional DOM id — lets dashboard KPI tiles scroll to a specific card. */
  id?: string;
}) {
  return (
    <div className="card" id={id}>
      {(title || right) && (
        <div className="flexbetween">
          <div>{title && <h3>{title}</h3>}{sub && <div className="sub">{sub}</div>}</div>
          {right}
        </div>
      )}
      {children}
    </div>
  );
}

/** The forward arrow of a "→" link, mirrored under right to left through the one direction-glyph class (never a figure,
 *  logo, chart or status icon), hidden from assistive technology there. In an ltr language it is the bare "→" text the
 *  link always carried: no element is added. */
export function Fwd() {
  useNomenclature();
  return isRtl() ? <span className="dir-glyph" aria-hidden="true">→</span> : <>→</>;
}

/** `cls` plus the one direction-glyph class, ONLY while the UI language is right to left (the ltr markup is unchanged). */
export function dirGlyph(cls: string): string {
  return isRtl() ? `${cls} dir-glyph` : cls;
}

/**
 * Theme O: a figure isolated left to right inside `<bdi dir="ltr">` — ONLY while the UI language is right to left, so
 * an amount or a ratio reads the same string in both languages. In an ltr language the node is returned unchanged
 * (no `<bdi>` is rendered).
 */
export function ltrFigure(node: React.ReactNode): React.ReactNode {
  if (!isRtl() || node == null || node === false || node === "") return node;
  return <bdi dir="ltr">{node}</bdi>;
}

/** `ltrFigure` only for a FIGURE: a number, or a string with a digit and no right-to-left letter (an amount, a date, a
 *  reference). Text and elements (a status chip, "Not stated", an Arabic sentence) keep the page's direction. */
function ltrIfFigure(node: React.ReactNode): React.ReactNode {
  if (typeof node === "number") return ltrFigure(node);
  if (typeof node === "string" && /\d/.test(node) && !/[\u0590-\u08FF\uFB1D-\uFDFF\uFE70-\uFEFF]/.test(node)) return ltrFigure(node);
  return node;
}

/** Theme O: a DataTable cell's `dir` under rtl — a figure column (align right = the end side) ltr, text auto. */
function cellDir(align: string | undefined): { dir?: "ltr" | "auto" } {
  if (!isRtl()) return {};
  return align === "right" ? { dir: "ltr" } : { dir: "auto" };
}

/**
 * A stat tile. `tone` "ok" | "warn" | "bad" colours the VALUE and the tile's left rule (contract
 * §8.2 — before this, a breach rendered as healthy because tone only tinted the delta); any other
 * string keeps the legacy behaviour of colouring the delta text. Stat tiles hold numbers, grades or
 * ≤ 10-char codes; text facts belong in KeyValue. Group tiles in StatGrid.
 */
export function Stat({ label, value, delta, tone, onClick, title }: {
  label: string; value: React.ReactNode; delta?: string; tone?: "ok" | "warn" | "bad" | string;
  /** When set, the whole tile becomes a keyboard-accessible drill-down control. */
  onClick?: () => void; title?: string;
}) {
  useNomenclature();
  const clickable = !!onClick;
  const tokenTone = tone === "ok" || tone === "warn" || tone === "bad" ? tone : null;
  if (tokenTone) {
    return (
      <div
        className={`card stat tone-${tokenTone}${clickable ? " stat-click" : ""}`}
        title={title}
        role={clickable ? "button" : undefined}
        tabIndex={clickable ? 0 : undefined}
        onClick={onClick}
        onKeyDown={clickable ? (e) => {
          if (e.key === "Enter" || e.key === " ") { e.preventDefault(); onClick(); }
        } : undefined}
      >
        {/* ui-contract: allow undefined-class — the Stat tile's own label */}
        <div className="label">{term(label)}</div>
        <div className="value">{ltrIfFigure(value)}</div>
        {delta && <div className="delta">{delta}</div>}
      </div>
    );
  }
  return (
    <div
      className={`card stat${clickable ? " stat-click" : ""}`}
      title={title}
      role={clickable ? "button" : undefined}
      tabIndex={clickable ? 0 : undefined}
      onClick={onClick}
      onKeyDown={clickable ? (e) => {
        if (e.key === "Enter" || e.key === " ") { e.preventDefault(); onClick(); }
      } : undefined}
    >
      {/* ui-contract: allow undefined-class — the Stat tile's own label */}
      <div className="label">{term(label)}</div>
      <div className="value">{ltrIfFigure(value)}</div>
      {delta && <div className="delta" style={{ color: tone }}>{delta}</div>}
    </div>
  );
}

/** `chip` is an optional machine-readable marker (data-chip), e.g. "rule-derived" on the Next-action panel. */
export function Badge({ kind = "", children, chip, title }: { kind?: string; children: React.ReactNode; chip?: string; title?: string }) {
  return <span className={`badge ${kind}`} data-chip={chip} title={title}>{children}</span>;
}

const GRADE_TONE: Record<string, string> = {
  AAA: "ok", AA: "ok", A: "ok", BBB: "ok", BB: "warn", B: "warn", CCC: "bad", CC: "bad", C: "bad", D: "bad",
};
export function GradeBadge({ grade }: { grade?: string }) {
  if (!grade) return <span className="muted">—</span>;
  return <span className={`badge grade ${GRADE_TONE[grade] || ""}`}>{grade}</span>;
}

/* ---- the ONE status vocabulary (contract §5 + critic correction 14) ---- */
export type Tone = "ok" | "warn" | "bad" | "info" | "neutral";
const TONE_TABLE: Record<Exclude<Tone, "neutral"> | "neutral", string[]> = {
  ok: ["APPROVED", "CONFIRMED", "VERIFIED", "DECIDED", "AUTHORIZED", "ACCEPTED", "ADOPTED", "APPLIED", "COMPLIED",
    "CLEARED", "RELEASED", "SIGNED", "RECEIVED", "COMPLETED", "DONE", "PASS", "PASSED", "AGREES", "COMPLIANT", "CURED",
    "SETTLED", "FINAL", "FINALISED", "CONVERTED", "ACTIVE", "LIVE", "ENABLED", "ONLINE", "ELIGIBLE", "SATISFIED",
    "RECONCILES", "FULLY_SEARCHED", "MEETS_HURDLE", "WITHIN_DP", "STANDARD", "STAGE_1", "OK", "STRONG", "ADDED",
    "DISBURSED", "LIMIT_RELEASED", "LIE_CERTIFIED", "DRAWN", "FUNDED",
    // Theme J: an SLA clock inside its governed share; a lifecycle notice handed to the notifications outbox
    "ON_TRACK", "ENQUEUED",
    // case navigator (contract §5): a sanction is the decision's approving outcome of record
    "SANCTIONED",
    // lifecycle (LIFECYCLE-PLAN §6.2): a stage closed on the domain act's evidence
    "EVIDENCED",
    // exposure norms (B4): the deal's exposure after it is within the norm's limit
    "WITHIN",
    // document integrity (E1): no finding of any kind; a real antivirus engine's clean scan; a published library version (F1)
    "NO_FINDINGS", "CLEAN", "PUBLISHED",
    // knowledge features (F2-F4): a section whose owning read answered
    "READ",
    // external data (D3): a landed record within its refresh policy, a stated answer; report intelligence (E2): a check that agrees
    "FRESH", "STATED", "FOUND", "LANDED", "CONSISTENT", "GOVERNED",
    // cross-lingual (E3): a block already in the target language; data protection (G3): consent on record, a sweep or
    // erasure executed, a request fulfilled, a row that may be erased
    "SAME_LANGUAGE", "GIVEN", "EXECUTED", "FULFILLED", "ERASABLE", "ERASURE_EXECUTED",
    // Theme I / H.7: an automated approval under a dual-signed policy
    "AUTO_APPROVE"],
  warn: ["PENDING", "PENDING_APPROVAL", "PENDING_L1", "PENDING_L2", "PENDING_CONFIRMATION", "SUBMITTED", "REVIEWED",
    "PROPOSED", "IN_REVIEW", "AWAITING", "OPEN", "DUE", "DUE_SOON", "ESCALATED", "RE_KYC_DUE", "STAGE_2",
    "CONDITIONAL_APPROVE", "REFER", "DEFERRED", "WAIVED", "EXCEPTION_GRANTED", "PARTIAL", "PARTIALLY_SEARCHED",
    "NOT_SEARCHED", "ASSUMED_REGISTRABLE", "SENT", "CIRCULATED", "WARNING", "WARN", "WATCH", "STALE", "DISAGREES",
    "DIFFERS", "CHANGED", "OFFLINE", "HIGH", "MAJOR", "CONDITIONALLY_APPROVED", "LEGAL", "NOT_ENQUEUED", "UNMAPPED",
    "DEVIATION", "EXTENDED",
    // lifecycle (LIFECYCLE-PLAN §6.2): a deal returned for rework; a stage retired with no evidence recorded;
    // a stage SLA that is behind the deal's latest act (DECLINED is already bad)
    "RETURNED", "NOT_RECORDED", "GAP_BEHIND_ACT",
    // exposure norms (B4): a norm whose classification (sector / country / group) could not be read — never WITHIN
    "NOT_EVALUATED",
    // document integrity (E1): a finding awaits a person; a file no scanner could scan (never clean);
    // policy library (F1): an answer that abstained
    "FINDINGS_OPEN", "NOT_SCANNED", "ABSTAINED",
    // external data (D3): a provider not approved / not listed / licence lapsed; E2: a flagged check, a response awaiting closure
    "NOT_APPROVED", "NOT_LISTED", "LICENCE_EXPIRED", "FLAG", "RESPONDED",
    // E3: a machine translation nobody has verified yet, an original shown without a translation; G3: a sweep previewed
    // (dry run), an erasure proposed, a request partly fulfilled, a row kept under a retention obligation or a hold
    "UNVERIFIED", "NOT_TRANSLATED", "PREVIEWED", "ERASURE_PROPOSED", "PARTIALLY_FULFILLED", "REFUSED_OBLIGATION",
    "REFUSED_LEGAL_HOLD", "REFUSED_PURPOSE_ACTIVE", "BLOCKED_BY_HOLD", "NOT_YET_DUE",
    // Theme J: an SLA clock past its governed about-to-breach share; a notice the applicant could not be sent
    "ABOUT_TO_BREACH", "NOT_ROUTED",
    // Theme I / H.7: a channel prospect no person has adopted as its maker yet; a channel asked for documents
    "AWAITING_ADOPTION", "INFORMATION_REQUIRED"],
  bad: ["REJECTED", "DECLINED", "DECLINE", "FAILED", "FAIL", "BREACH", "BREACHED", "OVERDUE", "EXPIRED", "BLOCKED",
    "FROZEN", "SHORTFALL", "BELOW_HURDLE", "CONFLICTED", "WRITTEN_OFF", "NPA", "STAGE_3", "SEVERE", "CRITICAL", "LOSS",
    "EXIT", "REMOVED", "INSECURE", "NOT_ELIGIBLE", "DOES_NOT_RECONCILE", "UNREACHABLE",
    "NON_COMPLIED", "NOT_COMPLIED",
    // document integrity (E1): a matched malware signature / a quarantined or rejected document — never served
    "INFECTED", "QUARANTINED", "DOCUMENT_REJECTED",
    // external data (D3): a call refused or failed, a quota spent, an answer quarantined or unusable
    "UNAVAILABLE", "EGRESS_REFUSED", "QUOTA_EXHAUSTED", "EXHAUSTED", "EVIDENCE_QUARANTINED", "INVALID_RESPONSE",
    "SOURCE_UNAVAILABLE", "REJECTED_BY_PROVIDER",
    // E3: a translation the AI-safety screen withheld; G3: a request refused
    "WITHHELD", "REFUSED",
    // Theme I / H.7: a channel's document the integrity gate refused; an automated decline under a dual-signed policy;
    // a channel decision request whose routing could not be read or failed (the channel was answered 502)
    "NOT_ACCEPTED", "AUTO_DECLINE", "ERROR"],
  info: ["DRAFT", "NEW", "RUNNING", "DRAFTING", "READY", "PRICED", "RECORDED", "IN_PROGRESS", "SCHEDULED", "SUGGESTED",
    "EXTRACTED", "PREVIEW", "UNLOCKED", "MEDIUM", "MINOR", "INFO", "INTAKE", "SPREADING", "RATING", "CAPITAL",
    "PRICING", "RESTRUCTURED", "ACKNOWLEDGED", "SOLO", "CHECKLIST", "PLANNED",
    // document integrity (E1): informational findings only; the built-in check matched nothing (not "clean");
    // policy library (F1): the ranked passages without drafted prose
    "NOTES_ONLY", "NOTED", "NO_KNOWN_SIGNATURE", "PASSAGES_ONLY",
    // knowledge features (F2-F4): a drafted answer / narrative (advisory), the facts with no drafted prose, an
    // opportunity a named RM took up (not yet converted)
    "DRAFTED", "FACTS_ONLY", "TAKEN",
    // external data (D3): a stated absence, a replayed provider record, a record served without a call
    "NO_RECORD", "DUPLICATE", "SERVED_FROM_RECORD", "RETRIEVED",
    // E3: a machine translation (advisory, to be verified); G3: a request being worked, a sweep executing
    "TRANSLATED", "EXECUTING",
    // H.7: a channel's repeat request answered with the decision of record; a request answered while another on the
    // same deal was being answered (nothing routed, the channel shown IN_REVIEW). A repeat on the same facts is not a
    // status: it is a REFER whose reason starts REPEAT_OF_REQUEST.
    "REPLAYED", "BUSY"],
  neutral: ["WITHDRAWN", "SUPERSEDED", "CANCELLED", "CLOSED", "ARCHIVED", "SKIPPED", "NOT_APPLICABLE", "NOT_CONFIGURED",
    "NOT_IMPORTED", "UNCHANGED", "DISMISSED", "OPTIONAL", "DISABLED", "UNKNOWN", "NONE", "DEFAULT", "LOW", "REVERSED",
    // case navigator (contract §5): nothing recorded yet / a read failed / a release posture, never a failure
    "NOT_STARTED", "NOT_STATED", "NOT_REQUIRED",
    // document integrity (E1): stored before the checks existed — not scanned, never read as clean
    "NOT_CHECKED",
    // external data (D3): no governed fallback order; E2: figures in different currencies, a file with no text
    "NOT_GOVERNED", "NOT_COMPARABLE", "NO_SOURCE_TEXT",
    // E3: a block that is figures only (no language); G3: nothing due, a category with no rule
    "NO_LANGUAGE", "NOTHING_DUE", "NO_RULE", "NOT_ASSESSED",
    // H.7: instant decision switched off for the channel — a configured posture, not a failure
    "OFF"],
};
const TONE_OF: Record<string, Tone> = {};
for (const [tone, list] of Object.entries(TONE_TABLE)) for (const s of list) TONE_OF[s] = tone as Tone;
const warnedStatuses = new Set<string>();
const normStatus = (status: string) => status.trim().toUpperCase().replace(/[\s-]+/g, "_");

/**
 * The single status → tone map. Unknown statuses are NEUTRAL (never info) and warn once in dev, so
 * a missing vocabulary entry is visible rather than silently painted blue. DRAFT is never purple.
 */
export function statusTone(status?: string | null): string {
  if (!status) return "";
  const s = normStatus(String(status));
  const t = TONE_OF[s];
  if (t) return t;
  if ((import.meta as any).env?.DEV && !warnedStatuses.has(s)) {
    warnedStatuses.add(s);
    // eslint-disable-next-line no-console
    console.warn(`[ui-contract] status "${s}" is not in the statusTone vocabulary — rendered neutral`);
  }
  return "neutral";
}

/**
 * The only way to render a workflow status (contract §5): the enum uppercased with spaces
 * ("PENDING L1"), toned by statusTone. A context-specific override passes `tone` WITH a comment at
 * the call site (e.g. inbound-mail RECEIVED is warn "RECEIVED · AWAITING REVIEW").
 */
export function StatusChip({ status, label, tone, title }: {
  status?: string | null; label?: React.ReactNode; tone?: Tone; title?: string;
}) {
  if (!status && !label) return <span className="muted">—</span>;
  const text = label ?? String(status).trim().toUpperCase().replace(/_/g, " ");
  const t = tone ?? (statusTone(status ?? "") || "neutral");
  return (
    <span className={`badge status-chip ${t}`} data-status={status ?? undefined} title={title}>
      <ChipIcon tone={t} />{text}
    </span>
  );
}

/** A status chip's icon (the Studio rule: status is colour + icon + label, never colour alone). Inline SVG, not a
 *  text symbol — a glyph outside the bundled fonts renders as a speck. Decorative: the label carries the meaning. */
const CHIP_PATHS: Record<string, string[]> = {
  ok: ["M20 6 9 17l-5-5"],
  warn: ["M12 22a10 10 0 1 0 0-20 10 10 0 0 0 0 20z", "M12 6v6l4 2"],
  bad: ["M10.3 3.9 1.8 18a2 2 0 0 0 1.7 3h17a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0z", "M12 9v4", "M12 17h.01"],
  info: ["M12 22a10 10 0 1 0 0-20 10 10 0 0 0 0 20z", "M12 16v-4", "M12 8h.01"],
  neutral: ["M12 14a2 2 0 1 0 0-4 2 2 0 0 0 0 4z"],
};
function ChipIcon({ tone }: { tone: string }) {
  const paths = CHIP_PATHS[tone] ?? CHIP_PATHS.neutral!;
  return (
    <span className="chip-icon" aria-hidden="true">
      <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={2.4} strokeLinecap="round" strokeLinejoin="round">
        {paths.map((d) => <path key={d} d={d} />)}
      </svg>
    </span>
  );
}

export type ButtonProps = {
  children: React.ReactNode; onClick?: () => void;
  /** default (primary), "ghost", "subtle" or "danger". "primary" / "ok" are legacy (lint button-kinds). */
  kind?: string; disabled?: boolean;
  busy?: boolean;
  /**
   * Hover text. Worth having on the shared control rather than per-screen: a DISABLED button
   * explains nothing by itself, and the most common reason to disable one here is a governance
   * gate ("a named human must adopt or discard N recommendation(s) first") that the user can
   * act on once they know it.
   */
  title?: string;
  /** "sm" replaces the hand-sized inline style={{fontSize:11,padding:'3px 8px'}} buttons. */
  size?: "sm";
  /** Defaults to "button" so a Button inside a form never double-submits. */
  type?: "button" | "submit";
  ariaLabel?: string;
  /** A toggle button's state (aria-pressed), e.g. the sidebar's By case / By module. */
  ariaPressed?: boolean;
  className?: string;
};

export function Button({ children, onClick, kind = "", disabled, busy, title, size, type = "button", ariaLabel, ariaPressed, className }: ButtonProps) {
  const cls = ["btn", kind, size === "sm" ? "sm" : "", className ?? ""].filter(Boolean).join(" ");
  return (
    <button type={type} className={cls} onClick={onClick} disabled={disabled || busy} title={title}
      aria-label={ariaLabel} aria-pressed={ariaPressed} aria-busy={busy || undefined}>
      {busy ? "Working…" : children}
    </button>
  );
}

export function Field({ label, children, required, hint, error }: {
  label: string; children: React.ReactNode; required?: boolean; hint?: string; error?: string | null;
}) {
  // Stable, collision-free ids so the label / hint / error associate with the
  // control for assistive tech. Additive only — the visual output is unchanged.
  const rid = useId();
  useNomenclature();   // re-render when the bank renames a term (Master Data → Nomenclature)
  const hintId = hint ? `${rid}-hint` : undefined;
  const errorId = error ? `${rid}-err` : undefined;
  const describedBy = error ? errorId : hintId;

  // If the control is a single element (input/select/textarea/etc.) we clone it to
  // inject an id + aria-invalid + aria-describedby, preserving any props it already
  // has. Fragments / multiple / non-element children fall back to the wrapping
  // label's implicit association (still accessible), with no htmlFor.
  let control = children;
  let forId: string | undefined;
  if (React.isValidElement(children) && children.type !== React.Fragment) {
    const cp = children.props as Record<string, unknown>;
    forId = (cp.id as string | undefined) ?? `${rid}-ctl`;
    const mergedDescribedBy =
      [cp["aria-describedby"] as string | undefined, describedBy].filter(Boolean).join(" ") || undefined;
    // Theme O: only under a right-to-left language, a native text control without its own `dir` follows its
    // content (dir=auto) and a figure / date / address control stays ltr; in an ltr language nothing is added.
    const dir = isRtl() && cp.dir == null && typeof children.type === "string" ? controlDir(children.type, cp.type) : null;
    control = React.cloneElement(children as React.ReactElement<Record<string, unknown>>, {
      id: forId,
      "aria-invalid": error ? true : cp["aria-invalid"],
      "aria-describedby": mergedDescribedBy,
      ...(dir ? { dir } : {}),
    });
  }

  return (
    <label className={`field${error ? " has-error" : ""}`} htmlFor={forId}>
      <span className="lbl">{term(label)}{required && <span className="req" aria-hidden="true"> *</span>}</span>
      {control}
      {error
        ? <span className="field-error" id={errorId} role="alert">{error}</span>
        : hint && <span className="field-hint" id={hintId}>{term(hint)}</span>}
    </label>
  );
}

/** A friendly placeholder for a screen (or card) that needs a selection/action first. */
export function EmptyState({ glyph = "◴", title, sub, action }: {
  glyph?: string; title: string; sub?: string; action?: React.ReactNode;
}) {
  return (
    <div className="empty">
      <div className="empty-glyph" aria-hidden="true">{glyph}</div>
      <div className="empty-title">{title}</div>
      {sub && <div className="empty-sub">{sub}</div>}
      {action && <div className="empty-action">{action}</div>}
    </div>
  );
}

/** The shape useAsync returns; AsyncState and ErrorState take it whole. */
export type AsyncResult<T> = {
  data: T | null; error: string | null;
  /** The HTTP status of the failure (undefined for a network failure or no error). */
  errorStatus?: number;
  loading: boolean; reload: () => void;
};

/**
 * Async data hook with a manual refresh trigger — a query on the app's ONE QueryClient (query.ts, ENG-06), with the
 * contract it always had:
 *  - `data` is null until the first answer and then KEEPS the last answer — while a re-read is in flight (a deps
 *    change, `reload`) and after a failed re-read, exactly as before;
 *  - `error` / `errorStatus` describe the last settled read (cleared by a success);
 *  - `loading` is true while a read is in flight (the first one, a deps change, a reload);
 *  - `deps` work like React's: a change (Object.is per element) reads again; `reload()` reads again after the next
 *    commit, with that render's fn and deps (a dep changed in the same handler is honoured: one read, not two).
 * The key is the call site's own (useId) plus a generation that moves when deps change, so two screens never share an
 * answer by accident; the shared reads are the keyed queries in query.ts. No retry, no refetch on focus.
 */
export function useAsync<T>(fn: () => Promise<T>, deps: any[] = []): AsyncResult<T> {
  const id = useId();
  const fnRef = useRef(fn);
  fnRef.current = fn;
  // reload() bumps a tick that counts as one more dep, so the re-read runs after the NEXT commit with that
  // render's fn and deps — a handler that changes a dep and reloads in one batch reads once, under the new key.
  const [tick, setTick] = useState(0);
  const keyed = [...deps, tick];
  const depsRef = useRef<any[]>(keyed);
  const genRef = useRef(0);
  if (depsRef.current.length !== keyed.length || keyed.some((d, i) => !Object.is(d, depsRef.current[i]))) {
    depsRef.current = keyed;
    genRef.current += 1;
  }
  const q = useQuery({
    queryKey: ["useAsync", id, genRef.current],
    // Boxed: a read may answer undefined, which a query may not hold.
    queryFn: async () => ({ v: await fnRef.current() }),
    gcTime: 0,
  });
  const last = useRef<{ data: T | null; error: string | null; errorStatus: number | undefined }>({ data: null, error: null, errorStatus: undefined });
  if (q.status === "success") {
    last.current = { data: q.data.v, error: null, errorStatus: undefined };
  } else if (q.status === "error") {
    const e: any = q.error;
    last.current = {
      data: q.data ? q.data.v : last.current.data,
      error: e?.message ?? String(e), errorStatus: typeof e?.status === "number" ? e.status : undefined,
    };
  }
  const reload = useCallback(() => { setTick((n) => n + 1); }, []);
  return { ...last.current, loading: q.isFetching || q.status === "pending", reload };
}

export type ToastKind = "ok" | "err" | "sod" | "authority" | "capability";
export type ToastMsg = { text: string; err?: boolean; kind?: ToastKind };

/** ctx.notify's kind → the toast kind (true = the legacy error flag). */
export function toastKind(kind?: boolean | string): ToastKind {
  if (kind === true || kind === "err") return "err";
  if (kind === "sod" || kind === "authority" || kind === "capability") return kind;
  return "ok";
}

/** The refusal toasts (contract §7.5) stay 7 s; each names WHICH governance rule refused. */
const REFUSAL_TOASTS: ReadonlySet<ToastKind> = new Set(["sod", "authority", "capability"]);

/**
 * The shell's single toast (contract §6.4: pages call ctx.notify, they do not mount a Toast).
 * A refusal kind stays 7 s and is prefixed with the rule that refused — `sod` a HumanBadge
 * SEGREGATION OF DUTIES (a real maker-checker gate), `authority` a neutral NOT AUTHORISED (role /
 * authority / posture — a permission, not a human gate), `capability` a neutral AI CAPABILITY OFF.
 * The legacy `err` flag still works.
 */
export function Toast({ msg, onClose }: { msg: ToastMsg | null; onClose: () => void }) {
  const kind: ToastKind = msg?.kind ?? (msg?.err ? "err" : "ok");
  const refusal = REFUSAL_TOASTS.has(kind);
  useEffect(() => {
    if (msg) { const t = setTimeout(onClose, refusal ? 7000 : 4200); return () => clearTimeout(t); }
  }, [msg, onClose, refusal]);
  if (!msg) return null;
  const alerting = kind !== "ok";
  return (
    <div
      className={`toast ${kind === "err" ? "err" : kind === "sod" ? "sod" : refusal ? "refusal" : ""}`}
      role={alerting ? "alert" : "status"}
      aria-live={alerting ? "assertive" : "polite"}
      data-refusal={refusal ? kind : undefined}
    >
      {refusal && <>{refusalPrefix(kind as RefusalKind)}{" "}</>}
      {msg.text}
    </div>
  );
}

/* ---- Governance design language ----
   These badges mark an OUTPUT, where it is shown: AI-generated (advisory), human-gated, or a
   deterministic figure that AI never touches. The shell carries no product slogans. */

export function AiBadge({ label = "AI · ADVISORY" }: { label?: string }) {
  return <span className="gov-badge ai" data-lane="ai" title="AI-generated · advisory · non-binding"><span className="gdot" aria-hidden="true" />{label}</span>;
}

export function HumanBadge({ label = "HUMAN-GATED" }: { label?: string }) {
  return <span className="gov-badge human" data-lane="human" title="Requires a named accountable human"><span className="gdot" aria-hidden="true" />{label}</span>;
}

export function DeterministicBadge({ label = "DETERMINISTIC" }: { label?: string }) {
  return <span className="gov-badge det" data-lane="det" title="Deterministic figure — AI never produces this"><span className="gdot" aria-hidden="true" />{label}</span>;
}

/** The honest third state: the producer is not stated by the API. Neutral, never a lane colour. */
function UnstatedBadge({ label = "PROVENANCE NOT STATED", title }: { label?: string; title?: string }) {
  return (
    <span className="gov-badge unstated" data-lane="unstated"
      title={title ?? "This response does not state whether a model drafted it"}>{label}</span>
  );
}

/**
 * Data admitted from an external feed or connector (registry, bureau, mail, market data, agency
 * rating) — the SOURCE lane (contract §3.1). `simulated` adds a SimChip; `asOf` is rendered after.
 */
export function SourceBadge({ source, simulated, asOf, label }: {
  source: string; simulated?: boolean; asOf?: string | null; label?: string;
}) {
  return (
    <span className="source-badge-wrap">
      <span className="gov-badge source" data-lane="source" title={`Admitted from an external source: ${source}`}>
        <span className="gdot" aria-hidden="true" />{label ?? `SOURCE · ${source.toUpperCase()}`}
      </span>
      {simulated && <>{" "}<SimChip /></>}
      {asOf && <span className="source-asof muted small">as of {fmt.date(asOf)}</span>}
    </span>
  );
}

/**
 * Actor type chip for audit / timeline rows: HUMAN → human lane, AI → AI lane, else neutral. It
 * states the RECORD's own actorType (who acted), not a gate, so it carries its own titles; every
 * chip is marked data-chip="actor-type" — the contract sweep's provider=none check (P9) allow-lists
 * the AI chip by that marker, never by its text, so a bare <AiBadge label="AI"/> is still caught.
 */
export function ActorTypeChip({ type }: { type?: string | null }) {
  const t = String(type ?? "").toUpperCase();
  if (t === "HUMAN") {
    return <span className="gov-badge human" data-lane="human" data-chip="actor-type" title="A named human performed this act"><span className="gdot" aria-hidden="true" />HUMAN</span>;
  }
  if (t === "AI") {
    // The audit row's own actorType says AI — a recorded fact about that act, not a claim about this screen.
    return <span className="gov-badge ai" data-lane="ai" data-chip="actor-type" title="An AI capability performed this act (advisory)"><span className="gdot" aria-hidden="true" />AI</span>;
  }
  return <span className="badge neutral" data-chip="actor-type">{t || "UNKNOWN"}</span>;
}

/** Built-in fallback output — no model was called (contract §4.4). */
export function FallbackBadge({ label = "BUILT-IN FALLBACK · NO MODEL" }: { label?: string }) {
  return <DeterministicBadge label={label} />;
}

/**
 * Parse an actor / extractor stamp into a provenance flag: `ai:…`, `llm…`, `model…` → true;
 * `engine:…` / `system…` → false; anything else (a bare human name, null) → undefined (NOT STATED).
 */
export function provenanceFromActor(by?: string | null): boolean | undefined {
  const s = String(by ?? "").trim().toLowerCase();
  if (!s) return undefined;
  if (s.startsWith("ai:") || s.startsWith("llm") || s.startsWith("model")) return true;
  if (s.startsWith("engine:") || s.startsWith("engine") || s.startsWith("system")) return false;
  return undefined;
}

/** A lane's badge, by lane (used by PageHeader, GovSplit and Notice). */
function LaneBadge({ lane, label }: { lane: Lane; label: string }) {
  // ui-contract: allow ai-badge — the caller declared the AI lane explicitly
  if (lane === "ai") return <AiBadge label={label} />;
  if (lane === "human") return <HumanBadge label={label} />;
  if (lane === "det") return <DeterministicBadge label={label} />;
  return <span className="gov-badge source" data-lane="source"><span className="gdot" aria-hidden="true" />{label}</span>;
}

/** A small "● UNCHANGED / PRESERVED" tag for an authoritative figure an AI overlay left untouched. */
export function Unchanged({ label = "UNCHANGED" }: { label?: string }) {
  return <span className="unchanged"><span className="gdot" aria-hidden="true" />{label}</span>;
}

/**
 * Producer → human-gate flow indicator for suggest/confirm screens.
 *
 * `lane` names WHICH producer the left half is: "ai", "det" (alias "deterministic"), "human" (a
 * human authoring step, e.g. "ANALYST SETS DRIVERS") or "source" (an external feed). There is NO
 * default lane any more: a bare `<GovFlow ai=… human=…/>` renders the honest PROVENANCE NOT STATED
 * left half (contract §3.6), because a great many suggest→confirm screens here are fed by a
 * DETERMINISTIC engine — a parser, a master-data catalogue, a template renderer — that calls no
 * model on the shipped `provider: none` default, and defaulting those to AI was the same false
 * claim as an `audit.ai` stamp on a run no model touched. AiBadge also carries the title
 * "AI-generated · advisory · non-binding", so a relabelled AiBadge would still assert AI to a
 * screen reader. The deterministic lane renders a DeterministicBadge so the engine names itself.
 * The HUMAN half is unchanged in every lane — the human gate is real either way.
 */
export function GovFlow({ ai, human, note, lane, modelDrafted, aiLabel, engineLabel }:
  {
    ai: string; human: string; note?: string;
    /** "ai" | "det" | "human" | "source"; "deterministic" is the deprecated alias of "det". */
    lane?: "ai" | "deterministic" | "det" | "human" | "source";
    /**
     * The run's OWN observation of whether a model drafted this object, when the API exposes it
     * (`llmDrafted`, `aiStatus`, `extractedBy`, …). Pass it on any TWO-BRANCH path and the lane
     * follows the object instead of a guess.
     *
     * Why this exists: hard-coding `lane="deterministic"` on a two-branch path trades over-claiming
     * for UNDER-claiming — a configured deployment then reads DETERMINISTIC over model-drafted
     * text, which hides a real model decision instead of inventing one. Both directions are the
     * same defect. `undefined` means the API tells us nothing, and the caller must then say which
     * lane it is asserting and why, in a comment, rather than picking one silently.
     */
    modelDrafted?: boolean | null;
    /** Left-lane text when a model DID draft it (defaults to `ai`). */
    aiLabel?: string;
    /** Left-lane text when it was deterministic (defaults to `ai`). */
    engineLabel?: string;
  }) {
  // The run's own observation wins; then the caller's declared lane; else NOT STATED.
  const resolved: Lane | "unstated" =
    modelDrafted === true ? "ai" : modelDrafted === false ? "det" : (normLane(lane) ?? "unstated");
  const label = resolved === "det" ? (engineLabel ?? ai) : resolved === "ai" ? (aiLabel ?? ai) : ai;
  return (
    <div className="gov-flow" data-lane={resolved}>
      {resolved === "det" ? <DeterministicBadge label={label} />
        // ui-contract: allow ai-badge — resolved from the run's modelDrafted or a declared lane
        : resolved === "ai" ? <AiBadge label={label} />
        : resolved === "unstated"
          ? <UnstatedBadge label={`${label} · PROVENANCE NOT STATED`}
              title="This flow does not state whether a model or an engine produced the left-hand output" />
          : <LaneBadge lane={resolved} label={label} />}
      {" "}<span className={dirGlyph("gov-flow-arrow")} aria-hidden="true">→</span> <HumanBadge label={human} />
      {note && <span className="gov-flow-note">{note}</span>}
    </div>
  );
}

/**
 * A provenance chip that follows the object rather than the screen: AI when a model drafted it,
 * DETERMINISTIC when none did, and an explicitly UNKNOWN chip when the API exposes no flag — which
 * is the honest third state and the one a hard-coded badge silently removes.
 */
export function ProvenanceBadge({ modelDrafted, aiLabel = "AI · advisory", engineLabel = "DETERMINISTIC · advisory" }:
  { modelDrafted?: boolean | null; aiLabel?: string; engineLabel?: string }) {
  // ui-contract: allow ai-badge — driven by the object's own modelDrafted flag
  if (modelDrafted === true) return <AiBadge label={aiLabel} />;
  if (modelDrafted === false) return <DeterministicBadge label={engineLabel} />;
  return <UnstatedBadge label="PROVENANCE NOT STATED" />;
}


/**
 * The AI-safety flags an advisory output carries (Theme C1–C3): the object's OWN `promptSafety` block, written by
 * the one model boundary (helix-common `LlmSafety`) and the capability's own abstention checks. It sits beside
 * the output's ProvenanceBadge / GovFlow and renders NOTHING when the object reports nothing — a clean output is
 * unchanged. Every flag states why on hover, in words, never as a raw object:
 *   INJECTION SUSPECTED  — the data carried instruction-like text; it was treated as data, never followed;
 *   MODEL ANSWER WITHHELD — the model's answer carried an instruction / an echo / a web address and was dropped;
 *                          what is shown is the deterministic output;
 *   EGRESS REFUSED        — the model / OCR endpoint's host is not on the governed allow-list; nothing was sent;
 *   ABSTAINED · <kind>    — a stated abstention (missing information, conflicting evidence, a policy block)
 *                          instead of a value or a guess, with its reason.
 */
export function SafetyFlags({ safety }: { safety?: unknown }) {
  if (!safety || typeof safety !== "object") return null;
  const s = safety as {
    injectionSuspected?: boolean; inputSignals?: string[]; quarantined?: boolean; quarantineReason?: string | null;
    egressRefused?: boolean; egressHost?: string | null; abstained?: boolean;
    abstention?: { kind?: string; reason?: string; by?: string } | null;
    platformAbstentions?: { kind?: string; reason?: string }[];
  };
  const signals = (s.inputSignals ?? []).map((x) => humanizeKey(String(x))).join(", ");
  const extra = Math.max(0, (s.platformAbstentions?.length ?? 0) - 1);
  const chips: React.ReactNode[] = [];
  if (s.injectionSuspected) {
    chips.push(<StatusChip key="inj" label="INJECTION SUSPECTED" tone="warn"
      title={`Instruction-like text in the data${signals ? ` (${signals})` : ""} was treated as data and never followed`} />);
  }
  if (s.quarantined) {
    chips.push(<StatusChip key="q" label="MODEL ANSWER WITHHELD" tone="bad"
      title={(s.quarantineReason ?? "The model's answer was withheld") + " — the deterministic output is shown"} />);
  }
  if (s.egressRefused) {
    chips.push(<StatusChip key="eg" label={`EGRESS REFUSED${s.egressHost ? ` · ${s.egressHost}` : ""}`} tone="bad"
      title="The endpoint's host is not on the governed egress allow-list; nothing was sent" />);
  }
  if (s.abstained && s.abstention) {
    const by = s.abstention.by === "MODEL" ? "the model" : "the platform";
    chips.push(<StatusChip key="ab" label={`ABSTAINED · ${humanizeKey(String(s.abstention.kind ?? "")).toUpperCase()}`}
      tone="info" title={`Stated by ${by}: ${s.abstention.reason ?? ""}`} />);
  }
  if (!chips.length) return null;
  return (
    <span data-safety-flags="true">
      {chips.map((c, i) => <React.Fragment key={i}>{i > 0 ? " " : ""}{c}</React.Fragment>)}
      {s.abstained && s.abstention?.reason
        ? <span className="muted"> {s.abstention.reason}{extra > 0 ? ` (+${extra} more)` : ""}</span> : null}
    </span>
  );
}

const ADVISORY_LANE_LABEL: Record<Lane, string> = {
  ai: "AI · ADVISORY", det: "DETERMINISTIC · ADVISORY", human: "HUMAN-AUTHORED · ADVISORY", source: "SOURCE · ADVISORY",
};

/**
 * The signature governance frame: the ADVISORY output on the left, the AUTHORITATIVE figure on the
 * right marked UNCHANGED. Head precedence (contract §3.5): `modelDrafted` (the object's own flag)
 * → ProvenanceBadge; else `advisoryLane` → that lane's badge; else PROVENANCE NOT STATED. The left
 * pane's tint follows the resolved lane, so a deterministic engine never sits in a purple pane.
 */
export function GovSplit({
  advisoryLabel, advisory, authLabel, auth, modelDrafted, advisoryLane,
  authBadgeLabel = "AUTHORITATIVE", unchangedLabel = "UNCHANGED",
}: {
  advisoryLabel: string; advisory: React.ReactNode; authLabel: string; auth: React.ReactNode;
  /** The advisory object's OWN record of whether a model drafted it (true / false). */
  modelDrafted?: boolean | null;
  /** The declared lane of the advisory pane when the object carries no flag. */
  advisoryLane?: LaneProp;
  authBadgeLabel?: string;
  /** UNCHANGED | PRESERVED | PRICING OF RECORD · PRESERVED | OF RECORD · UNCHANGED | SOURCE DOCUMENT · UNCHANGED */
  unchangedLabel?: string;
}) {
  const lane: Lane | "unstated" =
    modelDrafted === true ? "ai" : modelDrafted === false ? "det" : (normLane(advisoryLane) ?? "unstated");
  return (
    <div className="gov-split">
      <div className={`gov-pane ${lane}`} data-lane={lane}>
        <div className="gov-pane-head">
          {modelDrafted === true || modelDrafted === false
            ? <ProvenanceBadge modelDrafted={modelDrafted} aiLabel="AI · ADVISORY" engineLabel="DETERMINISTIC · ADVISORY" />
            : lane === "unstated" ? <UnstatedBadge /> : <LaneBadge lane={lane} label={ADVISORY_LANE_LABEL[lane]} />}
          {" "}<span>{advisoryLabel}</span>
        </div>
        <div className="gov-pane-body">{advisory}</div>
      </div>
      <div className="gov-arrow" aria-hidden="true">{isRtl() ? <span className="dir-glyph">→</span> : "→"}</div>
      <div className="gov-pane auth">
        <div className="gov-pane-head"><DeterministicBadge label={authBadgeLabel} /> <Unchanged label={unchangedLabel} /></div>
        <div className="gov-pane-body">
          <div className="gov-auth-label">{authLabel}</div>
          {auth}
        </div>
      </div>
    </div>
  );
}

/* ============================================================================
   DataTable — one reusable, dependency-free list surface. Client-side keyword
   search, per-column filters, single-column sort, a column chooser, pagination,
   CSV export and named saved views. Column-chooser hidden set, page size and
   saved views persist to localStorage under `helix.dt.<id>.*`. Every table in
   the app should adopt this instead of hand-rolling a <table>.
   ============================================================================ */

export type Col<T> = {
  key: string;
  header: string;
  /** Cell renderer; defaults to the scalar as text, or ValueView compact for an object / array. */
  render?: (row: T) => React.ReactNode;
  /** Sort/filter/CSV basis; defaults to row[key] (an object / array flattened by plainText). */
  value?: (row: T) => string | number;
  /** Sortable header (default true). */
  sortable?: boolean;
  /** Included in keyword search + per-column filter (default true). */
  filterable?: boolean;
  /** Included in CSV export (default true). */
  csv?: boolean;
  width?: string;
  /** Header tooltip (e.g. the raw field key behind a humanised header). */
  title?: string;
  /** Cell/header alignment; "right" reuses the numeric (tabular) column style. */
  align?: "left" | "right" | "center";
  /**
   * Opt-in per-cell inline editing (CLoM F5). Only takes effect when the table is
   * also given an `onCellSave` handler; otherwise it is ignored and the cell renders
   * and behaves exactly as before. When ON, clicking the cell opens an inline editor
   * (Enter commits, Escape / blur cancel).
   */
  editable?: boolean;
  /** Keep the cell on one line (references, codes, money). */
  nowrap?: boolean;
};

export type DataTableProps<T> = {
  /**
   * Small fixed breakdown (≤ 12 rows): no toolbar and no pager (contract §8.1). Sorting by
   * header click still works.
   */
  minimal?: boolean;
  /** Render a skeleton instead of the empty state while the rows load. */
  loading?: boolean;
  /** Render the failure instead of the empty state ("No rows" is only true after a good read). */
  error?: string | null;
  /** Stable id → localStorage key for the column chooser, page size + saved views. */
  id: string;
  columns: Col<T>[];
  rows: T[];
  rowKey: (row: T) => string;
  onRowClick?: (row: T) => void;
  initialPageSize?: number;
  empty?: React.ReactNode;
  /** Slot for page-specific actions, right of the toolbar. */
  toolbarRight?: React.ReactNode;
  /** Theme M: the title of the Excel sheet / print page (default: the table id). */
  exportTitle?: string;
  /** Theme M: lines stated beside the exported rows (currency basis, scope, warnings) — the screen's own words. */
  exportNotes?: string[];
  /** Optional extra class(es) per row (e.g. to mark a selected row). Additive: when
   *  absent the row markup is byte-identical to before. */
  rowClassName?: (row: T) => string | undefined;
  /**
   * Inline-edit commit handler. When provided together with a column's `editable`
   * flag, editable cells become click-to-edit. Awaited on Enter: resolve to close
   * the editor, reject to surface the error inline and keep the editor open.
   */
  onCellSave?: (row: T, colKey: string, newValue: string) => Promise<void>;
  /**
   * Default sort applied on first mount (e.g. newest-first on a timestamp/id
   * column). It only SEEDS the initial state — the user can still re-sort any
   * column, and applying a saved view overrides it. The key may reference a
   * column OR a raw row field that isn't shown as a column (e.g. `id`).
   */
  initialSort?: { key: string; dir: "asc" | "desc" };
};

type DtSort = { key: string; dir: "asc" | "desc" } | null;
/** The basis comparison DataTable has always used: numbers numerically, anything else as text (numeric, case-blind). */
const dtSortingFn = (a: { getValue: (id: string) => unknown }, b: { getValue: (id: string) => unknown }, id: string): number => {
  const av = a.getValue(id) as string | number, bv = b.getValue(id) as string | number;
  if (typeof av === "number" && typeof bv === "number") return av - bv;
  return String(av).localeCompare(String(bv), undefined, { numeric: true, sensitivity: "base" });
};
/** The keyword / column filter: the basis as text contains the typed text, case-blind. */
const dtIncludes = (row: { getValue: (id: string) => unknown }, id: string, value: unknown): boolean =>
  String(row.getValue(id) ?? "").toLowerCase().includes(String(value ?? "").trim().toLowerCase());
type DtView = {
  name: string;
  keyword: string;
  colFilters: Record<string, string>;
  sort: DtSort;
  hidden: string[];
  pageSize: number;
};

function dtLoad<V>(key: string, fallback: V): V {
  try {
    const raw = localStorage.getItem(key);
    return raw ? (JSON.parse(raw) as V) : fallback;
  } catch {
    return fallback;
  }
}
function dtStore(key: string, val: unknown) {
  try {
    localStorage.setItem(key, JSON.stringify(val));
  } catch {
    /* localStorage unavailable — feature degrades to session-only */
  }
}

export function DataTable<T>(props: DataTableProps<T>) {
  const { loading, error, rows } = props;
  if (error) return <div className="dt"><ErrorState what="these rows" error={error} /></div>;
  if (loading && rows.length === 0) return <div className="dt"><LoadingState rows={3} /></div>;
  return <DataTableInner {...props} />;
}

function DataTableInner<T>({
  id, columns: columnsIn, rows, rowKey, onRowClick, initialPageSize = 25, empty, toolbarRight,
  rowClassName, onCellSave, initialSort, minimal, exportTitle, exportNotes,
}: DataTableProps<T>) {
  // Every header (screen, sort / filter labels, CSV) in the bank's own names (Master Data → Nomenclature).
  const nomenclatureVersion = useNomenclature();
  // G3: a column keyed by a field the governed PII_MASKING_POLICY names (PAN, Aadhaar …) shows — and filters / exports —
  // the masked value for a reader without one of the policy's unmasked roles. Display only; nothing stored changes.
  const { roles: viewerRoles, actor: viewer, notify: appNotify } = useContext(AppContext);
  const pii = usePiiPolicy(viewer);
  const columns = useMemo(() => columnsIn.map((c) => {
    const base = { ...c, header: term(c.header) };
    const rule = piiRuleFor(pii.policy, c.key);
    if (!rule || isUnmasked(pii.policy, viewerRoles)) return base;
    const raw = (row: T) => (c.value ? c.value(row) : (row as any)?.[c.key]);
    const masked = (row: T) => maskValue(raw(row), rule, pii.policy.maskChar);
    return { ...base, render: (row: T) => <span className="mono" data-pii-masked={rule.kind}>{masked(row)}</span>, value: masked,
      title: `${c.title ? c.title + " · " : ""}${rule.label ?? rule.kind} masked (PII_MASKING_POLICY)` };
  }),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [columnsIn, nomenclatureVersion, pii.version, viewerRoles]);
  const colsKey = `helix.dt.${id}.cols`;
  const sizeKey = `helix.dt.${id}.size`;
  const viewsKey = `helix.dt.${id}.views`;

  const [keyword, setKeyword] = useState("");
  const [showFilters, setShowFilters] = useState(false);
  const [colFilters, setColFilters] = useState<Record<string, string>>({});
  // Seeded once from `initialSort`; the user's own sort / an applied saved view
  // then take over. Not persisted independently, so it never fights localStorage.
  const [sort, setSort] = useState<DtSort>(() => initialSort ?? null);
  const [hidden, setHidden] = useState<string[]>(() => dtLoad<string[]>(colsKey, []));
  const [pageSize, setPageSize] = useState<number>(() => dtLoad<number>(sizeKey, initialPageSize));
  const [page, setPage] = useState(0);
  const [views, setViews] = useState<DtView[]>(() => dtLoad<DtView[]>(viewsKey, []));
  const [menu, setMenu] = useState<null | "cols" | "views">(null);
  const [viewName, setViewName] = useState("");
  // Inline-edit state (inert unless a column is `editable` AND onCellSave is set).
  const [editing, setEditing] = useState<{ rowKey: string; colKey: string } | null>(null);
  const [editValue, setEditValue] = useState("");
  const [editError, setEditError] = useState<string | null>(null);
  const [editBusy, setEditBusy] = useState(false);
  const toolbarRef = useRef<HTMLDivElement>(null);
  const colsBtnRef = useRef<HTMLButtonElement>(null);
  const viewsBtnRef = useRef<HTMLButtonElement>(null);
  const menuRef = useRef<HTMLDivElement>(null);
  // Guards against a double-submit (Enter pressed twice, or blur racing a commit).
  const savingRef = useRef(false);

  useEffect(() => { dtStore(colsKey, hidden); }, [colsKey, hidden]);
  useEffect(() => { dtStore(sizeKey, pageSize); }, [sizeKey, pageSize]);
  useEffect(() => { dtStore(viewsKey, views); }, [viewsKey, views]);

  const colFiltersKey = JSON.stringify(colFilters);
  // Any change to the filtered/sorted shape returns to the first page.
  useEffect(() => { setPage(0); }, [keyword, colFiltersKey, pageSize, sort]);

  // Close an open menu on an outside click.
  useEffect(() => {
    if (!menu) return;
    const onDown = (e: MouseEvent) => {
      if (toolbarRef.current && !toolbarRef.current.contains(e.target as Node)) setMenu(null);
    };
    document.addEventListener("mousedown", onDown);
    return () => document.removeEventListener("mousedown", onDown);
  }, [menu]);

  // Keyboard operability for the column-chooser / saved-views menus: move focus into
  // the menu on open, close on Escape and return focus to the trigger that opened it.
  useEffect(() => {
    if (!menu) return;
    menuRef.current?.focus();
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        e.preventDefault();   // claimed: a host dialog (trapDialog) leaves itself open
        e.stopPropagation();
        const trigger = menu === "cols" ? colsBtnRef.current : viewsBtnRef.current;
        setMenu(null);
        trigger?.focus();
      }
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [menu]);

  const basis = useCallback((col: Col<T>, row: T): string | number => {
    if (col.value) return col.value(row);
    return defaultBasis((row as any)[col.key]);
  }, []);
  const basisStr = useCallback((col: Col<T>, row: T) => String(basis(col, row)), [basis]);

  // ---- inline cell editing ----
  const startEdit = useCallback((row: T, col: Col<T>, rk: string) => {
    if (savingRef.current) return;
    // Re-clicking the cell already being edited must not wipe the in-progress draft.
    if (editing && editing.rowKey === rk && editing.colKey === col.key) return;
    setEditValue(basisStr(col, row));
    setEditError(null);
    setEditing({ rowKey: rk, colKey: col.key });
  }, [basisStr, editing]);

  const cancelEdit = useCallback(() => {
    if (savingRef.current) return; // never tear down mid-commit
    setEditing(null);
    setEditError(null);
  }, []);

  const commitEdit = useCallback(async (row: T, col: Col<T>) => {
    if (savingRef.current || !onCellSave) return; // in-flight guard
    savingRef.current = true;
    setEditBusy(true);
    setEditError(null);
    try {
      await onCellSave(row, col.key, editValue);
      savingRef.current = false;
      setEditBusy(false);
      setEditing(null); // success → close the editor
    } catch (e: any) {
      // Reject → keep the editor open and surface the reason inline.
      savingRef.current = false;
      setEditBusy(false);
      setEditError(e && e.message ? String(e.message) : "Save failed");
    }
  }, [onCellSave, editValue]);

  const visibleCols = columns.filter((c) => !hidden.includes(c.key));

  // ---- sort / filter / pagination: TanStack Table (headless, ENG-07) under the same props, state and markup.
  // Every column's accessor is its basis (the column's `value`, so a PII-masked column sorts, filters and exports
  // masked); the keyword is the global filter over every filterable column (hidden ones included), the per-column
  // filters AND together, the tri-state sort is ours (asc → desc → none) and an `initialSort` key with no column
  // sorts on the raw row field through a hidden column.
  const tableColumns = useMemo<ColumnDef<T, string | number>[]>(() => {
    const defs: ColumnDef<T, string | number>[] = columns.map((c) => ({
      id: c.key, accessorFn: (row: T) => basis(c, row),
      enableSorting: c.sortable !== false, enableColumnFilter: c.filterable !== false, enableGlobalFilter: c.filterable !== false,
      sortingFn: dtSortingFn as SortingFn<T>, filterFn: dtIncludes as FilterFn<T>,
    }));
    if (sort && !columns.some((c) => c.key === sort.key)) {
      const k = sort.key;
      defs.push({ id: k, accessorFn: (row: T) => defaultBasis((row as any)[k]), enableGlobalFilter: false, enableColumnFilter: false,
        sortingFn: dtSortingFn as SortingFn<T> });
    }
    return defs;
  }, [columns, basis, sort]);
  const effSize = minimal || pageSize === 0 ? Number.MAX_SAFE_INTEGER : pageSize;
  const columnFilters = useMemo(() => Object.entries(colFilters).filter(([k, v]) => v.trim() !== "" && columns.some((c) => c.key === k))
    .map(([id, value]) => ({ id, value })),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [colFiltersKey, columns]);
  const sorting = useMemo(() => (sort ? [{ id: sort.key, desc: sort.dir === "desc" }] : []), [sort]);
  const pagination = useMemo(() => ({ pageIndex: page, pageSize: effSize }), [page, effSize]);
  const table = useReactTable<T>({
    data: rows, columns: tableColumns, getRowId: (row) => rowKey(row),
    state: { sorting, globalFilter: keyword.trim(), columnFilters, pagination },
    globalFilterFn: dtIncludes as FilterFn<T>,
    getColumnCanGlobalFilter: (col) => col.columnDef.enableGlobalFilter !== false,
    manualSorting: false, enableMultiSort: false, autoResetPageIndex: false,
    getCoreRowModel: getCoreRowModel(), getFilteredRowModel: getFilteredRowModel(),
    getSortedRowModel: getSortedRowModel(), getPaginationRowModel: getPaginationRowModel(),
  });
  const sortedRows = table.getPrePaginationRowModel().rows;
  const sorted = useMemo(() => sortedRows.map((r) => r.original), [sortedRows]);

  const total = sorted.length;
  const eff = minimal || pageSize === 0 ? (total || 1) : pageSize;
  const pageCount = Math.max(1, Math.ceil(total / eff));
  const safePage = Math.min(page, pageCount - 1);
  const start = safePage * eff;
  // TanStack's page; a page past the end (the list shrank before the reset effect ran) shows the last one, as before.
  const visible = safePage === page ? table.getRowModel().rows.map((r) => r.original) : sorted.slice(start, start + eff);

  const toggleSort = (col: Col<T>) => {
    if (col.sortable === false) return;
    setSort((s) => {
      if (!s || s.key !== col.key) return { key: col.key, dir: "asc" };
      if (s.dir === "asc") return { key: col.key, dir: "desc" };
      return null;
    });
  };

  const toggleColumn = (key: string) =>
    setHidden((prev) => (prev.includes(key) ? prev.filter((k) => k !== key) : [...prev, key]));

  const exportCsv = () => {
    const cols = visibleCols.filter((c) => c.csv !== false);
    const esc = (s: string) => {
      // Neutralise CSV/spreadsheet formula injection: a value whose first character is
      // =,+,-,@,tab or CR is interpreted as a formula by Excel/Sheets. Prefix a single
      // quote so the cell is rendered as inert text, then apply quote/comma escaping.
      const guarded = /^[=+\-@\t\r]/.test(s) ? "'" + s : s;
      return /[",\n]/.test(guarded) ? '"' + guarded.replace(/"/g, '""') + '"' : guarded;
    };
    const lines = [cols.map((c) => esc(c.header)).join(",")];
    for (const row of sorted) lines.push(cols.map((c) => esc(basisStr(c, row))).join(","));
    // Theme O: a right-to-left export starts with a UTF-8 BOM; the default-language file is byte-identical.
    const blob = new Blob([(isRtl() ? CSV_BOM : "") + lines.join("\n")], { type: "text/csv;charset=utf-8;" });
    const url = URL.createObjectURL(blob);
    const d = new Date();
    const stamp = `${d.getFullYear()}${String(d.getMonth() + 1).padStart(2, "0")}${String(d.getDate()).padStart(2, "0")}`;
    const a = document.createElement("a");
    a.href = url;
    a.download = `${id}-${stamp}.csv`;
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
    URL.revokeObjectURL(url);
  };

  // Theme M: Excel and print take EXACTLY the CSV's values — the visible exportable columns, their term() headers, the
  // basis value of each cell (masked where PII_MASKING_POLICY masks it), in the on-screen sort and filter.
  const exportTable = () => {
    const cols = visibleCols.filter((c) => c.csv !== false);
    const cell = (c: Col<T>, row: T): ExportCell => {
      const v = basis(c, row);
      return typeof v === "number" && Number.isFinite(v) ? v : String(v);
    };
    const notes = [...(exportNotes ?? [])];
    if (pii.policy && cols.some((c) => piiRuleFor(pii.policy, c.key)) && !isUnmasked(pii.policy, viewerRoles))
      notes.push("Personal data is masked as on screen (PII_MASKING_POLICY).");
    notes.push(`Exported by ${viewer || "an unnamed reader"} · ${sorted.length} rows, as filtered and sorted on screen.`);
    const rtl = isRtl() ? { rtl: { lang: activeLanguage()?.code ?? "ar" } } : {};
    return { title: exportTitle || id, headers: cols.map((c) => c.header), rows: sorted.map((row) => cols.map((c) => cell(c, row))), notes, ...rtl };
  };
  const exportXlsx = () => {
    const blob = new Blob([xlsxBytes(exportTable()) as BlobPart], { type: XLSX_MIME });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `${id}-${dayStamp()}.xlsx`;
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
    URL.revokeObjectURL(url);
  };
  const exportPrint = () => {
    printing.openHtmlWindow(printHtml(exportTable(), new Date().toISOString()),
      (m, err) => appNotify?.(m, err ? "err" : "ok"));
  };

  const saveView = () => {
    const name = viewName.trim();
    if (!name) return;
    const v: DtView = { name, keyword, colFilters, sort, hidden, pageSize };
    setViews((prev) => [...prev.filter((x) => x.name !== name), v]);
    setViewName("");
  };
  const applyView = (v: DtView) => {
    setKeyword(v.keyword || "");
    setColFilters(v.colFilters || {});
    setSort(v.sort ?? null);
    setHidden(v.hidden || []);
    setPageSize(v.pageSize ?? initialPageSize);
    setMenu(null);
  };
  const deleteView = (name: string) => setViews((prev) => prev.filter((x) => x.name !== name));

  const alignCls = (c: Col<T>) =>
    [c.align === "right" ? "num" : c.align === "center" ? "dt-center" : "", c.nowrap ? "nowrap" : ""]
      .filter(Boolean).join(" ");

  return (
    <div className={`dt${minimal ? " dt-minimal" : ""}`}>
      {!minimal && <div className="dt-toolbar" ref={toolbarRef}>
        <div className="dt-toolbar-left">
          <div className="dt-search">
            <span className="dt-search-ico" aria-hidden="true">⌕</span>
            <input
              className="dt-search-input" type="search" value={keyword}
              onChange={(e) => setKeyword(e.target.value)}
              placeholder="Search…" aria-label="Search table"
            />
          </div>
          <button className={`btn subtle dt-btn${showFilters ? " active" : ""}`}
            aria-pressed={showFilters} onClick={() => setShowFilters((s) => !s)}>Filters</button>

          <div className="dt-menu-wrap">
            <button ref={colsBtnRef} className="btn subtle dt-btn" aria-haspopup="true" aria-expanded={menu === "cols"}
              onClick={() => setMenu(menu === "cols" ? null : "cols")}>Columns</button>
            {menu === "cols" && (
              <div className="dt-menu" role="menu" aria-label="Show columns" tabIndex={-1} ref={menuRef}>
                <div className="dt-menu-title">Show columns</div>
                {columns.map((c) => (
                  <label key={c.key} className="dt-menu-check">
                    <input type="checkbox" checked={!hidden.includes(c.key)}
                      onChange={() => toggleColumn(c.key)} aria-label={`Toggle column ${c.header || c.key}`} />
                    <span>{c.header || c.key}</span>
                  </label>
                ))}
              </div>
            )}
          </div>

          <div className="dt-menu-wrap">
            <button ref={viewsBtnRef} className="btn subtle dt-btn" aria-haspopup="true" aria-expanded={menu === "views"}
              onClick={() => setMenu(menu === "views" ? null : "views")}>Views</button>
            {menu === "views" && (
              <div className="dt-menu" role="menu" aria-label="Saved views" tabIndex={-1} ref={menuRef}>
                <div className="dt-menu-title">Saved views</div>
                {views.length === 0 && <div className="dt-menu-empty">No saved views yet.</div>}
                {views.map((v) => (
                  <div key={v.name} className="dt-view-row">
                    <button className="dt-view-apply" onClick={() => applyView(v)}>{v.name}</button>
                    <button className="dt-view-del" aria-label={`Delete view ${v.name}`}
                      onClick={() => deleteView(v.name)}>×</button>
                  </div>
                ))}
                <div className="dt-view-save">
                  <input value={viewName} onChange={(e) => setViewName(e.target.value)}
                    placeholder="Name this view" aria-label="New view name"
                    onKeyDown={(e) => { if (e.key === "Enter") saveView(); }} />
                  <button className="btn subtle dt-btn" disabled={!viewName.trim()} onClick={saveView}>Save</button>
                </div>
              </div>
            )}
          </div>

          <button className="btn subtle dt-btn" onClick={exportCsv}>Export CSV</button>
          <button className="btn subtle dt-btn" data-export="xlsx" onClick={exportXlsx}>Export Excel</button>
          <button className="btn subtle dt-btn" data-export="print" onClick={exportPrint}>Print / PDF</button>
        </div>
        {toolbarRight && <div className="dt-toolbar-right">{toolbarRight}</div>}
      </div>}
      {minimal && toolbarRight && <div className="dt-toolbar"><div className="dt-toolbar-right">{toolbarRight}</div></div>}

      {rows.length === 0 ? (
        <div className="dt-empty">{empty ?? <div className="muted">No rows.</div>}</div>
      ) : (
        <>
          <div className="dt-table-wrap">
            {/* ui-contract: allow raw-table — this IS DataTable */}
            <table className="dt-table">
              <thead>
                <tr>
                  {visibleCols.map((c) => {
                    const sortable = c.sortable !== false;
                    const active = sort?.key === c.key;
                    const arrow = active ? (sort!.dir === "asc" ? "▲" : "▼") : "";
                    const ariaSort: React.AriaAttributes["aria-sort"] = !sortable
                      ? undefined
                      : active
                        ? (sort!.dir === "asc" ? "ascending" : "descending")
                        : "none";
                    return (
                      <th key={c.key} scope="col" aria-sort={ariaSort} title={c.title}
                        className={alignCls(c)} style={c.width ? { width: c.width } : undefined}>
                        {sortable ? (
                          <button className={`dt-sort${active ? " active" : ""}`}
                            onClick={() => toggleSort(c)} aria-label={`Sort by ${c.header}`}>
                            <span>{c.header}</span>
                            {arrow && <span className="dt-sort-arrow" aria-hidden="true">{arrow}</span>}
                          </button>
                        ) : <span>{c.header}</span>}
                      </th>
                    );
                  })}
                </tr>
                {showFilters && (
                  <tr className="dt-filter-row">
                    {visibleCols.map((c) => (
                      <th key={c.key} className={alignCls(c)}>
                        {c.filterable !== false && (
                          <input className="dt-filter-input" value={colFilters[c.key] || ""}
                            onChange={(e) => setColFilters((f) => ({ ...f, [c.key]: e.target.value }))}
                            placeholder="Filter" aria-label={`Filter ${c.header}`} />
                        )}
                      </th>
                    ))}
                  </tr>
                )}
              </thead>
              <tbody>
                {visible.map((row) => {
                  const k = rowKey(row);
                  const extraCls = rowClassName?.(row);
                  const trCls = [onRowClick ? "rowlink" : "", extraCls || ""].filter(Boolean).join(" ") || undefined;
                  return (
                    <tr key={k} className={trCls}
                      onClick={onRowClick ? () => onRowClick(row) : undefined}>
                      {visibleCols.map((c) => {
                        // Editing only engages when the column opts in AND the table has a save
                        // handler. Otherwise the cell is byte-identical to the original markup.
                        const cellEditable = !!(c.editable && onCellSave);
                        if (!cellEditable) {
                          return (
                            <td key={c.key} className={alignCls(c)} {...cellDir(c.align)}>
                              {c.render ? c.render(row) : defaultCell((row as any)[c.key])}
                            </td>
                          );
                        }
                        const isEditingCell = editing?.rowKey === k && editing?.colKey === c.key;
                        return (
                          <td key={c.key} className={[alignCls(c), "dt-cell-edit"].filter(Boolean).join(" ")}
                            onClick={(e) => { e.stopPropagation(); if (!isEditingCell) startEdit(row, c, k); }}>
                            {isEditingCell ? (
                              <span className={`dt-edit${editBusy ? " busy" : ""}${editError ? " has-error" : ""}`}>
                                <input
                                  className="dt-edit-input" autoFocus value={editValue} readOnly={editBusy}
                                  aria-label={`Edit ${c.header || c.key}`} aria-invalid={editError ? true : undefined}
                                  onClick={(e) => e.stopPropagation()}
                                  onChange={(e) => setEditValue(e.target.value)}
                                  onKeyDown={(e) => {
                                    if ((e.nativeEvent as any).isComposing) return; // don't commit mid-IME
                                    if (e.key === "Enter") { e.preventDefault(); commitEdit(row, c); }
                                    else if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); cancelEdit(); }
                                  }}
                                  onBlur={() => { if (!savingRef.current) cancelEdit(); }}
                                />
                                {editBusy && <span className="dt-edit-spin" aria-hidden="true" />}
                                {editError && <span className="dt-edit-err" role="alert">{editError}</span>}
                              </span>
                            ) : (
                              <span className="dt-edit-trigger" role="button" tabIndex={0}
                                aria-label={`Edit ${c.header || c.key}`} title="Click to edit"
                                onKeyDown={(e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); startEdit(row, c, k); } }}>
                                {c.render ? c.render(row) : defaultCell((row as any)[c.key])}
                                <span className="dt-edit-pencil" aria-hidden="true">✎</span>
                              </span>
                            )}
                          </td>
                        );
                      })}
                    </tr>
                  );
                })}
                {visible.length === 0 && (
                  <tr><td colSpan={Math.max(1, visibleCols.length)} className="muted dt-no-match">
                    No rows match the current filters.
                  </td></tr>
                )}
              </tbody>
            </table>
          </div>

          {!minimal && <div className="dt-footer">
            <label className="dt-pagesize">
              <span>Rows</span>
              {/* ui-contract: allow raw-select — DataTable's own page-size control */}
              <select value={pageSize} onChange={(e) => setPageSize(Number(e.target.value))} aria-label="Rows per page">
                <option value={10}>10</option>
                <option value={25}>25</option>
                <option value={50}>50</option>
                <option value={100}>100</option>
                <option value={0}>All</option>
              </select>
            </label>
            <div className="dt-footer-right">
              <span className="dt-range">
                {total === 0 ? "0" : `${start + 1}–${Math.min(start + eff, total)}`} of {total}
              </span>
              <button className="btn subtle dt-btn" aria-label="Previous page"
                disabled={safePage <= 0} onClick={() => setPage(Math.max(0, safePage - 1))}>Prev</button>
              <button className="btn subtle dt-btn" aria-label="Next page"
                disabled={safePage >= pageCount - 1} onClick={() => setPage(Math.min(pageCount - 1, safePage + 1))}>Next</button>
            </div>
          </div>}
        </>
      )}
    </div>
  );
}

/* ---- dialog focus management for the shell's non-dialog overlays (the mobile drawer). The dialogs themselves —
   QuickCreate, Modal and the command palette — sit on DialogShell (Radix Dialog) below. ----
   A stack keeps nested dialogs honest: only the TOPMOST traps Tab and answers Escape. Listeners
   sit in the bubble phase on window, after React's root handlers and any document listener, so a
   popup inside the dialog that claims Escape (preventDefault / stopPropagation) closes alone.
   Initial focus goes to the first enabled field in the body, never the × close button. */
const dialogStack: HTMLElement[] = [];
const DIALOG_FOCUSABLE = 'input, select, textarea, button, [href], [tabindex]:not([tabindex="-1"])';
const TRAP_FIRST_FIELD =
  '.qc-body input:not([disabled]):not([type="hidden"]), .qc-body textarea:not([disabled]), .qc-body select:not([disabled])';
export function trapDialog(
  dlg: HTMLElement | null,
  onEscape: () => void,
  opts: { restoreFocus?: boolean; initial?: HTMLElement | null } = {},
): () => void {
  if (!dlg) return () => {};
  const opener = document.activeElement instanceof HTMLElement ? document.activeElement : null;
  dialogStack.push(dlg);
  const focusables = () =>
    Array.from(dlg.querySelectorAll<HTMLElement>(DIALOG_FOCUSABLE))
      .filter((el) => !el.hasAttribute("disabled") && el.getClientRects().length > 0);
  const start = opts.initial ?? dlg.querySelector<HTMLElement>(TRAP_FIRST_FIELD) ?? focusables()[0];
  start?.focus({ preventScroll: true });
  const onKey = (e: KeyboardEvent) => {
    if (dialogStack[dialogStack.length - 1] !== dlg) return;
    if (e.key === "Escape") {
      if (e.defaultPrevented) return;
      e.preventDefault();
      onEscape();
      return;
    }
    if (e.key === "Tab") {
      const els = focusables();
      if (els.length === 0) { e.preventDefault(); return; }
      const first = els[0], last = els[els.length - 1];
      const a = document.activeElement;
      if (!a || !dlg.contains(a)) { e.preventDefault(); (e.shiftKey ? last : first).focus(); }
      else if (e.shiftKey && a === first) { e.preventDefault(); last.focus(); }
      else if (!e.shiftKey && a === last) { e.preventDefault(); first.focus(); }
    }
  };
  window.addEventListener("keydown", onKey);
  return () => {
    window.removeEventListener("keydown", onKey);
    const i = dialogStack.lastIndexOf(dlg);
    if (i >= 0) dialogStack.splice(i, 1);
    if (opts.restoreFocus && opener && opener !== document.body && opener.isConnected) {
      opener.focus({ preventScroll: true });
    }
  };
}

/* ============================================================================
   DialogShell — the ONE modal dialog under Modal, QuickCreate and the command palette (ENG-07): Radix Dialog does
   the focus trap (Tab / Shift-Tab loop inside), the outside-pointer dismissal, aria-hidden on the rest of the page
   and the scroll lock. The rules on top (docs/UI-CONTRACT.md §7.7):
   - initial focus goes to `initialFocus`, else the first enabled field in the body, never the × button;
   - Escape closes the TOPMOST dialog only after the key has bubbled: a popup inside it that claims Escape
     (preventDefault or stopPropagation — the DatePicker, a DataTable menu, an inline cell editor) closes alone;
   - while `canDismiss()` is false — a confirm action in flight (a `[aria-busy="true"]` control inside it) or a
     dialog declared not dismissable — Escape, the scrim and × do nothing;
   - on close, focus returns to `restoreTo` (else the element focused when it opened).
   Rendered in place (no portal), so the classes, roles and DOM position the suites read are unchanged.
   ============================================================================ */
const DIALOG_FIRST_FIELD =
  '.qc-body input:not([disabled]):not([type="hidden"]), .qc-body textarea:not([disabled]), .qc-body select:not([disabled])';
export function DialogShell({
  scrimClassName, className, title, titleHidden, described, ariaLabel, onDismiss, canDismiss, initialFocus, restoreTo,
  contentRef, onKeyDown, children, dataAttrs,
}: {
  scrimClassName: string;
  className: string;
  /** The dialog's name (Radix Dialog.Title). With titleHidden it is announced but not shown. */
  title: React.ReactNode;
  titleHidden?: boolean;
  /** A Dialog.Description is rendered inside (else aria-describedby is left off). */
  described?: boolean;
  ariaLabel?: string;
  onDismiss: () => void;
  canDismiss: () => boolean;
  initialFocus?: () => HTMLElement | null | undefined;
  restoreTo?: () => HTMLElement | null | undefined;
  contentRef?: React.RefObject<HTMLDivElement>;
  onKeyDown?: React.KeyboardEventHandler<HTMLDivElement>;
  children: React.ReactNode;
  dataAttrs?: Record<string, string | undefined>;
}) {
  const ownRef = useRef<HTMLDivElement>(null);
  const ref = contentRef ?? ownRef;
  const opener = useRef<HTMLElement | null>(null);
  if (opener.current === null && typeof document !== "undefined") {
    const a = document.activeElement;
    opener.current = a instanceof HTMLElement && a !== document.body ? a : null;
  }
  const dismissRef = useRef(onDismiss);
  dismissRef.current = onDismiss;
  const canRef = useRef(canDismiss);
  canRef.current = canDismiss;
  const onEscapeKeyDown = (e: KeyboardEvent) => {
    // Radix sees Escape in the capture phase, before anything inside the dialog. Its own dismissal is stopped here;
    // the dialog closes only if, once the key has bubbled to window, nothing inside claimed it.
    e.preventDefault();
    let claimed = false;
    const original = Event.prototype.preventDefault;
    try {
      Object.defineProperty(e, "preventDefault", { configurable: true, value() { claimed = true; original.call(e); } });
    } catch { /* a frozen event: stopPropagation still counts as a claim */ }
    const settle = (k: KeyboardEvent) => {
      if (k !== e) return;
      window.removeEventListener("keydown", settle);
      if (!claimed && canRef.current()) dismissRef.current();
    };
    window.addEventListener("keydown", settle);
    window.setTimeout(() => window.removeEventListener("keydown", settle), 0);
  };
  const guardOutside = (e: Event) => { if (!canRef.current()) e.preventDefault(); };
  return (
    <RDialog.Root open modal onOpenChange={(o) => { if (!o && canRef.current()) dismissRef.current(); }}>
      <RDialog.Overlay className={scrimClassName}>
        <RDialog.Content
          ref={ref} className={className} aria-modal="true" aria-label={ariaLabel}
          {...(described ? {} : { "aria-describedby": undefined })} onKeyDown={onKeyDown} {...dataAttrs}
          onEscapeKeyDown={onEscapeKeyDown}
          onPointerDownOutside={guardOutside} onInteractOutside={guardOutside}
          onOpenAutoFocus={(e) => {
            e.preventDefault();
            const el = ref.current;
            const start = initialFocus?.() ?? el?.querySelector<HTMLElement>(DIALOG_FIRST_FIELD)
              ?? el?.querySelector<HTMLElement>('input, select, textarea, button:not(.qc-close), [href], [tabindex]:not([tabindex="-1"])')
              ?? el;
            start?.focus({ preventScroll: true });
          }}
          onCloseAutoFocus={(e) => {
            e.preventDefault();
            const back = restoreTo?.() ?? opener.current;
            if (back && back.isConnected) back.focus({ preventScroll: true });
          }}>
          {titleHidden ? <RDialog.Title className="sr-only">{title}</RDialog.Title> : null}
          {children}
        </RDialog.Content>
      </RDialog.Overlay>
    </RDialog.Root>
  );
}
/**
 * A dialog is busy while an ACTION inside it is: a button that is busy (`<Button busy>` renders aria-busy="true" on its
 * <button>). A loading skeleton (LoadingState, a DataTable still reading) is aria-busy too, but it is a read, not an
 * action, and must not lock the dialog open.
 */
const hasBusyControl = (el: HTMLElement | null) => !!el?.querySelector('button[aria-busy="true"]');

/* ============================================================================
   QuickCreate — a reusable "＋ Quick create" modal (gap #52). A compact,
   config-driven form rendered inside a focus-trapped, Escape-dismissable dialog.
   Each row reuses Field (hint / required / error slots) so inline validation and
   accessibility come for free. Adopted on list screens (Counterparties, Deals) as
   a fast create path that sits ALONGSIDE — never replaces — the full create forms.
   a11y: role="dialog" + aria-modal + aria-labelledby; focus moves in on open,
   is trapped while open, and is restored to the trigger on close.
   ============================================================================ */

export type QuickField = {
  name: string;
  label: string;
  /** Control type; defaults to "text". */
  type?: "text" | "number" | "select" | "textarea";
  required?: boolean;
  hint?: string;
  placeholder?: string;
  /** Options for a "select" field. */
  options?: { value: string; label: string }[];
};

export function QuickCreate({
  buttonLabel = "＋ Quick create",
  buttonKind = "ghost",
  title,
  sub,
  fields,
  submitLabel = "Create",
  onSubmit,
}: {
  buttonLabel?: React.ReactNode;
  buttonKind?: string;
  title: string;
  sub?: string;
  fields: QuickField[];
  submitLabel?: string;
  /** Resolve to close the modal; reject (Error) to keep it open and show the reason. */
  onSubmit: (values: Record<string, string>) => Promise<void>;
}) {
  const [open, setOpen] = useState(false);
  const [values, setValues] = useState<Record<string, string>>({});
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState(false);
  const dialogRef = useRef<HTMLDivElement>(null);
  const triggerRef = useRef<HTMLButtonElement>(null);
  const busyRef = useRef(false);
  busyRef.current = busy;

  const seed = useCallback(() => {
    const init: Record<string, string> = {};
    for (const f of fields) init[f.name] = f.type === "select" ? (f.options?.[0]?.value ?? "") : "";
    setValues(init);
    setErrors({});
  }, [fields]);

  const openModal = () => { seed(); setBusy(false); setOpen(true); };
  const close = useCallback(() => {
    setOpen(false);
    setBusy(false);
  }, []);
  // Escape / the scrim / × while the create is in flight do nothing: a busy action keeps its dialog open.
  const dismiss = useCallback(() => { if (!busyRef.current) close(); }, [close]);

  const validate = (): boolean => {
    const errs: Record<string, string> = {};
    for (const f of fields) {
      const v = (values[f.name] ?? "").trim();
      if (f.required && !v) errs[f.name] = `${term(f.label)} is required`;
      else if (f.type === "number" && v && Number.isNaN(Number(v))) errs[f.name] = "Enter a valid number";
    }
    setErrors(errs);
    return Object.keys(errs).length === 0;
  };

  const submit = async () => {
    if (busy) return;
    if (!validate()) return;
    setBusy(true);
    try {
      await onSubmit(values);
      close();
    } catch (e: any) {
      // Keep the modal open; surface the server / caller message against the form.
      setErrors((prev) => ({ ...prev, _form: e?.message ? String(e.message) : "Create failed" }));
      setBusy(false);
    }
  };

  const setVal = (name: string, v: string) => setValues((prev) => ({ ...prev, [name]: v }));

  return (
    <>
      <button ref={triggerRef} type="button" className={`btn ${buttonKind}`} onClick={openModal}>{buttonLabel}</button>
      {open && (
        <DialogShell scrimClassName="qc-scrim" className="qc-modal" title={title} contentRef={dialogRef}
          described={!!sub} onDismiss={dismiss} canDismiss={() => !busyRef.current}
          restoreTo={() => triggerRef.current} dataAttrs={{ "data-busy": busy ? "true" : undefined }}>
            <div className="qc-head">
              <div>
                <RDialog.Title asChild><h3>{title}</h3></RDialog.Title>
                {sub && <RDialog.Description asChild><div className="sub">{sub}</div></RDialog.Description>}
              </div>
              <button className="qc-close" type="button" aria-label="Close" onClick={dismiss} disabled={busy}>×</button>
            </div>
            <div className="qc-body">
              {fields.map((f) => {
                const err = errors[f.name] || null;
                const shared = {
                  value: values[f.name] ?? "",
                  onChange: (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement | HTMLTextAreaElement>) =>
                    setVal(f.name, e.target.value),
                  placeholder: f.placeholder,
                };
                return (
                  <Field key={f.name} label={f.label} required={f.required} hint={f.hint} error={err}>
                    {f.type === "select" ? (
                      // ui-contract: allow raw-select — QuickCreate's spread props need the native element
                      <select {...shared}>
                        {(f.options ?? []).map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
                      </select>
                    ) : f.type === "textarea" ? (
                      <textarea rows={3} {...shared} />
                    ) : (
                      <input type={f.type === "number" ? "number" : "text"} {...shared} />
                    )}
                  </Field>
                );
              })}
              {errors._form && <div className="alert err" role="alert">{errors._form}</div>}
            </div>
            <div className="qc-foot">
              <Button kind="subtle" onClick={dismiss} disabled={busy}>Cancel</Button>
              <Button onClick={submit} busy={busy}>{submitLabel}</Button>
            </div>
        </DialogShell>
      )}
    </>
  );
}

/* ============================================================================
   Modal — a reusable centered dialog (focus-trapped, Escape-dismissable). Reuses
   the QuickCreate chrome (.qc-scrim/.qc-modal/.qc-head/.qc-body/.qc-foot). Unlike
   QuickCreate it renders arbitrary children (used for the full New-counterparty
   form, which carries risk-flag checkboxes QuickCreate can't express) and is
   externally-controlled via onClose. `wide` widens it for richer forms.
   ============================================================================ */
export function Modal({ title, sub, onClose, wide, children, footer, dismissable = true, busy }: {
  title: React.ReactNode;
  sub?: React.ReactNode;
  onClose: () => void;
  wide?: boolean;
  children: React.ReactNode;
  footer?: React.ReactNode;
  /** false: no ×, and neither Escape nor a click outside closes it (the footer's actions are the only way out). */
  dismissable?: boolean;
  /**
   * An action of this dialog is in flight: Escape, the scrim and × do nothing until it settles. Also true on its own
   * while any control inside is busy (`<Button busy>` renders aria-busy="true"), so a caller's busy footer button keeps
   * the dialog open without passing this.
   */
  busy?: boolean;
}) {
  const dialogRef = useRef<HTMLDivElement>(null);
  // The callback lives in a ref: callers pass inline arrows (ConfirmDialog's onClose={() => onDone(null)}).
  const onCloseRef = useRef(onClose);
  onCloseRef.current = onClose;
  // A busy control inside (a caller's <Button busy>) makes the dialog busy too: watched, so × shows it disabled.
  const [innerBusy, setInnerBusy] = useState(false);
  useEffect(() => {
    const el = dialogRef.current;
    if (!el || typeof MutationObserver === "undefined") return;
    const read = () => setInnerBusy(hasBusyControl(el));
    read();
    const mo = new MutationObserver(read);
    mo.observe(el, { subtree: true, childList: true, attributes: true, attributeFilter: ["aria-busy"] });
    return () => mo.disconnect();
  }, []);
  const isBusy = !!busy || innerBusy;
  const canDismiss = () => dismissable && !busy && !hasBusyControl(dialogRef.current);
  const canRef = useRef(canDismiss);
  canRef.current = canDismiss;
  return (
    <DialogShell scrimClassName="qc-scrim" className={`qc-modal${wide ? " wide" : ""}`} title={title} contentRef={dialogRef}
      described={!!sub} onDismiss={() => onCloseRef.current()} canDismiss={() => canRef.current()}
      dataAttrs={{ "data-busy": isBusy ? "true" : undefined }}>
        <div className="qc-head">
          <div>
            <RDialog.Title asChild><h3>{title}</h3></RDialog.Title>
            {sub && <RDialog.Description asChild><div className="sub">{sub}</div></RDialog.Description>}
          </div>
          {dismissable && <button className="qc-close" type="button" aria-label="Close" disabled={isBusy}
            onClick={() => { if (canRef.current()) onCloseRef.current(); }}>×</button>}
        </div>
        <div className="qc-body">{children}</div>
        {footer && <div className="qc-foot">{footer}</div>}
    </DialogShell>
  );
}

/* ============================================================================
   Tabs — a lightweight, a11y-correct tab strip (role=tablist/tab, aria-selected,
   roving tabIndex). Reuses the .chip-row/.chip-toggle pill idiom so no new visual
   language is introduced. Used to break a busy detail screen into workflow steps.
   ============================================================================ */
export function Tabs({ tabs, active, onChange }: {
  tabs: { key: string; label: React.ReactNode }[];
  active: string;
  onChange: (key: string) => void;
}) {
  const listRef = useRef<HTMLDivElement>(null);
  // Roving tabIndex needs the WAI-ARIA arrow keys, or the inactive tabs are unreachable from the
  // keyboard: ←/→ move with wrap-around, Home/End jump to the ends; each move selects and focuses.
  const onKeyDown = (e: React.KeyboardEvent<HTMLDivElement>) => {
    if (tabs.length === 0) return;
    const i = tabs.findIndex((t) => t.key === active);
    let n = -1;
    if (e.key === "ArrowRight") n = i < 0 ? 0 : (i + 1) % tabs.length;
    else if (e.key === "ArrowLeft") n = i < 0 ? tabs.length - 1 : (i - 1 + tabs.length) % tabs.length;
    else if (e.key === "Home") n = 0;
    else if (e.key === "End") n = tabs.length - 1;
    if (n < 0) return;
    e.preventDefault();
    onChange(tabs[n].key);
    const idx = n;
    requestAnimationFrame(() => listRef.current?.querySelectorAll<HTMLElement>('[role="tab"]')[idx]?.focus());
  };
  return (
    <div className="chip-row tabs" role="tablist" aria-label="Sections" ref={listRef} onKeyDown={onKeyDown}>
      {tabs.map((t) => (
        <button
          key={t.key} type="button" role="tab" id={`tab-${t.key}`}
          aria-selected={active === t.key} aria-controls={`tabpanel-${t.key}`}
          tabIndex={active === t.key ? 0 : -1}
          className={`chip-toggle${active === t.key ? " on" : ""}`}
          onClick={() => onChange(t.key)}
        >{termNode(t.label)}</button>
      ))}
    </div>
  );
}

/**
 * The record-scoped pair of contract §2.4 — "This deal" | "All open (n)" — in one place so the labels
 * cannot drift. `count` is the inbox's open-record count, or null / undefined while it is unknown (no
 * number is shown). `inboxKey` is the inbox tab's key (default "all").
 */
export function DealInboxTabs<K extends string = "all">({ active, onChange, count, inboxKey }: {
  active: "deal" | K; onChange: (key: "deal" | K) => void; count?: number | null; inboxKey?: K;
}) {
  const key = (inboxKey ?? "all") as K;
  return (
    <Tabs active={active} onChange={(k) => onChange(k as "deal" | K)}
      tabs={[{ key: "deal", label: "This deal" }, { key, label: `All open${count != null ? ` (${count})` : ""}` }]} />
  );
}

/** Turn an enum/token like RATING_APPROVAL into "Rating approval" for display. */
export function humanize(s?: string | null): string {
  if (!s) return "";
  const t = String(s).replace(/[_-]+/g, " ").trim().toLowerCase();
  return t ? t.charAt(0).toUpperCase() + t.slice(1) : "";
}

/** A small "SIMULATED" marker for stand-in / dummy-integration data (no live external call). */
export function SimChip({ label = "SIMULATED", title }: { label?: string; title?: string }) {
  return (
    <span className="sim-chip" title={title || "Simulated / demo data — no live external system is called. A real feed replaces this at deployment."}>
      ◑ {label}
    </span>
  );
}

/**
 * A compact info affordance — collapses a verbose on-screen blurb behind an ⓘ button that reveals
 * the full text on HOVER or CLICK (click pins it open; Escape / outside-click / re-click closes).
 * Replaces heavy inline header/hero copy without truncating it (native `title=` clipped long
 * strings and never wrapped). `title` gives the popover an optional heading; `align="right"` flips
 * the popover to open leftward for dots that sit near the right screen edge.
 */
export function InfoDot({ text, title, align = "left" }: { text: React.ReactNode; title?: string; align?: "left" | "right" }) {
  // pinned = opened by a click (stays until Escape / outside click / re-click); hovered = transient.
  const [pinned, setPinned] = useState(false);
  const [hovered, setHovered] = useState(false);
  const open = pinned || hovered;
  const popId = useId();
  const wrapRef = useRef<HTMLSpanElement>(null);
  const btnRef = useRef<HTMLButtonElement>(null);
  const popRef = useRef<HTMLSpanElement>(null);
  // Viewport-clamped fixed position. A CLOSED popover is display:none (it no longer takes part in
  // layout — the hidden popover was what widened 69 of 74 routes on a phone); an OPEN one is
  // measured and flipped / clamped so it never leaves the viewport.
  const [pos, setPos] = useState<{ top: number; left: number } | null>(null);
  useEffect(() => {
    if (!pinned) return;
    const onDoc = (e: MouseEvent) => {
      if (wrapRef.current && !wrapRef.current.contains(e.target as Node)) setPinned(false);
    };
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") { e.preventDefault(); setPinned(false); setHovered(false); } };
    document.addEventListener("mousedown", onDoc);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", onDoc);
      document.removeEventListener("keydown", onKey);
    };
  }, [pinned]);
  useLayoutEffect(() => {
    if (!open) { setPos(null); return; }
    const place = () => {
      const b = btnRef.current?.getBoundingClientRect();
      const p = popRef.current;
      if (!b || !p) return;
      const gutter = 8;
      const w = p.offsetWidth, h = p.offsetHeight;
      const vw = window.innerWidth, vh = window.innerHeight;
      let left = align === "right" ? b.right - w : b.left;
      left = Math.max(gutter, Math.min(left, vw - w - gutter));
      let top = b.bottom + 7;
      if (top + h > vh - gutter && b.top - h - 7 >= gutter) top = b.top - h - 7;
      setPos({ top, left });
    };
    place();
    window.addEventListener("resize", place);
    window.addEventListener("scroll", place, true);
    return () => { window.removeEventListener("resize", place); window.removeEventListener("scroll", place, true); };
  }, [open, align]);
  return (
    <span className="info-dot-wrap" ref={wrapRef}
      onMouseEnter={() => setHovered(true)} onMouseLeave={() => setHovered(false)}>
      <button
        ref={btnRef}
        type="button"
        className="info-dot"
        aria-label={title ? `${title} — more information` : "More information"}
        aria-expanded={open}
        aria-describedby={popId}
        onClick={(e) => { e.stopPropagation(); setPinned((o) => !o); }}
        onFocus={() => setHovered(true)}
        onBlur={() => setHovered(false)}
      >
        ⓘ
      </button>
      <span id={popId} ref={popRef} role="note"
        className={"info-dot-pop" + (open ? " open" : "") + (align === "right" ? " right" : "")}
        // ui-contract: allow inline-style — computed viewport-clamped geometry
        style={open ? (pos ? { position: "fixed", top: pos.top, left: pos.left } : { position: "fixed", visibility: "hidden", top: 0, left: 0 }) : undefined}>
        {title && <b className="info-dot-pop-title">{title}</b>}
        {text}
      </span>
    </span>
  );
}

/* ============================================================================
   RichText + MarkdownView (gap #58) — an XSS-safe, dependency-free rich-text
   field for free-text / clause / notes inputs. To stay CSP- and XSS-safe with
   NO external library it is a lightweight MARKDOWN editor: a small toolbar
   (bold · italic · bullet · numbered · link) that edits and STORES a markdown
   string (the same string flows through the existing API calls — no backend
   change), paired with `MarkdownView`, a strict-whitelist renderer.

   MarkdownView NEVER uses dangerouslySetInnerHTML: it parses markdown into React
   elements from a fixed whitelist (p, strong, em, ul/ol/li, a[href], br). React
   escapes all text content, and hrefs are scheme-checked, so injected HTML or
   javascript:/data: URLs can never execute.
   ============================================================================ */

/** Allow only http(s)/mailto and site-relative (#, /) hrefs. Returns null for
 *  anything else (javascript:, data:, vbscript:, …) so the link degrades to text. */
export function sanitizeHref(href: string): string | null {
  const t = (href || "").trim();
  if (!t) return null;
  if (/^(https?:|mailto:)/i.test(t)) return t;
  if (/^[/#]/.test(t)) return t;
  return null;
}

/** Render inline markdown (**bold**, *italic*, [text](href)) to escaped React nodes. */
function renderInline(text: string, keyPrefix: string): React.ReactNode[] {
  const nodes: React.ReactNode[] = [];
  const re = /(\*\*([^*]+)\*\*)|(\*([^*]+)\*)|(\[([^\]]+)\]\(([^)\s]+)\))/;
  let rest = text;
  let k = 0;
  while (rest.length) {
    const m = re.exec(rest);
    if (!m) { nodes.push(rest); break; }
    if (m.index > 0) nodes.push(rest.slice(0, m.index));
    if (m[1]) {
      nodes.push(<strong key={`${keyPrefix}-b${k}`}>{renderInline(m[2], `${keyPrefix}-b${k}i`)}</strong>);
    } else if (m[3]) {
      nodes.push(<em key={`${keyPrefix}-i${k}`}>{renderInline(m[4], `${keyPrefix}-i${k}i`)}</em>);
    } else {
      const href = sanitizeHref(m[7]);
      if (href) {
        nodes.push(
          <a key={`${keyPrefix}-l${k}`} href={href} target="_blank" rel="noopener noreferrer">{m[6]}</a>,
        );
      } else {
        nodes.push(m[6]); // unsafe scheme → render the link text only, inert
      }
    }
    k += 1;
    rest = rest.slice(m.index + m[0].length);
  }
  return nodes;
}

/** Strict-whitelist markdown renderer. Safe by construction (no raw HTML). */
export function MarkdownView({ md, className, empty }: {
  md?: string | null; className?: string; empty?: React.ReactNode;
}) {
  const text = (md ?? "").replace(/\r\n/g, "\n");
  if (!text.trim()) {
    return <div className={`md-view${className ? " " + className : ""}`}>{empty ?? <span className="muted">—</span>}</div>;
  }
  const lines = text.split("\n");
  const isUl = (l: string) => /^\s*[-*]\s+/.test(l);
  const isOl = (l: string) => /^\s*\d+\.\s+/.test(l);
  const blocks: React.ReactNode[] = [];
  let i = 0;
  let b = 0;
  while (i < lines.length) {
    const line = lines[i];
    if (!line.trim()) { i += 1; continue; }
    if (isUl(line)) {
      const items: string[] = [];
      while (i < lines.length && isUl(lines[i])) { items.push(lines[i].replace(/^\s*[-*]\s+/, "")); i += 1; }
      blocks.push(<ul key={`b${b}`}>{items.map((it, j) => <li key={j}>{renderInline(it, `b${b}-${j}`)}</li>)}</ul>);
    } else if (isOl(line)) {
      const items: string[] = [];
      while (i < lines.length && isOl(lines[i])) { items.push(lines[i].replace(/^\s*\d+\.\s+/, "")); i += 1; }
      blocks.push(<ol key={`b${b}`}>{items.map((it, j) => <li key={j}>{renderInline(it, `b${b}-${j}`)}</li>)}</ol>);
    } else {
      const para: string[] = [];
      while (i < lines.length && lines[i].trim() && !isUl(lines[i]) && !isOl(lines[i])) { para.push(lines[i]); i += 1; }
      const inner: React.ReactNode[] = [];
      para.forEach((p, j) => {
        if (j > 0) inner.push(<br key={`br${b}-${j}`} />);
        inner.push(...renderInline(p, `p${b}-${j}`));
      });
      blocks.push(<p key={`b${b}`}>{inner}</p>);
    }
    b += 1;
  }
  return <div className={`md-view${className ? " " + className : ""}`}>{blocks}</div>;
}

/** Controlled markdown editor with a small formatting toolbar and a Preview toggle. */
export function RichText({
  value, onChange, rows = 5, placeholder, id, ariaLabel, disabled,
}: {
  value: string;
  onChange: (v: string) => void;
  rows?: number;
  placeholder?: string;
  id?: string;
  ariaLabel?: string;
  disabled?: boolean;
}) {
  const taRef = useRef<HTMLTextAreaElement>(null);
  const [preview, setPreview] = useState(false);
  const confirm = useConfirm();

  const surround = (before: string, after: string, ph: string) => {
    const ta = taRef.current;
    if (!ta) return;
    const start = ta.selectionStart ?? value.length;
    const end = ta.selectionEnd ?? value.length;
    const sel = value.slice(start, end) || ph;
    const next = value.slice(0, start) + before + sel + after + value.slice(end);
    onChange(next);
    requestAnimationFrame(() => {
      ta.focus();
      ta.selectionStart = start + before.length;
      ta.selectionEnd = start + before.length + sel.length;
    });
  };

  const prefixLines = (make: (i: number) => string) => {
    const ta = taRef.current;
    if (!ta) return;
    const start = ta.selectionStart ?? 0;
    const end = ta.selectionEnd ?? 0;
    const lineStart = value.lastIndexOf("\n", start - 1) + 1;
    const nl = value.indexOf("\n", end);
    const lineEnd = nl === -1 ? value.length : nl;
    const block = value.slice(lineStart, lineEnd) || "";
    const rebuilt = block.split("\n").map((l, idx) => make(idx) + l).join("\n");
    const next = value.slice(0, lineStart) + rebuilt + value.slice(lineEnd);
    onChange(next);
    requestAnimationFrame(() => {
      ta.focus();
      ta.selectionStart = lineStart;
      ta.selectionEnd = lineStart + rebuilt.length;
    });
  };

  // The link URL is captured in the shared confirm dialog (no window.prompt — contract DoD 6).
  // Only https is accepted here; the selection is restored after the dialog closes.
  const insertLink = async () => {
    const ta = taRef.current;
    const sel = ta ? { start: ta.selectionStart ?? value.length, end: ta.selectionEnd ?? value.length } : null;
    const res = await confirm({
      title: "Insert link",
      confirmLabel: "Insert link",
      fields: [{
        name: "url", label: "Link URL", kind: "text", required: true, placeholder: "https://…",
        validate: (v) => (/^https:\/\/\S+$/i.test(String(v ?? "").trim()) && sanitizeHref(String(v).trim())
          ? null : "Enter an https:// link"),
      }],
    });
    if (!res) return;
    const href = sanitizeHref(String(res.url).trim());
    if (!href) return;
    if (ta && sel) { ta.selectionStart = sel.start; ta.selectionEnd = sel.end; }
    surround("[", `](${href})`, "link text");
  };

  const TbBtn = ({ label, title, onClick }: { label: React.ReactNode; title: string; onClick: () => void }) => (
    <button type="button" className="rt-tb-btn" title={title} aria-label={title}
      disabled={disabled || preview} onMouseDown={(e) => e.preventDefault()} onClick={onClick}>
      {label}
    </button>
  );

  return (
    <div className={`rt${disabled ? " disabled" : ""}`}>
      <div className="rt-toolbar" role="toolbar" aria-label="Text formatting">
        <TbBtn label={<b>B</b>} title="Bold" onClick={() => surround("**", "**", "bold text")} />
        <TbBtn label={<i>I</i>} title="Italic" onClick={() => surround("*", "*", "italic text")} />
        <TbBtn label="• List" title="Bullet list" onClick={() => prefixLines(() => "- ")} />
        <TbBtn label="1. List" title="Numbered list" onClick={() => prefixLines((i) => `${i + 1}. `)} />
        <TbBtn label="Link" title="Insert link" onClick={insertLink} />
        <span className="rt-tb-spacer" />
        <button type="button" className={`rt-tb-btn rt-tb-toggle${preview ? " active" : ""}`}
          aria-pressed={preview} onClick={() => setPreview((p) => !p)}>
          {preview ? "Write" : "Preview"}
        </button>
      </div>
      {preview ? (
        <div className="rt-preview"><MarkdownView md={value} empty={<span className="muted">Nothing to preview.</span>} /></div>
      ) : (
        <textarea
          ref={taRef} id={id} className="rt-textarea mono" rows={rows} value={value}
          placeholder={placeholder} aria-label={ariaLabel} disabled={disabled}
          onChange={(e) => onChange(e.target.value)}
        />
      )}
      <div className="rt-hint">Markdown — **bold**, *italic*, - lists, [links](https://…). Stored as text.</div>
    </div>
  );
}

/* ============================================================================
   Select + CodeSelect — shared dropdowns with two governed conveniences:
   (1) AUTO-SINGLE: when exactly one option is available (e.g. a conditional
       dropdown has narrowed to one), it is auto-selected so the user never has
       to open a one-item list.
   (2) MASTER DEFAULT (CodeSelect only): when the field is empty, pre-select the
       value an admin marked default on the CODE_VALUE master (isDefault).
       Single-option auto-fill takes precedence over the default.
   Both fire only when the field is empty / its value isn't among the options —
   they never override a value the user (or loaded data) already set.
   ========================================================================== */

export type SelectOption = { code: string; label: string };

function normalizeOptions(options: Array<SelectOption | string>): SelectOption[] {
  return (options || []).map((o) => (typeof o === "string" ? { code: o, label: o } : o));
}

export function Select({
  value, onChange, options, placeholder, autoSingle = true, disabled, ariaLabel, id, className,
}: {
  value: string;
  onChange: (v: string) => void;
  options: Array<SelectOption | string>;
  placeholder?: string;
  autoSingle?: boolean;
  disabled?: boolean;
  ariaLabel?: string;
  id?: string;
  className?: string;
}) {
  const opts = normalizeOptions(options);
  const codesKey = opts.map((o) => o.code).join("|");
  const inList = opts.some((o) => o.code === value);
  useEffect(() => {
    if (!autoSingle || disabled) return;
    if (opts.length === 1 && (!value || !inList) && value !== opts[0].code) {
      onChange(opts[0].code);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [codesKey, value, autoSingle, disabled]);
  const single = autoSingle && opts.length === 1;
  return (
    // ui-contract: allow raw-select — this IS Select
    <select id={id} className={className} aria-label={ariaLabel} value={value} disabled={disabled}
      onChange={(e) => onChange(e.target.value)}>
      {placeholder != null && !single && <option value="">{placeholder}</option>}
      {opts.map((o) => <option key={o.code} value={o.code}>{o.label}</option>)}
    </select>
  );
}

export function CodeSelect({
  domain, value, onChange, placeholder, autoSingle = true, disabled, ariaLabel, id, className, filter,
  applyMasterDefault = true,
  jurisdiction,
}: {
  domain: string;
  value: string;
  onChange: (v: string) => void;
  placeholder?: string;
  autoSingle?: boolean;
  disabled?: boolean;
  ariaLabel?: string;
  id?: string;
  className?: string;
  /** Optional client-side narrowing (a conditional dropdown); pairs naturally with auto-single. */
  filter?: (code: string, label: string) => boolean;
  /**
   * Pre-select the admin-marked CODE_VALUE default on an empty field (default true). Pass false
   * where an empty value is the HUMAN's declaration — e.g. inbound-mail documentKind, where a
   * pre-filled kind would be treated as ground truth at 0.99 and suppress review (critic 7).
   */
  applyMasterDefault?: boolean;
  /** Theme T: the jurisdiction whose scoped values are offered too (an Islamic type only where it is enabled). */
  jurisdiction?: string;
}) {
  const values = useCodes(domain, jurisdiction);
  const shown = filter ? values.filter((v) => filter(v.code, v.label)) : values;
  const opts = shown.map((v) => ({ code: v.code, label: v.label }));
  const codesKey = opts.map((o) => o.code).join("|");
  const inList = opts.some((o) => o.code === value);
  // The master default is applied AT MOST ONCE — the first time real options are available. This
  // pre-fills an empty field, but never fights a user who deliberately clears back to the empty /
  // "meaningful blank" state (unsecured, auto-classify, …): once consumed, we don't re-apply.
  const defaultApplied = useRef(false);
  useEffect(() => {
    // Single-option auto-fill is handled by the inner <Select>; here we only apply the admin
    // default when the field is empty and there is a genuine multi-option choice.
    if (disabled || defaultApplied.current || !applyMasterDefault) return;
    if (opts.length <= 1) return;          // wait until the real (loaded) option set is present
    if (value && inList) { defaultApplied.current = true; return; }  // had a value → never override
    if (!value) {
      const def = shown.find((v) => v.isDefault);
      if (def) onChange(def.code);
      defaultApplied.current = true;       // first real opportunity consumed, with or without a default
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [codesKey, value, disabled]);
  return (
    <Select value={value} onChange={onChange} options={opts} placeholder={placeholder}
      autoSingle={autoSingle} disabled={disabled} ariaLabel={ariaLabel} id={id} className={className} />
  );
}

/* ============================================================================
   DatePicker — a dependency-free, keyboard-navigable calendar that replaces the
   native <input type="date"> (whose popup is browser-dependent and often clumsy).
   Contract mirrors Select so it drops straight into <Field>: value is an ISO
   "YYYY-MM-DD" string (what every backend already consumes), onChange(v) with
   v === "" meaning cleared. Supports min/max (ISO strings), a Today shortcut, and
   full arrow-key / PageUp-Down / Enter / Esc navigation with proper ARIA roles.
   ========================================================================== */

const DP_WD = ["Su", "Mo", "Tu", "We", "Th", "Fr", "Sa"];
const DP_MO = ["January", "February", "March", "April", "May", "June",
  "July", "August", "September", "October", "November", "December"];
function dpPad2(n: number) { return n < 10 ? `0${n}` : `${n}`; }
function dpToISO(y: number, m: number, d: number) { return `${y}-${dpPad2(m + 1)}-${dpPad2(d)}`; } // m is 0-based
function dpParse(s?: string): { y: number; m: number; d: number } | null {
  if (!s) return null;
  const mt = /^(\d{4})-(\d{2})-(\d{2})/.exec(s);
  return mt ? { y: +mt[1], m: +mt[2] - 1, d: +mt[3] } : null;
}
function dpFmt(s?: string): string {
  const p = dpParse(s);
  return p ? `${dpPad2(p.d)} ${DP_MO[p.m].slice(0, 3)} ${p.y}` : "";
}
function dpNormMonth(y: number, m: number): { y: number; m: number } {
  const d = new Date(y, m, 1);
  return { y: d.getFullYear(), m: d.getMonth() };
}

export function DatePicker({
  value, onChange, disabled, ariaLabel, id, className, min, max, placeholder = "Select date",
}: {
  value: string;
  onChange: (v: string) => void;
  disabled?: boolean;
  ariaLabel?: string;
  id?: string;
  className?: string;
  /** ISO YYYY-MM-DD bounds; days outside are disabled. */
  min?: string;
  max?: string;
  placeholder?: string;
}) {
  const [open, setOpen] = useState(false);
  const now = new Date();
  const todayISO = dpToISO(now.getFullYear(), now.getMonth(), now.getDate());
  const [view, setView] = useState(() => {
    const p = dpParse(value);
    return p ? { y: p.y, m: p.m } : { y: now.getFullYear(), m: now.getMonth() };
  });
  const [focusISO, setFocusISO] = useState<string>(dpParse(value) ? value : todayISO);
  const wrapRef = useRef<HTMLDivElement>(null);
  const gridRef = useRef<HTMLDivElement>(null);
  const triggerRef = useRef<HTMLButtonElement>(null);
  const popRef = useRef<HTMLDivElement>(null);
  // Keep the open calendar inside the viewport (§14): left where it is when it fits below the
  // trigger, otherwise flipped above it, otherwise clamped to the viewport. Measured before paint
  // and applied as a translate on the freshly-mounted popup (works for the absolute desktop popup
  // and the fixed phone one alike).
  useLayoutEffect(() => {
    if (!open) return;
    const pop = popRef.current, wrap = wrapRef.current;
    if (!pop || !wrap) return;
    const r = pop.getBoundingClientRect();
    const t = wrap.getBoundingClientRect();
    const vh = window.innerHeight, pad = 8, gap = 6;
    if (r.bottom <= vh - pad) return;
    const aboveTop = t.top - gap - r.height;
    const top = aboveTop >= pad ? aboveTop : Math.max(pad, vh - pad - r.height);
    pop.style.transform = `translateY(${Math.round(top - r.top)}px)`;
  }, [open]);
  const closeAndReturn = () => { setOpen(false); triggerRef.current?.focus({ preventScroll: true }); };

  // Follow the value when it changes externally (form load / reset).
  useEffect(() => { const p = dpParse(value); if (p) setView({ y: p.y, m: p.m }); }, [value]);

  // Close on outside click.
  useEffect(() => {
    if (!open) return;
    const onDoc = (e: MouseEvent) => {
      if (wrapRef.current && !wrapRef.current.contains(e.target as Node)) setOpen(false);
    };
    document.addEventListener("mousedown", onDoc);
    return () => document.removeEventListener("mousedown", onDoc);
  }, [open]);

  // Keep DOM focus on the roving day when navigating by keyboard.
  useEffect(() => {
    if (!open || !gridRef.current) return;
    const el = gridRef.current.querySelector<HTMLButtonElement>(`button[data-iso="${focusISO}"]`);
    el?.focus({ preventScroll: true });
  }, [open, focusISO, view.y, view.m]);

  const outOfRange = (iso: string) => (!!min && iso < min) || (!!max && iso > max);
  const commit = (iso: string) => { if (outOfRange(iso)) return; onChange(iso); closeAndReturn(); };
  const moveFocus = (deltaDays: number) => {
    const p = dpParse(focusISO);
    if (!p) return;
    const d = new Date(p.y, p.m, p.d + deltaDays);
    setFocusISO(dpToISO(d.getFullYear(), d.getMonth(), d.getDate()));
    setView({ y: d.getFullYear(), m: d.getMonth() });
  };
  const onGridKey = (e: React.KeyboardEvent) => {
    switch (e.key) {
      case "ArrowLeft": e.preventDefault(); moveFocus(-1); break;
      case "ArrowRight": e.preventDefault(); moveFocus(1); break;
      case "ArrowUp": e.preventDefault(); moveFocus(-7); break;
      case "ArrowDown": e.preventDefault(); moveFocus(7); break;
      case "PageUp": e.preventDefault(); setView((v) => dpNormMonth(v.y, v.m - 1)); break;
      case "PageDown": e.preventDefault(); setView((v) => dpNormMonth(v.y, v.m + 1)); break;
      case "Enter": case " ": e.preventDefault(); commit(focusISO); break;
    }
  };
  // Escape anywhere in the calendar closes ONLY the calendar (claimed, so a host dialog stays
  // open) and returns focus to the trigger.
  const onPopKey = (e: React.KeyboardEvent) => {
    if (e.key !== "Escape") return;
    e.preventDefault(); e.stopPropagation();
    closeAndReturn();
  };
  const openPopup = () => {
    if (disabled) return;
    if (!open) {
      const start = dpParse(value) ? value : todayISO;   // never focus a non-ISO value
      setFocusISO(start);
      const p = dpParse(start)!;   // start is a valid ISO by construction
      setView({ y: p.y, m: p.m });
    }
    setOpen((o) => !o);
  };

  const dim = new Date(view.y, view.m + 1, 0).getDate();
  const lead = new Date(view.y, view.m, 1).getDay();
  const cells: (number | null)[] = [];
  for (let i = 0; i < lead; i++) cells.push(null);
  for (let d = 1; d <= dim; d++) cells.push(d);
  while (cells.length % 7 !== 0) cells.push(null);

  return (
    <div className={`datepicker${className ? ` ${className}` : ""}`} ref={wrapRef}>
      <button
        ref={triggerRef}
        type="button" id={id} className="dp-trigger" aria-label={ariaLabel}
        aria-haspopup="dialog" aria-expanded={open} disabled={disabled} onClick={openPopup}
      >
        <span className={value ? "" : "dp-ph"}>{value ? dpFmt(value) : placeholder}</span>
        <span className="dp-ico" aria-hidden="true">▾</span>
      </button>
      {open && (
        <div className="dp-pop" role="dialog" aria-label={ariaLabel || "Choose a date"} ref={popRef} onKeyDown={onPopKey}>
          <div className="dp-head">
            <button type="button" className="dp-nav" aria-label="Previous year" onClick={() => setView((v) => dpNormMonth(v.y - 1, v.m))}>«</button>
            <button type="button" className="dp-nav" aria-label="Previous month" onClick={() => setView((v) => dpNormMonth(v.y, v.m - 1))}>‹</button>
            <div className="dp-title" aria-live="polite">{DP_MO[view.m]} {view.y}</div>
            <button type="button" className="dp-nav" aria-label="Next month" onClick={() => setView((v) => dpNormMonth(v.y, v.m + 1))}>›</button>
            <button type="button" className="dp-nav" aria-label="Next year" onClick={() => setView((v) => dpNormMonth(v.y + 1, v.m))}>»</button>
          </div>
          <div className="dp-wd">{DP_WD.map((w) => <span key={w}>{w}</span>)}</div>
          <div className="dp-grid" role="grid" ref={gridRef} onKeyDown={onGridKey}>
            {cells.map((d, i) => {
              if (d == null) return <span key={i} className="dp-empty" aria-hidden="true" />;
              const iso = dpToISO(view.y, view.m, d);
              const isSel = iso === value;
              const isToday = iso === todayISO;
              const isFocus = iso === focusISO;
              const dis = outOfRange(iso);
              return (
                <button
                  key={i} type="button" data-iso={iso} role="gridcell"
                  aria-selected={isSel} aria-current={isToday ? "date" : undefined}
                  tabIndex={isFocus ? 0 : -1} disabled={dis}
                  className={`dp-day${isSel ? " sel" : ""}${isToday ? " today" : ""}`}
                  onClick={() => commit(iso)}
                >{d}</button>
              );
            })}
          </div>
          <div className="dp-foot">
            <button type="button" className="dp-quick" disabled={outOfRange(todayISO)} onClick={() => commit(todayISO)}>Today</button>
            {value && <button type="button" className="dp-quick dp-clear" onClick={() => { onChange(""); closeAndReturn(); }}>Clear</button>}
          </div>
        </div>
      )}
    </div>
  );
}

/* ============================================================================
   EntityPicker + Workspace + MultiFileInput - the compact "top-of-page picker"
   primitives. Many entity-scoped screens today reserve the LEFT HALF of the page
   (`grid cols-2`) for a deal/obligor/case search+list, leaving the detail cramped
   in the right half. These primitives replace that with a compact searchable
   picker pinned at the TOP, freeing the FULL width for the workspace below.

   - EntityPicker: a searchable single-select combobox (ARIA combobox + listbox,
     aria-activedescendant roving, typeahead filter on label/sublabel/meta). NOT
     the native <Select>; matches the a11y quality of Tabs (roving focus, arrow /
     enter / escape, outside-click close).
   - Workspace: a thin layout wrapper - the picker (+ optional right-aligned
     actions) in a compact header bar, then full-width children below. The picker
     itself is the "change" affordance. Exported also as PickerWorkspace.
   - MultiFileInput: a controlled <input type="file" multiple> wrapper that
     surfaces File[] via onChange, shows the selected count / names, and an
     optional per-file status list. Reused by Doc-Intel and Counterparties.
   ============================================================================ */

export type EntityPickerItem = {
  id: string;
  label: string;
  sublabel?: string;
  meta?: string;
};

export function EntityPicker({
  items, value, onChange, placeholder = "Select", label, ariaLabel,
  loading, recentIds, disabled, id, className,
}: {
  items: EntityPickerItem[];
  value: string | null;
  onChange: (id: string) => void;
  placeholder?: string;
  label?: string;
  ariaLabel?: string;
  loading?: boolean;
  recentIds?: string[];
  disabled?: boolean;
  id?: string;
  className?: string;
}) {
  const rid = useId();
  const baseId = id ?? rid;
  const listId = `${baseId}-list`;
  const labelId = label ? `${baseId}-lbl` : undefined;

  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const [activeIndex, setActiveIndex] = useState(0);

  const wrapRef = useRef<HTMLDivElement>(null);
  const triggerRef = useRef<HTMLButtonElement>(null);
  const inputRef = useRef<HTMLInputElement>(null);
  const listRef = useRef<HTMLUListElement>(null);

  const selected = items.find((it) => it.id === value) ?? null;

  // Ordered display list: keyword-filter by label / sublabel / meta. When the
  // query is empty and recentIds are given, float those to the top under a
  // "Recent" divider; `recentCount` tells the renderer where the divider sits.
  const { display, recentCount } = useMemo(() => {
    const q = query.trim().toLowerCase();
    const match = (it: EntityPickerItem) =>
      !q ||
      it.label.toLowerCase().includes(q) ||
      (it.sublabel ? it.sublabel.toLowerCase().includes(q) : false) ||
      (it.meta ? it.meta.toLowerCase().includes(q) : false);
    const matched = items.filter(match);
    if (!q && recentIds && recentIds.length) {
      const recent: EntityPickerItem[] = [];
      for (const r of recentIds) {
        const it = matched.find((m) => m.id === r);
        if (it) recent.push(it);
      }
      const recentSet = new Set(recent.map((r) => r.id));
      const rest = matched.filter((m) => !recentSet.has(m.id));
      return { display: [...recent, ...rest], recentCount: recent.length };
    }
    return { display: matched, recentCount: 0 };
  }, [items, query, recentIds]);

  // Any change to the filtered shape returns the active row to the top.
  useEffect(() => { setActiveIndex(0); }, [query]);

  // Clamp the active row whenever the display list shrinks for ANY reason (not just a
  // query/open change — e.g. the caller passes fewer items), so aria-activedescendant never
  // points past the end and Enter stays actionable.
  useEffect(() => {
    setActiveIndex((i) => Math.min(i, Math.max(0, display.length - 1)));
  }, [display.length]);

  // On open: clear the filter, seed the active row to the current selection, and
  // move focus into the filter input.
  useEffect(() => {
    if (!open) return;
    setQuery("");
    const selIdx = display.findIndex((it) => it.id === value);
    setActiveIndex(selIdx >= 0 ? selIdx : 0);
    const raf = requestAnimationFrame(() => inputRef.current?.focus());
    return () => cancelAnimationFrame(raf);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open]);

  // Close on an outside click (no refocus - the pointer is elsewhere).
  useEffect(() => {
    if (!open) return;
    const onDown = (e: MouseEvent) => {
      if (wrapRef.current && !wrapRef.current.contains(e.target as Node)) setOpen(false);
    };
    document.addEventListener("mousedown", onDown);
    return () => document.removeEventListener("mousedown", onDown);
  }, [open]);

  // Keep the active option scrolled into view as it moves.
  useEffect(() => {
    if (!open) return;
    listRef.current?.querySelector<HTMLElement>('[data-active="true"]')?.scrollIntoView({ block: "nearest" });
  }, [activeIndex, open, display.length]);

  const close = useCallback((refocus: boolean) => {
    setOpen(false);
    if (refocus) triggerRef.current?.focus();
  }, []);

  const pick = useCallback((it: EntityPickerItem | undefined) => {
    if (!it) return;
    onChange(it.id);
    close(true);
  }, [onChange, close]);

  const onInputKey = (e: React.KeyboardEvent<HTMLInputElement>) => {
    if (e.key === "ArrowDown") { e.preventDefault(); setActiveIndex((i) => Math.min(display.length - 1, i + 1)); }
    else if (e.key === "ArrowUp") { e.preventDefault(); setActiveIndex((i) => Math.max(0, i - 1)); }
    else if (e.key === "Home") { e.preventDefault(); setActiveIndex(0); }
    else if (e.key === "End") { e.preventDefault(); setActiveIndex(Math.max(0, display.length - 1)); }
    else if (e.key === "Enter") { e.preventDefault(); pick(display[activeIndex]); }
    else if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); close(true); }
    else if (e.key === "Tab") { setOpen(false); }
  };

  useNomenclature();
  const contextName = ariaLabel ?? (label ? term(label) : undefined) ?? "Selection";
  const stateName = selected ? selected.label : (loading ? "loading" : "none selected");
  const activeOptionId = display.length ? `${baseId}-opt-${activeIndex}` : undefined;

  return (
    <div className={`entity-picker${disabled ? " disabled" : ""}${className ? " " + className : ""}`} ref={wrapRef}>
      {label && <span className="entity-picker-label" id={labelId}>{term(label)}</span>}
      <button
        ref={triggerRef}
        type="button"
        id={baseId}
        className={`entity-picker-trigger${open ? " open" : ""}${selected ? "" : " placeholder"}`}
        aria-haspopup="listbox"
        aria-expanded={open}
        aria-label={`${contextName}: ${stateName}`}
        disabled={disabled}
        onClick={() => { if (!disabled) setOpen((o) => !o); }}
        onKeyDown={(e) => { if (!open && e.key === "ArrowDown") { e.preventDefault(); setOpen(true); } }}
      >
        <span className="entity-picker-value">
          {selected ? (
            <>
              <span className="entity-picker-value-label">{selected.label}</span>
              {selected.meta && <span className="entity-picker-value-meta">{selected.meta}</span>}
            </>
          ) : (loading ? "Loading" : placeholder)}
        </span>
        <span className="entity-picker-caret" aria-hidden="true" />
      </button>

      {open && (
        <div className="entity-picker-menu" role="presentation">
          <div className="entity-picker-search">
            <input
              ref={inputRef}
              className="entity-picker-search-input"
              type="text"
              role="combobox"
              aria-expanded="true"
              aria-controls={listId}
              aria-autocomplete="list"
              aria-activedescendant={activeOptionId}
              aria-label={`Filter ${label ?? ariaLabel ?? "options"}`}
              value={query}
              placeholder="Type to filter"
              onChange={(e) => setQuery(e.target.value)}
              onKeyDown={onInputKey}
            />
          </div>
          <ul
            className="entity-picker-list" role="listbox" id={listId}
            aria-label={label ?? ariaLabel ?? "Options"} ref={listRef}
          >
            {loading ? (
              <li className="entity-picker-msg">Loading</li>
            ) : display.length === 0 ? (
              <li className="entity-picker-msg">{items.length === 0 ? "Nothing to pick yet" : "No matches"}</li>
            ) : (
              display.map((it, i) => {
                const isActive = i === activeIndex;
                const isSelected = it.id === value;
                return (
                  <React.Fragment key={it.id}>
                    {recentCount > 0 && i === 0 && <li className="entity-picker-group" role="presentation">Recent</li>}
                    {recentCount > 0 && i === recentCount && <li className="entity-picker-group" role="presentation">All</li>}
                    <li
                      id={`${baseId}-opt-${i}`}
                      role="option"
                      aria-selected={isSelected}
                      data-active={isActive ? "true" : undefined}
                      className={`entity-picker-opt${isActive ? " active" : ""}${isSelected ? " selected" : ""}`}
                      onMouseEnter={() => setActiveIndex(i)}
                      onMouseDown={(e) => e.preventDefault()}
                      onClick={() => pick(it)}
                    >
                      <span className="entity-picker-opt-main">
                        <span className="entity-picker-opt-label">{it.label}</span>
                        {it.sublabel && <span className="entity-picker-opt-sub">{it.sublabel}</span>}
                      </span>
                      {it.meta && <span className="entity-picker-opt-meta">{it.meta}</span>}
                    </li>
                  </React.Fragment>
                );
              })
            )}
          </ul>
        </div>
      )}
    </div>
  );
}

/**
 * Workspace - a thin layout wrapper: the picker (+ optional right-aligned actions)
 * in a compact header bar, then full-width children below. Replaces a screen's
 * `grid cols-2` with `<Workspace picker={<EntityPicker .../>}>{fullWidthDetail}</Workspace>`.
 * Screens may also drop an EntityPicker at the top directly without this wrapper.
 */
export function Workspace({ picker, actions, children }: {
  picker: React.ReactNode;
  actions?: React.ReactNode;
  children: React.ReactNode;
}) {
  return (
    <div className="picker-workspace">
      <div className="picker-workspace-bar">
        <div className="picker-workspace-picker">{picker}</div>
        {actions && <div className="picker-workspace-actions">{actions}</div>}
      </div>
      <div className="picker-workspace-body">{children}</div>
    </div>
  );
}
export { Workspace as PickerWorkspace };

export type MultiFileStatus = "pending" | "done" | "error";

function multiFileSize(n: number): string {
  if (!Number.isFinite(n)) return "";
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  return `${(n / (1024 * 1024)).toFixed(1)} MB`;
}

/**
 * MultiFileInput - a controlled multi-file upload control. Surfaces the picked
 * File[] via onChange, renders the selected count + names, and an optional
 * per-file status keyed by File.name. Pass `files` to make it fully controlled
 * (parent owns state); omit it to let the component hold its own selection.
 */
export function MultiFileInput({
  onChange, accept, multiple = true, disabled, buttonLabel = "Choose files",
  files, status, id, ariaLabel, hint, showSize = true,
}: {
  onChange: (files: File[]) => void;
  accept?: string;
  multiple?: boolean;
  disabled?: boolean;
  buttonLabel?: React.ReactNode;
  /** Controlled selected files (parent owns state). Falls back to internal state if omitted. */
  files?: File[];
  /** Optional per-file status keyed by File.name. */
  status?: Record<string, MultiFileStatus>;
  id?: string;
  ariaLabel?: string;
  hint?: string;
  showSize?: boolean;
}) {
  const rid = useId();
  const inputId = id ?? rid;
  const inputRef = useRef<HTMLInputElement>(null);
  const [internal, setInternal] = useState<File[]>([]);
  const shown = files ?? internal;

  const emit = (next: File[]) => {
    if (files === undefined) setInternal(next);
    onChange(next);
  };

  const clear = () => {
    if (inputRef.current) inputRef.current.value = "";
    emit([]);
  };

  const statusLabel: Record<MultiFileStatus, string> = { pending: "Pending", done: "Done", error: "Error" };

  return (
    <div className={`multifile${disabled ? " disabled" : ""}`}>
      <div className="multifile-controls">
        <label className={`multifile-btn${disabled ? " disabled" : ""}`}>
          <span>{buttonLabel}</span>
          <input
            ref={inputRef}
            id={inputId}
            className="multifile-input-hidden"
            // ui-contract: allow raw-file-input — this IS MultiFileInput
            type="file"
            multiple={multiple}
            accept={accept}
            disabled={disabled}
            aria-label={ariaLabel ?? "Upload files"}
            onChange={(e) => emit(Array.from(e.target.files ?? []))}
          />
        </label>
        <span className="multifile-count" aria-live="polite">
          {shown.length === 0 ? "No files selected" : `${shown.length} file${shown.length === 1 ? "" : "s"} selected`}
        </span>
        {shown.length > 0 && !disabled && (
          <button type="button" className="multifile-clear" onClick={clear}>Clear</button>
        )}
      </div>
      {hint && <div className="multifile-hint">{hint}</div>}
      {shown.length > 0 && (
        <ul className="multifile-files">
          {shown.map((f, i) => {
            const st = status?.[f.name];
            return (
              <li key={`${f.name}-${i}`} className="multifile-file">
                <span className="multifile-file-name" title={f.name}>{f.name}</span>
                {showSize && <span className="multifile-file-size">{multiFileSize(f.size)}</span>}
                {st && <span className={`multifile-status ${st}`}>{statusLabel[st]}</span>}
              </li>
            );
          })}
        </ul>
      )}
    </div>
  );
}

/* ============================================================================================
   UI CONTRACT FOUNDATION (docs/UI-CONTRACT.md §16). Everything below is what page units code
   against: shared stores + context hooks, links, the page shell, states, the confirm dialog and
   useAction, layout primitives, module chips and PendingApprovals.
   ============================================================================================ */

/* ---------------------------------------------------------------- shared session stores */

type StoreSnap<T> = { data: T | null; error: string | null; errorStatus?: number; loading: boolean; loaded: boolean };
function makeStore<T>(loader: () => Promise<T>) {
  const initial: StoreSnap<T> = { data: null, error: null, errorStatus: undefined, loading: false, loaded: false };
  let snap: StoreSnap<T> = initial;
  let inflight: Promise<void> | null = null;
  const listeners = new Set<() => void>();
  const set = (patch: Partial<StoreSnap<T>>) => { snap = { ...snap, ...patch }; listeners.forEach((l) => l()); };
  return {
    get: () => snap,
    subscribe: (l: () => void) => { listeners.add(l); return () => { listeners.delete(l); }; },
    load: (force = false): Promise<void> => {
      if (inflight) return inflight;
      if (snap.loaded && !force) return Promise.resolve();
      set({ loading: true });
      inflight = loader()
        .then((d) => set({ data: d, error: null, errorStatus: undefined, loading: false, loaded: true }))
        .catch((e: any) => set({ error: e?.message ?? String(e), errorStatus: typeof e?.status === "number" ? e.status : undefined, loading: false, loaded: true }))
        .finally(() => { inflight = null; });
      return inflight;
    },
  };
}
const dealsStore = makeStore<any[]>(() => origination.list());
const counterpartiesStore = makeStore<any[]>(() => counterpartyApi.list());
const syndicatedStore = makeStore<any[]>(() => syndication.deals());

/** `passive`: subscribe without triggering the load (the shell's case state reads nothing while inactive). */
function useStore<T>(store: ReturnType<typeof makeStore<T>>, passive = false) {
  const snap = useSyncExternalStore(store.subscribe, store.get, store.get);
  useEffect(() => { if (!passive) store.load(); }, [store, passive]);
  return snap;
}

/** Invalidate the session deal cache (after "+ New deal", an IP-note conversion, …). */
export function reloadDeals(): Promise<void> { return dealsStore.load(true); }
/** Invalidate the session counterparty cache (after onboarding a counterparty). */
export function reloadCounterparties(): Promise<void> { return counterpartiesStore.load(true); }
/** Called by the shell's setDeal: a ref the cache does not know triggers a refetch (critic 35). */
export function ensureDealInCache(ref?: string): void {
  if (!ref) return;
  const s = dealsStore.get();
  if (s.loaded && !s.loading && !(s.data ?? []).some((d) => d?.reference === ref)) dealsStore.load(true);
}

/** Every deal (session-cached, shared by every DealContextBar). reload() invalidates the cache. */
export function useDeals(opts?: { passive?: boolean }): { deals: any[]; loading: boolean; error: string | null; errorStatus?: number; reload: () => void } {
  const s = useStore(dealsStore, !!opts?.passive);
  return { deals: s.data ?? [], loading: s.loading || !s.loaded, error: s.error, errorStatus: s.errorStatus, reload: () => { reloadDeals(); } };
}

/** Every counterparty (session-cached). `passive` subscribes without loading. */
export function useCounterparties(opts?: { passive?: boolean }): { counterparties: any[]; loading: boolean; error: string | null; reload: () => void } {
  const s = useStore(counterpartiesStore, !!opts?.passive);
  return { counterparties: s.data ?? [], loading: s.loading || !s.loaded, error: s.error, reload: () => { reloadCounterparties(); } };
}

/** References of SYNDICATION-structured deals + the predicate DealContextBar's dealFilter takes. */
export function useSyndicatedDeals(): { refs: ReadonlySet<string>; loading: boolean; error: string | null; filter: (d: any) => boolean; label: string } {
  const s = useStore(syndicatedStore);
  const refs = useMemo(() => new Set<string>((s.data ?? []).map((d: any) => d?.reference).filter(Boolean)), [s.data]);
  const filter = useCallback((d: any) => isSyndicatedDeal(d, refs), [refs]);
  return { refs, loading: s.loading || !s.loaded, error: s.error, filter, label: SYNDICATED_LABEL };
}

/**
 * The active deal (contract §2.1). `deal` comes from the shared cache, or from a single fetch when
 * the ref is not cached yet (a deal created this session) — which then refreshes the cache.
 * errorStatus 404 means "Deal <ref> not found". setRef is ctx.setDeal.
 */
export function useDeal(): { ref?: string; deal: any | null; loading: boolean; error: string | null; errorStatus?: number; setRef: (ref?: string) => void } {
  const { ref, setDeal } = useApp();
  const { deals, loading: listLoading } = useDeals();
  const found = ref ? deals.find((d) => d?.reference === ref) : undefined;
  const needSingle = !!ref && !found && !listLoading;
  const single = useAsync<any>(() => (needSingle ? origination.get(ref!) : Promise.resolve(null)), [ref, needSingle]);
  const fetched = needSingle && single.data && single.data.reference === ref ? single.data : null;
  const refetched = useRef<string | null>(null);
  useEffect(() => {
    if (ref && fetched && !found && refetched.current !== ref) { refetched.current = ref; reloadDeals(); }
  }, [ref, fetched, found]);
  const deal = found ?? fetched ?? null;
  return {
    ref, deal,
    loading: !!ref && !deal && (listLoading || single.loading),
    error: deal ? null : (needSingle ? single.error : null),
    errorStatus: deal ? undefined : (needSingle ? single.errorStatus : undefined),
    setRef: setDeal,
  };
}

/**
 * The active counterparty (contract §2.3): ctx.cp when set explicitly, else derived from the
 * active deal's counterpartyRef. Matches on reference or numeric id.
 */
export function useCounterparty(): { cpRef?: string; cp: any | null; loading: boolean; error: string | null; setCp: (cp?: string) => void; derivedFromDeal: boolean } {
  const { cp: explicit, setCounterparty } = useApp();
  const { deal } = useDeal();
  const { counterparties, loading, error } = useCounterparties();
  const derived = !explicit && deal?.counterpartyRef ? String(deal.counterpartyRef) : undefined;
  const cpRef = explicit ?? derived;
  const cp = cpRef ? counterparties.find((c) => c?.reference === cpRef || String(c?.id) === cpRef) ?? null : null;
  return { cpRef, cp, loading: !!cpRef && !cp && loading, error, setCp: setCounterparty, derivedFromDeal: !!derived };
}

/** The book filter channel (contract §2.5): [filter, setFilter]. Never touches the active deal. */
export function useFilter(): [string | undefined, (f?: string) => void] {
  const { filter, setFilter } = useApp();
  return [filter, setFilter];
}

/**
 * The focus channel (contract §2.6). Returns the text after the first `<kind>:` of a pending
 * focus, once — the pending focus is then consumed so a reload or a later nav does not re-apply
 * it. `onFocus` fires every time a new focus of this kind arrives (even the same value twice).
 * A focused record that belongs to another deal: call ctx.setDeal(record's deal) FIRST, then
 * select it; focus wins over auto-select; an unknown id renders Notice warn "Record <id> not found".
 */
export function useFocus(kind: string, onFocus?: (value: string) => void): string | undefined {
  const { focus, focusSeq, consumeFocus } = useApp();
  const prefix = `${kind}:`;
  const parse = (f?: string) => (f && f.startsWith(prefix) ? f.slice(prefix.length) : undefined);
  const [val, setVal] = useState<string | undefined>(() => parse(focus));
  const seen = useRef<number | null>(null);
  const cb = useRef(onFocus);
  cb.current = onFocus;
  useEffect(() => {
    const v = parse(focus);
    if (v === undefined || seen.current === focusSeq) return;
    seen.current = focusSeq;
    setVal(v);
    cb.current?.(v);
    consumeFocus();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [focus, focusSeq, kind]);
  return val;
}

/** True unless AI Governance has switched the capability off (empty map = all on). */
export function useAiCapability(key: string): boolean {
  const { aiEnabled } = useApp();
  return aiEnabled[key] !== false;
}

/** True when the current identity may open the screen (wholly-AI gate + role scope). */
export function useCanOpen(view: string): boolean {
  const ctx = useApp();
  return canOpen(view, ctx);
}

/* ---------------------------------------------------------------- links */

/**
 * Any copy that names another screen (contract §13.1). Renders <a class="navlink" href="#/…">
 * so it can be opened in a new tab; a plain click navigates in place via ctx.nav. Renders null
 * when the identity cannot open the screen, unless `showDisabled` (muted text with the reason).
 * `deal` undefined carries the active deal — unless `withoutDeal`, which keeps the active deal OUT
 * of the href (the landing page resolves the deal from the focused record; SubjectLink uses it).
 */
export function NavLink({ to, deal, opts, kind = "link", title, showDisabled, withoutDeal, children, className }: {
  /** kind "action": the primary-looking link (the Next-action control, contract §7.2a) — a link, never a write. */
  to: string; deal?: string; opts?: NavOpts; kind?: "link" | "chip" | "button" | "action";
  title?: string; showDisabled?: boolean; withoutDeal?: boolean; children: React.ReactNode; className?: string;
}) {
  const ctx = useApp();
  if (!canOpen(to, ctx)) {
    if (!showDisabled) return null;
    const reason = cannotOpenReason(to, ctx);
    return <span className="navlink disabled" title={reason}>{children} <span className="small">({reason})</span></span>;
  }
  const href = buildHash(to, deal ?? (withoutDeal ? undefined : ctx.ref), opts);
  const cls = ["navlink", kind === "chip" ? "navlink-chip" : kind === "button" ? "btn ghost sm navlink-btn"
    : kind === "action" ? "btn sm navlink-btn navlink-action" : "", className ?? ""]
    .filter(Boolean).join(" ");
  return (
    <a className={cls} href={href} title={title ?? screenMeta(to)?.label}
      onClick={(e) => {
        if (e.defaultPrevented || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
        e.preventDefault();
        ctx.nav(to, deal, opts);
      }}>
      {children}
    </a>
  );
}

/**
 * A link to a case STAGE (the stage hubs are retired, docs/WORKBENCH-IA-PLAN.md W2): it opens the stage's landing for
 * this reader (case-stages.ts stageEntry — the landing, else the stage's first screen they can open), where the case
 * frame's stage summary strip states where the stage stands. A stage with no screen in the reader's scope renders its
 * text only (with `showDisabled`, the reason), never a link the shell would refuse.
 */
export function StageLink({ stage, kind, showDisabled, children }: {
  stage: StageKey; kind?: "link" | "chip" | "button" | "action"; showDisabled?: boolean; children: React.ReactNode;
}) {
  const ctx = useApp();
  const to = stageEntry(stage, (k) => canOpen(k, ctx));
  if (!to) return showDisabled ? <span className="navlink disabled" title="Outside your workspace scope">{children}</span> : <>{children}</>;
  return <NavLink to={to} kind={kind}>{children}</NavLink>;
}

/**
 * A reference to another record (contract §13.1): routed by routeFor(type, id, {deal, cp}) to the
 * screen that resolves it, keeping the record's identity as focus. Pass the record's own `deal`
 * (and `cp` for counterparty-scoped records) whenever the row carries it: a record that needs a
 * deal or counterparty the route cannot place renders a plain .ref span — it NEVER inherits the
 * active deal / counterparty (that would open another deal's section). A route whose focus names
 * the record (dealFromFocus) keeps the active deal out of its href; the landing page resolves it.
 */
export function SubjectLink({ type, id, label, deal, cp, title }: {
  type: string; id: string | number; label?: React.ReactNode; deal?: string | null; cp?: string | null; title?: string;
}) {
  const ctx = useApp();
  const text = <span className="ref">{label ?? String(id)}</span>;
  const route = routeFor(type, id, { deal, cp });
  if (!route || !canOpen(route.view, ctx)) return text;
  return (
    <NavLink to={route.view} deal={route.ref} opts={route.opts} withoutDeal={route.dealFromFocus} title={title}>{text}</NavLink>
  );
}

/* ---------------------------------------------------------------- states */

/** Loading skeleton with aria-busy — never empty-state copy while loading (contract §6.1). */
export function LoadingState({ label = "Loading", rows = 3 }: { label?: string; rows?: number }) {
  return (
    <div className="loading-state" aria-busy="true" aria-live="polite">
      <span className="sr-only">{label}</span>
      {Array.from({ length: Math.max(1, rows) }, (_, i) => <div key={i} className="skeleton" />)}
    </div>
  );
}

/**
 * Which governance rule a 403 is (contract §7.5). The server's message is the only evidence the
 * client has, so the classification is by its wording — and it is CONSERVATIVE in the direction
 * that matters: a refusal is called segregation of duties only when the message says so; anything
 * unrecognised is a neutral NOT AUTHORISED, never a claimed human gate.
 *  - capability  "AI capability 'x' is disabled" (AiGovernanceClient)
 *  - authority   role / rank / posture: "does not hold a role permitted to …", "(insufficient)",
 *                "needs one of …", "governance posture is FAIL-CLOSED" (ActorDirectory,
 *                RulePackSignoffAuthority, forbiddenPosture), and an OWNERSHIP rule ("Only the
 *                raiser …", "can only be cancelled by its authoriser", "… a checker should use
 *                /reject", "amend the template through maker-checker") — checked BEFORE SoD,
 *                because such a message names a checker / maker-checker without being an SoD refusal
 *  - sod         segregation / maker ≠ checker wording ("must differ from", "cannot be the
 *                proposer", "a different named human", "someone other than the …", "the rating's
 *                own confirmer", "who routed this deal" (router ≠ committee approver), "≠", …)
 *  - authority   everything else (e.g. "Only the receiving RM can accept")
 * Checked against every forbiddenAutonomy / forbiddenPosture message the services raise.
 */
export type RefusalKind = "sod" | "authority" | "capability";
const CAPABILITY_OFF_TEXT = /\bAI capability\b[^.]*?\b(is disabled|disabled|switched off|is off)\b/i;
const AUTHORITY_TEXT = /does not hold a role|not hold (a|the) (role|authority)|\(insufficient|insufficient (rank|authority)|needs one of|governance posture|FAIL-CLOSED|cannot be authori[sz]ed|ACTOR_ROLE directory|^\s*only the\b|can only be \w+ by (its|the)\b|through maker-checker|a checker (may|should|can)\b/i;
const SOD_TEXT = /segregation|\bsod\b|maker|checker|same (actor|person|human|user)|different (named )?(person|human|actor|user)|must (differ|be different)|differ(s|ent)? from the|cannot be the (raiser|proposer|author|submitter|owner|creator|confirmer|drafter|recorder|releaser|requester|maker|transferor|approver|ingest)|may not also|cannot also|someone other than the|(by|from) the \w+'s own (confirmer|maker|author|drafter|proposer|submitter)|who routed this deal|(second|third) (named )?human|cannot (approve|confirm|verify|decide|review|accept|apply|reject) (your|their|its) own|already recorded an approval|≠|!=/i;

export function classifyRefusal(message?: string | null): RefusalKind {
  const m = String(message ?? "");
  if (CAPABILITY_OFF_TEXT.test(m)) return "capability";
  if (AUTHORITY_TEXT.test(m)) return "authority";
  if (SOD_TEXT.test(m)) return "sod";
  return "authority";
}

/** The capability key named in an "AI capability 'x' is disabled" refusal, if any. */
function refusedCapability(message?: string | null): string | undefined {
  return /\bAI capability\s+'([\w-]+)'/i.exec(String(message ?? ""))?.[1];
}

/** The lane chip that prefixes a refusal: SoD is a human gate; role / capability are permissions. */
function refusalPrefix(kind: RefusalKind) {
  if (kind === "sod") return <HumanBadge label="SEGREGATION OF DUTIES" />;
  return <span className="badge neutral nowrap">{kind === "capability" ? "AI CAPABILITY OFF" : "NOT AUTHORISED"}</span>;
}

/**
 * A governance refusal (403) rendered as the rule working (contract §7.5). The kind is the
 * caller's (`kind`) or classified from the message (classifyRefusal): SEGREGATION OF DUTIES
 * (HumanBadge — with the `rule` chip, shown ONLY for an SoD refusal), NOT AUTHORISED (neutral) or
 * AI CAPABILITY OFF (neutral, with a link to AI Governance focused on the capability).
 */
export function RefusalNotice({ message, rule, kind }: { message: string; rule?: string; kind?: RefusalKind }) {
  const k = kind ?? classifyRefusal(message);
  const cap = k === "capability" ? refusedCapability(message) : undefined;
  return (
    // ui-contract: allow undefined-class — RefusalNotice is the gate-kind Notice
    <div className="notice gate refusal" role="alert" data-refusal={k}>
      <div className="notice-head">
        {refusalPrefix(k)}
        {k === "sod" && rule && <span className="badge neutral">SoD · {rule}</span>}
      </div>
      <div className="notice-body">
        {message}
        {k === "capability" && (
          <>{" "}<NavLink to="governance" opts={cap ? { focus: `capability:${cap}` } : undefined}>See AI Governance <Fwd /></NavLink></>
        )}
      </div>
    </div>
  );
}

/**
 * A failed primary read (contract §6.1): 403 → RefusalNotice; 502/503/504 → service-unreachable
 * copy; otherwise "Couldn't load <what>" with the server message and Retry.
 */
export function ErrorState({ what, error, status, onRetry }: {
  what: string; error: string | null | undefined; status?: number; onRetry?: () => void;
}) {
  if (status === 403) return <RefusalNotice message={error || `You are not authorised to see ${what}`} />;
  const unreachable = status === 502 || status === 503 || status === 504;
  return (
    <div className="notice notice-err error-state" role="alert">
      <div className="notice-title">Couldn&apos;t load {what}</div>
      <div className="notice-body">
        {unreachable ? `The service behind ${what} is unreachable right now. ` : ""}
        {status === 409 ? "It changed since you loaded it. " : ""}
        {error || "The request failed."}
      </div>
      {onRetry && <div className="notice-actions"><Button kind="ghost" size="sm" onClick={onRetry}>Retry</Button></div>}
    </div>
  );
}

/** An optional enrichment that could not be read (contract §6.2) — never a silent blank. */
export function DegradedNotice({ source, error, children }: { source: string; error?: string | null; children?: React.ReactNode }) {
  return (
    <div className="notice notice-warn degraded" role="status">
      <b>{source} unavailable</b> — {children ?? "this section is not shown"}
      {error && <span className="muted small"> ({error})</span>}
    </div>
  );
}

/**
 * The one way to render a primary read (contract §6.1). Loading → skeleton; 401 → nothing (the
 * shell handles it); 403 → RefusalNotice; 404 with notFoundIsEmpty → the empty state; 409 →
 * conflict notice; any other failure → ErrorState with Retry; empty → EmptyState whose action
 * links to the resolving screen. "None exists" is only ever claimed after a good read.
 */
export function AsyncState<T>({ q, what, isEmpty, empty, notFoundIsEmpty, children }: {
  q: AsyncResult<T>; what: string;
  isEmpty?: (data: T) => boolean;
  empty?: { title: string; sub?: string; action?: React.ReactNode; glyph?: string };
  notFoundIsEmpty?: boolean;
  children: (data: T) => React.ReactNode;
}) {
  const emptyNode = empty ? <EmptyState glyph={empty.glyph} title={empty.title} sub={empty.sub} action={empty.action} /> : null;
  if (q.loading && q.data == null) return <LoadingState label={`Loading ${what}`} />;
  if (q.error) {
    if (q.errorStatus === 404 && notFoundIsEmpty) return emptyNode;
    if (q.errorStatus === 401) return null;
    if (q.errorStatus === 409) {
      return <Notice kind="warn" title={`${what} changed since you loaded it`}>{q.error} <Button kind="ghost" size="sm" onClick={q.reload}>Reload</Button></Notice>;
    }
    return <ErrorState what={what} error={q.error} status={q.errorStatus} onRetry={q.reload} />;
  }
  if (q.data == null || (isEmpty && isEmpty(q.data))) return emptyNode;
  return <>{children(q.data)}</>;
}

/* ---------------------------------------------------------------- layout primitives */

const NOTICE_LANE_LABEL: Record<Lane, string> = { ai: "AI · ADVISORY", human: "HUMAN-GATED", det: "DETERMINISTIC", source: "SOURCE" };

/**
 * An inline notice (contract §10.3 — replaces .gate, the page-local *-note classes and inline
 * alert boxes). kind "gate" is the only producer of the legacy .gate look.
 */
export function Notice({ kind = "info", lane, laneLabel, title, children, role }: {
  kind?: "gate" | "info" | "warn" | "err" | "ok"; lane?: LaneProp; laneLabel?: string;
  title?: React.ReactNode; children?: React.ReactNode; role?: string;
}) {
  const l = normLane(lane);
  return (
    <div className={`notice notice-${kind}${kind === "gate" ? " gate" : ""}`}
      role={role ?? (kind === "err" ? "alert" : undefined)}>
      {(l || title) && (
        <div className="notice-head">
          {l && <LaneBadge lane={l} label={laneLabel ?? NOTICE_LANE_LABEL[l]} />}
          {title && <span className="notice-title">{title}</span>}
        </div>
      )}
      {children != null && <div className="notice-body">{children}</div>}
    </div>
  );
}

/** Inset grouping inside a Card — never a Card inside a Card (contract §1.9). */
export function Panel({ title, right, children, className }: {
  title?: React.ReactNode; right?: React.ReactNode; children: React.ReactNode; className?: string;
}) {
  return (
    <div className={`panel${className ? " " + className : ""}`}>
      {(title || right) && <div className="panel-head"><div className="panel-title">{title}</div>{right}</div>}
      {children}
    </div>
  );
}

/**
 * A secondary section behind one "Show …" line (docs/NAV-REDESIGN.md §2.7): a screen leads with what the person acts
 * on, and the full record, history, method notes and long lists sit here, closed by default — never removed. The
 * content stays in the DOM (it is only folded), so `[data-*]` readers and Ctrl-F still reach it. `forceOpen` opens it
 * (a `?focus=` deep link to something inside, a validation error, a selected row) without fighting the person's own
 * toggle afterwards; `defaultOpen` opens it (at first paint, or when it turns true) and never closes it on its own.
 */
export function Fold({ label, children, defaultOpen = false, forceOpen = false, id, className, count }: {
  label: React.ReactNode; children: React.ReactNode; defaultOpen?: boolean; forceOpen?: boolean; id?: string;
  className?: string;
  /** How many items the fold holds, shown after the label ("Show history (12)"). */
  count?: number | null;
}) {
  const ref = useRef<HTMLDetailsElement>(null);
  // The fold is never controlled after its first paint: `defaultOpen` opens it when it turns true (a pending item
  // appears once a read lands) but never closes it on its own when it turns false (the person's last pending item
  // was just decided) — only the person closes a fold.
  const initiallyOpen = useRef(defaultOpen);
  useEffect(() => {
    if (defaultOpen && ref.current && !ref.current.open) ref.current.open = true;
  }, [defaultOpen]);
  useEffect(() => {
    if (forceOpen && ref.current && !ref.current.open) {
      ref.current.open = true;
      ref.current.scrollIntoView?.({ block: "nearest" });
    }
  }, [forceOpen]);
  useNomenclature();
  return (
    <details ref={ref} id={id} className={`fold${className ? " " + className : ""}`} open={initiallyOpen.current || undefined}>
      <summary>{termNode(label)}{count != null ? <span className="fold-count"> ({count})</span> : null}</summary>
      <div className="fold-body">{children}</div>
    </details>
  );
}

/**
 * A small inline trend line (no chart library): one point per bucket, a null bucket is a GAP (not stated), never a
 * zero. `label` names the series for assistive tech and the hover title; `format` renders a value there. The line is
 * neutral (deterministic telemetry), never an AI tint.
 */
export function Sparkline({ values, label, format, width = 120, height = 26 }: {
  values: Array<number | null | undefined>; label: string; format?: (v: number) => string; width?: number; height?: number;
}) {
  const pts = values.map((v, i) => ({ i, v: v == null || Number.isNaN(v) ? null : Number(v) }));
  const known = pts.filter((p) => p.v != null) as { i: number; v: number }[];
  const fmtV = format ?? ((v: number) => v.toLocaleString("en-US"));
  if (known.length === 0) {
    return <span className="muted small" aria-label={`${label}: not stated`}>Not stated</span>;
  }
  const max = Math.max(...known.map((p) => p.v));
  const min = Math.min(0, ...known.map((p) => p.v));
  const span = max - min || 1;
  const n = Math.max(1, values.length - 1);
  const x = (i: number) => (values.length === 1 ? width / 2 : (i / n) * (width - 4) + 2);
  const y = (v: number) => height - 3 - ((v - min) / span) * (height - 6);
  // Split into runs of known points, so a not-stated bucket breaks the line rather than reading as zero.
  const runs: { i: number; v: number }[][] = [];
  let cur: { i: number; v: number }[] = [];
  pts.forEach((p) => {
    if (p.v == null) { if (cur.length) runs.push(cur); cur = []; } else cur.push({ i: p.i, v: p.v });
  });
  if (cur.length) runs.push(cur);
  const last = known[known.length - 1];
  const summary = `${label}: ${known.length} of ${values.length} bucket(s) stated, latest ${fmtV(last.v)}, peak ${fmtV(max)}`;
  return (
    <svg className="sparkline" width={width} height={height} viewBox={`0 0 ${width} ${height}`} role="img" aria-label={summary}>
      <title>{summary}</title>
      {runs.map((r, k) => (r.length === 1
        ? <circle key={k} className="sparkline-dot" cx={x(r[0].i)} cy={y(r[0].v)} r={1.8} />
        : <polyline key={k} className="sparkline-line" points={r.map((p) => `${x(p.i)},${y(p.v)}`).join(" ")} />))}
      <circle className="sparkline-dot" cx={x(last.i)} cy={y(last.v)} r={2.2} />
    </svg>
  );
}

/** Stat row: auto-fit minmax(170px,1fr), 2-up on a phone. */
export function StatGrid({ children }: { children: React.ReactNode }) {
  return <div className="stat-grid">{children}</div>;
}

/** Key/value facts (contract §8.2) as a keyed div.kv — never table.kv. */
export function KeyValue({ items, keyPrefix = "kv" }: { items: Array<[React.ReactNode, React.ReactNode]>; keyPrefix?: string }) {
  useNomenclature();
  return (
    <div className="kv">
      {items.map(([k, v], i) => (
        <React.Fragment key={`${keyPrefix}-${i}`}>
          <div className="k">{termNode(k)}</div>
          <div className="v">{ltrIfFigure(v)}</div>
        </React.Fragment>
      ))}
    </div>
  );
}

/* ---------------------------------------------------------------- human value rendering (contract §8A)
   No raw JSON on screen: a structured value (object, array, a serialised JSON string, a flat Java
   Map/List toString) is rendered for a human — humanised labels, formatted scalars, chips for lists,
   a small table for lists of objects, an indented key/value list for objects. JSON.stringify is
   never used here; plainText() is the one flattening for sort / filter / CSV / tooltips. */

const ACRONYMS: Record<string, string> = {
  pd: "PD", pds: "PDs", lgd: "LGD", ead: "EAD", fx: "FX", ccf: "CCF", raroc: "RAROC", rwa: "RWA", ecl: "ECL",
  doa: "DoA", id: "ID", ids: "IDs", cif: "CIF", kyc: "KYC", cdd: "CDD", ubo: "UBO", ubos: "UBOs", pan: "PAN",
  din: "DIN", gst: "GST", sha256: "SHA-256", sha256s: "SHA-256s", ltv: "LTV", dscr: "DSCR", icr: "ICR",
  ebitda: "EBITDA", ebit: "EBIT", ebt: "EBT", pbt: "PBT", pat: "PAT", cogs: "COGS", mer: "MER", cad: "CAD", cap: "CAP", ews: "EWS", erm: "ERM", gl: "GL", cpr: "CPR",
  inr: "INR", usd: "USD", aed: "AED", sla: "SLA", tat: "TAT", sod: "SoD", ai: "AI", api: "API", url: "URL",
  urls: "URLs", json: "JSON", aicam: "AI CAM", llm: "LLM", csv: "CSV", pdf: "PDF", rm: "RM", cfo: "CFO", fcf: "FCF",
  // data-code tokens that are acronyms, never words ("CAM_TERM_LOAN" → "CAM term loan", "lcLimit" → "LC limit")
  cam: "CAM", sme: "SME", nbfc: "NBFC", lc: "LC", bg: "BG", crm: "CRM", rw: "RW", mpbf: "MPBF", npa: "NPA",
  // comparison OPERATORS common in policy payloads ("exposureGte" → "Exposure ≥"). Never a UNIT: "pct" stays the
  // word "pct" — a label cannot tell a fraction (0.15 = 15%) from a whole percent (10), so it claims neither.
  gte: "≥", lte: "≤",
};

/** A key's word tokens as written: camelCase / snake_case / SCREAMING_CASE / kebab-case ("amountPaid" → amount · Paid). */
function keyTokens(s: string): string[] {
  return s
    .replace(/([a-z\d])([A-Z])/g, "$1 $2")
    .replace(/([A-Z]+)([A-Z][a-z])/g, "$1 $2")
    .split(/[\s_-]+/)
    .filter(Boolean);
}

/**
 * A field key → sentence-case words for a label: camelCase, snake_case, SCREAMING_CASE, kebab-case and
 * dotted paths ("thresholds.warn" → "Thresholds · Warn"), with the platform's acronyms kept
 * ("exposureAfterCcf" → "Exposure after CCF", "packageSha256s" → "Package SHA-256s",
 * "EBITDA_MARGIN" → "EBITDA margin").
 *
 * FIGURE POLICY — a label never INVENTS a unit. "Deterministic figures throughout" means a figure carries a
 * unit only when its SOURCE declares one, and a key name is not a declaration. So "pct" stays the word
 * "pct" ("single_name_pct_capital" → "Single name pct capital"): the same suffix holds a fraction (0.15 =
 * 15%) on one payload and a whole percent (10) on the next, and a "%" beside 0.15 is a wrong figure.
 * Operators (gte / lte → ≥ / ≤) are not units and stay.
 *
 * DATA CODES are never sentence-cased into other words: a short all-caps code or grade ("AAA", "BBB+"), a
 * hyphen/slash code or currency pair ("IN-RBI", "USD/INR"), a tenor ("1Y") and a letters+digits code of
 * any length ("FY2025", "HXTL205827") stay as written; inside a key a grade bucket stays upper case
 * ("AAA_AA" → "AAA AA"), and inside a SCREAMING key so do a lone letter and a roman numeral
 * ("MPBF_METHOD_II" → "MPBF method II"); code acronyms stay acronyms ("CAM_TERM_LOAN" → "CAM term
 * loan", LC, BG, NBFC, SME). Where a whole map is keyed by codes shown as DATA (facility types, buckets,
 * segments, aliases) ValueView shows the keys VERBATIM instead (mapKeyLabel); a screen with a code-value
 * label (useCodes) prefers that label and falls back to the verbatim code.
 */
export function humanizeKey(key: string): string {
  if (key == null) return "";
  const s = String(key).trim();
  if (!s) return "";
  if (/^[A-Z]{1,3}[+-]?$/.test(s) || /^[A-Z0-9]+([-/][A-Z0-9]+)+$/.test(s)) return s;
  if (/^\d+[A-Za-z]{1,2}$/.test(s)) return s.toUpperCase();
  if (s.includes(".") && !/\s/.test(s)) return s.split(".").filter(Boolean).map(humanizeKey).join(" · ");
  const screaming = !/[a-z]/.test(s);
  const words = keyTokens(s)
    .map((w) => {
      const lw = w.toLowerCase();
      // "cap" is a ceiling in a policy payload ("caps", "cap: 2") far more often than the Credit Action
      // Plan, so only an already-uppercase CAP token ("CAP_STATUS") reads as the acronym.
      if (lw === "cap" && w !== "CAP") return lw;
      if (Object.prototype.hasOwnProperty.call(ACRONYMS, lw)) return ACRONYMS[lw];   // never "constructor" → a function
      if (/^[A-Z]+\d+[A-Z\d]*$/.test(w)) return w;                       // FY2025, P1, Q3, HXTL205827 stay codes
      if (/^(?:AA|AAA|BB|BBB|CC|CCC)[+-]?$/.test(w)) return w;          // a grade bucket as written ("AAA_AA")
      // In a SCREAMING key a lone letter ("TIER_A") or a roman numeral ("METHOD_II") is a code, not "a" / "ii".
      if (screaming && (/^[A-Z][+-]?$/.test(w) || /^(?:II|III|IV|VI|VII|VIII|IX)$/.test(w))) return w;
      const m = /^([a-z]{3,})(\d+)$/i.exec(w);                             // stage2 → stage 2
      return m ? `${m[1].toLowerCase()} ${m[2]}` : lw;
    });
  const out = words.join(" ");
  return out.charAt(0).toUpperCase() + out.slice(1);
}

/** A key that is a DATA code (enum value, facility type, bucket, segment, alias): UPPER_SNAKE or letters+digits. */
const CODE_KEY_RE = /^[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)*[+-]?$/;
/** True when a map key is a data code rather than a field name ("AAA_AA", "CAM_TERM_LOAN", "HXTL205827", "LC"). */
export function isDataCodeKey(k: string): boolean {
  return CODE_KEY_RE.test(String(k ?? ""));
}
/**
 * Labels for ONE map's keys. A map whose keys are ALL data codes keeps them VERBATIM: they are the same
 * codes its values and sibling lists show (an alias map HXTL205827 → TERM_LOAN, ECRA buckets AAA_AA,
 * segment caps SME_CORPORATE), and sentence-casing them ("Hxtl 205827", "Aaa aa") renames the data. Any
 * other map labels its keys with humanizeKey. (plainText — the tooltip / CSV basis — keeps humanizeKey, so
 * a flattened "Key: value · Key: value" run never reads as a raw SCREAMING_SNAKE key dump.)
 */
export function mapKeyLabel(keys: string[]): (k: string) => string {
  return keys.length > 0 && keys.every(isDataCodeKey) ? (k) => k : humanizeKey;
}

const HEX_ID_RE = /^[0-9a-f]{24,}$/i;
const UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
const ISO_DATE_RE = /^\d{4}-\d{2}-\d{2}$/;
const ISO_DATETIME_RE = /^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(:\d{2}(\.\d+)?)?(Z|[+-]\d{2}:?\d{2})?$/;
/** A hash (≥ 24 hex chars) or a UUID — shown short, with the full value in a title. */
export function isOpaqueId(v: unknown): v is string {
  return typeof v === "string" && (HEX_ID_RE.test(v) || UUID_RE.test(v));
}
/** "b1225e04fca6…" → "b1225e…ef90" (first 6 · last 4). */
export function shortId(v: string): string {
  return v.length <= 12 ? v : `${v.slice(0, 6)}…${v.slice(-4)}`;
}

const isPlainObject = (v: unknown): v is Record<string, unknown> =>
  v != null && typeof v === "object" && !Array.isArray(v) && !(v instanceof Date);
const isScalarValue = (v: unknown) => v == null || typeof v !== "object" || v instanceof Date;

/**
 * A string that is itself a serialised structure → that structure: JSON text ('{"a":1}', '[…]'), a FLAT
 * Java Map toString ("{a=1, b=2}") or a Java List toString ("[A, B]"). Anything else is returned as is.
 */
function coerceStructured(v: unknown): unknown {
  if (typeof v !== "string") return v;
  const s = v.trim();
  if (s.length < 2 || s === "[object Object]") return v;
  const first = s[0], last = s[s.length - 1];
  if ((first === "{" && last === "}") || (first === "[" && last === "]")) {
    try {
      const parsed = JSON.parse(s);
      if (parsed && typeof parsed === "object") return parsed;
    } catch { /* not JSON — try the Java toString shapes */ }
    if (first === "{") {
      const inner = s.slice(1, -1).trim();
      if (!inner) return {};
      const parts = inner.split(/,\s*/);
      if (!/[{}]/.test(inner) && parts.every((p) => /^[\w.-]+=/.test(p))) {
        const o: Record<string, string> = {};
        for (const p of parts) { const i = p.indexOf("="); o[p.slice(0, i)] = p.slice(i + 1); }
        return o;
      }
    } else if (!/[[\]{}"]/.test(s.slice(1, -1))) {
      const inner = s.slice(1, -1).trim();
      return inner ? inner.split(/\s*,\s*/) : [];
    }
  }
  return v;
}
const looksStructured = (v: unknown) => typeof v === "string" && coerceStructured(v) !== v;

const NUM_FMT = new Intl.NumberFormat("en-US", { maximumFractionDigits: 6 });
/** Whole key WORDS that name an identifier, not a quantity: a number under one prints ungrouped ("2025", "10234"). */
const UNGROUPED_WORDS = new Set([
  "year", "years", "fy", "version", "code", "number", "no", "rank", "pin", "pincode", "zip", "zipcode", "postcode",
  "port", "id", "seq", "index",
]);
/**
 * True when the key names an identifier — tested on WHOLE words of the key (humanizeKey's tokeniser), never on
 * substrings: "securedPortion", "reportedProvision", "exportAmount" and "amountPaid" are amounts and group;
 * "facilityId", "fiscalYear", "versionNo", "FY2025", "pin_code" and "seq" do not.
 */
function ungroupedKey(key: string): boolean {
  if (key === "i") return true;                                        // a loop / row index
  return keyTokens(String(key)).some((w) => {
    const lw = w.toLowerCase();
    return UNGROUPED_WORDS.has(lw) || /^fy\d+$/.test(lw);
  });
}

/**
 * One scalar for a human: null / undefined / "" → "—"; booleans Yes / No; finite numbers with locale
 * grouping (en-US, ≤ 6 dp) and NO unit — no currency, %, "x" or "days" is known here, and the figure policy
 * (see humanizeKey) adds a unit only where the source declares one; a year-like integer, or a key whose
 * WORDS name a year / code / version / id, is not grouped; an ISO date → "12 Mar 2026", an ISO date-time →
 * "12 Mar 2026, 14:05"; a hash or UUID → "abcd12…ef90"; a serialised structure → its plainText(); any other
 * string verbatim.
 */
export function formatScalar(value: unknown, key?: string): string {
  if (value === null || value === undefined || value === "") return "—";
  if (typeof value === "boolean") return value ? "Yes" : "No";
  if (typeof value === "number") {
    if (!Number.isFinite(value)) return String(value);
    if ((key && ungroupedKey(key)) || (Number.isInteger(value) && value >= 1800 && value <= 2200)) return String(value);
    return NUM_FMT.format(value);
  }
  if (typeof value === "bigint") return value.toString();
  if (value instanceof Date) return fmt.dateTime(value);
  if (typeof value === "string") {
    if (ISO_DATE_RE.test(value)) return fmt.date(value);
    if (ISO_DATETIME_RE.test(value)) return fmt.dateTime(value);
    if (isOpaqueId(value)) return shortId(value);
    const c = coerceStructured(value);
    return c === value ? value : plainText(c) || "—";
  }
  return plainText(value) || "—";
}

/**
 * A flattened human string for sort / filter / CSV / tooltips — "Key: value · Key: value", nested
 * objects in parentheses, arrays joined with ", " (lists of objects with "; "). Never JSON. Empty → "".
 * `full` keeps scalars exactly as stored (no number grouping, no id shortening) — the sort / filter /
 * CSV basis; the default is the display form.
 */
export function plainText(value: unknown, opts?: { full?: boolean }): string {
  const full = !!opts?.full;
  const walk = (raw: unknown, depth: number): string => {
    const v = coerceStructured(raw);
    if (v === null || v === undefined || v === "") return "";
    if (isScalarValue(v)) {
      if (!full) return formatScalar(v);
      if (v instanceof Date) return v.toISOString();
      return String(v);
    }
    if (depth > 6) return "…";
    if (Array.isArray(v)) {
      const objects = v.some(isPlainObject);
      return v.map((x) => {
        const s = walk(x, depth + 1);
        return isPlainObject(x) && s ? `(${s})` : s;
      }).filter(Boolean).join(objects ? "; " : ", ");
    }
    const pairs = Object.entries(v as Record<string, unknown>)
      .filter(([, x]) => x !== undefined)
      .map(([k, x]) => {
        const s = walk(x, depth + 1);
        const shown = s === "" ? "—" : isPlainObject(coerceStructured(x)) ? `(${s})` : s;
        return `${humanizeKey(k)}: ${shown}`;
      });
    return pairs.join(depth === 0 ? " · " : ", ");
  };
  return walk(value, 0);
}

function VvScalar({ value, k }: { value: unknown; k?: string }) {
  if (value === null || value === undefined || value === "") return <span className="muted">—</span>;
  if (isOpaqueId(value)) return <span className="mono vv-id" title={value}>{shortId(value)}</span>;
  const shown = <span className="vv-scalar">{formatScalar(value, k)}</span>;
  return typeof value === "number" ? ltrFigure(shown) : shown;
}

function VvMore({ hidden, open, onToggle }: { hidden: number; open: boolean; onToggle: () => void }) {
  if (hidden <= 0) return null;
  return (
    <span className="vv-more">
      <Button kind="subtle" size="sm" onClick={onToggle}>{open ? "Show fewer" : `Show ${hidden} more`}</Button>
    </span>
  );
}

function VvArray({ items, depth, maxRows, compact, k }: {
  items: unknown[]; depth: number; maxRows: number; compact: boolean; k?: string;
}) {
  const [all, setAll] = useState(false);
  if (items.length === 0) return <span className="muted">—</span>;
  if (items.every(isScalarValue)) {
    const cap = Math.max(1, maxRows * 3);
    const shown = all ? items : items.slice(0, cap);
    return (
      <span className="vv-chips">
        {shown.map((x, i) => isOpaqueId(x)
          ? <span key={i} className="badge neutral vv-chip mono" title={x}>{shortId(x)}</span>
          : <span key={i} className="badge neutral vv-chip">{formatScalar(coerceStructured(x), k)}</span>)}
        <VvMore hidden={items.length - cap} open={all} onToggle={() => setAll((a) => !a)} />
      </span>
    );
  }
  const shown = all ? items : items.slice(0, maxRows);
  if (items.every(isPlainObject)) {
    const cols: string[] = [];
    for (const row of items as Record<string, unknown>[]) for (const c of Object.keys(row)) if (!cols.includes(c)) cols.push(c);
    return (
      <div className="vv-table-block">
        <TableScroll>
          {/* ui-contract: allow raw-table — ValueView's list-of-objects grid: its columns come from the data, inside TableScroll */}
          <table className="vv-table">
            <thead><tr>{cols.map((c) => <th key={c} scope="col" title={c}>{humanizeKey(c)}</th>)}</tr></thead>
            <tbody>
              {(shown as Record<string, unknown>[]).map((row, i) => (
                <tr key={i}>
                  {cols.map((c) => (
                    <td key={c} className={typeof row[c] === "number" ? "num" : undefined}>
                      <ValueView value={row[c]} depth={depth + 1} maxRows={maxRows} compact k={c} />
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </TableScroll>
        <VvMore hidden={items.length - maxRows} open={all} onToggle={() => setAll((a) => !a)} />
      </div>
    );
  }
  return (
    <div className="vv-list-block">
      <ol className="vv-list">
        {shown.map((x, i) => <li key={i}><ValueView value={x} depth={depth + 1} maxRows={maxRows} compact={compact} k={k} /></li>)}
      </ol>
      <VvMore hidden={items.length - maxRows} open={all} onToggle={() => setAll((a) => !a)} />
    </div>
  );
}

function VvObject({ obj, depth, maxRows, compact }: {
  obj: Record<string, unknown>; depth: number; maxRows: number; compact: boolean;
}) {
  const [all, setAll] = useState(false);
  const [opened, setOpened] = useState(false);
  const entries = Object.entries(obj).filter(([, x]) => x !== undefined);
  // A map keyed entirely by data codes (facility types, buckets, aliases) keeps its keys verbatim (mapKeyLabel).
  const label = mapKeyLabel(entries.map(([k]) => k));
  if (entries.length === 0) return <span className="muted">—</span>;
  if (depth > 3 && !opened) {
    return (
      <span className="vv-more">
        <Button kind="subtle" size="sm" onClick={() => setOpened(true)}>
          ▸ {entries.length} more field{entries.length === 1 ? "" : "s"}
        </Button>
      </span>
    );
  }
  const d = opened ? 0 : depth;
  const cap = compact ? Math.max(1, maxRows) : Math.max(1, maxRows * 3);
  const shown = all ? entries : entries.slice(0, cap);
  if (compact) {
    return (
      <span className="vv-inline">
        {shown.map(([k, x]) => (
          <span key={k} className="vv-pair">
            <span className="vv-k" title={k}>{label(k)}</span>{" "}
            <ValueView value={x} depth={d + 1} maxRows={maxRows} compact k={k} />
          </span>
        ))}
        <VvMore hidden={entries.length - cap} open={all} onToggle={() => setAll((a) => !a)} />
      </span>
    );
  }
  return (
    <div className={`vv-kv${d > 0 ? " vv-nested" : ""}`}>
      {shown.map(([k, raw]) => {
        const x = coerceStructured(raw);
        const block = (isPlainObject(x) && Object.keys(x).length > 0)
          || (Array.isArray(x) && x.length > 0 && !x.every(isScalarValue));
        return (
          <React.Fragment key={k}>
            <div className={`vv-k${block ? " vv-k-block" : ""}`} title={k}>{label(k)}</div>
            <div className={`vv-v${block ? " vv-v-block" : ""}`}><ValueView value={x} depth={d + 1} maxRows={maxRows} k={k} /></div>
          </React.Fragment>
        );
      })}
      {entries.length > cap && (
        <div className="vv-v vv-v-block"><VvMore hidden={entries.length - cap} open={all} onToggle={() => setAll((a) => !a)} /></div>
      )}
    </div>
  );
}

/**
 * Any value, rendered for a human (contract §8A) — the replacement for every JSON dump in a read view.
 * scalar → formatScalar (a hash / UUID short in mono, full in its title); array of scalars → neutral
 * chips; array of objects → a compact table (humanised union-of-keys headers, ValueView cells, beyond
 * `maxRows` a "Show N more"); object → an indented key/value list with humanizeKey labels (a map keyed
 * entirely by data codes keeps its keys verbatim — mapKeyLabel; numbers carry no invented unit; a nested
 * object or table drops under its label); deeper than 3 levels → an "N more fields" disclosure.
 * `compact` (table cells) renders an object as inline "Key value · Key value" runs. A serialised JSON
 * string, a flat Java Map toString or a List toString is parsed and rendered the same way.
 */
export function ValueView({ value, depth = 0, maxRows = 10, compact = false, k }: {
  value: unknown; depth?: number; maxRows?: number; compact?: boolean;
  /** The field key the value sits under (formatting hint: a year / code / id is not digit-grouped). */
  k?: string;
}) {
  useNomenclature();   // Theme O: the figures' ltr isolation follows a language change
  const v = coerceStructured(value);
  if (isScalarValue(v)) return <VvScalar value={v} k={k} />;
  if (Array.isArray(v)) return <VvArray items={v} depth={depth} maxRows={maxRows} compact={compact} k={k} />;
  return <VvObject obj={v as Record<string, unknown>} depth={depth} maxRows={maxRows} compact={compact} />;
}

/** DataTable's default cell: objects, arrays and serialised structures through ValueView compact. */
function defaultCell(v: unknown): React.ReactNode {
  if (v != null && (typeof v === "object" || looksStructured(v))) return <ValueView value={v} compact />;
  return String(v ?? "");
}
/** DataTable's default sort / filter / CSV basis: numbers stay numbers, structures flatten via plainText. */
function defaultBasis(v: unknown): string | number {
  if (v == null) return "";
  if (typeof v === "number") return v;
  if (typeof v === "object" || looksStructured(v)) return plainText(v, { full: true });
  return String(v);
}

/** A progress bar (quorum, coverage, confidence). `value` of `max` (default 1). */
export function Progress({ value, max = 1, tone, label }: { value: number; max?: number; tone?: "ok" | "warn" | "bad" | "info"; label?: React.ReactNode }) {
  const safeMax = max > 0 ? max : 1;
  const pct = Math.max(0, Math.min(100, ((Number(value) || 0) / safeMax) * 100));
  return (
    <div className="progress-wrap">
      <div className="progress" role="progressbar" aria-valuemin={0} aria-valuemax={safeMax} aria-valuenow={Number(value) || 0}
        aria-label={typeof label === "string" ? label : undefined}>
        {/* ui-contract: allow inline-style — data-driven bar width */}
        <div className={`progress-fill${tone ? " " + tone : ""}`} style={{ width: `${pct}%` }} />
      </div>
      {label != null && <span className="progress-label small muted">{label}</span>}
    </div>
  );
}

/** The only sanctioned horizontal scroll container for a raw table (with an edge-shadow cue). */
export function TableScroll({ children }: { children: React.ReactNode }) {
  return <div className="table-scroll">{children}</div>;
}

function cssToken(name: string): string {
  try { return getComputedStyle(document.documentElement).getPropertyValue(name).trim(); } catch { return ""; }
}
/** The bundled script faces a bilingual preview needs (U3 lane f). A srcdoc iframe inherits none of the app's
 *  @font-face rules, so a document marked lang="ar" / lang="hi" gets them copied in, each url() resolved against its
 *  own stylesheet; every other document's frame is byte-identical. */
const SCRIPT_FACES: Record<string, string> = { ar: "IBM Plex Sans Arabic", hi: "IBM Plex Sans Devanagari" };
function scriptFaceCss(html: string, font: string): string {
  const wanted = Object.keys(SCRIPT_FACES).filter((l) => html.includes(`lang="${l}"`));
  if (!wanted.length) return "";
  const families = wanted.map((l) => SCRIPT_FACES[l]);
  const out: string[] = [];
  for (const sheet of Array.from(document.styleSheets)) {
    let rules: CSSRuleList;
    try { rules = sheet.cssRules; } catch { continue; }
    const base = sheet.href ?? document.baseURI;
    for (const r of Array.from(rules)) {
      if (!(r instanceof CSSFontFaceRule)) continue;
      const fam = r.style.getPropertyValue("font-family").replace(/["']/g, "").trim();
      if (!families.includes(fam)) continue;
      out.push(r.cssText.replace(/url\((["']?)([^"')]+)\1\)/g, (_m, _q, u) => {
        try { return `url("${new URL(u, base).href}")`; } catch { return `url("${u}")`; }
      }));
    }
  }
  const [first, ...rest] = font ? font.split(",") : [];
  for (const l of wanted) {
    const stack = first ? [first.trim(), `"${SCRIPT_FACES[l]}"`, ...rest.map((x) => x.trim())].join(", ") : `"${SCRIPT_FACES[l]}"`;
    out.push(`[lang="${l}"]{font-family:${stack}}`);
  }
  return out.join("");
}
function frameDoc(html: string): string {
  const paper = cssToken("--paper"), ink = cssToken("--ink"), font = cssToken("--font-sans");
  const style = `<style>html,body{margin:0}body{padding:18px 22px;${paper ? `background:${paper};` : ""}${ink ? `color:${ink};` : ""}`
    + `${font ? `font-family:${font};` : ""}font-size:13px;line-height:1.55}a{pointer-events:none}img{max-width:100%}`
    + `table{border-collapse:collapse;max-width:100%}td,th{padding:4px 6px}${scriptFaceCss(html, font)}</style>`;
  const head = `<meta charset="utf-8"><base target="_blank">${style}`;
  if (/<head[\s>]/i.test(html)) return html.replace(/<head([^>]*)>/i, `<head$1>${head}`);
  if (/<html[\s>]/i.test(html)) return html.replace(/<html([^>]*)>/i, `<html$1><head>${head}</head>`);
  return `<!doctype html><html><head>${head}</head><body>${html}</body></html>`;
}

/**
 * Server HTML (proposal, sanction letter, document preview, notification body) renders ONLY here
 * (contract §9.5; dangerouslySetInnerHTML is forbidden). A sandboxed iframe: `allow-same-origin`
 * with NO allow-scripts, so scripts stay inert while the parent can measure the height and call
 * print() on it (critic correction 10; `allow-modals` is what lets print() run). Height =
 * min(scrollHeight, maxHeight), re-measured on load, with internal scrolling past that. Links get
 * target=_blank rel=noopener and are inert. The ref is the iframe: ref.current?.contentWindow?.print().
 */
export const DocumentFrame = forwardRef<HTMLIFrameElement, { html: string; title: string; maxHeight?: number; className?: string }>(
  function DocumentFrame({ html, title, maxHeight = 560, className }, ref) {
    const inner = useRef<HTMLIFrameElement | null>(null);
    const [height, setHeight] = useState(160);
    const srcDoc = useMemo(() => frameDoc(html || ""), [html]);
    const setRefs = (el: HTMLIFrameElement | null) => {
      inner.current = el;
      if (typeof ref === "function") ref(el); else if (ref) (ref as React.MutableRefObject<HTMLIFrameElement | null>).current = el;
    };
    const measure = () => {
      const doc = inner.current?.contentDocument;
      if (!doc) return;
      doc.querySelectorAll("a").forEach((a) => { a.setAttribute("target", "_blank"); a.setAttribute("rel", "noopener noreferrer"); });
      const h = Math.max(doc.documentElement?.scrollHeight ?? 0, doc.body?.scrollHeight ?? 0);
      if (h > 0) setHeight(Math.min(h + 2, maxHeight));
    };
    return (
      <iframe ref={setRefs} title={title} className={`doc-frame${className ? " " + className : ""}`}
        // ui-contract: allow html-injection — this IS DocumentFrame (sandboxed, scripts inert)
        sandbox="allow-same-origin allow-modals" srcDoc={srcDoc} onLoad={measure} style={{ height }} />
    );
  },
);

/** Print a DocumentFrame (its iframe element). */
export function printDocumentFrame(frame: HTMLIFrameElement | null | undefined): void {
  try { frame?.contentWindow?.focus(); frame?.contentWindow?.print(); } catch { /* sandboxed or detached */ }
}

/* ---------------------------------------------------------------- confirm dialog */

export type AskField = {
  name: string;
  label: string;
  /** text (default) | textarea | number | date (DatePicker, ISO) | select (Select, no master default) | checkbox */
  kind?: "text" | "textarea" | "number" | "date" | "select" | "checkbox";
  /** On a checkbox, required means it must be TICKED (e.g. the CAD limit-release attestations). */
  required?: boolean;
  options?: SelectOption[];
  hint?: string;
  /** Prefill. Never prefill an amount on a write to a record (lint no-canned-payload). */
  initial?: string | boolean;
  min?: number | string;
  max?: number | string;
  placeholder?: string;
  /** Extra validation; return the error text or null. */
  validate?: (value: string | boolean, all: AskResult) => string | null;
};
export type AskSpec = {
  title: string;
  body?: React.ReactNode;
  confirmLabel?: string;
  cancelLabel?: string;
  /** "danger" for destructive acts; "default" otherwise. */
  tone?: "default" | "danger";
  fields?: AskField[];
  wide?: boolean;
  /**
   * What confirming RECORDS, rendered as "This records <consequence>" (contract §7.2a). Every
   * credit-consequential gate states it; a GateButton's own `consequence` fills it when the spec has none.
   */
  consequence?: React.ReactNode;
  /** Who acts next — a role and step, rendered as "Next: <nextOwner>". Never a person nothing tracks. */
  nextOwner?: React.ReactNode;
};
/** checkbox → boolean; number → the string as typed; date → ISO YYYY-MM-DD; others → string. */
export type AskResult = Record<string, string | boolean>;

/**
 * The consequence defaults for the credit-consequential confirms that exist today (contract §7.2a), keyed
 * by the dialog's exact confirmLabel (and title, where a label is shared). They apply only when neither the
 * spec nor the clicked GateButton states its own. Each line was checked against the endpoint the dialog
 * posts and the role that acts next (ProtectedAction where one exists). A new credit-consequential gate
 * passes `consequence` / `nextOwner` itself instead of growing this table.
 */
const CONSEQUENCE_DEFAULTS: { label: string; title?: RegExp; consequence: string; nextOwner?: string }[] = [
  { label: "Confirm spread", consequence: "the spread as the financials of record, in your name — rating, capital and pricing are computed on these figures",
    nextOwner: "Risk rating on the confirmed spread" },
  { label: "Confirm rating", consequence: "the grade and PD as the confirmed rating of record, in your name — DoA routing reads it and its validity period starts",
    nextOwner: "Routing for approval (DoA)" },
  { label: "Approve score", consequence: "the grade and PD as the confirmed rating of record, in your name — DoA routing reads it and its validity period starts",
    nextOwner: "Routing for approval (DoA)" },
  { label: "Re-route", consequence: "a new routing of this deal on its current figures — the DoA authority is resolved again",
    nextOwner: "The routed DoA authority" },
  { label: "Record: Approve", consequence: "a binding credit decision — Approve — at the routed authority, in your name: the deal is sanctioned",
    nextOwner: "CAD · documentation checklist, then limit release" },
  { label: "Record: Approve with conditions", consequence: "a binding credit decision — Approve with conditions — at the routed authority, in your name: the deal is sanctioned on these conditions",
    nextOwner: "CAD · documentation checklist, then limit release" },
  { label: "Record: Decline", consequence: "a binding credit decision — Decline — at the routed authority, in your name" },
  { label: "Record: Refer back", consequence: "a credit decision — Refer back — in your name: the deal returns for rework, nothing is sanctioned",
    nextOwner: "Relationship manager / credit analyst · rework, then re-route" },
  { label: "Complete checklist", consequence: "the CAD checklist as complete, in your name — the server refuses it unless every mandatory item is complied or waived",
    nextOwner: "CAD checker · limit release" },
  { label: "Trigger limit release", consequence: "the CAD limit release with your attestations — limit-service releases any node still awaiting release; under a limit pack that does not require release the nodes were already usable, and the release is recorded for the audit trail",
    nextOwner: "Credit operations · drawdown requests" },
  { label: "Authorize", title: /^Authorize drawdown #/, consequence: "your authorisation of this drawdown",
    nextOwner: "Treasury operations · release (a different person, SoD)" },
  { label: "Release", title: /^Release drawdown #/, consequence: "the release of this drawdown — it is booked as utilisation on the limit ledger",
    nextOwner: "Loan operations · repayments against the schedule" },
];
function consequenceDefault(spec: AskSpec) {
  return CONSEQUENCE_DEFAULTS.find((d) => d.label === spec.confirmLabel && (!d.title || d.title.test(spec.title)));
}

/**
 * The consequence a GateButton states, handed to the confirm its own click opens. useAction pushes the
 * confirm synchronously inside the click, so the hand-off is cleared on the next tick and can never
 * attach to a later, unrelated dialog.
 */
let gateHandoff: { consequence?: React.ReactNode; nextOwner?: React.ReactNode } | null = null;
function withConsequence(spec: AskSpec): AskSpec {
  const g = gateHandoff;
  gateHandoff = null;
  const d = spec.consequence != null || spec.nextOwner != null ? null : g ?? consequenceDefault(spec) ?? null;
  return d ? { ...spec, consequence: spec.consequence ?? d.consequence, nextOwner: spec.nextOwner ?? d.nextOwner } : spec;
}

type AskRequest = { id: number; spec: AskSpec; resolve: (r: AskResult | null) => void };
const askStore = (() => {
  let queue: AskRequest[] = [];
  let seq = 0;
  const listeners = new Set<() => void>();
  const emit = () => listeners.forEach((l) => l());
  return {
    current: () => queue[0] ?? null,
    subscribe: (l: () => void) => { listeners.add(l); return () => { listeners.delete(l); }; },
    push: (spec: AskSpec) => new Promise<AskResult | null>((resolve) => {
      queue = [...queue, { id: ++seq, spec: withConsequence(spec), resolve }]; emit();
    }),
    settle: (id: number, r: AskResult | null) => {
      const req = queue.find((q) => q.id === id);
      queue = queue.filter((q) => q.id !== id);
      emit();
      req?.resolve(r);
    },
  };
})();

/**
 * Ask a human before a governed write (contract §7.2). Resolves the typed values, or null when
 * cancelled — the caller must then send NO request. Requires <ConfirmHost/> (mounted by App).
 */
export function useConfirm(): (spec: AskSpec) => Promise<AskResult | null> {
  return useCallback((spec: AskSpec) => askStore.push(spec), []);
}

/**
 * Cancel the dialog on screen exactly as its Cancel button would (the caller's await resolves null, so NO request
 * is sent). For a link inside a dialog's body that leaves the screen — e.g. the pre-vote conflict-of-interest
 * prompt's link to the Conflict of Interest tab — so the dialog does not stay open over the next screen.
 */
export function dismissConfirm(): void {
  const cur = askStore.current();
  if (cur) askStore.settle(cur.id, null);
}

function fieldError(f: AskField, v: string | boolean, all: AskResult): string | null {
  const kind = f.kind ?? "text";
  if (kind === "checkbox") {
    if (f.required && v !== true) return "Tick to confirm";
    return f.validate ? f.validate(v, all) : null;
  }
  const s = String(v ?? "").trim();
  if (f.required && !s) return `${term(f.label)} is required`;
  if (s && kind === "number") {
    const n = Number(s);
    if (!Number.isFinite(n)) return "Enter a valid number";
    if (f.min != null && n < Number(f.min)) return `Must be at least ${f.min}`;
    if (f.max != null && n > Number(f.max)) return `Must be at most ${f.max}`;
  }
  if (s && kind === "date") {
    if (!/^\d{4}-\d{2}-\d{2}$/.test(s)) return "Pick a date";
    if (f.min != null && s < String(f.min)) return `On or after ${fmt.date(String(f.min))}`;
    if (f.max != null && s > String(f.max)) return `On or before ${fmt.date(String(f.max))}`;
  }
  if (s && (kind === "text" || kind === "textarea")) {
    if (f.min != null && s.length < Number(f.min)) return `At least ${f.min} characters`;
    if (f.max != null && s.length > Number(f.max)) return `At most ${f.max} characters`;
  }
  return f.validate ? f.validate(v, all) : null;
}

function ConfirmDialog({ spec, onDone }: { spec: AskSpec; onDone: (r: AskResult | null) => void }) {
  const fields = spec.fields ?? [];
  const [values, setValues] = useState<AskResult>(() => {
    const init: AskResult = {};
    for (const f of fields) init[f.name] = f.kind === "checkbox" ? f.initial === true : String(f.initial ?? "");
    return init;
  });
  const [touched, setTouched] = useState<Record<string, boolean>>({});
  const errors = useMemo(() => {
    const out: Record<string, string> = {};
    for (const f of fields) { const e = fieldError(f, values[f.name], values); if (e) out[f.name] = e; }
    return out;
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [values]);
  const valid = Object.keys(errors).length === 0;
  const set = (name: string, v: string | boolean) => { setValues((p) => ({ ...p, [name]: v })); setTouched((t) => ({ ...t, [name]: true })); };
  const submit = () => {
    if (!valid) { setTouched(Object.fromEntries(fields.map((f) => [f.name, true]))); return; }
    const out: AskResult = {};
    for (const f of fields) out[f.name] = f.kind === "checkbox" ? values[f.name] === true : String(values[f.name] ?? "").trim();
    onDone(out);
  };
  return (
    <Modal title={spec.title} onClose={() => onDone(null)} wide={spec.wide}
      footer={<>
        <Button kind="subtle" onClick={() => onDone(null)}>{spec.cancelLabel ?? "Cancel"}</Button>
        <Button kind={spec.tone === "danger" ? "danger" : ""} disabled={!valid} onClick={submit}>{spec.confirmLabel ?? "Confirm"}</Button>
      </>}>
      {spec.body != null && <div className="ask-body">{spec.body}</div>}
      {(spec.consequence != null || spec.nextOwner != null) && (
        <Notice kind="info">
          <span className="ask-consequence" data-consequence="">
            {spec.consequence != null && <><span className="ask-consequence-k">This records</span> {spec.consequence}</>}
            {spec.consequence != null && spec.nextOwner != null && " · "}
            {spec.nextOwner != null && <><span className="ask-consequence-k">Next:</span> {spec.nextOwner}</>}
          </span>
        </Notice>
      )}
      {fields.map((f) => {
        const err = touched[f.name] ? errors[f.name] ?? null : null;
        const kind = f.kind ?? "text";
        const v = values[f.name];
        if (kind === "checkbox") {
          return (
            <div key={f.name} className={`ask-check${err ? " has-error" : ""}`}>
              <label>
                <input type="checkbox" checked={v === true} onChange={(e) => set(f.name, e.target.checked)} />
                <span>{term(f.label)}{f.required && <span className="req" aria-hidden="true"> *</span>}</span>
              </label>
              {err ? <span className="field-error" role="alert">{err}</span> : f.hint && <span className="field-hint">{f.hint}</span>}
            </div>
          );
        }
        return (
          <Field key={f.name} label={f.label} required={f.required} hint={f.hint} error={err}>
            {kind === "textarea" ? (
              <textarea rows={3} value={String(v ?? "")} placeholder={f.placeholder}
                onChange={(e) => set(f.name, e.target.value)} />
            ) : kind === "date" ? (
              <DatePicker value={String(v ?? "")} onChange={(x) => set(f.name, x)} ariaLabel={f.label}
                min={f.min != null ? String(f.min) : undefined} max={f.max != null ? String(f.max) : undefined} />
            ) : kind === "select" ? (
              <Select value={String(v ?? "")} onChange={(x) => set(f.name, x)} options={f.options ?? []}
                placeholder={f.placeholder ?? "Select…"} autoSingle={false} ariaLabel={f.label} />
            ) : (
              <input type={kind === "number" ? "number" : "text"} value={String(v ?? "")} placeholder={f.placeholder}
                min={kind === "number" && f.min != null ? Number(f.min) : undefined}
                max={kind === "number" && f.max != null ? Number(f.max) : undefined}
                onChange={(e) => set(f.name, e.target.value)}
                onKeyDown={(e) => { if (e.key === "Enter") { e.preventDefault(); submit(); } }} />
            )}
          </Field>
        );
      })}
    </Modal>
  );
}

/** Mounted ONCE by App; renders the pending useConfirm() dialog. */
export function ConfirmHost() {
  const cur = useSyncExternalStore(askStore.subscribe, askStore.current, askStore.current);
  if (!cur) return null;
  return <ConfirmDialog key={cur.id} spec={cur.spec} onDone={(r) => askStore.settle(cur.id, r)} />;
}

/* ---------------------------------------------------------------- actions */

export type RunOpts<T> = {
  success?: string | ((r: T) => string);
  reload?: () => void;
  /** Ask first; the typed values are passed to fn. Cancel sends NO request. */
  confirm?: AskSpec;
  onDone?: (r: T) => void;
  onError?: (e: any) => void;
  /** Override the 409 copy (e.g. "A newer revaluation exists — apply that one"). */
  conflict?: string | ((serverMessage: string) => string);
};
export type RunFn = <T>(fn: (input?: AskResult) => Promise<T>, opts?: RunOpts<T>) => Promise<T | undefined>;

/**
 * Every write runs through this (contract §7.1). With opts.confirm the dialog opens first; on
 * cancel it returns undefined and issues no request; on confirm fn(values) runs — the confirm
 * values are the ONLY source of reason / note fields (critic correction 8). 403 → a 7 s refusal
 * toast of the CLASSIFIED kind (classifyRefusal: SEGREGATION OF DUTIES only for an SoD message,
 * else NOT AUTHORISED / AI CAPABILITY OFF) plus `refusal` / `refusalKind` for an inline
 * <RefusalNotice/>; 409 → conflict copy;
 * any other failure → an error toast. Success → notify(success), then reload(), then onDone(r).
 */
export function useAction(): {
  run: RunFn; busy: boolean; refusal: string | null; refusalKind: RefusalKind | null; clearRefusal: () => void;
} {
  const { notify, ref } = useApp();
  const confirm = useConfirm();
  const [busy, setBusy] = useState(false);
  const [refusal, setRefusal] = useState<string | null>(null);
  const refusalKind = useMemo(() => (refusal ? classifyRefusal(refusal) : null), [refusal]);
  const busyRef = useRef(false);
  // The active deal, read through a ref so `run` keeps its identity across deal changes.
  const dealRef = useRef<string | undefined>(ref);
  dealRef.current = ref;
  const run = useCallback(async function run<T>(fn: (input?: AskResult) => Promise<T>, opts: RunOpts<T> = {}): Promise<T | undefined> {
    if (busyRef.current) return undefined;
    // The deal the write is made on: the one active when the action started, even if the user
    // navigates to another deal while it is in flight.
    const writtenOn = dealRef.current;
    let input: AskResult | undefined;
    if (opts.confirm) {
      const r = await confirm(opts.confirm);
      if (!r) return undefined;
      input = r;
    }
    busyRef.current = true;
    setBusy(true);
    setRefusal(null);
    try {
      const r = await fn(input);
      // A successful write on a deal page may move the case header's facts (routing, rating, owner,
      // validity): every mounted header for that deal re-reads — not only the Deal Workspace's.
      if (writtenOn) invalidateCaseHeader(writtenOn);
      const msg = typeof opts.success === "function" ? opts.success(r) : opts.success;
      if (msg) notify(msg, "ok");
      opts.reload?.();
      opts.onDone?.(r);
      return r;
    } catch (e: any) {
      const m = String(e?.message || "Request failed");
      if (e?.status === 403) {
        // Only an SoD refusal wears the SEGREGATION OF DUTIES badge; a role / authority / posture
        // refusal is NOT AUTHORISED and a capability-off refusal is AI CAPABILITY OFF (§7.5).
        setRefusal(m);
        notify(m, classifyRefusal(m));
      } else if (e?.status === 409) {
        const c = opts.conflict;
        notify(c ? (typeof c === "function" ? c(m) : c) : `Already decided / changed since you loaded it — reload. (${m})`, "err");
      } else {
        notify(m, "err");
      }
      opts.onError?.(e);
      return undefined;
    } finally {
      busyRef.current = false;
      setBusy(false);
    }
  }, [confirm, notify]) as RunFn;
  return { run, busy, refusal, refusalKind, clearRefusal: useCallback(() => setRefusal(null), []) };
}

/**
 * An action button with a client-side SoD / precondition pre-check (contract §7.4). Disabled when
 * !allowed, with the reason as VISIBLE text (.gate-reason), not only a tooltip. The server stays
 * authoritative — a GateButton never grants anything.
 *
 * Inside a button row (.row / .btnrow) the blocked gate's box dissolves (display: contents) so its
 * button lines up with its neighbours, and the reason takes its own full-width line beneath the row,
 * prefixed with the action it blocks (data-action) — it never wedges a narrow column between buttons.
 */
export function GateButton({ allowed, reason, consequence, nextOwner, ...rest }: ButtonProps & {
  allowed: boolean; reason?: string | null;
  /**
   * The blocked reason is already stated by a Notice directly above the gate (e.g. "Financials locked"): the gate
   * keeps it as its tooltip and does not print it again under the button.
   */
  reasonInNotice?: boolean;
  /**
   * What the act records ("This records …") and who acts next ("Next: …"), shown in the confirm dialog this
   * click opens when that dialog's spec states neither (contract §7.2a). Expected on every
   * credit-consequential gate; lint `gate-consequence` warns when one is missing.
   */
  consequence?: React.ReactNode; nextOwner?: React.ReactNode;
}) {
  const { reasonInNotice, ...btn } = rest;
  const action = typeof rest.children === "string" ? rest.children : rest.ariaLabel;
  const states = consequence != null || nextOwner != null;
  const onClick = states && rest.onClick
    ? () => {
      const mine = { consequence, nextOwner };
      gateHandoff = mine;
      // Cleared on the next tick: only a confirm pushed synchronously by THIS click may take it.
      window.setTimeout(() => { if (gateHandoff === mine) gateHandoff = null; }, 0);
      rest.onClick!();
    }
    : rest.onClick;
  return (
    <span className={`gate-btn${allowed ? "" : " blocked"}`}>
      <Button {...btn} onClick={onClick} disabled={!allowed || btn.disabled} title={!allowed && reason ? reason : btn.title} />
      {!allowed && reason && !reasonInNotice && <span className="gate-reason" data-action={action || undefined}>{reason}</span>}
    </span>
  );
}

/* ---------------------------------------------------------------- built-in modules (contract §4) */

export type ModuleName = "FinExtract" | "Auto-scoring" | "AI CAM";
export type ModuleStatusValue = { available: boolean; message?: string; clientCallsAModel?: boolean } | null | undefined;

/**
 * The module's status chip for the host Card's right slot (contract §4.2): "<MODULE> · ONLINE",
 * "<MODULE> OFFLINE · BUILT-IN FALLBACK" or "<MODULE> STATUS UNKNOWN"; clientCallsAModel === false
 * adds "MODULE CLIENT · SCRIPTED · NO MODEL" (critic correction 16).
 */
export function ModuleStatus({ module, status }: { module: ModuleName | string; status: ModuleStatusValue }) {
  const M = module.toUpperCase();
  if (status == null) {
    return <span className="badge neutral nowrap module-status" title="The module's status could not be read">{M} STATUS UNKNOWN</span>;
  }
  return (
    <span className="module-status-wrap">
      {status.available
        ? <span className="badge ok nowrap module-status" title={status.message}>{M} · ONLINE</span>
        : <span className="badge warn nowrap module-status" title={status.message}>{M} OFFLINE · BUILT-IN FALLBACK</span>}
      {status.clientCallsAModel === false && (
        <span className="badge neutral nowrap" title="The module client is scripted in this deployment — it calls no model">
          MODULE CLIENT · SCRIPTED · NO MODEL
        </span>
      )}
    </span>
  );
}

/**
 * The module run's flow (contract §4.3): "<MODULE> <VERB> · MODEL CALLED" / "· NO MODEL CALLED"
 * from the run's own flag. Returns null before a run is READY (modelCalled undefined); null renders
 * the NOT STATED left half.
 */
export function ModuleFlow({ module, verb, modelCalled, human, note }: {
  module: ModuleName | string; verb: string; modelCalled?: boolean | null; human: string; note?: string;
}) {
  if (modelCalled === undefined) return null;
  const base = `${module.toUpperCase()} ${verb.toUpperCase()}`;
  return (
    <GovFlow ai={base} aiLabel={`${base} · MODEL CALLED`} engineLabel={`${base} · NO MODEL CALLED`}
      modelDrafted={modelCalled} human={human} note={note} />
  );
}

/* ---------------------------------------------------------------- context bars */

const dealItem = (d: any, note?: string): EntityPickerItem => ({
  id: d.reference, label: d.reference, sublabel: d.counterpartyName ?? undefined,
  meta: note ? `${d.status ?? ""} · ${note}` : (d.status ?? undefined),
});

/**
 * The deal picker's items (contract §2.2): every deal (or those passing `filter`), with the active deal
 * listed first — marked "not eligible here" — when the filter leaves it out. The case head's Switch deal
 * picker and DealContextBar build the SAME list.
 */
export function dealPickerItems(deals: any[], deal: any | null, filter?: (d: any) => boolean): EntityPickerItem[] {
  const eligible = !deal || !filter || filter(deal);
  const list = (filter ? deals.filter((d) => filter(d)) : deals).map((d) => dealItem(d));
  if (deal && !list.some((i) => i.id === deal.reference)) list.unshift(dealItem(deal, eligible ? undefined : "not eligible here"));
  return list;
}

const dealStatusText = (d: any) => String(d?.status ?? "").replace(/_/g, " ");
/**
 * Why the active deal is outside a screen's deal filter. Only the sanctioned filter is about the
 * deal's STATUS; any other filter (syndicated deals: the structure) is phrased neutrally, so the
 * copy never blames a status that is not the reason.
 */
function ineligibleDealText(deal: any, filterLabel: string): React.ReactNode {
  if (filterLabel === SANCTIONED_LABEL) {
    return <><span className="ref">{deal.reference}</span> is {dealStatusText(deal)} — this screen works on {filterLabel}.</>;
  }
  return <><span className="ref">{deal.reference}</span> is not among the {filterLabel} — this screen works on {filterLabel}.</>;
}

/**
 * The one deal picker (contract §2.2): EntityPicker labelled "Deal" over every deal, recent first;
 * onChange → ctx.setDeal. Facts + Deal Workspace / Customer-360 links beside it. With `filter`, an
 * ineligible active deal is SAID so — the active deal is never silently replaced or auto-picked.
 * Registers itself while mounted so the topbar hides its deal chip.
 */
/**
 * The notice a deal-filtered screen shows when the active deal is outside its filter (extracted from
 * DealContextBar so the case frame — which renders no picker on the page — can still say it).
 */
export function DealEligibilityNotice({ deal, filter, filterLabel }: { deal: any | null; filter?: (d: any) => boolean; filterLabel?: string }) {
  if (!deal || !filter || filter(deal)) return null;
  return <Notice kind="warn">{ineligibleDealText(deal, filterLabel ?? "eligible deals")}</Notice>;
}

export function DealContextBar({ filter, filterLabel, label = "Deal" }: {
  filter?: (d: any) => boolean; filterLabel?: string; label?: string;
}) {
  const ctx = useApp();
  const { registerDealBar } = ctx;
  // Inside the case frame (contract §2.2) the case head IS the deal context: it registers as the deal bar
  // and owns the only deal picker (behind Switch deal), so this bar renders nothing — except the
  // eligibility notice of a deal-filtered screen.
  const frame = useCaseFrame();
  const framed = !!frame;
  useEffect(() => (framed ? undefined : registerDealBar()), [registerDealBar, framed]);
  const { deals, loading, error } = useDeals();
  const { deal } = useDeal();
  const eligible = !deal || !filter || filter(deal);
  const items = useMemo(() => dealPickerItems(deals, deal, filter), [deals, filter, deal]);
  if (framed) return <DealEligibilityNotice deal={deal} filter={filter} filterLabel={filterLabel} />;
  return (
    <div className="deal-bar" data-deal={ctx.ref ?? ""}>
      <div className="deal-bar-row">
        <EntityPicker label={label} items={items} value={ctx.ref ?? null} onChange={(id) => ctx.setDeal(id)}
          loading={loading && deals.length === 0} recentIds={ctx.recentDeals} placeholder="Select a deal"
          className="deal-bar-picker" />
        {deal && (
          <div className="deal-bar-facts">
            {deal.counterpartyName && <span className="deal-bar-cp" title="Counterparty">{deal.counterpartyName}</span>}
            <StatusChip status={deal.status} />
          </div>
        )}
        {ctx.ref && (
          <div className="deal-bar-links">
            {ctx.view !== "workspace" && <NavLink to="workspace">Deal Workspace <Fwd /></NavLink>}
            {ctx.view !== "customer360" && <NavLink to="customer360">Customer-360</NavLink>}
          </div>
        )}
      </div>
      {deal && <DealCaseFacts reference={deal.reference} deal={deal} />}
      {error && <DegradedNotice source="Deal list" error={error}>the picker cannot list deals</DegradedNotice>}
      {deal && !eligible && <DealEligibilityNotice deal={deal} filter={filter} filterLabel={filterLabel} />}
    </div>
  );
}

/* ---------------------------------------------------------------- case header facts (§2.2a) */

/** One label + figure pair; the basis is its title (desktop) and is repeated in the row's InfoDot (touch). */
export function CaseFact({ fact, k, title, tone, figure, value, children }: {
  fact: string; k: string; title: string; tone?: string;
  /** The figure behind a money fact — exposed as data-state / data-source / data-amount / data-currency for e2e. */
  figure?: CaseFigure | null;
  /** A non-money fact's machine-readable value (a grade, a due date), as data-value. */
  value?: string | null;
  children: React.ReactNode;
}) {
  return (
    <span className={`case-fact${tone ? ` case-fact-tone-${tone}` : ""}`} data-fact={fact} title={title}
      data-state={figure ? figure.state : figure === null ? "LOADING" : undefined}
      data-source={figure ? figure.source : undefined}
      data-amount={figure && figure.state === "STATED" ? String(figure.amount) : undefined}
      data-currency={figure && figure.state === "STATED" ? figure.currency : undefined}
      data-value={value ?? undefined}>
      <span className="case-fact-k">{k}</span>
      {children}
    </span>
  );
}

export function figureNode(f: CaseFigure) {
  if (f.state === "NOT_STATED") return <span className="case-fact-v not-stated">Not stated</span>;
  return (
    <span className="case-fact-v num">
      {fmt.money(f.amount, f.currency)}
      {f.alt && <span className="case-fact-alt"> · {fmt.money(f.alt.amount, f.alt.currency)}</span>}
    </span>
  );
}
export const figureTitle = (f: CaseFigure) => (f.state === "STATED" ? f.basis : f.reason);

/**
 * The case header facts under the deal picker (contract §2.2a; REVIEW-ASSESSMENT 4A.5 / 4A.7):
 * PROPOSED (the deal total as decision routing counts it — the routed basis once routed, else the
 * envelope's main-line total), EXISTING (the routed obligor aggregate, else Not stated), the grade of
 * record with the grade approved at sanction where they differ, and the rating validity. Every figure
 * is quoted in its own currency with its basis; nothing is added across currencies. A failed read says
 * which source failed — never a guessed figure. One InfoDot carries every basis for touch screens.
 */
export function DealCaseFacts({ reference, deal }: { reference: string; deal: any }) {
  const h = useCaseHeader(reference, deal?.status);
  const dec = h.decision.data;
  const rating = caseRating(h.summary.data, dec);
  const proposedLoading = h.decision.loading || (!dec?.routingBasis && h.envelope.loading);
  const proposed = proposedLoading ? null : proposedExposure(dec, h.envelope.data, deal, { decision: h.decision.error, envelope: h.envelope.error });
  const existing = h.decision.loading ? null : existingExposure(dec, h.decision.error);
  const validity = h.validity.loading ? null : validityText(h.validity.data, rating.ratingId);
  const failed = [
    h.decision.error && "credit decision", h.envelope.error && "deal envelope",
    h.summary.error && "rating", h.validity.error && "rating validity",
  ].filter(Boolean) as string[];
  const gradeTitle = rating.grade
    ? `Grade of record ${rating.grade}${rating.pd != null ? ` · PD ${fmt.pct(rating.pd, 2)}` : ""} — ${rating.confirmed ? "confirmed" : "NOT confirmed yet"}.`
      + (rating.sanctioned
        ? rating.sanctionDiffers
          ? ` The sanction was decided on ${rating.sanctionGrade ?? "a grade the decision does not state"}.`
          : " The same grade was approved at sanction."
        : "")
    : "Not rated yet.";
  const how: React.ReactNode = (
    <div className="stack">
      <div><b>Proposed.</b> {proposed ? figureTitle(proposed) : "Loading…"}
        {deal?.requestedAmount != null && <> Requested amount (captured input): {fmt.money(deal.requestedAmount, deal.currency ?? "")}.</>}</div>
      <div><b>Existing.</b> {existing ? figureTitle(existing) : "Loading…"}</div>
      <div><b>Incremental.</b> {INCREMENTAL_NOT_STATED}</div>
      <div><b>Rating.</b> {gradeTitle} The sanction grade is the decision&apos;s own grade, pinned when it was routed.</div>
      <div><b>Validity.</b> {validity ? validity.title || validity.label : "Loading…"}</div>
    </div>
  );
  return (
    <div className="case-facts" data-case-facts={reference}>
      <CaseFact fact="proposed" k="Proposed" title={proposed ? figureTitle(proposed) : "Loading"} figure={proposed}>
        {proposed ? figureNode(proposed) : <span className="case-fact-v not-stated">…</span>}
      </CaseFact>
      <CaseFact fact="existing" k="Existing" title={existing ? figureTitle(existing) : "Loading"} figure={existing}>
        {existing ? figureNode(existing) : <span className="case-fact-v not-stated">…</span>}
      </CaseFact>
      <CaseFact fact="grade" k="Grade" title={gradeTitle} value={h.summary.loading ? null : rating.grade ?? "NONE"}>
        {h.summary.loading ? <span className="case-fact-v not-stated">…</span>
          : rating.grade ? <><GradeBadge grade={rating.grade} />{!rating.confirmed && <span className="case-fact-alt">unconfirmed</span>}</>
          : <span className="case-fact-v not-stated">Not rated</span>}
      </CaseFact>
      {rating.sanctionDiffers && (
        <CaseFact fact="sanction-grade" k="At sanction" title={gradeTitle} value={rating.sanctionGrade ?? "NOT_STATED"}>
          {rating.sanctionGrade ? <GradeBadge grade={rating.sanctionGrade} /> : <span className="case-fact-v not-stated">NOT STATED</span>}
        </CaseFact>
      )}
      <CaseFact fact="validity" k="Rating" title={validity?.title ?? "Loading"} tone={validity?.tone === "neutral" ? undefined : validity?.tone}
        value={h.validity.loading ? null : h.validity.data?.dueDate ?? "NONE"}>
        <span className={`case-fact-v${validity && validity.tone === "neutral" ? " not-stated" : ""}`}>{validity?.label ?? "…"}</span>
        {validity && h.validity.data?.ratingId != null && rating.ratingId != null && h.validity.data.ratingId !== rating.ratingId && (
          <span className="case-fact-alt">of #{h.validity.data.ratingId}{h.validity.data.grade ? ` · ${h.validity.data.grade}` : ""}</span>
        )}
      </CaseFact>
      <InfoDot title="How these case facts are derived" text={how} align="right" />
      {failed.length > 0 && (
        <DegradedNotice source="Case header" error={failed.join(", ")}>these facts are not shown: {failed.join(", ")} could not be read</DegradedNotice>
      )}
    </div>
  );
}

/**
 * The counterparty picker (contract §2.3): EntityPicker over every counterparty; onChange →
 * ctx.setCounterparty. Defaults to the active deal's counterparty when none is chosen.
 */
export function CounterpartyContextBar({ filter, label = "Counterparty" }: { filter?: (c: any) => boolean; label?: string }) {
  const ctx = useApp();
  const { counterparties, loading, error } = useCounterparties();
  const { cpRef, cp, derivedFromDeal } = useCounterparty();
  const { deal } = useDeal();
  const items = useMemo(() => {
    const list = (filter ? counterparties.filter((c) => filter(c)) : counterparties).map((c) => ({
      id: String(c.reference ?? c.id), label: c.legalName ?? c.reference ?? String(c.id), sublabel: c.reference ?? undefined,
      meta: [c.recordType, c.lifecycleStatus].filter(Boolean).join(" · ") || undefined,
    }));
    return list;
  }, [counterparties, filter]);
  const value = cp ? String(cp.reference ?? cp.id) : (cpRef ?? null);
  // An explicit counterparty that is not the active deal's is SAID so (the shell clears the
  // explicit choice when the deal changes; one chosen afterwards may still differ on purpose).
  const dealCp = deal?.counterpartyRef ? String(deal.counterpartyRef) : undefined;
  const cpMismatch = !derivedFromDeal && !!value && !!dealCp && value !== dealCp && cpRef !== dealCp;
  // Inside the case frame the counterparty IS the deal's (a frame exists only when ctx.cp is unset or equals
  // it, contract §2.3): the bar is read-only, with "Another counterparty…" revealing today's picker. Picking
  // one sets ctx.cp, the frame condition fails and the page renders unframed — without remounting.
  const framed = !!useCaseFrame();
  const [pickOther, setPickOther] = useState(false);
  if (framed && !pickOther) {
    return (
      <div className="cp-bar cp-bar-locked" data-cp={value ?? ""} data-locked="true">
        <div className="deal-bar-row">
          <div className="deal-bar-facts">
            <span className="deal-bar-cp" title="Counterparty">{cp?.legalName ?? deal?.counterpartyName ?? value ?? "Counterparty not stated"}</span>
            {(cp?.reference ?? value) && <span className="ref" title="CIF">{cp?.reference ?? value}</span>}
            {cp?.lifecycleStatus && <StatusChip status={cp.lifecycleStatus} />}
            {deal && <span className="muted small">from deal <span className="ref">{deal.reference}</span></span>}
          </div>
          <div className="deal-bar-links">
            {value && ctx.view !== "counterparties" && <NavLink to="counterparties" opts={{ cp: value }}>Counterparty profile <Fwd /></NavLink>}
            <Button kind="subtle" size="sm" onClick={() => setPickOther(true)}>Another counterparty…</Button>
          </div>
        </div>
        {error && <DegradedNotice source="Counterparty list" error={error}>the counterparty's name cannot be read</DegradedNotice>}
      </div>
    );
  }
  return (
    <div className="cp-bar" data-cp={value ?? ""}>
      <div className="deal-bar-row">
        <EntityPicker label={label} items={items} value={value} onChange={(id) => ctx.setCounterparty(id)}
          loading={loading && counterparties.length === 0} placeholder="Select a counterparty" className="deal-bar-picker" />
        {cp && (
          <div className="deal-bar-facts">
            {cp.reference && <span className="ref">{cp.reference}</span>}
            {cp.lifecycleStatus && <StatusChip status={cp.lifecycleStatus} />}
            {derivedFromDeal && deal && <span className="muted small">from deal <span className="ref">{deal.reference}</span></span>}
          </div>
        )}
        {value && (
          <div className="deal-bar-links">
            {ctx.view !== "counterparties" && <NavLink to="counterparties" opts={{ cp: value }}>Counterparty profile <Fwd /></NavLink>}
            {deal && deal.counterpartyRef === (cp?.reference ?? cpRef) && <NavLink to="customer360">Customer-360</NavLink>}
          </div>
        )}
      </div>
      {error && <DegradedNotice source="Counterparty list" error={error}>the picker cannot list counterparties</DegradedNotice>}
      {cpMismatch && deal && (
        <Notice kind="warn">
          Active deal <span className="ref">{deal.reference}</span> belongs to {deal.counterpartyName ?? <span className="ref">{dealCp}</span>}
          {" "}— this screen shows <span className="ref">{value}</span>.{" "}
          <Button kind="subtle" size="sm" onClick={() => ctx.setCounterparty(dealCp)}>Use its counterparty</Button>
        </Notice>
      )}
    </div>
  );
}

/**
 * Body guard for deal-scoped screens (contract §2.2): no deal → "Pick a deal" with recent deals;
 * 404 → "Deal <ref> not found"; filtered out → the explanation; else children(ref, deal).
 */
export function RequireDeal({ children, title, sub, filter, filterLabel }: {
  children: (ref: string, deal: any) => React.ReactNode;
  title?: string; sub?: string; filter?: (d: any) => boolean; filterLabel?: string;
}) {
  const ctx = useApp();
  const { ref, deal, loading, error, errorStatus } = useDeal();
  // Inside the case frame the deal is the case head's (contract §2.2): the copy never says "pick one in
  // the Deal picker above" — the only picker is behind Switch deal.
  const framed = !!useCaseFrame();
  if (!ref) {
    const recent = ctx.recentDeals.slice(0, 5);
    return (
      <EmptyState glyph="◴" title={title ?? "Pick a deal"}
        sub={sub ?? "Choose a deal in the Deal picker above. It stays the active deal on every deal-scoped screen."}
        action={recent.length > 0 ? (
          <div className="btnrow recent-deals">
            {recent.map((r) => <Button key={r} kind="subtle" size="sm" onClick={() => ctx.setDeal(r)}>{r}</Button>)}
          </div>
        ) : <NavLink to="deals">Open the pipeline <Fwd /></NavLink>} />
    );
  }
  if (!deal && loading) return <LoadingState label={`Loading ${ref}`} />;
  if (!deal) {
    if (errorStatus === 404) {
      return <EmptyState glyph="?" title={`Deal ${ref} not found`}
        sub={framed ? "The link names a deal that does not exist. Use Switch deal in the case head." : "The link names a deal that does not exist. Pick another deal above."}
        action={<NavLink to="deals">Open the pipeline <Fwd /></NavLink>} />;
    }
    if (error) return <ErrorState what={`deal ${ref}`} error={error} status={errorStatus} />;
    return <LoadingState label={`Loading ${ref}`} />;
  }
  if (filter && !filter(deal) && framed) {
    const lbl = filterLabel ?? SANCTIONED_LABEL;
    return <EmptyState glyph="◴"
      title={lbl === SANCTIONED_LABEL ? `${ref} reads ${dealStatusText(deal)}` : `${ref} is not among the ${lbl}`}
      sub={lbl === SANCTIONED_LABEL
        ? `${ref} reads ${dealStatusText(deal)} — this screen works on ${lbl}; see Review & sanction for where the decision stands.`
        : `This screen works on ${lbl}; use Switch deal in the case head for another deal.`}
      action={lbl === SANCTIONED_LABEL ? <StageLink stage="review" kind="chip">Review &amp; sanction <Fwd /></StageLink> : undefined} />;
  }
  if (filter && !filter(deal)) {
    const lbl = filterLabel ?? SANCTIONED_LABEL;
    return <EmptyState glyph="◴"
      title={lbl === SANCTIONED_LABEL ? `${ref} is ${dealStatusText(deal)}` : `${ref} is not among the ${lbl}`}
      sub={`This screen works on ${lbl}. Pick one in the Deal picker above.`} />;
  }
  return <>{children(ref, deal)}</>;
}

/** Body guard for counterparty-scoped screens. */
export function RequireCounterparty({ children, title, sub }: {
  children: (cpRef: string, cp: any) => React.ReactNode; title?: string; sub?: string;
}) {
  const { cpRef, cp, loading, error } = useCounterparty();
  if (!cpRef) {
    return <EmptyState glyph="◴" title={title ?? "Pick a counterparty"}
      sub={sub ?? "Choose a counterparty in the picker above, or open a deal to use its counterparty."} />;
  }
  if (!cp && loading) return <LoadingState label={`Loading ${cpRef}`} />;
  if (!cp) {
    if (error) return <ErrorState what={`counterparty ${cpRef}`} error={error} />;
    return <EmptyState glyph="?" title={`Counterparty ${cpRef} not found`} sub="Pick another counterparty above." />;
  }
  return <>{children(cpRef, cp)}</>;
}

/* ---------------------------------------------------------------- page shell */

const LANE_ORDER: Lane[] = ["ai", "human", "det", "source"];

/**
 * True only when ctx.llmProvider names a LIVE provider (not "none", not unreadable, not loading).
 * The one test every AI-coloured shell element uses (PageHeader AI lane, Credit Intel launcher),
 * so they cannot disagree about whether a model can be called.
 */
export function providerIsLive(llmProvider: string | null | undefined): boolean {
  return typeof llmProvider === "string" && !!llmProvider && llmProvider.toLowerCase() !== "none";
}

/**
 * The one page-level AI state worth a word on screen: the page's AI capability is switched OFF on AI Governance,
 * so its suggestions are unavailable. Every other state needs no page chip — each AI output says what produced it
 * where it is shown (ProvenanceBadge / GovFlow), and the shell no longer advertises the lanes.
 */
function AiOffStatus({ capability }: { capability?: string }) {
  const { aiEnabled } = useApp();
  if (!capability || aiEnabled[capability] !== false) return null;
  return (
    <span className="badge neutral nowrap" data-lane="ai-off" title={`The ${capability} capability is switched off on AI Governance`}>
      AI suggestions off
    </span>
  );
}

export type PageHeaderProps = {
  /**
   * The governance lanes the page carries (contract §1.4). Recorded on the header as `data-lanes` (canonical
   * order) — not drawn as chips: the provenance a user needs is on each output itself.
   */
  lanes: Lane[];
  /** Kept for the call sites; no longer drawn. */
  laneLabels?: Partial<Record<Lane, string>>;
  /** The capability the AI lane reflects (defaults to the registry's aiCapability). */
  aiCapability?: string;
  /** Only for a sub-view; the title is otherwise the registry label. */
  title?: string;
  /** One line ≤ 140 chars; defaults to the registry purpose. */
  purpose?: string;
  /** Behind the single InfoDot; defaults to the registry info. */
  info?: React.ReactNode;
  /** "deal" → DealContextBar; "counterparty" → CounterpartyContextBar; a node → a labelled picker. */
  context?: "deal" | "counterparty" | "none" | React.ReactNode;
  dealFilter?: (d: any) => boolean;
  dealFilterLabel?: string;
  cpFilter?: (c: any) => boolean;
  /** At most two default-kind Buttons; the rest ghost/subtle. */
  actions?: React.ReactNode;
  /** Status chips under the purpose. */
  status?: React.ReactNode;
};

/**
 * Exactly one per routed screen, first child of its root (contract §1.1). Title, purpose and info
 * default to the screen registry, so a page that passes nothing still reads its own name.
 *
 * In the SECOND pane of a split-pane workbench (pane-context.ts, workbench-split.tsx) the same call renders a
 * compact pane header instead — `header.pane-header[data-pane="secondary"]`: the pane's own screen title (an h2,
 * never the page's h1) and the page's own actions, with no purpose, no context bar (the routed screen's header
 * beside it shows the deal), no stage tabs and no `.page-header` class, so exactly ONE page header is on screen.
 */
export function PageHeader({
  lanes, aiCapability, title, purpose, info, context, dealFilter, dealFilterLabel, cpFilter, actions, status,
}: PageHeaderProps) {
  const ctx = useApp();
  const pane = usePane();
  const viewKey = pane?.view ?? ctx.view;
  const meta = screenMeta(viewKey);
  useNomenclature();
  // Framed (case navigator): the stage's screens sit on the title row, as one row of tabs beside the title.
  const stageTabs = useCaseTabs();
  const framed = !!useCaseFrame();
  const t = termNode(title ?? meta?.label ?? "");
  const p = purpose ?? meta?.purpose;
  const inf = info ?? meta?.info;
  const cap = aiCapability ?? meta?.aiCapability;
  const laneSet = new Set(lanes.map((l) => normLane(l as LaneProp) as Lane));
  const laneData = LANE_ORDER.filter((l) => laneSet.has(l)).join(" ");
  if (pane?.role === "secondary") {
    return (
      <header className="pane-header" data-pane="secondary" data-view={viewKey} data-lanes={laneData || undefined}>
        <h2 className="pane-title">{t}</h2>
        {actions && <div className="pane-actions">{actions}</div>}
      </header>
    );
  }
  const aiOff = laneSet.has("ai") ? <AiOffStatus capability={cap} /> : null;
  // The Studio eyebrow: whose, as at when, for what. Its parts come from the page's own context — the workbench the
  // screen belongs to, the deal or counterparty in view and today's date (the figures on screen are read live) — and
  // never wrap inside themselves. A framed page has the case frame above it, which already says whose it is.
  const wb = workbenchOf(viewKey);
  const eyebrow = framed ? [] : [
    wb ? term(wb.label) : null,
    context === "deal" && ctx.ref ? ctx.ref : context === "counterparty" && ctx.cp ? ctx.cp : null,
    `As at ${new Date().toLocaleDateString("en-GB", { day: "2-digit", month: "short", year: "numeric" })}`,
  ].filter((x): x is string => !!x);
  let contextNode: React.ReactNode = null;
  if (context === "deal") contextNode = <DealContextBar filter={dealFilter} filterLabel={dealFilterLabel} />;
  else if (context === "counterparty") contextNode = <CounterpartyContextBar filter={cpFilter} />;
  else if (context && context !== "none") contextNode = context;
  return (
    <header className="page-header" data-view={ctx.view} data-lanes={laneData || undefined}>
      {eyebrow.length > 0 && (
        <div className="page-eyebrow">
          {eyebrow.map((part, i) => <span key={part}>{i > 0 && <span className="sep" aria-hidden="true">/</span>}{part}</span>)}
        </div>
      )}
      <div className="ph-top">
        <div className="ph-titles">
          <h1 className="page-title">{t}</h1>
          {inf && <InfoDot title={t} text={inf} />}
        </div>
        {stageTabs && <div className="ph-tabs">{stageTabs}</div>}
        {actions && <div className="ph-actions">{actions}</div>}
      </div>
      {p && <div className="ph-purpose">{p}</div>}
      {(aiOff || status) && (
        <div className="ph-meta">
          {aiOff}
          {status && <div className="ph-status">{status}</div>}
        </div>
      )}
      {contextNode && <div className="ph-context">{contextNode}</div>}
    </header>
  );
}

/* ---------------------------------------------------------------- maker-checker queue */

/**
 * A maker-checker pending queue (contract §7, used by Masters, BPP, Approval Rules, Model Builder,
 * Formula Builder, AI Governance). Each row expands to renderDiff; Approve stays disabled until the
 * diff has been opened once; Approve and Reject are GateButtons disabled for the maker with the
 * visible SoD reason. Approve takes an optional note, Reject a required reason (useConfirm).
 */
export function PendingApprovals<T>({
  items, rowKey, title = "Pending approvals", rule = "MAKER ≠ CHECKER", maker, describe, renderDiff,
  onApprove, onReject, loading, error, empty = "Nothing is waiting for approval.", reload,
}: {
  items: T[]; rowKey: (t: T) => string; title?: string; rule?: string;
  maker: (t: T) => string | null | undefined;
  describe: (t: T) => { title: React.ReactNode; subtitle?: React.ReactNode; submittedAt?: string; rationale?: string };
  renderDiff: (t: T) => React.ReactNode;
  onApprove: (t: T, note?: string) => Promise<unknown>;
  onReject: (t: T, reason: string) => Promise<unknown>;
  loading?: boolean; error?: string | null; empty?: string;
  /** Called after a successful decision (e.g. the parent's useAsync reload). */
  reload?: () => void;
}) {
  const { actor } = useApp();
  const { run, busy, refusal, refusalKind } = useAction();
  const [open, setOpen] = useState<Record<string, boolean>>({});
  const [seen, setSeen] = useState<Record<string, boolean>>({});
  const toggle = (k: string) => { setOpen((o) => ({ ...o, [k]: !o[k] })); setSeen((s) => ({ ...s, [k]: true })); };
  return (
    <div className="pending-approvals">
      <div className="pa-head">
        <HumanBadge label="MAKER-CHECKER" />
        <StatusChip status="PENDING" label={`${items.length} PENDING`} />
        <span className="pa-title">{title}</span>
        <span className="muted small">SoD · {rule}</span>
      </div>
      {refusal && <RefusalNotice message={refusal} rule={refusalKind === "sod" ? rule : undefined} kind={refusalKind ?? undefined} />}
      {error ? <ErrorState what={title.toLowerCase()} error={error} onRetry={reload} />
        : loading && items.length === 0 ? <LoadingState label={`Loading ${title.toLowerCase()}`} />
        : items.length === 0 ? <div className="muted pa-empty">{empty}</div>
        : items.map((t) => {
          const k = rowKey(t);
          const d = describe(t);
          const m = maker(t);
          const mine = !!m && !!actor && m.trim().toLowerCase() === actor.trim().toLowerCase();
          const sodText = mine ? `You (${actor}) submitted this — a different person must approve (SoD · ${rule})` : null;
          return (
            <Panel key={k} className="pa-row"
              title={<span>{d.title}{d.subtitle && <span className="muted small"> · {d.subtitle}</span>}</span>}
              right={<span className="muted small">by <span className="ref">{m ?? "—"}</span>{d.submittedAt ? ` · ${fmt.dateTime(d.submittedAt)}` : ""}</span>}>
              {d.rationale && <div className="pa-rationale"><span className="muted small">Rationale:</span> {d.rationale}</div>}
              <div className="btnrow">
                <Button kind="ghost" size="sm" onClick={() => toggle(k)}>{open[k] ? "Hide changes" : "Show changes"}</Button>
                <GateButton size="sm" allowed={!mine && !!seen[k]} busy={busy}
                  reason={sodText ?? (!seen[k] ? "Open the changes before approving" : null)}
                  onClick={() => run((input) => onApprove(t, input && input.note ? String(input.note) : undefined), {
                    confirm: { title: "Approve", confirmLabel: "Approve", fields: [{ name: "note", label: "Note (optional)", kind: "textarea" }] },
                    success: "Approved", reload,
                  })}>Approve</GateButton>
                <GateButton size="sm" kind="danger" allowed={!mine} busy={busy} reason={sodText}
                  onClick={() => run((input) => onReject(t, String(input?.reason ?? "")), {
                    confirm: { title: "Reject", tone: "danger", confirmLabel: "Reject", fields: [{ name: "reason", label: "Reason", kind: "textarea", required: true }] },
                    success: "Rejected", reload,
                  })}>Reject</GateButton>
              </div>
              {open[k] && <div className="pa-diff">{renderDiff(t)}</div>}
            </Panel>
          );
        })}
    </div>
  );
}
