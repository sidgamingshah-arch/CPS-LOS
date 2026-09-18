/**
 * Model Builder — author and govern scoring-model definitions (MODEL_DEFINITION
 * master). A model is selected by jurisdiction/sector/segment and holds sections
 * (qualitative + quantitative) of typed questions (DROPDOWN / INPUT / NUMBER /
 * ITERATIVE) with visibility rules, min/max-answered constraints, master-driven
 * options and a weighted composite -> band. Definitions go through maker-checker;
 * the resolve tester shows which model a given deal profile would get.
 *
 * GOVERNANCE POSTURE. This screen is a HUMAN authoring surface over DETERMINISTIC config:
 * a named maker composes the model, the payload gate refuses a malformed one BEFORE it is
 * versioned, a DIFFERENT named checker approves a readable component diff, and the scoring the
 * model then drives is pure arithmetic. Nothing here is AI-assisted and nothing here is gated on
 * an AI capability — the model builder must stay reachable with every AI capability switched off,
 * so it is deliberately absent from AI_BY_NAV and its chrome is HUMAN -> HUMAN -> DETERMINISTIC
 * rather than the AI -> HUMAN flow the suggest/confirm screens carry.
 *
 * TWO DELIBERATE DIFFERENCES FROM ITS SIBLING, FormulaBuilder.tsx (the precedent for a
 * purpose-built authoring screen over the generic master engine):
 *
 *  1. NO MIRROR. FormulaBuilder has to duplicate the server's grammar and validation rules in the
 *     browser because no endpoint validates a formula, and it therefore never BLOCKS a submit on a
 *     client finding (a drifted mirror must not be able to refuse a legitimate template).
 *     MODEL_DEFINITION has `POST /api/models/validate`, which runs the SAME validator instance the
 *     submit path enforces — so the findings on this screen are the server's own verdict, there is
 *     no second copy of the rules to drift, and blocking a submit we already know would be refused
 *     is honest rather than presumptuous. The block is keyed to the payload the verdict was
 *     computed for, so an in-flight check can never refuse an already-fixed model.
 *  2. THE CHECKER READS COMPONENTS, NOT JSON. The pending queue renders a component-level change
 *     table ("Parameter 'leverage' - weight 0.40 -> 0.55"), keyed by each component's own key so a
 *     reordered section does not read as every parameter changing. The raw JSON diff is one click
 *     away, never the default.
 *
 * The default editor is a STRUCTURED form (top-level fields · repeatable sections ·
 * repeatable parameters with type-aware option / score-band / repeating-group
 * editors). A "Raw JSON" toggle is kept as an escape hatch for power users and for
 * fine-tuning the parts the structured form deliberately preserves untouched
 * (constraints + scoring bands). The structured form edits the real payload object
 * graph in place, so every key it does not model (constraints, scoring, any future
 * field) round-trips faithfully — the JSON the backend receives is unchanged.
 */
import { useEffect, useMemo, useState } from "react";
import {
  masters, models, modelRepo,
  type ModelRepositoryRow, type ModelScales, type ModelSelectorPreview, type ModelValidationReport,
} from "../api";
import { useApp } from "../app-context";
import {
  Badge, Button, Card, DeterministicBadge, EmptyState, Field, HumanBadge, InfoDot, Unchanged, useAsync,
} from "../ui";
import { JsonDiff, NumberInput, PayloadView, RationaleBox } from "../config-forms";

const STARTER = {
  modelKey: "my-model-v1",
  displayName: "My Model",
  selector: { jurisdiction: null, sector: null, segment: null },
  constraints: { minAnswered: 2, maxAnswered: 30, mandatory: ["q_lead"] },
  scoring: { bands: [{ band: "STRONG", min: 67 }, { band: "ADEQUATE", min: 45 }, { band: "WEAK", min: 0 }] },
  // Model-level PD + the two scale mappings. Every declared band must map (a half-authored
  // mapping is refused at submit), the grades must sit on the master GRADE_SCALE ladder, and the
  // agency grades must sit on that agency's own published EXTERNAL_RATING_AGENCY scale.
  // DECLARATION ONLY — no engine reads this block; see the ScaleEditor header comment.
  scale: {
    modelPd: 0.012,
    standardised: [
      { band: "STRONG", grade: "A", pd: 0.0010 },
      { band: "ADEQUATE", grade: "BBB", pd: 0.0030 },
      { band: "WEAK", grade: "B", pd: 0.0350 },
    ],
    externalAgency: {
      agency: "SP",
      mapping: [{ grade: "A", agencyGrade: "A" }, { grade: "BBB", agencyGrade: "BBB" },
                { grade: "B", agencyGrade: "B" }],
    },
  },
  sections: [
    {
      key: "QUALITATIVE", kind: "QUALITATIVE", label: "Qualitative", weight: 0.5,
      questions: [
        { key: "q_lead", type: "DROPDOWN", label: "Management quality", weight: 1.0, required: true,
          options: [{ label: "Strong", score: 90 }, { label: "Adequate", score: 60 }, { label: "Weak", score: 30 }] },
      ],
    },
    {
      key: "QUANTITATIVE", kind: "QUANTITATIVE", label: "Quantitative", weight: 0.5,
      questions: [
        { key: "leverage", type: "NUMBER", label: "Net leverage (x)", weight: 1.0, required: true,
          scoreBands: [{ max: 2, score: 90 }, { max: 3.5, score: 60 }, { max: 99, score: 30 }] },
      ],
    },
  ],
};

/* ------------------------------------------------------------------ helpers */

const clone = (o: any) => JSON.parse(JSON.stringify(o ?? {}));

/** Serialise the structured model to the payload the backend expects — dropping
 *  only empty / advisory-default keys so an untouched definition round-trips
 *  faithfully (selector {} stays {}, absent ratingModelOfRecord stays absent,
 *  empty option/band lists are not fabricated). */
function normalizeModel(model: any): any {
  const m = clone(model);
  if (m.selector && typeof m.selector === "object") {
    for (const k of Object.keys(m.selector)) {
      if (m.selector[k] === "" || m.selector[k] == null) delete m.selector[k];
    }
  }
  if (m.ratingModelOfRecord !== true) delete m.ratingModelOfRecord;
  if (Array.isArray(m.sections)) m.sections = m.sections.map(cleanSection);
  cleanScale(m);
  return m;
}

/** Drop a scale block the author left empty — an ABSENT scale claims nothing, whereas a scale
 *  key present with no rows is a CLAIM the validator (rightly) refuses as incomplete. */
