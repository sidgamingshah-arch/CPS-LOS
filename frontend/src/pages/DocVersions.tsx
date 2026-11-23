/**
 * Document Versions — pre-populated document generation, the DMS version chain, stage ↔ template bindings.
 *
 *  1. GENERATE PRE-POPULATED. A document arrives filled from the deal's own deterministic data —
 *     obligor identity, every facility and sublimit, collateral and its perfection state,
 *     covenants, conditions precedent, the approved DoA authority and the NAMED approver, and the
 *     authoritative rating / pricing figures. The field ledger beside the preview shows each
 *     substituted value with the system of record that owns it.
 *
 *  2. VERSION HISTORY. Successive generations append to ONE ordered, append-only chain. Every
 *     version is immutable once written — its bytes live in the governed DMS and are re-verified
 *     against the digest captured at commit. Regenerating over a CONFIRM-LOCKED version is refused
 *     unless a named human states a reason, and never by the person whose sign-off it unwinds.
 *
 *  3. STAGE BINDINGS. Which EMAIL_TEMPLATE a lifecycle stage notifies with is DATA on the
 *     EMAIL_TEMPLATE master. An unbound stage is shown as such rather than hidden.
 *
 * Governance language: pre-population supplies FIGURES only, quoted verbatim from the source of
 * record — deterministic. A committed version records its OWN authorship (decision V99.7.47):
 * `modelDrafted` is the producing document's modelAuthored at commit, written once and never
 * re-read from the source document, which may have moved on since. A version committed before
 * that column existed carries no record, and reads PROVENANCE NOT STATED — never a guessed lane.
 */

import { useMemo, useState } from "react";
import {
  config, docStages, docVersions, docs, fmt,
  type DocStageEvent, type DocVersion, type DocVersionChain, type DocVersionView, type StageBindingView,
} from "../api";
import { useApp } from "../app-context";
import { sameActor } from "../authz";
import {
  AsyncState, Button, Card, DataTable, DeterministicBadge, DocumentFrame, Field, GateButton, GovFlow, HumanBadge,
  NavLink, Notice, PageHeader, ProvenanceBadge, RefusalNotice, RequireDeal, Select, StatusChip, Tabs, useAction,
  useAsync, useFocus,
} from "../ui";

type Tab = "generate" | "history" | "stages";
const MIN_SUPERSEDE_REASON = 10;

/**
 * KNOWN-DEFECTS D7 residue: the version's OWN authorship record (decision V99.7.47) — the producing
 * GeneratedDocument's modelAuthored, observed at commit. Absent / null on a version committed before
 * the column existed, which ProvenanceBadge renders as its third state, PROVENANCE NOT STATED.
 */
type VersionAuthorship = { modelDrafted?: boolean | null; draftedByCapability?: string | null };
const versionDrafted = (v: DocVersion): boolean | null => (v as DocVersion & VersionAuthorship).modelDrafted ?? null;
const authorshipText = (drafted: boolean | null) =>
  drafted === true ? "MODEL-POLISHED" : drafted === false ? "TEMPLATE-ASSEMBLED" : "NOT STATED";

function LockChip({ chain }: { chain: DocVersionChain }) {
  return chain.locked
    ? <StatusChip status="CONFIRMED" label={`CONFIRMED · LOCKED${chain.lockedBy ? ` · ${chain.lockedBy}` : ""}`} />
    : <StatusChip status="UNLOCKED" />;
}

export default function DocVersions() {
  const ctx = useApp();
  const [tab, setTab] = useState<Tab>("generate");
  const [chainRef, setChainRef] = useState("");
  const [openVersion, setOpenVersion] = useState<number | null>(null);
  const [focusMissing, setFocusMissing] = useState<string | null>(null);
  // Focus chain:<ref>: a chain of another deal moves the deal first, then opens (critic 12).
  useFocus("chain", (id) => {
    setFocusMissing(null);
    docVersions.chain(id).then((c) => {
      if (c.applicationReference && c.applicationReference !== ctx.ref) ctx.setDeal(c.applicationReference);
      setChainRef(c.chainRef);
      setOpenVersion(c.currentVersion);
      setTab("history");
    }).catch(() => setFocusMissing(id));
  });
  return (
    <div className="grid">
      <PageHeader lanes={["human", "det"]} context="deal"
        actions={<NavLink to="doccompare" kind="chip">Document Compare →</NavLink>} />
      {focusMissing && <Notice kind="warn">Record {focusMissing} not found.</Notice>}
      <RequireDeal>
        {(ref) => (
          <Body key={ref} dealRef={ref} tab={tab} setTab={setTab} chainRef={chainRef} setChainRef={setChainRef}
            openVersion={openVersion} setOpenVersion={setOpenVersion} />
        )}
      </RequireDeal>
    </div>
  );
}

