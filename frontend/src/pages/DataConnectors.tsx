/**
 * Data connectors (D3) — the external data connector hub's administration screen.
 *
 *  - Registry: every governed provider (Master Data → EXTERNAL_DATA_PROVIDER, maker-checker): its domain, licence,
 *    coverage, quota, unit cost, refresh policy, whether it is APPROVED and whether its exact host is on the DATA
 *    egress allow-list (an LLM_EGRESS_ALLOWLIST record naming DATA, or the deployment's boot list). A provider is
 *    called only when both say yes; the screen states what blocks each one. The shipped records are contract stubs
 *    and synthetic wire references: not approved, not connected, not a licensed source.
 *  - Fallback order: the governed order a domain's providers are tried in when one is unavailable.
 *  - Quotas & cost: metered calls against each provider's quota for its current period, the extra calls a named
 *    person granted (with the reason), and the cost from each call's own unit cost — per currency, stated as one
 *    figure only when there is one currency.
 *  - Freshness: every current record against its provider's refresh policy, as of a day.
 *  - Call log: every attempt, including the ones refused before any byte left.
 */
import { useState } from "react";
import { externalData, fmt } from "../api";
import { useApp } from "../app-context";
import {
  Button, Card, DataTable, DatePicker, DeterministicBadge, EmptyState, Field, Fold, GateButton, HumanBadge, KeyValue, NavLink,
  Notice, PageHeader, RefusalNotice, Stat, StatGrid, StatusChip, Tabs, useAction, useAsync, type Col,
} from "../ui";

const OVERRIDE_ROLES = ["CREDIT_ADMIN", "CREDIT_HEAD", "CRO"];

function money(v: number | null | undefined, ccy?: string | null) {
  return v == null ? "Not stated" : fmt.money(v, ccy ?? "");
}

function CostByCurrency({ m }: { m?: Record<string, number> | null }) {
  const entries = Object.entries(m ?? {});
  if (entries.length === 0) return <span className="muted">none</span>;
  return <span className="stack">{entries.map(([c, v]) => <span key={c}>{money(v, c)}</span>)}</span>;
}

/** The registry's Wire mapping column: the cell and the CSV / Excel value read the key's presence (stack-free tested). */
export const wireMappingCol: Col<any> = { key: "wireMapping", header: "Wire mapping", value: (p) => wireLabel(p.wireMapping),
  render: (p) => p.wireMapping == null
    ? <span className="muted small">Canonical contract</span>
    : <span className={p.wireMapping.trim() === "" ? "muted small" : "mono small"}>{wireLabel(p.wireMapping)}</span> };

