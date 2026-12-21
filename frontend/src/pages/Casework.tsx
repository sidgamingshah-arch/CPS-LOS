import { type ReactNode, useMemo, useState } from "react";
import { tasks, tatMis, fmt } from "../api";
import { useApp } from "../app-context";
import { sameActor } from "../authz";
import {
  ActorTypeChip, AsyncState, Badge, Button, Card, type Col, DataTable, DegradedNotice, EmptyState, EntityPicker,
  type EntityPickerItem, Field, KeyValue, LoadingState, NavLink, Notice, PageHeader, RefusalNotice, Select, Stat, StatGrid,
  StatusChip, SubjectLink, Tabs, useAction, useAsync, useCanOpen, useFocus,
} from "../ui";

/**
 * Delegation / Casework — the click-through surface over the workflow-service WorkItem
 * case layer (workflow-service /api/tasks). A WorkItem is a case-management MIRROR over
 * the authoritative domain status machines: it records who must act and the append-only
 * TAT timeline of who did it, but it approves nothing and holds no credit figures.
 *
 * Lenses onto the same rows (Tabs):
 *   • My inbox   — the signed-in identity's open tasks.
 *   • My team    — the inbox plus subordinates resolved from the USER_HIERARCHY master (scope=team).
 *   • Queue      — the OPEN (unclaimed) tasks in a named queue, with a Claim (pull) action.
 *   • <assignee> — another assignee's inbox (from Turnaround (TAT) Reports); only their supervisor
 *                  may read it, anyone else is refused server-side (403 → RefusalNotice).
 *
 * Selecting a task opens its detail: metadata, the event timeline (round-robin auto-assign,
 * OOO-delegate routing, claim, reassign, send-back and complete all show here), any fan-out /
 * join siblings, and the case actions (Claim · Reassign · Complete · Send back · Withdraw). Every
 * gate — pool membership, supervisor, mandatory reasons — is enforced server-side.
 *
 * Focus kinds: task:<taskRef>, queue:<queueKey>, assignee:<actor> (TAT drill-down).
 */

const TERMINAL = ["COMPLETED", "WITHDRAWN", "CANCELLED", "SENT_BACK"];

/** Task status. ASSIGNED / SENT_BACK are case-layer states outside the shared vocabulary. */
function TaskStatus({ status }: { status?: string }) {
  const s = String(status || "").toUpperCase();
  // ASSIGNED = in a named person's hands (info); SENT_BACK = returned for rework (warn).
  if (s === "ASSIGNED") return <StatusChip status={s} tone="info" />;
  if (s === "SENT_BACK") return <StatusChip status={s} tone="warn" />;
  return <StatusChip status={s} />;
}

/** Timeline event. CREATED / ASSIGNED / CLAIMED / REASSIGNED are routing events (info). */
function EventChip({ event }: { event?: string }) {
  const e = String(event || "").toUpperCase();
  if (["CREATED", "ASSIGNED", "CLAIMED", "REASSIGNED", "DELEGATED"].includes(e)) return <StatusChip status={e} tone="info" />;
  if (e === "SENT_BACK") return <StatusChip status={e} tone="warn" />;
  return <StatusChip status={e} />;
}

const isOpenState = (r: any) => !TERMINAL.includes((r.status || "").toUpperCase());
const isOverdue = (r: any) => isOpenState(r) && !!r.dueAt && new Date(r.dueAt).getTime() < Date.now();

/** The server's derived SLA state (Theme J: past the governed share of slaHours), shown only while not breached. */
const isAboutToBreach = (r: any) => isOpenState(r) && r.slaState === "ABOUT_TO_BREACH" && !isOverdue(r);

function slaCell(r: any) {
  if (!r.dueAt) return <span className="muted">—</span>;
  const breached = r.slaBreached || isOverdue(r);
  return (
    <span className="row gap-6 nowrap">
      <span className="ref">{fmt.dateTime(r.dueAt)}</span>
      {breached && <StatusChip status="BREACHED" />}
      {!breached && isAboutToBreach(r) && <StatusChip status="ABOUT_TO_BREACH" />}
    </span>
  );
}

/**
 * The task's subject, linked to the screen that resolves it (contract §13.1). A workflow-stage
 * task opens the Workflow Tracker on its stage; anything else routes through routeFor.
 */
