import { useState } from "react";
import { coi, fmt } from "../api";
import { useApp } from "../app-context";
import { authorityLabel } from "../authz";
import {
  AsyncState, Button, Card, DataTable, Field, HumanBadge, KeyValue, NavLink, Notice, PageHeader, RefusalNotice,
  RequireDeal, Select, StatusChip, useAction, useAsync,
} from "../ui";

/**
 * Conflict-of-interest (COI) attestations. A named human records their OWN declaration against a
 * subject (the deal) — NONE, DECLARED_MANAGED or CONFLICTED. The attester is the verified
 * signed-in identity (never typed), and the role is one the identity actually holds. When a
 * jurisdiction's DOA_MATRIX pack sets require_coi_attestation the decision workflow uses these
 * to gate a decision / committee vote (a CONFLICTED attester is recorded but can never
 * self-approve their own conflict away). AI never attests.
 */
// No CODE_VALUE domain exists for COI declarations (backend follow-up: seed CODE_VALUE COI_DECLARATION).
const DECLARATIONS = [
  { code: "NONE", label: "None — no conflict" },
  { code: "DECLARED_MANAGED", label: "Declared · managed" },
  { code: "CONFLICTED", label: "Conflicted" },
];
const declLabel = (c: string) => DECLARATIONS.find((d) => d.code === c)?.label ?? c;

export default function Coi() {
  return (
    <div className="grid">
      <PageHeader context="deal" lanes={["human"]}
        actions={
          <>
            <NavLink to="committee" kind="chip">Committee Room →</NavLink>
            <NavLink to="cockpit" kind="chip">Decision Cockpit →</NavLink>
          </>
        } />
      <RequireDeal title="Pick the deal you are attesting against">
        {(ref) => <CoiBody reference={ref} />}
      </RequireDeal>
    </div>
  );
}

function CoiBody({ reference }: { reference: string }) {
  const { actor, roles } = useApp();
  const list = useAsync<any[]>(() => coi.list(reference), [reference]);
  const { run, busy, refusal, refusalKind } = useAction();
  const [role, setRole] = useState("");
  const [declaration, setDeclaration] = useState("");
  const [note, setNote] = useState("");
  const roleOptions = roles.map((r) => ({ code: r, label: authorityLabel(r) }));

  const attest = () => run(
    () => coi.attest({ subjectType: "application", subjectRef: reference, role: role || undefined, declaration, note: note.trim() || undefined }, actor),
    {
      confirm: {
        title: "Record your conflict-of-interest declaration",
        confirmLabel: "Attest",
        body: (
          <KeyValue items={[
            ["Deal", <span className="ref">{reference}</span>],
            ["Attester", <span className="ref">{actor}</span>],
            ["Role", role ? authorityLabel(role) : "—"],
            ["Declaration", declLabel(declaration)],
            ...(note.trim() ? [["Note", note.trim()] as [string, string]] : []),
          ]} />
        ),
      },
      success: `Declaration recorded: ${declLabel(declaration)}`,
      reload: list.reload,
      onDone: () => { setNote(""); setDeclaration(""); },
    },
  );

  return (
    <>
      <Card title="Record my attestation" right={<HumanBadge label="NAMED HUMAN DECIDES" />}>
        <div className="form-grid">
          <Field label="Attester" hint="The verified signed-in identity records its own declaration">
            <span className="ref">Signed in as {actor}</span>
          </Field>
          <Field label="Role" hint={roles.length ? "One of the roles you hold" : "No role is resolved for your identity"}>
            <Select value={role} onChange={setRole} options={roleOptions} placeholder="Select your role" disabled={roles.length === 0} />
          </Field>
          <Field label="Declaration" required>
            <Select value={declaration} onChange={setDeclaration} options={DECLARATIONS} placeholder="Select a declaration" autoSingle={false} />
          </Field>
          <Field label="Note">
            <input value={note} placeholder="Optional context" onChange={(e) => setNote(e.target.value)} />
          </Field>
        </div>
        <div className="row mt-8">
          <Button onClick={attest} busy={busy} disabled={!declaration}>Attest</Button>
        </div>
        {declaration === "CONFLICTED" && (
          <Notice kind="warn">A CONFLICTED declaration is recorded for the trail — it does <b>not</b> clear you to decide.</Notice>
        )}
        {refusal && <RefusalNotice message={refusal} kind={refusalKind ?? undefined} />}
      </Card>

      <Card title="Attestations for this deal">
        <AsyncState q={list} what="attestations" notFoundIsEmpty isEmpty={(r) => r.length === 0}
          empty={{ title: "No attestations recorded yet", sub: "Declarations recorded above appear here." }}>
          {(rows) => (
            <DataTable id="coi-attestations" rows={rows} rowKey={(r: any) => String(r.id)}
              initialSort={{ key: "at", dir: "desc" }}
              columns={[
                { key: "coiRef", header: "Ref", nowrap: true, render: (r: any) => <span className="ref">{r.coiRef}</span> },
                { key: "actor", header: "Attester", render: (r: any) => <span className="ref">{r.actor}</span> },
                { key: "attesterRole", header: "Role", render: (r: any) => (r.attesterRole ? authorityLabel(r.attesterRole) : "—") },
                { key: "declaration", header: "Declaration", render: (r: any) => (
                  // A declaration is the attester's own statement; NONE / MANAGED / CONFLICTED map to ok / warn / bad.
                  <StatusChip status={r.declaration} label={declLabel(r.declaration).toUpperCase()}
                    tone={r.declaration === "CONFLICTED" ? "bad" : r.declaration === "DECLARED_MANAGED" ? "warn" : "ok"} />
                ) },
                { key: "status", header: "Status", render: (r: any) => <StatusChip status={r.status} /> },
                { key: "note", header: "Note", render: (r: any) => r.note || "—" },
                { key: "at", header: "When", nowrap: true, value: (r: any) => r.at ?? "", render: (r: any) => fmt.dateTime(r.at) },
              ]} />
          )}
        </AsyncState>
      </Card>
    </>
  );
}
