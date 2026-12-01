import { useState } from "react";
import { tatMis, fmt } from "../api";
import {
  AsyncState, Button, Card, type Col, DataTable, DatePicker, DeterministicBadge, Field, Fold, NavLink, Notice, PageHeader,
  Select, Stat, StatGrid, StatusChip, useAsync,
} from "../ui";

/**
 * TAT / operations reporting over the case-management (WorkItem) and query (RFI) operational data.
 *
 * Every figure here is a DETERMINISTIC aggregation computed server-side from the WorkItem rows
 * and their append-only WorkItemEvent timeline — cycle time, SLA breach, rework and throughput.
 * There is no AI in this surface and it never mutates an authoritative domain figure; it is a
 * pure read/report view (workflow-service /api/tasks/mis + the per-service query SLA rollup).
 * The browser formats the figures; it never re-derives one.
 */

/** Every service exposes its own query (RFI) rollup through helix-common; labels are humanised. */
const QUERY_SERVICES: { code: string; label: string }[] = [
  { code: "workflow", label: "Workflow · casework" },
  { code: "decision", label: "Decision · approvals & post-sanction" },
  { code: "counterparty", label: "Counterparty · onboarding & KYC" },
  { code: "origination", label: "Origination · deals & documents" },
  { code: "risk", label: "Risk · rating & pricing" },
  { code: "portfolio", label: "Portfolio · monitoring" },
  { code: "limits", label: "Limits" },
];

/** hours (double) → 3-dp string, blank when null. */
const hrs = (v: number | null | undefined) => (v == null ? "—" : fmt.num(v, 3));
/** integer-ish → string, blank when null. */
const n = (v: number | null | undefined) => (v == null ? "—" : String(v));
/** 0..1 rate → percentage, blank when null. */
const rate = (v: number | null | undefined) => (v == null ? "—" : fmt.pct(v, 1));

function breachCell(v: number | null | undefined) {
  if (v == null) return <span className="muted">—</span>;
  return <StatusChip status={v > 0 ? "BREACHED" : "OK"} label={rate(v)} />;
}

type Applied = { queueKey?: string; taskType?: string; from?: string; to?: string };

