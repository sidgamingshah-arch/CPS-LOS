/**
 * Read-side readouts for config payloads (contract §8A — read views never show JSON). Each readout
 * renders the fields it knows as a person reads them (a ladder, a table of bands, labelled chips) and
 * hands EVERY remaining field to ValueView, so nothing a record carries is lost.
 *
 *  - SelectorChips / selectorPlain   a model / template selector as "Jurisdiction · IN" chips, or Any.
 *  - PackReadout                     a rule pack's parameters: RATING_PD_MAP grade → PD ladder with the
 *                                    calibration provenance, CAPITAL_SA risk-weight tables, DOA_MATRIX
 *                                    tiers; any other type (and every unread field) through ValueView.
 *  - TemplateLinesReadout            a FINANCIAL_TEMPLATE's lines as one table (kind, key, label, formula).
 */
import type { ReactNode } from "react";
import { fmt } from "./api";
import { useCodes } from "./code-values";
import { DataTable, KeyValue, ValueView, formatScalar, humanizeKey, isOpaqueId, plainText, shortId } from "./ui";
import "./config-value-editor.css";

const isPlain = (v: unknown): v is Record<string, any> => v != null && typeof v === "object" && !Array.isArray(v);
const isNum = (v: unknown): v is number => typeof v === "number" && Number.isFinite(v);
const PCT = new Intl.NumberFormat("en-US", { maximumFractionDigits: 4 });
/** A fraction as a percentage, keeping small PDs readable (0.0003 → 0.03%). */
export const pct = (v: unknown) => (isNum(v) ? `${PCT.format(v * 100)}%` : formatScalar(v));

const without = (o: Record<string, any>, keys: string[]) =>
  Object.fromEntries(Object.entries(o).filter(([k]) => !keys.includes(k)));

/** The fields a readout did not render itself — still shown, never dropped (§8A.2). */
function Rest({ value, title = "Other parameters" }: { value: Record<string, any>; title?: string }) {
  if (!Object.keys(value).length) return null;
  return (
    <div className="mt-8">
      <div className="sub mb-8">{title}</div>
      <div className="vv-panel"><ValueView value={value} /></div>
    </div>
  );
}

/* ------------------------------------------------------------------------------- selector */

const SELECTOR_DOMAIN: Record<string, string> = { sector: "SECTOR", segment: "SEGMENT" };

function SelectorChip({ k, v }: { k: string; v: unknown }) {
  const codes = useCodes(SELECTOR_DOMAIN[k] ?? "");
  const code = typeof v === "string" ? v : plainText(v);
  const label = SELECTOR_DOMAIN[k] ? codes.find((c) => c.code === code)?.label ?? code : code;
  return <span className="badge neutral" title={`${k} = ${code}`}>{humanizeKey(k)} · {label}</span>;
}

/** A selector as labelled chips ("Jurisdiction · IN", "Sector · Manufacturing"); none → "Any". */
export function SelectorChips({ selector }: { selector: unknown }) {
  const entries = isPlain(selector) ? Object.entries(selector).filter(([, v]) => v !== "" && v != null) : [];
  if (!entries.length) return <span className="badge neutral" title="No selector — the most general match">Any</span>;
  return <span className="cr-selector">{entries.map(([k, v]) => <SelectorChip key={k} k={k} v={v} />)}</span>;
}

/** The selector's sort / filter / CSV text. */
export function selectorPlain(selector: unknown): string {
  const entries = isPlain(selector) ? Object.entries(selector).filter(([, v]) => v !== "" && v != null) : [];
  return entries.length ? entries.map(([k, v]) => `${humanizeKey(k)}: ${plainText(v, { full: true })}`).join(" · ") : "Any";
}

/* --------------------------------------------------------------------------- RATING_PD_MAP */

type PdRow = { grade: string; pd: number };

/** The grade → PD ladder of a RATING_PD_MAP (grades at the top level, or under `grades`). */
export function pdLadderOf(payload: Record<string, any>): PdRow[] {
  const src = isPlain(payload.grades) ? payload.grades : payload;
  return Object.entries(src).filter(([k, v]) => k !== "calibration" && isNum(v)).map(([grade, pd]) => ({ grade, pd: pd as number }));
}

