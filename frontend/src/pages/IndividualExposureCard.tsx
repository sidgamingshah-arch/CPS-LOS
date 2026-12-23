/**
 * A person's connected exposure (Theme P week 4) — GET /counterparty/api/individuals/{ref}/exposure.
 *
 * Each group is counterparty-service's own answer, quoted verbatim from portfolio's exposures of record: GUARANTOR (the
 * applications or relationships the person guarantees) and CONNECTED (the books of the counterparties the person owns or
 * is a key person of). The figure is the EAD of those exposures — not the guarantee's own amount — and the groups are
 * never added together here. A group in more than one currency states no single total (Not stated), never a sum.
 * Read only by credit, risk and compliance roles; anyone else sees nothing (403 hides the card).
 */
import { individuals, fmt } from "../api";
import { useApp } from "../app-context";
import { Card, DataTable, DegradedNotice, DeterministicBadge, KeyValue, Notice, useAsync, type Col } from "../ui";

const GROUP_WORDS: Record<string, string> = {
  GUARANTOR: "As guarantor",
  CONNECTED: "As owner or key person",
};

function amount(v: number | null | undefined, ccy: string | null | undefined) {
  if (v === null || v === undefined || !ccy) return <span className="muted">Not stated</span>;
  return <span className="num">{fmt.money(v, ccy)}</span>;
}

export default function IndividualExposureCard({ person }: { person: any }) {
  const { actor } = useApp();
  const ref = person.individualRef ?? person.reference;
  const read = useAsync<any>(() => individuals.exposure(ref, actor), [ref, actor]);
  if (read.errorStatus === 403) return null;
  const groups: any[] = read.data?.groups ?? [];
  const cols: Col<any>[] = [
    { key: "applicationReference", header: "Application", render: (e) => <span className="ref">{e.applicationReference}</span> },
    { key: "counterpartyRef", header: "Counterparty", render: (e) => <span className="ref">{e.counterpartyRef ?? "—"}</span> },
    { key: "ead", header: "EAD", align: "right", nowrap: true, render: (e) => amount(e.ead, e.currency), value: (e) => e.ead ?? 0 },
  ];
  return (
    <Card title={`Connected exposure · ${ref}`} sub="The EAD of active exposures of record, per group, never added across groups.">
      <DeterministicBadge />
      {read.error && <DegradedNotice source="Connected exposure" error={read.error}>the person's connected exposure is not shown</DegradedNotice>}
      {read.data && <p className="muted small">{read.data.label}</p>}
      {read.data && groups.length === 0 && <Notice kind="info" title="No connected exposure">
        The person holds no active guarantor, owner or key-person role, so no exposure is connected to them.</Notice>}
      {groups.map((g) => (
        <div key={g.key} className="stack">
          <h4>{GROUP_WORDS[g.key] ?? g.key}</h4>
          <KeyValue items={[
            ["Active exposures", String(g.exposureCount ?? 0)],
            ["EAD", amount(g.totalEad, g.totalsCurrency)],
            ["Basis", String(g.basis ?? "—").replace(/_/g, " ").toLowerCase()],
          ]} />
          {(g.warnings ?? []).map((w: string) => <Notice key={w} kind="warn">{w}</Notice>)}
          <DataTable id={`person-exposure-${ref}-${g.key}`} rows={g.exposures ?? []} rowKey={(e: any) => String(e.applicationReference)} columns={cols} minimal />
        </div>
      ))}
      {groups.length > 1 && <p className="muted small">The groups are shown apart and never added: the same exposure can sit in more than one.</p>}
    </Card>
  );
}