function Body({ dealRef, tab, setTab, chainRef, setChainRef, openVersion, setOpenVersion }: {
  dealRef: string; tab: Tab; setTab: (t: Tab) => void; chainRef: string; setChainRef: (c: string) => void;
  openVersion: number | null; setOpenVersion: (v: number | null) => void;
}) {
  const ctx = useApp();
  const [reloadKey, setReloadKey] = useState(0);
  const chains = useAsync<DocVersionChain[]>(() => docVersions.chains(dealRef), [dealRef, reloadKey]);
  const list = chains.data ?? [];
  // The chain shown is the chosen one when it belongs to this deal, else the deal's first chain.
  const activeChain = list.find((c) => c.chainRef === chainRef) ?? list[0];
  const active = activeChain?.chainRef ?? "";
  return (
    <>
      <Card title="Documents of record" sub="Figures quoted from the deal of record into an append-only version chain in the governed DMS."
        right={<DeterministicBadge label="FIGURES QUOTED FROM SOURCE OF RECORD" />}>
        <GovFlow lane="det" ai="SOURCE OF RECORD PRE-POPULATES" human="HUMAN CONFIRMS"
          note="pre-population supplies figures only, quoted verbatim; the confirm-lock is recorded on Document Generation" />
        <div className="mt-8">
          <Tabs active={tab} onChange={(k) => setTab(k as Tab)} tabs={[
            { key: "generate", label: "Generate" },
            { key: "history", label: `Version history${chains.data ? ` (${list.length})` : ""}` },
            { key: "stages", label: "Stage templates" },
          ]} />
        </div>
      </Card>
      {tab === "generate" && (
        <GenerateCard dealRef={dealRef} chains={list}
          onDone={(c, v) => { setChainRef(c); setOpenVersion(v); setReloadKey((k) => k + 1); setTab("history"); }} />
      )}
      {tab === "history" && (
        <>
          <Card title="Document chains on this deal" right={<DeterministicBadge label="APPEND-ONLY" />}>
            <AsyncState q={chains} what="document chains" isEmpty={(d) => (d ?? []).length === 0}
              empty={{ title: "No versioned document yet", sub: "Generate a pre-populated version to start this deal's document chain." }}>
              {(rows) => (
                <DataTable<DocVersionChain> id="docversions-chains" minimal={rows.length <= 12} rows={rows} rowKey={(c) => c.chainRef}
                  rowClassName={(c) => (c.chainRef === active ? "is-selected" : undefined)}
                  onRowClick={(c) => { setChainRef(c.chainRef); setOpenVersion(c.currentVersion); }}
                  columns={[
                    { key: "chainRef", header: "Chain", nowrap: true, render: (c) => <span className="ref">{c.chainRef}</span> },
                    { key: "templateKey", header: "Template" },
                    { key: "versionCount", header: "Versions", align: "right" },
                    { key: "currentVersion", header: "Current", align: "right", render: (c) => `v${c.currentVersion}` },
                    { key: "locked", header: "Lock", value: (c) => (c.locked ? "LOCKED" : "UNLOCKED"), render: (c) => <LockChip chain={c} /> },
                    { key: "lastGeneratedAt", header: "Last generated", nowrap: true, render: (c) => fmt.dateTime(c.lastGeneratedAt ?? undefined) },
                    {
                      key: "open", header: "", sortable: false, filterable: false, csv: false,
                      render: (c) => <Button kind="subtle" size="sm" onClick={() => { setChainRef(c.chainRef); setOpenVersion(c.currentVersion); }}>Open</Button>,
                    },
                  ]} />
              )}
            </AsyncState>
          </Card>
          {activeChain && (
            <ChainVersions chain={activeChain} reloadKey={reloadKey} openVersion={openVersion ?? activeChain.currentVersion}
              setOpenVersion={setOpenVersion} />
          )}
        </>
      )}
      {tab === "stages" && <StagesTab dealRef={dealRef} actor={ctx.actor} />}
    </>
  );
}

