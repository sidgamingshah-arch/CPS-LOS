import { useEffect, useMemo, useState } from "react";
import { fmt, notifications } from "../api";
import { useApp } from "../app-context";
import {
  AsyncState, Badge, Button, Card, type Col, DataTable, DocumentFrame, EmptyState, Field, HumanBadge, KeyValue,
  Modal, NavLink, Notice, PageHeader, RefusalNotice, Select, StatusChip, SubjectLink, Tabs, useAction, useAsync,
  useFocus,
} from "../ui";
import { subjectTypeLabel } from "../screens";
import { NOTIFICATION_SERVICES } from "./platform-services";

// The raw one-time token/link ride ONLY on the transient carriers of the enqueue response (the
// persisted row keeps only the hashes), so they are present the moment a notification is minted but
// never returned by a later GET of the shared outbox — that is the SoD guarantee. This helper reads
// them if present (top-level transient, or legacy vars) and returns null otherwise.
function tokenOf(n: any, kind: "approve" | "reject"): string | null {
  const v = n?.vars || {};
  const direct = kind === "approve" ? (n?.approveToken ?? v.approveToken) : (n?.rejectToken ?? v.rejectToken);
  if (direct) return String(direct);
  const link = kind === "approve" ? (n?.approveLink ?? v.approveLink) : (n?.rejectLink ?? v.rejectLink);
  if (link) { const parts = String(link).split("/"); return parts[parts.length - 1] || null; }
  return null;
}

/**
 * The rendered body is server HTML built from an EMAIL_TEMPLATE and counterparty-supplied
 * variables, so it renders ONLY in the sandboxed DocumentFrame (contract §9.5) — never injected
 * into this page. Line breaks in a plain-text template are kept.
 */
function bodyDocument(body: string): string {
  return `<div style="white-space:pre-wrap">${body}</div>`;
}

type Row = any & { _svc: string };

