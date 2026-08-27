import { useState } from "react";
import { counterparty, sourceFeeds, fmt } from "../api";
import { useApp } from "../app-context";
import {
  AiBadge, Badge, Button, Card, type Col, DataTable, DeterministicBadge, EmptyState, Field,
  GovFlow, HumanBadge, Select, Stat, Toast, Unchanged, useAsync,
} from "../ui";

/**
 * Source Feeds — auto-populate the borrower profile from external source systems, land source
 * documents in the governed DMS, and review news / adverse-media signals.
 *
 * Every feed rides the canonical ingestion contract (Envelope → validate/map → idempotency guard)
 * and is SIMULATED by default, so the whole screen is demoable with no external system.
 *
 * The governance is the screen: an ingested value is ADVISORY with per-field provenance and is
 * NOT the borrower profile until a named human accepts it. The authoritative profile completeness
 * is shown beside the pending queue with an UNCHANGED tag precisely so the "an ingest moved
 * nothing" claim is visible, not just asserted in a test. A news signal is advisory too — it
 * raises an item for review and can never create, clear or reopen a screening hit.
 */

const DOC_TYPES = [
  "CERTIFICATE_OF_INCORPORATION",
  "GST_RETURN",
  "BUREAU_REPORT",
  "SHAREHOLDING_PATTERN",
  "AUDITED_FINANCIALS",
];

const NEWS_DISPOSITIONS = [
  { code: "NOTED", label: "Note it" },
  { code: "NOT_RELEVANT", label: "Not relevant" },
  { code: "REFERRED_TO_COMPLIANCE", label: "Refer to compliance" },
];

function fieldTone(status?: string): string {
  if (status === "ACCEPTED") return "ok";
  if (status === "REJECTED") return "bad";
  if (status === "SUPERSEDED") return "";
  return "warn";
}

function newsTone(status?: string): string {
  if (status === "NOT_RELEVANT") return "";
  if (status === "REFERRED_TO_COMPLIANCE") return "bad";
  if (status === "NOTED") return "ok";
  return "warn";
}

function categoryTone(category?: string): string {
  if (category === "GENERAL") return "";
  if (category === "CREDIT_EVENT" || category === "ADVERSE_MEDIA") return "bad";
  return "warn";
}