function Mono({ v }: { v: unknown }) {
  if (v == null || v === "") return <span className="muted">—</span>;
  const s = String(v);
  return isOpaqueId(s) ? <span className="mono" title={s}>{shortId(s)}</span> : <span className="mono">{s}</span>;
}

/** The calibration provenance an Auto-scoring import stamps on a RATING_PD_MAP, as a labelled block. */
export function CalibrationProvenance({ cal }: { cal: Record<string, any> }) {
  const known = ["source", "modelCode", "revision", "revisionId", "revisionHash", "calibrationHash", "importedBy", "importedAt",
    "upstreamAuthors", "entityTypes", "gradeMap", "sourceGrades", "idempotencyKey"];
  const gradeMap = isPlain(cal.gradeMap) ? Object.entries(cal.gradeMap).map(([from, to]) => ({ from, to: String(to) })) : [];
  const sourceGrades = Array.isArray(cal.sourceGrades) ? cal.sourceGrades.filter(isPlain) as Array<{ grade?: string; pd?: number }> : [];
  const chips = (xs: unknown) => (Array.isArray(xs) && xs.length
    ? <span className="vv-chips">{xs.map((x, i) => <span key={i} className="badge neutral">{String(x)}</span>)}</span>
    : <span className="muted">—</span>);
  return (
    <div className="cr-prov">
      <div className="sub mb-8">Calibration provenance</div>
      <KeyValue keyPrefix="cal" items={[
        ["Source", cal.source === "AUTOSCORING" ? "Auto-scoring import" : formatScalar(cal.source)],
        ["Model", <span><Mono v={cal.modelCode} /> · revision {formatScalar(cal.revision, "revision")}</span>],
        ["Revision ID", <Mono v={cal.revisionId} />],
        ["Revision hash", <Mono v={cal.revisionHash} />],
        ["Calibration hash", <Mono v={cal.calibrationHash} />],
        ["Imported by", <span className="ref">{cal.importedBy ?? "—"}</span>],
        ["Imported at", cal.importedAt ? fmt.dateTime(cal.importedAt) : "—"],
        ["Upstream authors", chips(cal.upstreamAuthors)],
        ["Entity types", chips(cal.entityTypes)],
        ["Idempotency key", <Mono v={cal.idempotencyKey} />],
      ]} />
      {sourceGrades.length > 0 && (
        <div className="mt-8">
          <div className="muted small mb-4">The module&apos;s own grades and PDs</div>
          <DataTable id="cal-source-grades" minimal rows={sourceGrades.map((g, i) => ({ ...g, _i: i }))} rowKey={(r) => String(r._i)}
            columns={[
              { key: "grade", header: "Module grade", render: (r) => <span className="mono">{r.grade ?? "—"}</span> },
              { key: "pd", header: "PD", align: "right", value: (r) => r.pd ?? "", render: (r) => <span className="num">{pct(r.pd)}</span> },
            ]} />
        </div>
      )}
      {gradeMap.length > 0 && (
        <div className="mt-8">
          <div className="muted small mb-4">Internal grade → module grade it takes its PD from</div>
          <DataTable id="cal-grade-map" minimal rows={gradeMap} rowKey={(r) => r.from}
            columns={[
              { key: "from", header: "Internal grade", render: (r) => <span className="mono">{r.from}</span> },
              { key: "to", header: "Module grade", render: (r) => <span className="mono">{r.to}</span> },
            ]} />
        </div>
      )}
      <Rest value={without(cal, known)} title="Other provenance fields" />
    </div>
  );
}

