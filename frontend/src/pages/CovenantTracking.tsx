/**
 * Covenant tracking — the ONE tracking component (Covenants owns the decision UI; the Deal
 * Workspace shows a summary and links here with {focus schedule:<id>}).
 *
 * The schedule state machine of one deal (SCHEDULED → COMPLIANT / BREACHED / OVERDUE → WAIVED /
 * EXTENDED), the maker request (waiver / extension, reason and date typed by the human), and the
 * checker decision on each request from the schedule's actions panel. The server refuses a decider
 * who is the requester (403); the GateButton states that rule before the click.
 */
import { useEffect, useMemo, useRef, useState } from "react";
import { fmt, tracking } from "../api";
import { useApp } from "../app-context";
import { sodReason } from "../authz";
import { AddedAfterSanctionChip, type AfterSanction } from "./covenant-sanction";
import {
  AsyncState, Button, Card, DataTable, DeterministicBadge, GateButton, HumanBadge, Notice, Panel, RefusalNotice,
  StatusChip, humanize, useAction, useAsync, type Tone,
} from "../ui";

// EXTENDED is a schedule status the shared vocabulary does not list yet (foundation follow-up);
// it sits with WAIVED as a granted relief, so it takes WAIVED's tone.
const SCHED_TONE: Record<string, Tone> = { EXTENDED: "warn" };
export function ScheduleStatus({ status }: { status?: string | null }) {
  // tone override: schedule-local status missing from the shared vocabulary (see SCHED_TONE)
  return <StatusChip status={status} tone={SCHED_TONE[String(status ?? "")]} />;
}

const RELIEF_STATUSES = ["BREACHED", "OVERDUE"];
const isoToday = () => new Date().toISOString().slice(0, 10);