function GenerateCard({ dealRef, chains, onDone }: { dealRef: string; chains: DocVersionChain[]; onDone: (chainRef: string, version: number) => void }) {
  const ctx = useApp();
  const templates = useAsync(() => docs.templates(), []);
  const [templateKey, setTemplateKey] = useState("");
  const { run, busy, refusal, refusalKind } = useAction();
  const lockedChain = useMemo(
    () => chains.find((c) => c.locked && c.templateKey.toUpperCase() === templateKey.toUpperCase()),
    [chains, templateKey],
  );
  const sod = lockedChain && sameActor(ctx.actor, lockedChain.lockedBy)
    ? `You (${ctx.actor}) signed off v${lockedChain.currentVersion} — a different person must supersede it (SoD)`
    : null;
  const generate = () => run((input) => docVersions.generate(dealRef, {
    templateKey, variables: {},
    ...(lockedChain ? { supersedeReason: String(input?.reason ?? "").trim() } : {}),
  }, ctx.actor), {
    confirm: lockedChain ? {
      title: `Supersede confirm-locked v${lockedChain.currentVersion}?`, tone: "danger", confirmLabel: "Generate and supersede",
      body: `Version ${lockedChain.currentVersion} of ${lockedChain.chainRef} was confirmed${lockedChain.lockedBy ? ` by ${lockedChain.lockedBy}` : ""}. Regenerating supersedes that sign-off; the locked version is never deleted or altered and keeps its own audit trail.`,
      fields: [{ name: "reason", label: "Supersede reason", kind: "textarea", required: true, min: MIN_SUPERSEDE_REASON, hint: `At least ${MIN_SUPERSEDE_REASON} characters; recorded on the superseded version.` }],
    } : undefined,
    success: (r) => `${r.chain.chainRef} — version ${r.version.version} committed${r.supersededLockedVersion ? " (superseded a confirm-locked version)" : ""}`,
    onDone: (r) => onDone(r.chain.chainRef, r.version.version),
  });
  return (
    <Card title="Generate a pre-populated version"
      sub="Fills the template from the deal of record, then commits it as the next immutable version of its chain."
      right={<DeterministicBadge />}>
      <div className="form-grid">
        <Field label="Template" required>
          <Select value={templateKey} onChange={setTemplateKey} placeholder="Select a template…"
            options={(templates.data ?? []).map((t: any) => ({ code: String(t.recordKey), label: `${t.recordKey} · ${t.format ?? "DOCX"}` }))} />
        </Field>
      </div>
      {templates.error && <Notice kind="err" title="Couldn't load templates">{templates.error}</Notice>}
      {lockedChain && (
        <Notice kind="gate" lane="human" laneLabel="SoD · SIGNER ≠ SUPERSEDER">
          Version {lockedChain.currentVersion} of <span className="ref">{lockedChain.chainRef}</span> is confirm-locked
          {lockedChain.lockedBy ? ` by ${lockedChain.lockedBy}` : ""} on{" "}
          <NavLink to="docgen" opts={lockedChain.currentSourceDocumentId != null ? { focus: `doc:${lockedChain.currentSourceDocumentId}` } : undefined}>Document Generation</NavLink>.
          Regenerating needs a recorded reason and is refused from the person who signed off.
        </Notice>
      )}
      <div className="mt-8">
        <GateButton allowed={!sod} reason={sod} busy={busy} disabled={!templateKey} onClick={generate}>
          {lockedChain ? "Generate and supersede…" : "Generate and commit version"}
        </GateButton>
      </div>
      {refusal && <RefusalNotice message={refusal} kind={refusalKind ?? undefined} />}
    </Card>
  );
}