function cleanScale(m: any) {
  const sc = m.scale;
  if (!sc || typeof sc !== "object") { delete m.scale; return; }
  if (sc.modelPd == null || sc.modelPd === "") delete sc.modelPd;
  // A standardised row counts only once it names a grade; ditto an agency mapping row.
  if (Array.isArray(sc.standardised)) {
    sc.standardised = sc.standardised
      .filter((r: any) => r && r.band && r.grade)
      .map((r: any) => (r.pd == null || r.pd === "" ? { band: r.band, grade: r.grade }
                                                    : { band: r.band, grade: r.grade, pd: r.pd }));
    if (sc.standardised.length === 0) delete sc.standardised;
  }
  const ea = sc.externalAgency;
  if (ea && typeof ea === "object") {
    if (Array.isArray(ea.mapping)) {
      ea.mapping = ea.mapping.filter((r: any) => r && r.grade && r.agencyGrade);
    }
    if (!ea.agency) delete sc.externalAgency;
    else if (!ea.mapping || ea.mapping.length === 0) sc.externalAgency = { agency: ea.agency };
  } else if (ea != null) {
    delete sc.externalAgency;
  }
  if (Object.keys(sc).length === 0) delete m.scale;
}
function cleanSection(s: any) {
  const o = { ...s };
  if (Array.isArray(o.questions)) o.questions = o.questions.map(cleanQuestion);
  return o;
}
function cleanQuestion(q: any) {
  const o: any = { ...q };
  if (o.source && typeof o.source === "object") {
    const src = { ...o.source };
    if (src.ref === "" || src.ref == null) delete src.ref;
    if (src.prompt === "" || src.prompt == null) delete src.prompt;
    o.source = src;
  }
  if (o.visibleWhen === "" || o.visibleWhen == null) delete o.visibleWhen;
  if (o.optionsFromMaster === "" || o.optionsFromMaster == null) delete o.optionsFromMaster;
  (["options", "scoreBands", "itemFields"] as const).forEach((k) => {
    if (Array.isArray(o[k]) && o[k].length === 0) delete o[k];
  });
  (["min", "max"] as const).forEach((k) => { if (o[k] == null) delete o[k]; });
  return o;
}

function moveIn<T>(list: T[], i: number, d: -1 | 1): T[] {
  const j = i + d;
  if (j < 0 || j >= list.length) return list;
  const n = list.slice();
  const t = n[i]; n[i] = n[j]; n[j] = t;
  return n;
}

/* --------------------------------------------------- reorderable row controls */

function RowCtrls({ i, len, onMove, onRemove, removeTitle }: {
  i: number; len: number; onMove: (i: number, d: -1 | 1) => void; onRemove: (i: number) => void; removeTitle: string;
}) {
  return (
    <div className="cfgform-row-ctrls">
      <button type="button" className="cfgform-move" title="Move up" aria-label="Move up"
        disabled={i === 0} onClick={() => onMove(i, -1)}>↑</button>
      <button type="button" className="cfgform-move" title="Move down" aria-label="Move down"
        disabled={i === len - 1} onClick={() => onMove(i, 1)}>↓</button>
      <button type="button" className="cfgform-del" title={removeTitle} aria-label={removeTitle}
        onClick={() => onRemove(i)}>✕</button>
    </div>
  );
}

/* ----------------------------------------------------------- options editor */

function OptionsEditor({ value, onChange, tick, bump }: {
  value: any[]; onChange: (v: any[]) => void; tick: number; bump: () => void;
}) {
  const list = Array.isArray(value) ? value : [];
  const patch = (i: number, p: any) => onChange(list.map((o, idx) => (idx === i ? { ...o, ...p } : o)));
  return (
    <div className="cfgform-mb-rows">
      {list.map((o, i) => (
        <div className="cfgform-inline-row" key={`${tick}-${i}`}>
          <span className="cfgform-inline-tag">option</span>
          <input className="cfgform-inline-grow" placeholder="Option label" value={o.label ?? ""}
            onChange={(e) => patch(i, { label: e.target.value })} />
          <NumberInput className="cfgform-inline-num" value={o.score} placeholder="score"
            onChange={(n) => patch(i, { score: n })} />
          <RowCtrls i={i} len={list.length} removeTitle="Remove option"
            onMove={(ii, d) => { onChange(moveIn(list, ii, d)); bump(); }}
            onRemove={(ii) => { onChange(list.filter((_, idx) => idx !== ii)); bump(); }} />
        </div>
      ))}
      <button type="button" className="btn subtle cfgform-addbtn"
        onClick={() => { onChange([...list, { label: "", score: 0 }]); bump(); }}>+ Add option</button>
    </div>
  );
}

/* --------------------------------------------------------- score-band editor */

function bandEdge(b: any): "min" | "max" { return "max" in b ? "max" : ("min" in b ? "min" : "max"); }
function mkBand(edge: "min" | "max", threshold: any, score: any) {
  const o: any = {}; o[edge] = threshold; o.score = score; return o;
}

function ScoreBandsEditor({ value, onChange, tick, bump }: {
  value: any[]; onChange: (v: any[]) => void; tick: number; bump: () => void;
}) {
  const list = Array.isArray(value) ? value : [];
  const setBand = (i: number, nb: any) => onChange(list.map((b, idx) => (idx === i ? nb : b)));
  return (
    <div className="cfgform-mb-rows">
      {list.map((b, i) => {
        const edge = bandEdge(b);
        return (
          <div className="cfgform-inline-row" key={`${tick}-${i}`}>
            <span className="cfgform-inline-tag">score</span>
            <NumberInput className="cfgform-inline-num" value={b.score} placeholder="score"
              onChange={(n) => setBand(i, mkBand(edge, b[edge], n))} />
            <span className="cfgform-inline-when">when value is</span>
            <select className="cfgform-inline-sel" value={edge}
              onChange={(e) => { const ne = e.target.value as "min" | "max"; setBand(i, mkBand(ne, b[edge], b.score)); }}>
              <option value="max">≤ (at most)</option>
              <option value="min">≥ (at least)</option>
            </select>
            <NumberInput className="cfgform-inline-num" value={b[edge]} placeholder="threshold"
              onChange={(n) => setBand(i, mkBand(edge, n, b.score))} />
            <RowCtrls i={i} len={list.length} removeTitle="Remove band"
              onMove={(ii, d) => { onChange(moveIn(list, ii, d)); bump(); }}
              onRemove={(ii) => { onChange(list.filter((_, idx) => idx !== ii)); bump(); }} />
          </div>
        );
      })}
      <button type="button" className="btn subtle cfgform-addbtn"
        onClick={() => { onChange([...list, mkBand("max", 0, 0)]); bump(); }}>+ Add band</button>
    </div>
  );
}

/* --------------------------------------------------- iterative item-fields */

function ItemFieldsEditor({ value, onChange, tick, bump }: {
  value: any[]; onChange: (v: any[]) => void; tick: number; bump: () => void;
}) {
  const list = Array.isArray(value) ? value : [];
  const patch = (i: number, p: any) => onChange(list.map((f, idx) => (idx === i ? { ...f, ...p } : f)));
  return (
    <div className="cfgform-mb-rows">
      {list.map((f, i) => (
        <div className="cfgform-inline-row" key={`${tick}-${i}`}>
          <input className="cfgform-inline-grow" placeholder="Field key" value={f.key ?? ""}
            onChange={(e) => patch(i, { key: e.target.value })} />
          <select className="cfgform-inline-sel" value={f.type ?? "INPUT"}
            onChange={(e) => patch(i, { type: e.target.value })}>
            <option value="INPUT">INPUT</option>
            <option value="NUMBER">NUMBER</option>
          </select>
          <input className="cfgform-inline-grow" placeholder="Field label" value={f.label ?? ""}
            onChange={(e) => patch(i, { label: e.target.value })} />
          <RowCtrls i={i} len={list.length} removeTitle="Remove field"
            onMove={(ii, d) => { onChange(moveIn(list, ii, d)); bump(); }}
            onRemove={(ii) => { onChange(list.filter((_, idx) => idx !== ii)); bump(); }} />
        </div>
      ))}
      <button type="button" className="btn subtle cfgform-addbtn"
        onClick={() => { onChange([...list, { key: "", type: "INPUT", label: "" }]); bump(); }}>+ Add field</button>
    </div>
  );
}

/* ------------------------------------------------------------- parameters */

