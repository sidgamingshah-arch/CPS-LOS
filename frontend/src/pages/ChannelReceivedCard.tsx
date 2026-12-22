/**
 * Deal Workspace: "Received via <channel>" (Theme I + H.7) — shown only for an application a sales channel delivered.
 * The channel's reference, the documents it sent and whether each was accepted, any cross-channel duplicate, and every
 * instant-decision request the channel made: the outcome recorded internally, the latency against the policy's budget
 * and exactly what the channel was shown. An automated outcome carries its DETERMINISTIC · POLICY provenance (reused
 * from the Eligibility card), never an AI badge. Read-only: person-only reads under channel-intake-review.
 */
import { channelIntake, decision, fmt } from "../api";
import { useApp } from "../app-context";
import { Card, DataTable, KeyValue, Notice, SourceBadge, StatusChip, ValueView, humanize, plainText, useAsync } from "../ui";
import { useCodes } from "../code-values";
import { mayReviewChannelIntake } from "../role-scope";
import { term } from "../nomenclature";
import { AutoDecisionProvenance } from "./EligibilityCard";

/** A recorded refusal in words (the row stores the code the channel was answered with). */
const refusalText = (code: string) => code === "CHANNEL_INSTANT_DECISION_OFF"
  ? "Instant decision was off for this channel" : plainText(humanize(code));

/** The projection a request recorded as shown to the channel (`channelView`): its status, documents and facts. */
const shownView = (r: any): any => (r?.channelView && typeof r.channelView === "object" && !Array.isArray(r.channelView)
  ? r.channelView : null);

/**
 * Exactly what the channel was shown for one request, from the recorded projection (never raw JSON): the status, the
 * documents it was asked for and the facts it was given (APPLICANT_VARS only, e.g. the customer reason text). A request
 * the channel was refused recorded no status: it reads as refused, never as the internal status beside it.
 */
function ChannelShown({ r }: { r: any }) {
  const view = shownView(r);
  if (!view) return <span className="muted">{term("Not stated")}</span>;
  if (!view.status) {
    return r.refusal
      ? <div data-channel-shown><StatusChip status="REFUSED" /><div className="small mt-4">No status: the request was refused</div></div>
      : <span className="muted">{term("Not stated")}</span>;
  }
  const docs = (view.documentsRequired ?? []) as string[];
  const facts = view.facts && typeof view.facts === "object" ? view.facts as Record<string, unknown> : {};
  return (
    <div data-channel-shown>
      <StatusChip status={view.status} />
      {docs.length > 0 && <div className="small mt-4">{term("Documents required")}: {docs.map(humanize).join(", ")}</div>}
      {Object.keys(facts).length > 0 && <div className="small mt-4"><ValueView value={facts} compact /></div>}
    </div>
  );
}
const shownText = (r: any) => {
  const view = shownView(r);
  if (!view) return "";
  if (!view.status) return r.refusal ? "REFUSED" : "";
  return plainText({ status: view.status, documentsRequired: view.documentsRequired, facts: view.facts });
};

export function ChannelReceivedCard({ reference, sourceChannel, sourceExternalRef }: {
  reference: string; sourceChannel?: string | null; sourceExternalRef?: string | null;
}) {
  const { actor, roles } = useApp();
  // Only an application the channel's intake delivered (it alone writes sourceExternalRef; a person's New-deal form may
  // name a channel but never a ref), and only for a reader holding channel-intake-review (the reads are person-only).
  const show = !!sourceChannel && !!sourceExternalRef && mayReviewChannelIntake(roles ?? []);
  const channels = useCodes("CHANNEL");
  const verdict = useAsync<any>(() => (show ? channelIntake.verdict(reference, actor) : Promise.resolve(null)),
    [reference, show, actor]);
  const record = useAsync<any>(() => (show ? channelIntake.record(reference, actor) : Promise.resolve(null)),
    [reference, show, actor]);
  const history = useAsync<any[]>(() => (show ? decision.history(reference) : Promise.resolve([])),
    [reference, show]);
  if (!show || !sourceChannel) return null;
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
          [term("Received"), fmt.dateTime(v.receivedAt)],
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
        <div className="mt-8" data-channel-declared>
          {/* The document types are the channel's declaration (source lane); "Accepted" is the bank's integrity check. */}
          <SourceBadge source={label} />
          <DataTable id="channel-received-docs" rows={docs} rowKey={(d: any) => String(d.documentId)}
            columns={[
              { key: "documentId", header: "Document", render: (d: any) => `#${d.documentId}` },
              { key: "declaredType", header: "Declared type (by the channel)", render: (d: any) => humanize(d.declaredType) },
              { key: "status", header: "Accepted", render: (d: any) => <StatusChip status={d.verdict} />, value: (d: any) => d.verdict ?? "" },
            ]} />
        </div>
      )}
      {decided && <AutoDecisionProvenance d={decided} />}
      {record.error && <Notice kind="err" title="Couldn't read the channel's decision requests">{record.error}</Notice>}
      {requests.length > 0 && (
        <DataTable id="channel-decisions" rows={requests} rowKey={(r: any) => String(r.id)}
          initialSort={{ key: "receivedAt", dir: "desc" }}
          columns={[
            { key: "receivedAt", header: "Asked", nowrap: true, render: (r: any) => fmt.dateTime(r.receivedAt) },
            { key: "internalOutcome", header: "Outcome (internal)", render: (r: any) => <StatusChip status={r.internalOutcome} />,
              value: (r: any) => r.internalOutcome ?? "" },
            { key: "why", header: "Why", sortable: false,
              render: (r: any) => {
                const items = [...((r.missingItems ?? []) as string[]).map(humanize), ...((r.referReasons ?? []) as string[]).map((x) => plainText(x))];
                return items.length ? items.join("; ") : (r.refusal ? refusalText(r.refusal) : <span className="muted">None</span>);
              },
              value: (r: any) => [...(r.missingItems ?? []), ...(r.referReasons ?? [])].join("; ") },
            { key: "latencyMs", header: "Latency", align: "right", nowrap: true,
              render: (r: any) => `${r.latencyMs} ms of ${r.budgetMs} ms${r.withinBudget ? "" : " — over budget"}`,
              value: (r: any) => r.latencyMs ?? 0 },
            { key: "channelStatus", header: "The channel was shown", render: (r: any) => <ChannelShown r={r} />, value: shownText },
            { key: "replayed", header: "Replayed", render: (r: any) => (r.replayed ? "Yes" : "No") },
          ]} />
      )}
    </Card>
  );
}
