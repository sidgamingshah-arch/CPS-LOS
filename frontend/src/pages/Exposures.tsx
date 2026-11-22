import { useMemo } from "react";
import { portfolio, fmt } from "../api";
import { useApp } from "../app-context";
import {
  AsyncState, Badge, Button, Card, type Col, DataTable, DeterministicBadge, GradeBadge, NavLink, Notice,
  PageHeader, StatusChip, SubjectLink, useAsync, useFilter,
} from "../ui";

/* Filtered exposure list — the drill-down target for every dashboard tile / composition row /
   concentration line. The filter arrives on its OWN channel (contract §2.5: nav(view, undefined,
   {filter}) → ctx.filter → useFilter()), never in the deal ref, so a drill never moves the active
   deal. Formats: "all" or "<dim>:<value>". Read-only over the deterministic exposures feed. */

const DIM_LABEL: Record<string, string> = {
  segment: "Segment", grade: "Grade of record", jurisdiction: "Jurisdiction",
  stage: "ECL stage", status: "Status", sector: "Sector", name: "Counterparty", counterparty: "Counterparty",
};

function parseFilter(filter?: string): { dim: string; val: string } | null {
  if (!filter || filter === "all") return null;
  const i = filter.indexOf(":");
  if (i < 0) return null;
  return { dim: filter.slice(0, i), val: filter.slice(i + 1) };
}

function matches(row: any, f: { dim: string; val: string }): boolean {
  switch (f.dim) {
    case "segment": return row.segment === f.val;
    case "sector": return row.sector === f.val;
    case "grade": return row.finalGrade === f.val;
    case "jurisdiction": return row.jurisdiction === f.val;
    case "stage": return row.stage === f.val;
    case "status": return row.status === f.val;
    case "name": return row.counterpartyName === f.val;
    case "counterparty": return row.counterpartyRef === f.val;
    default: return true;
  }
}

export default function Exposures() {
  const { nav } = useApp();
  const [filter, setFilter] = useFilter();
  const expo = useAsync(() => portfolio.exposures(), []);
  const f = parseFilter(filter);
  const knownDim = !f || f.dim in DIM_LABEL;
  const all: any[] = expo.data ?? [];
  const rows = useMemo(() => (f && knownDim ? all.filter((r) => matches(r, f)) : all),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [expo.data, filter]);

  const cols: Col<any>[] = [
    { key: "counterpartyName", header: "Counterparty", value: (r) => r.counterpartyName ?? "" },
    {
      key: "applicationReference", header: "Deal", nowrap: true,
      render: (r) => r.applicationReference ? <SubjectLink type="Application" id={r.applicationReference} /> : "—",
      value: (r) => r.applicationReference ?? "",
    },
    { key: "segment", header: "Segment", value: (r) => r.segment ?? "" },
    { key: "sector", header: "Sector", value: (r) => r.sector ?? "" },
    { key: "jurisdiction", header: "Jurisdiction", value: (r) => r.jurisdiction ?? "" },
    { key: "finalGrade", header: "Grade of record", render: (r) => <GradeBadge grade={r.finalGrade} />, value: (r) => r.finalGrade ?? "" },
    // Each row in its OWN currency; a row that states none prints no symbol (fmt.money's default is INR,
    // so an undefined currency must never reach it — contract §8.4).
    { key: "ead", header: "EAD · own currency", align: "right", nowrap: true, render: (r) => fmt.money(r.ead, r.currency || ""), value: (r) => r.ead ?? 0 },
    { key: "rwa", header: "RWA · own currency", align: "right", nowrap: true, render: (r) => fmt.money(r.rwa, r.currency || ""), value: (r) => r.rwa ?? 0 },
    {
      key: "currency", header: "Ccy", value: (r) => r.currency ?? "",
      render: (r) => (r.currency ? <span className="ref">{r.currency}</span> : <span className="muted" title="The exposure states no currency; none is assumed">not stated</span>),
    },
    { key: "stage", header: "Stage", render: (r) => <StatusChip status={r.stage} />, value: (r) => r.stage ?? "" },
    { key: "status", header: "Status", render: (r) => <StatusChip status={r.status} />, value: (r) => r.status ?? "" },
    { key: "daysPastDue", header: "DPD", align: "right", value: (r) => r.daysPastDue ?? 0 },
    {
      key: "c360", header: "", sortable: false, filterable: false, csv: false,
      render: (r) => r.applicationReference
        ? <NavLink to="customer360" deal={r.applicationReference}>Customer-360</NavLink>
        : null,
    },
  ];

  return (
    <div className="stack">
      <PageHeader lanes={["det"]} />
      <Card title="Booked exposures" sub="Click a row to open Customer-360 for that deal."
        right={<DeterministicBadge label="OF RECORD" />}>
        {f && (
          <div className="row mb-8">
            <Badge kind="info">{DIM_LABEL[f.dim] ?? f.dim}: {f.val}</Badge>
            {expo.data && <span className="muted">{rows.length} of {all.length} exposures</span>}
            <Button kind="subtle" size="sm" onClick={() => setFilter(undefined)}>Clear filter</Button>
          </div>
        )}
        {!knownDim && (
          <Notice kind="warn">Filter “{filter}” is not a known dimension — the whole book is shown.</Notice>
        )}
        <AsyncState q={expo} what="exposures">
          {() => (
            <DataTable
              id="exposures-list"
              columns={cols}
              rows={rows}
              rowKey={(r) => String(r.id ?? r.applicationReference)}
              initialPageSize={25}
              onRowClick={(r) => r.applicationReference && nav("customer360", r.applicationReference)}
              empty={f
                ? <div className="muted">No exposures match this filter.</div>
                : <div className="muted">No exposures booked yet — a sanctioned deal is booked from its <NavLink to="workspace">Deal Workspace</NavLink>.</div>}
            />
          )}
        </AsyncState>
      </Card>
    </div>
  );
}
