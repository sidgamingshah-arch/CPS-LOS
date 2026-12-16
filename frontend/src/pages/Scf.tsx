/**
 * SCF — Supply-Chain Finance product paper.
 *
 * An anchor-backed VENDOR / DEALER finance programme that spokes (the anchor's suppliers /
 * distributors) draw against. Create a DRAFT programme, add spokes that are judged
 * DETERMINISTICALLY against the pinned SCF_ELIGIBILITY snapshot + per-spoke cap (PASS/FAIL +
 * reasons), submit for approval (which raises a linked PRODUCT_PAPER noting in decision-service),
 * and approve/reject under segregation of duties + credit authority. On approval the programme
 * limit is registered into limit-service's own governed limit tree — SCF never writes an
 * authoritative figure itself.
 */

import { type ReactNode, useState } from "react";
import { scf, fmt } from "../api";
import { useApp } from "../app-context";
import { sameActor, sodReason } from "../authz";
import {
  Button, Card, CodeSelect, type Col, DataTable, DeterministicBadge, EmptyState, EntityPicker, ErrorState, Field,
  GateButton, HumanBadge, KeyValue, LoadingState, Modal, NavLink, Notice, PageHeader, Panel, RefusalNotice, Select,
  Stat, StatGrid, StatusChip, SubjectLink, useAction, useAsync, useCounterparties, useCounterparty, useFocus,
} from "../ui";

// ui-contract: allow raw-vocab — no CODE_VALUE domain SCF_PROGRAM_TYPE (backend follow-up: seed it)
const PROGRAM_TYPES = [{ code: "VENDOR", label: "Vendor finance" }, { code: "DEALER", label: "Dealer finance" }];

export default function Scf() {
  const { cpRef, cp } = useCounterparty();
  const programs = useAsync(() => scf.list(), []);
  const [selected, setSelected] = useState<string>("");
  const [showAll, setShowAll] = useState(false);
  const [showCreate, setShowCreate] = useState(false);
  const focused = useFocus("programme", (v) => { setSelected(v); setShowAll(true); });

  const all: any[] = programs.data || [];
  const scoped = cpRef && !showAll ? all.filter((p) => p.anchorRef === cpRef || p.anchorRef === cp?.reference) : all;
  const pickerItems = scoped.map((p: any) => ({
    id: p.scfRef as string,
    label: (p.anchorName || p.anchorRef) as string,
    sublabel: `${p.programType} · ${p.status}`,
    meta: p.scfRef as string,
  }));
  const focusMissing = !!focused && !!programs.data && !all.some((p) => p.scfRef === focused);

  const picker = (
    <div className="stack gap-6">
      <EntityPicker label="SCF programme" items={pickerItems} value={selected || null} onChange={setSelected}
        placeholder="Search SCF programmes" loading={programs.loading && !programs.data} />
      {cpRef && (
        <span className="row gap-6 small muted">
          {showAll ? "Showing every programme" : <>Showing programmes anchored on {cp?.legalName ?? <span className="ref">{cpRef}</span>}</>}
          <Button kind="subtle" size="sm" onClick={() => setShowAll((x) => !x)}>{showAll ? "Only this counterparty" : "Show all"}</Button>
        </span>
      )}
    </div>
  );

  return (
    <div className="grid">
      <PageHeader lanes={["human", "det"]} context={picker}
        actions={<Button onClick={() => setShowCreate(true)}>+ New programme</Button>} />

      {focusMissing && <Notice kind="warn">Record {focused} not found.</Notice>}
      {programs.error && !programs.data ? (
        <ErrorState what="SCF programmes" error={programs.error} status={programs.errorStatus} onRetry={programs.reload} />
      ) : selected ? (
        <ProgramDetail key={selected} scfRef={selected} onChanged={programs.reload} />
      ) : (
        <Card>
          <EmptyState glyph="◲" title={scoped.length === 0 && !programs.loading ? "No SCF programme here yet" : "Select a programme to manage its spokes"}
            sub="Pick a programme in the SCF programme picker above, or create one with + New programme. Spokes are added while the programme is DRAFT; it is then submitted for approval and approved or rejected by a different person, with credit authority."
            action={<Button size="sm" onClick={() => setShowCreate(true)}>+ New programme</Button>} />
        </Card>
      )}

      {showCreate && (
        <CreateProgramModal defaultAnchor={cpRef}
          onClose={() => setShowCreate(false)}
          onCreated={(ref) => { programs.reload(); setSelected(ref); setShowCreate(false); }} />
      )}
    </div>
  );
}

