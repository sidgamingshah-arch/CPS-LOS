import { useState } from "react";
import { committeeMeetings, fmt, printing } from "../api";
import { useApp } from "../app-context";
import { sameActor } from "../authz";
import {
  AsyncState, Button, Card, DataTable, DatePicker, DeterministicBadge, EmptyState, Field, GateButton, GovFlow, HumanBadge,
  KeyValue, Notice, PageHeader, ProvenanceBadge, RefusalNotice, Select, StatusChip, useAction, useAsync,
} from "../ui";

/**
 * Committee meetings (U2 f). The secretary — a person holding WORKFLOW_ADVANCE — opens a meeting for one committee
 * label and date, builds its agenda from the PENDING committee-mode decisions routed to that committee, records
 * attendance, runs the session and drafts the minutes. The minutes are a DETERMINISTIC render of the recorded facts
 * (rule committee-minutes/1, sha256 shown); no model writes them. The named chair — never the secretary — confirms a
 * draft, which stores it in the document store. Nothing here casts, counts or finalises a vote: the quorum statement
 * is information only, and the votes stay on the engine's approval gate (Committee Room).
 *
 * The client pre-checks shown on the gates are identity checks only (secretary / chair); the server stays
 * authoritative for every refusal, which is quoted as it answers.
 */
const STATUS_FILTER = [
  { code: "SCHEDULED", label: "Scheduled" },
  { code: "IN_SESSION", label: "In session" },
  { code: "ADJOURNED", label: "Adjourned" },
  { code: "MINUTES_CONFIRMED", label: "Minutes confirmed" },
  { code: "CANCELLED", label: "Cancelled" },
];
const ATTENDANCE = [
  { code: "PRESENT", label: "Present" },
  { code: "APOLOGIES", label: "Apologies" },
  { code: "ABSENT", label: "Absent" },
];

