/**
 * Projection versions — the append-only version chain behind a deal's projection
 * (GET / POST /risk/api/risk/{ref}/projection/versions).
 *
 * Capturing the current projection as the next version is the ONLY way to reopen a CONFIRMED
 * projection. The server requires a written reason (409 without) and a named human OTHER than the
 * one who confirmed it (403). The GateButton pre-checks the second rule; the dialog captures the
 * first. Nothing here moves the rating, capital or pricing of record.
 */
import { useEffect, useState } from "react";
import { fmt, projections } from "../api";
import { useApp } from "../app-context";
import { sameActor } from "../authz";
import {
  Button, Card, Col, DataTable, DeterministicBadge, EmptyState, ErrorState, Field, GateButton, HumanBadge,
  LoadingState, Notice, Panel, RefusalNotice, Select, StatusChip, useAction, useAsync,
} from "../ui";
import { RatingOfRecord, gridNum } from "./ProjectionDepth";

type Year = { year: number; values: Record<string, number> };
type Version = {
  versionNo: number; status: string; basis?: string | null; templateKey: string; templateVersion: number;
  horizonYears: number; drivers?: Record<string, number> | null; years?: Year[] | null;
  supersededByVersionNo?: number | null; supersedeReason?: string | null; supersededBy?: string | null; supersededAt?: string | null;
  confirmedBy?: string | null; confirmedAt?: string | null; createdBy?: string | null; createdAt?: string | null;
};
type Chain = { applicationReference: string; versionCount: number; currentVersionNo?: number | null; currentStatus?: string | null; versions: Version[] };

export function VersionsTab({ dealRef, view, onCaptured }: {
  dealRef: string;
  /** The live projection view (status / confirmedBy / grade) — used when no chain row exists yet. */
  view: any;
  onCaptured: () => void;
}) {
  const { actor } = useApp();
  const q = useAsync<Chain>(() => projections.versions(dealRef), [dealRef]);
  const { run, busy, refusal } = useAction();

  if (q.loading && !q.data) return <LoadingState label="Loading the version chain" />;
  if (q.error) return <ErrorState what="the projection version chain" error={q.error} status={q.errorStatus} onRetry={q.reload} />;
  const chain = q.data!;
  const versions = chain.versions ?? [];
  const current = versions.find((v) => v.versionNo === chain.currentVersionNo) ?? null;
  // A projection confirmed before the chain existed has no row; the server materialises it as v1
  // on capture and applies the same reason + second-human rule to it.
  const confirmed = current ? current.status === "CONFIRMED" : view?.status === "CONFIRMED";
  const confirmer: string | null | undefined = current ? current.confirmedBy : view?.confirmedBy;
  const sod = confirmed && sameActor(actor, confirmer)
    ? `You (${actor}) confirmed this projection — a different named human must supersede it (SoD · SUPERSEDER ≠ CONFIRMER)`
    : null;

  const capture = () => run(
    (input) => projections.captureVersion(dealRef, confirmed ? String(input?.reason ?? "").trim() : undefined, actor),
    {
      confirm: confirmed ? {
        title: "Supersede the confirmed projection?",
        body: <>Version {current?.versionNo ?? 1} was confirmed by <b>{confirmer ?? "an unrecorded human"}</b>. Capturing a new
          version reopens the working projection as DRAFT; the confirmed version stays in the chain, marked SUPERSEDED with your reason.</>,
        confirmLabel: "Supersede and capture",
        fields: [{ name: "reason", label: "Why is the confirmed projection being superseded?", kind: "textarea", required: true }],
      } : undefined,
      conflict: (m) => `A written reason is required to supersede a confirmed projection — ${m}`,
      success: (c: Chain) => `Captured version ${c.currentVersionNo}`,
      reload: q.reload,
      onDone: onCaptured,
    },
  );

  const cols: Col<Version>[] = [
    { key: "versionNo", header: "Version", align: "right", render: (v) => <span className="ref">v{v.versionNo}</span> },
    { key: "status", header: "Status", render: (v) => <StatusChip status={v.status} /> },
    { key: "basis", header: "Basis", render: (v) => <span className="small">{String(v.basis ?? "—").replace(/_/g, " ")}</span> },
    { key: "templateKey", header: "Template", nowrap: true, render: (v) => <span className="ref">{v.templateKey} v{v.templateVersion}</span> },
    { key: "createdBy", header: "Captured", render: (v) => <span className="small">{v.createdBy ?? "—"}{v.createdAt ? ` · ${fmt.dateTime(v.createdAt)}` : ""}</span> },
    { key: "confirmedBy", header: "Confirmed", render: (v) => v.confirmedBy
      ? <span className="small">{v.confirmedBy}{v.confirmedAt ? ` · ${fmt.dateTime(v.confirmedAt)}` : ""}</span> : <span className="muted small">—</span> },
    { key: "supersededByVersionNo", header: "Superseded", render: (v) => v.supersededByVersionNo != null || v.supersededBy
      ? <span className="small">{v.supersededByVersionNo != null && <>by <span className="ref">v{v.supersededByVersionNo}</span></>}
          {v.supersededBy && <> · {v.supersededBy}</>}{v.supersedeReason && <span className="muted"> — “{v.supersedeReason}”</span>}</span>
      : <span className="muted small">—</span> },
  ];

  return (
    <div className="stack">
      <Card title="Version chain" sub="Append-only, oldest first. A confirmed version is never edited — it is superseded by a later one, with a written reason."
        right={<span className="gov-chips">
          {confirmed && <HumanBadge label="SUPERSEDE · SoD (NOT THE CONFIRMER)" />}
          {chain.currentStatus && <StatusChip status={chain.currentStatus} />}
        </span>}>
        <div className="btnrow">
          <GateButton allowed={!sod} reason={sod} busy={busy} onClick={capture}>Capture as next version</GateButton>
          <span className="small muted">
            {confirmed
              ? "The current projection is CONFIRMED — superseding it needs a written reason and a human other than its confirmer."
              : "Snapshots the current working projection as the next version."}
          </span>
        </div>
        {refusal && <div className="mt-8"><RefusalNotice message={refusal} /></div>}
        <div className="mt-12">
          <DataTable minimal id="projection-versions" columns={cols} rows={versions} rowKey={(v) => String(v.versionNo)}
            rowClassName={(v) => (v.versionNo === chain.currentVersionNo ? "is-selected" : undefined)}
            empty={<EmptyState glyph="◴" title="No versions captured yet"
              sub={view?.status === "CONFIRMED"
                ? "The projection was confirmed before the chain existed; capturing records that confirmation as version 1 first."
                : "Capture the working projection to start the chain."} />} />
        </div>
      </Card>
      {versions.length >= 2 && <CompareVersions versions={versions} />}
      <RatingOfRecord advisoryLabel="Projection version chain" grade={view?.authoritativeGrade} gradeUnchanged={view?.gradeUnchanged}
        advisory={<span className="row gap-6">{chain.currentVersionNo != null ? <span className="ref">current v{chain.currentVersionNo}</span> : <span className="muted small">no version yet</span>}
          {chain.currentStatus && <StatusChip status={chain.currentStatus} />}</span>} />
    </div>
  );
}

