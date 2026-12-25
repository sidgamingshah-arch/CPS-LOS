/**
 * Channel intake register (Theme I) — every application a sales channel (online journey, partner, API consumer)
 * delivered through the canonical intake, newest first: the channel and its reference, the application and its
 * status, the counterparty it resolved to (an existing obligor, or a NEW prospect with no RM of record), possible
 * name-only duplicates, the intake's negative-list check and warnings, the documents and their acceptance, and whether a
 * bank person has adopted the prospect.
 *
 * One gate: "Adopt as maker". A person holding originate reviews the channel's prospect and adopts it with a reason;
 * the adopter becomes the maker, so a DIFFERENT person approves the obligor (the server enforces both). Nothing here
 * approves, routes or decides, and nothing sets an RM of record — ownership moves only through the transfer handshake.
 *
 * U3a: a card states whether the bank's own application page (the first-party channel PORTAL) is open, and why not;
 * a PORTAL row carries "Self-asserted identity" — every identifier on it is the applicant's own statement.
 *
 * Reading needs channel-intake-review (RM, RM head, credit ops, credit officer, head of credit, compliance).
 */
import { channelIntake, fmt } from "../api";
import { useApp } from "../app-context";
import {
  AsyncState, Card, DataTable, GateButton, KeyValue, PageHeader, SourceBadge, StatusChip, SubjectLink, humanize, plainText,
  useAction, useAsync,
} from "../ui";
import { mayOriginate } from "../role-scope";
import { useCodes } from "../code-values";
import { term } from "../nomenclature";

/**
 * The intake's negative-list check as the register states it: HIT or CLEAR from a boolean or a string state, and null
 * (read "Not stated") when the field is absent or names no result — an unread check is never shown as clear.
 */
function negativeCheckState(r: any): "HIT" | "CLEAR" | null {
  const v = r?.negativeCheckHit !== undefined ? r.negativeCheckHit : r?.negativeCheck;
  if (v === true) return "HIT";
  if (v === false) return "CLEAR";
  const s = typeof v === "string" ? v.trim().toUpperCase() : "";
  return s === "HIT" ? "HIT" : s === "CLEAR" ? "CLEAR" : null;
}

/** A register warning's code ("CHANNEL_DUPLICATE: counterparty … already has …" → "CHANNEL_DUPLICATE"). */
const warningCode = (w: unknown) => String(w ?? "").split(":")[0].trim();
const warningsOf = (r: any) => ((r?.warnings ?? []) as unknown[]).map(String).filter((w) => w.trim());

/**
 * What the Adoption column says. The server reports NOT_APPLICABLE for every counterparty that is not (or no longer)
 * a PROSPECT, so a channel prospect adopted and then promoted would read as an existing obligor. "Existing …" is said
 * only when THIS intake resolved to a counterparty the bank already held (matchKind IDENTIFIER or
 * CHANNEL_CUSTOMER_REF); an intake that created the prospect reads ADOPTED once someone adopted it, whatever the state.
 */
function adoptionView(r: any): { status: string | null; text?: string; title?: string } {
  if (r.adoptionState === "NOT_STATED") return { status: null, text: term("Not stated"), title: plainText(r.notStated ?? "") };
  if (r.adoptionState === "NOT_APPLICABLE") {
    if (r.matchKind === "IDENTIFIER" || r.matchKind === "CHANNEL_CUSTOMER_REF") {
      return { status: null, text: r.recordType === "OBLIGOR" ? "Existing obligor" : "Existing counterparty" };
    }
    return r.adoptedBy ? { status: "ADOPTED" } : { status: null, text: "Not applicable" };
  }
  if (r.adoptedBy) return { status: "ADOPTED" };
  return { status: r.adoptionState ?? null, text: r.adoptionState ? undefined : term("Not stated") };
}

