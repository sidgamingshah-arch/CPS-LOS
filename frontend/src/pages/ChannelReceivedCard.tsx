/**
 * Deal Workspace: "Received via <channel>" (Theme I + H.7) — shown only for an application a sales channel delivered.
 * The channel's reference, the documents it sent and whether each was accepted, any cross-channel duplicate, and every
 * instant-decision request the channel made: the outcome recorded internally, the latency against the policy's budget
 * and exactly what the channel was shown. An automated outcome carries its DETERMINISTIC · POLICY provenance (reused
 * from the Eligibility card), never an AI badge. Person-only reads under channel-intake-review; the one write is
 * "Correct type" (owner decision 2026-12-22: a channel document counts without a person, but a person may correct its
 * type, with a reason — the channel's declared type is kept beside it and the documents verdict follows the correction).
 */
import { channelIntake, decision } from "../api";
import { useApp } from "../app-context";
import { Card, DataTable, GateButton, KeyValue, Notice, StatusChip, humanize, plainText, useAction, useAsync } from "../ui";
import { useCodes } from "../code-values";
import { mayReviewChannelIntake } from "../role-scope";
import { term } from "../nomenclature";
import { AutoDecisionProvenance } from "./EligibilityCard";

/** A recorded refusal in words (the row stores the code the channel was answered with). */
const refusalText = (code: string) => code === "CHANNEL_INSTANT_DECISION_OFF"
  ? "Instant decision was off for this channel" : plainText(humanize(code));

/** The document types the intake accepts — pinned to helix-common Enums.DocumentType (the server refuses any other). */
const DOCUMENT_TYPES = ["FINANCIAL_STATEMENT", "MOA_AOA", "FACILITY_DOC", "SECURITY_DOC", "BUREAU_REPORT",
  "BANK_STATEMENT", "TAX_GST", "KYC_ID", "CONSTITUTION", "UBO", "VALUATION_REPORT", "TITLE_DEED", "INSURANCE_POLICY",
  "VEHICLE_RC", "BOND_CERT", "PG_DEED", "OTHER"];

const when = (v: unknown) => (v ? String(v).replace("T", " ").replace(/\.\d+Z$/, "Z") : "");

export function ChannelReceivedCard({ reference, sourceChannel, sourceExternalRef }: {
  reference: string; sourceChannel?: string | null; sourceExternalRef?: string | null;
}) {
  const { actor, roles } = useApp();
  const act = useAction();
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
  const correct = (d: any) => act.run((i) => channelIntake.correctDocumentType(reference, Number(d.documentId),
    String(i?.documentType ?? ""), String(i?.reason ?? "").trim(), actor), {
    confirm: {
      title: `Correct the type of document #${d.documentId}`, confirmLabel: "Correct type",
      body: `The channel declared it as ${humanize(d.declaredType) || "no type"}. That stays on record beside your correction, and the documents required are re-checked against the corrected type.`,
      fields: [
        { name: "documentType", label: term("Document type"), kind: "select", required: true,
          options: DOCUMENT_TYPES.filter((t) => t !== d.classifiedType).map((t) => ({ code: t, label: humanize(t) })) },
        { name: "reason", label: term("Reason"), kind: "textarea", required: true,
          hint: "e.g. Labelled a bank statement; it is the audited financial statement" },
      ],
    },
    success: "Document type corrected", reload: verdict.reload,
  });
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
            { key: "classifiedType", header: "Type of record",
              render: (d: any) => d.correctedBy
                ? `${humanize(d.classifiedType)} — corrected by ${d.correctedBy}: ${d.correctionReason}`
                : humanize(d.classifiedType),
              value: (d: any) => d.classifiedType ?? "" },
            { key: "status", header: "Accepted", render: (d: any) => <StatusChip status={d.verdict} />, value: (d: any) => d.verdict ?? "" },
            { key: "act", header: "", sortable: false, csv: false,
              render: (d: any) => (
                <GateButton size="sm" allowed
                  consequence="This changes the type the documents required are checked against."
                  nextOwner="No one: the correction takes effect at once and stays on the trail."
                  onClick={() => correct(d)}>Correct type</GateButton>) },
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
                return items.length ? items.join("; ") : (r.refusal ? refusalText(r.refusal) : <span className="muted">None</span>);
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
