/**
 * Approval Rules — a visual authoring surface for the SCORING_APPROVAL_POLICY master.
 *
 * The scoring (rating) approval is parameter-routed: an ORDERED, first-match-wins list of rules
 * resolves, for a scored rating, whether approval is required and by which authority. This screen
 * renders that policy as a reorderable stack of rule cards with a condition builder + a live
 * "simulate routing" panel — but SAVE still goes through the SAME generic master maker-checker flow
 * (submit a new version → a different approver approves). Policy changes are HUMAN-governed config
 * and never touch a figure: routing is a GATE, not a rating change.
 *
 * Vocabularies come from the platform, not from this file: the grade ladder is the governed master
 * scale (config /models/scales), segments are CODE_VALUE SEGMENT, jurisdictions are config's
 * profiles, and the approver authorities are the ranks the rating gate understands (authz
 * AUTHORITY_RANK, which mirrors risk-service). Each falls back to a LABELLED built-in default.
 * The policy states no currency: the engine compares the rating's EAD as a plain number, so
 * thresholds are shown as numbers in the deal's own currency — never as a rupee figure.
 */
import { useEffect, useMemo, useRef, useState } from "react";
import { config, masters, modelRepo, risk } from "../api";
import { useApp } from "../app-context";
import { AUTHORITY_RANK } from "../authz";
import { useCodes } from "../code-values";
import {
  AsyncState, Button, Card, CodeSelect, DegradedNotice, DeterministicBadge, EmptyState, ErrorState, Field, Fold, GateButton,
  HumanBadge, KeyValue, LoadingState, NavLink, Notice, PageHeader, Panel, PendingApprovals, RefusalNotice, Select, StatusChip,
  ValueView, formatScalar, humanizeKey, plainText, useAction, useAsync,
} from "../ui";
import { JsonDiff, masterDecision, NumberInput, RationaleBox } from "../config-forms";

const MASTER_TYPE = "SCORING_APPROVAL_POLICY";
const NEW_RECORD = "__new";

// Labelled fallback only: used when the governed master scale cannot be read (mirrors MasterScale).
const FALLBACK_GRADES = ["AAA", "AA", "A", "BBB", "BB", "B", "CCC", "CC", "C", "D"];
// The coarse model-score bands the rating path routes on (RiskService.scoreBand).
// ui-contract: allow raw-vocab — no CODE_VALUE domain SCORE_BAND
const SCORE_BANDS = ["STRONG", "ADEQUATE", "WEAK"];
// The authorities the rating-approval gate ranks, lowest first (authz mirrors risk-service).
const RANKED_AUTHORITIES = Object.keys(AUTHORITY_RANK).sort((a, b) => AUTHORITY_RANK[a] - AUTHORITY_RANK[b]);

type CondKind = "amount" | "int" | "bool" | "gradeSingle" | "gradeMulti" | "bandMulti" | "segmentMulti" | "jurisdictionMulti";
type CondDef = { key: string; label: string; kind: CondKind; hint?: string };

// The condition keys the risk-service ScoringApprovalPolicyClient understands. A rule matches
// when ALL of its present conditions hold; an empty {} is the catch-all default.
const CONDITIONS: CondDef[] = [
  { key: "exposureGte", label: "Exposure ≥", kind: "amount", hint: "the rating's EAD at or above · deal currency (the policy states none)" },
  { key: "exposureLte", label: "Exposure ≤", kind: "amount", hint: "the rating's EAD at or below · deal currency (the policy states none)" },
  { key: "gradeWorseThan", label: "Grade worse than", kind: "gradeSingle", hint: "strictly weaker than this rung of the master scale" },
  { key: "gradeIn", label: "Grade in", kind: "gradeMulti" },
  { key: "scoreBandIn", label: "Score band in", kind: "bandMulti" },
  { key: "overrideNotchesGte", label: "Override notches ≥", kind: "int", hint: "|manual notch move| at or above" },
  { key: "overriddenEq", label: "Overridden equals", kind: "bool" },
  { key: "segmentIn", label: "Segment in", kind: "segmentMulti" },
  { key: "jurisdictionIn", label: "Jurisdiction in", kind: "jurisdictionMulti" },
];
const CONDITION_BY_KEY: Record<string, CondDef> = Object.fromEntries(CONDITIONS.map((c) => [c.key, c]));