function PdMapReadout({ payload }: { payload: Record<string, any> }) {
  const rows = pdLadderOf(payload);
  const shown = isPlain(payload.grades) ? ["grades", "calibration"] : ["calibration", ...rows.map((r) => r.grade)];
  return (
    <div className="stack gap-6">
      <DataTable id="pack-pd-ladder" minimal rows={rows} rowKey={(r) => r.grade}
        columns={[
          { key: "grade", header: "Grade", render: (r) => <span className="badge grade">{r.grade}</span> },
          { key: "pd", header: "Probability of default", align: "right", value: (r) => r.pd, render: (r) => <span className="num" title={String(r.pd)}>{pct(r.pd)}</span> },
        ]} />
      {isPlain(payload.calibration)
        ? <CalibrationProvenance cal={payload.calibration} />
        : <div className="muted small">Hand-authored — no calibration provenance (not an Auto-scoring import).</div>}
      <Rest value={without(payload, shown)} />
    </div>
  );
}

/* ------------------------------------------------------------------------------ CAPITAL_SA */

/** A map of fractions as a two-column table (key → %). */
function PctTable({ id, map, keyHeader, valueHeader }: { id: string; map: Record<string, any>; keyHeader: string; valueHeader: string }) {
  const rows = Object.entries(map).map(([k, v]) => ({ k, v }));
  return (
    <DataTable id={id} minimal rows={rows} rowKey={(r) => r.k}
      columns={[
        { key: "k", header: keyHeader, value: (r) => r.k, render: (r) => <span title={r.k}>{readoutLabel(r.k)}</span> },
        { key: "v", header: valueHeader, align: "right", value: (r) => (isNum(r.v) ? r.v : plainText(r.v)),
          render: (r) => (isNum(r.v) ? <span className="num" title={String(r.v)}>{pct(r.v)}</span> : <ValueView value={r.v} compact />) },
      ]} />
  );
}

/** Acronyms the shared key humaniser does not yet keep in these packs' keys ("crm_collateral_haircuts" → "CRM …"). */
const READOUT_ACRONYMS: Array<[RegExp, string]> = [[/\bsme\b/gi, "SME"], [/\bcrm\b/gi, "CRM"], [/\brw\b/gi, "RW"], [/\bmpbf\b/gi, "MPBF"]];
/** humanizeKey, keeping the credit acronyms of the readouts' own keys. */
export function readoutLabel(k: string): string {
  return READOUT_ACRONYMS.reduce((s, [re, to]) => s.replace(re, to), humanizeKey(k));
}

const allNum = (m: unknown): m is Record<string, number> => isPlain(m) && Object.keys(m).length > 0 && Object.values(m).every(isNum);

function CapitalSaReadout({ payload }: { payload: Record<string, any> }) {
  const tables: Array<[string, string, string]> = [
    ["unrated_risk_weights", "Exposure class", "Risk weight"],
    ["slotting_risk_weights", "Slotting category", "Risk weight"],
    ["crm_collateral_haircuts", "Collateral", "Haircut"],
  ];
  const present = tables.filter(([k]) => allNum(payload[k]));
  const scalarPct = Object.entries(payload).filter(([k, v]) => isNum(v) && /(rw|ccf|uplift|ratio|weight)/i.test(k));
  const shown = [...present.map(([k]) => k), ...scalarPct.map(([k]) => k)];
  return (
    <div className="stack gap-6">
      {present.map(([k, kh, vh]) => (
        <div key={k}>
          <div className="sub mb-8">{readoutLabel(k)}</div>
          <PctTable id={`pack-${k}`} map={payload[k]} keyHeader={kh} valueHeader={vh} />
        </div>
      ))}
      {scalarPct.length > 0 && (
        <div>
          <div className="sub mb-8">Factors</div>
          <KeyValue keyPrefix="capf" items={scalarPct.map(([k, v]) => [<span key={k} title={k}>{readoutLabel(k)}</span>, <span className="num">{pct(v)}</span>])} />
        </div>
      )}
      <Rest value={without(payload, shown)} />
    </div>
  );
}

/* ------------------------------------------------------------------------------ DOA_MATRIX */

