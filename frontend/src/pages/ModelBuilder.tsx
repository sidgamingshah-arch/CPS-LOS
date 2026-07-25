/**
 * Model Builder — author and govern scoring-model definitions (MODEL_DEFINITION
 * master). A model is selected by jurisdiction/sector/segment and holds sections
 * (qualitative + quantitative) of typed questions (DROPDOWN / INPUT / NUMBER /
 * ITERATIVE) with visibility rules, min/max-answered constraints, master-driven
 * options and a weighted composite -> band. Definitions go through maker-checker;
 * the resolve tester shows which model a given deal profile would get.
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
import { masters, models } from "../api";
import { useApp } from "../app-context";
import { Badge, Button, Card, DeterministicBadge, EmptyState, Field, GovFlow, HumanBadge, InfoDot, useAsync } from "../ui";
import { JsonDiff, NumberInput, PayloadView, RationaleBox } from "../config-forms";

const STARTER = {
  modelKey: "my-model-v1",
  displayName: "My Model",
  selector: { jurisdiction: null, sector: null, segment: null },
  constraints: { minAnswered: 2, maxAnswered: 30, mandatory: ["q_lead"] },
  scoring: { bands: [{ band: "STRONG", min: 67 }, { band: "ADEQUATE", min: 45 }, { band: "WEAK", min: 0 }] },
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
  return m;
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

/* ================================================================ page */

export default function ModelBuilder() {
  const { actor, notify } = useApp();
  const active = useAsync(() => masters.list("MODEL_DEFINITION"), []);
  const pending = useAsync(() => masters.pending(), []);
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

  const bump = () => setFormTick((t) => t + 1);

  const pendingDefs = useMemo(
    () => (pending.data || []).filter((r: any) => r.masterType === "MODEL_DEFINITION"),
    [pending.data],
  );

  const reload = () => { active.reload(); pending.reload(); };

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

  const setField = (k: string, v: any) => setModel((m: any) => ({ ...m, [k]: v }));
  const setSelector = (k: string, v: string) => setModel((m: any) => ({ ...m, selector: { ...(m.selector || {}), [k]: v } }));
  const setMor = (checked: boolean) => setModel((m: any) => {
    const n = { ...m }; if (checked) n.ratingModelOfRecord = true; else delete n.ratingModelOfRecord; return n;
  });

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

  return (
    <div className="grid">
      <div className="gov-banner">
        <strong>MODEL BUILDER <InfoDot text={<>
          Configure scoring models as data — sections (qualitative + quantitative), typed questions
          (dropdown / input / number / iterative), visibility rules, min/max-answered constraints,
          master-driven options, weighted composite. Definitions are maker-checker governed.
        </>} /></strong>
        <span style={{ marginLeft: 16 }}>
          <GovFlow ai="USER · CONFIGURES" human="HUMAN · APPROVES DEFINITION" note="SCORING DETERMINISTIC" />
        </span>
      </div>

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
          {pendingDefs.length > 0 && (
            <div style={{ marginTop: 12 }}>
              <b>Pending approval <Badge kind="warn">{pendingDefs.length}</Badge></b>
              <table className="table">
                <tbody>
                  {pendingDefs.map((r: any) => (
                    <tr key={r.id}>
                      <td><b>{r.recordKey}</b> <span className="muted">v{r.version} · maker {r.maker}</span></td>
                      <td><Button kind="subtle" onClick={() => masters.approve(r.id, actor).then(() => { notify("Approved"); reload(); }).catch((e) => notify(e.message, true))}>Approve</Button></td>
                      <td><Button kind="danger" onClick={() => {
                        if (!window.confirm(`Reject pending definition ${r.recordKey}?`)) return;
                        masters.reject(r.id, actor).then(() => { notify("Rejected"); reload(); }).catch((e) => notify(e.message, true));
                      }}>Reject</Button></td>
                    </tr>
                  ))}
                </tbody>
              </table>
              <span className="muted" style={{ fontSize: 11 }}>SoD: the approver must differ from the maker.</span>
            </div>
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

            <div className="cfgform-mb-note">
              Constraints (min/max answered · mandatory questions) and score-to-band mapping are preserved
              as-is and can be fine-tuned via the <b>Raw JSON</b> toggle.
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

        {isEdit && current.ok && (
          <Card title="Diff vs active version" sub="What this submission changes on approval.">
            <JsonDiff before={activeMatch.payload} after={current.value} />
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
