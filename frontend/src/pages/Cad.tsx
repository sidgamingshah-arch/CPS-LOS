import { useEffect, useMemo, useState, type ReactNode } from "react";
import { cad, fmt, mer, printing } from "../api";
import { useApp } from "../app-context";
import { sameActor, sodReason } from "../authz";
import { useCaseFrame } from "../case-frame-context";
import { isSanctioned } from "../case-rules";
import type { CaseStateResult } from "../case-state";
import { isSanctionedDeal, SANCTIONED_LABEL } from "../screens";
import {
  AsyncState, Button, Card, classifyRefusal, DataTable, DeterministicBadge, EmptyState, Fold, GateButton, HumanBadge, NavLink, Notice,
  PageHeader, RefusalNotice, RequireDeal, StatusChip, SubjectLink, DealInboxTabs, useAction, useAiCapability, useAsync,
  useDeal, useDeals, useFocus, type AskField, type AskSpec, type Tone,
} from "../ui";
import { CAD_DOC_CAP, CadDocAiOff, DocVerificationHistory, VerifyDocModal } from "./CadDocVerification";
import { ReleaseStatusBlock, releaseGatesUtilisation, releaseMeaning, releasePosture, useReleaseStatus } from "./LimitReleaseStatus";
import { cadCompleteConsequence, limitReleaseConsequence } from "./gate-consequence";

/**
 * CAD Checklist (contract §2.4: a record-deal screen). The header carries the deal; the body
 * shows that deal's CAD case (auto-selected when it has one) with Tabs "This deal | CAD inbox".
 * Comply / waive / deviation per item with the server's two-level SoD, complete, then the
 * limit-release trigger with explicit human attestations. Nothing here is pre-filled for the human.
 *
 * Inside the case frame (case navigation, docs/CASE-NAV-PLAN.md §6.1, unit U4) the deal IS the case: "+ Open
 * case" asks no Deal and names the case's deal instead, and is held (GateButton) while the case state STATES
 * that the credit decision of record does not sanction it. An unknown decision (reading / failed) leaves it
 * allowed — the browser never guesses a refusal. Outside a frame the page is exactly as before.
 */