function RegistryTab() {
  const providers = useAsync<any[]>(() => externalData.providers(), []);
  const cols: Col<any>[] = [
    { key: "providerCode", header: "Provider", render: (p) => <span className="stack"><span className="ref">{p.providerCode}</span>
      <span className="muted small">{p.providerName}</span></span> },
    { key: "domainLabel", header: "Data" },
    wireMappingCol,
    { key: "approved", header: "Approved", render: (p) => <StatusChip status={p.approved ? "APPROVED" : "PENDING"}
      label={p.approved ? "APPROVED" : "NOT APPROVED"} /> },
    { key: "egress", header: "Host on DATA egress", render: (p) => p.egress?.allowed == null
      ? <span className="muted small">not connected</span>
      : <span className="stack"><StatusChip status={p.egress.allowed ? "ACTIVE" : "BLOCKED"} label={p.egress.allowed ? `ALLOWED · ${p.egress.source}` : "NOT LISTED"} />
        <span className="mono small">{p.host}</span></span> },
    { key: "callable", header: "Callable", render: (p) => p.callable
      ? <StatusChip status="ACTIVE" label="CALLABLE" />
      : <span className="stack">{(p.blockers ?? []).map((b: string) => <span key={b} className="small">✕ {b}</span>)}</span> },
    { key: "licenceReference", header: "Licence", render: (p) => <span className="stack"><span>{p.licenceReference || "—"}</span>
      {p.licenceValidUntil && <span className="muted small">valid until {fmt.date(p.licenceValidUntil)}</span>}</span> },
    { key: "coverage", header: "Coverage", render: (p) => p.coverage || <span className="muted">—</span> },
    { key: "quota", header: "Quota", render: (p) => `${p.quotaCalls ?? "—"} / ${String(p.quotaPeriod ?? "").toLowerCase()}` },
    { key: "unitCost", header: "Unit cost", align: "right", render: (p) => money(p.unitCost, p.currency) },
    { key: "refreshDays", header: "Refresh policy", render: (p) => p.refreshDays != null ? `${p.refreshDays} days` : "—" },
    { key: "routingPosition", header: "In order", align: "right", render: (p) => p.routingPosition ?? <span className="muted">—</span> },
    { key: "governed", header: "Maker · checker", render: (p) => <span className="small">{p.maker ?? "seeded"} · {p.checker ?? "—"}{p.illustrative ? " · illustrative" : ""}</span> },
  ];
  return (
    <Card title="Provider registry" sub="A provider is called only when its governed record is APPROVED and its exact host is on the DATA egress allow-list — two keys, each maker-checker."
      right={<HumanBadge label="MAKER ≠ CHECKER" />}>
      <div className="stack">
        <Notice kind="info">Edit providers in <NavLink to="masters" opts={{ focus: "type:EXTERNAL_DATA_PROVIDER" }}>Master Data · EXTERNAL_DATA_PROVIDER</NavLink>;
          approve a host for the DATA channel in <NavLink to="masters" opts={{ focus: "type:LLM_EGRESS_ALLOWLIST" }}>Master Data · LLM_EGRESS_ALLOWLIST</NavLink>.
          The shipped records are contract stubs and synthetic wire references: not approved, not connected, not a licensed source.</Notice>
        <DataTable id="xdata-providers" rows={providers.data ?? []} loading={providers.loading} error={providers.error}
          rowKey={(p: any) => p.providerCode} columns={cols} initialPageSize={20}
          empty={<EmptyState title="No provider is registered" sub="Add the bank's licensed providers in Master Data." />} />
        <Fold label="Wire mappings (read-only)">
          <WireMappings />
        </Fold>
      </div>
    </Card>
  );
}

/** U3 lane e: the closed wire-mapping catalogue a provider record may select (docs/INTEGRATIONS.md §2d-W). */
function WireMappings() {
  const wires = useAsync<any[]>(() => externalData.wireMappings(), []);
  const cols: Col<any>[] = [
    { key: "code", header: "Code", render: (w) => <span className="mono small">{w.code}</span> },
    { key: "domain", header: "Data" },
    { key: "synthetic", header: "Kind", render: (w) => w.synthetic
      ? <span className="stack">{/* SYNTHETIC is a fixed property of code in the release, not a workflow status: neutral, stated explicitly */}
        <StatusChip status="SYNTHETIC" tone="neutral" />
        <span className="muted small">Synthetic reference shapes — not a licensed provider</span></span>
      : <span className="small">Provider adapter</span> },
    { key: "adapterVersion", header: "Adapter version", align: "right" },
    { key: "wireVersion", header: "Wire version" },
    { key: "sends", header: "Sends", render: (w) => (w.sends ?? []).join(", ") },
    { key: "requiresOneOf", header: "Needs one of", render: (w) => (w.requiresOneOf ?? []).join(", ") },
  ];
  return (
    <div className="stack">
      <Notice kind="info">A wire mapping is code in the release. A provider record names one in its <span className="mono">wireMapping</span> field;
        with none, the provider speaks the canonical contract.</Notice>
      <DataTable id="xdata-wire-mappings" rows={wires.data ?? []} loading={wires.loading} error={wires.error}
        rowKey={(w: any) => w.code} columns={cols} minimal
        empty={<EmptyState title="This release ships no wire mapping" sub="Every provider speaks the canonical contract." />} />
    </div>
  );
}