type Rule = { id: string; when: Record<string, any>; requireApproval: boolean; approverAuthority?: string };
type Draft = { uid: number; rule: Rule };
type Vocab = { grades: string[]; authorities: string[]; segments: string[]; jurisdictions: string[] };

let uidSeq = 0;
const nextUid = () => ++uidSeq;

// The engine's own flat fallback when no policy exists (ScoringApprovalPolicyClient.FLAT).
const FLAT_DEFAULT: Rule = { id: "default", when: {}, requireApproval: true, approverAuthority: "CREDIT_OFFICER" };

/** A new condition starts EMPTY (multi-selects as []), except a boolean, so the author states every value. */
function emptyCondValue(kind: CondKind): any {
  if (kind === "bool") return true;
  if (kind === "gradeMulti" || kind === "bandMulti" || kind === "segmentMulti" || kind === "jurisdictionMulti") return [];
  return "";
}

const isBlank = (v: any) => v == null || v === "" || (typeof v === "number" && Number.isNaN(v)) || (Array.isArray(v) && v.length === 0);

/** Split the loaded rules into ordered condition rules + the pinned conditionless default. */
function split(rules: Rule[]): { conds: Rule[]; dflt: Rule } {
  const isDefault = (r: Rule) => !r.when || Object.keys(r.when).length === 0;
  const dfltIdx = rules.findIndex(isDefault);
  if (dfltIdx < 0) return { conds: rules, dflt: { ...FLAT_DEFAULT } };
  return { conds: rules.filter((_, i) => i !== dfltIdx), dflt: rules[dfltIdx] };
}

/** What stops this rule set being submitted — the server stays authoritative. */
function problemsOf(conds: Draft[], dflt: Rule): Record<string, string[]> {
  const out: Record<string, string[]> = {};
  const all = [...conds.map((d) => ({ k: String(d.uid), r: d.rule, isDefault: false })), { k: "default", r: dflt, isDefault: true }];
  const ids = all.map((x) => x.r.id.trim());
  for (const { k, r, isDefault } of all) {
    const p: string[] = [];
    if (!r.id.trim()) p.push("needs a rule id");
    else if (ids.filter((i) => i === r.id.trim()).length > 1) p.push(`rule id ${r.id.trim()} is used twice`);
    if (!isDefault) {
      const keys = Object.keys(r.when || {});
      if (keys.length === 0) p.push("has no conditions — it would match every deal ahead of the rules below it");
      for (const c of keys) if (isBlank(r.when[c])) p.push(`${CONDITION_BY_KEY[c]?.label ?? humanizeKey(c)} needs a value`);
    }
    if (r.requireApproval && !r.approverAuthority) p.push("requires approval but names no approver authority");
    if (p.length) out[k] = p;
  }
  return out;
}

const grouped = (v: number) => new Intl.NumberFormat("en", { maximumFractionDigits: 2 }).format(v);

/* ------------------------------------------------------------------ plain-language rule list */

const listText = (v: any) => (Array.isArray(v) ? (v.length ? v.map((x) => formatScalar(x)).join(", ") : "—") : formatScalar(v));

/** One condition as a phrase: "exposure ≥ 10,000,000,000", "grade worse than BB", "segment in SME, MID". */
function conditionPhrase(k: string, v: any): string {
  switch (k) {
    case "exposureGte": return `exposure ≥ ${typeof v === "number" ? grouped(v) : formatScalar(v)}`;
    case "exposureLte": return `exposure ≤ ${typeof v === "number" ? grouped(v) : formatScalar(v)}`;
    case "gradeWorseThan": return `grade worse than ${formatScalar(v)}`;
    case "gradeIn": return `grade in ${listText(v)}`;
    case "scoreBandIn": return `score band in ${listText(v)}`;
    case "overrideNotchesGte": return `an override of ≥ ${formatScalar(v)} notch${v === 1 ? "" : "es"}`;
    case "overriddenEq": return v ? "the rating is overridden" : "the rating is not overridden";
    case "segmentIn": return `segment in ${listText(v)}`;
    case "jurisdictionIn": return `jurisdiction in ${listText(v)}`;
    default: return `${humanizeKey(k).toLowerCase()} ${plainText(v) || "—"}`;
  }
}

