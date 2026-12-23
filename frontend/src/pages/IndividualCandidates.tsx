/**
 * People already named elsewhere (Theme P week 4, absorption) — the counterparty's profile key persons, its PROMOTER
 * shareholders, the PERSON nodes of its UBO graph and the person guarantors on its deals, read from
 * GET /counterparty/api/individuals/candidates.
 *
 * A candidate is never a person: absorbing it LINKS a person who is already registered (one identity, one record) in
 * the role the source allows, through the ordinary link rule. Nothing here registers a person or edits the profile, the
 * UBO graph or a deal. A candidate the bank decides is not a person to register is dismissed with a reason, and can be
 * reopened with one. A source that could not be read is shown as not stated, never as "no candidates".
 */
import { useState } from "react";
import { individuals } from "../api";
import { useApp } from "../app-context";
import {
  Button, Card, CodeSelect, DataTable, DegradedNotice, Field, GateButton, Notice, RefusalNotice, Select, StatusChip,
  useAction, useAsync, type Col, type Tone,
} from "../ui";

const MAINTAIN_ROLES = ["RM", "RM_HEAD", "ANALYST", "CREDIT_OPS", "COMPLIANCE"];
const SOURCE_WORDS: Record<string, string> = {
  PROFILE_KEY_PERSON: "Borrower profile · key person",
  PROFILE_SHAREHOLDER: "Borrower profile · PROMOTER shareholder",
  UBO_NODE: "UBO graph · PERSON node",
  DEAL_GUARANTOR: "Deal structure · guarantor",
};
const ROLE_WORDS: Record<string, string> = { KEY_PERSON: "Key person", UBO: "Beneficial owner (UBO)", GUARANTOR: "Guarantor" };

function stateTone(s?: string): Tone {
  return s === "LINKED" ? "ok" : s === "DISMISSED" ? "neutral" : "warn";
}

function AbsorbForm({ cpId, cand, onDone }: { cpId: number; cand: any; onDone: () => void }) {
  const { actor } = useApp();
  const { run, busy, refusal } = useAction();
  const roles: string[] = cand.allowedRoles ?? [];
  const [ref, setRef] = useState("");
  const [role, setRole] = useState<string>(cand.suggestedRole && roles.includes(cand.suggestedRole) ? cand.suggestedRole : roles[0] ?? "");
  const [designation, setDesignation] = useState<string>(cand.suggestedDesignation ?? "");
  // a UBO_NODE candidate carries its own node; a PROMOTER holder absorbed as UBO names the PERSON node of the graph
  const [nodeKey, setNodeKey] = useState<string>("");
  const needsNode = role === "UBO" && !cand.uboNodeKey;
  const submit = () => run(() => individuals.absorb({
    counterpartyId: cpId, sourceKind: cand.sourceKind, sourceKey: cand.sourceKey, individualRef: ref.trim(), role,
    designation: role === "KEY_PERSON" ? designation : undefined,
    uboNodeKey: role === "UBO" ? (cand.uboNodeKey ?? (nodeKey.trim() || undefined)) : undefined,
    applicationRef: cand.applicationRef ?? undefined,
  }, actor), { success: (r: any) => `${r.individualRef} linked as ${(ROLE_WORDS[r.role] ?? r.role).toLowerCase()}`, conflict: (m: string) => m, onDone });
  return (
    <div className="stack individual-absorb">
      <div className="form-grid">
        <Field label="Person reference" required hint="Register the person first (one identity, one record), then link IND-… here">
          <input value={ref} onChange={(e) => setRef(e.target.value)} />
        </Field>
        <Field label="Role" required>
          <Select value={role} onChange={setRole} options={roles.map((r) => ({ code: r, label: ROLE_WORDS[r] ?? r }))} />
        </Field>
        {needsNode && (
          <Field label="UBO graph node" required hint="The PERSON node's key in the counterparty's current UBO graph">
            <input value={nodeKey} onChange={(e) => setNodeKey(e.target.value)} />
          </Field>
        )}
        {role === "KEY_PERSON" && (
          <Field label="Designation" required>
            <CodeSelect domain="PERSON_TYPE" value={designation} onChange={setDesignation} placeholder="Choose…"
              filter={(code) => code !== "BENEFICIAL_OWNER"} applyMasterDefault={false} />
          </Field>
        )}
      </div>
      {cand.mayBeEntity && <Notice kind="info" title="This holder may be an entity">Absorb it only when the holder is a natural person.</Notice>}
      <div className="row">
        <Button busy={busy} disabled={!ref.trim() || !role || (role === "KEY_PERSON" && !designation) || (needsNode && !nodeKey.trim())} onClick={submit}>Link person</Button>
      </div>
      {refusal && <RefusalNotice message={refusal} />}
    </div>
  );
}

