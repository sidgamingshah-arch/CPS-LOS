/**
 * Deal Workspace: "Received via <channel>" (Theme I + H.7) — shown only for an application a sales channel delivered.
 * The channel's reference, the documents it sent and whether each was accepted, any cross-channel duplicate, and every
 * instant-decision request the channel made: the outcome recorded internally, the latency against the policy's budget
 * and exactly what the channel was shown. An automated outcome carries its DETERMINISTIC · POLICY provenance (reused
 * from the Eligibility card), never an AI badge. Person-only reads under channel-intake-review; the one write is
 * "Correct type" (owner decision 2026-12-22: a channel document counts without a person, but a person may correct its
 * type, with a reason — the channel's declared type is kept beside it and the documents verdict follows the correction).
 */
import { channelIntake, decision, fmt } from "../api";
import { useApp } from "../app-context";
import {
  Card, DataTable, GateButton, KeyValue, Notice, SourceBadge, StatusChip, ValueView, humanize, plainText, useAction, useAsync,
} from "../ui";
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

/**
 * A document the integrity check refuses (quarantined or rejected) is NOT_ACCEPTED: it never meets a required type,
 * whatever type it is given, so "Correct type" is blocked on it with the reason shown before the click (review fix
 * a-r3-9; the server endpoint is unchanged). Review fix a-r4-4: the gate and the Accepted chip key on the document's
 * LIVE state (`liveVerdict`, origination's integrity read now — the same read its documents verdict counts), never on
 * `verdict`, the state recorded at intake and told to the channel: a person's disposition can release a quarantine or
 * reject a received document since.
 */
const NOT_ACCEPTED = "NOT_ACCEPTED";
const REFUSED_DOCUMENT_REASON =
  "A document the integrity check refused never meets a required type; ask the channel to send it again.";
const LIVE_NOT_STATED_REASON =
  "Whether the integrity check serves this document now is not stated, so its type is not corrected here.";

/** The document's state now, as origination's integrity read answers it (null when not stated). */
const liveVerdict = (d: any): string | null => (typeof d?.liveVerdict === "string" && d.liveVerdict ? d.liveVerdict : null);

/**
 * The Accepted cell: the live state's chip (its reason, when refused, on hover), and — when it differs from what the
 * channel was told at intake — that recorded state beside it, in words.
 */
function AcceptedNow({ d }: { d: any }) {
  const live = liveVerdict(d);
  const told = typeof d?.verdict === "string" ? d.verdict : null;
  return (
    <div>
      {live
        ? <StatusChip status={live} title={d.liveRefusal ? plainText(d.liveRefusal) : undefined} />
        : <span className="muted">{term("Not stated")}</span>}
      {live && told && told !== live && (
        <div className="small mt-4" data-told-channel={told}>
          {term("The channel was told")} <StatusChip status={told} />{" "}
          {live === NOT_ACCEPTED
            ? "at intake. A person's integrity disposition since means the check now refuses it."
            : "at intake. A person's integrity disposition since means the check now serves it."}
        </div>
      )}
    </div>
  );
}

/** The projection a request recorded as shown to the channel (`channelView`): its status, documents and facts. */
const shownView = (r: any): any => (r?.channelView && typeof r.channelView === "object" && !Array.isArray(r.channelView)
  ? r.channelView : null);

/**
 * What a request the channel was given no status for was answered, from the recorded internal outcome (review fix
 * a-r2-11): an ERROR row is a routing outage or failure, answered a neutral 502 ("unavailable"), never a refusal; an
 * OFF row (and any other recorded refusal) was answered a 409. A BUSY row recorded the status the channel was shown
 * (IN_REVIEW), so it never reaches this.
 */
const unstatused = (r: any): { status: string; text: string } | null => {
  if (String(r?.internalOutcome ?? "").toUpperCase() === "ERROR") {
    return { status: "UNAVAILABLE", text: "The channel was answered that the service is unavailable (502); nothing was decided" };
  }
  return r?.refusal ? { status: "REFUSED", text: "No status: the request was refused" } : null;
};

/**
 * Exactly what the channel was shown for one request, from the recorded projection (never raw JSON): the status, the
 * documents it was asked for and the facts it was given (APPLICANT_VARS only, e.g. the customer reason text). A request
 * the channel was given no status recorded none: it reads as what the channel was answered (unavailable or refused),
 * never as the internal status beside it.
 */
function ChannelShown({ r }: { r: any }) {
  const view = shownView(r);
  if (!view) return <span className="muted">{term("Not stated")}</span>;
  if (!view.status) {
    const u = unstatused(r);
    return u
      ? <div data-channel-shown><StatusChip status={u.status} /><div className="small mt-4">{u.text}</div></div>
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
  if (!view.status) return unstatused(r)?.status ?? "";
  return plainText({ status: view.status, documentsRequired: view.documentsRequired, facts: view.facts });
};

/**
 * The documents line, from the server's verdict (owner decision 2026-12-22: a channel document counts without a person).
 * "Complete" only when the verdict says complete; the missing types when it names them; otherwise Not stated.
 */
const documentsLine = (v: any): string => {
  const missing = (v?.missing ?? []) as string[];
  if (v?.complete === true && missing.length === 0) return "Complete";
  if (missing.length) return `Missing: ${missing.map(humanize).join(", ")}`;
  return term("Not stated");
};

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
          [term("Received"), fmt.dateTime(v.receivedAt)],
          [term("Documents required"), <span data-documents-verdict={v.complete === true ? "complete" : "not-complete"}>
            {documentsLine(v)}</span>],
          ...(((v.needsReview ?? []) as unknown[]).length ? [[term("Flagged for review"),
            `${((v.needsReview ?? []) as unknown[]).map((id) => `#${id}`).join(", ")} — shown for the bank only; it does not hold the documents verdict`,
          ] as [string, string]] : []),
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
          {/* The declared types are the channel's declaration (source lane); the type of record is the bank's (as
              classified on receipt, or as a bank person corrected it); "Accepted" is the bank's integrity check. */}
          <SourceBadge source={label} />
          <DataTable id="channel-received-docs" rows={docs} rowKey={(d: any) => String(d.documentId)}
            columns={[
              { key: "documentId", header: "Document", render: (d: any) => `#${d.documentId}` },
              { key: "declaredType", header: "Declared type (by the channel)", render: (d: any) => humanize(d.declaredType) },
              { key: "classifiedType", header: "Type of record",
                render: (d: any) => d.correctedBy
                  ? `${humanize(d.classifiedType)} — corrected by ${d.correctedBy}: ${d.correctionReason}`
                  : humanize(d.classifiedType),
                value: (d: any) => d.classifiedType ?? "" },
              { key: "status", header: "Accepted", render: (d: any) => <AcceptedNow d={d} />,
                value: (d: any) => liveVerdict(d) ?? "" },
              { key: "act", header: "", sortable: false, csv: false,
                render: (d: any) => {
                  const live = liveVerdict(d);
                  const refused = live === NOT_ACCEPTED;
                  return (
                    <GateButton size="sm" allowed={!!live && !refused}
                      reason={!live ? LIVE_NOT_STATED_REASON : refused ? REFUSED_DOCUMENT_REASON : null}
                      consequence="This changes the type the documents required are checked against."
                      nextOwner="No one: the correction takes effect at once and stays on the trail."
                      onClick={() => correct(d)}>Correct type</GateButton>);
                } },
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