/*
 * How decision-service routes on this matrix (DoaRouter.route + DoaExposure), which the readout must not misstate:
 *  - a tier has NO lower bound. Tiers are tried in order and the FIRST whose `amount <= max_amount` AND
 *    `grade at least min_grade` both hold sets the authority, so a small deal with a weak grade routes to a later
 *    tier; a deal that meets no tier goes to BOARD_COMMITTEE; with `deviation_escalates_one_level` a policy
 *    deviation then lifts the authority one level.
 *  - the amount is the deal's routed exposure in the MATRIX currency (never the deal's own): the pack's `currency`
 *    (or `matrix_currency`); else the jurisdiction's configured DOA currency (helix.decision.doa.jurisdiction-currency,
 *    default IN-RBI=INR, AE-CBUAE=AED); else limit-service's FX base. Every facility is converted at limit-service FX.
 *    decision-service SERVES that resolution on GET /api/decisions/doa/ladder (matrixCurrency + matrixCurrencySource,
 *    from DoaExposure.matrixCurrency itself), and the readout names the served value; the mirrored default map below
 *    is only an OFFLINE FALLBACK for when the ladder cannot be read, and says so on screen.
 *  - credit-decision routing lifts a committee-class authority (CREDIT_COMMITTEE, BOARD_COMMITTEE) to a committee
 *    with quorum = max(2, the level's declared quorum, committee_default_quorum) (DoaRouter.enforceCommitteeClass).
 */

type DoaTier = { _i: number; to: number | null; minGrade?: string; authority?: string;
  label?: string; composition?: string; committee?: boolean; quorum?: number; extra: Record<string, any> };

const UNBOUNDED = 1e300;
/**
 * OFFLINE FALLBACK ONLY: decision-service's DEFAULT `helix.decision.doa.jurisdiction-currency` (DoaExposure), mirrored
 * so a currency-less matrix can still be named when the DoA ladder (the served resolution) cannot be read. A deployment
 * can override the property, so a screen using this says it is the default configuration, not the served answer.
 */
const DOA_DEFAULT_JURISDICTION_CCY: Record<string, string> = { "IN-RBI": "INR", "AE-CBUAE": "AED" };
const DOA_CCY_PROPERTY = "helix.decision.doa.jurisdiction-currency";
/** Authorities.COMMITTEE_CLASS (decision-service). */
const COMMITTEE_CLASS = new Set(["CREDIT_COMMITTEE", "BOARD_COMMITTEE"]);
/** Authorities.GRADES — the worst grade; "D or better" admits every grade (an unknown grade ranks as the worst). */
const WORST_GRADE = "D";

/**
 * decision-service's resolution of a matrix's currency — GET /api/decisions/doa/ladder's `matrixCurrency` /
 * `matrixCurrencySource` / `matrixCurrencyProblem` (DoaExposure.matrixCurrency, the call routing makes). The caller
 * passes it only for the pack the ladder was read for; `unavailable` says why it has none (still loading, the ladder
 * read failed, or it describes another pack), and the readout then falls back to the mirrored default, labelled.
 */
export type DoaMatrixCurrency = {
  currency?: string | null; source?: string | null; problem?: string | null; unavailable?: string | null;
};

const ccyOf = (v: unknown) => (typeof v === "string" && v.trim() ? v.trim().toUpperCase() : null);
const DOA_DEFAULT_TEXT = Object.entries(DOA_DEFAULT_JURISDICTION_CCY).map(([k, v]) => `${v} for ${k}`).join(", ");

