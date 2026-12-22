/**
 * API usage (Theme L) — read-only. Per service and endpoint: requests, client (4xx) and server (5xx) errors, mean
 * latency and the instance's recent median / 95th percentile / max, read from each service's own authorised API
 * (decision-service `/api/platform/usage`, needs api-usage-read) — never the raw actuator, which is not exposed. A
 * service that could not be read is "Not stated" with the reason, never zero. The counts are each instance's since it
 * started. Below: the gateway's index of every service's OpenAPI document.
 */
import { platform, type ApiUsageEndpoint, type ApiUsageService } from "../api";
import {
  AsyncState, Card, type Col, DataTable, Fold, Notice, PageHeader, Stat, StatGrid, StatusChip, useAsync,
} from "../ui";
import { useApp } from "../app-context";

const n = (v: number | null | undefined) => (v == null ? "Not stated" : v.toLocaleString("en-US"));
const ms = (v: number | null | undefined) => (v == null ? "Not stated" : `${v.toLocaleString("en-US")} ms`);

const ENDPOINT_COLS: Col<ApiUsageEndpoint>[] = [
  { key: "method", header: "Method", nowrap: true },
  { key: "uri", header: "Endpoint", render: (r) => <span className="mono">{r.uri}</span> },
  { key: "requests", header: "Requests", align: "right", render: (r) => n(r.requests) },
  { key: "clientErrors", header: "Client errors (4xx)", align: "right", render: (r) => n(r.clientErrors) },
  { key: "serverErrors", header: "Server errors (5xx)", align: "right", render: (r) => n(r.serverErrors) },
  { key: "meanMs", header: "Mean", align: "right", render: (r) => ms(r.meanMs) },
  { key: "p95Ms", header: "95th percentile (recent)", align: "right", render: (r) => ms(r.p95Ms) },
  { key: "maxMs", header: "Max (recent)", align: "right", render: (r) => ms(r.maxMs) },
];

const SERVICE_COLS: Col<ApiUsageService>[] = [
  { key: "service", header: "Service" },
  { key: "status", header: "Read", render: (r) => <StatusChip status={r.status === "READ" ? "READ" : "NOT_STATED"} /> },
  { key: "requests", header: "Requests", align: "right", value: (r) => r.totals?.requests ?? -1,
    render: (r) => (r.totals ? n(r.totals.requests) : "Not stated") },
  { key: "clientErrors", header: "Client errors (4xx)", align: "right", value: (r) => r.totals?.clientErrors ?? -1,
    render: (r) => (r.totals ? n(r.totals.clientErrors) : "Not stated") },
  { key: "serverErrors", header: "Server errors (5xx)", align: "right", value: (r) => r.totals?.serverErrors ?? -1,
    render: (r) => (r.totals ? n(r.totals.serverErrors) : "Not stated") },
  { key: "meanMs", header: "Mean latency", align: "right", value: (r) => r.totals?.meanMs ?? -1,
    render: (r) => (r.totals ? ms(r.totals.meanMs) : "Not stated") },
  { key: "reason", header: "Note", render: (r) => r.reason ?? (r.since ? `Since ${new Date(r.since).toLocaleString("en-GB")}` : "") },
];

export default function ApiUsage() {
  const { actor } = useApp();
  const q = useAsync(() => platform.usage(actor), [actor]);
  const idx = useAsync(() => platform.apiIndex(actor), [actor]);
  return (
    <div className="stack">
      <PageHeader lanes={["det"]} />
      <AsyncState q={q} what="API usage">
        {(u) => (
          <>
            {!u.complete && (
              <Notice kind="warn" title="Some services could not be read">
                Their figures are Not stated (see the reason on each row); the totals cover the services read.
              </Notice>
            )}
            <StatGrid>
              <Stat label="Requests" value={n(u.totals.requests)} />
              <Stat label="Client errors (4xx)" value={n(u.totals.clientErrors)} />
              <Stat label="Server errors (5xx)" value={n(u.totals.serverErrors)} tone={u.totals.serverErrors > 0 ? "bad" : undefined} />
              <Stat label="Mean latency" value={ms(u.totals.meanMs)} />
              <Stat label="Services read" value={`${u.totals.servicesRead} of ${u.totals.servicesRead + u.totals.servicesNotStated}`} />
            </StatGrid>
            <p className="muted">{u.basis}. As at {new Date(u.asOf).toLocaleString("en-GB")}.</p>
            <Card title="By service">
              <DataTable id="api-usage-services" rows={u.services} columns={SERVICE_COLS} rowKey={(r) => r.service} minimal />
            </Card>
            <Card title="Endpoints answering errors" sub="Server errors first, then client errors">
              <DataTable id="api-usage-errors" rows={u.errorEndpoints} rowKey={(r) => `${r.service} ${r.method} ${r.uri}`}
                columns={[
                  { key: "service", header: "Service" },
                  { key: "method", header: "Method", nowrap: true },
                  { key: "uri", header: "Endpoint", render: (r) => <span className="mono">{r.uri}</span> },
                  { key: "requests", header: "Requests", align: "right" },
                  { key: "clientErrors", header: "Client errors (4xx)", align: "right" },
                  { key: "serverErrors", header: "Server errors (5xx)", align: "right" },
                ]}
                empty="No endpoint has answered an error since the services started." />
            </Card>
            {u.services.filter((s) => s.status === "READ").map((s) => (
              <Fold key={s.service} label={`${s.service} — endpoints`} count={(s.endpoints ?? []).length}>
                <DataTable id={`api-usage-${s.service}`} rows={s.endpoints ?? []} columns={ENDPOINT_COLS} rowKey={(r) => `${r.method} ${r.uri}`} />
              </Fold>
            ))}
          </>
        )}
      </AsyncState>
      <Card title="API documents (OpenAPI)" sub="One document per service, read through the gateway at its address">
        <AsyncState q={idx} what="the API index">
          {(ix) => (
            <DataTable id="api-index" rows={ix.services} rowKey={(r) => r.service} minimal
              columns={[
                { key: "service", header: "Service" },
                { key: "specUrl", header: "Document", render: (r) => <span className="mono">{r.specUrl}</span> },
                { key: "status", header: "Status", render: (r) => <StatusChip status={r.status} /> },
                { key: "version", header: "Version", render: (r) => r.version ?? "Not stated" },
                { key: "paths", header: "Paths", align: "right", render: (r) => n(r.paths) },
                { key: "operations", header: "Operations", align: "right", render: (r) => n(r.operations) },
                { key: "reason", header: "Note", render: (r) => r.reason ?? "" },
              ]} />
          )}
        </AsyncState>
      </Card>
    </div>
  );
}