function CreateProgramModal({ defaultAnchor, onClose, onCreated }: {
  defaultAnchor?: string; onClose: () => void; onCreated: (scfRef: string) => void;
}) {
  const ctx = useApp();
  const { run, busy } = useAction();
  const { counterparties, loading } = useCounterparties();
  const initial = defaultAnchor ? counterparties.find((c) => c.reference === defaultAnchor || String(c.id) === defaultAnchor) : undefined;
  const [anchorId, setAnchorId] = useState<string>("");
  const effectiveAnchor = anchorId || (initial ? String(initial.id) : "");
  const [programType, setProgramType] = useState("");
  const [currency, setCurrency] = useState("");
  const [programLimit, setProgramLimit] = useState("");
  const [perSpokeCap, setPerSpokeCap] = useState("");
  const [err, setErr] = useState<Record<string, string>>({});

  const create = async () => {
    const anchor = counterparties.find((c) => String(c.id) === effectiveAnchor);
    const limit = parseFloat(programLimit.replace(/[, ]/g, ""));
    const cap = parseFloat(perSpokeCap.replace(/[, ]/g, ""));
    const e: Record<string, string> = {};
    if (!anchor) e.anchor = "Pick the anchor counterparty";
    if (!programType) e.type = "Select a programme type";
    if (!currency) e.currency = "Select the programme currency";
    if (!(limit > 0)) e.limit = "Programme limit must be positive";
    if (perSpokeCap.trim() && !(cap >= 0)) e.cap = "Enter an amount, or leave it blank";
    setErr(e);
    if (Object.keys(e).length) return;
    const v = await run(() => scf.create({
      anchorRef: anchor.reference, anchorName: anchor.legalName || undefined, programType,
      programLimit: limit, perSpokeCap: perSpokeCap.trim() ? cap : 0, currency,
    }, ctx.actor), { success: (x: any) => `Programme ${x.program.scfRef} created (DRAFT)` });
    if (v) onCreated(v.program.scfRef);
  };

  return (
    <Modal title="+ New programme" onClose={onClose}
      sub="An anchor-backed vendor or dealer finance programme that spokes draw against. Eligibility criteria are pinned from the SCF_ELIGIBILITY master at create."
      footer={<>
        <Button kind="subtle" onClick={onClose}>Cancel</Button>
        <Button busy={busy} onClick={create} disabled={counterparties.length === 0}>Create programme</Button>
      </>}>
      {counterparties.length === 0 && !loading ? (
        <Notice kind="warn">Onboard the anchor on <NavLink to="counterparties">Counterparties</NavLink> first.</Notice>
      ) : (
        <div className="form-grid">
          <Field label="Anchor counterparty" required error={err.anchor ?? null}>
            <Select value={effectiveAnchor} onChange={setAnchorId} placeholder="Select the anchor" autoSingle={false}
              options={counterparties.map((c: any) => ({ code: String(c.id), label: `${c.legalName} · ${c.reference}` }))} />
          </Field>
          <Field label="Programme type" required error={err.type ?? null}>
            <Select value={programType} onChange={setProgramType} placeholder="Select…" autoSingle={false} options={PROGRAM_TYPES} />
          </Field>
          <Field label="Currency" required error={err.currency ?? null}>
            <CodeSelect domain="CURRENCY" value={currency} onChange={setCurrency} placeholder="Select…" />
          </Field>
          <Field label={`Programme limit${currency ? ` (${currency})` : ""}`} required error={err.limit ?? null}>
            <input inputMode="decimal" value={programLimit} onChange={(e) => setProgramLimit(e.target.value)} />
          </Field>
          <Field label={`Per-spoke cap${currency ? ` (${currency})` : ""}`} error={err.cap ?? null}>
            <input inputMode="decimal" value={perSpokeCap} onChange={(e) => setPerSpokeCap(e.target.value)} />
          </Field>
        </div>
      )}
    </Modal>
  );
}

