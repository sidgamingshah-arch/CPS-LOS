/**
 * Deal Workspace: "Received via <channel>" (Theme I + H.7) — shown only for an application a sales channel delivered.
 * The channel's reference, the documents it sent and whether each was accepted, any cross-channel duplicate, and every
 * instant-decision request the channel made: the outcome recorded internally, the latency against the policy's budget
 * and exactly what the channel was shown. An automated outcome carries its DETERMINISTIC · POLICY provenance (reused
 * from the Eligibility card), never an AI badge. Read-only: person-only reads under channel-intake-review.
 */
import { channelIntake, decision } from "../api";
import { useApp } from "../app-context";
import { Card, DataTable, KeyValue, Notice, StatusChip, humanize, plainText, useAsync } from "../ui";
import { useCodes } from "../code-values";
import { term } from "../nomenclature";
import { AutoDecisionProvenance } from "./EligibilityCard";

const when = (v: unknown) => (v ? String(v).replace("T", " ").replace(/\.\d+Z$/, "Z") : "");

export function ChannelReceivedCard({ reference, sourceChannel }: { reference: string; sourceChannel?: string | null }) {
  const { actor } = useApp();
  const channels = useCodes("CHANNEL");
  const verdict = useAsync<any>(() => (sourceChannel ? channelIntake.verdict(reference, actor) : Promise.resolve(null)),
    [reference, sourceChannel, actor]);
  const record = useAsync<any>(() => (sourceChannel ? channelIntake.record(reference, actor) : Promise.resolve(null)),
    [reference, sourceChannel, actor]);
  const history = useAsync<any[]>(() => (sourceChannel ? decision.history(reference) : Promise.resolve([])),
    [reference, sourceChannel]);
  if (!sourceChannel || sourceChannel === "BRANCH") return null;
  const label = channels.find((x) => x.code === sourceChannel)?.label || humanize(sourceChannel);
  const v = verdict.data;
  const docs = (v?.documents ?? []) as any[];
  const dups = (v?.crossChannelDuplicates ?? []) as any[];
  const requests = (record.data?.requests ?? []) as any[];
  const decided = (history.data ?? []).find((d: any) => d?.decisionMode === "AUTOMATED"
    && requests.some((r) => r.decisionId === d.id));
  return (
    <Card title={`${term("Received via")} ${label}`} sub="Delivered by the channel's registered client through the canonical intake.">
      {verdict.error && <Notice kind="err" title="Couldn't read the intake">{verdict.error}</Notice>}
      {v && (
        <KeyValue items={[
          [term("Channel reference"), v.externalRef],
          [term("Received"), when(v.receivedAt)],
          [term("Documents required"), ((v.missing ?? []) as string[]).length
            ? `Missing: ${(v.missing as string[]).map(humanize).join(", ")}` : "Complete"],
          [term("Instant decision"), v.instantDecision
            ? `On — budget ${v.decisionLatencyBudgetMs} ms` : "Off for this channel"],
        ]} />
      )}
      {dups.length > 0 && (
        <Notice kind="warn" title="The same customer came in through another channel">
          {dups.map((d) => [d.applicationRef, d.sourceChannel && humanize(d.sourceChannel)].filter(Boolean).join(" · ")).join("; ")}
        </Notice>
      )}
      {docs.length > 0 && (
        <DataTable id="channel-received-docs" rows={docs} rowKey={(d: any) => String(d.documentId)}
          columns={[
            { key: "documentId", header: "Document", render: (d: any) => `#${d.documentId}` },
            { key: "declaredType", header: "Declared type", render: (d: any) => humanize(d.declaredType) },
            { key: "status", header: "Accepted", render: (d: any) => <StatusChip status={d.verdict} />, value: (d: any) => d.verdict ?? "" },
          ]} />
      )}
      {decided && <AutoDecisionProvenance d={decided} />}
      {record.error && <Notice kind="err" title="Couldn't read the channel's decision requests">{record.error}</Notice>}
      {requests.length > 0 && (
        <DataTable id="channel-decisions" rows={requests} rowKey={(r: any) => String(r.id)}
          initialSort={{ key: "receivedAt", dir: "desc" }}
          columns={[
            { key: "receivedAt", header: "Asked", nowrap: true, render: (r: any) => when(r.receivedAt) },
            { key: "internalOutcome", header: "Outcome (internal)", render: (r: any) => <StatusChip status={r.internalOutcome} />,
              value: (r: any) => r.internalOutcome ?? "" },
            { key: "why", header: "Why", sortable: false,
              render: (r: any) => {
                const items = [...((r.missingItems ?? []) as string[]).map(humanize), ...((r.referReasons ?? []) as string[]).map((x) => plainText(x))];
                return items.length ? items.join("; ") : (r.refusal ? plainText(r.refusal) : <span className="muted">None</span>);
              },
              value: (r: any) => [...(r.missingItems ?? []), ...(r.referReasons ?? [])].join("; ") },
            { key: "latencyMs", header: "Latency", align: "right", nowrap: true,
              render: (r: any) => `${r.latencyMs} ms of ${r.budgetMs} ms${r.withinBudget ? "" : " — over budget"}`,
              value: (r: any) => r.latencyMs ?? 0 },
            { key: "channelStatus", header: "The channel was shown", render: (r: any) => <StatusChip status={r.channelStatus} />,
              value: (r: any) => r.channelStatus ?? "" },
            { key: "replayed", header: "Replayed", render: (r: any) => (r.replayed ? "Yes" : "No") },
          ]} />
      )}
    </Card>
  );
}