export default function Notifications() {
  const { actor } = useApp();
  const { run, busy, refusal, refusalKind } = useAction();
  const [svc, setSvc] = useState<string>("decision");
  const [status, setStatus] = useState("");
  const [eventType, setEventType] = useState("");
  const [open, setOpen] = useState<Row | null>(null);
  const [focusMiss, setFocusMiss] = useState<string | null>(null);
  // Statuses actually seen in this service's outbox — the status filter offers only those.
  const [seen, setSeen] = useState<Record<string, string[]>>({});

  const q = useAsync<Row[]>(
    () => notifications.list(svc, { status: status || undefined, eventType: eventType.trim() || undefined })
      .then((rows) => (rows || []).map((n) => ({ ...n, _svc: svc }))),
    [svc, status, eventType]);

  useEffect(() => {
    const st = Array.from(new Set((q.data || []).map((n) => String(n.status ?? "")).filter(Boolean)));
    if (st.length === 0) return;
    setSeen((m) => {
      const merged = Array.from(new Set([...(m[svc] || []), ...st])).sort();
      return merged.length === (m[svc] || []).length ? m : { ...m, [svc]: merged };
    });
  }, [q.data, svc]);
  const statusOptions = useMemo(() => {
    const list = seen[svc] || [];
    return (status && !list.includes(status) ? [...list, status] : list).map((s) => ({ code: s, label: s.replace(/_/g, " ") }));
  }, [seen, svc, status]);

  // `focus=message:<id>` (or `message:<svc>:<id>`) opens that notification. Ids are per service,
  // so a bare id is looked up on the selected service first, then on the others in tab order.
  useFocus("message", (v) => {
    const m = /^([a-z]+):(\d+)$/.exec(v);
    const id = Number(m ? m[2] : v);
    if (!Number.isFinite(id) || id <= 0) { setFocusMiss(v); return; }
    const order = m ? [m[1]] : [svc, ...NOTIFICATION_SERVICES.filter((s) => s !== svc)];
    (async () => {
      for (const s of order) {
        try {
          const n = await notifications.get(s, id);
          if (n) { setSvc(s); setOpen({ ...n, _svc: s }); setFocusMiss(null); return; }
        } catch { /* not on this service — try the next one */ }
      }
      setFocusMiss(v);
    })();
  });

  function decide(row: Row, kind: "approve" | "reject") {
    const token = tokenOf(row, kind);
    if (!token) return;
    const approve = kind === "approve";
    return run((input) => notifications.action(row._svc, token, String(input?.comment ?? ""), actor), {
      confirm: approve
        ? { title: "Approve", body: "Records your approval as a human decision; the one-time links are then spent.",
            confirmLabel: "Approve", fields: [{ name: "comment", label: "Comment (optional)", kind: "textarea" }] }
        : { title: "Reject", tone: "danger", body: "Records your rejection as a human decision; the one-time links are then spent.",
            confirmLabel: "Reject", fields: [{ name: "comment", label: "Reason", kind: "textarea", required: true }] },
      success: `Notification ${approve ? "APPROVED" : "REJECTED"} — recorded as a human decision`,
      reload: q.reload,
      onDone: (updated: any) => setOpen(updated ? { ...updated, _svc: row._svc } : null),
    });
  }

  const cols: Col<Row>[] = [
    {
      key: "createdAt", header: "When", width: "160px", nowrap: true,
      render: (n) => <span className="mono nowrap">{fmt.dateTime(n.createdAt)}</span>,
      value: (n) => n.createdAt ?? "",
    },
    { key: "eventType", header: "Event", render: (n) => <span className="mono">{n.eventType}</span>, value: (n) => n.eventType ?? "" },
    {
      key: "subject", header: "Subject",
      render: (n) => (n.subjectRef
        ? <SubjectLink type={n.subjectType ?? ""} id={n.subjectRef} label={`${subjectTypeLabel(n.subjectType)} ${n.subjectRef}`.trim()} />
        : <span className="muted">—</span>),
      value: (n) => `${n.subjectType ?? ""} ${n.subjectRef ?? ""}`,
    },
    {
      key: "recipients", header: "Recipients",
      render: (n) => (n.recipientRoles || []).join(", ") || "—",
      value: (n) => (n.recipientRoles || []).join(", "),
    },
    { key: "status", header: "Status", nowrap: true, render: (n) => <StatusChip status={n.status} />, value: (n) => n.status ?? "" },
    {
      key: "action", header: "Approval", nowrap: true,
      render: (n) => (n.actionState ? <StatusChip status={n.actionState} /> : <span className="muted">—</span>),
      value: (n) => n.actionState ?? "",
    },
    {
      key: "read", header: "Read",
      render: (n) => (n.readAt ? <span className="small">Read · {fmt.dateTime(n.readAt)}</span> : <span className="muted small">Unread</span>),
      value: (n) => (n.readAt ? "Read" : "Unread"),
    },
    {
      key: "_view", header: "", sortable: false, filterable: false, csv: false,
      render: (n) => <Button kind="ghost" size="sm" onClick={() => setOpen(n)}>View</Button>,
    },
  ];

  const isApproval = !!open?.actionState;
  const decided = isApproval && open?.actionState !== "PENDING";
  const canAct = !!open && (!!tokenOf(open, "approve") || !!tokenOf(open, "reject"));

  return (
    <div className="stack">
      <PageHeader lanes={["det", "human"]} laneLabels={{ det: "TEMPLATE-RENDERED", human: "NAMED HUMAN DECIDES" }} />

      <Card title="Outbox"
        sub="Rendered from EMAIL_TEMPLATE masters. The default transport records only — the rendered, idempotent row is the deliverable. System-stamped, and additive to the audit trail.">
        <Tabs active={svc} onChange={(s) => { setSvc(s); setStatus(""); }}
          tabs={NOTIFICATION_SERVICES.map((s) => ({ key: s, label: s }))} />
        <div className="form-grid mt-12">
          <Field label="Status" hint={statusOptions.length === 0 ? "No statuses seen on this service yet" : undefined}>
            <Select value={status} onChange={setStatus} options={statusOptions} placeholder="All" autoSingle={false} />
          </Field>
          <Field label="Event type">
            <input value={eventType} onChange={(e) => setEventType(e.target.value)} placeholder="e.g. COVENANT_BREACH, REKYC_DUE" />
          </Field>
        </div>
        {focusMiss && <Notice kind="warn">Record {focusMiss} not found in any notification outbox.</Notice>}
        <AsyncState q={q} what="notifications">
          {(rows) => (
            <DataTable
              id="notifications"
              initialSort={{ key: "createdAt", dir: "desc" }}
              columns={cols}
              rows={rows}
              rowKey={(n) => `${n._svc}-${n.id}`}
              rowClassName={(n) => (open && open._svc === n._svc && open.id === n.id ? "is-selected" : undefined)}
              empty={<EmptyState title="No notifications"
                sub={`Nothing in the ${svc} outbox${status || eventType ? " matches these filters" : " yet"}.`} />}
            />
          )}
        </AsyncState>
      </Card>

      {open && (
        <Modal wide title={open.renderedSubject || open.eventType} onClose={() => setOpen(null)}
          sub={<>{open.channel} · {open.transport} · template{" "}
            {open.templateKey
              ? <NavLink to="masters" opts={{ focus: "type:EMAIL_TEMPLATE" }} title="EMAIL_TEMPLATE in Master Data">{open.templateKey}</NavLink>
              : "raw"}</>}>
          <KeyValue items={[
            ["Service", <span className="mono">{open._svc}</span>],
            ["Event", <span className="mono">{open.eventType}</span>],
            ["Subject", open.subjectRef
              ? <SubjectLink type={open.subjectType ?? ""} id={open.subjectRef} label={`${subjectTypeLabel(open.subjectType)} ${open.subjectRef}`.trim()} />
              : "—"],
            ["Recipients", (open.recipientRoles || []).join(", ") || "—"],
            ["Status", <StatusChip status={open.status} />],
            ["Read", open.readAt ? `by ${open.readBy || "—"} on ${fmt.dateTime(open.readAt)}` : "Unread"],
          ]} />
          <div className="mt-12">
            <DocumentFrame title="Notification body" html={bodyDocument(open.renderedBody || "")} maxHeight={420} />
          </div>

          {isApproval && (
            <div className="mt-12">
              <div className="row">
                <HumanBadge label="NAMED HUMAN DECIDES" />
                <StatusChip status={open.actionState} />
              </div>
              {decided ? (
                <Notice kind="ok" title={<>{String(open.actionState).replace(/_/g, " ")} by <span className="ref">{open.actionActor || "—"}</span>
                  {open.actionDecidedAt ? ` on ${fmt.dateTime(open.actionDecidedAt)}` : ""}</>}>
                  {open.actionComment ? <>“{open.actionComment}” · </> : null}
                  Single-use: the approve / reject links are now spent. Recorded as a HUMAN decision in the audit trail.
                </Notice>
              ) : canAct ? (
                <>
                  {refusal && <RefusalNotice message={refusal} kind={refusalKind ?? undefined} />}
                  <div className="btnrow mt-8">
                    {tokenOf(open, "approve") && <Button busy={busy} onClick={() => decide(open, "approve")}>Approve</Button>}
                    {tokenOf(open, "reject") && <Button kind="danger" busy={busy} onClick={() => decide(open, "reject")}>Reject</Button>}
                  </div>
                  <div className="muted small mt-4">One-time, single-use action links.</div>
                </>
              ) : (
                <Notice kind="info">
                  Approve / reject links are delivered out-of-band to the addressed recipient (e.g. by email)
                  and are never exposed in the shared outbox — possession of the one-time link is the SoD
                  credential. The decision is recorded through that link and appears here once made.
                </Notice>
              )}
            </div>
          )}
          {!isApproval && <div className="mt-8"><Badge kind="info">INFORMATIONAL · NO DECISION</Badge></div>}
        </Modal>
      )}
    </div>
  );
}
