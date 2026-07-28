import { useState } from "react";
import { fmt, masters, origination, perfection } from "../api";
import { useApp } from "../app-context";
import { Badge, Button, Card, EmptyState, EntityPicker, Field, HumanBadge, Modal, Select, statusTone, useAsync, Workspace } from "../ui";

/**
 * Mortgage / MOE security-perfection workspace.
 * Open a case over an obligor / facility / collateral; steps are materialised from
 * the CHECKLIST_MASTER PERFECTION_MOE row (title search → legal opinion → valuation →
 * MOE execution → MOE vetting → CERSAI filing). Each step is role-gated to its owner
 * role; the MOE-vetting step is SoD-gated against the MOE-execution actor. VENDOR steps
 * raise an EXTERNAL_VENDOR RFQ through the Query module.
 */
export default function Perfection() {
  const { actor, notify } = useApp();
  const inbox = useAsync(() => perfection.list(), []);
  const apps = useAsync(() => origination.list(), []);
  const [selected, setSelected] = useState<string | null>(null);
  const [opening, setOpening] = useState(false);

  const cases = inbox.data || [];
  const caseItems = cases.map((c: any) => ({
    id: c.perfRef,
    label: `${c.subjectType} ${c.subjectRef}`,
    sublabel: c.status,
    meta: c.perfRef,
  }));

  return (
    <Workspace
      picker={
        <EntityPicker
          label="MOE perfection cases"
          ariaLabel="Perfection case"
          placeholder="— select a case —"
          items={caseItems}
          value={selected}
          onChange={setSelected}
          loading={inbox.loading}
        />
      }
      actions={<Button kind="ghost" onClick={() => setOpening(true)}>+ New case</Button>}
    >
      {selected ? (
        <CaseDetail perfRef={selected} onChange={inbox.reload} />
      ) : cases.length === 0 ? (
        <Card>
          <EmptyState glyph="◰" title="No perfection cases yet"
            sub="Open a case with +&nbsp;New case to materialise the ordered MOE-perfection checklist."
            action={<Button kind="ghost" onClick={() => setOpening(true)}>+ New case</Button>} />
        </Card>
      ) : (
        <Card>
          <EmptyState glyph="◧" title="Select a case to open its checklist"
            sub="Pick a case above to load its ordered perfection steps — complete or waive per role, or raise a vendor RFQ." />
        </Card>
      )}

      {opening && (
        <Modal title="Open new perfection case" onClose={() => setOpening(false)}>
          <NewCase apps={apps.data || []} actor={actor} notify={notify}
            onDone={(ref) => { setOpening(false); inbox.reload(); setSelected(ref); }} />
        </Modal>
      )}
    </Workspace>
  );
}

function NewCase({ apps, actor, notify, onDone }: { apps: any[]; actor: string; notify: any; onDone: (ref: string) => void }) {
  const [subjectType, setSubjectType] = useState("COLLATERAL");
  const [subjectRef, setSubjectRef] = useState("");
  const [applicationRef, setApplicationRef] = useState<string>(apps[0]?.reference || "");
  const submit = async () => {
    if (!subjectRef.trim()) { notify("A subject reference is required", true); return; }
    try {
      const c = await perfection.create(
        { subjectType, subjectRef: subjectRef.trim(), applicationRef: applicationRef || undefined }, actor);
      notify(`Perfection case ${c.perfectionCase.perfRef} opened (${c.steps.length} steps)`);
      onDone(c.perfectionCase.perfRef);
    } catch (e: any) { notify(e.message, true); }
  };
  return (
    <>
      <Field label="Subject type">
        <select value={subjectType} onChange={(e) => setSubjectType(e.target.value)}>
          <option value="OBLIGOR">OBLIGOR</option>
          <option value="FACILITY">FACILITY</option>
          <option value="COLLATERAL">COLLATERAL</option>
        </select>
      </Field>
      <Field label="Subject reference">
        <input value={subjectRef} onChange={(e) => setSubjectRef(e.target.value)} placeholder="e.g. COL-000123" />
      </Field>
      <Field label="Application (optional — deal linkage)">
        <Select value={applicationRef} onChange={setApplicationRef} placeholder="(none)"
          options={apps.map((a) => ({ code: a.reference, label: `${a.reference} · ${a.counterpartyName}` }))} />
      </Field>
      <Button onClick={submit}>Open case</Button>
    </>
  );
}

