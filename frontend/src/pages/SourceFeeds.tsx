/**
 * Source Feeds — auto-populate the counterparty profile from external source systems, land source
 * documents in the governed DMS, and review news / adverse-media signals (contract §2.3: a
 * counterparty-scoped screen; lanes source · det · human).
 *
 * Every feed rides the canonical ingestion contract (Envelope → validate/map → idempotency guard)
 * and is SIMULATED by default. An ingested value is admitted DATA with per-field provenance — not a
 * model's output — and it is NOT the profile until a named human accepts it. The profile
 * completeness of record is shown beside the pending queue as UNCHANGED, so "an ingest moved
 * nothing" is visible. A news signal is advisory: it can never create, clear or reopen a screening
 * hit.
 */
import { useState } from "react";
import { counterparty, fmt, sourceFeeds } from "../api";
import { useApp } from "../app-context";
import {
  AsyncState, Button, Card, CodeSelect, type Col, DataTable, EmptyState, Field, Fold, GovFlow, GovSplit,
  HumanBadge, NavLink, Notice, PageHeader, RefusalNotice, RequireCounterparty, SourceBadge, Stat, StatGrid,
  StatusChip, Tabs, useAction, useAsync,
} from "../ui";
import { sizeLabel } from "./onboarding-shared";

const NEWS_DISPOSITIONS = [
  { code: "NOTED", label: "Note it" },
  { code: "NOT_RELEVANT", label: "Not relevant" },
  { code: "REFERRED_TO_COMPLIANCE", label: "Refer to compliance" },
];

export default function SourceFeeds() {
  return (
    <div className="grid">
      <PageHeader lanes={["human", "det", "source"]} context="counterparty" />
      <RequireCounterparty sub="Choose the counterparty whose profile you want to auto-populate from source systems.">
        {(cpRef, cp) => <SourceFeedsBody key={cpRef} cpId={Number(cp.id)} cpRef={String(cp.reference ?? cpRef)} />}
      </RequireCounterparty>
    </div>
  );
}