/** The rules the submission would store, as an ordered plain-language list (first match wins). */
function RuleSentenceList({ rules }: { rules: Rule[] }) {
  return (
    <ol className="cr-rule-list small">
      {rules.map((r, i) => {
        const conds = Object.entries(r.when || {});
        const outcome = r.requireApproval
          ? <>requires <b>{r.approverAuthority || "— (no authority named)"}</b> approval</>
          : <>no approval is required</>;
        return (
          <li key={`${i}:${r.id}`}>
            <span className="mono">{r.id || "(no id)"}</span>{" — "}
            {conds.length === 0
              ? <>Otherwise (every rating no rule above matched) → {outcome}</>
              : <>If {conds.map(([k, v]) => conditionPhrase(k, v)).join(" and ")} → {outcome}</>}
          </li>
        );
      })}
    </ol>
  );
}

/* ------------------------------------------------------------------ chip multi-select */

function ChipMulti({ options, value, onChange, label }: { options: string[]; value: any; onChange: (v: string[]) => void; label: string }) {
  const set = new Set<string>(Array.isArray(value) ? value : []);
  // Keep any stored value the vocabulary no longer lists, so editing never drops it silently.
  const shown = [...options, ...[...set].filter((v) => !options.includes(v))];
  const toggle = (o: string) => {
    const next = new Set(set);
    if (next.has(o)) next.delete(o); else next.add(o);
    onChange(shown.filter((x) => next.has(x)));
  };
  if (shown.length === 0) return <span className="muted small">No {label} values are configured.</span>;
  return (
    <div className="chip-row" role="group" aria-label={label}>
      {shown.map((o) => (
        <button key={o} type="button" aria-pressed={set.has(o)} className={`chip-toggle${set.has(o) ? " on" : ""}`} onClick={() => toggle(o)}>
          {o}{!options.includes(o) && " (not configured)"}
        </button>
      ))}
    </div>
  );
}

/* ------------------------------------------------------------------ condition value editor */

function CondValue({ def, value, onChange, vocab }: { def: CondDef; value: any; onChange: (v: any) => void; vocab: Vocab }) {
  if (def.kind === "amount" || def.kind === "int") {
    return (
      <div>
        <label>
          <span className="sr-only">{def.label}</span>
          <NumberInput value={value === "" ? undefined : value} placeholder={def.kind === "amount" ? "amount" : "notches"}
            onChange={(n) => onChange(n == null ? "" : n)} />
        </label>
        {def.kind === "amount" && typeof value === "number" && !Number.isNaN(value) && (
          <div className="muted small mt-4">{grouped(value)} · deal currency</div>
        )}
      </div>
    );
  }
  if (def.kind === "bool") {
    return <Select value={String(!!value)} onChange={(v) => onChange(v === "true")} options={["true", "false"]} ariaLabel={def.label} />;
  }
  if (def.kind === "gradeSingle") {
    return <Select value={value ?? ""} onChange={onChange} options={vocab.grades} placeholder="— grade —" autoSingle={false} ariaLabel={def.label} />;
  }
  const opts = def.kind === "gradeMulti" ? vocab.grades
    : def.kind === "bandMulti" ? SCORE_BANDS
    : def.kind === "segmentMulti" ? vocab.segments
    : vocab.jurisdictions;
  return <ChipMulti options={opts} value={value} onChange={onChange} label={def.label} />;
}

/* ------------------------------------------------------------------ single rule card */

