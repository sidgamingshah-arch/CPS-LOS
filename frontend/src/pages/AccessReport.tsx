/**
 * User access & activity (Theme R) — config-service's access report and sign-in security:
 *
 *  - People & roles: every principal the role directory (ACTOR_ROLE), the sign-in users or any service's audit trail
 *    knows — the roles it holds, its kind (person / service / AI agent), last sign-in, failed sign-ins in the lockout
 *    window, whether the account is locked, and its acts per service in the window. A service whose trail cannot be
 *    read is NOT STATED, so a count is never shown as complete when it is not.
 *  - Sign-in lockouts: the accounts locked after repeated failures; an access administrator unlocks one with a reason
 *    (never their own account).
 *  - Sign-in events: success, failure, lockout, unlock and logout, with source address and browser — never a
 *    password or token.
 *  - API clients: the registered third-party clients (API_CLIENT master), their scopes, tier, expiry and state.
 *
 * Reading needs access-report-read (ACCESS_ADMIN / COMPLIANCE / CRO); nothing here changes a figure of record.
 */
import { useState } from "react";
import { accessSecurity } from "../api";
import { useApp } from "../app-context";
import {
  Card, DataTable, GateButton, KeyValue, Notice, PageHeader, Select, StatusChip, Tabs, humanizeKey, plainText,
  useAction, useAsync,
} from "../ui";

const TABS = [
  { key: "people", label: "People & roles" }, { key: "lockouts", label: "Sign-in lockouts" },
  { key: "events", label: "Sign-in events" }, { key: "clients", label: "API clients" },
];
const WINDOWS = [{ code: "7", label: "Last 7 days" }, { code: "30", label: "Last 30 days" },
  { code: "90", label: "Last 90 days" }, { code: "365", label: "Last 365 days" }];

const when = (v: unknown) => (v ? String(v).replace("T", " ").replace(/\.\d+Z$/, "Z") : "");

export default function AccessReport() {
  const [tab, setTab] = useState("people");
  return (
    <div className="stack" data-access-report>
      <PageHeader lanes={["human", "det"]} context="config" />
      <Tabs tabs={TABS} active={tab} onChange={setTab} />
      {tab === "people" && <PeopleTab />}
      {tab === "lockouts" && <LockoutsTab />}
      {tab === "events" && <EventsTab />}
      {tab === "clients" && <ClientsTab />}
    </div>
  );
}

function PeopleTab() {
  const { actor } = useApp();
  const [days, setDays] = useState("30");
  const report = useAsync<any>(() => accessSecurity.report(Number(days), actor), [days, actor]);
  const d = report.data;
  const sources = (d?.sources ?? []) as any[];
  // A source's outcome is its `state` (READ / NOT_STATED); `read` only names what was read (always set), so it never
  // says whether the trail was read.
  const unread = sources.filter((s) => s.state !== "READ");
  return (
    <>
      <Card title="Who holds which roles, and what they did"
        sub="Roles come from the role directory; sign-ins from the sign-in log; acts from each service's audit trail."
        right={<Select ariaLabel="Activity window" value={days} onChange={setDays} options={WINDOWS} />}>
        {report.error && <Notice kind="err" title="Couldn't read the access report">{report.error}</Notice>}
        {d && (
          <KeyValue items={[
            ["As of", when(d.asOf)],
            ["Principals", d.principals],
            ["Locked accounts", d.lockedAccounts],
            ["Activity", d.activityComplete ? "Every service's trail was read"
              : `Not complete — ${unread.length} service${unread.length === 1 ? "" : "s"} could not be read`],
          ]} />
        )}
        {unread.length > 0 && (
          <Notice kind="warn" title="Some activity is not stated">
            {unread.map((s) => `${s.service}: ${plainText(s.reason ?? "not read")}`).join(" · ")}
          </Notice>
        )}
        <DataTable id="access-report-people" rows={(d?.rows ?? []) as any[]} loading={report.loading}
          rowKey={(r: any) => String(r.actor)} columns={[
            { key: "actor", header: "Principal", nowrap: true },
            { key: "displayName", header: "Name", render: (r: any) => r.displayName ?? "" },
            { key: "principalKind", header: "Kind", render: (r: any) => r.principalKind ? humanizeKey(r.principalKind) : "Not stated" },
            { key: "roles", header: "Roles", render: (r: any) => ((r.roles ?? []) as string[]).map(humanizeKey).join(", ") || "None" },
            { key: "inDirectory", header: "In directory", render: (r: any) => (r.inDirectory ? "Yes" : "No") },
            { key: "canSignIn", header: "Can sign in", render: (r: any) => (r.canSignIn ? "Yes" : "No") },
            { key: "lastLoginAt", header: "Last sign-in", render: (r: any) => r.lastLoginAt ? when(r.lastLoginAt) : "No sign-in recorded" },
            { key: "failedSignInsInWindow", header: "Failed sign-ins", align: "right" },
            { key: "locked", header: "Account", render: (r: any) => <StatusChip status={r.locked ? "LOCKED" : "ACTIVE"} /> },
            { key: "acts", header: "Acts", align: "right",
              render: (r: any) => r.acts == null ? "Not stated" : `${r.acts}${r.actsComplete ? "" : " (incomplete)"}` },
            { key: "lastActAt", header: "Last act", render: (r: any) => when(r.lastActAt) },
          ]} />
      </Card>
    </>
  );
}