export default function ChannelIntake() {
  const ctx = useApp();
  const act = useAction();
  const channels = useCodes("CHANNEL");
  const list = useAsync<any[]>(() => channelIntake.register(ctx.actor), [ctx.actor]);
  const posture = useAsync<any>(() => channelIntake.portalPosture(ctx.actor), [ctx.actor]);
  const rows = (list.data ?? []) as any[];
  const canAdopt = mayOriginate(ctx.roles);
  const channelLabel = (code?: string | null) =>
    code ? (channels.find((x) => x.code === code)?.label || humanize(code)) : term("Not stated");

  const adopt = (r: any) => act.run((i) => channelIntake.adopt(Number(r.counterpartyId), String(i?.reason ?? "").trim(), ctx.actor), {
    confirm: {
      title: `Adopt ${r.counterpartyName ?? r.counterpartyRef}`, confirmLabel: "Adopt as maker",
      // The intake's negative-list result and its warnings are repeated here: the adopter becomes the maker of record.
      body: "You become the maker of this channel prospect. A different person approves it as an obligor; the adoption sets no RM of record."
        + (negativeCheckState(r) === "HIT"
          ? " The intake's negative-list check is a HIT: the prospect cannot be approved as an obligor while it stands."
          : negativeCheckState(r) === null ? " The intake's negative-list check is not stated." : "")
        + (warningsOf(r).length ? ` Warnings: ${warningsOf(r).map((w) => humanize(warningCode(w))).join(", ")}.` : ""),
      fields: [{ name: "reason", label: term("Reason"), kind: "textarea", required: true,
        hint: "e.g. KYC pack and identifiers reviewed against the channel's documents" }],
    },
    success: "Prospect adopted", reload: list.reload,
  });

  return (
    <div className="stack" data-channel-intake>
      <PageHeader lanes={["human", "det"]} context="config" />
      {/* A reader refused the posture (403) is refused the register too: its one refusal notice says so. */}
      {posture.errorStatus !== 403 && <Card title={term("The bank's application page")}
        sub="Applications a customer sends through the bank's own page (no sign-in) arrive on the PORTAL channel. Every identifier on them is the applicant's own statement.">
        <AsyncState q={posture} what="the application page's state">
          {(p: any) => (
            <div data-portal-posture>
              <KeyValue items={[
                ["Page", <StatusChip key="s" status={p.pageState} tone={p.pageState === "OPEN" ? "ok" : "neutral"} />],
                ["Why it is closed", p.closedReason ? plainText(p.closedReason) : <span className="muted">Not applicable</span>],
                ["Policy", humanize(p.policyState)],
                ["Channel code active", p.channelCodeActive ? "Yes" : "No"],
                ["Check question", `${humanize(p.captcha?.provider ?? "none")}${p.captcha?.required ? " (required)" : " (not available)"}`],
              ]} />
            </div>
          )}
        </AsyncState>
      </Card>}
      <Card title={term("Applications received from channels")}
        sub="Delivered by a registered channel client through the canonical intake. A new customer lands as a prospect with no RM of record. The channel reference and the documents' declared types are the channel's own statements.">
        {/* A refused read (403) is a RefusalNotice, an outage the service-unreachable copy; "No rows" only after a good read. */}
        <AsyncState q={list} what="the channel intake register">
          {() => (
            <DataTable id="channel-intake" rows={rows} loading={list.loading} rowKey={(r: any) => String(r.intakeId)}
              initialSort={{ key: "receivedAt", dir: "desc" }}
              columns={[
                { key: "receivedAt", header: "Received", nowrap: true, render: (r: any) => fmt.dateTime(r.receivedAt),
                  value: (r: any) => r.receivedAt ?? "" },
                // The source lane names the channel: what this row's channel reference and declared documents came from.
                { key: "channel", header: "Channel", render: (r: any) => r.channel ? <SourceBadge source={channelLabel(r.channel)} /> : term("Not stated"),
                  value: (r: any) => channelLabel(r.channel) },
                { key: "externalRef", header: "Channel reference", nowrap: true },
                { key: "applicationRef", header: "Application", nowrap: true,
                  render: (r: any) => r.applicationRef
                    ? <a href="#" onClick={(e) => { e.preventDefault(); ctx.openCase ? ctx.openCase(r.applicationRef) : ctx.nav("workspace", r.applicationRef); }}>
                      <span className="ref">{r.applicationRef}</span></a>
                    : "" },
                { key: "applicationStatus", header: "Status", render: (r: any) => r.applicationStatus ? <StatusChip status={r.applicationStatus} /> : term("Not stated"),
                  value: (r: any) => r.applicationStatus ?? "" },
                { key: "counterpartyName", header: "Counterparty",
                  render: (r: any) => r.counterpartyRef
                    ? <SubjectLink type="Counterparty" id={r.counterpartyRef} cp={r.counterpartyRef}
                      label={r.counterpartyName ?? r.counterpartyRef} title="Open the counterparty profile" />
                    : "" ,
                  value: (r: any) => r.counterpartyName ?? r.counterpartyRef ?? "" },
                { key: "matchKind", header: "Resolved as",
                  render: (r: any) => (
                    <>
                      {r.matchKind ? humanize(r.matchKind) : term("Not stated")}
                      {r.channel === "PORTAL" && <> <StatusChip status="SELF_ASSERTED" label="Self-asserted identity" tone="warn" /></>}
                    </>
                  ),
                  value: (r: any) => `${r.matchKind ?? ""}${r.channel === "PORTAL" ? " (self-asserted identity)" : ""}` },
                { key: "possibleDuplicates", header: "Possible duplicates",
                  render: (r: any) => ((r.possibleDuplicates ?? []) as string[]).join(", ") || <span className="muted">None</span>,
                  value: (r: any) => ((r.possibleDuplicates ?? []) as string[]).join(", ") },
                { key: "negativeCheckHit", header: "Negative check",
                  render: (r: any) => {
                    const n = negativeCheckState(r);
                    // A hit blocks obligor approval (bad); a clean check is ok; no stated result is never read as clear.
                    return n === "HIT" ? <StatusChip status="HIT" tone="bad" /> : n === "CLEAR" ? <StatusChip status="CLEAR" tone="ok" />
                      : <span className="muted">{term("Not stated")}</span>;
                  },
                  value: (r: any) => negativeCheckState(r) ?? "NOT_STATED" },
                { key: "warnings", header: "Warnings", sortable: false,
                  render: (r: any) => {
                    const w = warningsOf(r);
                    return w.length === 0 ? <span className="muted">None</span>
                      : <div data-intake-warnings>{w.map((x, i) => <div key={i} title={plainText(x)}>{humanize(warningCode(x))}</div>)}</div>;
                  },
                  value: (r: any) => warningsOf(r).map(warningCode).join(", ") },
                { key: "documents", header: "Documents",
                  render: (r: any) => {
                    // Counted on each document's live integrity state; what the channel was told at intake is
                    // named beside it when a person's disposition has moved it since.
                    const d = (r.documents ?? []) as any[];
                    if (d.length === 0) return <span className="muted">None</span>;
                    const ok = d.filter((x) => x.liveVerdict === "RECEIVED").length;
                    const told = d.filter((x) => x.verdict === "RECEIVED").length;
                    return ok === told ? `${ok} of ${d.length} accepted`
                      : `${ok} of ${d.length} accepted now (${told} when received)`;
                  },
                  value: (r: any) => ((r.documents ?? []) as any[]).length },
                { key: "adoptionState", header: "Adoption",
                  render: (r: any) => {
                    const a = adoptionView(r);
                    return a.status ? <StatusChip status={a.status} /> : <span className="muted" title={a.title || undefined}>{a.text}</span>;
                  },
                  value: (r: any) => adoptionView(r).status ?? adoptionView(r).text ?? "" },
                { key: "adoptedBy", header: "Adopted by", render: (r: any) => r.adoptedBy ?? "" },
                { key: "act", header: "", sortable: false, filterable: false, csv: false,
                  render: (r: any) => r.adoptionState === "AWAITING_ADOPTION" && !r.adoptedBy
                    ? <span onClick={(e) => e.stopPropagation()}>
                      <GateButton size="sm" allowed={canAdopt}
                        reason={canAdopt ? null : "Only an originating role (RM, RM head, analyst or credit ops) adopts a channel prospect"}
                        consequence="This records you as the maker of the prospect."
                        nextOwner="A different person approves it as an obligor."
                        onClick={() => adopt(r)}>Adopt as maker</GateButton>
                    </span>
                    : null },
              ]} />
          )}
        </AsyncState>
      </Card>
    </div>
  );
}