function RuleCard({
  rule, index, count, isDefault, problems, showProblems, vocab, onChange, onRemove, onMove,
}: {
  rule: Rule; index: number; count: number; isDefault?: boolean; problems?: string[]; showProblems: boolean; vocab: Vocab;
  onChange: (r: Rule) => void; onRemove?: () => void; onMove?: (dir: -1 | 1) => void;
}) {
  const usedKeys = new Set(Object.keys(rule.when || {}));
  const available = CONDITIONS.filter((c) => !usedKeys.has(c.key));

  const setWhen = (k: string, v: any) => onChange({ ...rule, when: { ...rule.when, [k]: v } });
  const removeCond = (k: string) => {
    const next = { ...rule.when };
    delete next[k];
    onChange({ ...rule, when: next });
  };
  const authorityOpts = [...vocab.authorities, ...(rule.approverAuthority && !vocab.authorities.includes(rule.approverAuthority) ? [rule.approverAuthority] : [])];

  return (
    <div className={`rule-card${isDefault ? " is-default" : ""}`}>
      <div className="rule-card-head">
        <div className="row gap-6">
          <span className="rule-seq">{isDefault ? "↳ catch-all" : `#${index + 1}`}</span>
          <input className="rule-id-input" value={rule.id} placeholder="rule id" aria-label="Rule id"
            onChange={(e) => onChange({ ...rule, id: e.target.value })} />
          {isDefault && <StatusChip status="DEFAULT" label="NO CONDITIONS · MATCHES EVERYTHING" />}
        </div>
        {!isDefault && (
          <div className="row gap-6">
            <Button kind="subtle" size="sm" disabled={index === 0} ariaLabel="Move rule up" onClick={() => onMove?.(-1)}>↑</Button>
            <Button kind="subtle" size="sm" disabled={index === count - 1} ariaLabel="Move rule down" onClick={() => onMove?.(1)}>↓</Button>
            <Button kind="danger" size="sm" onClick={onRemove}>Remove</Button>
          </div>
        )}
      </div>

      {!isDefault && (
        <div className="rule-when">
          <div className="muted small mb-8">Matches when <b>ALL</b> of the following hold:</div>
          {Object.keys(rule.when || {}).length === 0 && (
            <div className="muted small">No conditions yet — add one below.</div>
          )}
          {Object.keys(rule.when || {}).map((k) => {
            const def = CONDITION_BY_KEY[k];
            if (!def) {
              return (
                <div className="cond-row" key={k}>
                  <span className="cond-key" title={k}>{humanizeKey(k)}</span>
                  <span className="small"><ValueView value={rule.when[k]} compact k={k} /></span>
                  <span className="cond-hint">a condition this editor does not know — kept as stored</span>
                </div>
              );
            }
            return (
              <div className="cond-row" key={k}>
                <span className="cond-key">{def.label}</span>
                <CondValue def={def} value={rule.when[k]} onChange={(v) => setWhen(k, v)} vocab={vocab} />
                <Button kind="subtle" size="sm" ariaLabel={`Remove ${def.label} condition`} onClick={() => removeCond(k)}>×</Button>
                {def.hint && <span className="cond-hint">{def.hint}</span>}
              </div>
            );
          })}
          {available.length > 0 && (
            <div className="row gap-6 mt-8">
              <span className="muted small">Add condition:</span>
              <Select value="" onChange={(v) => { if (v) setWhen(v, emptyCondValue(CONDITION_BY_KEY[v].kind)); }}
                options={available.map((c) => ({ code: c.key, label: c.label }))} placeholder="— pick a condition —"
                autoSingle={false} ariaLabel="Add condition" />
            </div>
          )}
        </div>
      )}

      <div className="rule-outcome">
        <span className="ask-check">
          <label>
            <input type="checkbox" checked={rule.requireApproval} aria-label="Require approval"
              onChange={(e) => onChange({ ...rule, requireApproval: e.target.checked })} />
            <span>Require approval</span>
          </label>
        </span>
        <Field label="Approver authority">
          <Select value={rule.approverAuthority ?? ""} disabled={!rule.requireApproval} autoSingle={false}
            onChange={(v) => onChange({ ...rule, approverAuthority: v })} options={authorityOpts}
            placeholder="— authority —" ariaLabel="Approver authority" />
        </Field>
      </div>
      {showProblems && problems && problems.length > 0 && (
        <Notice kind="warn">{isDefault ? "The catch-all" : `Rule #${index + 1}`} {problems.join("; ")}.</Notice>
      )}
    </div>
  );
}

/* ------------------------------------------------------------------ simulate routing panel */

