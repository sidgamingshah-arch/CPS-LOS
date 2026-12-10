/**
 * Memo templates — the credit-memo formats AI CAM drafts with (Theme A1): templates (which sections, in what order,
 * for which request types), section prompts and the reference code lists (the request types among them), each with
 * its versions and states, the diff between two versions and the impact of a change.
 *
 * Every act goes through decision-service, server to server with the named actor (never the browser to AI CAM).
 * A write needs a person holding memo-template-govern (a credit-policy or credit-administration role); a version is
 * drafted, submitted, and published only when a SECOND person approves it — the maker and the submitter never
 * approve, and the proposer of a retirement never approves it. A rollback is a new draft, not a publish. No format
 * change moves a figure of record: figures are CPS's, quoted verbatim into the memo.
 */
import { useEffect, useMemo, useState } from "react";
import { memoStudio, type MemoMasterType } from "../api";
import { useApp } from "../app-context";
import { sameActor } from "../authz";
import { JsonDiff, PayloadEditor } from "../config-forms";
import {
  Button, Card, DataTable, EmptyState, ErrorState, Field, GateButton, HumanBadge, KeyValue, LoadingState, Notice,
  PageHeader, Panel, RefusalNotice, Select, StatusChip, Tabs, ValueView, useAction, useAsync,
} from "../ui";

const RULE = "APPROVER ≠ MAKER";
const TYPE_LABEL: Record<MemoMasterType, string> = { templates: "Templates", prompts: "Section prompts", codelists: "Code lists" };

function VersionStatus({ v }: { v: any }) {
  return <StatusChip status={String(v?.status ?? "").toUpperCase()} />;
}