function CaseDetail({ perfRef, onChange }: { perfRef: string; onChange: () => void }) {
  const { actor, notify } = useApp();
  const view = useAsync(() => perfection.view(perfRef), [perfRef]);
  // Vendors for VENDOR-step RFQs come from the VENDOR_MASTER — the human selects one,
  // never a hardcoded literal (config-as-data, mirrors MonitoringArtifacts).
  const vendors = useAsync(() => masters.list("VENDOR_MASTER").catch(() => [] as any[]), []);
  const [vendorSel, setVendorSel] = useState<Record<string, string>>({});
  const run = async (fn: () => Promise<any>, ok: string) => {
    try { await fn(); notify(ok); view.reload(); onChange(); }
    catch (e: any) { notify(e.message, true); }
  };
  if (view.loading) return <Card title="Loading…"><div className="loading" /></Card>;
  const d = view.data;
  const c = d.perfectionCase;
  return (
    <div className="grid">
      <Card title={`Perfection ${c.perfRef}`} sub={`${c.subjectType} · ${c.subjectRef}${c.applicationRef ? " · " + c.applicationRef : ""}`}
        right={<Badge kind={statusTone(c.status)}>{c.status}</Badge>}>
        <div className="perf-gate">
          <HumanBadge label="ROLE-GATED" />
          <span>Each step is completed / waived by its owner role. MOE vetting must be done by
            someone other than the MOE-execution actor (SoD). Case completes when every step is DONE or WAIVED.</span>
        </div>
        <table>
          <thead><tr><th>#</th><th>Step</th><th>Owner</th><th>Status</th><th>Actions</th></tr></thead>
          <tbody>
            {(d.steps || []).map((s: any) => (
              <tr key={s.id}>
                <td className="mono">{s.stepOrder + 1}</td>
                <td>{s.title}<br /><small className="prov">{s.stepKey}
                  {s.vendorQueryRef && <> · vendor {s.vendorQueryRef}</>}
                  {s.completedBy && <> · by {s.completedBy}</>}</small></td>
                <td><Badge kind="info">{s.ownerRole}</Badge></td>
                <td><Badge kind={s.status === "DONE" ? "ok" : s.status === "WAIVED" ? "info" : ""}>{s.status}</Badge></td>
                <td>
                  {!["DONE", "WAIVED"].includes(s.status) && (
                    <div className="btnrow">
                      <button className="btn subtle perf-btn"
                        onClick={() => run(() => perfection.complete(perfRef, s.stepKey,
                          { role: s.ownerRole, evidence: "DMS-PERF" }, actor), "Step completed")}>Complete</button>
                      <button className="btn subtle perf-btn"
                        onClick={() => {
                          const reason = window.prompt("Waiver note:");
                          if (reason !== null) run(() => perfection.waive(perfRef, s.stepKey,
                            { role: s.ownerRole, notes: reason }, actor), "Step waived");
                        }}>Waive…</button>
                      {s.ownerRole === "VENDOR" && !s.vendorQueryRef && (
                        <span style={{ display: "inline-flex", gap: 6, alignItems: "center" }}>
                          <select
                            style={{ width: "auto", minWidth: 130, padding: "3px 6px", fontSize: 11 }}
                            value={vendorSel[s.stepKey] ?? ""}
                            onChange={(e) => setVendorSel({ ...vendorSel, [s.stepKey]: e.target.value })}>
                            <option value="">— select vendor —</option>
                            {(vendors.data ?? []).map((v: any) => (
                              <option key={v.recordKey} value={v.recordKey}>
                                {v.payload?.name ? `${v.recordKey} · ${v.payload.name}` : v.recordKey}
                              </option>
                            ))}
                          </select>
                          <button className="btn subtle perf-btn"
                            disabled={!vendorSel[s.stepKey]}
                            onClick={() => run(() => perfection.vendorRfq(perfRef, s.stepKey,
                              { vendorId: vendorSel[s.stepKey] }, actor), "Vendor RFQ raised")}>Vendor RFQ</button>
                        </span>
                      )}
                    </div>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
        <small className="prov">Acting as <b>{actor}</b>. The declared role is the step's owner role;
          completing a step whose role you do not act as returns a 403.</small>
      </Card>
    </div>
  );
}
