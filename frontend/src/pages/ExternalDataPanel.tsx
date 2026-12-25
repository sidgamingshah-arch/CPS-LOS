/**
 * External data (D3) — what came from where, when, under which licence, for one counterparty.
 *
 * One row per data domain: MCA company master and charges, CIBIL, CRILC, litigation, external ratings and news are
 * kept by counterparty-service; GSTN returns and Account Aggregator statements by origination-service, beside the
 * spread. Every record names its provider, its licence, when it was fetched and the sha256 of the provider's exact
 * answer (kept as evidence in the DMS, scanned like every stored document). A domain nobody has fetched, or whose
 * providers could not answer, reads NOT STATED with the reason — never an empty list that would read as "nothing
 * found". A provider's stated absence (NO RECORD, e.g. no litigation) is a fact and reads as one.
 *
 * Fetching costs a governed quota and sends the counterparty's identifiers out of the bank, so it is a named person's
 * act (external-data-fetch). Nothing here writes the counterparty master or any figure of record.
 *
 * A domain that takes an identifier ENTERED WITH THE REQUEST (Theme U, e.g. a Bahrain CPR) asks for it in the fetch
 * dialog. The hub records it masked (its last 3 characters), never in clear, and a record fetched on one is not a
 * scorecard input of the counterparty; the row shows the masked subject it was asked on.
 */
import { aaConsents, externalData, fmt } from "../api";
import AaConsentsPanel from "./AaConsentsPanel";
import { useApp } from "../app-context";
import {
  Badge, Card, DataTable, Fold, GateButton, HumanBadge, KeyValue, Notice, RefusalNotice, StatusChip, ValueView,
  useAction, useAsync, type Col,
} from "../ui";

const FETCH_ROLES = ["RM", "ANALYST", "CREDIT_OPS", "CREDIT_OFFICER", "COMPLIANCE", "PORTFOLIO"];

function short(sha?: string | null) {
  return sha ? `${sha.slice(0, 12)}…` : "—";
}

type RequestIdentifier = { key: string; label: string };

/** The identifiers a domain takes WITH THE REQUEST (key + governed label; the panel read never carries a pattern). */
function requestIds(d: any): RequestIdentifier[] {
  return Array.isArray(d?.requestIdentifiers) ? d.requestIdentifiers : [];
}

/** "Bahrain CPR (personal number) ******345": the masked subject a record was asked on, or null (the master's own). */
function maskedSubject(d: any): string | null {
  const r = d?.record;
  if (!r?.subjectMasked) return null;
  const labels = String(r.subjectIdentifierType ?? "").split(",").map((k) => k.trim()).filter(Boolean)
    .map((k) => requestIds(d).find((t) => t.key === k)?.label ?? k);
  return `${labels.join(", ")} ${r.subjectMasked}`;
}