/** One master item: its versions, the governed acts on them, the diff and the impact of a version. */
function ItemPanel({ type, itemKey, governs, onChanged }: { type: MemoMasterType; itemKey: string; governs: boolean; onChanged: () => void }) {
  const { actor } = useApp();
  const item = useAsync<any>(() => memoStudio.item(type, itemKey, actor), [type, itemKey, actor]);
  const { run, busy, refusal, refusalKind } = useAction();
  const versions: any[] = useMemo(() => [...(item.data?.versions || [])].sort((a, b) => b.version_no - a.version_no), [item.data]);
  const published = item.data?.published_version ?? null;
  const [from, setFrom] = useState<string>("");
  const [to, setTo] = useState<string>("");
  const [diff, setDiff] = useState<{ before: any; after: any } | null>(null);
  const [impactFor, setImpactFor] = useState<number | null>(null);
  const impact = useAsync<any>(() => (impactFor == null ? Promise.resolve(null) : memoStudio.impact(type, itemKey, impactFor, actor)),
    [type, itemKey, impactFor, actor]);
  const [drafting, setDrafting] = useState(false);
  const [draftPayload, setDraftPayload] = useState<any>(null);
  const [draftErrors, setDraftErrors] = useState<Record<string, string>>({});
  const [changeNote, setChangeNote] = useState("");
  const base = useAsync<any>(() => (published == null ? Promise.resolve(null) : memoStudio.version(type, itemKey, published, actor)),
    [type, itemKey, published, actor]);

  useEffect(() => { setDiff(null); setImpactFor(null); setDrafting(false); setFrom(""); setTo(""); }, [type, itemKey]);

  const reload = () => { item.reload(); onChanged(); };
  const notGoverning = "Memo formats are changed by a person holding memo-template-govern (credit policy or credit administration)";
  const pendingRetire = versions.find((v) => v.status === "published" && v.retire_requested_by);

  async function showDiff() {
    const a = Number(from), b = Number(to);
    const [va, vb] = await Promise.all([memoStudio.version(type, itemKey, a, actor), memoStudio.version(type, itemKey, b, actor)]);
    setDiff({ before: va.payload, after: vb.payload });
  }

  if (item.loading && !item.data) return <LoadingState label={`Loading ${itemKey}`} rows={3} />;
  if (item.error) return <ErrorState what={`${TYPE_LABEL[type]} · ${itemKey}`} error={item.error} status={item.errorStatus} onRetry={item.reload} />;

  return (
    <Panel title={<span className="row"><span className="ref">{itemKey}</span>
      {published != null ? <StatusChip status="PUBLISHED" label={`PUBLISHED · v${published}`} /> : <StatusChip status="DRAFT" label="NOT PUBLISHED" />}
      {pendingRetire && <StatusChip status="PENDING" label="RETIREMENT PROPOSED" />}</span>}
      right={<HumanBadge label={`SoD · ${RULE}`} />}>
      <div className="stack">
        <DataTable id="memo-format-versions" minimal={versions.length <= 12} rows={versions} rowKey={(v: any) => String(v.version_no)}
          columns={[
            { key: "version_no", header: "Version", align: "right", render: (v: any) => `v${v.version_no}` },
            { key: "status", header: "State", render: (v: any) => <VersionStatus v={v} /> },
            { key: "created_by", header: "Maker", render: (v: any) => v.shipped_baseline ? <span className="muted">shipped with the product</span> : v.created_by },
            { key: "submitted_by", header: "Submitted by", render: (v: any) => v.submitted_by || "—" },
            { key: "approved_by", header: "Decided by", render: (v: any) => v.approved_by || (v.shipped_baseline ? <span className="muted">no approver (shipped)</span> : "—") },
            { key: "change_note", header: "Change note", render: (v: any) => v.rejected_reason ? `${v.change_note || ""} — rejected: ${v.rejected_reason}` : (v.change_note || "—") },
            { key: "acts", header: "", sortable: false, render: (v: any) => {
              const maker = sameActor(actor, v.created_by) || sameActor(actor, v.submitted_by);
              const sod = `You (${actor}) made or submitted v${v.version_no}; a different person approves it (SoD · ${RULE})`;
              return (
                <span className="row">
                  {v.status === "draft" && (
                    <GateButton size="sm" allowed={governs} reason={notGoverning} busy={busy}
                      onClick={() => run(() => memoStudio.submit(type, itemKey, v.version_no, actor), { success: `v${v.version_no} submitted for review`, reload })}>Submit for review</GateButton>
                  )}
                  {v.status === "in_review" && (
                    <>
                      <GateButton size="sm" allowed={governs && !maker} reason={!governs ? notGoverning : sod} busy={busy}
                        consequence={`publishing v${v.version_no} of ${itemKey}: every memo drafted from now on uses it`}
                        onClick={() => run(() => memoStudio.approve(type, itemKey, v.version_no, actor), {
                          confirm: { title: `Approve and publish ${itemKey} v${v.version_no}`, confirmLabel: "Approve and publish",
                            body: "Check the diff and the impact first. Publishing changes how memos are drafted; it moves no figure of record." },
                          success: `v${v.version_no} published`, reload,
                        })}>Approve</GateButton>
                      <GateButton size="sm" kind="danger" allowed={governs && !maker} reason={!governs ? notGoverning : sod} busy={busy}
                        onClick={() => run((i) => memoStudio.reject(type, itemKey, v.version_no, String(i?.reason ?? "").trim(), actor), {
                          confirm: { title: `Reject ${itemKey} v${v.version_no}`, confirmLabel: "Reject", tone: "danger",
                            fields: [{ name: "reason", label: "Reason", kind: "textarea", required: true }] },
                          success: `v${v.version_no} rejected`, reload,
                        })}>Reject</GateButton>
                    </>
                  )}
                  {(v.status === "draft" || v.status === "in_review") && (
                    <Button size="sm" kind="ghost" onClick={() => setImpactFor(v.version_no)}>Impact</Button>
                  )}
                  {v.version_no !== published && (v.status === "retired" || v.status === "published" || v.status === "rejected") && (
                    <GateButton size="sm" kind="ghost" allowed={governs} reason={notGoverning} busy={busy}
                      onClick={() => run(() => memoStudio.rollback(type, itemKey, v.version_no, actor), {
                        confirm: { title: `Roll back to v${v.version_no}`, confirmLabel: "Draft it",
                          body: "A rollback drafts a new version carrying this payload. It publishes only when a second person approves it." },
                        success: "Rollback drafted — submit it for review", reload,
                      })}>Roll back to this</GateButton>
                  )}
                </span>
              );
            } },
          ]} />

        <div className="row">
          <GateButton size="sm" allowed={governs && published != null} reason={!governs ? notGoverning : "Nothing is published to start from"}
            onClick={() => { setDraftPayload(base.data?.payload ?? null); setDraftErrors({}); setChangeNote(""); setDrafting(true); }}>Draft a new version</GateButton>
          {published != null && !pendingRetire && (
            <GateButton size="sm" kind="danger" allowed={governs} reason={notGoverning} busy={busy}
              onClick={() => run((i) => memoStudio.retire(type, itemKey, String(i?.reason ?? "").trim(), actor), {
                confirm: { title: `Propose retiring ${itemKey}`, confirmLabel: "Propose retirement", tone: "danger",
                  body: "Nothing is retired until a second person approves. A format still in use is refused.",
                  fields: [{ name: "reason", label: "Reason", kind: "textarea", required: true }] },
                success: "Retirement proposed", reload,
              })}>Retire…</GateButton>
          )}
          {pendingRetire && (
            <>
              <GateButton size="sm" kind="danger" allowed={governs && !sameActor(actor, pendingRetire.retire_requested_by)} busy={busy}
                reason={!governs ? notGoverning : `You (${actor}) proposed this retirement; a different person approves it (SoD · ${RULE})`}
                onClick={() => run(() => memoStudio.approveRetire(type, itemKey, actor), {
                  confirm: { title: `Retire ${itemKey}`, confirmLabel: "Approve retirement", tone: "danger",
                    body: `Proposed by ${pendingRetire.retire_requested_by}: ${pendingRetire.retire_reason || ""}` },
                  success: "Retired", reload,
                })}>Approve retirement</GateButton>
              <GateButton size="sm" kind="ghost" allowed={governs} reason={notGoverning} busy={busy}
                onClick={() => run(() => memoStudio.cancelRetire(type, itemKey, actor), { success: "Retirement withdrawn", reload })}>Withdraw proposal</GateButton>
            </>
          )}
        </div>
        {refusal && <RefusalNotice message={refusal} rule={refusalKind === "sod" ? RULE : undefined} kind={refusalKind ?? undefined} />}

        {drafting && (
          <Notice kind="gate" lane="human" laneLabel="DRAFT · NOT PUBLISHED">
            <div className="stack">
              <span className="muted small">A new version starts from the published one. It is a draft until submitted, and published only when a second person approves it.</span>
              {base.loading ? <LoadingState label="Loading the published version" rows={2} />
                : <PayloadEditor initial={base.data?.payload ?? {}} resetKey={`${itemKey}:${published}`}
                    onChange={(p, errs) => { setDraftPayload(p); setDraftErrors(errs); }} />}
              <Field label="Change note" required hint="What the change is, and why — the approver reads it.">
                <input value={changeNote} onChange={(e) => setChangeNote(e.target.value)} aria-label="Change note" />
              </Field>
              <div className="row">
                <GateButton allowed={governs && !!changeNote.trim() && Object.keys(draftErrors).length === 0 && draftPayload != null}
                  reason={!governs ? notGoverning : !changeNote.trim() ? "Write a change note" : "Fix the payload first"} busy={busy}
                  onClick={() => run(() => memoStudio.draft(type, itemKey, draftPayload, changeNote.trim(), actor), {
                    success: "Draft saved — submit it for review", reload, onDone: () => setDrafting(false),
                  })}>Save draft</GateButton>
                <Button kind="ghost" onClick={() => setDrafting(false)}>Cancel</Button>
              </div>
            </div>
          </Notice>
        )}

        <div className="row">
          <Field label="Compare">
            <Select value={from} onChange={setFrom} placeholder="from version" ariaLabel="Diff from"
              options={versions.map((v) => ({ code: String(v.version_no), label: `v${v.version_no} · ${v.status}` }))} />
          </Field>
          <Field label="with">
            <Select value={to} onChange={setTo} placeholder="to version" ariaLabel="Diff to"
              options={versions.map((v) => ({ code: String(v.version_no), label: `v${v.version_no} · ${v.status}` }))} />
          </Field>
          <Button size="sm" disabled={!from || !to || from === to} onClick={() => void showDiff()}>Show the diff</Button>
        </div>
        {diff && <JsonDiff before={diff.before} after={diff.after} />}

        {impactFor != null && (
          impact.loading ? <LoadingState label="Assessing the impact" rows={2} />
            : impact.error ? <ErrorState what="the impact report" error={impact.error} status={impact.errorStatus} onRetry={impact.reload} />
            : impact.data && (
              <div className="stack">
                <span className="muted small">What publishing v{impactFor} would affect</span>
                <KeyValue items={[
                  ["Blocking", (impact.data.blocking || []).length === 0 ? "nothing blocks it"
                    : <ul className="mb-0">{impact.data.blocking.map((b: any, i: number) => <li key={i}>{b.message}</li>)}</ul>],
                  ["Affected", (impact.data.affected || []).length === 0 ? "no other format is affected"
                    : <ul className="mb-0">{impact.data.affected.map((b: any, i: number) => <li key={i}>{b.message}</li>)}</ul>],
                  ["Not assessed", <ValueView value={impact.data.not_assessed ?? []} />],
                ]} />
              </div>
            )
        )}
      </div>
    </Panel>
  );
}