export default function SourceFeeds() {
  const { actor } = useApp();
  const cps = useAsync<any[]>(() => counterparty.list(), []);
  const [id, setId] = useState<string>("");
  const [docType, setDocType] = useState(DOC_TYPES[0]);
  const [busy, setBusy] = useState<string | null>(null);
  const [toast, setToast] = useState<{ text: string; err?: boolean } | null>(null);
  const [showClosed, setShowClosed] = useState(false);

  const cpId = id ? Number(id) : 0;

  const profile = useAsync<any>(async () => (cpId ? counterparty.profile(cpId) : null), [cpId]);
  const fields = useAsync<any[]>(async () => (cpId ? sourceFeeds.fields(cpId, true) : []), [cpId]);
  const docs = useAsync<any[]>(async () => (cpId ? sourceFeeds.sourceDocuments(cpId) : []), [cpId]);
  const news = useAsync<any[]>(async () => (cpId ? sourceFeeds.news(cpId, true) : []), [cpId]);

  const fieldRows = (fields.data ?? []).filter((f: any) => showClosed || f.status === "PENDING");
  const newsRows = news.data ?? [];
  const docRows = docs.data ?? [];
  const completeness = profile.data?.completeness;
  const pendingCount = (fields.data ?? []).filter((f: any) => f.status === "PENDING").length;
  const pendingNews = newsRows.filter((n: any) => n.reviewStatus === "PENDING_REVIEW").length;

  // `key` drives the per-control busy state (it must match the button's own `busy === …` test);
  // `label` is only the human-readable text for the toast.
  const act = async (key: string, label: string, fn: () => Promise<any>, after: Array<() => void>) => {
    setBusy(key);
    try {
      const out = await fn();
      const msg = Array.isArray(out?.results)
        ? `${label} — ${out.pendingFields} advisory field(s) pending, ${out.profileFieldsWritten} profile field(s) written`
        : `${label} — ${out?.message ?? "done"}`;
      setToast({ text: msg });
      after.forEach((r) => r());
    } catch (e: any) {
      setToast({ text: e.message, err: true });
    } finally {
      setBusy(null);
    }
  };

  const fieldCols: Col<any>[] = [
    { key: "fieldKey", header: "Profile field", render: (f) => <span className="mono">{f.fieldKey}</span>, value: (f) => f.fieldKey ?? "" },
    { key: "suggestedValue", header: "Sourced value", render: (f) => <b>{f.suggestedValue ?? "—"}</b>, value: (f) => f.suggestedValue ?? "" },
    { key: "evidence", header: "Evidence", render: (f) => <span className="muted">{f.evidence ?? "—"}</span>, value: (f) => f.evidence ?? "" },
    {
      key: "sourceSystem", header: "Source", value: (f) => f.sourceSystem ?? "",
      render: (f) => (
        <span>
          <span className="mono">{f.sourceSystem}</span>
          <br />
          <span className="muted">{f.sourceVendor}{f.simulated ? " · simulated" : ""}</span>
        </span>
      ),
    },
    { key: "sourceReference", header: "Source ref", render: (f) => <span className="mono">{f.sourceReference ?? "—"}</span>, value: (f) => f.sourceReference ?? "" },
    { key: "retrievedAt", header: "Retrieved", render: (f) => <span className="mono">{fmt.dateTime(f.retrievedAt)}</span>, value: (f) => f.retrievedAt ?? "" },
    {
      key: "status", header: "Status", value: (f) => f.status ?? "",
      render: (f) => (
        <span>
          <Badge kind={fieldTone(f.status)}>{f.status}</Badge>
          {f.reviewedBy && <span className="muted"> by {f.reviewedBy}</span>}
        </span>
      ),
    },
    {
      key: "act", header: "Human gate", value: () => "",
      render: (f) => f.status !== "PENDING" ? <span className="muted">—</span> : (
        <div className="btnrow">
          <Button busy={busy === `accept-${f.id}`}
            onClick={() => act(`accept-${f.id}`, `Accepted ${f.fieldKey}`,
              () => sourceFeeds.acceptField(f.id, undefined, actor),
              [fields.reload, profile.reload])}>Accept</Button>
          <Button kind="ghost" busy={busy === `reject-${f.id}`}
            onClick={() => act(`reject-${f.id}`, `Rejected ${f.fieldKey}`,
              () => sourceFeeds.rejectField(f.id, undefined, actor),
              [fields.reload])}>Reject</Button>
        </div>
      ),
    },
  ];

  const docCols: Col<any>[] = [
    { key: "docType", header: "Doc type", render: (d) => <span className="mono">{d.docType}</span>, value: (d) => d.docType ?? "" },
    { key: "filename", header: "Filename", render: (d) => d.filename, value: (d) => d.filename ?? "" },
    { key: "storedDocumentId", header: "DMS id", render: (d) => <span className="mono">#{d.storedDocumentId}</span>, value: (d) => d.storedDocumentId ?? 0 },
    { key: "sizeBytes", header: "Bytes", align: "right", render: (d) => d.sizeBytes, value: (d) => d.sizeBytes ?? 0 },
    { key: "sha256", header: "SHA-256", render: (d) => <span className="mono">{String(d.sha256 ?? "").slice(0, 16)}…</span>, value: (d) => d.sha256 ?? "" },
    {
      key: "source", header: "Provenance", value: (d) => d.sourceVendor ?? "",
      render: (d) => (
        <span>
          <span className="mono">{d.sourceSystem}</span>
          <br />
          <span className="muted">{d.sourceVendor}{d.simulated ? " · simulated" : ""}</span>
        </span>
      ),
    },
    { key: "retrievedAt", header: "Retrieved", render: (d) => <span className="mono">{fmt.dateTime(d.retrievedAt)}</span>, value: (d) => d.retrievedAt ?? "" },
  ];

  const newsCols: Col<any>[] = [
    { key: "headline", header: "Headline", render: (n) => <b>{n.headline}</b>, value: (n) => n.headline ?? "" },
    { key: "publisher", header: "Publisher", render: (n) => <span className="muted">{n.publisher ?? "—"}</span>, value: (n) => n.publisher ?? "" },
    { key: "publishedOn", header: "Published", render: (n) => fmt.date(n.publishedOn), value: (n) => n.publishedOn ?? "" },
    { key: "category", header: "Category", render: (n) => <Badge kind={categoryTone(n.category)}>{n.category}</Badge>, value: (n) => n.category ?? "" },
    { key: "sentiment", header: "Sentiment", render: (n) => <span className="mono">{n.sentiment}</span>, value: (n) => n.sentiment ?? "" },
    { key: "relevance", header: "Relevance", align: "right", render: (n) => (n.relevance ?? 0).toFixed(2), value: (n) => n.relevance ?? 0 },
    {
      key: "reviewStatus", header: "Review", value: (n) => n.reviewStatus ?? "",
      render: (n) => (
        <span>
          <Badge kind={newsTone(n.reviewStatus)}>{n.reviewStatus}</Badge>
          {n.reviewedBy && <span className="muted"> by {n.reviewedBy}</span>}
        </span>
      ),
    },
    {
      key: "act", header: "Human gate", value: () => "",
      render: (n) => n.reviewStatus !== "PENDING_REVIEW" ? <span className="muted">—</span> : (
        <div className="btnrow">
          {NEWS_DISPOSITIONS.map((d) => (
            <Button key={d.code} kind={d.code === "NOTED" ? "" : "ghost"} busy={busy === `news-${n.id}-${d.code}`}
              onClick={() => act(`news-${n.id}-${d.code}`, `News signal #${n.id} ${d.code}`,
                () => sourceFeeds.reviewNews(n.id, d.code, undefined, actor), [news.reload])}>
              {d.label}
            </Button>
          ))}
        </div>
      ),
    },
  ];

  return (
    <div className="stack">
      <Toast msg={toast} onClose={() => setToast(null)} />

      <Card
        title="Source Feeds"
        sub="Auto-populate the borrower profile from source systems, land source documents in the governed DMS, and review news / adverse-media signals. Every feed rides the canonical ingestion contract and is SIMULATED by default — no external system required."
        right={<DeterministicBadge label="DETERMINISTIC FEEDS" />}
      >
        <GovFlow
          ai="SOURCE FEED SUGGESTS · ADVISORY"
          human="NAMED HUMAN ACCEPTS"
          note="An ingested value carries per-field provenance and is never the authoritative profile value until accepted. An ingest writes zero profile fields."
        />
        <Field label="Counterparty">
          <Select
            value={id}
            onChange={setId}
            placeholder="— select counterparty —"
            options={(cps.data ?? []).map((c: any) => ({
              code: String(c.id),
              label: `${c.reference} · ${c.legalName} · ${c.jurisdiction ?? "—"}`,
            }))}
          />
        </Field>
        {cps.error && <div className="alert err">{cps.error}</div>}
      </Card>

      {!cpId && (
        <Card>
          <EmptyState glyph="⇩" title="Select a counterparty"
            sub="Pick the borrower whose profile you want to auto-populate from source systems." />
        </Card>
      )}

      {cpId > 0 && (
        <Card
          title="Auto-populate from source systems"
          sub="Corporate registry + GST/tax registration + credit bureau, each over its own connector and its own idempotency key. A replay of the same key is recognised and not applied twice."
          right={<AiBadge label="ADVISORY UNTIL ACCEPTED" />}
        >
          <div className="btnrow">
            <Button busy={busy === "run"}
              onClick={() => act("run", "Auto-populate", () => sourceFeeds.run(cpId, actor),
                [fields.reload, profile.reload])}>
              Auto-populate (registry + tax + bureau)
            </Button>
            <Button kind="ghost" busy={busy === "registry"}
              onClick={() => act("registry", "Registry pull",
                () => sourceFeeds.pullRegistry(cpId, actor), [fields.reload])}>
              Registry pull
            </Button>
            <Button kind="ghost" busy={busy === "gst"}
              onClick={() => act("gst", "GST / tax pull",
                () => sourceFeeds.pullGst(cpId, actor), [fields.reload])}>
              GST / tax pull
            </Button>
            <Button kind="ghost" busy={busy === "bureau"}
              onClick={() => act("bureau", "Bureau derive",
                () => sourceFeeds.deriveBureau(cpId, actor), [fields.reload])}>
              Derive from bureau report
            </Button>
          </div>

          <div className="ih-stats" style={{ marginTop: 12 }}>
            <Stat label="Advisory fields pending accept" value={pendingCount} />
            <Stat label="Authoritative profile complete"
              value={completeness ? `${completeness.overallPct}%` : "—"} />
            <Stat label="CDD sign-off"
              value={completeness ? (completeness.signOffBlocked ? "Blocked" : "Clear") : "—"} />
          </div>
          <div className="ih-note" style={{ marginTop: 10 }}>
            The profile figures above are the AUTHORITATIVE ones. An ingest never moves them —{" "}
            <Unchanged label="UNCHANGED BY INGEST" /> — only the Accept gate below does, and only for the
            field accepted. Fields a source feed may never propose (identity, statutory identifiers,
            risk flags) are excluded by a closed whitelist, so the completeness gate can never be
            satisfied entirely by an external system.
            {completeness?.blockingTabs?.length ? (
              <> Outstanding mandatory tab(s): <b>{completeness.blockingTabs.join(", ")}</b>.</>
            ) : null}
          </div>
        </Card>
      )}

      {cpId > 0 && (
        <Card
          title="Sourced profile fields"
          sub="Each row is one advisory value with its own provenance — source system, vendor, source reference and retrieved-at. Accept writes it onto the borrower profile under your name; Reject writes nothing."
          right={
            <div className="btnrow">
              <HumanBadge label="ACCEPT = AUTHORITATIVE WRITE" />
              <Button kind="ghost" onClick={() => setShowClosed(!showClosed)}>
                {showClosed ? "Hide closed" : "Show closed"}
              </Button>
            </div>
          }
        >
          {fields.error && <div className="alert err">{fields.error}</div>}
          <DataTable
            id="sf-sourced-fields"
            columns={fieldCols}
            rows={fieldRows}
            rowKey={(f) => String(f.id)}
            initialPageSize={15}
            empty={fields.loading
              ? <div className="loading">Loading…</div>
              : <EmptyState glyph="◇" title="Nothing sourced yet"
                  sub="Run an auto-populate above. Every sourced value lands here as advisory, pending your accept." />}
          />
        </Card>
      )}

      {cpId > 0 && (
        <Card
          title="Source documents → governed DMS"
          sub="A document fetched from a source system is stored in the SAME DMS lane as a human upload — same index, same backend, same SHA-256 — with its provenance recorded beside the obligor. Evidence only: it moves no figure and satisfies no gate."
          right={<DeterministicBadge label="ONE DOCUMENT STORE" />}
        >
          <div className="btnrow">
            <div style={{ minWidth: 260 }}>
              <Select value={docType} onChange={setDocType} options={DOC_TYPES} ariaLabel="Document type" />
            </div>
            <Button busy={busy === "document"}
              onClick={() => act("document", "Document fetch",
                () => sourceFeeds.pullDocument(cpId, docType, actor), [docs.reload])}>
              Fetch from source system
            </Button>
          </div>
          {docs.error && <div className="alert err">{docs.error}</div>}
          <DataTable
            id="sf-source-documents"
            columns={docCols}
            rows={docRows}
            rowKey={(d) => String(d.id)}
            initialPageSize={10}
            empty={docs.loading
              ? <div className="loading">Loading…</div>
              : <EmptyState glyph="▤" title="No source documents yet"
                  sub="Fetch one above — it lands in the DMS with its provenance attached." />}
          />
        </Card>
      )}

      {cpId > 0 && (
        <Card
          title="News / adverse media"
          sub="Advisory signals raised for named-human review. Deliberately NOT screening: a news item can never create, clear or reopen a screening hit, and it moves no rating, grade or KYC state. A 'refer to compliance' disposition is a referral note — the screening hit, if warranted, is still raised by a named human on the screening path."
          right={<AiBadge label="ADVISORY SIGNAL" />}
        >
          <GovFlow ai="FEED RAISES A SIGNAL" human="NAMED HUMAN DISPOSITIONS"
            note="No screening hit is created or resolved by this lane." />
          <div className="btnrow" style={{ marginTop: 8 }}>
            <Button busy={busy === "news"}
              onClick={() => act("news", "News pull",
                () => sourceFeeds.pullNews(cpId, actor), [news.reload])}>
              Pull news
            </Button>
            <span className="muted">{pendingNews} item(s) awaiting review</span>
          </div>
          {news.error && <div className="alert err">{news.error}</div>}
          <DataTable
            id="sf-news-signals"
            columns={newsCols}
            rows={newsRows}
            rowKey={(n) => String(n.id)}
            initialPageSize={10}
            empty={news.loading
              ? <div className="loading">Loading…</div>
              : <EmptyState glyph="≋" title="No news signals yet"
                  sub="Pull the news feed above. Items land as advisory, pending your review." />}
          />
        </Card>
      )}
    </div>
  );
}