export default function CovenantTracking({ reference, focusSchedule, onFocusHandled, afterSanction }: {
  reference: string;
  /** A schedule id from {focus schedule:<id>} — selected and scrolled into view once loaded. */
  focusSchedule?: string | null;
  onFocusHandled?: () => void;
  /** Covenant id → its post-sanction addition (covenant-sanction.tsx), computed by the caller from
   *  the covenants read and the sanction of record; a schedule of such a covenant is marked. */
  afterSanction?: Map<number, AfterSanction>;
}) {
  const ctx = useApp();
  const list = useAsync(() => tracking.list(reference), [reference]);
  const rows: any[] = useMemo(() => list.data ?? [], [list.data]);
  const [selected, setSelected] = useState<number | null>(null);
  const [missing, setMissing] = useState<string | null>(null);
  const [actionsKey, setActionsKey] = useState(0);
  const { run, busy, refusal, refusalKind } = useAction();
  const panelRef = useRef<HTMLDivElement | null>(null);

  // Every request of every schedule on this deal (a deal carries a handful of schedules), so a
  // row can say "1 PENDING" and a checker sees the request without opening each schedule.
  const actions = useAsync(
    () => (rows.length === 0 ? Promise.resolve([] as any[])
      : Promise.all(rows.map((s) => tracking.actions(s.id))).then((all) => all.flat())),
    [rows, actionsKey]);
  const actionsOf = (scheduleId: number) => (actions.data ?? []).filter((a: any) => a.scheduleId === scheduleId);
  const pendingOf = (scheduleId: number) => actionsOf(scheduleId).filter((a: any) => a.status === "PENDING").length;

  useEffect(() => {
    if (!focusSchedule || !list.data) return;
    const s = rows.find((x) => String(x.id) === focusSchedule);
    if (s) { setSelected(s.id); setMissing(null); } else setMissing(focusSchedule);
    onFocusHandled?.();
  }, [focusSchedule, list.data, rows, onFocusHandled]);
  useEffect(() => {
    if (selected != null) panelRef.current?.scrollIntoView?.({ block: "nearest", behavior: "smooth" });
  }, [selected]);

  const reloadAll = () => { list.reload(); setActionsKey((k) => k + 1); };

  const init = () => run((input) => tracking.init({
    applicationRef: reference,
    startDate: String(input?.startDate ?? ""),
    endDate: String(input?.endDate ?? "") || undefined,
  }, ctx.actor), {
    confirm: {
      title: "Initialise covenant schedules",
      body: "Creates one test schedule per active covenant of this deal (frequency and grace from the covenant).",
      confirmLabel: "Initialise",
      fields: [
        { name: "startDate", label: "Schedule start", kind: "date", required: true, initial: isoToday() },
        {
          name: "endDate", label: "Schedule end (optional)", kind: "date",
          hint: "Blank = three years after the start (server default).",
          validate: (v, all) => (v && all.startDate && String(v) <= String(all.startDate) ? "The end must be after the start" : null),
        },
      ],
    },
    success: (r: any[]) => `Initialised ${r?.length ?? 0} schedule(s)`,
    reload: reloadAll,
  });

  const runDue = () => run(() => tracking.runDue(reference, ctx.actor), {
    confirm: {
      title: "Test the due schedules",
      body: "Tests every schedule that is due against the latest confirmed spread; a failing test moves the schedule to BREACHED.",
      confirmLabel: "Test due schedules",
    },
    success: "Due schedules tested",
    reload: reloadAll,
  });

  const requestWaiver = (s: any) => run((input) => tracking.requestWaiver(s.id, {
    reason: String(input?.reason ?? "").trim(),
  }, ctx.actor), {
    confirm: {
      title: `Request a waiver · ${s.metric}`,
      body: `Schedule #${s.id} is ${humanize(s.status)} (due ${fmt.date(s.currentDueDate)}). A different person approves or rejects the request.`,
      confirmLabel: "Request waiver",
      fields: [{ name: "reason", label: "Waiver reason", kind: "textarea", required: true }],
    },
    success: "Waiver requested — a different person must decide it",
    reload: () => { setSelected(s.id); reloadAll(); },
  });

  const requestExtension = (s: any) => run((input) => tracking.requestExtension(s.id, {
    newDueDate: String(input?.newDueDate ?? ""),
    reason: String(input?.reason ?? "").trim(),
  }, ctx.actor), {
    confirm: {
      title: `Request an extension · ${s.metric}`,
      body: `Current due date ${fmt.date(s.currentDueDate)}. A different person approves or rejects the request.`,
      confirmLabel: "Request extension",
      fields: [
        {
          name: "newDueDate", label: "New due date", kind: "date", required: true,
          validate: (v) => (v && s.currentDueDate && String(v) <= String(s.currentDueDate)
            ? `Must be later than the current due date ${fmt.date(s.currentDueDate)}` : null),
        },
        { name: "reason", label: "Reason", kind: "textarea", required: true },
      ],
    },
    success: "Extension requested — a different person must decide it",
    reload: () => { setSelected(s.id); reloadAll(); },
  });

  const decide = (a: any, s: any, approve: boolean) => run((input) => tracking.decide(a.id, {
    approve, comment: String(input?.note ?? "").trim() || undefined,
  }, ctx.actor), {
    confirm: approve
      ? {
        title: `Approve the ${humanize(a.action).toLowerCase()}`,
        body: actionSummary(a, s) + (a.action?.startsWith("FREEZE") ? " Approving freezes this deal's limit nodes in Limits." : ""),
        confirmLabel: "Approve",
        fields: [{ name: "note", label: "Note (optional)", kind: "textarea" }],
      }
      : {
        title: `Reject the ${humanize(a.action).toLowerCase()}`, tone: "danger", confirmLabel: "Reject",
        body: actionSummary(a, s),
        fields: [{ name: "note", label: "Reason", kind: "textarea", required: true }],
      },
    success: approve ? "Request approved" : "Request rejected",
    reload: reloadAll,
  });

  const sel = rows.find((s) => s.id === selected) ?? null;

  return (
    <Card title="Covenant tracking"
      sub="The test schedule per covenant. A waiver or extension is a request; a different person approves or rejects it."
      right={
        <div className="row gap-6">
          <HumanBadge label="MAKER-CHECKER" />
          <Button kind="subtle" size="sm" busy={busy} onClick={init}>Initialise schedules…</Button>
          <Button kind="ghost" size="sm" busy={busy} disabled={rows.length === 0} onClick={runDue}>Test due…</Button>
        </div>
      }>
      {missing && <Notice kind="warn">Record {missing} not found on {reference}.</Notice>}
      <AsyncState q={list} what="covenant schedules" isEmpty={(d) => (d ?? []).length === 0}
        empty={{ title: "No schedules yet", sub: "Initialise the schedules from this deal's active covenants." }}>
        {() => (
          <DataTable<any> id="covenant-schedules" minimal={rows.length <= 12} rows={rows} rowKey={(s) => String(s.id)}
            rowClassName={(s) => (s.id === selected ? "is-selected" : undefined)}
            onRowClick={(s) => setSelected(s.id)}
            columns={[
              {
                key: "metric", header: "Metric", render: (s) => (
                  <div>
                    <b>{s.metric}</b>
                    <AddedAfterSanctionChip a={s.covenantId != null ? afterSanction?.get(Number(s.covenantId)) ?? null : null} />
                  </div>
                ),
              },
              { key: "testFrequency", header: "Frequency", render: (s) => humanize(s.testFrequency) },
              {
                key: "currentDueDate", header: "Next due", nowrap: true, render: (s) => (
                  <span>{fmt.date(s.currentDueDate)}{s.originalDueDate && <span className="small muted"> (was {fmt.date(s.originalDueDate)})</span>}</span>
                ),
              },
              { key: "graceDays", header: "Grace (days)", align: "right" },
              { key: "status", header: "Status", render: (s) => <ScheduleStatus status={s.status} /> },
              { key: "lastTestedAt", header: "Last tested", nowrap: true, render: (s) => fmt.date(s.lastTestedAt) },
              {
                key: "requests", header: "Requests", sortable: false, filterable: false, csv: false, render: (s) => {
                  const n = pendingOf(s.id);
                  const all = actionsOf(s.id).length;
                  return n > 0 ? <StatusChip status="PENDING" label={`${n} PENDING`} />
                    : all > 0 ? <span className="small muted">{all} decided</span> : <span className="muted">—</span>;
                },
              },
              {
                key: "act", header: "Actions", sortable: false, filterable: false, csv: false, render: (s) => (
                  <div className="btnrow">
                    <Button kind="subtle" size="sm" onClick={() => setSelected(s.id)}>Requests</Button>
                    {RELIEF_STATUSES.includes(s.status) && (
                      <>
                        <Button kind="subtle" size="sm" busy={busy} onClick={() => requestWaiver(s)}>Request waiver…</Button>
                        <Button kind="subtle" size="sm" busy={busy} onClick={() => requestExtension(s)}>Request extension…</Button>
                      </>
                    )}
                  </div>
                ),
              },
            ]} />
        )}
      </AsyncState>

      {refusal && <div className="mt-8"><RefusalNotice message={refusal} kind={refusalKind ?? undefined} /></div>}

      {sel && (
        <div ref={panelRef} className="mt-12">
          <Panel title={`Requests · ${sel.metric} · schedule #${sel.id}`}
            right={<div className="row gap-6"><HumanBadge label="SoD · REQUESTER ≠ APPROVER" /><Button kind="ghost" size="sm" onClick={() => setSelected(null)}>Close</Button></div>}>
            <AsyncState q={actions} what="covenant requests">
              {() => (
                <DataTable<any> id="covenant-actions" minimal rows={actionsOf(sel.id)} rowKey={(a) => String(a.id)}
                  initialSort={{ key: "id", dir: "desc" }}
                  empty="No waiver or extension requested on this schedule."
                  columns={[
                    { key: "requestedAt", header: "Requested", nowrap: true, render: (a) => fmt.dateTime(a.requestedAt) },
                    { key: "action", header: "Request", render: (a) => humanize(a.action) },
                    {
                      key: "reason", header: "Reason", render: (a) => (
                        <div>
                          <div>{a.reason || "—"}</div>
                          {a.newDueDate && <div className="small muted">new due date {fmt.date(a.newDueDate)}</div>}
                        </div>
                      ),
                    },
                    { key: "requestedBy", header: "Requested by", render: (a) => a.requestedBy ?? "—" },
                    { key: "status", header: "Status", render: (a) => <StatusChip status={a.status} /> },
                    {
                      key: "decision", header: "Decision", sortable: false, filterable: false, csv: false, render: (a) => {
                        if (a.status !== "PENDING") {
                          return (
                            <span className="small muted">
                              {a.decidedBy ? `${a.decidedBy} · ${fmt.dateTime(a.decidedAt)}` : "—"}
                              {a.decisionComment && <> — {a.decisionComment}</>}
                            </span>
                          );
                        }
                        const sod = sodReason(ctx.actor, { maker: a.requestedBy, makerRole: "requester", rule: "REQUESTER ≠ APPROVER" });
                        return (
                          <div className="btnrow">
                            <GateButton size="sm" allowed={!sod} reason={sod} busy={busy} onClick={() => decide(a, sel, true)}>Approve…</GateButton>
                            <GateButton size="sm" kind="danger" allowed={!sod} busy={busy} onClick={() => decide(a, sel, false)}>Reject…</GateButton>
                          </div>
                        );
                      },
                    },
                  ]} />
              )}
            </AsyncState>
          </Panel>
        </div>
      )}
      <div className="small muted mt-8 row gap-6">
        <DeterministicBadge label="SCHEDULE TEST · DETERMINISTIC" />
        A due test applies the covenant&apos;s operator and threshold to the latest confirmed spread ratio.
      </div>
    </Card>
  );
}

function actionSummary(a: any, s: any): string {
  const ext = a.newDueDate ? ` to ${fmt.date(a.newDueDate)}` : "";
  return `${humanize(a.action)}${ext} on ${s?.metric ?? "the schedule"}, requested by ${a.requestedBy ?? "—"}: ${a.reason || "no reason given"}.`;
}