function SourceFeedsBody({ cpId, cpRef }: { cpId: number; cpRef: string }) {
  const { actor } = useApp();
  const { run, busy, refusal } = useAction();
  const [docKind, setDocKind] = useState("");
  const [fieldView, setFieldView] = useState("pending");
  // A fetch / pull opens its list, so the person sees what landed.
  const [docsOpen, setDocsOpen] = useState(false);
  const [newsOpen, setNewsOpen] = useState(false);

  const profile = useAsync<any>(() => counterparty.profile(cpId), [cpId]);
  const fields = useAsync<any[]>(() => sourceFeeds.fields(cpId, true), [cpId]);
  const docs = useAsync<any[]>(() => sourceFeeds.sourceDocuments(cpId), [cpId]);
  const news = useAsync<any[]>(() => sourceFeeds.news(cpId, true), [cpId]);

  const allFields = fields.data ?? [];
  const fieldRows = fieldView === "pending" ? allFields.filter((f: any) => f.status === "PENDING") : allFields;
  const pendingCount = allFields.filter((f: any) => f.status === "PENDING").length;
  const newsRows = news.data ?? [];
  const pendingNews = newsRows.filter((n: any) => n.reviewStatus === "PENDING_REVIEW").length;
  const completeness = profile.data?.completeness;

  const ingestMsg = (label: string) => (out: any) => (Array.isArray(out?.results)
    ? `${label} — ${out.pendingFields ?? 0} sourced field(s) pending, ${out.profileFieldsWritten ?? 0} profile field(s) written`
    : `${label} — ${out?.message ?? "done"}`);
  const ingest = (label: string, fn: () => Promise<any>, reload: () => void) =>
    run(fn, { success: ingestMsg(label), reload });
  const reloadFields = () => { fields.reload(); profile.reload(); };

  const accept = (f: any) => run((input) => sourceFeeds.acceptField(f.id, (input?.note as string)?.trim() || undefined, actor), {
    confirm: {
      title: `Accept ${f.fieldKey}?`,
      body: `Writes "${f.suggestedValue ?? ""}" onto the counterparty profile under your name — the only authoritative write on this screen.`,
      confirmLabel: "Accept",
      fields: [{ name: "note", label: "Note (optional)", kind: "textarea" }],
    },
    success: `Accepted ${f.fieldKey}`,
    reload: reloadFields,
  });
  const reject = (f: any) => run((input) => sourceFeeds.rejectField(f.id, String(input?.reason ?? "").trim(), actor), {
    confirm: {
      title: `Reject ${f.fieldKey}?`,
      body: "Nothing is written to the profile; the sourced value stays in the register as rejected.",
      confirmLabel: "Reject", tone: "danger",
      fields: [{ name: "reason", label: "Reason", kind: "textarea", required: true }],
    },
    success: `Rejected ${f.fieldKey}`,
    reload: fields.reload,
  });
  const disposition = (n: any, d: { code: string; label: string }) => run(
    (input) => sourceFeeds.reviewNews(n.id, d.code, (input?.note as string)?.trim() || undefined, actor), {
      confirm: {
        title: `${d.label}: "${n.headline}"?`,
        body: d.code === "REFERRED_TO_COMPLIANCE"
          ? "A referral note only. If a screening hit is warranted, a named human raises it on the counterparty's Screening tab."
          : "Records your disposition of this signal. No screening hit, rating or KYC state moves.",
        confirmLabel: d.label,
        fields: [{ name: "note", label: "Note (optional)", kind: "textarea" }],
      },
      success: `News signal #${n.id}: ${d.label.toLowerCase()}`,
      reload: news.reload,
    });

  const fieldCols: Col<any>[] = [
    { key: "fieldKey", header: "Profile field", nowrap: true, render: (f) => <span className="ref">{f.fieldKey}</span> },
    { key: "suggestedValue", header: "Sourced value", value: (f) => f.suggestedValue ?? "", render: (f) => <b>{f.suggestedValue ?? "—"}</b> },
    { key: "evidence", header: "Evidence", value: (f) => f.evidence ?? "", render: (f) => <span className="small muted">{f.evidence ?? "—"}</span> },
    {
      key: "sourceSystem", header: "Source", value: (f) => `${f.sourceSystem ?? ""} ${f.sourceVendor ?? ""}`,
      render: (f) => (
        <span>
          <SourceBadge source={f.sourceSystem || "SOURCE SYSTEM"} simulated={!!f.simulated} />
          {f.sourceVendor && <div className="small muted">{f.sourceVendor}</div>}
        </span>
      ),
    },
    { key: "sourceReference", header: "Source ref", nowrap: true, value: (f) => f.sourceReference ?? "", render: (f) => <span className="ref">{f.sourceReference ?? "—"}</span> },
    { key: "retrievedAt", header: "Retrieved", nowrap: true, value: (f) => f.retrievedAt ?? "", render: (f) => fmt.dateTime(f.retrievedAt) },
    {
      key: "status", header: "Status", value: (f) => f.status ?? "",
      render: (f) => (
        <span>
          <StatusChip status={f.status} />
          {f.reviewedBy && <div className="small muted">by {f.reviewedBy}</div>}
          {f.status === "ACCEPTED" && (
            <div><NavLink to="counterparties" opts={{ cp: cpRef, focus: "tab:profile" }}>On the profile</NavLink></div>
          )}
        </span>
      ),
    },
    {
      key: "act", header: "Human gate", sortable: false, filterable: false, csv: false,
      render: (f) => f.status !== "PENDING" ? <span className="muted">—</span> : (
        <div className="row gap-6">
          <Button size="sm" busy={busy} onClick={() => accept(f)}>Accept</Button>
          <Button size="sm" kind="ghost" busy={busy} onClick={() => reject(f)}>Reject</Button>
        </div>
      ),
    },
  ];

  const docCols: Col<any>[] = [
    { key: "docType", header: "Document kind", nowrap: true, render: (d) => <span className="ref">{d.docType}</span> },
    { key: "filename", header: "Filename", render: (d) => d.filename ?? "—" },
    { key: "storedDocumentId", header: "DMS id", nowrap: true, value: (d) => d.storedDocumentId ?? 0, render: (d) => <span className="ref">#{d.storedDocumentId}</span> },
    { key: "sizeBytes", header: "Size", align: "right", nowrap: true, value: (d) => d.sizeBytes ?? 0, render: (d) => sizeLabel(d.sizeBytes) },
    { key: "sha256", header: "SHA-256", nowrap: true, value: (d) => d.sha256 ?? "", render: (d) => <span className="ref" title={d.sha256}>{String(d.sha256 ?? "").slice(0, 16)}…</span> },
    {
      key: "source", header: "Provenance", value: (d) => `${d.sourceSystem ?? ""} ${d.sourceVendor ?? ""}`,
      render: (d) => (
        <span>
          <SourceBadge source={d.sourceSystem || "SOURCE SYSTEM"} simulated={!!d.simulated} />
          {d.sourceVendor && <div className="small muted">{d.sourceVendor}</div>}
        </span>
      ),
    },
    { key: "retrievedAt", header: "Retrieved", nowrap: true, value: (d) => d.retrievedAt ?? "", render: (d) => fmt.dateTime(d.retrievedAt) },
  ];

  const newsCols: Col<any>[] = [
    {
      key: "headline", header: "Headline", value: (n) => n.headline ?? "",
      render: (n) => (
        <span>
          <b>{n.headline}</b>
          {n.simulated && <div><SourceBadge source={n.publisher || "NEWS FEED"} simulated /></div>}
        </span>
      ),
    },
    { key: "publisher", header: "Publisher", render: (n) => <span className="muted">{n.publisher ?? "—"}</span> },
    { key: "publishedOn", header: "Published", nowrap: true, value: (n) => n.publishedOn ?? "", render: (n) => fmt.date(n.publishedOn) },
    {
      key: "category", header: "Category", value: (n) => n.category ?? "",
      // Context override (§5): a news category is not a workflow status; adverse categories read bad.
      render: (n) => <StatusChip status={n.category} tone={/CREDIT_EVENT|ADVERSE_MEDIA/.test(String(n.category ?? "")) ? "bad" : "neutral"} />,
    },
    { key: "sentiment", header: "Sentiment", render: (n) => <span className="ref">{n.sentiment ?? "—"}</span> },
    { key: "relevance", header: "Relevance", align: "right", value: (n) => n.relevance ?? 0, render: (n) => (n.relevance ?? 0).toFixed(2) },
    {
      key: "reviewStatus", header: "Review", value: (n) => n.reviewStatus ?? "",
      render: (n) => (
        <span>
          {/* Context override (§5): PENDING_REVIEW awaits a human (warn); a referral is open work (warn); NOTED is done (ok). */}
          <StatusChip status={n.reviewStatus}
            tone={n.reviewStatus === "NOTED" ? "ok" : n.reviewStatus === "PENDING_REVIEW" || n.reviewStatus === "REFERRED_TO_COMPLIANCE" ? "warn" : undefined} />
          {n.reviewedBy && <div className="small muted">by {n.reviewedBy}</div>}
          {n.reviewStatus === "REFERRED_TO_COMPLIANCE" && (
            <div><NavLink to="counterparties" opts={{ cp: cpRef, focus: "tab:screening" }}>Screening</NavLink></div>
          )}
        </span>
      ),
    },
    {
      key: "act", header: "Human gate", sortable: false, filterable: false, csv: false,
      render: (n) => n.reviewStatus !== "PENDING_REVIEW" ? <span className="muted">—</span> : (
        <div className="row gap-6">
          {NEWS_DISPOSITIONS.map((d) => (
            <Button key={d.code} size="sm" kind={d.code === "NOTED" ? undefined : "ghost"} busy={busy} onClick={() => disposition(n, d)}>
              {d.label}
            </Button>
          ))}
        </div>
      ),
    },
  ];

  return (
    <>
      {refusal && <RefusalNotice message={refusal} />}

      <Card
        title="Auto-populate from source systems"
        sub="Corporate registry, GST / tax registration and credit bureau — each over its own connector."
        right={
          <GovFlow lane="source" ai="SOURCE FEED PROPOSES" human="NAMED HUMAN DECIDES"
            note="ACCEPT = AUTHORITATIVE WRITE — an ingest writes zero profile fields" />
        }
      >
        <div className="row">
          <Button busy={busy} onClick={() => ingest("Auto-populate", () => sourceFeeds.run(cpId, actor), reloadFields)}>
            Auto-populate (registry + tax + bureau)
          </Button>
          <Button kind="ghost" busy={busy} onClick={() => ingest("Registry pull", () => sourceFeeds.pullRegistry(cpId, actor), fields.reload)}>
            Pull registry record
          </Button>
          <Button kind="ghost" busy={busy} onClick={() => ingest("GST / tax pull", () => sourceFeeds.pullGst(cpId, actor), fields.reload)}>
            Pull GST / tax record
          </Button>
          <Button kind="ghost" busy={busy} onClick={() => ingest("Bureau derive", () => sourceFeeds.deriveBureau(cpId, actor), fields.reload)}>
            Derive from bureau report
          </Button>
        </div>

        <div className="mt-12">
          <GovSplit
            advisoryLane="source"
            advisoryLabel="SOURCED · PENDING ACCEPT"
            advisory={
              <StatGrid>
                <Stat label="Sourced fields pending" value={fields.data ? pendingCount : "—"} tone={pendingCount > 0 ? "warn" : undefined} />
              </StatGrid>
            }
            authLabel="COUNTERPARTY PROFILE · OF RECORD"
            authBadgeLabel="OF RECORD"
            auth={
              <AsyncState q={profile} what="the profile completeness">
                {() => (
                  <StatGrid>
                    <Stat label="Profile complete" value={completeness ? `${completeness.overallPct}%` : "—"} />
                    <Stat label="CDD sign-off" value={completeness ? (completeness.signOffBlocked ? "Blocked" : "Clear") : "—"}
                      tone={completeness?.signOffBlocked ? "bad" : undefined} />
                  </StatGrid>
                )}
              </AsyncState>
            }
          />
        </div>
        {completeness?.blockingTabs?.length ? (
          <div className="small mt-8">Outstanding mandatory tab(s): <b>{completeness.blockingTabs.join(", ")}</b>.</div>
        ) : null}
        <Fold label="Show how an ingest is governed">
          <Notice kind="info">
            An ingest never moves the profile figures of record — only Accept below does, and only for the field accepted. Fields a
            source feed may never propose (identity, statutory identifiers, risk flags) are excluded by a closed whitelist, so the
            completeness gate can never be satisfied entirely by an external system. Each connector carries its own idempotency
            key: a replay of the same key is recognised and not applied twice.
          </Notice>
        </Fold>
      </Card>

      <Card
        title="Sourced profile fields"
        sub="Each row is one sourced value with its own provenance. Accept writes it onto the profile under your name; Reject writes nothing."
        right={<HumanBadge label="NAMED HUMAN DECIDES" />}
      >
        <Fold label="Show the sourced fields" count={fields.data ? allFields.length : null} defaultOpen={pendingCount > 0 || !!fields.error}>
          <Tabs active={fieldView} onChange={setFieldView}
            tabs={[{ key: "pending", label: `Pending (${pendingCount})` }, { key: "all", label: `All (${allFields.length})` }]} />
          <DataTable id="sf-sourced-fields" columns={fieldCols} rows={fieldRows} rowKey={(f: any) => String(f.id)}
            loading={fields.loading} error={fields.error} initialPageSize={15}
            empty={<EmptyState glyph="◇" title={fieldView === "pending" ? "Nothing pending" : "Nothing sourced yet"}
              sub="Run an auto-populate above. Every sourced value lands here, pending your Accept." />} />
        </Fold>
      </Card>

      <Card
        title="Source documents → governed DMS"
        sub="A document fetched from a source system lands in the same DMS lane as a human upload — same index, same store, same SHA-256 — with its provenance recorded. Evidence only: it moves no figure and satisfies no gate."
      >
        <div className="form-grid">
          <Field label="Document kind">
            <CodeSelect domain="DOC_KIND" value={docKind} onChange={setDocKind} placeholder="Select a document kind" ariaLabel="Document kind" />
          </Field>
        </div>
        <div className="row">
          <Button busy={busy} disabled={!docKind}
            onClick={() => ingest("Document fetch", () => sourceFeeds.pullDocument(cpId, docKind, actor), () => { docs.reload(); setDocsOpen(true); })}>
            Fetch from source system
          </Button>
          <span className="small muted">
            Fetched documents also appear on the counterparty's{" "}
            <NavLink to="counterparties" opts={{ cp: cpRef, focus: "tab:documents" }}>Documents tab</NavLink>.
          </span>
        </div>
        <Fold label="Show the source documents" count={docs.data ? docs.data.length : null} forceOpen={docsOpen || !!docs.error}>
          <DataTable id="sf-source-documents" columns={docCols} rows={docs.data ?? []} rowKey={(d: any) => String(d.id)}
            loading={docs.loading} error={docs.error} initialPageSize={10}
            empty={<EmptyState glyph="▤" title="No source documents yet"
              sub="Fetch one above — it lands in the DMS with its provenance attached." />} />
        </Fold>
      </Card>

      <Card
        title="News and adverse media"
        sub="Signals raised for a named human's review. Deliberately not screening: a news item never creates, clears or reopens a screening hit, and moves no rating, grade or KYC state."
        right={<GovFlow lane="source" ai="FEED RAISES A SIGNAL" human="NAMED HUMAN DECIDES" note="no screening hit is created or resolved here" />}
      >
        <div className="row">
          <Button busy={busy} onClick={() => ingest("News pull", () => sourceFeeds.pullNews(cpId, actor), () => { news.reload(); setNewsOpen(true); })}>Pull news</Button>
          <span className="small muted">{news.data ? `${pendingNews} item(s) awaiting review` : ""}</span>
        </div>
        <Fold label="Show the news signals" count={news.data ? newsRows.length : null}
          defaultOpen={pendingNews > 0 || !!news.error} forceOpen={newsOpen}>
          <Notice kind="info">
            "Refer to compliance" is a referral note. If a screening hit is warranted, a named human raises it on the{" "}
            <NavLink to="counterparties" opts={{ cp: cpRef, focus: "tab:screening" }}>Screening tab</NavLink>.
          </Notice>
          <DataTable id="sf-news-signals" columns={newsCols} rows={newsRows} rowKey={(n: any) => String(n.id)}
            loading={news.loading} error={news.error} initialPageSize={10}
            empty={<EmptyState glyph="≋" title="No news signals yet"
              sub="Pull the news feed above. Items land pending your review." />} />
        </Fold>
      </Card>
    </>
  );
}