function ProgramDetail({ scfRef, onChanged }: { scfRef: string; onChanged: () => void }) {
  const ctx = useApp();
  const { run, busy, refusal, refusalKind } = useAction();
  const { counterparties } = useCounterparties();
  const view = useAsync(() => scf.get(scfRef), [scfRef]);
  const [spokeId, setSpokeId] = useState("");
  const [requested, setRequested] = useState("");
  const [err, setErr] = useState<Record<string, string>>({});

  const p = view.data?.program;
  const spokes: any[] = view.data?.spokes ?? [];
  const isDraft = p?.status === "DRAFT";
  const isPending = p?.status === "PENDING_APPROVAL";
  const refresh = () => { view.reload(); onChanged(); };

  if (view.loading && !view.data) return <LoadingState label={`Loading ${scfRef}`} />;
  if (view.error || !p) return <ErrorState what={`SCF programme ${scfRef}`} error={view.error ?? "Not found"} status={view.errorStatus} onRetry={view.reload} />;

  const ccy: string = p.currency || "";
  const decideBlock = sodReason(ctx.actor, { maker: p.raisedBy, rule: "APPROVER ≠ RAISER", makerRole: "raiser" });
  const withdrawBlock = sameActor(ctx.actor, p.raisedBy) ? null : `Only the raiser (${p.raisedBy}) may withdraw the programme`;

  const addSpoke = async () => {
    const spoke = counterparties.find((c) => String(c.id) === spokeId);
    const amt = parseFloat(requested.replace(/[, ]/g, ""));
    const e: Record<string, string> = {};
    if (!spoke) e.spoke = "Pick the spoke counterparty";
    if (!(amt > 0)) e.amt = "Requested amount must be positive";
    setErr(e);
    if (Object.keys(e).length) return;
    const r = await run(() => scf.addSpoke(scfRef, { spokeRef: spoke.reference, spokeName: spoke.legalName || undefined, requestedAmount: amt }, ctx.actor),
      { success: `Spoke ${spoke.reference} evaluated`, reload: view.reload });
    if (r) { setSpokeId(""); setRequested(""); }
  };

  const submit = () => run(() => scf.submit(scfRef, ctx.actor), {
    success: (v: any) => (v.program.notingRef ? `Submitted — linked noting ${v.program.notingRef}` : "Submitted (noting service unavailable — the programme continues)"),
    reload: refresh,
  });
  const approve = () => run((input) => scf.approve(scfRef, { note: String(input?.note ?? "").trim() || undefined }, ctx.actor), {
    confirm: {
      title: `Approve SCF programme ${scfRef}?`, confirmLabel: "Approve programme",
      body: `Approving registers the ${fmt.money(p.programLimit, ccy)} programme limit into the limit tree. You must differ from the raiser (${p.raisedBy}) and hold credit authority.`,
      fields: [{ name: "note", label: "Approval note (optional)", kind: "textarea" }],
    },
    success: (v: any) => (v.program.registeredLimitRef ? `Approved — limit node ${v.program.registeredLimitRef}` : "Approved (limit service unavailable — the approval stands)"),
    reload: refresh,
  });
  const reject = () => run((input) => scf.reject(scfRef, { note: String(input?.reason ?? "").trim() }, ctx.actor), {
    confirm: {
      title: `Reject SCF programme ${scfRef}?`, tone: "danger", confirmLabel: "Reject programme",
      fields: [{ name: "reason", label: "Rejection reason", kind: "textarea", required: true }],
    },
    success: "Programme rejected", reload: refresh,
  });
  const withdraw = () => run(() => scf.withdraw(scfRef, ctx.actor), {
    confirm: {
      title: `Withdraw SCF programme ${scfRef}?`, tone: "danger", confirmLabel: "Withdraw programme",
      body: "A withdrawn programme cannot be submitted or approved again.",
    },
    success: "Programme withdrawn", reload: refresh,
  });

  const spokeCols: Col<any>[] = [
    { key: "spokeRef", header: "Spoke", nowrap: true, render: (s) => <SubjectLink type="Counterparty" id={s.spokeRef} cp={s.spokeRef} /> },
    { key: "spokeName", header: "Name", render: (s) => s.spokeName || "—" },
    { key: "requestedAmount", header: "Requested", align: "right", nowrap: true, render: (s) => fmt.money(s.requestedAmount, ccy), value: (s) => s.requestedAmount ?? 0 },
    { key: "eligibilityResult", header: "Eligibility", render: (s) => <StatusChip status={s.eligibilityResult} />, value: (s) => s.eligibilityResult ?? "" },
    { key: "approvedCap", header: "Approved cap", align: "right", nowrap: true, render: (s) => (s.approvedCap > 0 ? fmt.money(s.approvedCap, ccy) : "—"), value: (s) => s.approvedCap ?? 0 },
    { key: "reasons", header: "Reasons", sortable: false, render: (s) => ((s.reasons ?? []).length === 0
      ? <span className="muted">—</span>
      : <ul className="scf-reasons">{s.reasons.map((r: string, i: number) => <li key={i}>{r}</li>)}</ul>) },
  ];

  return (
    <>
      <Card title={p.scfRef} sub={`${p.programType} · anchor ${p.anchorRef}`}
        right={<span className="row gap-6"><HumanBadge label="SoD · APPROVER ≠ RAISER" /><StatusChip status={p.status} /></span>}>
        <KeyValue keyPrefix="scf" items={[
          ["Anchor", <SubjectLink key="a" type="Counterparty" id={p.anchorRef} cp={p.anchorRef} label={p.anchorName || p.anchorRef} />],
          ["Programme limit", fmt.money(p.programLimit, ccy)],
          ["Per-spoke cap", fmt.money(p.perSpokeCap, ccy)],
          ["Raised by", <span key="r" className="ref">{p.raisedBy}</span>],
          ...(p.notingRef ? [["Linked noting", <SubjectLink key="n" type="Noting" id={p.notingRef} />] as [ReactNode, ReactNode]] : []),
          ...(p.registeredLimitRef ? [["Limit node", <SubjectLink key="l" type="LimitNode" id={p.registeredLimitRef} cp={p.anchorRef} />] as [ReactNode, ReactNode]] : []),
          ...(p.decidedBy ? [["Decided by", <span key="d" className="ref">{p.decidedBy}</span>] as [ReactNode, ReactNode]] : []),
        ]} />
        <Panel title="Programme roll-up" right={<DeterministicBadge />}>
          <StatGrid>
            <Stat label="Spokes" value={String(view.data.spokeCount ?? spokes.length)} />
            <Stat label="Eligible" value={String(view.data.eligibleCount ?? 0)} />
            <Stat label={`Requested Σ${ccy ? ` (${ccy})` : ""}`} value={fmt.money(view.data.requestedTotal, ccy)} />
            <Stat label={`Approved cap Σ${ccy ? ` (${ccy})` : ""}`} value={fmt.money(view.data.approvedCapTotal, ccy)} />
          </StatGrid>
        </Panel>
        {refusal && <RefusalNotice message={refusal} kind={refusalKind ?? undefined} rule="APPROVER ≠ RAISER" />}
        <div className="row mt-12">
          {isDraft && <Button busy={busy} onClick={submit}>Submit for approval</Button>}
          {isPending && <GateButton allowed={!decideBlock} reason={decideBlock} busy={busy} onClick={approve}>Approve</GateButton>}
          {isPending && <GateButton allowed={!decideBlock} reason={decideBlock} kind="ghost" busy={busy} onClick={reject}>Reject</GateButton>}
          {(isDraft || isPending) && <GateButton allowed={!withdrawBlock} reason={withdrawBlock} kind="subtle" busy={busy} onClick={withdraw}>Withdraw</GateButton>}
        </div>
      </Card>

      <Card title="Spokes" sub="Eligibility is judged against the pinned SCF_ELIGIBILITY snapshot and the per-spoke cap."
        right={<DeterministicBadge label="ELIGIBILITY · DETERMINISTIC" />}>
        <DataTable id={`scf-spokes-${scfRef}`} columns={spokeCols} rows={spokes} rowKey={(s) => String(s.id)}
          empty={<EmptyState glyph="◫" title="No spokes yet" sub={isDraft ? "Add the anchor's suppliers or distributors below." : "No spoke was added before the programme left DRAFT."} />} />
        {isDraft ? (
          <Panel title="Add a spoke">
            <p className="muted small">Spokes can be added while the programme is DRAFT. The spoke must be an onboarded counterparty.</p>
            <div className="form-grid">
              <Field label="Spoke counterparty" required error={err.spoke ?? null}>
                <Select value={spokeId} onChange={setSpokeId} placeholder="Select the spoke" autoSingle={false}
                  options={counterparties.filter((c) => c.reference !== p.anchorRef).map((c: any) => ({ code: String(c.id), label: `${c.legalName} · ${c.reference}` }))} />
              </Field>
              <Field label={`Requested amount${ccy ? ` (${ccy})` : ""}`} required error={err.amt ?? null}>
                <input inputMode="decimal" value={requested} onChange={(e) => setRequested(e.target.value)} />
              </Field>
            </div>
            <div className="row mt-8">
              <Button busy={busy} disabled={!spokeId} onClick={addSpoke}>Add and evaluate spoke</Button>
            </div>
          </Panel>
        ) : (
          <p className="muted small mt-8">Spokes are locked once the programme leaves DRAFT.</p>
        )}
      </Card>
    </>
  );
}