function RoutingTab() {
  const routing = useAsync<any[]>(() => externalData.routing(), []);
  return (
    <Card title="Fallback order" sub="When a provider is unavailable (no answer, a 5xx, a timeout or an answer the connector cannot use) the next one in the governed order is tried. A provider refusing the request (4xx) stops the chain; quota exhaustion is refused, never a silent switch."
      right={<DeterministicBadge label="GOVERNED ORDER" />}>
      <DataTable id="xdata-routing" rows={routing.data ?? []} loading={routing.loading} error={routing.error} rowKey={(r: any) => r.domain}
        columns={[
          { key: "label", header: "Data" },
          { key: "owner", header: "Kept by", render: (r: any) => r.owner === "ORIGINATION" ? "origination (beside the spread)" : "counterparty" },
          { key: "state", header: "Order", render: (r: any) => <StatusChip status={r.state} label={r.state === "NOT_GOVERNED" ? "NOT GOVERNED" : "GOVERNED"} /> },
          { key: "order", header: "Providers, in order", sortable: false, render: (r: any) => (r.order ?? []).length === 0
            ? <span className="muted">none</span>
            : <span className="stack">{(r.order as any[]).map((s) => (
              <span key={s.position} className="row gap-6"><span className="mono">{s.position}.</span><span className="ref">{s.providerCode}</span>
                {s.callable ? <StatusChip status="ACTIVE" label="CALLABLE" /> : <StatusChip status="BLOCKED" label={s.listed ? (s.approved ? "BLOCKED" : "NOT APPROVED") : "NOT LISTED"} />}</span>
            ))}</span> },
        ]} />
    </Card>
  );
}

function QuotaTab() {
  const { actor, roles } = useApp();
  const usage = useAsync<any>(() => externalData.usage(), []);
  const { run, busy, refusal } = useAction();
  const mayOverride = (roles ?? []).some((r) => OVERRIDE_ROLES.includes(r));
  const total = usage.data?.totalCost;
  const grant = (p: any) => run((input) => externalData.grantOverride(p.providerCode, Number(input?.extraCalls ?? 0),
    String(input?.reason ?? "").trim(), actor), {
    confirm: { title: `Extra calls for ${p.providerCode} (${p.periodKey})`, confirmLabel: "Grant",
      body: "You take responsibility for the spend past the governed quota. The grant and its reason are on the audit trail.",
      fields: [{ name: "extraCalls", label: "Extra calls", kind: "number", required: true },
        { name: "reason", label: "Reason (at least 15 characters)", kind: "textarea", required: true }] },
    success: "Granted", reload: usage.reload,
  });
  const cols: Col<any>[] = [
    { key: "providerCode", header: "Provider", render: (u) => <span className="ref">{u.providerCode}</span> },
    { key: "domain", header: "Data" },
    { key: "periodKey", header: "Period" },
    { key: "meteredCalls", header: "Metered", align: "right" },
    { key: "limit", header: "Limit", align: "right", render: (u) => `${u.limit}${u.overrideCalls ? ` (${u.baseQuota} + ${u.overrideCalls} granted)` : ""}` },
    { key: "remaining", header: "Remaining", align: "right", render: (u) => u.exhausted ? <StatusChip status="EXHAUSTED" label="EXHAUSTED" /> : u.remaining },
    { key: "unitCost", header: "Unit cost", align: "right", render: (u) => money(u.unitCost, u.currency) },
    { key: "cost", header: "Cost this period", align: "right", sortable: false, render: (u) => <CostByCurrency m={u.costByCurrency} /> },
    { key: "act", header: "", sortable: false, filterable: false, csv: false, render: (u) => (
      <GateButton size="sm" kind="ghost" allowed={mayOverride} busy={busy}
        reason="A person holding external-data-quota-override (credit administration, credit head, CRO) grants extra calls"
        consequence="extra metered calls for this provider's current period" onClick={() => grant(u)}>Grant extra calls</GateButton>) },
  ];
  return (
    <div className="stack">
      <StatGrid>
        <Stat label="Cost this period" value={total?.basis === "SINGLE_CURRENCY" ? money(total?.amount, total?.currency) : "Not stated"} />
        <Stat label="Basis" value={String(total?.basis ?? "—").replace(/_/g, " ")} />
      </StatGrid>
      {total?.warning && <Notice kind="warn">{total.warning}</Notice>}
      <Card title="Quota and cost per provider" sub="A call is metered when the provider answered 200; its cost is the unit cost in force at that call. Past the quota a fetch is refused unless a named person grants extra calls with a reason.">
        <DataTable id="xdata-usage" rows={usage.data?.providers ?? []} loading={usage.loading} error={usage.error}
          rowKey={(u: any) => u.providerCode} columns={cols} />
        {refusal && <RefusalNotice message={refusal} />}
      </Card>
      <Card title="Grants" right={<HumanBadge label="A NAMED PERSON, WITH A REASON" />}>
        <DataTable id="xdata-overrides" minimal rows={usage.data?.overrides ?? []} rowKey={(o: any) => String(o.id)}
          columns={[{ key: "grantedAt", header: "When", nowrap: true, render: (o: any) => fmt.dateTime(o.grantedAt) },
            { key: "providerCode", header: "Provider" }, { key: "periodKey", header: "Period" },
            { key: "extraCalls", header: "Extra calls", align: "right" }, { key: "grantedBy", header: "Granted by" },
            { key: "reason", header: "Reason" }]}
          empty={<span className="muted">No extra calls have been granted.</span>} />
      </Card>
    </div>
  );
}

