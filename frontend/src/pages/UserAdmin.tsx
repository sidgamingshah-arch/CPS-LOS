/**
 * User Administration (U4 lane d) — joiner, mover and leaver as one governed act over a person's role record, their
 * reporting line and their built-in sign-in:
 *
 *  - People: every person the role directory holds (service and AI principals stay in Master Data), their roles, org
 *    unit, supervisor, sign-in state and any pending change. An access administrator proposes a New joiner, a Move or
 *    a Leaver with a reason; nobody proposes a change about themselves.
 *  - Changes: every proposal with its before / after. A different access administrator approves or rejects it; the
 *    proposer may withdraw it. A leaver's (or an RM-removing move's) readiness lists the work the person still holds,
 *    each section with the service it was read from; the server refuses the approval while any of it blocks.
 *  - A joiner's approval answers a one-time initial password, shown once in a dialog and dropped when it closes.
 *
 * Reading needs access-report-read; proposing user-admin-propose; approving user-admin-approve. The server decides
 * every rule; this screen only explains them before the click. Nothing here is AI output.
 */
import { useState } from "react";
import { fmt, userAdmin } from "../api";
import { useApp } from "../app-context";
import {
  Button, Card, DataTable, GateButton, KeyValue, Modal, Notice, PageHeader, StatusChip, Tabs, ValueView, humanizeKey,
  plainText, useAction, useAsync, type RunOpts,
} from "../ui";

const TABS = [{ key: "people", label: "People" }, { key: "changes", label: "Changes" }];
const when = (v: unknown) => (v ? fmt.dateTime(String(v)) : "");
const list = (v: unknown) => ((v as string[] | undefined) ?? []).map(humanizeKey).join(", ") || "None";

/**
 * The server's own sentence for a 409 / 400 (LEAVER_BLOCKED, ROLE_STILL_EXERCISED, USER_CHANGE_STALE, …), kept until
 * the next act succeeds and shown in the Refused notice — never the generic "Already decided" copy.
 */
function useServerSentence() {
  const [said, setSaid] = useState<string | null>(null);
  const wrap = <T,>(o: RunOpts<T>): RunOpts<T> => ({
    ...o,
    conflict: (m: string) => m,
    onError: (e: any) => { setSaid(e?.status === 409 || e?.status === 400 ? String(e?.message ?? "") : null); o.onError?.(e); },
    onDone: (r: T) => { setSaid(null); o.onDone?.(r); },
  });
  return { said, wrap };
}

export default function UserAdmin() {
  const [tab, setTab] = useState("people");
  const [credential, setCredential] = useState<any | null>(null);
  return (
    <div className="stack" data-user-admin>
      <PageHeader lanes={["human", "det"]} context="config" />
      <Tabs tabs={TABS} active={tab} onChange={setTab} />
      {tab === "people" && <PeopleTab />}
      {tab === "changes" && <ChangesTab onCredential={setCredential} />}
      {credential && <CredentialDialog credential={credential} onClose={() => setCredential(null)} />}
    </div>
  );
}

function useGates() {
  const { actor, roles } = useApp();
  const isAdmin = (roles ?? []).includes("ACCESS_ADMIN");
  return { actor, isAdmin, notAdmin: "Only an access administrator proposes or decides a change to a person's access." };
}

