import { useMemo, useState } from "react";
import { fmt, masters } from "../api";
import { useApp } from "../app-context";
import { Badge, Button, Card, DeterministicBadge, Field, HumanBadge, InfoDot, Tabs, useAsync } from "../ui";
import { PROFILE_POLICY_FIELDS, PROFILE_TAB_DEFS } from "./Counterparties";

/**
 * Borrower Profile Policy — a visual editor for the `BORROWER_PROFILE_POLICY` master.
 *
 * The master carries FIELD-LEVEL overrides for the seven borrower-profile tabs: a field
 * can be marked `mandatory` (hard-required, drives the deterministic completeness / sign-off
 * gate) or `hidden` (removed from the profile screen). Anything NOT listed defaults to
 * visible + optional. Resolution is by `recordKey` (a jurisdiction such as IN-RBI, or a
 * `JUR:SEGMENT` key, or DEFAULT).
 *
 * This is an ADMIN / deterministic surface — no AI in this path. Every save goes through the
 * generic Master-Data maker-checker workflow: the submission lands as PENDING_APPROVAL and a
 * DIFFERENT actor must approve it (SoD) before it becomes the active policy. We NEVER
 * auto-approve here; approval happens through the same governed queue (surfaced below and in
 * Master Data). Only fields where mandatory or hidden is true are emitted (compact overrides).
 */

const MASTER_TYPE = "BORROWER_PROFILE_POLICY";

// Boolean profile fields are never null (primitive booleans; false is a valid answer), so marking
// one "mandatory" can never be UNsatisfied — it would be a silent no-op. They are Hidden-only here;
// the backend gate independently ignores mandatory on these keys.
const BOOLEAN_POLICY_FIELDS = new Set<string>([
  "lastAuditQualified", "willfulDefaulter", "crilcReported", "statutoryDuesDefault",
  "prioritySector", "relatedPartyLending",
]);

type Override = { mandatory: boolean; hidden: boolean };
type OverrideMap = Record<string, Record<string, Override>>;

const EMPTY: Override = { mandatory: false, hidden: false };