/** The matrix currency and the sentence that says where it comes from — what routing does, never a guess. */
function doaCurrency(payload: Record<string, any>, jurisdiction?: string, resolved?: DoaMatrixCurrency | null): { ccy: string | null; note: ReactNode } {
  const fx = "Every facility is converted into it at limit-service FX before routing.";
  const declared = ccyOf(payload.currency) ?? ccyOf(payload.matrix_currency);
  if (declared) return { ccy: declared, note: <>Amounts in the matrix currency, <b>{declared}</b>. {fx}</> };
  const served = resolved && !resolved.unavailable ? resolved : null;
  const server = ccyOf(served?.currency);
  if (server && served?.source === "FX_BASE") {
    return { ccy: server, note: <span title="decision-service · GET /api/decisions/doa/ladder (matrixCurrencySource FX_BASE)">
      Amounts in <b>{server}</b> — limit-service&apos;s FX base; the pack states no currency and the jurisdiction has no
      configured DOA currency. {fx}</span> };
  }
  if (server && served?.source === "JURISDICTION_DEFAULT") {
    return { ccy: server, note: <span title={`decision-service · GET /api/decisions/doa/ladder (matrixCurrencySource JURISDICTION_DEFAULT, ${DOA_CCY_PROPERTY})`}>
      Amounts in <b>{server}</b> — the jurisdiction&apos;s default; the pack states no currency. {fx}</span> };
  }
  if (served && !server && served.source === "UNRESOLVED") {
    return { ccy: null, note: <span title="decision-service · GET /api/decisions/doa/ladder (matrixCurrencySource UNRESOLVED)">
      The pack states no currency, the jurisdiction has no configured DOA currency and decision-service could not read
      limit-service&apos;s FX base{served.problem ? <> ({served.problem})</> : null}, so no matrix currency can be named — routing on this
      matrix is refused until one can.</span> };
  }
  // OFFLINE FALLBACK: no served answer for this pack — name decision-service's DEFAULT configuration, and say so.
  // (A served PACK source while THIS payload declares no currency describes another revision, not this pack.)
  const why = resolved?.unavailable
    || (served?.source === "PACK" ? "its answer is for a revision that declares its own currency" : "the DoA ladder was not read");
  const j = jurisdiction ? jurisdiction.trim().toUpperCase() : "";
  const byDefault = j ? DOA_DEFAULT_JURISDICTION_CCY[j] : undefined;
  const fallback = <span className="muted"> Offline fallback — decision-service&apos;s resolved currency is not available ({why}); this
    names its default {DOA_CCY_PROPERTY}, which a deployment can override.</span>;
  if (byDefault) {
    return { ccy: byDefault, note: <span title={`${DOA_CCY_PROPERTY} (decision-service default: ${DOA_DEFAULT_TEXT})`}>
      The pack states no currency, so routing compares in <b>{byDefault}</b>, {j}&apos;s DOA currency in decision-service&apos;s default
      configuration. {fx}{fallback}</span> };
  }
  return { ccy: null, note: <span title={DOA_CCY_PROPERTY}>
    The pack states no currency, so routing compares in the jurisdiction&apos;s configured DOA currency (decision-service&apos;s
    default: {DOA_DEFAULT_TEXT}), or in limit-service&apos;s FX base currency when the jurisdiction has none. {fx}{fallback}</span> };
}