function SimulatePanel({ vocab, jurOptions }: { vocab: Vocab; jurOptions: { code: string; label: string }[] }) {
  const [exposure, setExposure] = useState<number | undefined>(undefined);
  const [grade, setGrade] = useState("");
  const [overrideNotches, setOverrideNotches] = useState<number | undefined>(0);
  const [overridden, setOverridden] = useState(false);
  const [scoreBand, setScoreBand] = useState("");
  const [segment, setSegment] = useState("");
  const [jurisdiction, setJurisdiction] = useState("");
  const [result, setResult] = useState<{ matchedRuleId: string; requireApproval: boolean; requiredAuthority: string | null } | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<{ message: string; status?: number } | null>(null);

  const blocked = exposure == null ? "State the exposure / EAD to route" : !grade ? "Choose the grade of record to route" : null;

  // A read-only, non-persisting evaluation (no confirm, no audit): plain try/catch, the error is rendered.
  const simulate = async () => {
    if (blocked) return;
    setBusy(true); setErr(null);
    try {
      const r = await risk.simulateScoringApproval({
        exposure, grade, overrideNotches: overrideNotches ?? 0, overridden,
        segment: segment || undefined, jurisdiction: jurisdiction || undefined,
        scoreBand: scoreBand || undefined,
      });
      setResult(r);
    } catch (e: any) { setErr({ message: String(e?.message ?? e), status: e?.status }); setResult(null); } finally { setBusy(false); }
  };

  return (
    <Card title="Simulate routing"
      sub="Evaluates the ACTIVE (approved) policy for a hypothetical scored rating. Read-only and never persisted: your unsubmitted edits above are not included."
      right={<DeterministicBadge label="DETERMINISTIC · SIMULATION" />}>
      <div className="form-grid">
        <Field label="Exposure / EAD" required hint={exposure != null ? `${grouped(exposure)} · deal currency (the policy states none)` : "deal currency — the policy states none"}>
          <><NumberInput value={exposure} onChange={setExposure} placeholder="amount" /></>
        </Field>
        <Field label="Grade of record" required>
          <Select value={grade} onChange={setGrade} options={vocab.grades} placeholder="— grade —" autoSingle={false} ariaLabel="Grade of record" />
        </Field>
        <Field label="Score band">
          <Select value={scoreBand} onChange={setScoreBand} options={SCORE_BANDS} placeholder="(none)" autoSingle={false} ariaLabel="Score band" />
        </Field>
        <Field label="Override notches">
          <><NumberInput value={overrideNotches} onChange={setOverrideNotches} placeholder="0" /></>
        </Field>
        <Field label="Overridden">
          <span className="ask-check">
            <label>
              <input type="checkbox" checked={overridden} aria-label="Overridden" onChange={(e) => setOverridden(e.target.checked)} />
              <span className="muted small">{overridden ? "true" : "false"}</span>
            </label>
          </span>
        </Field>
        <Field label="Segment">
          <CodeSelect domain="SEGMENT" value={segment} onChange={setSegment} applyMasterDefault={false} autoSingle={false}
            placeholder="(any)" ariaLabel="Segment" />
        </Field>
        <Field label="Jurisdiction">
          <Select value={jurisdiction} onChange={setJurisdiction} options={jurOptions} placeholder="(any)" autoSingle={false} ariaLabel="Jurisdiction" />
        </Field>
      </div>
      <div className="btnrow mt-8">
        <GateButton allowed={!blocked} reason={blocked} busy={busy} onClick={simulate}>Simulate routing</GateButton>
      </div>
      {err && <ErrorState what="the routing simulation" error={err.message} status={err.status} onRetry={simulate} />}
      {result && (
        <Panel className="mt-8" title="Routing for this hypothetical rating" right={<DeterministicBadge label="DETERMINISTIC · NOT PERSISTED" />}>
          <KeyValue items={[
            ["Matched rule", <span className="ref">{result.matchedRuleId}</span>],
            ["Approval", result.requireApproval
              // tone override: a routing outcome, not a workflow status
              ? <StatusChip label="APPROVAL REQUIRED" tone="warn" />
              : <StatusChip label="NO APPROVAL REQUIRED" tone="neutral" />],
            ["Routed to", result.requiredAuthority ? <span className="ref">{result.requiredAuthority}</span> : "—"],
          ]} />
        </Panel>
      )}
    </Card>
  );
}

/* ------------------------------------------------------------------ main screen */