export default function TatReports() {
  // Draft filter inputs vs. the applied filter that actually drives the fetch (Apply gates it).
  const [queueKey, setQueueKey] = useState("");
  const [taskType, setTaskType] = useState("");
  const [from, setFrom] = useState("");
  const [to, setTo] = useState("");
  const [applied, setApplied] = useState<Applied>({});
  const [svc, setSvc] = useState("workflow");

  const report = useAsync(() => tatMis.mis(applied), [JSON.stringify(applied)]);
  // The unfiltered book feeds the queue / task-type pickers, so a filter never hides its own options.
  const book = useAsync(() => tatMis.mis({}), []);
  const querySla = useAsync(() => tatMis.querySla(svc), [svc]);

  const queueOptions = ((book.data as any)?.byQueue ?? []).map((r: any) => String(r.queueKey)).filter(Boolean).sort();
  const typeOptions = ((book.data as any)?.byTaskType ?? []).map((r: any) => String(r.taskType)).filter(Boolean).sort();
  const dateError = from && to && from > to ? "Created to must not be before Created from" : null;

  function apply() {
    if (dateError) return;
    setApplied({
      queueKey: queueKey || undefined,
      taskType: taskType || undefined,
      // Turn a bare date into a day-bounded ISO instant window.
      from: from ? new Date(from + "T00:00:00").toISOString() : undefined,
      to: to ? new Date(to + "T23:59:59").toISOString() : undefined,
    });
  }
  function clear() {
    setQueueKey(""); setTaskType(""); setFrom(""); setTo("");
    setApplied({});
  }
  const filtered = !!(applied.queueKey || applied.taskType || applied.from || applied.to);

  const groupCols: Col<any>[] = [
    { key: "count", header: "Tasks", align: "right", value: (r) => r.count },
    { key: "completedCount", header: "Completed", align: "right", value: (r) => r.completedCount },
    { key: "openCount", header: "Open", align: "right", value: (r) => r.openCount },
    { key: "sentBackCount", header: "Sent back", align: "right", value: (r) => r.sentBackCount },
    { key: "reworkTaskCount", header: "Rework", align: "right", value: (r) => r.reworkTaskCount },
    { key: "avgCycleHours", header: "Avg TAT (h)", align: "right", render: (r) => hrs(r.avgCycleHours), value: (r) => r.avgCycleHours ?? -1 },
    { key: "medianCycleHours", header: "Median (h)", align: "right", render: (r) => hrs(r.medianCycleHours), value: (r) => r.medianCycleHours ?? -1 },
    { key: "maxCycleHours", header: "Max (h)", align: "right", render: (r) => hrs(r.maxCycleHours), value: (r) => r.maxCycleHours ?? -1 },
    { key: "breachedCount", header: "Breached", align: "right", value: (r) => r.breachedCount },
    { key: "breachRate", header: "Breach %", align: "right", render: (r) => breachCell(r.breachRate), value: (r) => r.breachRate ?? -1 },
    { key: "openOverdueCount", header: "Overdue", align: "right", value: (r) => r.openOverdueCount },
  ];

  const queueCols: Col<any>[] = [
    {
      key: "queueKey", header: "Queue", nowrap: true,
      // Drill: the queue's open, unclaimed tasks on Queues & Delegation.
      render: (r) => <NavLink to="casework" opts={{ focus: `queue:${r.queueKey}` }} title={`Open queue ${r.queueKey} on Queues & Delegation`}>
        <span className="ref">{r.queueKey}</span>
      </NavLink>,
      value: (r) => r.queueKey ?? "",
    },
    ...groupCols,
  ];
  const typeCols: Col<any>[] = [
    {
      key: "taskType", header: "Task type", nowrap: true,
      // Filter this report to the task type (Casework has no listing by type — backend follow-up).
      render: (r) => <Button kind="subtle" size="sm" title={`Filter this report to ${r.taskType}`}
        onClick={() => { setTaskType(r.taskType); setApplied((a) => ({ ...a, taskType: r.taskType })); }}>
        <span className="ref">{r.taskType}</span>
      </Button>,
      value: (r) => r.taskType ?? "",
    },
    ...groupCols,
  ];
  const reworkCols: Col<any>[] = [
    { key: "reworkCycle", header: "Rework cycle", render: (r) => (r.reworkCycle === 0
        ? <StatusChip status="OK" label="FIRST PASS" />
        : <StatusChip status="WARN" label={`CYCLE ${r.reworkCycle}`} />), value: (r) => r.reworkCycle },
    { key: "count", header: "Tasks", align: "right", value: (r) => r.count },
  ];
  const assigneeCols: Col<any>[] = [
    {
      key: "assignee", header: "Assignee", nowrap: true,
      // Drill: that assignee's open inbox (a supervisor may read it; anyone else is refused, 403).
      render: (r) => <NavLink to="casework" opts={{ focus: `assignee:${r.assignee}` }} title={`Open ${r.assignee}'s inbox on Queues & Delegation`}>
        <span className="ref">{r.assignee}</span>
      </NavLink>,
      value: (r) => r.assignee ?? "",
    },
    { key: "openCount", header: "Open tasks", align: "right", value: (r) => r.openCount },
  ];
  const channelCols: Col<any>[] = [
    { key: "channel", header: "Channel", nowrap: true, render: (c) => <span className="ref">{c.channel}</span> },
    { key: "total", header: "Total", align: "right", value: (c) => c.total },
    { key: "open", header: "Open", align: "right", value: (c) => c.open },
    { key: "scheduled", header: "Scheduled", align: "right", value: (c) => c.scheduled },
    { key: "responded", header: "Responded", align: "right", value: (c) => c.responded },
    { key: "resolved", header: "Resolved", align: "right", value: (c) => c.resolved },
    { key: "cancelled", header: "Cancelled", align: "right", value: (c) => c.cancelled },
    { key: "overdue", header: "Overdue", align: "right", render: (c) => (c.overdue > 0 ? <StatusChip status="OVERDUE" label={String(c.overdue)} /> : c.overdue), value: (c) => c.overdue },
  ];

  return (
    <div className="grid">
      <PageHeader
        lanes={["det"]}
        laneLabels={{ det: "DETERMINISTIC · REPORT" }}
        actions={<NavLink to="casework" kind="button">Queues & Delegation</NavLink>}
      />

      <Card title="Report filters" right={<Button kind="subtle" size="sm" onClick={() => { report.reload(); book.reload(); }}>Refresh</Button>}>
        <div className="form-grid">
          <Field label="Queue" hint="blank = every queue">
            <Select value={queueKey} onChange={setQueueKey} options={queueOptions} placeholder="Any queue" autoSingle={false} ariaLabel="Queue" />
          </Field>
          <Field label="Task type" hint="blank = every task type">
            <Select value={taskType} onChange={setTaskType} options={typeOptions} placeholder="Any task type" autoSingle={false} ariaLabel="Task type" />
          </Field>
          <Field label="Created from"><DatePicker value={from} onChange={setFrom} max={to || undefined} /></Field>
          <Field label="Created to" error={dateError}><DatePicker value={to} onChange={setTo} min={from || undefined} /></Field>
        </div>
        {book.error && <Notice kind="warn">The queue and task-type pickers could not be read ({book.error}); the report itself is unaffected.</Notice>}
        <div className="row mt-8">
          <Button onClick={apply} disabled={!!dateError}>Apply</Button>
          <Button kind="subtle" onClick={clear} disabled={!filtered && !queueKey && !taskType && !from && !to}>Clear</Button>
          {filtered && <span className="muted small">Filtered report — the pickers still list every queue and task type.</span>}
        </div>
      </Card>

      <AsyncState q={report} what="the TAT report">
        {(data: any) => {
          const t = (data?.totals ?? {}) as any;
          return (
            <>
              <StatGrid>
                <Stat label="Tasks in scope" value={n(t.count)} delta={`${n(t.completedCount)} completed`} />
                <Stat label="Open backlog" value={n(t.openCount)} />
                <Stat label="Avg TAT (hours)" value={hrs(t.avgCycleHours)} delta={`median ${hrs(t.medianCycleHours)} h`} />
                <Stat label="SLA breach rate" value={rate(t.breachRate)}
                  delta={`${n(t.breachedCount)} breached · ${n(t.openOverdueCount)} overdue`}
                  tone={t.breachedCount > 0 ? "bad" : "ok"} />
                <Stat label="Send-back rate" value={rate(t.sendBackRate)}
                  delta={`${n(t.sentBackCount)} sent back · ${n(t.reworkTaskCount)} rework`}
                  tone={t.sentBackCount > 0 ? "warn" : "ok"} />
                <Stat label="Throughput (window)"
                  value={`${n(data.throughput?.createdInWindow)} → ${n(data.throughput?.completedInWindow)}`}
                  delta="created → completed" />
              </StatGrid>

              <Card title="Cycle time & SLA by queue" right={<DeterministicBadge />}>
                <p className="muted small mb-8">From CREATED → COMPLETED on the event timeline; averages and medians are over completed tasks only. A queue opens its open, unclaimed tasks on Queues & Delegation.</p>
                <DataTable id="tat.byQueue" columns={queueCols} rows={data.byQueue ?? []} rowKey={(r) => r.queueKey}
                  initialPageSize={25}
                  empty={<Notice kind="info" title="No tasks in scope">No work-item matches these filters — clear them to see the whole case layer.</Notice>} />
              </Card>

              <Card title="Cycle time & SLA by task type" right={<DeterministicBadge />}>
                {/* Open once the report is filtered to a task type (a row's own button does that). */}
                <Fold label="Show the task types" count={(data.byTaskType ?? []).length} defaultOpen={!!applied.taskType}>
                  <DataTable id="tat.byType" columns={typeCols} rows={data.byTaskType ?? []} rowKey={(r) => r.taskType}
                    initialPageSize={25}
                    empty={<Notice kind="info" title="No tasks in scope">No work-item matches these filters.</Notice>} />
                </Fold>
              </Card>

              <Fold label="Show rework distribution and assignee load">
                <div className="grid cols-2">
                  <Card title="Rework distribution" right={<DeterministicBadge />}>
                    <p className="muted small mb-8">Tasks on each rework cycle (0 = first pass).</p>
                    <DataTable minimal id="tat.rework" columns={reworkCols} rows={data.reworkDistribution ?? []}
                      rowKey={(r) => String(r.reworkCycle)}
                      empty={<Notice kind="info">No tasks in scope.</Notice>} />
                  </Card>

                  <Card title="Assignee load" right={<DeterministicBadge />}>
                    <p className="muted small mb-8">Open (OPEN / ASSIGNED) tasks per assignee; an assignee opens their inbox on Queues & Delegation.</p>
                    <DataTable id="tat.assignees" columns={assigneeCols} rows={data.assigneeLoad ?? []}
                      rowKey={(r) => r.assignee} initialPageSize={10}
                      empty={<Notice kind="info">No open tasks are assigned.</Notice>} />
                  </Card>
                </div>
              </Fold>
            </>
          );
        }}
      </AsyncState>

      <Card title="Query / RFI SLA rollup" right={<DeterministicBadge />}>
        <p className="muted small mb-8">
          Per-service rollup of the query (RFI) lane — open / scheduled / responded / resolved and overdue, by channel.
          Each service reports its own threads (no cross-service fan-out).
        </p>
        <Fold label="Show the rollup by service" forceOpen={!!querySla.error}>
          <div className="form-grid">
            <Field label="Service">
              <Select value={svc} onChange={setSvc} options={QUERY_SERVICES} autoSingle={false} ariaLabel="Service" />
            </Field>
          </div>
          <AsyncState q={querySla} what={`the ${svc} query rollup`}>
            {(q: any) => (
              <div className="stack">
                <StatGrid>
                  <Stat label="Threads" value={n(q.total)} />
                  <Stat label="Open" value={n(q.open)} />
                  <Stat label="Responded" value={n(q.responded)} />
                  <Stat label="Resolved" value={n(q.resolved)} />
                  <Stat label="Overdue" value={n(q.overdue)} tone={q.overdue > 0 ? "bad" : "ok"} />
                </StatGrid>
                <DataTable minimal id="tat.channels" columns={channelCols} rows={q.byChannel ?? []} rowKey={(c) => c.channel}
                  empty={<Notice kind="info">No query threads on this service.</Notice>} />
              </div>
            )}
          </AsyncState>
        </Fold>
      </Card>

      <Notice kind="info">
        Figures are deterministic aggregations over the WorkItem case layer and query threads. This screen is
        read-only — it never changes a task&apos;s state or a figure of record. Act on a task on{" "}
        <NavLink to="casework">Queues & Delegation</NavLink>; a deal&apos;s stages live on the{" "}
        <NavLink to="workflowtracker">Workflow Tracker</NavLink>.
      </Notice>
    </div>
  );
}
