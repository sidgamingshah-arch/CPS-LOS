import { useMemo, useState } from "react";
import { config, masters } from "../api";
import { useApp } from "../app-context";
import {
  AsyncState, Badge, Button, Card, CodeSelect, DataTable, DeterministicBadge, Field, Fold, GateButton, HumanBadge,
  NavLink, Notice, PageHeader, Panel, PendingApprovals, RefusalNotice, Select, StatusChip, TableScroll, Tabs,
  useAction, useAsync,
} from "../ui";
import { JsonDiff, masterDecision, RationaleBox } from "../config-forms";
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
 * DIFFERENT person must approve it (SoD) before it becomes the active policy. Nothing is
 * auto-approved here; the checker decides in the pending queue below (the same queue Master Data
 * shows across every type). Only fields where mandatory or hidden is true are emitted.
 *
 * HIDDEN WINS: a hidden field is never also mandatory. Ticking Hidden clears Mandatory and
 * disables it; a stored record that carries both flags is shown — and re-emitted — as hidden only.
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

/** The effective override: hidden wins, and a Yes/No field is never mandatory. */
function effective(o: Override, fieldKey: string): Override {
  return { hidden: o.hidden, mandatory: o.mandatory && !o.hidden && !BOOLEAN_POLICY_FIELDS.has(fieldKey) };
}

/** The record key a jurisdiction + segment scope resolves under (DEFAULT when neither is set). */
function suggestedKey(jurisdiction: string, segment: string): string {
  if (jurisdiction && segment) return `${jurisdiction}:${segment}`;
  return jurisdiction || "DEFAULT";
}

function overridesOf(payload: any): OverrideMap {
  const ov: OverrideMap = {};
  for (const t of (payload?.tabs || [])) {
    if (!t?.key) continue;
    const m: Record<string, Override> = {};
    for (const f of (t.fields || [])) if (f?.key) m[f.key] = { mandatory: !!f.mandatory, hidden: !!f.hidden };
    ov[t.key] = m;
  }
  return ov;
}