function PeopleTab() {
  const { actor, isAdmin, notAdmin } = useGates();
  const act = useAction();
  const { said, wrap } = useServerSentence();
  const people = useAsync<any>(() => userAdmin.people(actor), [actor]);
  const voc = useAsync<any>(() => userAdmin.vocabulary(actor), [actor]);
  const v = voc.data;
  const rows = ((people.data?.people ?? []) as any[]);
  const roleHint = v ? `Separate roles with commas. Roles: ${((v.roles ?? []) as string[]).join(", ")}` : "Separate roles with commas.";
  const parseRoles = (s: unknown) => String(s ?? "").split(",").map((x) => x.trim().toUpperCase()).filter(Boolean);
  const checkRoles = (s: string | boolean) => {
    const rs = parseRoles(s);
    if (!rs.length) return "Name at least one role";
    const bad = rs.filter((r) => !((v?.roles ?? []) as string[]).includes(r));
    return bad.length ? `Not a role a person may hold: ${bad.join(", ")}` : null;
  };
  const unitOptions = [{ code: "", label: "No org unit" },
    ...((v?.orgUnits ?? []) as any[]).map((u) => ({ code: u.code, label: `${u.name ?? u.code} (${u.code})` }))];
  const supOptions = [{ code: "", label: "No supervisor" },
    ...((v?.supervisors ?? []) as any[]).map((s) => ({ code: s.actorKey, label: `${s.displayName} (${s.actorKey})` }))];
  const reasonField = { name: "reason", label: "Reason", kind: "textarea" as const, required: true,
    hint: "At least 10 characters: why the person's access changes",
    validate: (x: string | boolean) => (String(x ?? "").trim().length < 10 ? "At least 10 characters" : null) };

  const join = () => act.run((i) => userAdmin.propose({
    kind: "JOINER", actorKey: String(i?.actorKey ?? "").trim(), displayName: String(i?.displayName ?? "").trim(),
    roles: parseRoles(i?.roles), login: !!i?.login, reason: String(i?.reason ?? "").trim(),
    ...(i?.orgUnit ? { orgUnit: String(i.orgUnit) } : {}),
    ...(i?.supervisor ? { hierarchy: { supervisor: String(i.supervisor) } } : {}),
  }, actor), wrap({
    confirm: { title: "Propose a new joiner", confirmLabel: "Propose",
      body: "The change waits for a second access administrator. On approval the person's roles are written and, with "
        + "a sign-in, a one-time initial password is shown to the approver.",
      fields: [
        { name: "actorKey", label: "User key", required: true, hint: "Lower case letters, digits, '.', '_' or '-'; 3 to 80 characters" },
        { name: "displayName", label: "Display name", required: true },
        { name: "roles", label: "Roles", required: true, hint: roleHint, validate: checkRoles },
        { name: "orgUnit", label: "Org unit", kind: "select", options: unitOptions },
        { name: "supervisor", label: "Supervisor", kind: "select", options: supOptions },
        { name: "login", label: "Give the person a built-in sign-in", kind: "checkbox", initial: true },
        reasonField,
      ] },
    success: (r: any) => `Change ${r.changeRef} proposed`, reload: people.reload,
  }));
  const move = (p: any) => act.run((i) => {
    const body: Record<string, unknown> = { kind: "MOVER", actorKey: p.actorKey, reason: String(i?.reason ?? "").trim() };
    const rs = parseRoles(i?.roles);
    if (rs.join(",") !== ((p.roles ?? []) as string[]).join(",")) body.roles = rs;
    if (String(i?.displayName ?? "").trim() !== String(p.displayName ?? "")) body.displayName = String(i?.displayName ?? "").trim();
    if (String(i?.orgUnit ?? "") !== String(p.orgUnit ?? "")) body.orgUnit = i?.orgUnit ? String(i.orgUnit) : null;
    // A mover never clears a supervisor (the server refuses hierarchy: null): "Unchanged" sends nothing.
    if (i?.supervisor && String(i.supervisor) !== String(p.supervisor ?? "")) body.hierarchy = { supervisor: String(i.supervisor) };
    return userAdmin.propose(body, actor);
  }, wrap({
    confirm: { title: `Move ${p.actorKey}`, confirmLabel: "Propose",
      body: "Only what you change is proposed. A move that takes RM away waits until the person's book and transfers are moved.",
      fields: [
        { name: "displayName", label: "Display name", initial: String(p.displayName ?? "") },
        { name: "roles", label: "Roles", required: true, hint: roleHint, validate: checkRoles,
          initial: ((p.roles ?? []) as string[]).join(", ") },
        { name: "orgUnit", label: "Org unit", kind: "select", options: unitOptions, initial: String(p.orgUnit ?? "") },
        { name: "supervisor", label: "Supervisor", kind: "select", initial: "",
          options: [{ code: "", label: `Unchanged (${p.supervisor ? String(p.supervisor) : "no supervisor"})` },
            ...supOptions.filter((o) => o.code && o.code !== String(p.supervisor ?? ""))] },
        reasonField,
      ] },
    success: (r: any) => `Change ${r.changeRef} proposed`, reload: people.reload,
  }));
  const leave = (p: any) => act.run((i) => userAdmin.propose({ kind: "LEAVER", actorKey: p.actorKey,
    reason: String(i?.reason ?? "").trim() }, actor), wrap({
    confirm: { title: `${p.actorKey} leaves`, confirmLabel: "Propose", tone: "danger",
      body: "On approval every role is removed, the sign-in is disabled and every registered session ends. The approval "
        + "is refused while the person still holds work (their book, open tasks, reports, pools, API clients, pending approvals).",
      fields: [reasonField] },
    success: (r: any) => `Change ${r.changeRef} proposed`, reload: people.reload,
  }));
  const blockedFor = (p: any) => !isAdmin ? notAdmin
    : p.actorKey === actor ? "Nobody changes their own access."
      : p.pendingChange ? `Change ${p.pendingChange.changeRef} is already pending for this person.` : null;
  const loginChip = (p: any) => {
    if (p.status === "LEFT") return <StatusChip status="LEFT" />;
    const s = p.loginState as string;
    return <StatusChip status={s === "NONE" ? "NO_LOGIN" : s} label={s === "NONE" ? "No login" : undefined} />;
  };
  return (
    <Card title="People and their access"
      sub="Persons from the role directory. A change is proposed by one access administrator and approved by another."
      right={<GateButton allowed={isAdmin && !!v} reason={!isAdmin ? notAdmin : null} onClick={join}
        consequence="a proposed joiner; nothing is granted until a second person approves"
        nextOwner="Another access administrator">New joiner</GateButton>}>
      {people.error && <Notice kind="err" title="Couldn't read the people">{people.error}</Notice>}
      {voc.error && <Notice kind="warn" title="Couldn't read the roles, units and supervisors">{voc.error}</Notice>}
      {people.data && (
        <KeyValue items={[
          ["People", people.data.count],
          ["Access administrators", `${people.data.accessAdmins} (at least ${people.data.minAccessAdmins} are kept)`],
          ["Sign-ins", people.data.builtInLogins ? "Built-in, managed by this act" : "Owned by the identity provider"],
        ]} />
      )}
      {(act.refusal || said) && <Notice kind="err" title="Refused"><span data-refused>{act.refusal ?? said}</span></Notice>}
      <DataTable id="user-admin-people" rows={rows} loading={people.loading} rowKey={(r: any) => String(r.actorKey)}
        columns={[
          { key: "actorKey", header: "User key", nowrap: true },
          { key: "displayName", header: "Name", render: (r: any) => r.displayName ?? "" },
          { key: "roles", header: "Roles", render: (r: any) => list(r.roles) },
          { key: "orgUnit", header: "Org unit", render: (r: any) => r.orgUnit ?? "Not stated" },
          { key: "supervisor", header: "Supervisor", render: (r: any) => r.supervisor ?? "Not stated" },
          { key: "loginState", header: "Sign-in", render: loginChip },
          { key: "pendingChange", header: "Pending change",
            render: (r: any) => r.pendingChange ? `${humanizeKey(r.pendingChange.kind)} ${r.pendingChange.changeRef}` : "None" },
          { key: "act", header: "", render: (r: any) => r.status === "LEFT" ? null : (
            <span className="row-actions">
              <GateButton kind="ghost" allowed={!blockedFor(r) && !!v} reason={blockedFor(r)} onClick={() => move(r)}
                consequence="a proposed move; nothing changes until a second person approves">Move</GateButton>
              <GateButton kind="danger" allowed={!blockedFor(r)} reason={blockedFor(r)} onClick={() => leave(r)}
                consequence="a proposed leaver; roles and sign-in stay until a second person approves">Leaver</GateButton>
            </span>
          ) },
        ] } />
    </Card>
  );
}