export default function Cad() {
  const ctx = useApp();
  const { ref, deal } = useDeal();
  const frame = useCaseFrame();
  const { deals } = useDeals();
  const { run, busy } = useAction();
  const inbox = useAsync(() => cad.inbox(), []);
  const [tab, setTab] = useState<"deal" | "inbox">("deal");
  const [selected, setSelected] = useState<number | null>(null);
  const [pendingFocus, setPendingFocus] = useState<string | null>(null);
  const [focusMissing, setFocusMissing] = useState<string | null>(null);
  useFocus("case", (id) => { setPendingFocus(id); setFocusMissing(null); });

  const cases: any[] = useMemo(() => inbox.data ?? [], [inbox.data]);
  // The inbox (All open, contract §2.4): every case whose limit is not yet released.
  const openCases: any[] = useMemo(() => cases.filter(isOpenCad), [cases]);
  // Focus wins over auto-select (critic 12): a focused case of another deal moves the deal first.
  useEffect(() => {
    if (!pendingFocus || !inbox.data) return;
    const c = cases.find((x) => String(x.id) === pendingFocus);
    if (!c) { setFocusMissing(pendingFocus); setPendingFocus(null); return; }
    if (c.applicationRef && c.applicationRef !== ref) ctx.setDeal(c.applicationRef);
    setSelected(c.id);
    setTab("deal");
    setPendingFocus(null);
  }, [pendingFocus, inbox.data, cases, ref, ctx]);

  const sanctioned = useMemo(() => deals.filter(isSanctionedDeal), [deals]);
  // Framed: the case's own deal, never re-asked (contract §2.2); its counterparty name comes from the deal row.
  const caseRef = frame ? frame.ref : null;
  const caseCp: string | null = !caseRef ? null
    : deal?.reference === caseRef ? (deal?.counterpartyName ?? null) : (frame?.state?.deal?.counterpartyName ?? null);
  const openCase = (defaultRef?: string) => {
    const cpTypeField: AskField = {
      name: "cpType", label: "Case type", kind: "select", required: true,
      options: [{ code: "NEW", label: "New sanction" }, { code: "RENEWAL", label: "Renewal" }, { code: "AMENDMENT", label: "Amendment" }],
    };
    const spec: AskSpec = caseRef
      ? {
        title: "Open a CAD case",
        body: `Opens a CAD case for ${caseRef} · ${caseCp ?? "counterparty not stated"}: the post-approval documentation checklist from the CHECKLIST_MASTER.`,
        confirmLabel: "Open case",
        fields: [cpTypeField],
      }
      : {
        title: "Open a CAD case",
        body: "Opens the post-approval documentation checklist from the CHECKLIST_MASTER for one approved deal.",
        confirmLabel: "Open case",
        fields: [
          {
            name: "deal", label: "Deal", kind: "select", required: true,
            initial: defaultRef && sanctioned.some((d) => d.reference === defaultRef) ? defaultRef : "",
            options: sanctioned.map((d) => ({ code: d.reference, label: `${d.reference} · ${d.counterpartyName ?? "—"} · ${d.status}` })),
            hint: sanctioned.length === 0 ? "No approved deals yet — a CAD case opens only on an approved deal." : undefined,
          },
          cpTypeField,
        ],
      };
    return run(async (input) => {
      const dealRef = caseRef ?? String(input?.deal ?? "");
      const name = caseRef ? (caseCp ?? undefined) : sanctioned.find((x) => x.reference === dealRef)?.counterpartyName;
      return cad.initiate({ applicationRef: dealRef, counterpartyName: name, cpType: String(input?.cpType ?? "") }, ctx.actor);
    }, {
      confirm: spec,
      success: (r: any) => `CAD case opened for ${r?.cadCase?.applicationRef ?? "the deal"}`,
      onDone: (r: any) => {
        const id = r?.cadCase?.id;
        if (r?.cadCase?.applicationRef && r.cadCase.applicationRef !== ref) ctx.setDeal(r.cadCase.applicationRef);
        if (id != null) setSelected(id);
        setTab("deal");
        inbox.reload();
      },
    });
  };

  return (
    <div className="grid">
      <PageHeader lanes={["ai", "human", "det"]} aiCapability={CAD_DOC_CAP} context="deal"
        dealFilter={isSanctionedDeal} dealFilterLabel={SANCTIONED_LABEL}
        actions={frame
          ? <OpenCaseGate frameRef={frame.ref} cs={frame.state} busy={busy} onClick={() => openCase(ref)} />
          : <Button busy={busy} onClick={() => openCase(ref)}>+ Open case</Button>} />
      <DealInboxTabs inboxKey="inbox" active={tab} onChange={setTab} count={inbox.data ? openCases.length : null} />
      {focusMissing && <Notice kind="warn">Record {focusMissing} not found.</Notice>}
      {tab === "inbox" ? (
        <Card title="Open CAD cases" sub="Every case whose limit is not released yet. Click a case to open it on its deal.">
          <AsyncState q={inbox} what="the CAD inbox" isEmpty={(d) => (d ?? []).filter(isOpenCad).length === 0}
            empty={{ title: "No open CAD cases", sub: "Open a case on an approved deal with + Open case; released cases stay on their deal's This deal tab." }}>
            {(rows) => (
              <DataTable<any> id="cad-inbox" rows={rows.filter(isOpenCad)} rowKey={(c) => String(c.id)} initialSort={{ key: "id", dir: "desc" }}
                rowClassName={(c) => (c.id === selected ? "is-selected" : undefined)}
                onRowClick={(c) => { if (c.applicationRef) ctx.setDeal(c.applicationRef); setSelected(c.id); setTab("deal"); }}
                columns={[
                  { key: "applicationRef", header: "Deal", nowrap: true, render: (c) => <span className="ref">{c.applicationRef}</span> },
                  { key: "counterpartyName", header: "Counterparty", render: (c) => c.counterpartyName || "—" },
                  { key: "cpType", header: "Type" },
                  { key: "status", header: "Status", render: (c) => <CadStatus status={c.status} /> },
                  { key: "createdBy", header: "Opened by", render: (c) => c.createdBy ?? "—" },
                  { key: "createdAt", header: "Opened", nowrap: true, render: (c) => fmt.dateTime(c.createdAt) },
                ]} />
            )}
          </AsyncState>
        </Card>
      ) : (
        <RequireDeal filter={isSanctionedDeal} filterLabel={SANCTIONED_LABEL}>
          {(dealRef) => (
            <AsyncState q={inbox} what="CAD cases">
              {(all) => {
                const mine = (all ?? []).filter((c: any) => c.applicationRef === dealRef);
                const sel = mine.find((c: any) => c.id === selected) ?? (mine.length === 1 ? mine[0] : null);
                if (mine.length === 0) {
                  return (
                    <Card>
                      <EmptyState glyph="◰" title={`No CAD case for ${dealRef}`}
                        sub="Open the post-approval documentation checklist for this deal."
                        action={frame
                          ? <OpenCaseGate frameRef={frame.ref} cs={frame.state} kind="ghost" busy={busy} onClick={() => openCase(dealRef)} />
                          : <Button kind="ghost" busy={busy} onClick={() => openCase(dealRef)}>+ Open case</Button>} />
                    </Card>
                  );
                }
                return (
                  <>
                    {mine.length > 1 && (
                      <Card title="CAD cases on this deal">
                        <DataTable<any> id="cad-deal-cases" minimal rows={mine} rowKey={(c) => String(c.id)}
                          rowClassName={(c) => (sel?.id === c.id ? "is-selected" : undefined)} onRowClick={(c) => setSelected(c.id)}
                          columns={[
                            { key: "id", header: "Case", render: (c) => <span className="ref">#{c.id}</span> },
                            { key: "cpType", header: "Type" },
                            { key: "status", header: "Status", render: (c) => <CadStatus status={c.status} /> },
                            { key: "createdAt", header: "Opened", nowrap: true, render: (c) => fmt.dateTime(c.createdAt) },
                          ]} />
                      </Card>
                    )}
                    {sel
                      ? <CaseDetail key={sel.id} caseId={sel.id} onChange={inbox.reload} />
                      : <Card><EmptyState glyph="◧" title="Select a case" sub="This deal has more than one CAD case — pick one above." /></Card>}
                  </>
                );
              }}
            </AsyncState>
          )}
        </RequireDeal>
      )}
    </div>
  );
}

/**
 * "+ Open case" inside the case frame. Held only when the case state STATES that the credit decision of
 * record does not sanction the deal (none routed, pending, referred back or declined); a decision still being
 * read, or whose read failed, leaves it allowed — the server answers, the browser does not guess.
 * CadService.initiate itself checks only a named actor; the sanction is enforced at limit release
 * (CadService.limitRelease: "limits are released for disbursement only under an APPROVED sanction"), so the
 * reason says where it is enforced. Module navigation keeps its deal picker, which lists approved deals only.
 */
function OpenCaseGate({ frameRef, cs, kind, busy, onClick }: {
  frameRef: string; cs: CaseStateResult | null; kind?: "ghost"; busy: boolean; onClick: () => void;
}) {
  const own = cs && cs.ref === frameRef ? cs : null;
  const f = own ? own.facts.decision : null;
  // The sanction of record origination's lifecycle verdict states under a LATER round (#301): quoted, not re-derived.
  const standing = own ? own.state.standing : null;
  const word = (v: string | null | undefined) => String(v ?? "").replace(/_/g, " ").trim();
  const latest = f?.s === "ok"
    ? `#${f.v.id ?? "—"} reads ${word(f.v.status) || "not stated"}${f.v.outcome ? ` · ${word(f.v.outcome)}` : ""}` : null;
  const stated = f?.s === "none" ? "no credit decision is routed yet"
    : f?.s === "ok" && !isSanctioned(f.v) ? `its latest credit decision ${latest}` : null;
  const reason = !stated ? null
    : standing
      // A later round sits on a standing sanction: the deal IS sanctioned, but a CAD case binds the latest decision
      // only when that decision sanctions (CadService), and limit release waits for it — so the open waits too.
      ? `${frameRef}'s sanction of record, credit decision #${standing.decisionId} (${word(standing.status)}), stands — origination's lifecycle verdict — but its latest credit decision ${latest} is a later round. A CAD case binds to the latest decision only when that decision sanctions, and limit release waits for it, so open the case once that round is approved.`
      : `A CAD case opens only on an approved deal (the server checks the sanction at limit release): ${frameRef} is not sanctioned — ${stated}.`;
  return <GateButton kind={kind} allowed={!reason} reason={reason} busy={busy} onClick={onClick}>+ Open case</GateButton>;
}

const OPEN_STATUSES = ["CHECKLIST", "IN_PROGRESS", "DEVIATION"];
/** Open for the inbox: anything short of LIMIT_RELEASED (a COMPLETED case still awaits its release). */
function isOpenCad(c: any): boolean { return c?.status !== "LIMIT_RELEASED"; }
// CAD-case and checklist-item statuses the shared statusTone vocabulary does not list yet
// (foundation follow-up). Everything else falls through to statusTone.
const CAD_TONE: Record<string, Tone> = { CHECKLIST: "info", DEVIATION: "warn", LIMIT_RELEASED: "ok", NON_COMPLIED: "bad" };
function CadStatus({ status }: { status?: string }) {
  // tone override: CAD-local statuses missing from the shared vocabulary (see CAD_TONE)
  return <StatusChip status={status} tone={CAD_TONE[String(status ?? "")]} />;
}

/** A Fold only when there is something to fold: an empty list keeps its own one-line empty text in view. */
function FoldIf({ when, children, ...fold }: { when: boolean; children: ReactNode; label: string; count?: number; defaultOpen?: boolean }) {
  return when ? <Fold {...fold}>{children}</Fold> : <>{children}</>;
}

function CaseDetail({ caseId, onChange }: { caseId: number; onChange: () => void }) {
  const ctx = useApp();
  // Limits is counterparty-scoped: the link carries THIS deal's counterparty, never an earlier explicit cp.
  const { deal } = useDeal();
  const view = useAsync(() => cad.view(caseId), [caseId]);
  const { run, busy, refusal, refusalKind } = useAction();
  const aiOn = useAiCapability(CAD_DOC_CAP);
  const [verifying, setVerifying] = useState<any>(null);
  const [verKey, setVerKey] = useState(0);
  // The deal's real release posture (limit-service release-status), re-read with the case: whether
  // a release gates utilisation is fixed when the limit tree is built, not by this screen.
  const appRef: string | undefined = view.data?.cadCase?.applicationRef ?? undefined;
  const releaseQ = useReleaseStatus(appRef, [view.data]);
  const reload = () => { view.reload(); onChange(); };

  return (
    <AsyncState q={view} what={`CAD case #${caseId}`}>
      {(d) => {
        const c = d.cadCase ?? {};
        const items: any[] = d.items ?? [];
        const devs: any[] = d.deviations ?? [];
        const itemName = (id: number) => items.find((i) => i.id === id)?.description ?? `#${id}`;
        const comply = (it: any) => run((input) => cad.updateItem(it.id, {
          status: "COMPLIED", docRef: String(input?.docRef ?? "").trim(), comment: String(input?.comment ?? "").trim() || undefined,
        }, ctx.actor), {
          confirm: {
            title: "Mark complied", body: it.description, confirmLabel: "Mark complied",
            fields: [
              { name: "docRef", label: "Evidence reference (DMS)", required: true, hint: "The DMS reference of the document that satisfies this item." },
              { name: "comment", label: "Comment (optional)", kind: "textarea" },
            ],
          },
          success: "Item marked complied", reload,
        });
        const waive = (it: any) => run((input) => cad.raiseDeviation(it.id, {
          type: String(input?.type ?? ""), reason: String(input?.reason ?? "").trim(),
        }, ctx.actor), {
          confirm: {
            title: "Raise a waiver or deviation", body: it.description, confirmLabel: "Raise",
            fields: [
              { name: "type", label: "Type", kind: "select", required: true, options: [{ code: "WAIVER", label: "Waiver" }, { code: "DEVIATION", label: "Deviation" }] },
              { name: "reason", label: "Reason", kind: "textarea", required: true },
            ],
          },
          success: "Raised — it now needs two approvals by other people", reload,
        });
        const decide = (dv: any, approve: boolean) => run((input) => cad.decideDeviation(dv.id, {
          approve, comment: String(input?.note ?? "").trim() || undefined,
        }, ctx.actor), {
          confirm: approve
            ? {
              title: dv.status === "PENDING_L2" ? "Approve at level 2" : "Approve at level 1",
              body: `${dv.type} on “${itemName(dv.checklistItemId)}”: ${dv.reason}`,
              confirmLabel: "Approve", fields: [{ name: "note", label: "Note (optional)", kind: "textarea" }],
            }
            : {
              title: `Reject this ${String(dv.type ?? "").toLowerCase()}`, tone: "danger", confirmLabel: "Reject",
              body: `${dv.type} on “${itemName(dv.checklistItemId)}”: ${dv.reason}`,
              fields: [{ name: "note", label: "Reason", kind: "textarea", required: true }],
            },
          success: approve ? (dv.status === "PENDING_L2" ? "Approved — the item is waived" : "Level 1 approved — level 2 is next") : "Rejected",
          reload,
        });
        const complete = () => run(() => cad.complete(caseId, ctx.actor), {
          confirm: { title: "Complete the checklist?", body: "Every mandatory item must be complied or waived. The server refuses otherwise.", confirmLabel: "Complete checklist",
            ...cadCompleteConsequence() },
          success: "Checklist completed", reload,
        });
        // The dialog says what the release really does for THIS deal (release-status), never the
        // flat "makes the line utilisable": with release_required_for_utilisation off (the default)
        // the nodes were built ACTIVE and already pass utilisation validation.
        const posture = releasePosture(releaseQ.data, !!releaseQ.error);
        const gated = releaseGatesUtilisation(posture);
        const release = () => run((input) => cad.limitRelease(caseId, {
          processingFeeAmortised: input?.processingFeeAmortised === true,
          lienMarked: input?.lienMarked === true,
          cashMarginCaptured: input?.cashMarginCaptured === true,
          comment: String(input?.comment ?? "").trim(),
        }, ctx.actor), {
          confirm: {
            title: "Trigger the limit release", confirmLabel: "Trigger limit release",
            body: <>{releaseMeaning(releaseQ.data, !!releaseQ.error, releaseQ.error)} Tick each attestation yourself.</>,
            // The real posture (release required or not) from the release-status read — the ui.tsx default
            // ("the nodes become utilisable") is true only for a tree built SANCTIONED.
            ...limitReleaseConsequence(releaseQ.data, !!releaseQ.error),
            fields: [
              { name: "processingFeeAmortised", label: "Processing fee amortised", kind: "checkbox", required: true },
              { name: "lienMarked", label: "Lien marked", kind: "checkbox", required: true },
              { name: "cashMarginCaptured", label: "Cash margin captured (where the sanction requires one)", kind: "checkbox", required: true },
              { name: "comment", label: "Comment", kind: "textarea", required: true },
            ],
          },
          success: gated ? "Limit release triggered — the release status below is re-read from limit-service"
            : posture === "NOT_REQUIRED" ? "Limit release recorded for the audit trail — utilisation was not gated by it"
            : posture === "NO_TREE" ? "Limit release recorded — no limit tree is built for this deal yet"
            : "Limit release recorded — the release posture could not be read",
          reload,
        });
        // The proposal print read answers 404 when the deal has no credit proposal yet (18 of the
        // seeded CAD cases): that is a state, not an error body — say so in words. A 403 is a
        // governance refusal, toasted with its classified kind; anything else is its own message
        // (api.ts already reduced the body to its ApiError.message — never JSON or HTML).
        const printProposal = async () => {
          try {
            printing.openHtmlWindow(await printing.proposalHtml(c.applicationRef, ctx.actor), ctx.notify);
          } catch (e: any) {
            const msg = String(e?.message ?? "");
            if (e?.status === 404) {
              ctx.notify(`No credit proposal has been generated for this deal yet (${c.applicationRef}) — generate it on Credit Proposal first`, "err");
            } else if (e?.status === 403) {
              ctx.notify(msg || "Not authorised to render the credit proposal", classifyRefusal(msg));
            } else {
              ctx.notify(msg || "The credit proposal could not be rendered", "err");
            }
          }
        };
        const buildMer = () => run(() => mer.generateFromCad(caseId, ctx.actor, ctx.actor), {
          success: (r: any[]) => `Built ${r?.length ?? 0} monitoring item(s)`, reload,
        });
        return (
          <>
            <Card title={`Checklist · ${c.checklistKey ?? "—"}`}
              sub={`Case #${c.id} · ${c.cpType} · opened by ${c.createdBy ?? "—"}`}
              right={<div className="row gap-6"><DeterministicBadge label="CHECKLIST · FROM MASTER" /><CadStatus status={c.status} /></div>}>
              <div className="row print-actions">
                <span className="small muted">Deal <SubjectLink type="Application" id={c.applicationRef} deal={c.applicationRef} /></span>
                <Button kind="ghost" size="sm" onClick={() => { void printProposal(); }}>
                  Download credit proposal PDF
                </Button>
              </div>
              {/* Open while the checklist is being worked (or when it holds nothing); past it, the items are the record. */}
              <Fold label="Show the checklist items" count={items.length} defaultOpen={OPEN_STATUSES.includes(c.status) || items.length === 0}>
                <DataTable<any> id="cad-items" minimal={items.length <= 12} rows={items} rowKey={(it) => String(it.id)}
                  empty="The checklist master produced no items for this case."
                  columns={[
                    {
                      key: "description", header: "Item", render: (it) => (
                        <div>
                          <div>{it.description}</div>
                          <div className="small muted"><span className="ref">{it.code}</span>{it.docRef && <> · evidence <span className="ref">{it.docRef}</span></>}{it.updatedBy && <> · {it.updatedBy}</>}</div>
                        </div>
                      ),
                    },
                    {
                      key: "mandatory", header: "Required",
                      // tone override: MANDATORY is a requirement flag, not a workflow status
                      render: (it) => (it.mandatory ? <StatusChip status="MANDATORY" tone="info" /> : <StatusChip status="OPTIONAL" />),
                    },
                    { key: "status", header: "Status", render: (it) => <CadStatus status={it.status} /> },
                    {
                      key: "actions", header: "Actions", sortable: false, filterable: false, csv: false, render: (it) => (
                        <div className="btnrow">
                          {!["COMPLIED", "WAIVED"].includes(it.status) && OPEN_STATUSES.includes(c.status) && (
                            <>
                              <Button kind="subtle" size="sm" busy={busy} onClick={() => comply(it)}>Comply…</Button>
                              {it.status !== "DEVIATION" && <Button kind="subtle" size="sm" busy={busy} onClick={() => waive(it)}>Waive / deviate…</Button>}
                            </>
                          )}
                          <GateButton kind="ghost" size="sm" allowed={aiOn} reason={aiOn ? null : `AI capability ${CAD_DOC_CAP} is off`}
                            onClick={() => setVerifying(it)}>Verify document</GateButton>
                        </div>
                      ),
                    },
                  ]} />
              </Fold>
              {!aiOn && <div className="mt-8"><CadDocAiOff /></div>}
            </Card>

            <Card title="Waivers and deviations"
              sub="Each needs two approvals, enforced by the server: the approver differs from the raiser, and level 2 differs from level 1."
              right={<HumanBadge label="SoD · RAISER ≠ APPROVER" />}>
              <FoldIf when={devs.length > 0} label="Show the waivers and deviations" count={devs.length}
                defaultOpen={devs.some((dv) => String(dv.status ?? "").startsWith("PENDING"))}>
              <DataTable<any> id="cad-deviations" minimal={devs.length <= 12} rows={devs} rowKey={(dv) => String(dv.id)}
                empty="No waiver or deviation raised on this case."
                columns={[
                  { key: "createdAt", header: "Raised", nowrap: true, render: (dv) => fmt.dateTime(dv.createdAt) },
                  { key: "item", header: "Item", value: (dv) => itemName(dv.checklistItemId), render: (dv) => itemName(dv.checklistItemId) },
                  { key: "type", header: "Type" },
                  { key: "reason", header: "Reason" },
                  { key: "raisedBy", header: "Raised by", render: (dv) => dv.raisedBy ?? "—" },
                  { key: "approverL1", header: "Level 1", render: (dv) => dv.approverL1 ?? "—" },
                  { key: "status", header: "Status", render: (dv) => <StatusChip status={dv.status} /> },
                  {
                    key: "decide", header: "Decision", sortable: false, filterable: false, csv: false, render: (dv) => {
                      if (!String(dv.status ?? "").startsWith("PENDING")) return dv.decisionComment ? <span className="small muted">{dv.decisionComment}</span> : null;
                      // Name the rule the actor actually trips: the raiser at either level, else L1 at L2.
                      const sod = sodReason(ctx.actor, {
                        maker: dv.raisedBy, makerRole: "raiser",
                        checker: dv.status === "PENDING_L2" ? dv.approverL1 : null,
                        rule: dv.status === "PENDING_L2" && !sameActor(ctx.actor, dv.raisedBy) ? "L2 ≠ L1" : "RAISER ≠ APPROVER",
                      });
                      const rejSod = sodReason(ctx.actor, { maker: dv.raisedBy, makerRole: "raiser", rule: "RAISER ≠ APPROVER" });
                      return (
                        <div className="btnrow">
                          <GateButton size="sm" allowed={!sod} reason={sod} busy={busy} onClick={() => decide(dv, true)}>
                            {dv.status === "PENDING_L2" ? "Approve (L2)" : "Approve (L1)"}
                          </GateButton>
                          <GateButton size="sm" kind="danger" allowed={!rejSod} reason={sod ? null : rejSod} busy={busy} onClick={() => decide(dv, false)}>Reject</GateButton>
                        </div>
                      );
                    },
                  },
                ]} />
              </FoldIf>
            </Card>

            <Card title="Completion and limit release" sub="Every mandatory item must be complied or waived before completion."
              right={<HumanBadge label="HUMAN CONFIRMS" />}>
              <div className="btnrow">
                <Button busy={busy} onClick={complete} disabled={!OPEN_STATUSES.includes(c.status)}>Complete checklist</Button>
                {/* Held until the release posture is read, so the dialog never opens on a guess. */}
                <Button kind="ghost" busy={busy} disabled={c.status !== "COMPLETED" || (releaseQ.loading && !releaseQ.data)}
                  onClick={release}>Trigger limit release…</Button>
                <Button kind="ghost" busy={busy} disabled={!["COMPLETED", "LIMIT_RELEASED"].includes(c.status)} onClick={buildMer}>
                  Build monitoring register
                </Button>
              </div>
              {c.status === "LIMIT_RELEASED" && (
                // The case status is CAD's record; whether the nodes are usable is limit-service's
                // release status below — never asserted from the case status alone.
                <Notice kind="ok" title="CAD limit release recorded">
                  The CAD case is LIMIT_RELEASED. <NavLink to="limits" opts={deal?.counterpartyRef ? { cp: deal.counterpartyRef } : undefined} showDisabled>Open Limits →</NavLink>{" "}
                  <NavLink to="disbursement" showDisabled>Disbursement & CPs →</NavLink>
                </Notice>
              )}
              {c.applicationRef && (
                <div className="mt-8"><ReleaseStatusBlock reference={c.applicationRef} q={releaseQ} /></div>
              )}
              <div className="small muted mt-8">
                {gated
                  ? "On release a LIMIT_RELEASE_TRIGGER event feeds limit-service; this deal's SANCTIONED nodes are usable only once limit-service records them released (the status above)."
                  : "On release a LIMIT_RELEASE_TRIGGER event is recorded for the audit trail; utilisation of this deal is not gated by it (the status above)."}{" "}
                Building the monitoring register carries deferred documents and renewals (insurance, valuation, annual review) into{" "}
                <NavLink to="monitoring" showDisabled>Deferrals & Conditions (MER)</NavLink>.
              </div>
              {refusal && <RefusalNotice message={refusal} kind={refusalKind ?? undefined} />}
            </Card>

            <Card title="Document checks" sub="Advisory checks per checklist item; a human accepts or rejects each finding.">
              <Fold label="Show the document checks" forceOpen={verKey > 0}>
                <DocVerificationHistory caseId={caseId} items={items} reloadKey={verKey} />
              </Fold>
            </Card>

            {verifying && (
              <VerifyDocModal caseId={caseId} item={verifying} onClose={() => setVerifying(null)}
                onDone={() => setVerKey((k) => k + 1)} />
            )}
          </>
        );
      }}
    </AsyncState>
  );
}