export default function ApprovalRules() {
  const { actor } = useApp();
  const { run, busy, refusal, refusalKind } = useAction();
  const active = useAsync<any[]>(() => masters.list(MASTER_TYPE), []);
  const pending = useAsync<any[]>(() => masters.pending(), []);
  const scales = useAsync(() => modelRepo.scales(), []);
  const jurs = useAsync<any[]>(() => config.jurisdictions(), []);
  const segmentCodes = useCodes("SEGMENT");

  const activeRecords = active.data || [];
  const pendingForType = (pending.data || []).filter((p: any) => p.masterType === MASTER_TYPE);
  const jurOptions = (jurs.data || []).map((j: any) => ({ code: String(j.code), label: `${j.code}${j.name ? ` · ${j.name}` : ""}` }));

  // The selected record — every record, including jurisdiction overrides, is reachable here.
  const [selected, setSelected] = useState<string>("");
  const [recordKey, setRecordKey] = useState("default");
  const [jurisdiction, setJurisdiction] = useState("");
  const [conds, setConds] = useState<Draft[]>([]);
  const [dflt, setDflt] = useState<Rule>({ ...FLAT_DEFAULT });
  const [rationale, setRationale] = useState("");
  const [attempted, setAttempted] = useState(false);
  const seededFrom = useRef<string | null>(null);

  // Default selection: the jurisdiction-agnostic "default" record, else the first.
  useEffect(() => {
    if (selected || activeRecords.length === 0) return;
    const pick = activeRecords.find((r) => r.recordKey === "default" && !r.jurisdiction) || activeRecords[0];
    setSelected(String(pick.id));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activeRecords.map((r) => r.id).join("|")]);

  const selectedRec = activeRecords.find((r) => String(r.id) === selected) || null;

  // Seed the editor from the selected record (and again when it reloads to a new version).
  useEffect(() => {
    if (!selectedRec) return;
    const token = `${selectedRec.id}:${selectedRec.version}`;
    if (seededFrom.current === token) return;
    seededFrom.current = token;
    const rules: Rule[] = Array.isArray(selectedRec.payload?.rules) ? selectedRec.payload.rules : [];
    const { conds: c, dflt: d } = split(rules);
    setConds(c.map((rule) => ({ uid: nextUid(), rule })));
    setDflt(d);
    setRecordKey(selectedRec.recordKey || "default");
    setJurisdiction(selectedRec.jurisdiction || "");
    setRationale("");
    setAttempted(false);
  }, [selectedRec]);

  const vocab: Vocab = useMemo(() => {
    const used = new Set<string>();
    for (const r of activeRecords) for (const rule of (r.payload?.rules || [])) if (rule?.approverAuthority) used.add(String(rule.approverAuthority));
    return {
      grades: scales.data?.masterScale?.length ? scales.data.masterScale : FALLBACK_GRADES,
      authorities: [...RANKED_AUTHORITIES, ...[...used].filter((a) => !RANKED_AUTHORITIES.includes(a))],
      segments: segmentCodes.map((c) => c.code),
      jurisdictions: (jurs.data || []).map((j: any) => String(j.code)),
    };
  }, [scales.data, activeRecords, segmentCodes, jurs.data]);

  const builtRules = useMemo(
    () => [...conds.map((d) => d.rule), dflt].map((r) => ({ ...r, id: r.id.trim(), when: { ...(r.when || {}) } })),
    [conds, dflt],
  );
  const builtPayload = useMemo(() => ({ rules: builtRules }), [builtRules]);
  const problems = useMemo(() => problemsOf(conds, dflt), [conds, dflt]);
  const problemCount = Object.values(problems).reduce((a, p) => a + p.length, 0);

  const key = recordKey.trim();
  const supersedes = activeRecords.find((r) => r.recordKey === key && (r.jurisdiction || "") === jurisdiction) || null;
  const keyError = attempted && !key ? "A record key is required ('default' is the base policy)" : null;
  const blockReason = !actor ? "Sign in as a named human first"
    : problemCount ? `${problemCount} rule problem(s) — see the rule cards`
    : !key ? "A record key is required"
    : supersedes && !rationale.trim() ? "Say why (a rationale is required when superseding)" : null;

  const move = (i: number, dir: -1 | 1) => {
    const j = i + dir;
    if (j < 0 || j >= conds.length) return;
    const next = [...conds];
    [next[i], next[j]] = [next[j], next[i]];
    setConds(next);
  };
  const updateCond = (uid: number, r: Rule) => setConds((cs) => cs.map((c) => (c.uid === uid ? { uid, rule: r } : c)));
  const removeCond = (uid: number) => setConds((cs) => cs.filter((c) => c.uid !== uid));
  const addRule = () => setConds((cs) => [...cs, { uid: nextUid(), rule: { id: `rule-${cs.length + 1}`, when: {}, requireApproval: true, approverAuthority: "" } }]);

  const reload = () => { active.reload(); pending.reload(); };

  const startNew = () => {
    // A new record (e.g. a jurisdiction override) starts from the rules on screen.
    setSelected(NEW_RECORD);
    setJurisdiction("");
    setRationale("");
    setAttempted(false);
  };
  const pickRecord = (id: string) => {
    if (id === NEW_RECORD) { startNew(); return; }
    seededFrom.current = null;
    setSelected(id);
  };

  const save = () => {
    setAttempted(true);
    if (blockReason) return;
    const body: any = { recordKey: key, payload: builtPayload };
    if (jurisdiction) body.jurisdiction = jurisdiction;
    if (rationale.trim()) body.comment = rationale.trim();
    run(() => masters.submit(MASTER_TYPE, body, actor), {
      success: (m: any) => `Submitted ${MASTER_TYPE}/${key}${jurisdiction ? ` · ${jurisdiction}` : ""} v${m?.version ?? "?"} for approval — a different person must approve it (SoD)`,
      onDone: () => { setRationale(""); setAttempted(false); seededFrom.current = null; reload(); },
    });
  };

  const recordOptions = [
    ...activeRecords.map((r) => ({
      code: String(r.id),
      label: `${r.recordKey} · ${r.jurisdiction || "all jurisdictions"} · v${r.version}`,
    })),
    { code: NEW_RECORD, label: "+ New record (starts from the rules on screen)" },
  ];

  return (
    <div className="grid">
      <PageHeader lanes={["human", "det"]} laneLabels={{ human: "MAKER-CHECKER", det: "DETERMINISTIC ROUTING" }}
        status={<span className="row gap-6">
          {selectedRec && <StatusChip status="ACTIVE" label={`ACTIVE v${selectedRec.version}`} />}
          {pending.data && <StatusChip status={pendingForType.length ? "PENDING" : "NONE"} label={`${pendingForType.length} PENDING`} />}
        </span>}
        context={
          <div className="form-grid">
            <Field label="Policy record" hint={selectedRec?.checker ? `approved by ${selectedRec.checker}` : undefined}>
              <Select value={selected} onChange={pickRecord} options={recordOptions} autoSingle={false}
                placeholder={active.loading ? "Loading records…" : "— choose a record —"} ariaLabel="Policy record" />
            </Field>
          </div>
        }
        actions={<>
          <NavLink to="cockpit" kind="chip">Decision Cockpit →</NavLink>
          <NavLink to="ratingmodifiers" kind="chip">Rating Modifiers →</NavLink>
          <NavLink to="masters" opts={{ focus: `type:${MASTER_TYPE}` }} kind="chip">Raw records in Master Data →</NavLink>
        </>} />

      {active.error && <ErrorState what="the scoring-approval policy" error={active.error} status={active.errorStatus} onRetry={active.reload} />}
      {!active.loading && !active.error && activeRecords.length === 0 && (
        <EmptyState glyph="⚖" title={`No active ${MASTER_TYPE}`}
          sub="Until one is approved the rating gate falls back to its flat default: approval required by a CREDIT_OFFICER. Add rules below and submit the first version."
          action={<NavLink to="masters" opts={{ focus: `type:${MASTER_TYPE}` }} kind="button">Open the type in Master Data →</NavLink>} />
      )}
      {scales.error && (
        <DegradedNotice source="The governed master scale" error={scales.error}>
          the grade choices use the built-in default ladder {FALLBACK_GRADES.join(" · ")} (labelled fallback)
        </DegradedNotice>
      )}
      {jurs.error && <DegradedNotice source="Jurisdiction profiles" error={jurs.error}>jurisdiction choices are not shown</DegradedNotice>}

      {/* ── pending queue (a different person approves) ── */}
      <Card title="Pending approval" sub="The pending payload is diffed against the active version it would supersede. The maker cannot decide their own submission.">
        <PendingApprovals<any>
          items={pendingForType} rowKey={(r) => String(r.id)} loading={pending.loading} error={pending.error}
          reload={reload} title="Scoring-approval policy versions" maker={(r) => r.maker}
          describe={(r) => ({
            title: <span className="ref">{r.recordKey}</span>,
            subtitle: `v${r.version} · ${r.jurisdiction || "all jurisdictions"}`,
            submittedAt: r.makerAt, rationale: r.comment || undefined,
          })}
          renderDiff={(r) => <PendingPolicyDiff rec={r} q={active} />}
          onApprove={(r, note) => masterDecision.approve(r.id, actor, note).then((x) => { seededFrom.current = null; return x; })}
          onReject={(r, reason) => masterDecision.reject(r.id, actor, reason)}
          empty="No scoring-approval policy version is waiting for approval." />
      </Card>

      {/* ── the rule matrix ── */}
      <Card title="Rule matrix · ordered · first-match-wins"
        sub="Top to bottom: the FIRST rule whose conditions all hold decides the routing. Reorder with ↑ / ↓; the catch-all default is pinned last. Routing is a gate: it never changes a grade, PD or price."
        right={<Button kind="ghost" onClick={addRule}>+ Add rule</Button>}>
        {active.loading && !active.data ? <LoadingState label="Loading the policy" /> : (
          <>
            {conds.map((d, i) => (
              <RuleCard key={d.uid} rule={d.rule} index={i} count={conds.length} vocab={vocab}
                problems={problems[String(d.uid)]} showProblems={attempted || Object.keys(d.rule.when || {}).length > 0}
                onChange={(nr) => updateCond(d.uid, nr)} onRemove={() => removeCond(d.uid)} onMove={(dir) => move(i, dir)} />
            ))}
            <RuleCard rule={dflt} index={conds.length} count={conds.length + 1} isDefault vocab={vocab}
              problems={problems.default} showProblems={attempted}
              onChange={(nr) => setDflt({ ...nr, when: {} })} />
          </>
        )}
      </Card>

      {/* ── save through maker-checker ── */}
      <Card title="Submit for approval"
        sub="Submitting queues a new master version for a DIFFERENT approver (segregation of duties). The active policy does not change until a second person approves."
        right={<HumanBadge label="MAKER-CHECKER" />}>
        <div className="form-grid">
          <Field label="Record key" required error={keyError} hint="'default' is the base policy; a jurisdiction makes it an override">
            <input value={recordKey} onChange={(e) => setRecordKey(e.target.value)} placeholder="default" />
          </Field>
          <Field label="Jurisdiction (optional override)">
            <Select value={jurisdiction} onChange={setJurisdiction} options={jurOptions} autoSingle={false}
              placeholder="(none — applies everywhere)" ariaLabel="Jurisdiction override" />
          </Field>
        </div>
        <div className="row small mb-8">
          {supersedes
            ? <StatusChip status="CHANGED" label={`SUPERSEDES v${supersedes.version}`} />
            : <StatusChip status="NEW" label="NEW RECORD" />}
          {problemCount > 0 && <StatusChip status="BLOCKED" label={`${problemCount} RULE PROBLEM(S)`} />}
        </div>
        <RationaleBox value={rationale} onChange={setRationale} show={attempted} required={!!supersedes}
          label={supersedes ? `Change rationale (required — supersedes v${supersedes.version})` : "Rationale (optional for a new record)"} />

        {supersedes ? (
          <Fold label={`Show the diff vs active v${supersedes.version}`}>
            <JsonDiff before={supersedes.payload} after={builtPayload} />
          </Fold>
        ) : (
          <div className="muted small">New record — nothing active under this key and jurisdiction, so there is no diff.</div>
        )}

        <Fold label={`Show what this policy says, in order (${builtRules.length} rule${builtRules.length === 1 ? "" : "s"} · first match wins)`}>
          <RuleSentenceList rules={builtRules} />
        </Fold>

        {refusal && <RefusalNotice message={refusal} kind={refusalKind ?? undefined} rule="MAKER ≠ CHECKER" />}
        <div className="btnrow mt-12">
          <GateButton allowed={!blockReason || !attempted} reason={attempted ? blockReason : null} busy={busy} onClick={save}>
            Submit for approval
          </GateButton>
        </div>
      </Card>

      {/* ── simulate routing (a read-only what-if over the ACTIVE policy) ── */}
      <Fold label="Show the routing simulator">
        <SimulatePanel vocab={vocab} jurOptions={jurOptions} />
      </Fold>
    </div>
  );
}

/** The PENDING payload against the active version of the same key + jurisdiction. */
function PendingPolicyDiff({ rec, q }: { rec: any; q: ReturnType<typeof useAsync<any[]>> }) {
  return (
    <AsyncState q={q} what="the active policy versions">
      {(rows) => {
        const match = rows.find((r) => r.recordKey === rec.recordKey && (r.jurisdiction || "") === (rec.jurisdiction || "")) || null;
        return (
          <div className="stack">
            <div className="small muted">
              {match ? `Supersedes active v${match.version} (approved by ${match.checker ?? "—"})` : "New record — nothing active under this key and jurisdiction"}
            </div>
            <JsonDiff before={match ? match.payload : null} after={rec.payload} />
          </div>
        );
      }}
    </AsyncState>
  );
}