function DoaReadout({ payload, jurisdiction, matrixCurrency }: { payload: Record<string, any>; jurisdiction?: string; matrixCurrency?: DoaMatrixCurrency | null }) {
  const { ccy, note } = doaCurrency(payload, jurisdiction, matrixCurrency);
  const levels: any[] = Array.isArray(payload.levels) ? payload.levels.filter(isPlain) : [];
  const known = ["max_amount", "min_grade", "authority", "committee_label", "composition", "committee", "quorum"];
  const tiers: DoaTier[] = levels.map((l, i) => ({
    _i: i, to: isNum(l.max_amount) ? l.max_amount : null, minGrade: l.min_grade, authority: l.authority, label: l.committee_label,
    composition: l.composition, committee: l.committee, quorum: l.quorum, extra: without(l, known),
  }));
  const amt = (v: number) => (ccy ? fmt.money(v, ccy) : formatScalar(v));
  const unbounded = (t: DoaTier) => t.to == null || t.to >= UNBOUNDED;
  // A ceiling only: the router has no lower bound, so a "from – to" band would misstate which deals a tier takes.
  const ceiling = (t: DoaTier) => (unbounded(t) ? "Any amount" : `Up to ${amt(t.to as number)}`);
  const ceilingTitle = (t: DoaTier) => (unbounded(t) ? "No upper limit" : `amount ≤ ${ccy ? fmt.moneyFull(t.to as number, ccy) : formatScalar(t.to)}`);
  const packDefaultQuorum = isNum(payload.committee_default_quorum) ? payload.committee_default_quorum : 2;
  const quorum = (t: DoaTier): { text: string; title?: string } => {
    const declared = isNum(t.quorum) ? t.quorum : 0;
    if (t.authority && COMMITTEE_CLASS.has(String(t.authority).toUpperCase())) {
      const q = Math.max(2, declared, packDefaultQuorum);
      return { text: `Committee · quorum ${q}`, title: `A committee-class authority: credit-decision routing convenes a committee with quorum max(2, declared ${declared || "none"}, default ${packDefaultQuorum}) = ${q}${t.committee ? "" : " (the pack does not flag this tier as a committee)"}.` };
    }
    if (t.committee) return { text: `Committee · quorum ${Math.max(1, declared || packDefaultQuorum)}` };
    return { text: "Single signatory" };
  };
  const anyExtra = tiers.some((t) => Object.keys(t.extra).length > 0);
  const escalates = payload.deviation_escalates_one_level === true;
  return (
    <div className="stack gap-6">
      <div className="muted small">{note}</div>
      <div className="muted small" data-doa-rule>
        Tiers are tried in order; the first whose ceiling and grade condition the deal meets applies, so a smaller deal with a
        weaker grade can route to a later tier. A deal that meets no tier goes to BOARD_COMMITTEE.
        {escalates ? " A policy deviation then escalates the authority one level." : ""}
      </div>
      <DataTable<DoaTier> id="pack-doa-tiers" minimal rows={tiers} rowKey={(t) => String(t._i)}
        columns={[
          { key: "_i", header: "Tier", align: "right", sortable: false, value: (t) => t._i + 1, render: (t) => <span className="mono">{t._i + 1}</span> },
          { key: "ceiling", header: "Amount ceiling", sortable: false, value: (t) => (unbounded(t) ? "Any amount" : ceilingTitle(t)),
            render: (t) => <span title={ceilingTitle(t)}>{ceiling(t)}</span> },
          { key: "minGrade", header: "Grade condition", sortable: false, value: (t) => t.minGrade ?? "",
            render: (t) => (t.minGrade
              ? <span><span className="badge grade">{t.minGrade}</span> or better{String(t.minGrade).toUpperCase() === WORST_GRADE ? <span className="muted small"> (any grade)</span> : null}</span>
              : <span className="muted">Any grade</span>) },
          { key: "authority", header: "Authority", sortable: false, value: (t) => t.authority ?? "",
            render: (t) => <div><span className="mono">{t.authority ?? "—"}</span>{t.label && <div className="muted small">{t.label}</div>}</div> },
          { key: "quorum", header: "Quorum", sortable: false, value: (t) => quorum(t).text,
            render: (t) => { const q = quorum(t); return <span title={q.title}>{q.text}</span>; } },
          { key: "composition", header: "Composition", sortable: false, render: (t) => <span className="small">{t.composition ?? "—"}</span> },
          ...(anyExtra ? [{ key: "extra", header: "Other", sortable: false, value: (t: DoaTier) => plainText(t.extra),
            render: (t: DoaTier) => <ValueView value={t.extra} compact /> }] : []),
        ]} />
      <Rest value={without(payload, ["levels", "currency", "matrix_currency"])} />
    </div>
  );
}

/* ------------------------------------------------------------------------------- dispatcher */

/**
 * A rule pack's parameters for a human: a per-type readout where one matters, ValueView otherwise.
 * `jurisdiction` (the pack's) and `matrixCurrency` (decision-service's resolved DOA currency, when the caller
 * has it) let a DOA_MATRIX that declares no currency name the one routing actually compares in.
 */