function LockoutsTab() {
  const { actor, roles } = useApp();
  // login-unlock is ACCESS_ADMIN only (ProtectedAction.LOGIN_UNLOCK); the server decides, this only explains.
  const isAccessAdmin = (roles ?? []).includes("ACCESS_ADMIN");
  const act = useAction();
  const list = useAsync<any>(() => accessSecurity.lockouts(actor), [actor]);
  const rows = ((list.data?.lockouts ?? []) as any[]);
  const unlock = (r: any) => act.run((i) => accessSecurity.unlock(r.username, String(i?.reason ?? "").trim(), actor), {
    confirm: { title: `Unlock ${r.username}`, confirmLabel: "Unlock",
      body: "The account can sign in again and its failure count is reset. The unlock is recorded with your name and reason.",
      fields: [{ name: "reason", label: "Reason", kind: "textarea", required: true,
        hint: "e.g. the person confirmed by phone that the failed attempts were theirs" }] },
    success: `${r.username} unlocked`, reload: list.reload,
  });
  const policy = list.data?.policy;
  return (
    <Card title="Sign-in lockouts" sub="An account locks after repeated failed sign-ins within the governed window.">
      {list.error && <Notice kind="err" title="Couldn't read the lockouts">{list.error}</Notice>}
      {policy && (
        <KeyValue items={[
          ["Locks after", `${policy.maxFailures} failed sign-ins within ${policy.windowMinutes} minutes`],
          ["Unlock", policy.autoUnlockMinutes ? `automatically after ${policy.autoUnlockMinutes} minutes, or by an access administrator` : "by an access administrator only"],
          ["Longest session", `${Math.round(Number(policy.maxSessionSeconds) / 3600 * 10) / 10} hours`],
          ["Policy", plainText(policy.source ?? "")],
        ]} />
      )}
      <DataTable id="access-lockouts" rows={rows} loading={list.loading} rowKey={(r: any) => String(r.username)} columns={[
        { key: "username", header: "Username", nowrap: true },
        { key: "locked", header: "State", render: (r: any) => <StatusChip status={r.locked ? "LOCKED" : "ACTIVE"} /> },
        { key: "failureCount", header: "Failures", align: "right" },
        { key: "lockedAt", header: "Locked at", render: (r: any) => when(r.lockedAt) },
        { key: "unlockedBy", header: "Last unlocked by", render: (r: any) => r.unlockedBy ?? "" },
        { key: "unlock", header: "", render: (r: any) => r.locked ? (
          <GateButton size="sm" allowed={isAccessAdmin && r.username !== actor}
            reason={!isAccessAdmin ? "Only an access administrator (ACCESS_ADMIN role) unlocks an account"
              : r.username === actor ? "You cannot unlock your own account; another access administrator does" : null}
            busy={act.busy} consequence="the account can sign in again; the unlock is on the sign-in log and the audit trail"
            nextOwner="the account holder signs in" onClick={() => unlock(r)}>Unlock</GateButton>
        ) : null },
      ]} />
    </Card>
  );
}

function EventsTab() {
  const { actor } = useApp();
  const list = useAsync<any[]>(() => accessSecurity.loginEvents(actor, 200), [actor]);
  return (
    <Card title="Sign-in events" sub="Newest first. No password, token or client secret is ever recorded.">
      {list.error && <Notice kind="err" title="Couldn't read the sign-in events">{list.error}</Notice>}
      <DataTable id="access-login-events" rows={list.data ?? []} loading={list.loading} rowKey={(r: any) => String(r.id)} columns={[
        { key: "occurredAt", header: "When", nowrap: true, render: (r: any) => when(r.occurredAt) },
        { key: "eventType", header: "Event", render: (r: any) => <StatusChip status={r.eventType} label={humanizeKey(r.eventType ?? "")} /> },
        { key: "username", header: "Username", render: (r: any) => r.username ?? r.clientId ?? "" },
        { key: "actorKey", header: "Principal", render: (r: any) => r.actorKey ?? "" },
        { key: "reason", header: "Reason", render: (r: any) => r.reason ? humanizeKey(r.reason) : "" },
        { key: "sourceAddress", header: "Source address", render: (r: any) => r.sourceAddress ?? "Not stated" },
        { key: "userAgent", header: "Browser / client", render: (r: any) => r.userAgent ?? "Not stated" },
      ]} />
    </Card>
  );
}

function ClientsTab() {
  const { actor } = useApp();
  const list = useAsync<any>(() => accessSecurity.apiClients(actor), [actor]);
  const rows = ((list.data?.clients ?? []) as any[]);
  return (
    <Card title="API clients" sub="Third-party clients registered on the API_CLIENT master (maker-checker). A client is a service principal: it can never act as a person.">
      {list.error && <Notice kind="err" title="Couldn't read the API clients">{list.error}</Notice>}
      <DataTable id="access-api-clients" rows={rows} loading={list.loading} rowKey={(r: any) => String(r.clientId)} columns={[
        { key: "clientId", header: "Client", nowrap: true },
        { key: "name", header: "Name", render: (r: any) => r.name ?? "" },
        { key: "owner", header: "Owner", render: (r: any) => r.owner ?? "" },
        { key: "state", header: "State", render: (r: any) => <StatusChip status={r.state} /> },
        { key: "rateTier", header: "Rate tier", render: (r: any) => humanizeKey(r.rateTier ?? "") },
        { key: "scopes", header: "Scopes", render: (r: any) => ((r.scopes ?? []) as string[]).join(" · ") },
        { key: "expiresAt", header: "Expires", render: (r: any) => when(r.expiresAt) },
        { key: "secretIssuedAt", header: "Secret issued", render: (r: any) => r.secretIssuedAt ? when(r.secretIssuedAt) : "Not issued" },
      ]} />
    </Card>
  );
}