function ChainVersions({ chain, reloadKey, openVersion, setOpenVersion }: {
  chain: DocVersionChain; reloadKey: number; openVersion: number; setOpenVersion: (v: number | null) => void;
}) {
  const ctx = useApp();
  const versions = useAsync<DocVersion[]>(() => docVersions.versions(chain.chainRef), [chain.chainRef, reloadKey]);
  const detail = useAsync<DocVersionView>(() => docVersions.version(chain.chainRef, openVersion), [chain.chainRef, openVersion, reloadKey]);
  const overrides = (versions.data ?? []).filter((v) => v.supersedeReason);
  return (
    <>
      <Card title={`Versions of ${chain.chainRef}`}
        sub="Immutable once written. A later generation appends a version and stamps the supersede pointer on the previous one."
        right={<DeterministicBadge label="IMMUTABLE · SHA-256 VERIFIED" />}>
        <AsyncState q={versions} what="versions" isEmpty={(d) => (d ?? []).length === 0} empty={{ title: "No versions on this chain" }}>
          {(rows) => (
            <DataTable<DocVersion> id="docversions-versions" minimal={rows.length <= 12} rows={rows} rowKey={(v) => String(v.id)}
              initialSort={{ key: "version", dir: "desc" }}
              rowClassName={(v) => (v.version === openVersion ? "is-selected" : undefined)}
              columns={[
                { key: "version", header: "Version", align: "right", render: (v) => <b>v{v.version}</b> },
                { key: "generatedAt", header: "Generated", nowrap: true, render: (v) => fmt.dateTime(v.generatedAt) },
                { key: "generatedBy", header: "By", render: (v) => v.generatedBy ?? "—" },
                {
                  // sourceStatus is immutable — the status AT COMMIT. The live lock belongs to the chain.
                  key: "sourceStatus", header: "Source doc at commit", render: (v) => (
                    <span className="row gap-6">
                      {v.sourceDocumentId != null
                        ? <NavLink to="docgen" opts={{ focus: `doc:${v.sourceDocumentId}` }}><span className="ref">#{v.sourceDocumentId}</span></NavLink>
                        : <span className="muted">—</span>}
                      <StatusChip status={v.sourceStatus} />
                      {v.current && chain.locked && <HumanBadge label="HUMAN CONFIRMS" />}
                    </span>
                  ),
                },
                {
                  // D7: the version's own authorship record; a legacy version (no record) reads NOT STATED.
                  key: "authorship", header: "Authorship", value: (v) => authorshipText(versionDrafted(v)),
                  render: (v) => <ProvenanceBadge modelDrafted={versionDrafted(v)} aiLabel="MODEL-POLISHED CLAUSES" engineLabel="TEMPLATE-ASSEMBLED" />,
                },
                { key: "contentSha256", header: "SHA-256", render: (v) => <span className="ref" title={v.contentSha256}>{v.contentSha256.slice(0, 12)}…</span> },
                { key: "changed", header: "Changed", align: "right", value: (v) => v.changedFields?.length ?? 0, render: (v) => v.changedFields?.length ?? 0 },
                {
                  key: "current", header: "State", value: (v) => (v.current ? "CURRENT" : "SUPERSEDED"),
                  // tone override: CURRENT is a version-chain position, not a workflow status
                  render: (v) => (v.current ? <StatusChip status="CURRENT" tone="ok" /> : <StatusChip status="SUPERSEDED" label={`SUPERSEDED → v${v.supersededByVersion}`} />),
                },
                {
                  key: "actions", header: "", sortable: false, filterable: false, csv: false, render: (v) => (
                    <div className="btnrow">
                      <Button kind="subtle" size="sm" onClick={() => setOpenVersion(v.version)}>View</Button>
                      <Button kind="subtle" size="sm" onClick={() => docVersions.download(chain.chainRef, v.version, ctx.actor, ctx.notify)}>Download</Button>
                    </div>
                  ),
                },
              ]} />
          )}
        </AsyncState>
        {overrides.length > 0 && (
          <Notice kind="warn" title="Confirm-lock overrides on this chain">
            <ul className="mb-0">
              {overrides.map((v) => (
                <li key={v.id}>
                  v{v.version} — superseded by {v.supersededBy} on {fmt.dateTime(v.supersededAt ?? undefined)}, overriding the sign-off
                  of {v.supersededLockConfirmedBy}: “{v.supersedeReason}”
                </li>
              ))}
            </ul>
          </Notice>
        )}
      </Card>

      <AsyncState q={detail} what={`version ${openVersion}`}>
        {(d) => {
          const ledger = d.version.prepopulatedFields ?? {};
          const sources = d.version.fieldSources ?? {};
          const keys = Object.keys(ledger);
          return (
            <>
              <Card title={`v${d.version.version} — field ledger`} sub={d.version.changeSummary ?? undefined}
                right={d.bytesIntact
                  ? <DeterministicBadge label="DMS BYTES VERIFIED" />
                  : <StatusChip status="FAILED" label="DMS DIGEST MISMATCH" />}>
                <DataTable<string> id="docversions-ledger" minimal={keys.length <= 12} rows={keys} rowKey={(k) => k}
                  empty="No pre-populated field recorded on this version."
                  columns={[
                    {
                      key: "field", header: "Field", value: (k) => k, render: (k) => (
                        <span className="row gap-6"><span className="ref">{k}</span>{d.version.changedFields?.includes(k) && <StatusChip status="CHANGED" />}</span>
                      ),
                    },
                    { key: "value", header: "Value (quoted)", value: (k) => String(ledger[k]), render: (k) => <span className="mono">{String(ledger[k])}</span> },
                    { key: "source", header: "Source of record", value: (k) => sources[k] ?? "", render: (k) => <span className="muted">{sources[k] ?? "—"}</span> },
                  ]} />
              </Card>
              {/* D7: the chip follows the version's OWN modelDrafted, recorded at commit from the producing
                  document's flag — never the source document's current state. A version committed
                  before the record existed carries null, and the chip says PROVENANCE NOT STATED. */}
              <Card title={`v${d.version.version} — rendered snapshot`}
                right={<ProvenanceBadge modelDrafted={versionDrafted(d.version)}
                  aiLabel="CONTAINS MODEL-POLISHED CLAUSES · ADVISORY" engineLabel="TEMPLATE-ASSEMBLED · NO MODEL CALLED" />}>
                {d.version.html
                  ? <DocumentFrame html={d.version.html} title={`Snapshot of ${chain.chainRef} v${d.version.version}`} maxHeight={520} />
                  : <span className="muted">No rendered snapshot on this version.</span>}
              </Card>
            </>
          );
        }}
      </AsyncState>
    </>
  );
}

