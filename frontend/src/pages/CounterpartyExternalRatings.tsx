/**
 * Counterparty · External ratings tab (contract §3.1 source lane, §7 human gate).
 *
 * The register of agency ratings fed for one counterparty: each row is ADMITTED DATA from a rating
 * agency (simulated by default) and only a named human other than the ingesting actor may accept
 * it. Acceptance is the one thing that makes a rating eligible for the ECRA projection; it moves no
 * figure of record — the capital of record stays risk-service's, derived from the internal grade.
 */
import { type ReactNode, useMemo, useState } from "react";
import { externalRatings, fmt, masters } from "../api";
import { useApp } from "../app-context";
import { sameActor } from "../authz";
import {
  AsyncState, Button, Card, type Col, DataTable, DegradedNotice, DeterministicBadge, Field, GateButton,
  GradeBadge, HumanBadge, KeyValue, NavLink, Notice, RefusalNotice, Select, SourceBadge, Stat, StatGrid,
  StatusChip, Tabs, Unchanged, useAction, useAsync, useDeals,
} from "../ui";

const CONFLICT = "Already decided — this rating was accepted or rejected since you loaded it. Reload to see the decision.";

function isSimulated(r: any): boolean {
  return /simulat|demo|stub/i.test(String(r?.sourceVendor ?? ""));
}

