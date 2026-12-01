import { useState } from "react";
import { audit, fmt, type AuditQuery } from "../api";
import {
  ActorTypeChip, AsyncState, Badge, Button, Card, type Col, DataTable, DatePicker, DegradedNotice, EmptyState, Field, Fold,
  Notice, PageHeader, SubjectLink, Tabs, useAsync, useDeal, useFocus,
} from "../ui";
import { subjectTypeLabel } from "../screens";
import { AUDIT_SERVICES, storedSubjectType } from "./platform-services";
import { readableProse } from "./readable-prose";

// Every service that includes helix-common auto-exposes /api/audit + /api/audit/subject.
const ALL = "all";
const ACTOR_TYPES = ["ALL", "HUMAN", "AI", "SYSTEM"];

type AuditRow = {
  id: number; occurredAt?: string; actor?: string; actorType?: string; eventType?: string;
  subjectType?: string; subjectId?: string; summary?: string; detail?: Record<string, unknown> | null; _svc: string;
};

/** The deal an event names in its own detail (never the active deal): its link then opens that deal. */
function dealOfEvent(e: AuditRow): string | undefined {
  const d = e.detail ?? {};
  const r = d.applicationReference ?? d.applicationRef;
  return typeof r === "string" && r.trim() ? r : undefined;
}
type AuditRead = { rows: AuditRow[]; failed: { svc: string; error: string }[] };

/**
 * A summary as a person reads it. When that reading differs from the stored text, the cell says so in its
 * title. The stored text itself is not put in the tooltip: the difference IS a Java list / map toString, which
 * no read view shows (§8A). Export CSV and the filter use the stored summary verbatim, so it is still there.
 */
function SummaryCell({ text }: { text?: string | null }) {
  const stored = text ?? "";
  const shown = readableProse(stored);
  return shown === stored ? <>{shown}</>
    : <span data-summary-reworded title="Shown with the stored text's list / map punctuation unwrapped for reading. Export CSV carries the stored summary verbatim.">{shown}</span>;
}