function TaskSubject({ t }: { t: any }) {
  const canTrack = useCanOpen("workflowtracker");
  if (!t?.subjectRef) return <span className="muted">—</span>;
  const stageKey = t.payload?.stageKey;
  if (String(t.subjectType || "").replace(/_/g, "").toUpperCase() === "WORKFLOWINSTANCE" && stageKey) {
    // Outside the role's scope the tracker cannot open: the reference stays visible as text.
    if (!canTrack) return <span className="ref">{t.subjectRef}</span>;
    return (
      <NavLink to="workflowtracker" deal={t.subjectRef} opts={{ focus: `stage:${stageKey}` }}
        title={`Open stage ${stageKey} of ${t.subjectRef} on the Workflow Tracker`}>
        <span className="ref">{t.subjectRef}</span>
      </NavLink>
    );
  }
  return <SubjectLink type={t.subjectType || ""} id={t.subjectRef} deal={/^HLX-/.test(t.subjectRef) ? t.subjectRef : undefined} />;
}

const columns: Col<any>[] = [
  { key: "taskRef", header: "Task", nowrap: true, render: (r) => <span className="ref">{r.taskRef}</span> },
  { key: "taskType", header: "Type", nowrap: true, render: (r) => <span className="ref">{r.taskType}</span> },
  {
    key: "subjectRef", header: "Subject", nowrap: true,
    render: (r) => <TaskSubject t={r} />,
    value: (r) => `${r.subjectType || ""} ${r.subjectRef || ""}`,
  },
  {
    key: "queueKey", header: "Queue", nowrap: true,
    render: (r) => (r.queueKey ? <span className="ref">{r.queueKey}</span> : <span className="muted">—</span>),
  },
  {
    key: "assignee", header: "Assignee", nowrap: true,
    render: (r) => (r.assignee ? <span className="ref">{r.assignee}</span> : <StatusChip status="OPEN" label="UNCLAIMED" />),
    value: (r) => r.assignee || "",
  },
  { key: "status", header: "Status", render: (r) => <TaskStatus status={r.status} />, value: (r) => r.status ?? "" },
  { key: "priority", header: "Priority", align: "right", value: (r) => r.priority ?? 5 },
  { key: "dueAt", header: "SLA / due", align: "right", render: slaCell, value: (r) => r.dueAt || "" },
  {
    key: "reworkCycle", header: "Rework", align: "right",
    render: (r) => (r.reworkCycle ? <StatusChip status="WARN" label={`×${r.reworkCycle}`} /> : <span className="muted">0</span>),
    value: (r) => r.reworkCycle ?? 0,
  },
];

type Lens = "inbox" | "team" | "queue" | "assignee";