function FreshnessTab() {
  const [asOf, setAsOf] = useState("");
  const fr = useAsync<any>(() => externalData.freshness(asOf || undefined), [asOf]);
  return (
    <Card title="Refresh monitoring" sub="Each current record against its provider's refresh policy: FRESH within it, STALE after. Origination-service's GSTN and Account Aggregator records are included."
      right={<DeterministicBadge label="RULE · REFRESH POLICY" />}>
      <div className="stack">
        <div className="row">
          <Field label="As of" hint="Leave empty for today."><DatePicker value={asOf} onChange={setAsOf} ariaLabel="As of" /></Field>
          <Stat label="Stale" value={fr.data?.stale ?? "—"} />
        </div>
        {fr.data?.origination?.state === "NOT_STATED" && <Notice kind="warn" title="Origination-service's records are not stated">{fr.data.origination.reason}</Notice>}
        {fr.data?.registryNote && <Notice kind="warn">{fr.data.registryNote}</Notice>}
        <DataTable id="xdata-freshness" rows={fr.data?.records ?? []} loading={fr.loading} error={fr.error}
          rowKey={(r: any) => `${r.service}-${r.recordId}`}
          columns={[
            { key: "counterpartyRef", header: "Counterparty", render: (r: any) => <span className="ref">{r.counterpartyRef}</span> },
            { key: "domain", header: "Data" },
            { key: "providerCode", header: "Provider" },
            { key: "fetchedAt", header: "Fetched", nowrap: true, render: (r: any) => fmt.dateTime(r.fetchedAt) },
            { key: "freshness", header: "Freshness", render: (r: any) => <StatusChip status={r.freshness} /> },
            { key: "refreshDays", header: "Policy", render: (r: any) => r.refreshDays != null ? `${r.refreshDays} days` : "Not stated" },
            { key: "ageDays", header: "Age", align: "right", render: (r: any) => r.ageDays != null ? `${r.ageDays} days` : "—" },
            { key: "dueBy", header: "Due by", render: (r: any) => r.dueBy ? fmt.date(r.dueBy) : "—" },
            { key: "service", header: "Kept by", render: (r: any) => String(r.service).replace("-service", "") },
          ]}
          empty={<span className="muted">No external data has landed yet.</span>} />
      </div>
    </Card>
  );
}