export default function AuditLog() {
  const { ref: activeDeal } = useDeal();
  const [svc, setSvc] = useState<string>("risk");
  const [actorType, setActorType] = useState("ALL");
  const [subjType, setSubjType] = useState("");
  const [subjId, setSubjId] = useState("");

  // A focused subject (`#/audit?focus=subject:Application:HLX-…`, contract §2.6 / critic 11) opens
  // that subject's trail across every service. The text after the FIRST ':' is the stored type.
  useFocus("subject", (v) => {
    const i = v.indexOf(":");
    if (i <= 0) return;
    setSubjType(v.slice(0, i));
    setSubjId(v.slice(i + 1));
    setSvc(ALL);
  });

  // Server-side filter inputs (draft) + the applied query the fetch actually uses. Applying is
  // explicit (Apply button / Enter) so we don't fire a request on every keystroke.
  const [actorInput, setActorInput] = useState("");
  const [qInput, setQInput] = useState("");
  const [fromInput, setFromInput] = useState("");
  const [toInput, setToInput] = useState("");
  const [applied, setApplied] = useState<AuditQuery>({});

  const apply = () =>
    setApplied({
      actor: actorInput.trim() || undefined,
      q: qInput.trim() || undefined,
      from: fromInput.trim() || undefined,
      to: toInput.trim() || undefined,
    });
  const clear = () => {
    setActorInput(""); setQInput(""); setFromInput(""); setToInput("");
    setApplied({});
  };
  const onEnter = (e: { key: string }) => { if (e.key === "Enter") apply(); };
  const appliedKey = JSON.stringify(applied);
  const hasFilters = !!(applied.actor || applied.q || applied.from || applied.to);

  // A populated (type + id) swaps the source to the subject trail — the examiner "show me
  // everything touching subject X" view. The stored type is PascalCase; an UPPER_SNAKE alias is
  // converted so the trail is not silently empty.
  const typeQ = storedSubjectType(subjType);
  const idQ = subjId.trim();
  const bySubject = typeQ !== "" && idQ !== "";
  const services: string[] = svc === ALL ? [...AUDIT_SERVICES] : [svc];

  const q = useAsync<AuditRead>(async () => {
    const results = await Promise.allSettled(services.map((s) =>
      (bySubject ? audit.subject(s, encodeURIComponent(typeQ), encodeURIComponent(idQ)) : audit.recent(s, applied))));
    const rows: AuditRow[] = [];
    const failed: AuditRead["failed"] = [];
    results.forEach((r, i) => {
      if (r.status === "fulfilled") for (const e of (r.value || [])) rows.push({ ...e, _svc: services[i] });
      else failed.push({ svc: services[i], error: String((r.reason as any)?.message ?? r.reason) });
    });
    // Every service failed: that is a failed read, not an empty trail.
    if (failed.length === services.length) throw (results[0] as PromiseRejectedResult).reason;
    return { rows, failed };
  }, [svc, bySubject, typeQ, idQ, appliedKey]);

  const cols: Col<AuditRow>[] = [
    {
      key: "occurredAt", header: "When", width: "160px", nowrap: true,
      render: (e) => <span className="mono nowrap">{fmt.dateTime(e.occurredAt)}</span>,
      value: (e) => e.occurredAt ?? "",
    },
    ...(svc === ALL ? [{ key: "_svc", header: "Service", nowrap: true,
      render: (e: AuditRow) => <span className="mono">{e._svc}</span>, value: (e: AuditRow) => e._svc } as Col<AuditRow>] : []),
    { key: "actor", header: "Actor", render: (e) => <span className="ref">{e.actor ?? "—"}</span>, value: (e) => e.actor ?? "" },
    {
      key: "actorType", header: "Type", nowrap: true,
      render: (e) => <ActorTypeChip type={e.actorType} />,
      value: (e) => e.actorType ?? "",
    },
    { key: "eventType", header: "Event", render: (e) => <span className="mono">{e.eventType}</span>, value: (e) => e.eventType ?? "" },
    {
      key: "subject", header: "Subject",
      render: (e) => (e.subjectId
        ? <SubjectLink type={e.subjectType ?? ""} id={e.subjectId} deal={dealOfEvent(e)}
            label={`${subjectTypeLabel(e.subjectType)} ${e.subjectId}`.trim()} />
        : <span className="muted">—</span>),
      value: (e) => `${e.subjectType ?? ""} ${e.subjectId ?? ""}`,
    },
    // Rows are append-only: one written before a service stopped embedding a Java List / Map toString
    // still carries it, so the summary is DISPLAYED through readableProse (same text, collections unwrapped).
    // The trail itself is never rewritten: the filter and the CSV export read the stored summary verbatim,
    // and a cell whose display differs carries the stored text in its title.
    { key: "summary", header: "Summary", value: (e) => e.summary ?? "", render: (e) => <SummaryCell text={e.summary} /> },
  ];

  const where = svc === ALL ? `all ${AUDIT_SERVICES.length} services` : svc;

  return (
    <div className="stack">
      <PageHeader lanes={[]}
        status={<>
          <span className="muted small">Actor types:</span>
          <ActorTypeChip type="HUMAN" /><ActorTypeChip type="AI" /><ActorTypeChip type="SYSTEM" />
          <Badge kind="info">APPEND-ONLY</Badge>
        </>} />

      <Card title="Filters" sub={`Per-service trails from all ${AUDIT_SERVICES.length} services.`}>
        <Tabs active={svc} onChange={setSvc}
          tabs={[{ key: ALL, label: "All services" }, ...AUDIT_SERVICES.map((s) => ({ key: s, label: s }))]} />

        {/* Server-side filters — actor (user-name contains) + free-text (counterparty name, since names
            appear in summaries) + a date window. Applied on Enter / Apply so typing stays snappy. */}
        <div className="form-grid mt-12">
          <Field label="User (actor)" hint="Matches the acting user-name (contains)">
            <input value={actorInput} onChange={(e) => setActorInput(e.target.value)} onKeyDown={onEnter}
              placeholder="e.g. credit.officer" />
          </Field>
          <Field label="Counterparty / text" hint="Free-text over summary · subject · actor">
            <input value={qInput} onChange={(e) => setQInput(e.target.value)} onKeyDown={onEnter}
              placeholder="e.g. Meridian Steel / HLX-2026-XXXXXX" />
          </Field>
          <Field label="From">
            <DatePicker value={fromInput} onChange={setFromInput} />
          </Field>
          <Field label="To">
            <DatePicker value={toInput} onChange={setToInput} />
          </Field>
        </div>
        <div className="btnrow">
          <Button onClick={apply}>Apply filters</Button>
          {hasFilters && <Button kind="subtle" onClick={clear}>Clear</Button>}
          {activeDeal && !(typeQ === "Application" && idQ === activeDeal) && (
            <Button kind="ghost" onClick={() => { setSubjType("Application"); setSubjId(activeDeal); setSvc(ALL); }}>
              Trail for {activeDeal}
            </Button>
          )}
        </div>

        <Fold label="Show the subject trail filter" forceOpen={!!(subjType || subjId)}>
          <div className="form-grid">
            <Field label="Subject type" hint="The stored type, e.g. Application, Counterparty, CadCase">
              <input value={subjType} onChange={(e) => setSubjType(e.target.value)} placeholder="e.g. Application" />
            </Field>
            <Field label="Subject id">
              <input value={subjId} onChange={(e) => setSubjId(e.target.value)} placeholder="e.g. HLX-2026-XXXXXX" />
            </Field>
          </div>
          {(subjType || subjId) && (
            <div className="btnrow">
              <Button kind="subtle" onClick={() => { setSubjType(""); setSubjId(""); }}>Clear subject</Button>
            </div>
          )}
        </Fold>

        <div className="mt-8">
          <div className="small muted">Actor type</div>
          <Tabs active={actorType} onChange={setActorType} tabs={ACTOR_TYPES.map((a) => ({ key: a, label: a }))} />
        </div>

        {bySubject ? (
          <Notice kind="info" title={<>Subject trail · <span className="ref">{typeQ} {idQ}</span> on {where}</>}>
            A subject trail is read by subject only: the user, text and date filters above are not
            applied to it.{typeQ !== subjType.trim() ? ` "${subjType.trim()}" was read as the stored type "${typeQ}".` : ""}
          </Notice>
        ) : hasFilters ? (
          <Notice kind="info">
            Server-side filtered on {where}{applied.actor ? ` · actor “${applied.actor}”` : ""}
            {applied.q ? ` · text “${applied.q}”` : ""}{applied.from ? ` · from ${applied.from}` : ""}
            {applied.to ? ` · to ${applied.to}` : ""}.
          </Notice>
        ) : null}
      </Card>

      <Card title={bySubject ? "Subject trail" : "Recent events"}
        sub={actorType === "ALL" ? undefined : `Showing ${actorType} events only (filtered in the browser over the rows read).`}>
        <AsyncState q={q} what="audit events">
          {(d) => {
            const rows = d.rows.filter((e) => actorType === "ALL" || e.actorType === actorType);
            return (
              <>
                {d.failed.map((f) => (
                  <DegradedNotice key={f.svc} source={`${f.svc} audit trail`} error={f.error}>
                    its events are not shown
                  </DegradedNotice>
                ))}
                <DataTable
                  id="audit-log"
                  initialSort={{ key: "occurredAt", dir: "desc" }}
                  columns={cols}
                  rows={rows}
                  rowKey={(e) => `${e._svc}-${e.id}`}
                  initialPageSize={25}
                  empty={<EmptyState title="No matching events"
                    sub={`Nothing on ${where} matches${bySubject ? " this subject" : hasFilters ? " these filters" : " yet"}.`} />}
                />
              </>
            );
          }}
        </AsyncState>
      </Card>
    </div>
  );
}