export default function CommitteeMeetings() {
  const [selected, setSelected] = useState<number | null>(null);
  const [status, setStatus] = useState("");
  const list = useAsync<any[]>(() => committeeMeetings.list(undefined, status || undefined), [status]);
  return (
    <div className="grid">
      <PageHeader context="none" lanes={["human", "det"]} />
      <OpenMeeting onOpened={(id) => { setSelected(id); list.reload(); }} />
      <Card id="cm-list" title="Meetings" right={
        <Select value={status} onChange={setStatus} options={STATUS_FILTER} placeholder="Any status" autoSingle={false}
          ariaLabel="Filter by status" />
      }>
        <AsyncState q={list} what="committee meetings" isEmpty={(r) => r.length === 0}
          empty={{ title: "No committee meetings yet", sub: "A meeting opened above appears here." }}>
          {(rows) => (
            <DataTable id="committee-meetings" rows={rows} rowKey={(r: any) => String(r.id)}
              onRowClick={(r: any) => setSelected(r.id)}
              initialSort={{ key: "id", dir: "desc" }}
              columns={[
                { key: "id", header: "Meeting", nowrap: true, value: (r: any) => r.id, render: (r: any) => <span className="ref">#{r.id}</span> },
                { key: "committeeLabel", header: "Committee" },
                { key: "meetingDate", header: "Date", nowrap: true },
                { key: "status", header: "Status", render: (r: any) => <StatusChip status={r.status} /> },
                { key: "secretary", header: "Secretary", render: (r: any) => <span className="ref">{r.secretary}</span> },
                { key: "chair", header: "Chair", render: (r: any) => <span className="ref">{r.chair}</span> },
                { key: "maxAgendaItems", header: "Agenda cap", align: "right" },
              ]} />
          )}
        </AsyncState>
      </Card>
      {selected != null && <MeetingBody key={selected} id={selected} onChanged={list.reload} />}
    </div>
  );
}

function OpenMeeting({ onOpened }: { onOpened: (id: number) => void }) {
  const { actor } = useApp();
  const { run, busy, refusal, refusalKind } = useAction();
  const [label, setLabel] = useState("");
  const [date, setDate] = useState("");
  const [title, setTitle] = useState("");
  const [chair, setChair] = useState("");
  const sod = sameActor(actor, chair)
    ? `You (${actor}) cannot chair a meeting you are the secretary of (SoD · SECRETARY ≠ CHAIR)` : null;
  const open = () => run(
    () => committeeMeetings.open({ committeeLabel: label.trim(), meetingDate: date, title: title.trim() || undefined, chair: chair.trim() }, actor),
    {
      confirm: {
        title: "Open a committee meeting",
        confirmLabel: "Open meeting",
        body: (
          <KeyValue items={[
            ["Committee", label.trim()],
            ["Date", date],
            ["Secretary", <span className="ref">{actor}</span>],
            ["Chair", <span className="ref">{chair.trim()}</span>],
          ]} />
        ),
        consequence: "a scheduled committee meeting with you as its secretary, under the committee meeting policy in force",
        nextOwner: "Secretary · build the agenda and record attendance",
      },
      success: (r: any) => `Committee meeting #${r?.id} opened`,
      onDone: (r: any) => { if (r?.id != null) onOpened(r.id); },
    },
  );
  return (
    <Card id="cm-open" title="Open a meeting" right={<HumanBadge label="SECRETARY OPENS · CHAIR CONFIRMS" />}>
      <div className="form-grid">
        <Field label="Committee" required hint="The committee label the decisions were routed to (the DoA level's committee label)">
          <input value={label} onChange={(e) => setLabel(e.target.value)} placeholder="Committee label" />
        </Field>
        <Field label="Meeting date" required>
          <DatePicker value={date} onChange={setDate} ariaLabel="Meeting date" />
        </Field>
        <Field label="Title">
          <input value={title} onChange={(e) => setTitle(e.target.value)} placeholder="Optional" />
        </Field>
        <Field label="Chair" required hint="A person holding the committee vote; never the secretary">
          <input value={chair} onChange={(e) => setChair(e.target.value)} placeholder="Chair's user id" />
        </Field>
      </div>
      <div className="row mt-8">
        <GateButton allowed={!sod} reason={sod} onClick={open} busy={busy}
          disabled={!label.trim() || !date || !chair.trim()}
          consequence="a scheduled committee meeting with you as its secretary"
          nextOwner="Secretary · build the agenda and record attendance">Open meeting</GateButton>
      </div>
      {refusal && <RefusalNotice message={refusal} kind={refusalKind ?? undefined} />}
    </Card>
  );
}

function MeetingBody({ id, onChanged }: { id: number; onChanged: () => void }) {
  const { actor, notify } = useApp();
  const q = useAsync<any>(() => committeeMeetings.get(id), [id]);
  const { run, busy, refusal, refusalKind } = useAction();
  const [answers, setAnswers] = useState<any[] | null>(null);
  const [attendee, setAttendee] = useState("");
  const [capacity, setCapacity] = useState("");
  const [attStatus, setAttStatus] = useState("");
  const reload = () => { q.reload(); onChanged(); };

  return (
    <AsyncState q={q} what="the committee meeting">
      {(m) => {
        const isSecretary = sameActor(actor, m.secretary);
        const isChair = sameActor(actor, m.chair);
        const notSecretary = isSecretary ? null : `Only the meeting's secretary (${m.secretary}) does this`;
        const st = String(m.status);
        const inStatus = (ok: string[], what: string) => (ok.includes(st) ? null : `The meeting is ${st.replace(/_/g, " ").toLowerCase()}: ${what}`);
        const items: any[] = m.items ?? [];
        const onAgenda = items.filter((i) => i.status === "ON_AGENDA");
        const minutes: any[] = m.minutes ?? [];
        const latest = minutes.length ? minutes[minutes.length - 1] : null;

        const build = () => run(() => committeeMeetings.buildAgenda(id, undefined, actor), {
          confirm: {
            title: "Build the agenda",
            confirmLabel: "Build agenda",
            body: <p>Adds the pending committee decisions routed to <b>{m.committeeLabel}</b>, oldest first, up to the
              meeting's cap of {m.maxAgendaItems}. Each decision left out is listed with its reason.</p>,
            consequence: "the decisions added to this meeting's agenda, in your name",
          },
          success: (r: any) => `${r?.added ?? 0} item(s) added`,
          onDone: (r: any) => setAnswers(r?.answers ?? []),
          reload,
        });
        const remove = (it: any) => run((v) => committeeMeetings.removeItem(id, it.id, String(v?.reason ?? ""), actor), {
          confirm: {
            title: `Remove ${it.applicationReference} from the agenda`,
            confirmLabel: "Remove item",
            tone: "danger",
            fields: [{ name: "reason", label: "Reason", kind: "textarea", required: true }],
            consequence: "the item's removal from this agenda with your reason; the decision itself is unchanged",
          },
          success: "Item removed",
          reload,
        });
        const cancel = () => run((v) => committeeMeetings.cancel(id, String(v?.reason ?? ""), actor), {
          confirm: {
            title: "Cancel this meeting",
            confirmLabel: "Cancel meeting",
            cancelLabel: "Keep meeting",
            tone: "danger",
            fields: [{ name: "reason", label: "Reason", kind: "textarea", required: true }],
            consequence: "the meeting as cancelled with your reason; its agenda items are released",
          },
          success: "Meeting cancelled",
          reload,
        });
        const record = () => run(() => committeeMeetings.attendance(id, { attendee: attendee.trim(), capacity: capacity.trim() || undefined, status: attStatus }, actor), {
          success: `Attendance recorded for ${attendee.trim()}`,
          onDone: () => { setAttendee(""); setCapacity(""); setAttStatus(""); },
          reload,
        });
        const start = () => run(() => committeeMeetings.start(id, actor), {
          confirm: { title: "Start the session", confirmLabel: "Start session",
            consequence: "the session's start time; votes cast from now are inside the session" },
          success: "Session started", reload,
        });
        const end = () => run(() => committeeMeetings.end(id, actor), {
          confirm: { title: "End the session", confirmLabel: "End session",
            consequence: "the meeting as adjourned; the agenda items are released for another meeting",
            nextOwner: "Secretary · draft the minutes" },
          success: "Session ended", reload,
        });
        const draft = () => run(() => committeeMeetings.draftMinutes(id, actor), {
          confirm: { title: "Draft the minutes", confirmLabel: "Draft minutes",
            body: <p>The minutes are rendered by a fixed rule from the recorded attendance, agenda, gate and votes. No model
              writes them.</p>,
            consequence: "the next minutes version as a DRAFT, rendered deterministically",
            nextOwner: `Chair (${m.chair}) · confirm the minutes` },
          success: (r: any) => `Minutes v${r?.version} drafted`, reload,
        });
        const confirmMinutes = (v: any) => run(() => committeeMeetings.confirmMinutes(id, v.version, actor), {
          confirm: { title: `Confirm minutes v${v.version}`, confirmLabel: "Confirm minutes",
            body: <KeyValue items={[["Rule", v.rule], ["sha256", <span className="ref">{v.sha256}</span>], ["Drafted by", v.draftedBy]]} />,
            consequence: "these minutes as confirmed in your name, stored in the document store; the server re-renders them first and refuses if anything moved" },
          success: "Minutes confirmed", reload,
        });
        const print = async (v: any) => {
          try {
            printing.openHtmlWindow(await committeeMeetings.minutesPrintHtml(id, v.version, actor), notify);
          } catch (e: any) {
            notify(e?.message ?? "The minutes could not be printed", "err");
          }
        };

        const confirmBlock = (v: any): string | null => {
          if (isSecretary) return `You (${actor}) are the secretary — the chair (${m.chair}) confirms (SoD · SECRETARY ≠ CHAIR)`;
          if (!isChair) return `Only the chair (${m.chair}) confirms the minutes`;
          if (v.status !== "DRAFT") return "Only a draft is confirmed";
          if (latest && v.version !== latest.version) return "Only the latest draft is confirmed";
          if (!(m.attendance ?? []).some((x: any) => sameActor(x.attendee, m.chair) && x.status === "PRESENT")) {
            return `The chair (${m.chair}) is not recorded present at this meeting (CHAIR_NOT_PRESENT)`;
          }
          return inStatus(["ADJOURNED"], "minutes are confirmed once it has adjourned");
        };

        return (
          <>
            <Card id="cm-meeting" title={`Meeting #${m.id} · ${m.committeeLabel}`} right={<StatusChip status={m.status} />}>
              <KeyValue items={[
                ["Date", m.meetingDate],
                ...(m.title ? [["Title", m.title] as [string, string]] : []),
                ["Secretary", <span className="ref">{m.secretary}</span>],
                ["Chair", <span className="ref">{m.chair}</span>],
                ["Policy", `COMMITTEE_MEETING_POLICY v${m.policyVersion ?? "—"} · agenda cap ${m.maxAgendaItems}`],
                ["Session", m.startedAt ? `${fmt.dateTime(m.startedAt)} – ${m.endedAt ? fmt.dateTime(m.endedAt) : "in session"}` : "Not started"],
                ...(m.cancelReason ? [["Cancelled", `${m.cancelledBy}: ${m.cancelReason}`] as [string, string]] : []),
                ...((m.reassignments ?? []).length ? [["Role reassignments", (m.reassignments as any[])
                  .map((r: any) => `${r.role}: ${r.from} to ${r.to}, by ${r.by} (${r.reason})`).join("; ")] as [string, string]] : []),
              ]} />
              <div className="row mt-8">
                <GateButton allowed={!notSecretary && !inStatus(["SCHEDULED", "IN_SESSION"], "")}
                  reason={notSecretary ?? inStatus(["SCHEDULED", "IN_SESSION"], "the agenda is built before it adjourns")}
                  onClick={build} busy={busy} consequence="the decisions added to this agenda">Build agenda</GateButton>
                <GateButton allowed={!notSecretary && st === "SCHEDULED"}
                  reason={notSecretary ?? inStatus(["SCHEDULED"], "only a scheduled meeting starts")}
                  onClick={start} busy={busy} kind="ghost" consequence="the session's start">Start session</GateButton>
                <GateButton allowed={!notSecretary && st === "IN_SESSION"}
                  reason={notSecretary ?? inStatus(["IN_SESSION"], "only a meeting in session ends")}
                  onClick={end} busy={busy} kind="ghost" consequence="the meeting as adjourned">End session</GateButton>
                <GateButton allowed={!notSecretary && st === "ADJOURNED"}
                  reason={notSecretary ?? inStatus(["ADJOURNED"], "minutes are drafted once it has adjourned")}
                  onClick={draft} busy={busy} kind="ghost" consequence="a deterministic minutes draft">Draft minutes</GateButton>
                <GateButton allowed={!notSecretary && st === "SCHEDULED"}
                  reason={notSecretary ?? inStatus(["SCHEDULED"], "only a scheduled meeting is cancelled")}
                  onClick={cancel} busy={busy} kind="ghost" consequence="the meeting as cancelled">Cancel meeting</GateButton>
              </div>
              {refusal && <RefusalNotice message={refusal} kind={refusalKind ?? undefined} />}
            </Card>

            {answers && (
              <Card id="cm-answers" title="Last agenda build" sub="Every pending committee decision considered, with the reason it was added or left out">
                <DataTable id="committee-agenda-answers" rows={answers} rowKey={(r: any) => `${r.applicationReference}|${r.decisionId ?? ""}`}
                  columns={[
                    { key: "applicationReference", header: "Deal", render: (r: any) => <span className="ref">{r.applicationReference}</span> },
                    { key: "decisionId", header: "Decision", align: "right" },
                    { key: "outcome", header: "Outcome", render: (r: any) => <StatusChip status={r.outcome}
                      // ADDED / ALREADY_ON_AGENDA are both on the agenda (ok); LEFT_OUT is informational, not an error.
                      tone={r.outcome === "LEFT_OUT" ? "neutral" : "ok"} /> },
                    { key: "reason", header: "Reason", render: (r: any) => r.reason ? <StatusChip status={r.reason} tone="neutral" /> : "—" },
                    { key: "detail", header: "Detail", render: (r: any) => r.detail || "—" },
                  ]} />
              </Card>
            )}

            <Card id="cm-agenda" title="Agenda" sub="The quorum statement is information only: it blocks and finalises no vote"
              right={<DeterministicBadge label="QUORUM · DETERMINISTIC" />}>
              <DataTable id="committee-agenda" rows={items} rowKey={(r: any) => String(r.id)}
                empty={<EmptyState title={"No items on the agenda"} sub={"Build the agenda to add the pending decisions routed to this committee."} />}
                columns={[
                  { key: "applicationReference", header: "Deal", render: (r: any) => <span className="ref">{r.applicationReference}</span> },
                  { key: "decisionId", header: "Decision", align: "right" },
                  { key: "requiredAuthority", header: "Authority" },
                  { key: "status", header: "Item", render: (r: any) => <StatusChip status={r.status} title={r.removedReason || undefined} /> },
                  { key: "gate", header: "Gate votes", value: (r: any) => r.gate?.state === "READ" ? `${r.gate.approvals}/${r.gate.quorum}` : "Not stated",
                    render: (r: any) => r.gate?.state === "READ"
                      ? `${r.gate.approvals} approve · ${r.gate.dissents} dissent · quorum ${r.gate.quorum}`
                      : <span className="muted" title={r.gate?.reason}>Not stated</span> },
                  { key: "eligiblePresent", header: "Eligible present", align: "right" },
                  { key: "quorumStatement", header: "Quorum", render: (r: any) => r.status !== "ON_AGENDA" ? "—"
                    : <StatusChip status={r.quorumStatement} title={r.quorumStatementReason} /> },
                  // The view's own flags (a withdrawn workflow, a superseded decision), stated beside the item, never a filter.
                  { key: "flags", header: "Flags",
                    value: (r: any) => [...(r.flags || []), ...(r.superseded ? ["SUPERSEDED"] : [])].join(", "),
                    render: (r: any) => {
                      const f: string[] = [...(r.flags || []), ...(r.superseded ? ["SUPERSEDED"] : [])];
                      return f.length ? <>{f.map((x) => <StatusChip key={x} status={x} tone="warn" title={r.gate?.reason} />)}</> : "—";
                    } },
                  { key: "actions", header: "", sortable: false, filterable: false, csv: false,
                    render: (r: any) => r.status === "ON_AGENDA" && isSecretary && st === "SCHEDULED"
                      ? <Button size="sm" kind="ghost" onClick={() => remove(r)} busy={busy}>Remove</Button> : null },
                ]} />
              {onAgenda.length > 0 && (st === "SCHEDULED" || st === "IN_SESSION") && (
                <Notice kind="info">Votes are cast in the Committee Room on each deal's approval gate, never here.</Notice>
              )}
            </Card>

            <Card id="cm-attendance" title="Attendance" right={<HumanBadge label="SECRETARY RECORDS" />}>
              {isSecretary && (st === "SCHEDULED" || st === "IN_SESSION") && (
                <div className="form-grid">
                  <Field label="Attendee" required>
                    <input value={attendee} onChange={(e) => setAttendee(e.target.value)} placeholder="User id" />
                  </Field>
                  <Field label="Capacity" hint="Optional, e.g. member, invitee">
                    <input value={capacity} onChange={(e) => setCapacity(e.target.value)} />
                  </Field>
                  <Field label="Attendance" required>
                    <Select value={attStatus} onChange={setAttStatus} options={ATTENDANCE} placeholder="Select" autoSingle={false} />
                  </Field>
                  <div className="row">
                    <Button onClick={record} busy={busy} disabled={!attendee.trim() || !attStatus}>Record attendance</Button>
                  </div>
                </div>
              )}
              <DataTable id="committee-attendance" rows={m.attendance ?? []} rowKey={(r: any) => String(r.attendee)}
                empty={<EmptyState title={"No attendance recorded"} sub={"The secretary records each attendee before or during the session."} />}
                columns={[
                  { key: "attendee", header: "Attendee", render: (r: any) => <span className="ref">{r.attendee}</span> },
                  { key: "capacity", header: "Capacity", render: (r: any) => r.capacity || "—" },
                  { key: "status", header: "Attendance", render: (r: any) => <StatusChip status={r.status}
                    // PRESENT ok; APOLOGIES / ABSENT are recorded facts, not failures.
                    tone={r.status === "PRESENT" ? "ok" : "neutral"} /> },
                  { key: "rolesAtRecord", header: "Roles when recorded", value: (r: any) => (r.rolesAtRecord ?? []).join(", "),
                    render: (r: any) => (r.rolesAtRecord ?? []).length ? (r.rolesAtRecord as string[]).map((x) => x.replace(/_/g, " ")).join(", ") : "—" },
                  { key: "recordedBy", header: "Recorded by" },
                  { key: "recordedAt", header: "When", nowrap: true, value: (r: any) => r.recordedAt ?? "", render: (r: any) => fmt.dateTime(r.recordedAt) },
                ]} />
            </Card>

            {/* The lane follows the latest version's own modelDrafted flag; with no version yet it is the declared "det"
                lane, because the minutes are rendered by the fixed rule committee-minutes/1 and no model writes them. */}
            <Card id="cm-minutes" title="Minutes" right={<GovFlow modelDrafted={latest?.modelDrafted} lane="det"
              ai="RULE RENDERS MINUTES" engineLabel="RULE RENDERS MINUTES" human="CHAIR CONFIRMS" note="secretary ≠ chair" />}>
              <DataTable id="committee-minutes" rows={minutes} rowKey={(r: any) => String(r.version)}
                empty={<EmptyState title={"No minutes drafted"} sub={"The secretary drafts the minutes once the meeting has adjourned."} />}
                columns={[
                  { key: "version", header: "Version", align: "right", render: (r: any) => `v${r.version}` },
                  { key: "status", header: "Status", render: (r: any) => <StatusChip status={r.status} /> },
                  { key: "provenance", header: "Provenance", sortable: false, filterable: false, csv: false,
                    render: (r: any) => <ProvenanceBadge modelDrafted={r.modelDrafted} engineLabel="DETERMINISTIC · RULE" /> },
                  { key: "rule", header: "Rule" },
                  { key: "sha256", header: "sha256", render: (r: any) => <span className="ref" title={r.sha256}>{String(r.sha256 ?? "").slice(0, 16)}…</span> },
                  { key: "draftedBy", header: "Drafted by" },
                  { key: "confirmedBy", header: "Confirmed by", render: (r: any) => r.confirmedBy || "—" },
                  { key: "documentId", header: "Document", align: "right", render: (r: any) => r.documentId ?? "—" },
                  { key: "actions", header: "", sortable: false, filterable: false, csv: false, render: (r: any) => {
                    const block = confirmBlock(r);
                    return (
                      <div className="row">
                        {r.status === "DRAFT" && (
                          <GateButton size="sm" allowed={!block} reason={block} onClick={() => confirmMinutes(r)} busy={busy}
                            consequence="these minutes as confirmed in your name, stored in the document store">Confirm</GateButton>
                        )}
                        <Button size="sm" kind="ghost" onClick={() => print(r)}>Print / PDF</Button>
                      </div>
                    );
                  } },
                ]} />
            </Card>
          </>
        );
      }}
    </AsyncState>
  );
}