function CallLogTab() {
  const [provider, setProvider] = useState("");
  const [cp, setCp] = useState("");
  const [applied, setApplied] = useState<{ providerCode?: string; counterpartyRef?: string }>({});
  const calls = useAsync<any[]>(() => externalData.calls(applied), [applied.providerCode, applied.counterpartyRef]);
  return (
    <Card title="Call log" sub="Every attempt, including those refused before any byte left (not approved, host not on the DATA egress allow-list, quota exhausted). The request and response hashes are of the exact bytes sent and received.">
      <div className="stack">
        <div className="row">
          <Field label="Provider"><input value={provider} onChange={(e) => setProvider(e.target.value.trim().toUpperCase())} /></Field>
          <Field label="Counterparty"><input value={cp} onChange={(e) => setCp(e.target.value.trim())} /></Field>
          <Button size="sm" onClick={() => setApplied({ providerCode: provider || undefined, counterpartyRef: cp || undefined })}>Show</Button>
        </div>
        <DataTable id="xdata-calls" rows={calls.data ?? []} loading={calls.loading} error={calls.error} rowKey={(c: any) => String(c.id)}
          initialPageSize={25}
          columns={[
            { key: "startedAt", header: "When", nowrap: true, render: (c: any) => fmt.dateTime(c.startedAt) },
            { key: "counterpartyRef", header: "Counterparty", render: (c: any) => <span className="ref">{c.counterpartyRef}</span> },
            { key: "domain", header: "Data" },
            { key: "providerCode", header: "Provider", render: (c: any) => <span className="stack"><span>{c.providerCode}</span>
              {c.attemptNo > 1 && <span className="muted small">attempt {c.attemptNo}</span>}</span> },
            { key: "outcome", header: "Outcome", render: (c: any) => <StatusChip status={c.outcome} label={String(c.outcome).replace(/_/g, " ")} /> },
            { key: "httpStatus", header: "HTTP", align: "right", render: (c: any) => c.httpStatus ?? "—" },
            { key: "metered", header: "Metered", render: (c: any) => c.metered ? `${money(c.unitCost, c.currency)}${c.overBaseQuota ? " · granted" : ""}` : "no" },
            { key: "requestedBy", header: "Asked by", render: (c: any) => <span className="stack"><span>{c.requestedBy}</span>
              <span className="muted small">{c.callerService}</span></span> },
            { key: "hashes", header: "Hashes", sortable: false, render: (c: any) => <span className="mono small" title={`request ${c.requestSha256 ?? "—"} · response ${c.responseSha256 ?? "—"}`}>
              {c.requestSha256 ? `req ${c.requestSha256.slice(0, 8)}…` : "—"}{c.responseSha256 ? ` · res ${c.responseSha256.slice(0, 8)}…` : ""}</span> },
            { key: "message", header: "Detail", render: (c: any) => <span className="small">{c.message}</span> },
          ]}
          empty={<span className="muted">No call has been made.</span>} />
        {(calls.data ?? []).length > 0 && <KeyValue items={[["Rows", String((calls.data ?? []).length)]]} />}
      </div>
    </Card>
  );
}

/** U3e: the key's PRESENCE decides "canonical contract"; a blank stated value is shown as blank, never as canonical. */
export function wireLabel(w: string | null | undefined): string {
  return w == null ? "Canonical contract" : (w.trim() === "" ? "(blank) — not a shipped mapping" : w);
}

export default function DataConnectors() {
  const [tab, setTab] = useState("registry");
  return (
    <div className="stack">
      <PageHeader lanes={["source", "human", "det"]} />
      <Tabs tabs={[{ key: "registry", label: "Registry" }, { key: "routing", label: "Fallback order" },
        { key: "quota", label: "Quotas & cost" }, { key: "freshness", label: "Freshness" }, { key: "calls", label: "Call log" }]}
        active={tab} onChange={setTab} />
      {tab === "registry" && <RegistryTab />}
      {tab === "routing" && <RoutingTab />}
      {tab === "quota" && <QuotaTab />}
      {tab === "freshness" && <FreshnessTab />}
      {tab === "calls" && <CallLogTab />}
    </div>
  );
}
