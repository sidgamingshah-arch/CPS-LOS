import { useMemo } from "react";
import { portfolio, fmt } from "../api";
import { useApp } from "../app-context";
import { Badge, Button, Card, type Col, DataTable, DeterministicBadge, GradeBadge, statusTone, useAsync } from "../ui";

/* Filtered exposure list — the drill-down target for every dashboard tile / composition
   row / concentration line. The active filter is carried in the nav `ref` as a compact
   "dim:value" token (e.g. "segment:MID_CORPORATE", "stage:STAGE_2", "name:Acme Ltd"); an
   empty ref or "all" shows the whole book. Rows drill on to Customer-360. Read-only over
   the deterministic portfolio-service exposures feed. */

const DIM_LABEL: Record<string, string> = {
  segment: "Segment", grade: "Final grade", jurisdiction: "Jurisdiction",
  stage: "ECL stage", status: "Status", sector: "Sector", name: "Counterparty",
};

function parseFilter(ref?: string): { dim: string; val: string } | null {
  if (!ref || ref === "all") return null;
  const i = ref.indexOf(":");
  if (i < 0) return null;
  return { dim: ref.slice(0, i), val: ref.slice(i + 1) };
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
    default: return true;
  }
}

export default function Exposures() {
  const { ref, nav } = useApp();
  const expo = useAsync(() => portfolio.exposures(), []);
  const f = parseFilter(ref);
  const all = expo.data ?? [];
  const rows = useMemo(() => (f ? all.filter((r) => matches(r, f)) : all), [expo.data, ref]);

  const cols: Col<any>[] = [
    { key: "counterpartyName", header: "Counterparty", value: (r) => r.counterpartyName ?? "" },
    { key: "applicationReference", header: "Deal", render: (r) => <span className="mono">{r.applicationReference}</span>, value: (r) => r.applicationReference ?? "" },
    { key: "segment", header: "Segment", value: (r) => r.segment ?? "" },
    { key: "sector", header: "Sector", value: (r) => r.sector ?? "" },
    { key: "jurisdiction", header: "Jurisdiction", value: (r) => r.jurisdiction ?? "" },
    { key: "finalGrade", header: "Grade", render: (r) => <GradeBadge grade={r.finalGrade} />, value: (r) => r.finalGrade ?? "" },
    { key: "ead", header: "EAD", align: "right", render: (r) => fmt.money(r.ead), value: (r) => r.ead ?? 0 },
    { key: "rwa", header: "RWA", align: "right", render: (r) => fmt.money(r.rwa), value: (r) => r.rwa ?? 0 },
    { key: "stage", header: "Stage", render: (r) => <Badge kind={r.stage === "STAGE_3" ? "bad" : r.stage === "STAGE_2" ? "warn" : "ok"}>{r.stage}</Badge>, value: (r) => r.stage ?? "" },
    { key: "status", header: "Status", render: (r) => <Badge kind={statusTone(r.status)}>{r.status}</Badge>, value: (r) => r.status ?? "" },
    { key: "daysPastDue", header: "DPD", align: "right", value: (r) => r.daysPastDue ?? 0 },
  ];

  return (
    <div className="grid">
      <Card
        title="Booked exposures"
        sub="Every booked exposure on the book — click a row to open Customer-360."
        right={<DeterministicBadge />}
      >
        {f && (
          <div className="btnrow" style={{ marginBottom: 10 }}>
            <Badge kind="info">{DIM_LABEL[f.dim] ?? f.dim}: {f.val}</Badge>
            <span className="muted">{rows.length} of {all.length} exposures</span>
            <Button kind="subtle" onClick={() => nav("exposures", "all")}>Clear filter</Button>
          </div>
        )}
        <DataTable
          id="exposures-list"
          columns={cols}
          rows={rows}
          rowKey={(r) => String(r.applicationReference)}
          initialPageSize={25}
          onRowClick={(r) => r.applicationReference && nav("customer360", r.applicationReference)}
          empty={<div className="muted">{expo.loading ? "Loading…" : f ? "No exposures match this filter." : "No exposures booked yet."}</div>}
        />
      </Card>
    </div>
  );
}