function StagesTab({ dealRef, actor }: { dealRef: string; actor: string }) {
  const [jurisdiction, setJurisdiction] = useState("");
  const jurisdictions = useAsync(() => config.jurisdictions(), []);
  const bindings = useAsync<StageBindingView[]>(() => docStages.bindings(jurisdiction || undefined), [jurisdiction]);
  const stageList = useAsync<string[]>(() => docStages.stages(), []);
  const history = useAsync<DocStageEvent[]>(() => docStages.history(dealRef), [dealRef]);
  const [stage, setStage] = useState("");
  const { run, busy, refusal, refusalKind } = useAction();
  const transition = () => run((input) => docStages.transition(dealRef, { stage, note: String(input?.note ?? "").trim() || undefined }, actor), {
    confirm: {
      title: `Record stage ${stage}?`, confirmLabel: "Record and notify",
      body: "The stage advance is recorded whether or not the notification is delivered.",
      fields: [{ name: "note", label: "Note (optional)", kind: "textarea", hint: "Carried into the notification as {{note}}." }],
    },
    success: (ev) => `Stage ${ev.stage} recorded — notification ${ev.notificationStatus ?? "n/a"}${ev.templateKey ? ` via ${ev.templateKey}` : " (no template bound)"}`,
    reload: history.reload,
  });
  return (
    <>
      <Card title="Stage → e-mail template bindings"
        sub="A template declares the stages it serves in its EMAIL_TEMPLATE master payload, so binding is a maker-checker master edit."
        right={<DeterministicBadge label="MASTER-DRIVEN" />}>
        <div className="form-grid">
          <Field label="Jurisdiction (optional)" hint="A jurisdiction-specific binding wins over the shared default.">
            <Select value={jurisdiction} onChange={setJurisdiction} placeholder="Shared default" autoSingle={false}
              options={(jurisdictions.data ?? []).map((j: any) => ({ code: String(j.code), label: `${j.code} · ${j.name ?? ""}` }))} />
          </Field>
        </div>
        <AsyncState q={bindings} what="stage bindings" isEmpty={(d) => (d ?? []).length === 0} empty={{ title: "No lifecycle stages declared" }}>
          {(rows) => (
            <DataTable<StageBindingView> id="docversions-bindings" minimal={rows.length <= 12} rows={rows} rowKey={(b) => b.stage}
              columns={[
                { key: "stage", header: "Stage", render: (b) => <span className="ref">{b.stage}</span> },
                { key: "templateKey", header: "Template", render: (b) => b.templateKey ?? <span className="muted">— unbound —</span> },
                {
                  key: "bindingSource", header: "Binding",
                  // tone override: a binding source, not a workflow status
                  render: (b) => <StatusChip status={b.bindingSource} tone={b.bindingSource === "NONE" ? "neutral" : "ok"} label={b.bindingSource === "NONE" ? "UNBOUND" : undefined} />,
                },
                { key: "subject", header: "Subject", render: (b) => <span className="muted">{b.subject ?? "—"}</span> },
              ]} />
          )}
        </AsyncState>
      </Card>

      <Card title="Record a stage transition"
        sub="Renders and sends the stage's bound template with the same substitutions the pre-population uses.">
        <div className="form-grid">
          <Field label="Stage" required>
            <Select value={stage} onChange={setStage} placeholder="Select a stage…"
              options={(stageList.data ?? []).map((s) => ({ code: s, label: s }))} />
          </Field>
        </div>
        <Button busy={busy} disabled={!stage} onClick={transition}>Record transition and notify…</Button>
        {refusal && <RefusalNotice message={refusal} kind={refusalKind ?? undefined} />}
      </Card>

      <Card title="Stage history" sub="Append-only; newest first.">
        <AsyncState q={history} what="stage history" isEmpty={(d) => (d ?? []).length === 0}
          empty={{ title: "No stage transition recorded", sub: "Record one above." }}>
          {(rows) => (
            <DataTable<DocStageEvent> id="docversions-stage-history" minimal={rows.length <= 12} rows={rows} rowKey={(e) => String(e.id)}
              initialSort={{ key: "id", dir: "desc" }}
              columns={[
                { key: "createdAt", header: "When", nowrap: true, render: (e) => fmt.dateTime(e.createdAt) },
                { key: "stage", header: "Stage", render: (e) => <b>{e.stage}</b> },
                { key: "previousStage", header: "From", render: (e) => <span className="muted">{e.previousStage ?? "—"}</span> },
                { key: "templateKey", header: "Template", render: (e) => e.templateKey ?? <span className="muted">— unbound —</span> },
                {
                  key: "notificationStatus", header: "Notification", render: (e) => (
                    <div>
                      <span className="row gap-6">
                        <StatusChip status={e.notificationStatus ?? undefined} />
                        {e.notificationTransport && <span className="muted small">{e.notificationTransport}</span>}
                        {(e.notificationStatus === "FAILED" || e.notificationStatus === "NOT_ENQUEUED") && (
                          <NavLink to="notifications" opts={e.notificationId != null ? { focus: `message:${e.notificationId}` } : undefined}>Notifications →</NavLink>
                        )}
                      </span>
                      {e.failureReason && <div className="muted small">{e.failureReason}</div>}
                    </div>
                  ),
                },
                { key: "renderedSubject", header: "Subject", render: (e) => <span className="muted">{e.renderedSubject ?? "—"}</span> },
                { key: "actor", header: "Actor" },
              ]} />
          )}
        </AsyncState>
      </Card>
    </>
  );
}