export default function MemoTemplates() {
  const { actor } = useApp();
  const catalog = useAsync<any>(() => memoStudio.catalog(actor), [actor]);
  const [type, setType] = useState<MemoMasterType>("templates");
  const [selected, setSelected] = useState<string | null>(null);
  const governs = !!catalog.data?.governs;
  const rows: any[] = catalog.data?.[type] || [];
  const requestTypes: any[] = catalog.data?.requestTypes || [];

  useEffect(() => { setSelected(null); }, [type]);

  return (
    <div className="grid">
      <PageHeader context="config" lanes={["human", "det"]} />
      {catalog.loading && !catalog.data ? <LoadingState label="Loading memo formats" />
        : catalog.error ? <ErrorState what="memo formats (AI CAM)" error={catalog.error} status={catalog.errorStatus} onRetry={catalog.reload} />
        : (
          <>
            {!governs && (
              <Notice kind="info">
                You can read the memo formats. Changing one needs a role holding memo-template-govern
                ({(catalog.data?.governRoles || []).join(", ")}), and a second such person approves it.
              </Notice>
            )}
            {catalog.data?.statement && <span className="muted small">{catalog.data.statement}</span>}
            <Card title="Request types and the format each is drafted with"
              sub="A format that names a request type drafts it; any other request type is drafted with the general format, its type sent as conditional guidance.">
              {requestTypes.length === 0 ? <EmptyState glyph="≡" title="No request types are published" sub="Publish the review_type code list below." />
                : <DataTable id="memo-request-types" minimal={requestTypes.length <= 12} rows={requestTypes} rowKey={(r: any) => r.code}
                    columns={[
                      { key: "label", header: "Request type" },
                      { key: "code", header: "Code", render: (r: any) => <span className="mono">{r.code}</span> },
                      { key: "templateKey", header: "Format", render: (r: any) => r.templateKey
                        ? <span>{r.templateName || r.templateKey} <span className="muted">v{r.templateVersion}</span></span>
                        : <span className="muted">{r.reason || "no format selectable"}</span> },
                      { key: "basis", header: "Why", render: (r: any) => <StatusChip status={r.basis === "REQUEST_TYPE" ? "MATCHED" : "INFO"}
                        label={r.basis === "REQUEST_TYPE" ? "NAMES THIS TYPE" : String(r.basis || "").startsWith("GENERAL") ? "GENERAL FORMAT" : String(r.basis || "—")} /> },
                    ]} />}
            </Card>
            <Card title="Memo formats" sub="AI CAM's versioned masters: draft → in review → published, approved by a second person.">
              <div className="stack">
                <Tabs active={type} onChange={(k) => setType(k as MemoMasterType)}
                  tabs={(Object.keys(TYPE_LABEL) as MemoMasterType[]).map((k) => ({ key: k, label: TYPE_LABEL[k] }))} />
                <DataTable id={`memo-formats-${type}`} rows={rows} rowKey={(r: any) => r.key}
                  onRowClick={(r: any) => setSelected(r.key)}
                  rowClassName={(r: any) => (r.key === selected ? "is-selected" : undefined)}
                  columns={[
                    { key: "key", header: "Key", render: (r: any) => <span className="ref">{r.key}</span> },
                    { key: "published_version", header: "Published", align: "right", render: (r: any) => r.published_version != null ? `v${r.published_version}` : "—" },
                    { key: "latest", header: "Latest", render: (r: any) => r.latest_version != null
                      ? <span className="row">v{r.latest_version}<StatusChip status={String(r.latest_status || "").toUpperCase()} /></span> : "—" },
                    { key: "on_shipped_baseline", header: "Origin", render: (r: any) => r.on_shipped_baseline ? <span className="muted">shipped default</span> : "the bank's own" },
                  ]} />
              </div>
            </Card>
            {selected && <ItemPanel type={type} itemKey={selected} governs={governs} onChanged={catalog.reload} />}
          </>
        )}
    </div>
  );
}