export default function Casework() {
  const { actor, ref: activeDeal } = useApp();
  const [lens, setLens] = useState<Lens>("inbox");
  const [queueKey, setQueueKey] = useState("");
  const [assignee, setAssignee] = useState("");
  const [selected, setSelected] = useState<string | null>(null);
  const [showAll, setShowAll] = useState(false);

  // Deep links: casework {focus task:<ref> | queue:<key> | assignee:<actor>}. Focus wins over any
  // list selection — a focused task opens even when it is not in the current lens.
  useFocus("task", (v) => setSelected(v));
  useFocus("queue", (v) => { setQueueKey(v); setLens("queue"); setSelected(null); });
  useFocus("assignee", (v) => {
    if (sameActor(v, actor)) setLens("inbox"); else { setAssignee(v); setLens("assignee"); }
    setSelected(null);
  });

  const inbox = useAsync(
    () => (lens === "inbox" || lens === "team" ? tasks.inbox(actor, lens === "team" ? "team" : undefined, actor) : Promise.resolve([] as any[])),
    [actor, lens],
  );
  const queue = useAsync(
    () => (lens === "queue" && queueKey ? tasks.queue(queueKey, actor) : Promise.resolve([] as any[])),
    [queueKey, actor, lens],
  );
  const other = useAsync(
    () => (lens === "assignee" && assignee ? tasks.inbox(assignee, undefined, actor) : Promise.resolve([] as any[])),
    [assignee, actor, lens],
  );
  // The queue picker lists every queue the case layer reports (TAT rollup) — an optional enrichment.
  const queues = useAsync(() => tatMis.mis({}), []);

  const active = lens === "queue" ? queue : lens === "assignee" ? other : inbox;
  const allRows: any[] = active.data || [];
  // Pre-filter to the active deal when any listed task is on it (contract §2.4), with "Show all".
  const dealRows = activeDeal ? allRows.filter((r) => r.subjectRef === activeDeal) : [];
  const dealScoped = !!activeDeal && dealRows.length > 0 && !showAll;
  const rows = dealScoped ? dealRows : allRows;

  const queueOptions = useMemo(() => {
    const s = new Set<string>();
    for (const r of ((queues.data as any)?.byQueue ?? [])) if (r.queueKey && r.queueKey !== "UNQUEUED") s.add(r.queueKey);
    for (const t of inbox.data || []) if (t.queueKey) s.add(t.queueKey);
    if (queueKey) s.add(queueKey);
    return [...s].sort();
  }, [queues.data, inbox.data, queueKey]);

  const pickerItems: EntityPickerItem[] = rows.map((r) => ({
    id: r.taskRef, label: `${r.taskRef} · ${r.taskType}`,
    sublabel: `${r.subjectRef ?? "—"} · ${r.status}`, meta: r.queueKey ?? undefined,
  }));

  const reloadList = () => active.reload();
  const tabs = [
    { key: "inbox", label: "My inbox" },
    { key: "team", label: "My team" },
    { key: "queue", label: "Queue" },
    ...(lens === "assignee" && assignee ? [{ key: "assignee", label: `Inbox · ${assignee}` }] : []),
  ];
  const listTitle = lens === "inbox" ? "My inbox" : lens === "team" ? "Team inbox"
    : lens === "queue" ? (queueKey ? `Queue · ${queueKey}` : "Queue") : `Inbox · ${assignee}`;

  return (
    <div className="grid">
      <PageHeader
        lanes={["human"]}
        laneLabels={{ human: "HUMAN-GATED · SERVER-ENFORCED" }}
        status={<span className="badge info nowrap" title="The case layer mirrors the authoritative status machines; it approves nothing and holds no credit figures">TASK MIRROR</span>}
        actions={<NavLink to="tatreports" kind="button">Turnaround (TAT) Reports</NavLink>}
        context={
          <EntityPicker
            label="Task"
            ariaLabel="Select a task"
            placeholder={rows.length ? `Select one of ${rows.length} task(s)` : "No task listed"}
            items={pickerItems}
            value={selected}
            onChange={(id) => setSelected(id)}
            loading={active.loading}
          />
        }
      />

      <Card title={listTitle}
        right={<Button kind="subtle" size="sm" onClick={reloadList}>Refresh</Button>}>
        <Tabs tabs={tabs} active={lens} onChange={(k) => { setLens(k as Lens); setSelected(null); setShowAll(false); }} />
        {lens === "team" && (
          <p className="muted small mt-8">Your open tasks plus your reports&apos; (USER_HIERARCHY); with no hierarchy record it shows your own only.</p>
        )}
        {lens === "assignee" && (
          <p className="muted small mt-8">
            Open tasks assigned to <b className="ref">{assignee}</b>. Only their supervisor may read this inbox — anyone else is refused.
          </p>
        )}
        {lens === "queue" && (
          <div className="form-grid mt-8">
            <Field label="Queue" hint="the ASSIGNMENT_POOL key; reading it needs pool membership or supervision">
              <Select value={queueKey} onChange={(v) => { setQueueKey(v); setSelected(null); }} options={queueOptions}
                placeholder="Pick a queue" autoSingle={false} ariaLabel="Queue" />
            </Field>
          </div>
        )}
        {lens === "queue" && queues.error && (
          <DegradedNotice source="TAT rollup" error={queues.error}>the queue list shows only the queues in your inbox</DegradedNotice>
        )}
        {activeDeal && allRows.length > 0 && (
          <div className="row mt-8 small">
            {dealScoped
              ? <>Showing tasks for <span className="ref">{activeDeal}</span> ({dealRows.length} of {allRows.length}) ·{" "}
                  <Button kind="subtle" size="sm" onClick={() => setShowAll(true)}>Show all</Button></>
              : dealRows.length > 0
                ? <>Showing all {allRows.length} tasks ·{" "}
                    <Button kind="subtle" size="sm" onClick={() => setShowAll(false)}>Only {activeDeal}</Button></>
                : <span className="muted">No listed task is on {activeDeal}; showing all.</span>}
          </div>
        )}
        <div className="mt-12">
          {lens === "queue" && !queueKey ? (
            <EmptyState glyph="◴" title="Pick a queue" sub="Choose a queue to list its open, unclaimed tasks." />
          ) : (
            <AsyncState q={active} what={lens === "queue" ? `queue ${queueKey}` : "the inbox"}
              isEmpty={(d: any[]) => d.length === 0}
              empty={{
                glyph: "◴",
                title: lens === "queue" ? "No open tasks in this queue" : "Inbox is empty",
                sub: lens === "queue" ? "Every task here has been claimed or closed." : "No open work-items are assigned here right now.",
                action: <NavLink to="tatreports" kind="chip">Turnaround (TAT) Reports</NavLink>,
              }}>
              {() => (
                <DataTable
                  id={`cw.${lens}`}
                  columns={columns}
                  rows={rows}
                  rowKey={(r) => r.taskRef}
                  onRowClick={(r) => setSelected(r.taskRef)}
                  rowClassName={(r) => (r.taskRef === selected ? "is-selected" : undefined)}
                  initialPageSize={10}
                />
              )}
            </AsyncState>
          )}
        </div>
      </Card>

      {selected ? (
        <TaskDetail key={selected} taskRef={selected} onChange={reloadList} />
      ) : (
        <Card>
          <EmptyState
            glyph="◳"
            title="Select a task"
            sub="Open a work-item to see its TAT timeline and act on it — claim from the queue, reassign (with a reason), send back for rework, complete, or withdraw."
          />
        </Card>
      )}
    </div>
  );
}

