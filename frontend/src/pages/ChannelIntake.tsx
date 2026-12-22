/**
 * Channel intake register (Theme I) — every application a sales channel (online journey, partner, API consumer)
 * delivered through the canonical intake, newest first: the channel and its reference, the application and its
 * status, the counterparty it resolved to (an existing obligor, or a NEW prospect with no RM of record), possible
 * name-only duplicates, the documents and their acceptance, and whether a bank person has adopted the prospect.
 *
 * One gate: "Adopt as maker". A person holding originate reviews the channel's prospect and adopts it with a reason;
 * the adopter becomes the maker, so a DIFFERENT person approves the obligor (the server enforces both). Nothing here
 * approves, routes or decides, and nothing sets an RM of record — ownership moves only through the transfer handshake.
 *
 * Reading needs channel-intake-review (RM, RM head, credit ops, credit officer, head of credit, compliance).
 */
import { channelIntake } from "../api";
import { useApp } from "../app-context";
import {
  Card, DataTable, GateButton, Notice, PageHeader, StatusChip, SubjectLink, humanize, plainText, useAction, useAsync,
} from "../ui";
import { mayOriginate } from "../role-scope";
import { useCodes } from "../code-values";
import { term } from "../nomenclature";

const when = (v: unknown) => (v ? String(v).replace("T", " ").replace(/\.\d+Z$/, "Z") : "");

export default function ChannelIntake() {
  const ctx = useApp();
  const act = useAction();
  const channels = useCodes("CHANNEL");
  const list = useAsync<any[]>(() => channelIntake.register(ctx.actor), [ctx.actor]);
  const rows = (list.data ?? []) as any[];
  const canAdopt = mayOriginate(ctx.roles);
  const channelLabel = (code?: string | null) =>
    code ? (channels.find((x) => x.code === code)?.label || humanize(code)) : term("Not stated");

  const adopt = (r: any) => act.run((i) => channelIntake.adopt(Number(r.counterpartyId), String(i?.reason ?? "").trim(), ctx.actor), {
    confirm: {
      title: `Adopt ${r.counterpartyName ?? r.counterpartyRef}`, confirmLabel: "Adopt as maker",
      body: "You become the maker of this channel prospect. A different person approves it as an obligor; the adoption sets no RM of record.",
      fields: [{ name: "reason", label: term("Reason"), kind: "textarea", required: true,
        hint: "e.g. KYC pack and identifiers reviewed against the channel's documents" }],
    },
    success: "Prospect adopted", reload: list.reload,
  });

  return (
    <div className="stack" data-channel-intake>
      <PageHeader lanes={["human", "det"]} context="config" />
      <Card title={term("Applications received from channels")}
        sub="Delivered by a registered channel client through the canonical intake. A new customer lands as a prospect with no RM of record.">
        {list.error && <Notice kind="err" title="Couldn't read the channel intake register">{list.error}</Notice>}
        <DataTable id="channel-intake" rows={rows} loading={list.loading} rowKey={(r: any) => String(r.intakeId)}
          initialSort={{ key: "receivedAt", dir: "desc" }}
          columns={[
            { key: "receivedAt", header: "Received", nowrap: true, render: (r: any) => when(r.receivedAt) },
            { key: "channel", header: "Channel", render: (r: any) => channelLabel(r.channel), value: (r: any) => channelLabel(r.channel) },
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
            { key: "matchKind", header: "Resolved as", render: (r: any) => r.matchKind ? humanize(r.matchKind) : term("Not stated") },
            { key: "possibleDuplicates", header: "Possible duplicates",
              render: (r: any) => ((r.possibleDuplicates ?? []) as string[]).join(", ") || <span className="muted">None</span>,
              value: (r: any) => ((r.possibleDuplicates ?? []) as string[]).join(", ") },
            { key: "documents", header: "Documents",
              render: (r: any) => {
                const d = (r.documents ?? []) as any[];
                const ok = d.filter((x) => x.verdict === "RECEIVED").length;
                return d.length === 0 ? <span className="muted">None</span> : `${ok} of ${d.length} accepted`;
              },
              value: (r: any) => ((r.documents ?? []) as any[]).length },
            { key: "adoptionState", header: "Adoption",
              render: (r: any) => r.adoptionState === "NOT_STATED"
                ? <span className="muted" title={plainText(r.notStated ?? "")}>{term("Not stated")}</span>
                : r.adoptionState === "NOT_APPLICABLE" ? <span className="muted">Existing obligor</span>
                  : <StatusChip status={r.adoptionState} />,
              value: (r: any) => r.adoptionState ?? "" },
            { key: "adoptedBy", header: "Adopted by", render: (r: any) => r.adoptedBy ?? "" },
            { key: "act", header: "", sortable: false, filterable: false, csv: false,
              render: (r: any) => r.adoptionState === "AWAITING_ADOPTION"
                ? <span onClick={(e) => e.stopPropagation()}>
                  <GateButton size="sm" allowed={canAdopt}
                    reason={canAdopt ? null : "Only an originating role (RM, RM head, analyst or credit ops) adopts a channel prospect"}
                    consequence="This records you as the maker of the prospect."
                    nextOwner="A different person approves it as an obligor."
                    onClick={() => adopt(r)}>Adopt as maker</GateButton>
                </span>
                : null },
          ]} />
      </Card>
    </div>
  );
}
