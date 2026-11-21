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
        { key: "k", header: keyHeader, value: (r) => r.k, render: (r) => <span title={r.k}>{humanizeKey(r.k)}</span> },
        { key: "v", header: valueHeader, align: "right", value: (r) => (isNum(r.v) ? r.v : plainText(r.v)),
          render: (r) => (isNum(r.v) ? <span className="num" title={String(r.v)}>{pct(r.v)}</span> : <ValueView value={r.v} compact />) },
      ]} />
  );
}

const allNum = (m: unknown): m is Record<string, number> => isPlain(m) && Object.keys(m).length > 0 && Object.values(m).every(isNum);

function CapitalSaReadout({ payload }: { payload: Record<string, any> }) {
  const tables: Array<[string, string, string]> = [
    ["unrated_risk_weights", "Segment", "Risk weight"],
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
          <div className="sub mb-8">{humanizeKey(k)}</div>
          <PctTable id={`pack-${k}`} map={payload[k]} keyHeader={kh} valueHeader={vh} />
        </div>
      ))}
      {scalarPct.length > 0 && (
        <div>
          <div className="sub mb-8">Factors</div>
          <KeyValue keyPrefix="capf" items={scalarPct.map(([k, v]) => [<span key={k} title={k}>{humanizeKey(k)}</span>, <span className="num">{pct(v)}</span>])} />
        </div>
      )}
      <Rest value={without(payload, shown)} />
    </div>
  );
}

/* ------------------------------------------------------------------------------ DOA_MATRIX */

type DoaTier = { _i: number; from: number | null; to: number | null; minGrade?: string; authority?: string;
  label?: string; composition?: string; committee?: boolean; quorum?: number; extra: Record<string, any> };

const UNBOUNDED = 1e300;

function DoaReadout({ payload }: { payload: Record<string, any> }) {
  const ccy = typeof payload.currency === "string" && payload.currency ? payload.currency : null;
  const levels: any[] = Array.isArray(payload.levels) ? payload.levels.filter(isPlain) : [];
  const known = ["max_amount", "min_grade", "authority", "committee_label", "composition", "committee", "quorum"];
  let prev: number | null = null;
  const tiers: DoaTier[] = levels.map((l, i) => {
    const to = isNum(l.max_amount) ? l.max_amount : null;
    const t: DoaTier = {
      _i: i, from: prev, to, minGrade: l.min_grade, authority: l.authority, label: l.committee_label,
      composition: l.composition, committee: l.committee, quorum: l.quorum, extra: without(l, known),
    };
    prev = to;
    return t;
  });
  const amt = (v: number) => (ccy ? fmt.money(v, ccy) : formatScalar(v));
  const band = (t: DoaTier) => {
    const top = t.to == null || t.to >= UNBOUNDED ? null : t.to;
    if (top == null) return t.from == null ? "Any amount" : `Above ${amt(t.from)}`;
    return t.from == null ? `Up to ${amt(top)}` : `${amt(t.from)} – ${amt(top)}`;
  };
  const bandTitle = (t: DoaTier) => (t.to == null || t.to >= UNBOUNDED ? "no upper limit" : (ccy ? fmt.moneyFull(t.to, ccy) : String(t.to)));
  const anyExtra = tiers.some((t) => Object.keys(t.extra).length > 0);
  return (
    <div className="stack gap-6">
      <div className="muted small">
        {ccy ? <>Amounts in the matrix currency, <b>{ccy}</b>.</> : <>The matrix states no currency — amounts are compared in the deal&apos;s own currency.</>}
      </div>
      <DataTable<DoaTier> id="pack-doa-tiers" minimal rows={tiers} rowKey={(t) => String(t._i)}
        columns={[
          { key: "_i", header: "Tier", align: "right", value: (t) => t._i + 1, render: (t) => <span className="mono">{t._i + 1}</span> },
          { key: "band", header: "Amount band", value: (t) => t.to ?? Number.MAX_VALUE, render: (t) => <span title={bandTitle(t)}>{band(t)}</span> },
          { key: "minGrade", header: "Grade condition", value: (t) => t.minGrade ?? "",
            render: (t) => (t.minGrade ? <span><span className="badge grade">{t.minGrade}</span> or better</span> : <span className="muted">Any grade</span>) },
          { key: "authority", header: "Authority", value: (t) => t.authority ?? "",
            render: (t) => <div><span className="mono">{t.authority ?? "—"}</span>{t.label && <div className="muted small">{t.label}</div>}</div> },
          { key: "quorum", header: "Quorum", value: (t) => (t.committee ? t.quorum ?? 0 : 0),
            render: (t) => (t.committee ? `Committee · ${t.quorum ?? "—"}` : t.committee === false ? "Single signatory" : formatScalar(t.quorum)) },
          { key: "composition", header: "Composition", sortable: false, render: (t) => <span className="small">{t.composition ?? "—"}</span> },
          ...(anyExtra ? [{ key: "extra", header: "Other", sortable: false, value: (t: DoaTier) => plainText(t.extra),
            render: (t: DoaTier) => <ValueView value={t.extra} compact /> }] : []),
        ]} />
      <Rest value={without(payload, ["levels", "currency"])} />
    </div>
  );
}

/* ------------------------------------------------------------------------------- dispatcher */

/** A rule pack's parameters for a human: a per-type readout where one matters, ValueView otherwise. */
export function PackReadout({ type, payload }: { type: string; payload: unknown }) {
  if (!isPlain(payload)) return <ValueView value={payload} />;
  if (type === "RATING_PD_MAP" && pdLadderOf(payload).length > 0) return <PdMapReadout payload={payload} />;
  if (type === "CAPITAL_SA") return <CapitalSaReadout payload={payload} />;
  if (type === "DOA_MATRIX" && Array.isArray(payload.levels)) return <DoaReadout payload={payload} />;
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