export default function BorrowerProfilePolicy() {
  const { actor, notify, nav } = useApp();
  const records = useAsync<any[]>(() => masters.list(MASTER_TYPE).catch(() => []), []);
  const pending = useAsync<any[]>(() => masters.pending().catch(() => []), []);

  const [recordKey, setRecordKey] = useState("");
  const [jurisdiction, setJurisdiction] = useState("");
  const [segment, setSegment] = useState("");
  const [label, setLabel] = useState("");
  const [overrides, setOverrides] = useState<OverrideMap>({});
  const [rationale, setRationale] = useState("");
  const [activeTab, setActiveTab] = useState(PROFILE_TAB_DEFS[0].key);
  const [busy, setBusy] = useState(false);
  const [loadedKey, setLoadedKey] = useState<string | null>(null);

  const activeRecords = records.data || [];
  const pendingForType = (pending.data || []).filter((p: any) => p.masterType === MASTER_TYPE);

  const reload = () => { records.reload(); pending.reload(); };

  const get = (tabKey: string, fieldKey: string): Override => overrides[tabKey]?.[fieldKey] || EMPTY;

  // A field can't be both hidden AND mandatory — that's a contradiction; the last toggle wins and
  // clears the other. Otherwise a straightforward per-field toggle into the override map.
  const toggle = (tabKey: string, fieldKey: string, which: "mandatory" | "hidden") =>
    setOverrides((prev) => {
      const tab = { ...(prev[tabKey] || {}) };
      const cur: Override = { ...EMPTY, ...(tab[fieldKey] || {}) };
      cur[which] = !cur[which];
      if (which === "hidden" && cur.hidden) cur.mandatory = false;
      if (which === "mandatory" && cur.mandatory) cur.hidden = false;
      tab[fieldKey] = cur;
      return { ...prev, [tabKey]: tab };
    });

  const loadRecord = (rec: any) => {
    const p = rec?.payload || {};
    setRecordKey(String(rec?.recordKey || ""));
    setJurisdiction(String(p.jurisdiction || rec?.jurisdiction || ""));
    setSegment(String(p.segment || ""));
    setLabel(String(p.label || ""));
    const ov: OverrideMap = {};
    for (const t of (p.tabs || [])) {
      if (!t?.key) continue;
      const m: Record<string, Override> = {};
      for (const f of (t.fields || [])) {
        if (f?.key) m[f.key] = { mandatory: !!f.mandatory, hidden: !!f.hidden };
      }
      ov[t.key] = m;
    }
    setOverrides(ov);
    setRationale("");
    setLoadedKey(String(rec?.recordKey || ""));
  };

  const startNew = () => {
    setRecordKey("");
    setJurisdiction("");
    setSegment("");
    setLabel("");
    setOverrides({});
    setRationale("");
    setLoadedKey(null);
  };

  // Always emit ALL seven tabs (matching the seeded shape) so the completeness meter keeps showing
  // all tab chips; within each, list only the fields that carry an override (mandatory OR hidden).
  const buildTabs = () =>
    PROFILE_TAB_DEFS.map((t) => {
      const fields = (PROFILE_POLICY_FIELDS[t.key] || [])
        .map((f) => {
          const o = get(t.key, f.key);
          // Booleans can't be gated (false is a valid answer) — never emit mandatory for them.
          const mandatory = !!o.mandatory && !BOOLEAN_POLICY_FIELDS.has(f.key);
          return mandatory || o.hidden ? { key: f.key, mandatory, hidden: !!o.hidden } : null;
        })
        .filter(Boolean);
      return { key: t.key, label: t.label, fields };
    });

  const totals = useMemo(() => {
    let mand = 0, hid = 0;
    for (const t of PROFILE_TAB_DEFS) {
      for (const f of (PROFILE_POLICY_FIELDS[t.key] || [])) {
        const o = get(t.key, f.key);
        if (o.mandatory) mand += 1;
        if (o.hidden) hid += 1;
      }
    }
    return { mand, hid };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [overrides]);

  const submit = async () => {
    const key = recordKey.trim();
    if (!key) { notify("Record key required (e.g. IN-RBI, DEFAULT, or JUR:SEGMENT)", true); return; }
    setBusy(true);
    try {
      const payload = {
        label: label.trim() || key,
        jurisdiction: jurisdiction.trim(),
        segment: segment.trim(),
        tabs: buildTabs(),
      };
      const body: any = { recordKey: key, payload };
      if (rationale.trim()) body.comment = rationale.trim();
      const m = await masters.submit(MASTER_TYPE, body, actor);
      notify(`Proposed ${MASTER_TYPE}/${key}${m?.version ? ` v${m.version}` : ""} — PENDING a different checker's approval (SoD)`);
      reload();
    } catch (e: any) { notify(e.message, true); } finally { setBusy(false); }
  };

  const decide = async (id: number, fn: () => Promise<any>, ok: string) => {
    try { await fn(); notify(ok); reload(); } catch (e: any) { notify(e.message, true); }
  };

  const tabFields = PROFILE_POLICY_FIELDS[activeTab] || [];

  return (
    <div className="grid">
      <Card
        title="Borrower Profile Policy · maker-checker"
        sub="Field-level overrides for the seven borrower-profile tabs. Mark a field mandatory (hard-required, drives the deterministic completeness / sign-off gate) or hidden (removed from the profile screen). Fields left untouched stay visible + optional. Resolution is by record key (jurisdiction, JUR:SEGMENT, or DEFAULT)."
        right={
          <span className="btnrow">
            <DeterministicBadge label="ADMIN · DETERMINISTIC" />
            <HumanBadge label="MAKER-CHECKER" />
            <Badge kind={pendingForType.length > 0 ? "warn" : ""}>{pendingForType.length} pending</Badge>
          </span>
        }
      >
        <div className="gate">
          Saving proposes a new version through the generic Master-Data workflow — it lands as
          PENDING_APPROVAL and a <strong>different actor</strong> must approve it (segregation of
          duties) before it becomes the active policy. Nothing is auto-approved here.
        </div>
      </Card>

      <div className="grid cols-2">
        {/* -------- existing records -------- */}
        <Card
          title={`Active policies · ${MASTER_TYPE}`}
          sub={records.loading ? "Loading…" : `${activeRecords.length} active record(s)`}
          right={<Button kind="ghost" onClick={startNew}>+ New policy</Button>}
        >
          {activeRecords.length === 0 ? (
            <div className="muted">No active policies yet — create one with + New policy. Until a policy exists, every profile field is visible + optional.</div>
          ) : (
            <div className="table-scroll">
              <table>
                <thead><tr><th>Record key</th><th>Label</th><th>Ver</th><th>Overrides</th><th /></tr></thead>
                <tbody>
                  {activeRecords.map((r: any) => {
                    const nTabs = (r?.payload?.tabs || []).length;
                    const nFields = (r?.payload?.tabs || []).reduce((a: number, t: any) => a + ((t?.fields || []).length), 0);
                    return (
                      <tr key={r.id}>
                        <td><b>{r.recordKey}</b>{r.jurisdiction && <div className="muted" style={{ fontSize: 11 }}>{r.jurisdiction}</div>}</td>
                        <td>{r?.payload?.label || "—"}</td>
                        <td className="mono">v{r.version}</td>
                        <td className="mono"><small>{nFields} field(s) · {nTabs} tab(s)</small></td>
                        <td>
                          <Button kind="ghost" onClick={() => loadRecord(r)}>
                            {loadedKey === r.recordKey ? "Loaded" : "Load / edit"}
                          </Button>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}
        </Card>

        {/* -------- pending approvals (SoD) -------- */}
        <Card
          title="Pending approval"
          sub={pendingForType.length === 0 ? "No pending policy changes." : `${pendingForType.length} pending · a different actor must approve (SoD)`}
        >
          {pendingForType.length === 0 ? (
            <div className="muted">
              Proposed changes appear here (and in Master Data) until a checker approves them.{" "}
              <button className="btn subtle" style={{ fontSize: 11, padding: "2px 8px" }} onClick={() => nav("masters")}>Open Master Data</button>
            </div>
          ) : (
            <div className="table-scroll">
              <table>
                <thead><tr><th>Key</th><th>Maker</th><th>When</th><th>Decide</th></tr></thead>
                <tbody>
                  {pendingForType.map((r: any) => {
                    const isMaker = r.maker === actor;
                    return (
                      <tr key={r.id}>
                        <td><b>{r.recordKey}</b> <span className="muted">v{r.version}</span></td>
                        <td className="mono"><small>{r.maker}</small></td>
                        <td className="mono"><small>{fmt.dateTime(r.makerAt)}</small></td>
                        <td>
                          <div className="btnrow">
                            <button className="btn subtle" style={{ fontSize: 11, padding: "3px 8px" }}
                              disabled={isMaker}
                              title={isMaker ? "SoD: the maker cannot approve their own change" : undefined}
                              onClick={() => decide(r.id, () => masters.approve(r.id, actor), "Policy approved — now active")}>Approve</button>
                            <button className="btn danger" style={{ fontSize: 11, padding: "3px 8px" }}
                              disabled={isMaker}
                              onClick={() => { if (window.confirm(`Reject pending policy ${r.recordKey}?`)) decide(r.id, () => masters.reject(r.id, actor), "Rejected"); }}>Reject</button>
                          </div>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}
        </Card>
      </div>

      {/* -------- editor -------- */}
      <Card title={loadedKey ? `Edit policy · ${loadedKey}` : "New policy"}
        sub="Set the record key + scope, then toggle Mandatory / Hidden per field. A field can’t be both — hidden wins.">
        <div className="grid cols-3" style={{ alignItems: "end" }}>
          <Field label="Record key" required hint="Jurisdiction (e.g. IN-RBI), JUR:SEGMENT, or DEFAULT">
            <input value={recordKey} onChange={(e) => setRecordKey(e.target.value)} placeholder="e.g. IN-RBI" />
          </Field>
          <Field label="Jurisdiction" hint="Stored in the payload for reference">
            <input value={jurisdiction} onChange={(e) => setJurisdiction(e.target.value)} placeholder="e.g. IN-RBI" />
          </Field>
          <Field label="Segment (optional)">
            <input value={segment} onChange={(e) => setSegment(e.target.value)} placeholder="e.g. MID_CORPORATE" />
          </Field>
          <Field label="Label" hint="Human-friendly name shown in the list">
            <input value={label} onChange={(e) => setLabel(e.target.value)} placeholder="e.g. India (RBI) borrower profile policy" />
          </Field>
          <Field label="Change rationale (optional)">
            <input value={rationale} onChange={(e) => setRationale(e.target.value)} placeholder="Why this change?" />
          </Field>
          <div className="btnrow" style={{ alignItems: "center" }}>
            <Badge kind="warn">{totals.mand} mandatory</Badge>
            <Badge kind="info">{totals.hid} hidden</Badge>
          </div>
        </div>

        <div style={{ marginTop: 12 }}>
          <Tabs
            active={activeTab}
            onChange={setActiveTab}
            tabs={PROFILE_TAB_DEFS.map((t) => {
              const fields = PROFILE_POLICY_FIELDS[t.key] || [];
              const n = fields.filter((f) => { const o = get(t.key, f.key); return o.mandatory || o.hidden; }).length;
              return { key: t.key, label: <>{t.label}{n > 0 && <> <span className="badge info" style={{ fontSize: 10 }}>{n}</span></>}</> };
            })}
          />
        </div>

        <div className="table-scroll" style={{ marginTop: 8 }}>
          <table>
            <thead>
              <tr>
                <th>Field</th>
                <th style={{ width: 120 }}>Mandatory</th>
                <th style={{ width: 120 }}>Hidden</th>
                <th>Effect</th>
              </tr>
            </thead>
            <tbody>
              {tabFields.map((f) => {
                const o = get(activeTab, f.key);
                return (
                  <tr key={f.key}>
                    <td><b>{f.label}</b><br /><small className="prov">{f.key}</small></td>
                    <td>
                      {BOOLEAN_POLICY_FIELDS.has(f.key)
                        ? <span className="muted" title="Yes/No fields can't be made mandatory — 'No' is a valid answer">n/a</span>
                        : (
                          <label className="inline">
                            <input type="checkbox" style={{ width: "auto" }} checked={o.mandatory}
                              onChange={() => toggle(activeTab, f.key, "mandatory")} /> required
                          </label>
                        )}
                    </td>
                    <td>
                      <label className="inline">
                        <input type="checkbox" style={{ width: "auto" }} checked={o.hidden}
                          onChange={() => toggle(activeTab, f.key, "hidden")} /> hidden
                      </label>
                    </td>
                    <td>
                      {o.hidden ? <Badge kind="info">not shown</Badge>
                        : (o.mandatory && !BOOLEAN_POLICY_FIELDS.has(f.key)) ? <Badge kind="warn">required *</Badge>
                        : <span className="muted">visible · optional</span>}
                    </td>
                  </tr>
                );
              })}
              {tabFields.length === 0 && (
                <tr><td colSpan={4} className="muted">No known fields for this tab.</td></tr>
              )}
            </tbody>
          </table>
        </div>

        <div className="btnrow" style={{ marginTop: 12, alignItems: "center" }}>
          <Button onClick={submit} busy={busy} disabled={!recordKey.trim()}>Propose policy (maker-checker)</Button>
          <span className="sub">
            Submits for a checker’s approval — a different actor must approve before it becomes active.
            <InfoDot text="Only fields marked mandatory or hidden are stored (compact overrides). The submission enters the generic Master-Data PENDING queue; server-side enforces checker ≠ maker." />
          </span>
        </div>
      </Card>

      {/* -------- live preview -------- */}
      <Card title="Preview" sub="What this policy does to each borrower-profile tab, at a glance.">
        <div className="grid cols-2">
          {PROFILE_TAB_DEFS.map((t) => {
            const fields = PROFILE_POLICY_FIELDS[t.key] || [];
            const mand = fields.filter((f) => get(t.key, f.key).mandatory);
            const hid = fields.filter((f) => get(t.key, f.key).hidden);
            return (
              <div className="card" key={t.key} style={{ margin: 0 }}>
                <div className="flexbetween">
                  <b style={{ fontSize: 13 }}>{t.label}</b>
                  <span className="btnrow">
                    <Badge kind={mand.length ? "warn" : ""}>{mand.length} req</Badge>
                    <Badge kind={hid.length ? "info" : ""}>{hid.length} hidden</Badge>
                  </span>
                </div>
                {mand.length === 0 && hid.length === 0 ? (
                  <div className="muted" style={{ marginTop: 6 }}>No overrides — all fields visible + optional.</div>
                ) : (
                  <div className="prov-chips" style={{ marginTop: 8 }}>
                    {mand.map((f) => (
                      <span key={`m-${f.key}`} className="prov-chip" style={{ borderColor: "var(--warn)", color: "var(--warn)" }}>* {f.label}</span>
                    ))}
                    {hid.map((f) => (
                      <span key={`h-${f.key}`} className="prov-chip" style={{ opacity: 0.7 }}>⦸ {f.label}</span>
                    ))}
                  </div>
                )}
              </div>
            );
          })}
        </div>
      </Card>
    </div>
  );
}