export default function IndividualCandidates({ cpId, onLinked, readCount = 0 }:
  { cpId: number; onLinked: () => void; readCount?: number }) {
  const { actor, roles } = useApp();
  // readCount: the panel bumps it whenever a person is linked or a role ended elsewhere, so the list is read again
  const list = useAsync<any>(() => individuals.candidates(cpId, actor), [cpId, actor, readCount]);
  const { run, busy, refusal } = useAction();
  const [open, setOpen] = useState<string | null>(null);
  const mayMaintain = (roles ?? []).some((r) => MAINTAIN_ROLES.includes(r));
  const reason = "A person holding individual-maintain (RM, RM head, analyst, credit ops, compliance) decides candidates";
  if (list.errorStatus === 403) return null;
  const rows: any[] = list.data?.candidates ?? [];
  const unread: any[] = (list.data?.sources ?? []).filter((s: any) => s.state !== "READ");

  const decide = (c: any, verb: "dismiss" | "reopen") => run((input) => {
    const body = { counterpartyId: cpId, sourceKind: c.sourceKind, sourceKey: c.sourceKey, reason: String(input?.reason ?? "") };
    return verb === "dismiss" ? individuals.dismissCandidate(body, actor) : individuals.reopenCandidate(body, actor);
  }, {
    confirm: { title: verb === "dismiss" ? `Dismiss ${c.name}` : `Reopen ${c.name}`, confirmLabel: verb === "dismiss" ? "Dismiss" : "Reopen",
      body: verb === "dismiss" ? "The candidate stays listed as dismissed, with who, when and why." : "The candidate becomes open again.",
      fields: [{ name: "reason", label: "Reason", kind: "textarea", required: true }] },
    success: verb === "dismiss" ? "Candidate dismissed" : "Candidate reopened", conflict: (m: string) => m, reload: list.reload,
  });

  const cols: Col<any>[] = [
    { key: "name", header: "Named as" },
    { key: "sourceKind", header: "Source", render: (c) => <span className="stack"><span>{SOURCE_WORDS[c.sourceKind] ?? c.sourceKind}</span>
      {c.detail && <span className="muted small">{c.detail}</span>}</span> },
    // ui-contract: allow tone-override — a candidate's state words are not in the shared status vocabulary
    { key: "state", header: "State", render: (c) => <span className="stack"><StatusChip status={c.state} label={c.state} tone={stateTone(c.state)} />
      {c.state === "LINKED" && <span className="muted small">{c.individualRef} · {ROLE_WORDS[c.role] ?? c.role}{c.roleActive === false ? " (role ended)" : ""}</span>}
      {c.state === "DISMISSED" && <span className="muted small">{c.decidedBy}: {c.reason}</span>}</span> },
    { key: "act", header: "", sortable: false, filterable: false, csv: false, render: (c) => (
      <span className="row">
        {c.state === "OPEN" && <GateButton size="sm" allowed={mayMaintain} reason={reason}
          onClick={() => setOpen(open === c.sourceKey ? null : c.sourceKey)}>Link a person</GateButton>}
        {c.state === "OPEN" && <GateButton size="sm" kind="ghost" allowed={mayMaintain} reason={reason} busy={busy}
          consequence="the candidate is kept as dismissed, with the reason" onClick={() => decide(c, "dismiss")}>Dismiss</GateButton>}
        {c.state === "DISMISSED" && <GateButton size="sm" kind="ghost" allowed={mayMaintain} reason={reason} busy={busy}
          consequence="the candidate is open again" onClick={() => decide(c, "reopen")}>Reopen</GateButton>}
      </span>) },
  ];
  const selected = rows.find((c) => c.sourceKey === open && c.state === "OPEN");

  return (
    <Card title="People named elsewhere" sub="Key persons, PROMOTER holders, UBO graph persons and deal guarantors not yet in the register">
      <div className="stack">
        {list.error && <DegradedNotice source="Candidates" error={list.error}>the people other screens name are not shown</DegradedNotice>}
        {unread.map((s: any) => (
          <DegradedNotice key={s.sourceKind} source={SOURCE_WORDS[s.sourceKind] ?? s.sourceKind} error={s.reason}>
            its candidates are not stated</DegradedNotice>))}
        <DataTable id={`cp-candidates-${cpId}`} rows={rows} loading={list.loading} rowKey={(c: any) => c.sourceKey} columns={cols} minimal />
        {selected && <AbsorbForm key={selected.sourceKey} cpId={cpId} cand={selected}
          onDone={() => { setOpen(null); onLinked(); }} />}
        {refusal && <RefusalNotice message={refusal} />}
      </div>
    </Card>
  );
}