export function PackReadout({ type, payload, jurisdiction, matrixCurrency }: {
  type: string; payload: unknown; jurisdiction?: string; matrixCurrency?: DoaMatrixCurrency | null;
}) {
  if (!isPlain(payload)) return <ValueView value={payload} />;
  if (type === "RATING_PD_MAP" && pdLadderOf(payload).length > 0) return <PdMapReadout payload={payload} />;
  if (type === "CAPITAL_SA") return <CapitalSaReadout payload={payload} />;
  if (type === "DOA_MATRIX" && Array.isArray(payload.levels)) return <DoaReadout payload={payload} jurisdiction={jurisdiction} matrixCurrency={matrixCurrency} />;
  return <div className="vv-panel"><ValueView value={payload} /></div>;
}

/* ---------------------------------------------------------------------- FINANCIAL_TEMPLATE */

type LineRow = { kind: string; key: string; label?: string; formula?: string; extra: Record<string, any>; _i: number };

/** A financial template's lines (input / derived / ratio) as one table, plus its selector and map. */
export function TemplateLinesReadout({ payload }: { payload: unknown }) {
  if (!isPlain(payload)) return <ValueView value={payload} />;
  const groups: Array<[string, string]> = [["extraInputLines", "Input"], ["extraDerivedLines", "Derived"], ["extraRatios", "Ratio"]];
  const rows: LineRow[] = [];
  for (const [k, kind] of groups) {
    for (const l of Array.isArray(payload[k]) ? payload[k] : []) {
      if (!isPlain(l)) continue;
      rows.push({ kind, key: String(l.key ?? ""), label: l.label, formula: l.formula, extra: without(l, ["key", "label", "formula"]), _i: rows.length });
    }
  }
  const map = isPlain(payload.extractionMap) ? Object.entries(payload.extractionMap).map(([from, to]) => ({ from, to: plainText(to, { full: true }) })) : [];
  const anyExtra = rows.some((r) => Object.keys(r.extra).length > 0);
  return (
    <div className="stack gap-6">
      <KeyValue keyPrefix="tpl" items={[
        ["Template", <span><span className="ref">{payload.templateKey ?? "—"}</span>{payload.displayName ? ` · ${payload.displayName}` : ""}</span>],
        ["Applies to", <SelectorChips selector={payload.selector} />],
        ["Lines", `${rows.filter((r) => r.kind === "Input").length} input · ${rows.filter((r) => r.kind === "Derived").length} derived · ${rows.filter((r) => r.kind === "Ratio").length} ratios`],
      ]} />
      {rows.length > 0 ? (
        <DataTable<LineRow> id="tpl-lines" minimal={rows.length <= 12} rows={rows} rowKey={(r) => String(r._i)}
          columns={[
            { key: "kind", header: "Kind", nowrap: true },
            { key: "key", header: "Key", render: (r) => <span className="mono">{r.key || "—"}</span> },
            { key: "label", header: "Label", render: (r) => r.label ?? <span className="muted">—</span> },
            { key: "formula", header: "Formula", render: (r) => (r.formula ? <span className="mono small">{r.formula}</span> : <span className="muted">— (an input line)</span>) },
            ...(anyExtra ? [{ key: "extra", header: "Other", sortable: false, value: (r: LineRow) => plainText(r.extra),
              render: (r: LineRow) => <ValueView value={r.extra} compact /> }] : []),
          ]} />
      ) : <div className="muted small">No extra lines — the template uses the canonical chart as is.</div>}
      {map.length > 0 && (
        <div>
          <div className="muted small mb-4">Extraction map · {map.length} field{map.length === 1 ? "" : "s"}</div>
          <DataTable id="tpl-extraction-map" minimal={map.length <= 12} rows={map} rowKey={(r) => r.from} initialPageSize={10}
            columns={[
              { key: "from", header: "Extraction field", render: (r) => <span className="mono">{r.from}</span> },
              { key: "to", header: "Canonical key", render: (r) => <span className="mono">{r.to}</span> },
            ]} />
        </div>
      )}
      <Rest value={without(payload, ["templateKey", "displayName", "selector", "extraInputLines", "extraDerivedLines", "extraRatios", "extractionMap"])} />
    </div>
  );
}