/** Two versions' drivers and one line's year path, side by side. Values are quoted, never differenced. */
function CompareVersions({ versions }: { versions: Version[] }) {
  const opts = versions.map((v) => ({ code: String(v.versionNo), label: `v${v.versionNo} · ${String(v.status).replace(/_/g, " ")}` }));
  const [a, setA] = useState(String(versions[versions.length - 2].versionNo));
  const [b, setB] = useState(String(versions[versions.length - 1].versionNo));
  const va = versions.find((v) => String(v.versionNo) === a);
  const vb = versions.find((v) => String(v.versionNo) === b);
  const lines = Array.from(new Set([...(va?.years?.[0] ? Object.keys(va.years[0].values) : []), ...(vb?.years?.[0] ? Object.keys(vb.years[0].values) : [])]));
  const [line, setLine] = useState("DSCR");
  useEffect(() => { if (lines.length && !lines.includes(line)) setLine(lines[0]); }, [lines.join("|")]); // eslint-disable-line react-hooks/exhaustive-deps
  const driverKeys = Array.from(new Set([...Object.keys(va?.drivers ?? {}), ...Object.keys(vb?.drivers ?? {})]));
  const driverRows = driverKeys.map((k) => ({ k, a: va?.drivers?.[k], b: vb?.drivers?.[k] }));
  const years = Array.from(new Set([...(va?.years ?? []).map((y) => y.year), ...(vb?.years ?? []).map((y) => y.year)])).sort((x, y) => x - y);
  const yearRows = years.map((y) => ({
    y, a: va?.years?.find((r) => r.year === y)?.values?.[line], b: vb?.years?.find((r) => r.year === y)?.values?.[line],
  }));
  const same = (x?: number, y?: number) => x === y;
  return (
    <Card title="Compare versions" right={<DeterministicBadge label="QUOTED · NOT RECOMPUTED" />}>
      <div className="form-grid">
        <Field label="Version A"><Select value={a} onChange={setA} options={opts} autoSingle={false} /></Field>
        <Field label="Version B"><Select value={b} onChange={setB} options={opts} autoSingle={false} /></Field>
        <Field label="Line"><Select value={line} onChange={setLine} options={lines} autoSingle={false} /></Field>
      </div>
      {a === b && <Notice kind="info">Pick two different versions to compare.</Notice>}
      <div className="grid cols-2 mt-8">
        <Panel title="Drivers">
          <DataTable minimal id="projection-compare-drivers" rowKey={(r) => r.k} rows={driverRows} columns={[
            { key: "k", header: "Driver", render: (r) => <span className="ref">{r.k}</span> },
            { key: "a", header: `v${a}`, align: "right", render: (r) => gridNum(r.a, 4) },
            { key: "b", header: `v${b}`, align: "right", render: (r) => gridNum(r.b, 4) },
            { key: "d", header: "", sortable: false, render: (r) => (same(r.a, r.b) ? "" : <StatusChip status="CHANGED" />) },
          ]} />
        </Panel>
        <Panel title={`${line} by year`}>
          <DataTable minimal id="projection-compare-years" rowKey={(r) => String(r.y)} rows={yearRows} columns={[
            { key: "y", header: "Year", render: (r) => `Y${r.y}` },
            { key: "a", header: `v${a}`, align: "right", render: (r) => gridNum(r.a) },
            { key: "b", header: `v${b}`, align: "right", render: (r) => gridNum(r.b) },
            { key: "d", header: "", sortable: false, render: (r) => (same(r.a, r.b) ? "" : <StatusChip status="CHANGED" />) },
          ]} />
        </Panel>
      </div>
      {versions.length > 2 && (
        <div className="btnrow mt-8">
          <Button kind="ghost" size="sm" onClick={() => { setA(String(versions[versions.length - 2].versionNo)); setB(String(versions[versions.length - 1].versionNo)); }}>
            Compare the last two
          </Button>
        </div>
      )}
    </Card>
  );
}