function ChangesTab({ onCredential }: { onCredential: (c: any) => void }) {
  const { actor, isAdmin, notAdmin } = useGates();
  const act = useAction();
  const { said, wrap } = useServerSentence();
  const [selected, setSelected] = useState<string | null>(null);
  const changes = useAsync<any[]>(() => userAdmin.changes(actor), [actor]);
  const detail = useAsync<any>(() => (selected ? userAdmin.change(selected, actor) : Promise.resolve(null)), [selected, actor]);
  const c = detail.data;
  const reload = () => { changes.reload(); detail.reload(); };
  const decideBlock = (ch: any) => !isAdmin ? notAdmin
    : ch.proposedBy === actor ? "You proposed this change: a different access administrator decides it."
      : ch.actorKey === actor ? "This change is about you: nobody decides a change to their own access." : null;
  const approve = (ch: any) => act.run((i) => userAdmin.approve(ch.changeRef, String(i?.comment ?? "").trim(), actor), wrap({
    confirm: { title: `Approve change ${ch.changeRef}`, confirmLabel: "Approve",
      body: ch.kind === "JOINER" && ch.proposed?.login
        ? "The person's records are written and a one-time initial password is shown to you, once. Hand it over in person."
        : "The person's records are written as proposed.",
      fields: [{ name: "comment", label: "Comment", kind: "textarea" }] },
    success: `Change ${ch.changeRef} applied`, reload,
    onDone: (r: any) => { if (r?.credential) onCredential(r.credential); },
  }));
  const reject = (ch: any) => act.run((i) => userAdmin.reject(ch.changeRef, String(i?.comment ?? "").trim(), actor), wrap({
    confirm: { title: `Reject change ${ch.changeRef}`, confirmLabel: "Reject", body: "Nothing changes for the person.",
      fields: [{ name: "comment", label: "Comment", kind: "textarea", required: true,
        validate: (x) => (String(x ?? "").trim().length < 10 ? "At least 10 characters" : null) }] },
    success: `Change ${ch.changeRef} rejected`, reload,
  }));
  const withdraw = (ch: any) => act.run((i) => userAdmin.withdraw(ch.changeRef, String(i?.reason ?? "").trim(), actor), wrap({
    confirm: { title: `Withdraw change ${ch.changeRef}`, confirmLabel: "Withdraw", body: "Nothing changes for the person.",
      fields: [{ name: "reason", label: "Reason", kind: "textarea", required: true,
        validate: (x) => (String(x ?? "").trim().length < 10 ? "At least 10 characters" : null) }] },
    success: `Change ${ch.changeRef} withdrawn`, reload,
  }));
  const after = c?.proposed ?? {};
  const before = c?.before ?? {};
  return (
    <>
      <Card title="Changes" sub="Every joiner, mover and leaver proposal, newest first. Select one to see it.">
        {changes.error && <Notice kind="err" title="Couldn't read the changes">{changes.error}</Notice>}
        <DataTable id="user-admin-changes" rows={(changes.data ?? []) as any[]} loading={changes.loading}
          rowKey={(r: any) => String(r.changeRef)} onRowClick={(r: any) => setSelected(String(r.changeRef))}
          columns={[
            { key: "changeRef", header: "Change", nowrap: true },
            { key: "kind", header: "Kind", render: (r: any) => humanizeKey(r.kind) },
            { key: "actorKey", header: "Person" },
            { key: "status", header: "Status", render: (r: any) => <StatusChip status={r.status} /> },
            { key: "proposedBy", header: "Proposed by" },
            { key: "proposedAt", header: "Proposed", render: (r: any) => when(r.proposedAt) },
            { key: "decidedBy", header: "Decided by", render: (r: any) => r.decidedBy ?? "" },
          ] } />
      </Card>
      {selected && (
        <Card title={`Change ${selected}`} sub={c ? `${humanizeKey(c.kind)} of ${c.actorKey} — ${plainText(c.reason ?? "")}` : undefined}>
          {detail.error && <Notice kind="err" title="Couldn't read the change">{detail.error}</Notice>}
          {(act.refusal || said) && <Notice kind="err" title="Refused"><span data-refused>{act.refusal ?? said}</span></Notice>}
          {c && (
            <>
              <KeyValue items={[
                ["Status", <StatusChip key="s" status={c.status} />],
                ["Proposed by", `${c.proposedBy} at ${when(c.proposedAt)}`],
                ["Decided by", c.decidedBy ? `${c.decidedBy} at ${when(c.decidedAt)}` : "Not decided"],
                ["Roles before", list(before.roles)],
                ["Roles after", c.kind === "LEAVER" ? "None (leaver)" : list(after.roles)],
                ["Display name", `${before.displayName ?? "Not stated"} → ${after.displayName ?? "Not stated"}`],
                ["Org unit", `${before.orgUnit ?? "Not stated"} → ${after.orgUnit ?? "Not stated"}`],
                ["Supervisor", `${before.hierarchy?.supervisor ?? "Not stated"} → ${after.hierarchy?.supervisor ?? "Not stated"}`],
                ["Built-in sign-in", c.kind === "JOINER" ? (after.login ? "Yes" : "No") : "Unchanged"],
                ["Limits", <ValueView key="l" value={c.limits} />],
              ]} />
              {c.readiness && <Readiness r={c.readiness} />}
              {c.status === "PENDING" && (
                <div className="row-actions mt-12">
                  <GateButton allowed={!decideBlock(c)} reason={decideBlock(c)} onClick={() => approve(c)}
                    consequence="the person's new access records, as proposed" nextOwner="The person signs in with their new access">Approve</GateButton>
                  <GateButton kind="ghost" allowed={!decideBlock(c)} reason={decideBlock(c)} onClick={() => reject(c)}
                    consequence="the rejection; nothing changes for the person">Reject</GateButton>
                  <GateButton kind="ghost" allowed={c.proposedBy === actor}
                    reason={c.proposedBy === actor ? null : "Only the proposer withdraws a change."} onClick={() => withdraw(c)}
                    consequence="the withdrawal; nothing changes for the person">Withdraw</GateButton>
                </div>
              )}
              {c.decidedOn && <Card title="Decided on"><ValueView value={c.decidedOn} /></Card>}
            </>
          )}
        </Card>
      )}
    </>
  );
}