function QuestionsEditor({ value, onChange, tick, bump }: {
  value: any[]; onChange: (v: any[]) => void; tick: number; bump: () => void;
}) {
  const list = Array.isArray(value) ? value : [];
  const patch = (i: number, p: any) => onChange(list.map((q, idx) => (idx === i ? { ...q, ...p } : q)));
  const setSource = (i: number, p: any) => patch(i, { source: { ...(list[i].source || {}), ...p } });
  return (
    <div className="cfgform-mb-questions">
      <div className="cfgform-list-head">
        <span className="cfgform-list-label cfgform-sub-label">Parameters</span>
        <button type="button" className="btn subtle cfgform-addbtn"
          onClick={() => { onChange([...list, { key: "", type: "DROPDOWN", label: "", weight: 0, required: false }]); bump(); }}>
          + Add parameter
        </button>
      </div>
      {list.length === 0 && <div className="cfgform-list-empty">No parameters yet.</div>}
      {list.map((q, i) => {
        const kind = q.source?.kind ?? "STANDALONE";
        return (
          <div className="cfgform-q" key={`${tick}-${i}`}>
            <div className="cfgform-q-head">
              <span className="cfgform-q-title">{q.key || "(new parameter)"} <span className="muted">· {q.type}</span></span>
              <RowCtrls i={i} len={list.length} removeTitle="Remove parameter"
                onMove={(ii, d) => { onChange(moveIn(list, ii, d)); bump(); }}
                onRemove={(ii) => { onChange(list.filter((_, idx) => idx !== ii)); bump(); }} />
            </div>
            <div className="cfgform-mb-grid">
              <Field label="Key" required><input value={q.key ?? ""} onChange={(e) => patch(i, { key: e.target.value })} /></Field>
              <Field label="Type">
                <select value={q.type ?? "DROPDOWN"} onChange={(e) => { patch(i, { type: e.target.value }); bump(); }}>
                  <option value="DROPDOWN">DROPDOWN</option>
                  <option value="NUMBER">NUMBER</option>
                  <option value="ITERATIVE">ITERATIVE</option>
                  <option value="INPUT">INPUT</option>
                </select>
              </Field>
              <div style={{ gridColumn: "1 / -1" }}>
                <Field label="Label"><input value={q.label ?? ""} onChange={(e) => patch(i, { label: e.target.value })} /></Field>
              </div>
              <Field label="Weight" hint="relative weight within the section">
                <NumberInput value={q.weight} step="0.05" onChange={(n) => patch(i, { weight: n })} />
              </Field>
              <Field label="Required">
                <label className="inline" style={{ padding: "6px 0" }}>
                  <input type="checkbox" checked={!!q.required} style={{ width: "auto" }}
                    onChange={(e) => patch(i, { required: e.target.checked })} />
                  <span className="muted" style={{ fontSize: 12 }}>{q.required ? "true" : "false"}</span>
                </label>
              </Field>
              <div style={{ gridColumn: "1 / -1" }}>
                <Field label="Visible when (optional)" hint="e.g. mgmt_quality != 'Weak'">
                  <input value={q.visibleWhen ?? ""} onChange={(e) => patch(i, { visibleWhen: e.target.value })} />
                </Field>
              </div>
            </div>

            <div className="cfgform-sub">
              <div className="cfgform-sub-head">Parameter source</div>
              <div className="cfgform-mb-grid">
                <Field label="Kind" hint="MODULE = auto-sourced · STANDALONE = advisory / human-answered">
                  <select value={kind} onChange={(e) => setSource(i, { kind: e.target.value })}>
                    <option value="STANDALONE">STANDALONE</option>
                    <option value="MODULE">MODULE</option>
                  </select>
                </Field>
                {kind === "MODULE" ? (
                  <Field label="Module source (ref)" hint="e.g. RATIO:NET_LEVERAGE, RATING:GRADE">
                    <input value={q.source?.ref ?? ""} onChange={(e) => setSource(i, { ref: e.target.value })} />
                  </Field>
                ) : (
                  <div style={{ gridColumn: "1 / -1" }}>
                    <Field label="Advisory prompt (optional)" hint="grounds the model's standalone recommender">
                      <textarea rows={2} value={q.source?.prompt ?? ""} onChange={(e) => setSource(i, { prompt: e.target.value })} />
                    </Field>
                  </div>
                )}
              </div>
            </div>

            {q.type === "DROPDOWN" && (
              <div className="cfgform-sub">
                <div className="cfgform-sub-head">Options</div>
                <Field label="Options from master (optional)"
                  hint="master type whose records supply the choices — overrides inline options">
                  <input value={q.optionsFromMaster ?? ""} placeholder="e.g. ESG_BAND"
                    onChange={(e) => patch(i, { optionsFromMaster: e.target.value })} />
                </Field>
                <OptionsEditor value={q.options || []} tick={tick} bump={bump} onChange={(o) => patch(i, { options: o })} />
              </div>
            )}

            {q.type === "NUMBER" && (
              <div className="cfgform-sub">
                <div className="cfgform-sub-head">Score bands</div>
                <ScoreBandsEditor value={q.scoreBands || []} tick={tick} bump={bump} onChange={(b) => patch(i, { scoreBands: b })} />
              </div>
            )}

            {q.type === "ITERATIVE" && (
              <div className="cfgform-sub">
                <div className="cfgform-sub-head">Repeating group</div>
                <div className="cfgform-mb-grid">
                  <Field label="Min rows"><NumberInput value={q.min} onChange={(n) => patch(i, { min: n })} /></Field>
                  <Field label="Max rows"><NumberInput value={q.max} onChange={(n) => patch(i, { max: n })} /></Field>
                </div>
                <ItemFieldsEditor value={q.itemFields || []} tick={tick} bump={bump} onChange={(f) => patch(i, { itemFields: f })} />
              </div>
            )}
          </div>
        );
      })}
    </div>
  );
}

/* --------------------------------------------------------------- sections */

function SectionsEditor({ value, onChange, tick, bump }: {
  value: any[]; onChange: (v: any[]) => void; tick: number; bump: () => void;
}) {
  const list = Array.isArray(value) ? value : [];
  const patch = (i: number, p: any) => onChange(list.map((s, idx) => (idx === i ? { ...s, ...p } : s)));
  return (
    <div className="cfgform-mb-sections">
      <div className="cfgform-list-head">
        <span className="cfgform-list-label">Sections</span>
        <button type="button" className="btn subtle cfgform-addbtn"
          onClick={() => { onChange([...list, { key: "", kind: "QUALITATIVE", label: "", weight: 0, questions: [] }]); bump(); }}>
          + Add section
        </button>
      </div>
      {list.length === 0 && <div className="cfgform-list-empty">No sections yet — use “+ Add section”.</div>}
      {list.map((s, i) => (
        <div className="cfgform-block" key={`${tick}-${i}`}>
          <div className="cfgform-block-head">
            <span className="cfgform-block-title">Section {i + 1}{s.key ? ` · ${s.key}` : ""}</span>
            <RowCtrls i={i} len={list.length} removeTitle="Remove section"
              onMove={(ii, d) => { onChange(moveIn(list, ii, d)); bump(); }}
              onRemove={(ii) => { onChange(list.filter((_, idx) => idx !== ii)); bump(); }} />
          </div>
          <div className="cfgform-mb-grid">
            <Field label="Key"><input value={s.key ?? ""} onChange={(e) => patch(i, { key: e.target.value })} /></Field>
            <Field label="Kind">
              <select value={s.kind ?? "QUALITATIVE"} onChange={(e) => patch(i, { kind: e.target.value })}>
                <option value="QUALITATIVE">QUALITATIVE</option>
                <option value="QUANTITATIVE">QUANTITATIVE</option>
              </select>
            </Field>
            <Field label="Label"><input value={s.label ?? ""} onChange={(e) => patch(i, { label: e.target.value })} /></Field>
            <Field label="Weight" hint="0–1 section weight in the composite">
              <NumberInput value={s.weight} step="0.05" onChange={(n) => patch(i, { weight: n })} />
            </Field>
          </div>
          <QuestionsEditor value={s.questions || []} tick={tick} bump={bump} onChange={(qs) => patch(i, { questions: qs })} />
        </div>
      ))}
    </div>
  );
}