export default function ExternalDataPanel({ cpId, cpRef }: { cpId: number; cpRef: string }) {
  const { actor, roles } = useApp();
  const panel = useAsync<any>(() => externalData.counterparty(cpId), [cpId]);
  // U3 lane d: an AA fetch names one of the counterparty's LIVE registered consents (never a typed handle)
  const consents = useAsync<any[]>(() => aaConsents.list(cpRef, actor), [cpRef, actor]);
  const liveConsents = (consents.data ?? []).filter((c: any) => c.live === true);
  const { run, busy, refusal } = useAction();
  const mayFetch = (roles ?? []).some((r) => FETCH_ROLES.includes(r));
  const reason = "A person holding external-data-fetch (RM, analyst, credit ops / officer, compliance, portfolio) asks a provider";

  const fetchDomain = (d: any, force: boolean) => run((input) => {
    if (d.owner === "ORIGINATION") {
      return externalData.fetchFinancial(cpRef, d.domain, d.domain === "AA"
        ? { force, consentRef: String(input?.consentRef ?? "").trim() || undefined } : { force }, actor);
    }
    // Theme U: the request-entered identifiers, sent only when typed (a D3 domain's body is unchanged)
    const identifiers: Record<string, string> = {};
    for (const t of requestIds(d)) {
      const v = String(input?.[t.key] ?? "").trim();
      if (v) identifiers[t.key] = v;
    }
    return externalData.fetch(cpId, d.domain, Object.keys(identifiers).length > 0 ? { force, identifiers } : { force }, actor);
  }, {
    confirm: {
      title: `${force ? "Refresh" : "Fetch"} ${d.label}`,
      confirmLabel: force ? "Refresh" : "Fetch",
      body: "The governed provider order is tried in turn. A metered call costs the provider's unit cost against its quota; "
        + "the provider's answer is kept as evidence and moves no figure of record.",
      fields: d.domain === "AA" ? [{ name: "consentRef", label: "Registered consent", kind: "select", required: true,
        options: liveConsents.map((c: any) => ({ code: String(c.reference), label: `${c.reference} · ${c.aaProviderCode} · `
          + `${fmt.date(c.dataFrom)} – ${fmt.date(c.dataTo)}` })),
        hint: "Only a live consent registered under Account Aggregator consents below; the fetch stays within it." }]
        : requestIds(d).map((t) => ({
          name: t.key, label: t.label, required: d.requestIdentifierRequired === true,
          hint: (d.requestIdentifierRequired === true ? "" : "Optional: without it the counterparty master's identifier is used. ")
            + "Entered for this request only: sent to the provider and recorded masked, never in clear. A record "
            + "fetched on it is not a scorecard input of the counterparty.",
        })),
    },
    success: (r: any) => `${d.label}: ${String(r?.outcome ?? "").replace(/_/g, " ").toLowerCase()}`
      + (r?.state === "NOT_STATED" && r?.reason ? ` — ${r.reason}` : ""),
    reload: panel.reload,
  });

  const cols: Col<any>[] = [
    { key: "label", header: "Data", render: (d) => <span className="stack"><span>{d.label}</span>
      <span className="muted small">{d.owner === "ORIGINATION" ? "kept beside the spread (origination)" : "kept with the counterparty"}</span></span> },
    { key: "state", header: "State", render: (d) => <span className="stack">
      <StatusChip status={d.state} label={d.state === "NOT_STATED" ? "NOT STATED" : undefined} />
      {d.record?.resultStatus === "NO_RECORD" && <StatusChip status="NO_RECORD" label="NO RECORD (STATED)" />}</span> },
    { key: "provider", header: "Provider", render: (d) => d.record
      ? <span className="stack"><span className="ref">{d.record.providerCode}</span><span className="muted small">{d.record.providerName}</span></span>
      : <span className="muted">—</span> },
    { key: "licence", header: "Licence", render: (d) => d.record?.licenceReference || <span className="muted">—</span> },
    { key: "fetchedAt", header: "Fetched", nowrap: true, render: (d) => d.record
      ? <span className="stack"><span>{fmt.dateTime(d.record.fetchedAt)}</span><span className="muted small">by {d.record.fetchedBy}</span></span>
      : <span className="muted">—</span> },
    { key: "freshness", header: "Freshness", render: (d) => d.record?.freshness
      ? <span className="stack"><StatusChip status={d.record.freshness.status} />
        {d.record.freshness.refreshDays != null && <span className="muted small">policy {d.record.freshness.refreshDays} days · due {fmt.date(d.record.freshness.dueBy)}</span>}</span>
      : <span className="muted">—</span> },
    { key: "evidence", header: "Evidence", sortable: false, render: (d) => d.record
      ? <span className="mono small" title={`sha256 ${d.record.evidenceSha256} · stored document #${d.record.evidenceStoredDocumentId} (${d.record.evidenceService})`}>{short(d.record.evidenceSha256)}</span>
      : <span className="muted">—</span> },
    { key: "why", header: "Notes", sortable: false, render: (d) => d.state === "NOT_STATED"
      ? <span className="small">{d.reason}{d.lastAttempt ? ` · last attempt ${String(d.lastAttempt.outcome).replace(/_/g, " ").toLowerCase()} (${d.lastAttempt.providerCode ?? "—"})` : ""}</span>
      : maskedSubject(d)
        ? <span className="stack">
          <KeyValue items={[["Asked on", `${maskedSubject(d)} (entered with the request)`]]} />
          {(d.record?.warnings ?? []).length > 0
            ? (d.record.warnings as string[]).map((w, i) => <span key={i} className="small">⚠ {w}</span>)
            : <span className="muted small">no warning</span>}
        </span>
        : (d.record?.warnings ?? []).length > 0
          ? <span className="stack">{(d.record.warnings as string[]).map((w, i) => <span key={i} className="small">⚠ {w}</span>)}</span>
          : <span className="muted small">no warning</span> },
    { key: "act", header: "", sortable: false, filterable: false, csv: false, render: (d) => (
      <GateButton size="sm" kind={d.record ? "ghost" : ""} busy={busy}
        allowed={mayFetch && !(d.domain === "AA" && liveConsents.length === 0)}
        reason={d.domain === "AA" && liveConsents.length === 0
          ? (consents.error ? "The Account Aggregator consents could not be read, so no consent can be named"
            : "No live Account Aggregator consent is registered: register one under Account Aggregator consents below") : reason}
        consequence="a governed provider call (metered); the answer lands as advisory external data"
        onClick={() => fetchDomain(d, !!d.record)}>{d.record ? "Refresh" : "Fetch"}</GateButton>) },
  ];

  const rows: any[] = panel.data?.domains ?? [];
  return (
    <Card title="External data" sub="What came from where, when and under which licence. Advisory: nothing here changes the counterparty master or a figure of record."
      right={<HumanBadge label="A NAMED PERSON FETCHES" />}>
      <div className="stack">
        {panel.data?.registryNote && <Notice kind="warn" title="The provider registry could not be read">{panel.data.registryNote}</Notice>}
        {panel.data?.originationNote && <Notice kind="warn" title="GSTN / Account Aggregator data not stated">{panel.data.originationNote}</Notice>}
        <DataTable id={`cp-external-data-${cpId}`} rows={rows} loading={panel.loading} error={panel.error}
          rowKey={(d: any) => d.domain} columns={cols} minimal />
        {refusal && <RefusalNotice message={refusal} />}
        <AaConsentsPanel cpRef={cpRef} onChanged={consents.reload} />
        {rows.filter((d) => d.record).map((d) => (
          <Fold key={d.domain} label={`${d.label} · ${d.record.providerCode} · the record`}>
            <div className="stack">
              <KeyValue items={[
                ["Provider reference", d.record.providerReference ?? "—"],
                ...(maskedSubject(d) ? [["Asked on", `${maskedSubject(d)} (entered with the request; masked)`] as [string, string]] : []),
                ["As of (provider)", d.record.asOf ? fmt.date(d.record.asOf) : "Not stated"],
                ["Result", <StatusChip key="r" status={d.record.resultStatus} />],
                ["Evidence", <span key="e" className="mono small">sha256 {d.record.evidenceSha256} · stored document #{d.record.evidenceStoredDocumentId} ({d.record.evidenceService})</span>],
                ...(d.record.wireMapping ? [["Wire mapping", <span key="w" className="mono small">{d.record.wireMapping}</span>] as [string, any]] : []),
                ["Ingestion key", <span key="k" className="mono small">{d.record.idempotencyKey}</span>],
              ]} />
              <Badge kind="info">EXTERNAL SOURCE · ADVISORY</Badge>
              <ValueView value={d.record.summary} />
              <Fold label="All the provider's data (mapped)"><ValueView value={d.record.data} maxRows={25} /></Fold>
            </div>
          </Fold>
        ))}
      </div>
    </Card>
  );
}