function Readiness({ r }: { r: any }) {
  const sections = (r.sections ?? []) as any[];
  return (
    <div className="mt-12" data-leaver-readiness>
      <Notice kind={r.ready ? "ok" : "warn"} title={r.ready ? "Nothing blocks this change" : "This change is blocked"}>
        {r.ready ? "Every section was read and holds nothing that blocks." : "Move each blocking item with the act it names, then approve again."}
      </Notice>
      <DataTable id="user-admin-readiness" rows={sections} rowKey={(s: any) => String(s.key)} columns={[
        { key: "key", header: "Section", render: (s: any) => humanizeKey(s.key) },
        { key: "source", header: "Read from" },
        { key: "status", header: "State", render: (s: any) => s.status === "READ"
          ? <StatusChip status="READ" /> : <StatusChip status="NOT_STATED" label="Not stated" title={plainText(s.reason ?? "")} /> },
        { key: "items", header: "Items", render: (s: any) => ((s.items ?? []) as any[]).length === 0
          ? (s.status === "READ" ? "None" : plainText(s.reason ?? "Not stated"))
          : ((s.items ?? []) as any[]).map((i) => `${i.ref}: ${plainText(i.text)}${i.blocking ? "" : " (not blocking)"}`).join(" · ") },
        { key: "remedy", header: "How it is moved", render: (s: any) => plainText(s.remedy ?? "") },
      ] } />
    </div>
  );
}

function CredentialDialog({ credential, onClose }: { credential: any; onClose: () => void }) {
  const [copied, setCopied] = useState(false);
  const copy = async () => {
    try { await navigator.clipboard.writeText(String(credential.initialPassword ?? "")); setCopied(true); } catch { setCopied(false); }
  };
  return (
    <Modal title="One-time initial password" onClose={onClose} dismissable={false}
      sub="Shown once, to you. Hand it to the person in person. Once you close this it is not shown again: a lost one needs a new change.">
      <div data-one-time-credential>
        <KeyValue items={[
          ["User name", credential.username],
          ["Initial password", <span key="p" className="mono" data-initial-password>{credential.initialPassword}</span>],
          ["Expires if unused", when(credential.expiresAt)],
        ]} />
        <p className="small">{plainText(credential.note ?? "")}</p>
        <div className="row-actions mt-12">
          <Button kind="ghost" onClick={copy}>{copied ? "Copied" : "Copy"}</Button>
          <Button onClick={onClose}>I have handed it over</Button>
        </div>
      </div>
    </Modal>
  );
}