/* ------------------------------------------------------------- scale editor */

/**
 * The model's own DECLARED rating scale — model-level PD, the STANDARDISED scale (composite band
 * -> master grade, with an optional PD per grade) and the EXTERNAL-AGENCY scale (master grade ->
 * that agency's published grade).
 *
 * The rows are DERIVED from the model rather than free-form: one standardised row per declared
 * composite band, and one agency row per grade the standardised mapping actually produces. That
 * is deliberate — the server refuses a mapping that is CLAIMED but incomplete, so the editor
 * shows the author every row that has to be answered instead of letting them discover it in a
 * 400. Both grade pickers are fed from the governed masters (GRADE_SCALE and the agency's own
 * EXTERNAL_RATING_AGENCY scale), so an author can never pick a grade the gate would reject.
 *
 * WHAT THIS BLOCK DOES TODAY, stated on the screen rather than implied away. It is authored,
 * gated, versioned by maker-checker and rendered here and in the model repository — and NO engine
 * reads it. The authoritative grade still comes from the scorecard composite via risk-service's
 * band ladder, and the authoritative PD for a grade still comes from the jurisdiction's
 * RATING_PD_MAP rule pack, for every grade. So the chrome must not promise consequence: this
 * sub-form is labelled DECLARED · NOT READ BY THE RATING PATH, not "DETERMINISTIC", because a
 * governance surface that overstates what takes effect is worse than one that says nothing. See
 * ModelDefinitionValidator.SCALE_BLOCK_STATUS — if a consumer is ever built, that constant, the
 * gate's messages and this editor change together.
 */