export default function BorrowerProfilePolicy() {
  const { actor } = useApp();
  const { run, busy, refusal, refusalKind } = useAction();
  const records = useAsync<any[]>(() => masters.list(MASTER_TYPE), []);
  const pending = useAsync<any[]>(() => masters.pending(), []);
  const jurs = useAsync<any[]>(() => config.jurisdictions(), []);

  const [recordKey, setRecordKey] = useState("");
  const [jurisdiction, setJurisdiction] = useState("");
  const [segment, setSegment] = useState("");
  const [label, setLabel] = useState("");
  const [overrides, setOverrides] = useState<OverrideMap>({});
  const [rationale, setRationale] = useState("");
  const [activeTab, setActiveTab] = useState(PROFILE_TAB_DEFS[0].key);
  const [loadedKey, setLoadedKey] = useState<string | null>(null);
  const [attempted, setAttempted] = useState(false);

  const activeRecords = records.data || [];
  const pendingForType = (pending.data || []).filter((p: any) => p.masterType === MASTER_TYPE);
  const jurOptions = (jurs.data || []).map((j: any) => ({ code: String(j.code), label: `${j.code}${j.name ? ` · ${j.name}` : ""}` }));

  const reload = () => { records.reload(); pending.reload(); };

  const get = (tabKey: string, fieldKey: string): Override => overrides[tabKey]?.[fieldKey] || EMPTY;

  // Hidden wins: ticking Hidden clears Mandatory (and the Mandatory box is disabled while hidden);
  // ticking Mandatory is only possible on a visible field.
  const toggle = (tabKey: string, fieldKey: string, which: "mandatory" | "hidden") =>
    setOverrides((prev) => {
      const tab = { ...(prev[tabKey] || {}) };
      const cur: Override = { ...EMPTY, ...(tab[fieldKey] || {}) };
      if (which === "mandatory" && cur.hidden) return prev;
      cur[which] = !cur[which];
      if (cur.hidden) cur.mandatory = false;
      tab[fieldKey] = cur;
      return { ...prev, [tabKey]: tab };
    });

  const loadRecord = (rec: any) => {
    const p = rec?.payload || {};
    setRecordKey(String(rec?.recordKey || ""));
    setJurisdiction(String(p.jurisdiction || rec?.jurisdiction || ""));
    setSegment(String(p.segment || ""));
    setLabel(String(p.label || ""));
    setOverrides(overridesOf(p));
    setRationale("");
    setAttempted(false);
    setLoadedKey(String(rec?.recordKey || ""));
  };

  const startNew = () => {
    setRecordKey("");
    setJurisdiction("");
    setSegment("");
    setLabel("");
    setOverrides({});
    setRationale("");
    setAttempted(false);
    setLoadedKey(null);
  };

  // Always emit ALL seven tabs (matching the seeded shape) so the completeness meter keeps showing
  // all tab chips; within each, list only the fields that carry an effective override.
  const buildTabs = () =>
    PROFILE_TAB_DEFS.map((t) => {
      const fields = (PROFILE_POLICY_FIELDS[t.key] || [])
        .map((f) => {
          const o = effective(get(t.key, f.key), f.key);
          return o.mandatory || o.hidden ? { key: f.key, mandatory: o.mandatory, hidden: o.hidden } : null;
        })
        .filter(Boolean);
      return { key: t.key, label: t.label, fields };
    });

  const totals = useMemo(() => {
    let mand = 0, hid = 0;
    for (const t of PROFILE_TAB_DEFS) {
      for (const f of (PROFILE_POLICY_FIELDS[t.key] || [])) {
        const o = effective(get(t.key, f.key), f.key);
        if (o.mandatory) mand += 1;
        if (o.hidden) hid += 1;
      }
    }
    return { mand, hid };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [overrides]);

  const key = recordKey.trim();
  const supersedes = activeRecords.find((r: any) => r.recordKey === key) || null;
  const keyError = attempted && !key ? "Record key is required (e.g. IN-RBI, DEFAULT, or JUR:SEGMENT)" : null;
  const suggestion = suggestedKey(jurisdiction, segment);

  const submit = () => {
    setAttempted(true);
    if (!key || (supersedes && !rationale.trim())) return;
    const payload = {
      label: label.trim() || key,
      jurisdiction: jurisdiction.trim(),
      segment: segment.trim(),
      tabs: buildTabs(),
    };
    const body: any = { recordKey: key, payload };
    if (rationale.trim()) body.comment = rationale.trim();
    run(() => masters.submit(MASTER_TYPE, body, actor), {
      success: (m: any) => `Submitted ${MASTER_TYPE}/${key}${m?.version ? ` v${m.version}` : ""} for approval — a different person must approve it (SoD)`,
      reload,
    });
  };

  const tabFields = PROFILE_POLICY_FIELDS[activeTab] || [];

  return (
    <div className="grid">
      <PageHeader lanes={["human", "det"]} laneLabels={{ human: "MAKER-CHECKER", det: "DETERMINISTIC GATE" }}
        status={pending.data
          ? <StatusChip status={pendingForType.length ? "PENDING" : "NONE"} label={`${pendingForType.length} PENDING`} />
          : null}
        actions={<>
          <Button onClick={startNew}>+ New policy</Button>
          <NavLink to="counterparties" opts={{ focus: "tab:profile" }} kind="button">Borrower profile on Counterparties →</NavLink>
        </>} />

      <div className="grid cols-2">
        {/* -------- active records -------- */}
        <Card title={`Active policies · ${MASTER_TYPE}`}
          sub="Resolution is by record key: a jurisdiction, JUR:SEGMENT, or DEFAULT."
          right={<DeterministicBadge label="OF RECORD" />}>
          <AsyncState q={records} what="borrower-profile policies" isEmpty={(d) => d.length === 0}
            empty={{
              title: "No active borrower-profile policy",
              sub: "Until one is approved, every profile field is visible and optional. Submit one with + New policy.",
            }}>
            {(rows) => (
              <DataTable<any> id="bpp-records" rows={rows} rowKey={(r) => String(r.id)} initialPageSize={10}
                rowClassName={(r) => (loadedKey === r.recordKey ? "is-selected" : undefined)}
                columns={[
                  { key: "recordKey", header: "Record key", nowrap: true,
                    render: (r) => (
                      <div className="stack gap-6">
                        <span className="ref">{r.recordKey}</span>
                        <span>
                          <Button kind="ghost" size="sm" onClick={() => loadRecord(r)}>
                            {loadedKey === r.recordKey ? "Loaded" : "Load / edit"}
                          </Button>
                        </span>
                      </div>
                    ) },
                  { key: "label", header: "Label", value: (r) => r?.payload?.label || "", render: (r) => r?.payload?.label || "—" },
                  { key: "version", header: "Ver", align: "right", render: (r) => `v${r.version}` },
                  { key: "overrides", header: "Overrides", align: "right", sortable: false,
                    value: (r) => (r?.payload?.tabs || []).reduce((a: number, t: any) => a + ((t?.fields || []).length), 0),
                    render: (r) => {
                      const nFields = (r?.payload?.tabs || []).reduce((a: number, t: any) => a + ((t?.fields || []).length), 0);
                      return <span className="mono small">{nFields} field(s)</span>;
                    } },
                  { key: "checker", header: "Approved by", sortable: false, render: (r) => <span className="ref">{r.checker || "—"}</span> },
                ]} />
            )}
          </AsyncState>
        </Card>

        {/* -------- pending approvals (SoD) -------- */}
        <Card title="Pending approval" sub="Open the changes, then approve with an optional note or reject with a reason."
          right={<HumanBadge label="MAKER-CHECKER" />}>
          <PendingApprovals<any>
            items={pendingForType} rowKey={(r) => String(r.id)} loading={pending.loading} error={pending.error}
            reload={reload} title="Policy changes" maker={(r) => r.maker}
            describe={(r) => ({
              title: <span className="ref">{r.recordKey}</span>,
              subtitle: `v${r.version}${r.payload?.label ? ` · ${r.payload.label}` : ""}`,
              submittedAt: r.makerAt, rationale: r.comment || undefined,
            })}
            renderDiff={(r) => <PolicyDiff rec={r} active={activeRecords} />}
            onApprove={(r, note) => masterDecision.approve(r.id, actor, note)}
            onReject={(r, reason) => masterDecision.reject(r.id, actor, reason)}
            empty="No borrower-profile policy change is waiting for approval." />
        </Card>
      </div>

      {/* -------- editor -------- */}
      <Card title={loadedKey ? `Edit policy · ${loadedKey}` : "New policy"}
        sub="Set the record key and scope, then tick Mandatory or Hidden per field. A field cannot be both — hidden wins."
        right={supersedes
          ? <StatusChip status="CHANGED" label={`SUPERSEDES v${supersedes.version}`} />
          : <StatusChip status="NEW" label="NEW RECORD KEY" />}>
        <div className="form-grid">
          <Field label="Jurisdiction" hint="Leave empty for a DEFAULT policy">
            <Select value={jurisdiction} onChange={setJurisdiction} options={jurOptions} autoSingle={false}
              placeholder={jurs.loading ? "Loading jurisdictions…" : "— none (DEFAULT) —"} ariaLabel="Jurisdiction" />
          </Field>
          <Field label="Segment (optional)">
            <CodeSelect domain="SEGMENT" value={segment} onChange={setSegment} applyMasterDefault={false} autoSingle={false}
              placeholder="— all segments —" ariaLabel="Segment" />
          </Field>
          <Field label="Record key" required error={keyError} hint={`Jurisdiction, JUR:SEGMENT, or DEFAULT · suggested ${suggestion}`}>
            <input value={recordKey} onChange={(e) => setRecordKey(e.target.value)} placeholder={suggestion} />
          </Field>
          <Field label="Label" hint="Shown in the list">
            <input value={label} onChange={(e) => setLabel(e.target.value)} placeholder="e.g. India (RBI) borrower profile policy" />
          </Field>
        </div>
        {jurs.error && <Notice kind="warn">Jurisdictions could not be loaded ({jurs.error}) — the jurisdiction picker is empty.</Notice>}
        <div className="row small">
          {key !== suggestion && (
            <Button kind="subtle" size="sm" onClick={() => setRecordKey(suggestion)}>Use suggested key {suggestion}</Button>
          )}
          <Badge kind="info">{totals.mand} mandatory</Badge>
          <Badge kind="info">{totals.hid} hidden</Badge>
        </div>

        <div className="mt-12">
          <Tabs
            active={activeTab}
            onChange={setActiveTab}
            tabs={PROFILE_TAB_DEFS.map((t) => {
              const fields = PROFILE_POLICY_FIELDS[t.key] || [];
              const n = fields.filter((f) => { const o = effective(get(t.key, f.key), f.key); return o.mandatory || o.hidden; }).length;
              return { key: t.key, label: n > 0 ? `${t.label} · ${n}` : t.label };
            })}
          />
        </div>

        <TableScroll>
          {/* ui-contract: allow raw-table — BPP field grid: a Mandatory / Hidden checkbox matrix editor */}
          <table>
            <thead>
              <tr>
                <th>Field</th>
                <th>Mandatory</th>
                <th>Hidden</th>
                <th>Effect</th>
              </tr>
            </thead>
            <tbody>
              {tabFields.map((f) => {
                const raw = get(activeTab, f.key);
                const o = effective(raw, f.key);
                const isBool = BOOLEAN_POLICY_FIELDS.has(f.key);
                return (
                  <tr key={f.key}>
                    <td><b>{f.label}</b><div className="mono small muted">{f.key}</div></td>
                    <td>
                      {isBool
                        ? <span className="muted small" title="Yes/No fields cannot be made mandatory — 'No' is a valid answer">n/a · Yes/No field</span>
                        : (
                          <span className="ask-check">
                            <label title={raw.hidden ? "Hidden wins — untick Hidden to make this field mandatory" : undefined}>
                              <input type="checkbox" checked={o.mandatory} disabled={raw.hidden}
                                aria-label={`${f.label} mandatory`} onChange={() => toggle(activeTab, f.key, "mandatory")} />
                              <span className="small">required</span>
                            </label>
                          </span>
                        )}
                    </td>
                    <td>
                      <span className="ask-check">
                        <label>
                          <input type="checkbox" checked={raw.hidden} aria-label={`${f.label} hidden`}
                            onChange={() => toggle(activeTab, f.key, "hidden")} />
                          <span className="small">hidden</span>
                        </label>
                      </span>
                    </td>
                    <td>
                      {o.hidden ? <Badge kind="info">NOT SHOWN</Badge>
                        : o.mandatory ? <Badge kind="warn">REQUIRED *</Badge>
                        : <span className="muted small">visible · optional</span>}
                    </td>
                  </tr>
                );
              })}
              {tabFields.length === 0 && (
                <tr><td colSpan={4} className="muted">No known fields for this tab.</td></tr>
              )}
            </tbody>
          </table>
        </TableScroll>

        <div className="mt-12">
          <RationaleBox value={rationale} onChange={setRationale} show={attempted} required={!!supersedes}
            label={supersedes ? `Change rationale (required — supersedes v${supersedes.version})` : "Rationale (optional for a new record key)"} />
        </div>
        <Notice kind="gate" lane="human" laneLabel="MAKER-CHECKER">
          Submitting creates a PENDING_APPROVAL version through the Master-Data workflow. A different person must approve it
          before it becomes the active policy; nothing is auto-approved. Only fields marked mandatory or hidden are stored.
        </Notice>
        {refusal && <RefusalNotice message={refusal} kind={refusalKind ?? undefined} rule="MAKER ≠ CHECKER" />}
        <div className="btnrow mt-12">
          <GateButton allowed={!!actor} reason={!actor ? "Sign in as a named human first" : null} busy={busy} onClick={submit}>
            Submit for approval
          </GateButton>
        </div>
      </Card>

      {/* -------- live preview (the tab labels above already carry each tab's count) -------- */}
      <Fold label="Show what this policy does to each borrower-profile tab">
        <Card title="Preview">
          <div className="grid cols-2">
            {PROFILE_TAB_DEFS.map((t) => {
              const fields = PROFILE_POLICY_FIELDS[t.key] || [];
              const mand = fields.filter((f) => effective(get(t.key, f.key), f.key).mandatory);
              const hid = fields.filter((f) => effective(get(t.key, f.key), f.key).hidden);
              return (
                <Panel key={t.key} title={t.label}
                  right={<span className="row gap-6"><Badge kind="info">{mand.length} req</Badge><Badge kind="info">{hid.length} hidden</Badge></span>}>
                  {mand.length === 0 && hid.length === 0 ? (
                    <div className="muted small">No overrides — all fields visible and optional.</div>
                  ) : (
                    <div className="chip-row">
                      {mand.map((f) => <Badge key={`m-${f.key}`} kind="warn">* {f.label}</Badge>)}
                      {hid.map((f) => <Badge key={`h-${f.key}`}>⦸ {f.label}</Badge>)}
                    </div>
                  )}
                </Panel>
              );
            })}
          </div>
        </Card>
      </Fold>
    </div>
  );
}

/** The pending payload against the active record it would supersede (same record key). */
function PolicyDiff({ rec, active }: { rec: any; active: any[] }) {
  const match = active.find((r) => r.recordKey === rec.recordKey && (r.jurisdiction || "") === (rec.jurisdiction || ""))
    || active.find((r) => r.recordKey === rec.recordKey) || null;
  return (
    <div className="stack">
      <div className="small muted">
        {match ? `Supersedes active v${match.version} (approved by ${match.checker ?? "—"})` : "New record key — nothing active under it"}
      </div>
      <JsonDiff before={match ? match.payload : null} after={rec.payload} />
    </div>
  );
}