function TaskDetail({ taskRef, onChange }: { taskRef: string; onChange: () => void }) {
  const { actor } = useApp();
  const view = useAsync(() => tasks.get(taskRef), [taskRef]);
  const tl = useAsync(() => tasks.timeline(taskRef), [taskRef]);
  const t = view.data;
  const { run, busy, refusal, refusalKind } = useAction();

  // Subject-level TAT rollup + fan-out/join siblings — enrichments; a failure renders DegradedNotice.
  const tat = useAsync(
    () => (t?.subjectRef ? tasks.tat(t.subjectRef) : Promise.resolve(null)),
    [t?.subjectRef],
  );
  const siblings = useAsync(
    () => (t?.joinGroupId && t?.subjectRef
      ? tasks.subject(t.subjectRef).then((list) => list.filter((x: any) => x.joinGroupId === t.joinGroupId))
      : Promise.resolve([] as any[])),
    [t?.joinGroupId, t?.subjectRef],
  );

  const reloadAll = () => { view.reload(); tl.reload(); tat.reload(); onChange(); };

  if (view.loading && !t) {
    return <Card title={taskRef}><LoadingState label={`Loading task ${taskRef}`} /></Card>;
  }
  if (view.error) {
    return (
      <Card title={taskRef}>
        {view.errorStatus === 404
          ? <Notice kind="warn" title={`Record ${taskRef} not found`}>No work-item has this reference.</Notice>
          : <AsyncState q={view} what={`task ${taskRef}`}>{() => null}</AsyncState>}
      </Card>
    );
  }
  if (!t) return null;

  const st = (t.status || "").toUpperCase();
  const terminal = TERMINAL.includes(st);
  const payload = (t.payload || {}) as Record<string, any>;
  const tatData = tat.data as any;
  const sibs: any[] = siblings.data || [];
  const sibsDone = sibs.filter((s: any) => (s.status || "").toUpperCase() === "COMPLETED").length;
  const mine = sameActor(actor, t.assignee);
  const creator = sameActor(actor, t.createdBy);

  const claim = () => run(() => tasks.claim(taskRef, actor), { success: `Claimed ${taskRef}`, reload: reloadAll });
  const reassign = () => run((i) => tasks.assign(taskRef, String(i?.assignee ?? "").trim(), String(i?.reason ?? "").trim(), actor), {
    confirm: {
      title: `Reassign ${taskRef}`,
      body: "Reassigning needs a supervisor of this task's pool. Leave the assignee blank to return the task to its queue.",
      confirmLabel: "Reassign",
      fields: [
        { name: "assignee", label: "Reassign to", hint: "the person who should act; blank returns it to the queue" },
        { name: "reason", label: "Reason", kind: "textarea", required: true },
      ],
    },
    success: (r: any) => (r?.assignee ? `Reassigned ${taskRef} to ${r.assignee}` : `Returned ${taskRef} to its queue`),
    reload: reloadAll,
  });
  const complete = () => run((i) => tasks.complete(taskRef, String(i?.note ?? "").trim() || undefined, actor), {
    confirm: {
      title: `Complete ${taskRef}`,
      body: "Completing closes the case task. It records that the work was done; it approves nothing and changes no figure.",
      confirmLabel: "Complete",
      fields: [{ name: "note", label: "Note (optional)", kind: "textarea" }],
    },
    success: (res: any) => res?.joinGroupId
      ? `Completed · join ${res.joinPolicy} ${res.completedCount}/${res.totalCount}${res.joinGroupSatisfied ? " — group satisfied" : ""}`
      : `Completed ${taskRef}`,
    reload: reloadAll,
  });
  const sendBack = () => run((i) => tasks.sendBack(taskRef, String(i?.reason ?? "").trim(), actor), {
    confirm: {
      title: `Send ${taskRef} back for rework`,
      body: "A fresh rework task opens to the originator (rework cycle +1).",
      confirmLabel: "Send back",
      fields: [{ name: "reason", label: "What needs rework", kind: "textarea", required: true }],
    },
    success: (res: any) => `Sent back — rework ${res?.rework?.taskRef || ""} opened`,
    reload: reloadAll,
  });
  const withdraw = () => run((i) => tasks.withdraw(taskRef, String(i?.reason ?? "").trim(), actor), {
    confirm: {
      title: `Withdraw ${taskRef}?`,
      body: "Withdrawing closes the case task for good. It changes no figure of record.",
      confirmLabel: "Withdraw",
      tone: "danger",
      fields: [{ name: "reason", label: "Reason", kind: "textarea", required: true }],
    },
    success: `Withdrawn ${taskRef}`,
    reload: reloadAll,
  });

  const siblingCols: Col<any>[] = [
    { key: "taskRef", header: "Task", nowrap: true, render: (s) => <span className="ref">{s.taskRef}</span> },
    { key: "assignee", header: "Assignee", render: (s) => (s.assignee ? <span className="ref">{s.assignee}</span> : <span className="muted">unclaimed</span>) },
    { key: "status", header: "Status", render: (s) => <TaskStatus status={s.status} /> },
  ];
  const timelineCols: Col<any>[] = [
    { key: "at", header: "When", nowrap: true, render: (e) => fmt.dateTime(e.at), value: (e) => e.at ?? "" },
    { key: "event", header: "Event", render: (e) => <EventChip event={e.event} /> },
    { key: "actor", header: "Actor", nowrap: true, render: (e) => (e.actor ? <span className="ref">{e.actor}</span> : <span className="muted">—</span>) },
    { key: "actorType", header: "Type", render: (e) => <ActorTypeChip type={e.actorType} /> },
    { key: "note", header: "Note", render: (e) => e.note || <span className="muted">—</span> },
  ];

  return (
    <>
      <Card title={t.taskRef} right={<TaskStatus status={st} />}>
        <KeyValue items={[
          ["Type", <span className="ref">{t.taskType}</span>],
          ["Subject", <span className="row gap-6">{t.subjectType ? <Badge kind="neutral">{t.subjectType}</Badge> : null}<TaskSubject t={t} /></span>],
          ...(payload.stageLabel ? [["Stage", payload.stageLabel] as [ReactNode, ReactNode]] : []),
          ["Queue", t.queueKey ? <span className="ref">{t.queueKey}</span> : <span className="muted">— (unqueued)</span>],
          ["Assignee", t.assignee ? <span className="ref">{t.assignee}</span> : <StatusChip status="OPEN" label="UNCLAIMED" />],
          ["Priority", String(t.priority ?? 5)],
          ["SLA", <>{t.slaHours ? `${t.slaHours}h` : "—"}{t.dueAt ? <> · due {fmt.dateTime(t.dueAt)}</> : null}
            {(t.slaBreached || isOverdue(t)) && <> <StatusChip status="BREACHED" /></>}
            {!(t.slaBreached || isOverdue(t)) && isAboutToBreach(t) && <> <StatusChip status="ABOUT_TO_BREACH" /></>}</>],
          ["Rework cycle", t.reworkCycle ? <StatusChip status="WARN" label={`×${t.reworkCycle}`} /> : "0 · first pass"],
          ...(t.joinGroupId ? [["Fan-out / join", <><span className="ref">{t.joinGroupId}</span> · policy <b>{t.joinPolicy}</b></>] as [ReactNode, ReactNode]] : []),
          ["Created by", <span className="ref">{t.createdBy || "—"}</span>],
          ["Created", fmt.dateTime(t.createdAt)],
          ...(payload.rework ? [["Rework reason", <>{payload.reworkReason || "—"}{payload.originTaskRef ? <> · from <span className="ref">{payload.originTaskRef}</span></> : null}</>] as [ReactNode, ReactNode]] : []),
        ]} />
      </Card>

      {t.joinGroupId && (
        <Card title="Fan-out / join group">
          {siblings.error
            ? <DegradedNotice source="Task subject listing" error={siblings.error}>the sibling tasks are not shown</DegradedNotice>
            : <>
                <p className="muted small mb-8">Parallel siblings under <span className="ref">{t.joinGroupId}</span> — join policy {t.joinPolicy}. {sibsDone}/{sibs.length} complete.</p>
                <DataTable minimal id="cw.siblings" columns={siblingCols} rows={sibs} rowKey={(s) => s.taskRef}
                  rowClassName={(s) => (s.taskRef === t.taskRef ? "is-selected" : undefined)} loading={siblings.loading} />
              </>}
        </Card>
      )}

      <Card title="Case actions">
        <Notice kind="gate" lane="human" laneLabel="SERVER-ENFORCED">
          {terminal
            ? <>This task is <b>{st}</b> — a terminal state. No further case actions are available.</>
            : <>
                {mine ? <>You ({actor}) are the assignee. </>
                  : t.assignee ? <>Assigned to <b className="ref">{t.assignee}</b> — only they or a pool supervisor can complete or send it back. </>
                  : <>Unclaimed — a pool member may claim it. </>}
                Reassign needs a pool supervisor and a reason; withdraw needs the assignee, the creator{creator ? " (you)" : ""} or a supervisor.
                The server checks pool membership and supervision.
              </>}
        </Notice>
        {refusal && <RefusalNotice message={refusal} kind={refusalKind ?? undefined} />}
        {!terminal && (
          <div className="row mt-12">
            {st === "OPEN" && <Button busy={busy} onClick={claim}>Claim</Button>}
            <Button kind="ghost" busy={busy} onClick={complete}>Complete</Button>
            <Button kind="ghost" busy={busy} onClick={reassign}>Reassign</Button>
            <Button kind="ghost" busy={busy} onClick={sendBack}>Send back</Button>
            <Button kind="danger" busy={busy} onClick={withdraw}>Withdraw</Button>
          </div>
        )}
      </Card>

      {tat.error
        ? <DegradedNotice source="Subject TAT rollup" error={tat.error}>the per-subject TAT tiles are not shown</DegradedNotice>
        : tatData && (tatData.taskCount ?? 0) > 0 && (
          <StatGrid>
            <Stat label="Tasks on subject" value={String(tatData.taskCount ?? 0)} />
            <Stat label="Completed" value={String(tatData.completedCount ?? 0)} />
            <Stat label="SLA breached" value={String(tatData.breachedCount ?? 0)}
              delta={(tatData.breachedCount ?? 0) > 0 ? "over SLA" : "within SLA"}
              tone={(tatData.breachedCount ?? 0) > 0 ? "bad" : "ok"} />
            <Stat label="Avg TAT (min)" value={tatData.avgTatMinutes == null ? "—" : String(tatData.avgTatMinutes)} />
          </StatGrid>
        )}

      <Card title="Timeline · TAT record">
        <p className="muted small mb-8">
          Append-only event log for this task. SYSTEM rows are the round-robin auto-assign / OOO-delegate routing; every human
          action is named and audited.
        </p>
        <AsyncState q={tl} what="the task timeline" isEmpty={(d: any[]) => d.length === 0}
          empty={{ title: "No events yet", sub: "The timeline fills as the task is routed and acted on." }}>
          {(events: any[]) => (
            <DataTable minimal id="cw.timeline" columns={timelineCols} rows={events} rowKey={(e) => String(e.id)} />
          )}
        </AsyncState>
      </Card>
    </>
  );
}