function ScaleEditor({ bands, scale, scales, onChange }: {
  bands: string[]; scale: any; scales: ModelScales | null; onChange: (s: any) => void;
}) {
  const ladder = scales?.masterScale ?? [];
  const agencies = scales?.agencies ?? [];
  const on = !!scale;
  const std: any[] = Array.isArray(scale?.standardised) ? scale.standardised : [];
  const agency = scale?.externalAgency?.agency ?? "";
  const mapping: any[] = Array.isArray(scale?.externalAgency?.mapping) ? scale.externalAgency.mapping : [];
  const agencyScale = agencies.find((a) => a.key === agency)?.scale ?? [];
  const rowFor = (band: string) => std.find((r) => r.band === band) || { band };
  const usedGrades = Array.from(new Set(std.filter((r) => r.grade).map((r) => r.grade)));

  const setStd = (band: string, patch: any) => {
    const next = bands.map((b) => (b === band ? { ...rowFor(b), ...patch } : rowFor(b)))
      .filter((r) => r.grade);
    onChange({ ...(scale || {}), standardised: next });
  };
  const setAgency = (key: string) => {
    const next = { ...(scale || {}) };
    if (!key) delete next.externalAgency;
    else next.externalAgency = { agency: key, mapping: mapping.filter((r) => usedGrades.includes(r.grade)) };
    onChange(next);
  };
  const setMapping = (grade: string, agencyGrade: string) => {
    const kept = mapping.filter((r) => r.grade !== grade);
    if (agencyGrade) kept.push({ grade, agencyGrade });
    onChange({ ...(scale || {}), externalAgency: { agency, mapping: kept } });
  };

  return (
    <div className="cfgform-sub">
      <div className="cfgform-sub-head">
        Rating scale <Badge kind="warn">DECLARED · NOT READ BY THE RATING PATH</Badge>
        <InfoDot text={<>
          A model-level PD plus the two scale mappings. Every declared band must map to a grade on
          the master scale, the PD ladder must not invert as the grade worsens, and an agency named
          here must map every grade the standardised scale produces — a half-authored mapping is
          refused at submit rather than shown as governed.
          <br /><br />
          <b>What it does today.</b> This block is recorded with the model and shown here and in
          the model repository. <b>No engine reads it.</b> The grade a deal gets still comes from
          this model's composite band ladder, and the PD for that grade still comes from the
          jurisdiction's <b>RATING_PD_MAP</b> rule pack — for every grade, with or without this
          block. Author it as the bank's declared mapping; do not read it as the figure of record.
        </>} />
      </div>
      <label className="inline" style={{ padding: "6px 0" }}>
        <input type="checkbox" checked={on} style={{ width: "auto" }}
          onChange={(e) => onChange(e.target.checked ? {} : null)} />
        <span className="muted" style={{ fontSize: 12 }}>
          {on
            ? "this model declares its own rating scale (a declaration — the rating path does not read it)"
            : "no model-level scale declared"}
        </span>
      </label>
      {on && (
        <div>
          <Field label="Model-level PD" hint="decimal probability in (0,1] — 1.2% is 0.012">
            <NumberInput value={scale?.modelPd} step="0.0001"
              onChange={(n) => onChange({ ...(scale || {}), modelPd: n })} />
          </Field>

          <div className="cfgform-list-head">
            <span className="cfgform-list-label cfgform-sub-label">
              Standardised scale · one row per composite band
            </span>
          </div>
          {bands.length === 0
            ? <div className="cfgform-list-empty">Declare composite bands first (scoring.bands).</div>
            : (
              <table className="table">
                <thead><tr><th>Composite band</th><th>Master grade</th><th>PD (optional)</th></tr></thead>
                <tbody>
                  {bands.map((b) => {
                    const row = rowFor(b);
                    return (
                      <tr key={b}>
                        <td><b>{b}</b></td>
                        <td>
                          <select value={row.grade ?? ""} onChange={(e) => setStd(b, { grade: e.target.value })}>
                            <option value="">(unmapped)</option>
                            {ladder.map((g) => <option key={g} value={g}>{g}</option>)}
                          </select>
                        </td>
                        <td>
                          <NumberInput value={row.pd} step="0.0001" placeholder="e.g. 0.003"
                            onChange={(n) => setStd(b, { pd: n })} />
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            )}

          <div className="cfgform-list-head">
            <span className="cfgform-list-label cfgform-sub-label">External-agency scale</span>
          </div>
          <Field label="Agency"
            hint="from the EXTERNAL_RATING_AGENCY master — its published scale drives the picker below">
            <select value={agency} onChange={(e) => setAgency(e.target.value)}>
              <option value="">(none)</option>
              {agencies.map((a) => <option key={a.key} value={a.key}>{a.name} ({a.key})</option>)}
            </select>
          </Field>
          {agency && (usedGrades.length === 0
            ? <div className="cfgform-list-empty">
                Map the standardised scale first — the agency mapping covers the grades it produces.
              </div>
            : (
              <table className="table">
                <thead><tr><th>Master grade</th><th>{agency} grade</th></tr></thead>
                <tbody>
                  {usedGrades.map((g) => (
                    <tr key={g}>
                      <td><b>{g}</b></td>
                      <td>
                        <select value={mapping.find((r) => r.grade === g)?.agencyGrade ?? ""}
                          onChange={(e) => setMapping(g, e.target.value)}>
                          <option value="">(unmapped)</option>
                          {agencyScale.map((a) => <option key={a} value={a}>{a}</option>)}
                        </select>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            ))}
        </div>
      )}
    </div>
  );
}

/* ------------------------------------------------- readable component diff */

/**
 * Flattens a model payload to readable "component · field -> value" pairs. A checker approving a
 * credit-consequential scorecard should be reading "Parameter 'leverage' · weight 0.40 -> 0.55",
 * not a JSON diff — so the diff is taken over THIS projection, keyed by the component's own key
 * rather than by array index (a reordered section must not read as every parameter changing).
 */
function flattenModel(p: any): Map<string, string> {
  const m = new Map<string, string>();
  const put = (k: string, v: any) => {
    if (v === undefined || v === null || v === "") return;
    m.set(k, typeof v === "object" ? JSON.stringify(v) : String(v));
  };
  put("Model · key", p?.modelKey);
  put("Model · display name", p?.displayName);
  (["jurisdiction", "sector", "segment"] as const).forEach((f) => put(`Selector · ${f}`, p?.selector?.[f]));
  put("Model · rating model of record",
    p?.ratingModelOfRecord === true ? "YES — authoritative grade" : undefined);
  put("Model · declared weight total", p?.weightTotal);
  put("Constraints · min answered", p?.constraints?.minAnswered);
  put("Constraints · max answered", p?.constraints?.maxAnswered);
  put("Constraints · mandatory", (p?.constraints?.mandatory ?? []).join(", "));
  (p?.scoring?.bands ?? []).forEach((b: any) => put(`Composite band · ${b?.band}`, `composite >= ${b?.min}`));
  put("Scale · model PD", p?.modelPd ?? p?.scale?.modelPd);
  (p?.scale?.standardised ?? []).forEach((r: any) => put(`Standardised scale · ${r?.band}`,
    `${r?.grade}${r?.pd == null ? "" : ` · PD ${r.pd}`}`));
  put("External agency", p?.scale?.externalAgency?.agency);
  (p?.scale?.externalAgency?.mapping ?? []).forEach((r: any) =>
    put(`Agency scale · ${r?.grade}`, r?.agencyGrade));
  (p?.sections ?? []).forEach((s: any) => {
    const at = `Section '${s?.key}'`;
    put(`${at} · label`, s?.label);
    put(`${at} · kind`, s?.kind);
    put(`${at} · weight`, s?.weight);
    put(`${at} · declared weight total`, s?.weightTotal);
    (s?.questions ?? []).forEach((q: any) => {
      const qt = `Parameter '${q?.key}'`;
      put(`${qt} · in section`, s?.key);
      put(`${qt} · type`, q?.type);
      put(`${qt} · label`, q?.label);
      put(`${qt} · weight`, q?.weight);
      put(`${qt} · required`, q?.required ? "yes" : "no");
      put(`${qt} · visible when`, q?.visibleWhen);
      put(`${qt} · source`, q?.source?.kind === "MODULE" ? `MODULE · ${q?.source?.ref}` : "STANDALONE");
      put(`${qt} · options from master`, q?.optionsFromMaster);
      (q?.options ?? []).forEach((o: any) => put(`${qt} · option '${o?.label}'`, `score ${o?.score}`));
      (q?.scoreBands ?? []).forEach((b: any, i: number) => put(`${qt} · band ${i + 1}`,
        `${b && "max" in b ? `<= ${b.max}` : `>= ${b?.min}`} -> score ${b?.score}`));
      (q?.itemFields ?? []).forEach((f: any) => put(`${qt} · column '${f?.key}'`, `${f?.type} · ${f?.label}`));
    });
  });
  return m;
}

type ChangeRow = { at: string; before?: string; after?: string; kind: "added" | "removed" | "changed" };

function modelChanges(before: any, after: any): ChangeRow[] {
  const a = flattenModel(before);
  const b = flattenModel(after);
  const keys = Array.from(new Set([...Array.from(a.keys()), ...Array.from(b.keys())]));
  const rows: ChangeRow[] = [];
  for (const k of keys) {
    const x = a.get(k);
    const y = b.get(k);
    if (x === y) continue;
    rows.push({
      at: k, before: x, after: y,
      kind: x === undefined ? "added" : y === undefined ? "removed" : "changed",
    });
  }
  return rows;
}

/** The component-level change table a checker reads before approving a scorecard. */
function ModelChangeTable({ before, after }: { before: any; after: any }) {
  const rows = useMemo(() => modelChanges(before, after), [before, after]);
  const [raw, setRaw] = useState(false);
  const tone: Record<ChangeRow["kind"], "ok" | "bad" | "warn"> = {
    added: "ok", removed: "bad", changed: "warn",
  };
  return (
    <div>
      <div className="flexbetween" style={{ marginBottom: 6 }}>
        <span className="muted" style={{ fontSize: 12 }}>
          {rows.length === 0
            ? "No component changes — the model is identical to the active version."
            : `${rows.length} model component(s) change on approval`}
        </span>
        <button className="btn subtle" style={{ fontSize: 11, padding: "2px 8px" }}
          onClick={() => setRaw((r) => !r)}>{raw ? "Component diff" : "Raw JSON diff"}</button>
      </div>
      {raw ? <JsonDiff before={before} after={after} /> : rows.length > 0 && (
        <table className="table">
          <thead><tr><th>Component</th><th>Active version</th><th>Proposed</th><th /></tr></thead>
          <tbody>
            {rows.map((r) => (
              <tr key={r.at}>
                <td className="mono" style={{ fontSize: 11 }}>{r.at}</td>
                <td className="mono" style={{ fontSize: 11 }}>{r.before ?? "—"}</td>
                <td className="mono" style={{ fontSize: 11 }}>{r.after ?? "—"}</td>
                <td><Badge kind={tone[r.kind]}>{r.kind.toUpperCase()}</Badge></td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </div>
  );
}

/* ---------------------------------------------------------- findings panel */

/** The authoring gate's findings, inline, BEFORE the submit. Errors refuse; warnings inform. */
function Findings({ report, loading }: { report: ModelValidationReport | null; loading: boolean }) {
  if (loading && !report) return <span className="muted" style={{ fontSize: 12 }}>Checking the model…</span>;
  if (!report) return null;
  const errs = report.errors ?? [];
  const warns = report.warnings ?? [];
  return (
    <div>
      {errs.length === 0
        ? (
          <div className="prov">
            <Unchanged label="GATE · WOULD ACCEPT" />{" "}
            <span className="muted" style={{ fontSize: 12 }}>
              No blocking problem found — every parameter the model declares would actually score.
            </span>
          </div>
        )
        : (
          <div>
            <b>{errs.length} problem(s) would REFUSE this submit <Badge kind="bad">400</Badge></b>
            <ul className="tight">{errs.map((e, i) => <li key={i} style={{ fontSize: 12 }}>{e}</li>)}</ul>
          </div>
        )}
      {warns.length > 0 && (
        <div style={{ marginTop: 6 }}>
          <b>{warns.length} advisory finding(s) <Badge kind="warn">WARNING</Badge></b>
          <ul className="tight">{warns.map((w, i) => <li key={i} style={{ fontSize: 12 }}>{w}</li>)}</ul>
        </div>
      )}
    </div>
  );
}

/* ================================================================ page */

export default function ModelBuilder() {
  const { actor, notify } = useApp();
  const active = useAsync(() => masters.list("MODEL_DEFINITION"), []);
  const pending = useAsync(() => masters.pending(), []);
  // The derived repository view (selector · version · status · WHERE each model resolves) and the
  // governed scale ladders the scale editor's pickers are fed from.
  const repo = useAsync(() => modelRepo.list(), []);
  const scales = useAsync(() => modelRepo.scales(), []);
  const [recordKey, setRecordKey] = useState("my-model-v1");
  const [jurisdiction, setJurisdiction] = useState("");
  const [model, setModel] = useState<any>(() => clone(STARTER));
  const [mode, setMode] = useState<"form" | "raw">("form");
  const [rawText, setRawText] = useState(() => JSON.stringify(STARTER, null, 2));
  const [rawError, setRawError] = useState("");
  const [formTick, setFormTick] = useState(0);
  const [rationale, setRationale] = useState("");
  const [attempted, setAttempted] = useState(false);
  const [tester, setTester] = useState({ jurisdiction: "IN-RBI", sector: "", segment: "MID_CORPORATE" });
  const [resolved, setResolved] = useState<any>(null);
  // Pre-submit gates: the payload validator's findings, and what the resolver would do with the
  // selector the author is composing.
  // The verdict AND the exact payload it was computed for: blocking a submit on a verdict that
  // belongs to an older payload would refuse a model the author has already fixed.
  const [report, setReport] = useState<{ forPayload: string; value: ModelValidationReport } | null>(null);
  const [checking, setChecking] = useState(false);
  const [preview, setPreview] = useState<ModelSelectorPreview | null>(null);

  const bump = () => setFormTick((t) => t + 1);

  const pendingDefs = useMemo(
    () => (pending.data || []).filter((r: any) => r.masterType === "MODEL_DEFINITION"),
    [pending.data],
  );

  const reload = () => { active.reload(); pending.reload(); repo.reload(); };

  // The effective payload for diff + submit: parsed raw buffer, or the normalised model.
  const current = useMemo<{ value: any; ok: boolean }>(() => {
    if (mode === "raw") {
      try { return { value: JSON.parse(rawText), ok: true }; }
      catch { return { value: null, ok: false }; }
    }
    return { value: normalizeModel(model), ok: true };
  }, [mode, rawText, model]);

  // The active definition this submission would supersede (same key + jurisdiction scope).
  const activeMatch = useMemo(
    () => (active.data || []).find((r: any) =>
      r.recordKey === recordKey.trim() && (r.jurisdiction || "") === jurisdiction.trim()) || null,
    [active.data, recordKey, jurisdiction],
  );
  const isEdit = !!activeMatch;

  // The composite bands the model declares — the standardised scale must map every one of them.
  const declaredBands: string[] = useMemo(() => {
    const bands = current.value?.scoring?.bands;
    return Array.isArray(bands) ? bands.map((b: any) => b?.band).filter(Boolean) : [];
  }, [current.value]);

  const setField = (k: string, v: any) => setModel((m: any) => ({ ...m, [k]: v }));
  const setSelector = (k: string, v: string) => setModel((m: any) => ({ ...m, selector: { ...(m.selector || {}), [k]: v } }));
  const setMor = (checked: boolean) => setModel((m: any) => {
    const n = { ...m }; if (checked) n.ratingModelOfRecord = true; else delete n.ratingModelOfRecord; return n;
  });
  const setScale = (sc: any) => setModel((m: any) => {
    const n = { ...m }; if (sc == null) delete n.scale; else n.scale = sc; return n;
  });

  // ---- pre-submit gate: dry-run the SAME validator the submit path enforces, debounced so the
  // findings track the payload as it is composed instead of arriving as a 400 after the fact.
  const payloadJson = current.ok ? JSON.stringify(current.value) : "";
  useEffect(() => {
    if (!current.ok) { setReport(null); return; }
    let alive = true;
    setChecking(true);
    const t = setTimeout(() => {
      modelRepo.validate(recordKey.trim(), JSON.parse(payloadJson))
        .then((r) => { if (alive) setReport({ forPayload: payloadJson, value: r }); })
        // A gate we cannot reach is not a pass: drop the verdict so the submit is never blocked
        // (or waved through) on a stale one — the server re-runs the same gate anyway.
        .catch(() => { if (alive) setReport(null); })
        .finally(() => { if (alive) setChecking(false); });
    }, 400);
    return () => { alive = false; clearTimeout(t); };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [payloadJson, recordKey, current.ok]);

  /** The verdict for exactly what is on screen now, or null while a check is in flight. */
  const liveReport = report && report.forPayload === payloadJson ? report.value : null;

  // ---- pre-submit gate: what the resolver would do with the selector being authored. An
  // ambiguous selector is how a wrong scorecard gets picked, and the resolver only WARNs to a
  // log the author never sees — so it is surfaced here.
  const authoredSelector = current.value?.selector || {};
  const selKey = [authoredSelector.jurisdiction || jurisdiction, authoredSelector.sector,
    authoredSelector.segment, recordKey, jurisdiction].join("|");
  useEffect(() => {
    let alive = true;
    modelRepo.selectorPreview({
      jurisdiction: authoredSelector.jurisdiction || jurisdiction || undefined,
      sector: authoredSelector.sector || undefined,
      segment: authoredSelector.segment || undefined,
      recordKey: recordKey.trim() || undefined,
      recordJurisdiction: jurisdiction.trim() || undefined,
    }).then((r) => { if (alive) setPreview(r); }).catch(() => { if (alive) setPreview(null); });
    return () => { alive = false; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [selKey]);

  function loadInto(rec: any) {
    setRecordKey(rec.recordKey);
    setJurisdiction(rec.jurisdiction || "");
    setModel(clone(rec.payload));
    setRawText(JSON.stringify(rec.payload, null, 2));
    setRawError("");
    setMode("form");
    setRationale("");
    setAttempted(false);
    bump();
  }

  function resetStarter() {
    setModel(clone(STARTER));
    setRawText(JSON.stringify(STARTER, null, 2));
    setRawError("");
    setMode("form");
    setRationale("");
    setAttempted(false);
    bump();
  }

  function toForm() {
    try {
      const p = JSON.parse(rawText);
      setModel(clone(p));
      setRawError("");
      setMode("form");
      bump();
    } catch (e: any) { setRawError("Invalid JSON: " + e.message); notify("Fix the JSON before switching to the form", true); }
  }
  function toRaw() {
    setRawText(JSON.stringify(normalizeModel(model), null, 2));
    setRawError("");
    setMode("raw");
  }

  async function submit() {
    setAttempted(true);
    if (!recordKey.trim()) { notify("A record key is required", true); return; }
    if (!current.ok) { notify("Invalid JSON — fix the raw editor before submitting", true); return; }
    if (isEdit && !rationale.trim()) { notify("A change rationale is required for an edit", true); return; }
    // The server is the authority (it re-runs the same gate); this only stops a submit whose
    // refusal is ALREADY known for THIS payload, so the author reads the finding instead of a
    // toast. A stale or missing verdict never blocks — the server decides.
    if (liveReport && !liveReport.ok) {
      notify(`${liveReport.errors.length} problem(s) must be fixed before this model can be submitted`,
             true);
      return;
    }
    try {
      const body: any = { recordKey: recordKey.trim(), payload: current.value };
      if (jurisdiction.trim()) body.jurisdiction = jurisdiction.trim();
      if (rationale.trim()) body.comment = rationale.trim();
      const m = await masters.submit("MODEL_DEFINITION", body, actor);
      notify(`Submitted ${recordKey} (PENDING_APPROVAL · id ${m.id}) — needs a checker`);
      reload();
    } catch (e: any) { notify(e.message, true); }
  }

  async function runTester() {
    try {
      const r = await models.resolveDefinition(tester.jurisdiction || undefined,
        tester.sector || undefined, tester.segment || undefined);
      setResolved(r);
    } catch (e: any) { setResolved(null); notify(e.message, true); }
  }

  useEffect(() => { runTester(); /* eslint-disable-next-line */ }, []);

  /** The ACTIVE payload a pending record would supersede — what a checker must diff against. */
  const activeFor = (rec: any) => (active.data || []).find((r: any) =>
    r.recordKey === rec.recordKey && (r.jurisdiction || "") === (rec.jurisdiction || ""))?.payload || {};

  // NARROWS_OWN_COVERAGE is a warn, not an error: it is a legitimate edit whose consequence
  // (deals the live version matched lose this model when the new version supersedes it) has to be
  // read before approving. REPUBLISHES_SELF is the ordinary, benign edit of a live model.
  const previewTone = (o?: string) =>
    o === "TIE" ? "bad"
      : o === "SHADOWED" || o === "SUPERSEDES_BY_VERSION" || o === "NARROWS_OWN_COVERAGE" ? "warn"
        : "ok";

  return (
    <div className="grid">
      <div className="gov-banner">
        <strong>MODEL BUILDER <InfoDot text={<>
          Configure scoring models as data — sections (qualitative + quantitative), typed questions
          (dropdown / input / number / iterative), visibility rules, min/max-answered constraints,
          master-driven options, weighted composite, and the model's own DECLARED rating scale
          (model-level PD · standardised grade · external-agency grade — recorded and gated, but
          not read by the rating path). Definitions are maker-checker governed and the payload is
          gated before it is versioned.
        </>} /></strong>
        <span style={{ marginLeft: 16 }}>
          <HumanBadge label="MAKER AUTHORS" /> <span className="gov-flow-arrow" aria-hidden="true">→</span>{" "}
          <HumanBadge label="CHECKER APPROVES" /> <DeterministicBadge label="SCORING DETERMINISTIC" />
        </span>
      </div>

      <Card title="Model repository"
        sub="Every authored definition — selector, version, maker-checker state and, derived, WHERE it actually resolves. An ACTIVE model that a more specific model shadows is authored but inert."
        right={<DeterministicBadge label="DERIVED · READ-ONLY" />}>
        {repo.error && <div className="prov">Repository unavailable: {repo.error}</div>}
        {(repo.data || []).length === 0
          ? <EmptyState title="No models yet" sub="Author one below." />
          : (
            <table className="table">
              <thead><tr>
                <th>Model</th><th>Selector (targets)</th><th>v</th><th>Status</th>
                <th>Resolves for</th><th>Parameters</th>
                <th>
                  Scale (declared)
                  <InfoDot text={<>
                    The scale mapping the model DECLARES. It is recorded and shown; no engine
                    reads it. A deal's grade comes from this model's composite band ladder and its
                    PD from the jurisdiction's <b>RATING_PD_MAP</b> rule pack.
                  </>} />
                </th>
                <th>Maker → checker</th>
              </tr></thead>
              <tbody>
                {(repo.data as ModelRepositoryRow[]).map((r) => (
                  <tr key={r.id}>
                    <td>
                      <b>{r.modelKey || r.recordKey}</b>
                      {r.ratingModelOfRecord && <> <Badge kind="warn">MODEL OF RECORD</Badge></>}
                      <div className="muted" style={{ fontSize: 11 }}>{r.displayName}</div>
                    </td>
                    <td className="mono" style={{ fontSize: 11 }}>{r.targets}</td>
                    <td className="mono">v{r.version}</td>
                    <td>
                      <Badge kind={r.status === "ACTIVE" ? "ok" : r.status === "PENDING_APPROVAL" ? "warn" : ""}>
                        {r.status}
                      </Badge>
                    </td>
                    <td style={{ fontSize: 11 }}>
                      {r.live ? <Unchanged label="LIVE" /> : null} {r.resolvesFor}
                      {(r.notes || []).map((n, i) => (
                        <div key={i} className="prov" style={{ marginTop: 4 }}>⚠ {n}</div>
                      ))}
                    </td>
                    <td className="mono" style={{ fontSize: 11 }}>
                      {r.scoredParameterCount}/{r.parameterCount} scored · {r.sectionCount} section(s)
                    </td>
                    <td style={{ fontSize: 11 }}>
                      {r.standardisedScale ? "standardised" : "—"}
                      {r.externalAgency ? ` · ${r.externalAgency}` : ""}
                    </td>
                    <td style={{ fontSize: 11 }}>
                      {r.maker || "—"} → {r.checker || "—"}
                      {(r.findings || []).length > 0 && (
                        <div className="prov" style={{ marginTop: 4 }}>
                          {r.findings.length} finding(s)
                        </div>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
      </Card>

      <div className="grid cols-2">
        <Card title="Model definitions" sub={`${(active.data || []).length} active`}>
          {(active.data || []).length === 0
            ? <EmptyState title="No models yet" sub="Author one on the right." />
            : (
              <table className="table">
                <thead><tr><th>Model</th><th>Selector</th><th>v</th><th>Payload</th><th /></tr></thead>
                <tbody>
                  {(active.data || []).map((r: any) => (
                    <tr key={r.id}>
                      <td><b>{r.payload?.modelKey || r.recordKey}</b><div className="muted" style={{ fontSize: 11 }}>{r.payload?.displayName}</div></td>
                      <td className="mono" style={{ fontSize: 11 }}>
                        {Object.entries(r.payload?.selector || {}).map(([k, v]) => `${k}=${v}`).join(", ") || "—"}
                      </td>
                      <td className="mono">v{r.version}</td>
                      <td><PayloadView payload={r.payload} /></td>
                      <td><Button kind="ghost" onClick={() => loadInto(r)}>Clone / edit</Button></td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
        </Card>

        <Card title="Resolve tester" sub="Which model would a deal with this profile get? (most-specific selector wins)">
          <div className="grid cols-3" style={{ alignItems: "end" }}>
            <Field label="Jurisdiction"><input value={tester.jurisdiction} onChange={(e) => setTester({ ...tester, jurisdiction: e.target.value })} /></Field>
            <Field label="Sector"><input value={tester.sector} onChange={(e) => setTester({ ...tester, sector: e.target.value })} placeholder="(any)" /></Field>
            <Field label="Segment"><input value={tester.segment} onChange={(e) => setTester({ ...tester, segment: e.target.value })} /></Field>
          </div>
          <Button kind="subtle" onClick={runTester}>Resolve</Button>
          {resolved && (
            <div className="prov" style={{ marginTop: 8 }}>
              Resolves to <b>{resolved.payload?.modelKey}</b> (v{resolved.version}) — {resolved.payload?.displayName}
              <DeterministicBadge label="MOST-SPECIFIC MATCH" />
            </div>
          )}
        </Card>
      </div>

      {pendingDefs.length > 0 && (
        <Card title="Pending approval — checker review"
          sub="What each pending definition CHANGES about the scorecard, component by component. SoD: the approver must differ from the maker."
          right={<Badge kind="warn">{pendingDefs.length} awaiting a checker</Badge>}>
          {pendingDefs.map((r: any) => (
            <div key={r.id} className="cfgform-block">
              <div className="cfgform-block-head">
                <span className="cfgform-block-title">
                  {r.recordKey} <span className="muted">v{r.version} · maker {r.maker}
                    {r.jurisdiction ? ` · ${r.jurisdiction}` : ""}</span>
                </span>
                <span>
                  <Button kind="subtle" onClick={() => masters.approve(r.id, actor)
                    .then(() => { notify("Approved"); reload(); })
                    .catch((e) => notify(e.message, true))}>Approve</Button>{" "}
                  <Button kind="danger" onClick={() => {
                    if (!window.confirm(`Reject pending definition ${r.recordKey}?`)) return;
                    masters.reject(r.id, actor).then(() => { notify("Rejected"); reload(); })
                      .catch((e) => notify(e.message, true));
                  }}>Reject</Button>
                </span>
              </div>
              {r.comment && <div className="prov">Maker rationale: {r.comment}</div>}
              <ModelChangeTable before={activeFor(r)} after={r.payload} />
            </div>
          ))}
        </Card>
      )}

      <Card title="Author / edit a model definition"
        sub="A structured editor over the definition payload; the Raw JSON toggle stays available as an escape hatch. Submit goes through maker-checker."
        right={isEdit ? <Badge kind="warn">EDIT · supersedes v{activeMatch.version}</Badge> : <HumanBadge label="MAKER-CHECKER" />}>
        <div className="grid cols-2" style={{ alignItems: "end" }}>
          <Field label="Record key" required><input value={recordKey} onChange={(e) => setRecordKey(e.target.value)} /></Field>
          <Field label="Jurisdiction (optional override)"><input value={jurisdiction} onChange={(e) => setJurisdiction(e.target.value)} placeholder="(default)" /></Field>
        </div>

        <div className="cfgform-mb-toolbar">
          <button type="button" className={`btn ${mode === "form" ? "" : "subtle"}`} style={{ fontSize: 11 }}
            onClick={() => (mode === "form" ? undefined : toForm())}>Form</button>
          <button type="button" className={`btn ${mode === "raw" ? "" : "subtle"}`} style={{ fontSize: 11 }}
            onClick={() => (mode === "raw" ? undefined : toRaw())}>Raw JSON</button>
          <span className="muted" style={{ fontSize: 11 }}>
            {mode === "form" ? "structured — sections & parameters" : "escape hatch — hand-edit the full payload"}
          </span>
        </div>

        {mode === "form" ? (
          <div>
            <div className="cfgform-mb-grid">
              <Field label="Model key" required><input value={model.modelKey ?? ""} onChange={(e) => setField("modelKey", e.target.value)} /></Field>
              <Field label="Display name"><input value={model.displayName ?? ""} onChange={(e) => setField("displayName", e.target.value)} /></Field>
              <Field label="Selector · jurisdiction" hint="blank = any"><input value={model.selector?.jurisdiction ?? ""} onChange={(e) => setSelector("jurisdiction", e.target.value)} /></Field>
              <Field label="Selector · sector" hint="blank = any"><input value={model.selector?.sector ?? ""} onChange={(e) => setSelector("sector", e.target.value)} /></Field>
              <Field label="Selector · segment" hint="blank = any"><input value={model.selector?.segment ?? ""} onChange={(e) => setSelector("segment", e.target.value)} /></Field>
              <Field label="Rating model of record" hint="on = authoritative rating (not advisory)">
                <label className="inline" style={{ padding: "6px 0" }}>
                  <input type="checkbox" checked={!!model.ratingModelOfRecord} style={{ width: "auto" }}
                    onChange={(e) => setMor(e.target.checked)} />
                  <span className="muted" style={{ fontSize: 12 }}>{model.ratingModelOfRecord ? "true" : "false"}</span>
                </label>
              </Field>
            </div>

            <SectionsEditor value={model.sections || []} tick={formTick} bump={bump} onChange={(secs) => setField("sections", secs)} />

            <ScaleEditor bands={declaredBands} scale={model.scale ?? null}
              scales={scales.data} onChange={setScale} />

            <div className="cfgform-mb-note">
              Constraints (min/max answered · mandatory questions) and the composite score-to-band
              ladder are preserved as-is and can be fine-tuned via the <b>Raw JSON</b> toggle.
            </div>
          </div>
        ) : (
          <Field label="Definition (JSON)" error={rawError || undefined}>
            <textarea rows={22} value={rawText} onChange={(e) => {
              setRawText(e.target.value);
              try { JSON.parse(e.target.value); setRawError(""); } catch (err: any) { setRawError("Invalid JSON: " + err.message); }
            }} style={{ fontFamily: "ui-monospace, Menlo, monospace", fontSize: 12 }} />
          </Field>
        )}

        <Card title="Authoring gate"
          sub="The SAME payload validator the submit path enforces, run as a dry-run on what you have composed. A blocking finding is a 400 at submit — never a silently repaired payload."
          right={liveReport
            ? (liveReport.ok ? <Badge kind="ok">WOULD ACCEPT</Badge> : <Badge kind="bad">WOULD REFUSE</Badge>)
            : undefined}>
          <Findings report={liveReport} loading={checking} />
        </Card>

        <Card title="Selector resolution"
          sub="Where this model's selector would put it in the resolution order — and whether it would be AMBIGUOUS with a model that is already live."
          right={preview ? <Badge kind={previewTone(preview.outcome)}>{preview.outcome.replace(/_/g, " ")}</Badge> : undefined}>
          {!preview ? <span className="muted" style={{ fontSize: 12 }}>Checking the selector…</span> : (
            <div>
              <div className="prov">
                Targets <b>{preview.profile.jurisdiction || "any jurisdiction"}</b> ·{" "}
                <b>{preview.profile.sector || "any sector"}</b> ·{" "}
                <b>{preview.profile.segment || "any segment"}</b> — resolves today to{" "}
                <b>{preview.resolvesTodayModelKey || preview.resolvesToday || "nothing"}</b>
                {preview.resolvesTodayVersion ? ` (v${preview.resolvesTodayVersion})` : ""}; this
                submission would be v{preview.prospectiveVersion}.
              </div>
              <div style={{ marginTop: 6, fontSize: 12 }}>
                {preview.ambiguous && <Badge kind="bad">AMBIGUOUS SELECTOR</Badge>} {preview.message}
              </div>
              {preview.tiedWith.length > 0 && (
                <div className="muted" style={{ fontSize: 11, marginTop: 4 }}>
                  Identical selector: {preview.tiedWith.join(", ")}
                </div>
              )}
            </div>
          )}
        </Card>

        {isEdit && current.ok && (
          <Card title="What changes on approval"
            sub="The component-level diff a checker will read, over the active version of this record.">
            <ModelChangeTable before={activeMatch.payload} after={current.value} />
          </Card>
        )}

        <RationaleBox value={rationale} onChange={setRationale} show={attempted} required={isEdit}
          label={isEdit ? "Change rationale (required)" : "Rationale (optional for a new definition)"} />

        <div className="btnrow">
          <Button kind="primary" onClick={submit}>Submit for approval</Button>
          <Button kind="subtle" onClick={resetStarter}>Reset to starter</Button>
        </div>
      </Card>
    </div>
  );
}