export default function CounterpartyExternalRatings({ cpRef }: { cpRef: string }) {
  const { actor, ref: activeDeal } = useApp();
  const register = useAsync<any[]>(() => externalRatings.list(cpRef), [cpRef]);
  const summary = useAsync<any>(() => externalRatings.summary(cpRef), [cpRef]);
  const ecra = useAsync<any>(() => externalRatings.ecra(cpRef), [cpRef]);
  const agencies = useAsync<any[]>(() => masters.list("EXTERNAL_RATING_AGENCY"), []);
  const { deals } = useDeals();
  const { run, busy, refusal } = useAction();
  const [agency, setAgency] = useState("");
  const [view, setView] = useState("live");

  const reloadAll = () => { register.reload(); summary.reload(); ecra.reload(); };
  const agencyOptions = (agencies.data ?? [])
    .filter((a: any) => !a?.status || a.status === "ACTIVE")
    .map((a: any) => ({ code: String(a.recordKey), label: a?.payload?.name ? `${a.payload.name} (${a.recordKey})` : String(a.recordKey) }));

  // A deal of THIS counterparty for the Risk Lab capital link — the active one when it belongs here.
  const cpDeals = deals.filter((d: any) => d?.counterpartyRef === cpRef);
  const capitalDeal = cpDeals.find((d: any) => d.reference === activeDeal)?.reference ?? cpDeals[0]?.reference;

  const pull = () => run(() => externalRatings.pull(cpRef, agency || undefined, actor), {
    success: (r: any) => r?.duplicate
      ? "Idempotent replay — this agency rating was already ingested"
      : `Rating fed from ${agency || "the agency feed"} — PENDING a named human's acceptance`,
    reload: reloadAll,
  });
  const accept = (r: any) => run((input) => externalRatings.accept(r.id, (input?.note as string) || undefined, actor), {
    confirm: {
      title: `Accept ${r.agencyCode} ${r.agencyScaleValue}?`,
      body: "Accepting admits this agency rating to the ECRA projection. It moves no figure of record — the capital of record stays derived from the internal grade.",
      confirmLabel: "Accept",
      fields: [{ name: "note", label: "Note (optional)", kind: "textarea" }],
    },
    success: `${r.agencyCode} ${r.agencyScaleValue} accepted`,
    reload: reloadAll,
    conflict: CONFLICT,
  });
  const reject = (r: any) => run((input) => externalRatings.reject(r.id, String(input?.reason ?? ""), actor), {
    confirm: {
      title: `Reject ${r.agencyCode} ${r.agencyScaleValue}?`,
      body: "A rejected rating stays in the register as history and never feeds the ECRA projection.",
      confirmLabel: "Reject", tone: "danger",
      fields: [{ name: "reason", label: "Reason", kind: "textarea", required: true }],
    },
    success: `${r.agencyCode} ${r.agencyScaleValue} rejected`,
    reload: reloadAll,
    conflict: CONFLICT,
  });
  const refresh = () => run(() => externalRatings.refreshEquivalence(cpRef, actor), {
    confirm: {
      title: "Re-apply the equivalence master?",
      body: "Re-resolves every LIVE rating against the CURRENT rating-equivalence master (a deterministic re-mapping, recorded under your name). No figure of record moves.",
      confirmLabel: "Re-apply",
    },
    success: (rows: any) => `Equivalence re-applied to ${Array.isArray(rows) ? rows.length : 0} live rating(s)`,
    reload: reloadAll,
  });

  const cols: Col<any>[] = useMemo(() => [
    {
      key: "agencyCode", header: "Agency", value: (r) => r.agencyCode ?? "",
      render: (r) => <span><b>{r.agencyCode}</b>{r.agencyName && <span className="muted small"> · {r.agencyName}</span>}</span>,
    },
    { key: "agencyScaleValue", header: "Scale value", nowrap: true, render: (r) => <b className="ref">{r.agencyScaleValue}</b> },
    {
      key: "ratingType", header: "Scope", value: (r) => r.ratingType ?? "",
      render: (r) => <span>{r.ratingType ?? "—"}{r.issueIdentifier && <span className="muted small"> · <span className="ref">{r.issueIdentifier}</span></span>}</span>,
    },
    {
      key: "outlook", header: "Outlook / watch", value: (r) => `${r.outlook ?? ""} ${r.watchStatus ?? ""}`,
      render: (r) => <span>{r.outlook ?? "—"}{r.watchStatus && <span className="muted small"> · {r.watchStatus}</span>}</span>,
    },
    { key: "ratingAsOf", header: "As of", nowrap: true, value: (r) => r.ratingAsOf ?? "", render: (r) => fmt.date(r.ratingAsOf) },
    { key: "ratingState", header: "State", render: (r) => <StatusChip status={r.ratingState} /> },
    {
      key: "internalEquivalentGrade", header: "Internal equivalent", value: (r) => r.internalEquivalentGrade ?? "",
      render: (r) => r.equivalenceStatus === "MAPPED" && r.internalEquivalentGrade ? (
        <span className="row gap-6">
          <GradeBadge grade={r.internalEquivalentGrade} />
          {r.equivalenceNotch != null && <span className="small muted">notch {r.equivalenceNotch}</span>}
          {r.equivalenceMasterVersion != null && <span className="small muted">master v{r.equivalenceMasterVersion}</span>}
        </span>
      ) : <StatusChip status={r.equivalenceStatus || "UNMAPPED"} />,
    },
    {
      key: "sourceVendor", header: "Source", value: (r) => r.sourceVendor ?? "",
      render: (r) => <SourceBadge source={r.sourceVendor || r.sourceSystem || "RATING AGENCY"} simulated={isSimulated(r)} />,
    },
    {
      key: "acceptanceStatus", header: "Acceptance", value: (r) => r.acceptanceStatus ?? "",
      render: (r) => (
        <span>
          <StatusChip status={r.acceptanceStatus} />
          {r.acceptedBy && <div className="small muted">by {r.acceptedBy}{r.acceptedAt ? ` · ${fmt.dateTime(r.acceptedAt)}` : ""}</div>}
        </span>
      ),
    },
    {
      key: "act", header: "Human gate", sortable: false, filterable: false, csv: false,
      render: (r) => r.acceptanceStatus !== "PENDING" || r.ratingState !== "LIVE" ? <span className="muted">—</span> : (
        <div className="btnrow">
          <GateButton size="sm" allowed={!sameActor(actor, r.createdBy)} busy={busy}
            reason={`You (${actor}) ingested this rating — a different person must accept it (SoD · INGESTER ≠ ACCEPTOR)`}
            onClick={() => accept(r)}>Accept</GateButton>
          <GateButton size="sm" kind="ghost" allowed={!sameActor(actor, r.createdBy)} busy={busy}
            reason="The ingesting actor cannot decide on its own feed"
            onClick={() => reject(r)}>Reject</GateButton>
        </div>
      ),
    },
    // eslint-disable-next-line react-hooks/exhaustive-deps
  ], [actor, busy]);

  const s = summary.data;
  const rows = register.data ?? [];
  const live = rows.filter((r) => r.ratingState === "LIVE");
  const history = rows.filter((r) => r.ratingState !== "LIVE");
  const pending = live.filter((r) => r.acceptanceStatus === "PENDING").length;
  const unmapped: string[] = s?.unmappedAgencyValues ?? [];

  return (
    <>
      <Card title="External ratings register"
        sub="Agency ratings fed for this counterparty. A named human other than the ingesting actor accepts each one."
        right={<span className="btnrow"><SourceBadge source="RATING AGENCY" /><HumanBadge label="SoD · INGESTER ≠ ACCEPTOR" /></span>}>
        {summary.error
          ? <DegradedNotice source="Register summary" error={summary.error}>the live / total counts are not shown</DegradedNotice>
          : (
            <StatGrid>
              <Stat label="Live" value={s ? s.liveCount : "—"} />
              <Stat label="Total" value={s ? s.totalCount : "—"} />
              <Stat label="Pending acceptance" value={register.data ? pending : "—"} tone={pending > 0 ? "warn" : undefined} />
              <Stat label="Unmapped values" value={s ? unmapped.length : "—"} tone={unmapped.length > 0 ? "warn" : undefined} />
            </StatGrid>
          )}
        {unmapped.length > 0 && (
          <div className="mt-12">
            <Notice kind="warn" title="Agency values with no internal equivalent">
              {unmapped.join(", ")} — no equivalence is authored for {unmapped.length === 1 ? "this value" : "these values"}, so
              the internal grade stays empty (never approximated). Author the mapping in{" "}
              <NavLink showDisabled to="masters" opts={{ focus: "type:EXTERNAL_RATING_EQUIVALENCE" }}>Master Data</NavLink>, then re-apply it here.
            </Notice>
          </div>
        )}
        <div className="form-grid mt-12">
          <Field label="Agency" hint="From the EXTERNAL_RATING_AGENCY master; blank pulls the feed's default agency">
            <Select value={agency} onChange={setAgency} options={agencyOptions} placeholder="Feed default" autoSingle={false}
              ariaLabel="Rating agency" />
          </Field>
        </div>
        {agencies.error && <DegradedNotice source="Rating-agency master" error={agencies.error}>the agency list is not shown — the feed default is pulled</DegradedNotice>}
        <div className="btnrow mt-8">
          <Button busy={busy} onClick={pull}>Pull from agency</Button>
          <Button kind="ghost" busy={busy} onClick={refresh}>Re-apply equivalence master</Button>
        </div>
        {refusal && <div className="mt-8"><RefusalNotice message={refusal} rule="INGESTER ≠ ACCEPTOR" /></div>}
      </Card>

      <Card title="Ratings"
        right={<Tabs active={view} onChange={setView}
          tabs={[{ key: "live", label: `Live · ${live.length}` }, { key: "history", label: `History · ${history.length}` }]} />}>
        <AsyncState q={register} what="the external-ratings register">
          {() => (
            <DataTable id={`ext-ratings-${view}`} columns={cols} rows={view === "live" ? live : history}
              rowKey={(r) => String(r.id)} initialPageSize={10} initialSort={{ key: "id", dir: "desc" }}
              empty={view === "live"
                ? "No live agency rating yet — pull one from the agency feed above."
                : "No superseded or retained ratings yet."} />
          )}
        </AsyncState>
      </Card>

      <Card title="ECRA projection" sub="Which accepted rating the ECRA_MAPPING pack would consume. Read-only."
        right={<DeterministicBadge label="DETERMINISTIC · ADVISORY" />}>
        <Notice kind="info">
          <Unchanged label="OF RECORD · UNCHANGED" />{" "}Capital of record is unchanged — accepting or rejecting a rating never writes a capital figure.
          {capitalDeal
            ? <>{" "}See <NavLink showDisabled to="risklab" deal={capitalDeal} opts={{ focus: "tab:capital" }}>Risk Lab · Capital</NavLink> for {capitalDeal}.</>
            : <>{" "}See <NavLink showDisabled to="risklab" withoutDeal opts={{ focus: "tab:capital" }}>Risk Lab · Capital</NavLink> once this counterparty has a deal.</>}
        </Notice>
        <div className="mt-12">
          <AsyncState q={ecra} what="the ECRA projection">
            {(e: any) => {
              const items: Array<[ReactNode, ReactNode]> = [
                ["Resolved", e.resolved ? <StatusChip status="RESOLVED" tone="ok" /> : <StatusChip status="NOT RESOLVED" tone="neutral" />],
              ];
              if (e.resolved) {
                items.push(
                  ["Rating used", `${e.agencyCode ?? "—"} ${e.agencyScaleValue ?? ""} (${e.ratingType ?? "—"})`],
                  ["Internal equivalent", e.internalEquivalentGrade ? <GradeBadge grade={e.internalEquivalentGrade} /> : "—"],
                  ["ECRA bucket", `${e.ecraTable ?? "—"} · ${e.ecraBucket ?? "—"}`],
                  ["Pack risk weight", e.ecraRiskWeight == null ? "—" : fmt.pct(e.ecraRiskWeight, 0)],
                  ["Pack", e.ecraPackCode ? `${e.ecraPackCode} v${e.ecraPackVersion ?? "—"}` : "—"],
                );
              }
              items.push(["Basis", e.reason ?? e.selectionRule ?? "—"]);
              return <KeyValue items={items} />;
            }}
          </AsyncState>
        </div>
      </Card>
    </>
  );
}
