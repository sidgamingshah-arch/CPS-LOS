/**
 * Company Rating — the per-obligor rating DOCUMENT (the last of the five rating reports).
 *
 * This is a report a credit officer reads top-to-bottom, not a dashboard: identity → the
 * authoritative grade → the scorecard factors that produced it → who moved/signed it → capital →
 * pricing → where the obligor sits against its peers → the grade history.
 *
 * Governance stance stated on the screen, not just here:
 *  - every figure is DETERMINISTIC and ASSEMBLED — quoted verbatim from an authoritative row.
 *    No AI touches this document, so it carries `DeterministicBadge` + `Unchanged`, never `AiBadge`;
 *  - a degraded section is VISIBLE. The server publishes a status per section
 *    (AVAILABLE / NOT_APPLICABLE / UNAVAILABLE) and this page renders every non-AVAILABLE one as an
 *    explicit notice naming the upstream and the reason. A rating document that silently dropped its
 *    peer section would still look complete — that is the failure mode this guards against.
 *
 * Print/PDF reuses the existing dependency-free print pipeline's window helper
 * (`printing.openHtmlWindow` — blob URL, `noopener`, auto-print, revoked object URL). The
 * server-side `/print` endpoints in decision-service render artifacts that are STORED as HTML; this
 * document is JSON, so the standalone page is composed here from the already-fetched payload and
 * handed to the same helper rather than duplicating that HTML shell into risk-service.
 */
import { useMemo, useState } from "react";
import {
  companyRating, fmt, origination, printing,
  type CompanyRatingFactor, type CompanyRatingMovement, type CompanyRatingPeerMetric,
  type CompanyRatingReport, type CompanyRatingSection,
} from "../api";
import { useApp } from "../app-context";
import {
  Badge, Button, Card, Col, DataTable, DeterministicBadge, EmptyState, Field, GradeBadge, InfoDot,
  Select, Stat, Unchanged, useAsync,
} from "../ui";

/* ─────────────────────────── section-status helpers ─────────────────────────── */

const sectionOf = (r: CompanyRatingReport | null, key: string): CompanyRatingSection | undefined =>
  r?.sections?.find((s) => s.key === key);

/**
 * The explicit notice for a section the server could not fill. UNAVAILABLE (an outage) is an ERROR
 * — the reader must not mistake it for "no data"; NOT_APPLICABLE (the source is healthy and simply
 * has nothing for this subject) is an informational note.
 */
function SectionNotice({ section }: { section?: CompanyRatingSection }) {
  if (!section || section.status === "AVAILABLE") return null;
  const outage = section.status === "UNAVAILABLE";
  return (
    <div className={`alert ${outage ? "err" : "info"}`}>
      <b>{section.label} — {outage ? "UNAVAILABLE" : "NOT APPLICABLE"}</b>
      {" · "}
      <span className="mono">{section.source}</span>
      {section.detail ? <> — {section.detail}</> : null}
      {outage && (
        <>
          {" "}
          This section could not be read. It is reported here rather than rendered as absent data.
        </>
      )}
    </div>
  );
}

/** Roll the non-AVAILABLE sections up to the head of the report so nothing is missed by scrolling. */
function DegradedBanner({ sections }: { sections: CompanyRatingSection[] }) {
  const degraded = sections.filter((s) => s.status !== "AVAILABLE");
  if (degraded.length === 0) {
    return (
      <div className="alert ok">
        Complete document — all {sections.length} sections assembled.
      </div>
    );
  }
  const outages = degraded.filter((s) => s.status === "UNAVAILABLE");
  return (
    <div className={`alert ${outages.length > 0 ? "err" : "info"}`}>
      <b>
        {degraded.length} of {sections.length} section(s) could not be filled
        {outages.length > 0 ? ` — ${outages.length} upstream outage(s)` : ""}
      </b>
      <ul style={{ margin: "6px 0 0 18px", padding: 0 }}>
        {degraded.map((s) => (
          <li key={s.key}>
            {s.label} — <b>{s.status}</b> (<span className="mono">{s.source}</span>)
            {s.detail ? <>: {s.detail}</> : null}
          </li>
        ))}
      </ul>
    </div>
  );
}

/* ─────────────────────────── formatting ─────────────────────────── */

const dash = "—";
const money = (v: number | null | undefined, ccy: string | null | undefined) =>
  v == null ? dash : fmt.money(v, ccy ?? "");
const pct = (v: number | null | undefined, dp = 2) => (v == null ? dash : fmt.pct(v, dp));
const num = (v: number | null | undefined, dp = 2) => (v == null ? dash : fmt.num(v, dp));
const when = (v: string | null | undefined) => (v ? new Date(v).toLocaleString() : dash);

/** A history movement plus its position, so the table key is unique even on identical content. */
type HistoryRow = CompanyRatingMovement & { _i: number };

function movementKind(event: string): string {
  if (event === "OVERRIDDEN") return "warn";
  if (event === "CONFIRMED") return "ok";
  return "info";
}

/* ─────────────────────────── print rendering ─────────────────────────── */

/** HTML-escape every interpolated value — the payload carries free-text notes and actor names. */
function esc(v: unknown): string {
  return String(v ?? dash)
    .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;").replace(/'/g, "&#39;");
}

const PRINT_CSS = `
*{box-sizing:border-box}
html,body{margin:0;padding:0;background:#eef1f5;color:#1a1f2b;font-size:12.5px;line-height:1.5;
 font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Helvetica,Arial,sans-serif}
.toolbar{position:sticky;top:0;display:flex;align-items:center;gap:14px;justify-content:flex-end;
 padding:10px 16px;background:#0d1b2a;color:#e8eef6}
.toolbar .tbnote{margin-right:auto;font-size:11px;opacity:.85}
.toolbar button{background:#3b82f6;color:#fff;border:0;border-radius:6px;padding:8px 16px;
 font-size:12.5px;font-weight:600;cursor:pointer}
.page{max-width:860px;margin:18px auto;background:#fff;padding:34px 40px;box-shadow:0 2px 14px rgba(13,27,42,.12)}
.letterhead{display:flex;align-items:center;justify-content:space-between;gap:20px;
 border-bottom:2px solid #0d1b2a;padding-bottom:12px}
.brand{display:flex;align-items:center;gap:10px}
.brand .mark{display:inline-flex;align-items:center;justify-content:center;width:30px;height:30px;
 border-radius:7px;background:#0d1b2a;color:#fff;font-weight:800;font-size:17px}
.brand .name{font-weight:800;letter-spacing:.14em;font-size:15px;color:#0d1b2a}
.promise{font-size:10px;color:#5b6472;text-align:right;max-width:360px;text-transform:uppercase;letter-spacing:.04em}
.gov{margin:16px 0 8px;padding:12px 14px;background:#f6f8fb;border:1px solid #e3e8ef;border-radius:8px}
.chips{display:flex;flex-wrap:wrap;gap:8px}
.chip{display:inline-block;font-size:10px;font-weight:700;letter-spacing:.05em;padding:4px 9px;
 border-radius:999px;border:1px solid}
.chip.det{background:#e8f1fe;color:#1a5fbf;border-color:#c3ddf9}
.chip.unch{background:#e9f8ef;color:#137a43;border-color:#bfe7cf}
.gov .note{margin-top:10px;font-size:11px;color:#3a4453}
h1{font-size:19px;margin:16px 0 4px}
h2{font-size:14px;margin:20px 0 6px;padding-bottom:4px;border-bottom:1px solid #e3e8ef;page-break-after:avoid}
section{page-break-inside:avoid}
table{width:100%;border-collapse:collapse;margin:6px 0;font-size:11.5px}
th,td{border:1px solid #e3e8ef;padding:5px 7px;text-align:left;vertical-align:top}
th{background:#f6f8fb;font-weight:600}
td.n,th.n{text-align:right;font-variant-numeric:tabular-nums}
.kv td:first-child{width:34%;color:#5b6472}
.warnbox{margin:6px 0;padding:8px 10px;border-radius:6px;background:#fff7e6;border:1px solid #ffe2a8;color:#8a5a12;font-size:11.5px}
.errbox{margin:6px 0;padding:8px 10px;border-radius:6px;background:#fdecef;border:1px solid #f2c3cc;color:#8c0019;font-size:11.5px}
.docfoot{margin-top:22px;padding-top:10px;border-top:1px solid #e3e8ef;font-size:10.5px;color:#5b6472}
@media print{.toolbar{display:none}body{background:#fff}.page{box-shadow:none;margin:0;max-width:none;padding:0}}
`;

function kvTable(rows: [string, string][]): string {
  return `<table class="kv"><tbody>${rows
    .map(([k, v]) => `<tr><td>${esc(k)}</td><td>${esc(v)}</td></tr>`)
    .join("")}</tbody></table>`;
}

/** Compose the standalone, print-optimised document from the already-fetched payload. */
function buildPrintHtml(r: CompanyRatingReport): string {
  const ccy = r.obligor?.currency ?? "";
  const parts: string[] = [];

  parts.push(`<h1>Company Rating — ${esc(r.obligor?.counterpartyName ?? r.applicationReference)}</h1>`);

  const degraded = r.sections.filter((s) => s.status !== "AVAILABLE");
  if (degraded.length > 0) {
    parts.push(
      `<div class="${degraded.some((s) => s.status === "UNAVAILABLE") ? "errbox" : "warnbox"}">` +
      `<b>${degraded.length} of ${r.sections.length} section(s) could not be filled.</b><ul>` +
      degraded.map((s) => `<li>${esc(s.label)} — <b>${esc(s.status)}</b> (${esc(s.source)})`
        + (s.detail ? `: ${esc(s.detail)}` : "") + `</li>`).join("") +
      `</ul></div>`,
    );
  }

  parts.push(`<section><h2>Obligor</h2>`);
  parts.push(r.obligor
    ? kvTable([
      ["Counterparty", `${r.obligor.counterpartyName ?? dash} (${r.obligor.counterpartyRef ?? dash})`],
      ["Application", r.applicationReference],
      ["Jurisdiction", r.obligor.jurisdiction ?? dash],
      ["Segment / sector", `${r.obligor.segment ?? dash} · ${r.obligor.sector ?? dash}`],
      ["Facility", `${r.obligor.facilityType ?? dash} · ${money(r.obligor.requestedAmount, ccy)} · ${r.obligor.tenorMonths} months`],
      ["Security", r.obligor.secured
        ? `${r.obligor.collateralType ?? "SECURED"} · ${money(r.obligor.collateralValue, ccy)}`
        : "UNSECURED"],
      ["Spread confirmed", r.obligor.spreadConfirmed ? "Yes" : "No"],
    ])
    : `<div class="errbox">Obligor identity could not be read from origination-service.</div>`);
  parts.push(`</section>`);

  parts.push(`<section><h2>Rating of record</h2>`);
  parts.push(kvTable([
    ["Final grade", r.rating.finalGrade],
    ["Model grade", r.rating.modelGrade],
    ["Model score", num(r.rating.modelScore, 2)],
    ["PD", pct(r.rating.pd, 4)],
    ["LGD", pct(r.rating.lgd, 2)],
    ["EAD", money(r.rating.ead, ccy)],
    ["Investment grade", r.rating.investmentGrade ? "Yes" : "No"],
    ["Grade source", r.rating.gradeSource ?? dash],
    ["Scorecard pack", r.rating.scorecardSource ?? dash],
    ["PD map / LGD map", `${r.rating.pdSource ?? dash} · ${r.rating.lgdSource ?? dash}`],
    ["Philosophy", r.rating.philosophy ?? dash],
    ["Rated at", when(r.rating.ratedAt)],
    ["Scoring runs", String(r.rating.scoringRuns)],
  ]));
  parts.push(`</section>`);

  parts.push(`<section><h2>Scorecard factors</h2>`);
  if (r.scorecard) {
    parts.push(
      `<table><thead><tr><th>Factor</th><th class="n">Value</th><th class="n">Score</th>` +
      `<th class="n">Weight</th><th class="n">Contribution</th><th class="n">Share</th></tr></thead><tbody>` +
      r.scorecard.factors.map((f) => `<tr><td>${esc(f.factor)}</td>` +
        `<td class="n">${esc(num(f.value, 4))}</td><td class="n">${esc(num(f.score, 2))}</td>` +
        `<td class="n">${esc(num(f.weight, 3))}</td><td class="n">${esc(num(f.contribution, 4))}</td>` +
        `<td class="n">${esc(pct(f.contributionShare, 1))}</td></tr>`).join("") +
      `<tr><th>Total</th><th class="n"></th><th class="n"></th>` +
      `<th class="n">${esc(num(r.scorecard.weightTotal, 3))}</th>` +
      `<th class="n">${esc(num(r.scorecard.contributionTotal, 4))}</th><th class="n"></th></tr>` +
      `</tbody></table>` +
      `<div class="${r.scorecard.internallyConsistent ? "" : "errbox"}">` +
      `Stored factor total ${esc(num(r.scorecard.totalScore, 4))} · variance ` +
      `${esc(num(r.scorecard.contributionVariance, 6))} · ` +
      `${r.scorecard.internallyConsistent ? "internally consistent" : "INCONSISTENT — investigate"}</div>`,
    );
  } else {
    parts.push(`<div class="warnbox">The stored rating carries no factor breakdown.</div>`);
  }
  parts.push(`</section>`);

  parts.push(`<section><h2>Override &amp; approval provenance</h2>`);
  parts.push(kvTable([
    ["Overridden", r.provenance.overridden ? "Yes" : "No"],
    ["Notches", r.provenance.overridden ? String(r.provenance.overrideNotches) : dash],
    ["Reason code", r.provenance.reasonCode ?? dash],
    ["Override note", r.provenance.overrideNote ?? dash],
    ["Overridden by", r.provenance.overriddenBy ?? dash],
    ["Escalated", r.provenance.escalated ? "Yes" : "No"],
    ["Approval required", r.provenance.approvalRequired == null
      ? dash : (r.provenance.approvalRequired ? "Yes" : "No")],
    ["Required authority", r.provenance.requiredAuthority ?? dash],
    ["Approval status", r.provenance.approvalStatus],
    ["Confirmed", r.provenance.confirmed ? "Yes" : "No"],
    ["Confirmed by", r.provenance.confirmedBy ?? dash],
    ["Confirmed at", when(r.provenance.confirmedAt)],
  ]));
  parts.push(`</section>`);

  parts.push(`<section><h2>Capital &amp; RWA</h2>`);
  parts.push(r.capital
    ? kvTable([
      ["Exposure class", r.capital.exposureClass ?? dash],
      ["EAD", money(r.capital.ead, ccy)],
      ["Base / applied risk weight", `${pct(r.capital.baseRiskWeight, 2)} → ${pct(r.capital.appliedRiskWeight, 2)}`],
      ["RWA", money(r.capital.rwa, ccy)],
      ["RWA density", pct(r.capital.rwaDensity, 2)],
      ["Capital required", money(r.capital.capitalRequired, ccy)],
      ["Secured / unsecured", `${money(r.capital.securedPortion, ccy)} / ${money(r.capital.unsecuredPortion, ccy)}`],
      ["Rule packs", `${r.capital.capitalPack ?? dash} · ${r.capital.ecraPack ?? dash}`],
      ["Computed at", when(r.capital.computedAt)],
    ])
    : `<div class="warnbox">${esc(sectionOf(r, "capital")?.detail ?? "No capital result.")}</div>`);
  parts.push(`</section>`);

  parts.push(`<section><h2>RAROC pricing of record</h2>`);
  parts.push(r.pricing
    ? kvTable([
      ["Recommended rate", pct(r.pricing.recommendedRate, 3)],
      ["RAROC vs hurdle", `${pct(r.pricing.raroc, 2)} vs ${pct(r.pricing.hurdleRaroc, 2)}`],
      ["Below hurdle", r.pricing.belowHurdle ? "YES — escalation required" : "No"],
      ["Expected loss", money(r.pricing.expectedLoss, ccy)],
      ["Capital charge", money(r.pricing.capitalCharge, ccy)],
      ["Cost of funds / opex", `${money(r.pricing.costOfFundsAmount, ccy)} / ${money(r.pricing.opexAmount, ccy)}`],
      ["Computed at", when(r.pricing.computedAt)],
    ])
    : `<div class="warnbox">${esc(sectionOf(r, "pricing")?.detail ?? "No pricing result.")}</div>`);
  parts.push(`</section>`);

  parts.push(`<section><h2>Peer positioning</h2>`);
  if (r.peers) {
    parts.push(
      `<div>Cohort basis ${esc(r.peers.basis)} · ${r.peers.cohortSize} comparable booked exposure(s)</div>` +
      `<table><thead><tr><th>Metric</th><th class="n">P25</th><th class="n">Median</th>` +
      `<th class="n">P75</th><th class="n">Subject</th><th class="n">Percentile</th></tr></thead><tbody>` +
      r.peers.metrics.map((m) => `<tr><td>${esc(m.label)}</td>` +
        `<td class="n">${esc(num(m.p25, 4))}</td><td class="n">${esc(num(m.p50, 4))}</td>` +
        `<td class="n">${esc(num(m.p75, 4))}</td><td class="n">${esc(num(m.subjectValue, 4))}</td>` +
        `<td class="n">${esc(m.subjectPercentile == null ? dash : pct(m.subjectPercentile, 0))}</td></tr>`).join("") +
      `</tbody></table>`,
    );
  } else {
    const s = sectionOf(r, "peers");
    parts.push(`<div class="${s?.status === "UNAVAILABLE" ? "errbox" : "warnbox"}">` +
      `${esc(s?.label ?? "Peer positioning")} — <b>${esc(s?.status ?? "UNAVAILABLE")}</b>` +
      (s?.detail ? `: ${esc(s.detail)}` : "") + `</div>`);
  }
  parts.push(`</section>`);

  parts.push(`<section><h2>Grade history</h2>`);
  if ((r.history ?? []).length > 0) {
    parts.push(
      `<table><thead><tr><th>When</th><th>Event</th><th>From → to</th><th class="n">Notches</th>` +
      `<th>Reason</th><th>Actor</th></tr></thead><tbody>` +
      (r.history ?? []).map((h) => `<tr><td>${esc(when(h.at))}</td><td>${esc(h.event)}</td>` +
        `<td>${esc(h.fromGrade ?? dash)} → ${esc(h.toGrade ?? dash)}</td>` +
        `<td class="n">${esc(h.notches ?? dash)}</td><td>${esc(h.reasonCode ?? dash)}</td>` +
        `<td>${esc(h.actor ?? dash)} (${esc(h.actorType ?? dash)})</td></tr>`).join("") +
      `</tbody></table>`,
    );
  } else {
    const hs = sectionOf(r, "history");
    parts.push(`<div class="${hs?.status === "UNAVAILABLE" ? "errbox" : "warnbox"}">` +
      `Grade history — <b>${esc(hs?.status ?? "NOT_APPLICABLE")}</b>` +
      (hs?.detail ? `: ${esc(hs.detail)}` : "") + `</div>`);
  }
  parts.push(`</section>`);

  return `<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"/>
<meta name="viewport" content="width=device-width, initial-scale=1"/>
<title>Company Rating ${esc(r.applicationReference)} — Helix</title>
<style>${PRINT_CSS}</style></head><body>
<div class="toolbar"><span class="tbnote">Print-optimised rendering. Use &ldquo;Print / Save as PDF&rdquo;
 and choose &ldquo;Save as PDF&rdquo; as the destination.</span>
<button type="button" onclick="window.print()">Print / Save as PDF</button></div>
<div class="page">
<header class="letterhead">
 <div class="brand"><span class="mark">H</span><span class="name">HELIX BANK</span></div>
 <div class="promise">Governed AI for wholesale credit &middot; AI where it helps &middot;
  humans where regulation demands &middot; deterministic figures throughout</div>
</header>
<section class="gov">
 <div class="chips"><span class="chip det">DETERMINISTIC &middot; ASSEMBLED</span>
  <span class="chip unch">&#9679; GRADE / PD PRESERVED</span></div>
 <div class="note">${esc(r.basis)}<br/>
  Generated ${esc(when(r.generatedAt))} by ${esc(r.generatedBy)} &middot; no AI step contributed to
  this document and no authoritative figure was moved by producing it.</div>
</section>
${parts.join("\n")}
<footer class="docfoot">Rendered ${esc(new Date().toISOString())} &middot; Helix &middot; a faithful
 rendering of already-persisted authoritative figures — nothing recomputed, nothing changed.</footer>
</div>
<script>setTimeout(function(){try{window.print();}catch(e){}},350);</script>
</body></html>`;
}

/* ─────────────────────────── screen ─────────────────────────── */

export default function CompanyRating() {
  const { actor, notify, ref: ctxRef } = useApp();
  const apps = useAsync(() => origination.list(), []);
  const [ref, setRef] = useState<string>(ctxRef ?? "");

  const reportAsync = useAsync<CompanyRatingReport | null>(
    () => (ref ? companyRating.get(ref, actor) : Promise.resolve(null)),
    [ref, actor],
  );
  // useAsync keeps the last successful payload across BOTH a failed reload and a dependency
  // change, so the reference must be matched explicitly: showing deal A's grade / PD / capital /
  // pricing while the selector already says deal B would be a governance problem, and it is exactly
  // what happens for the duration of the in-flight request if we only guard on `error`.
  const loaded = reportAsync.error ? null : reportAsync.data;
  const r = loaded && loaded.applicationReference === ref ? loaded : null;
  const ccy = r?.obligor?.currency ?? "";

  const factorCols: Col<CompanyRatingFactor>[] = useMemo(() => [
    { key: "factor", header: "Factor", render: (f) => <span className="mono">{f.factor}</span> },
    { key: "value", header: "Value", align: "right", render: (f) => num(f.value, 4), value: (f) => f.value },
    { key: "score", header: "Band score", align: "right", render: (f) => num(f.score, 2), value: (f) => f.score },
    { key: "weight", header: "Weight", align: "right", render: (f) => num(f.weight, 3), value: (f) => f.weight },
    {
      key: "contribution", header: "Contribution", align: "right",
      render: (f) => num(f.contribution, 4), value: (f) => f.contribution,
    },
    {
      key: "recomputed", header: "score × weight", align: "right",
      render: (f) => (
        <span className="mono">
          {num(f.recomputedContribution, 4)}
          {Math.abs(f.recomputedContribution - f.contribution) > 1e-3 && " ⚠"}
        </span>
      ),
      value: (f) => f.recomputedContribution,
    },
    {
      key: "share", header: "Share of score", align: "right",
      render: (f) => pct(f.contributionShare, 1), value: (f) => f.contributionShare,
    },
  ], []);

  const peerCols: Col<CompanyRatingPeerMetric>[] = useMemo(() => [
    { key: "label", header: "Metric" },
    { key: "p25", header: "P25", align: "right", render: (m) => num(m.p25, 4), value: (m) => m.p25 },
    { key: "p50", header: "Median", align: "right", render: (m) => num(m.p50, 4), value: (m) => m.p50 },
    { key: "p75", header: "P75", align: "right", render: (m) => num(m.p75, 4), value: (m) => m.p75 },
    { key: "count", header: "n", align: "right", value: (m) => m.count },
    {
      key: "subject", header: "This obligor", align: "right",
      render: (m) => (m.subjectValue == null ? dash : <b>{num(m.subjectValue, 4)}</b>),
      value: (m) => m.subjectValue ?? -1,
    },
    {
      key: "percentile", header: "Percentile", align: "right",
      render: (m) => (m.subjectPercentile == null ? dash : pct(m.subjectPercentile, 0)),
      value: (m) => m.subjectPercentile ?? -1,
    },
  ], []);

  const historyCols: Col<HistoryRow>[] = useMemo(() => [
    { key: "at", header: "When", render: (h) => when(h.at), value: (h) => h.at ?? "" },
    {
      key: "event", header: "Event",
      render: (h) => <Badge kind={movementKind(h.event)}>{h.event}</Badge>, value: (h) => h.event,
    },
    {
      key: "move", header: "Grade",
      render: (h) => (
        <span className="mono">{h.fromGrade ?? dash} → {h.toGrade ?? dash}</span>
      ),
      value: (h) => `${h.fromGrade ?? ""}→${h.toGrade ?? ""}`,
    },
    { key: "notches", header: "Notches", align: "right", render: (h) => (h.notches == null ? dash : String(h.notches)), value: (h) => h.notches ?? 0 },
    { key: "reasonCode", header: "Reason", render: (h) => h.reasonCode ?? dash, value: (h) => h.reasonCode ?? "" },
    {
      key: "actor", header: "Actor",
      render: (h) => <>{h.actor ?? dash} <Badge>{h.actorType ?? "?"}</Badge></>,
      value: (h) => h.actor ?? "",
    },
    { key: "source", header: "Source", render: (h) => <span className="mono">{h.source}</span>, value: (h) => h.source },
  ], []);

  // Index-stamped so the React key is guaranteed unique: @CreationTimestamp is stored TRUNCATED,
  // so two scoring runs inside the same second yield two SCORED steps identical in timestamp, event
  // and model grade — a purely content-derived key would collide.
  const historyRows: HistoryRow[] = useMemo(
    () => (r?.history ?? []).map((h, i) => ({ ...h, _i: i })), [r]);

  const rollupRows = useMemo(() => {
    const raw = r?.obligorRollup;
    if (!raw) return [] as { k: string; v: string }[];
    const flat: { k: string; v: string }[] = [];
    Object.entries(raw).forEach(([k, v]) => {
      if (v == null) return;
      if (typeof v === "object") {
        Object.entries(v as Record<string, unknown>).forEach(([k2, v2]) => {
          if (v2 == null || typeof v2 === "object") return;
          flat.push({ k: `${k}.${k2}`, v: String(v2) });
        });
      } else {
        flat.push({ k, v: String(v) });
      }
    });
    return flat;
  }, [r]);

  const handlePrint = () => {
    if (!r) return;
    printing.openHtmlWindow(buildPrintHtml(r), notify);
  };

  return (
    <div className="grid">
      <Card
        title="Company Rating — the obligor rating document"
        sub="Identity · the authoritative grade with PD/LGD/EAD · the scorecard factors that produced it · who overrode and who signed · capital · pricing · peer positioning · grade history. ASSEMBLED, never recomputed: every figure is quoted verbatim from an authoritative row, and running the report moves nothing."
        right={
          <div className="gov-chips">
            <DeterministicBadge label="DETERMINISTIC · ASSEMBLED" />
            <Unchanged label="GRADE / PD PRESERVED" />
          </div>
        }
      >
        <div className="grid cols-2" style={{ alignItems: "end" }}>
          <Field label="Application" hint="the deal whose rating document to assemble">
            <Select
              value={ref}
              onChange={setRef}
              placeholder="— select a deal —"
              options={(apps.data ?? []).map((a: any) => ({
                code: a.reference, label: `${a.reference} · ${a.counterpartyName} · ${a.status}`,
              }))}
              ariaLabel="Application"
            />
          </Field>
          <div className="btnrow">
            <Button kind="subtle" onClick={() => reportAsync.reload()} disabled={!ref}>Refresh</Button>
            <Button kind="ghost" onClick={handlePrint} disabled={!r}>Print / Save as PDF</Button>
          </div>
        </div>
        <div className="inline" style={{ gap: 10, marginTop: 12, flexWrap: "wrap" }}>
          <span className="muted" style={{ fontSize: 12 }}>
            Read-only · requires a report-run role
            <InfoDot
              title="Why a named actor is required"
              text={
                <>
                  The run is stamped into the append-only audit trail
                  (<span className="mono">COMPANY_RATING_REPORT_GENERATED</span>), so an anonymous
                  read of a credit document would be unattributable. The same
                  <span className="mono"> report-run</span> role that gates the ad-hoc report builder
                  and the transition matrix gates this document.
                </>
              }
            />
          </span>
          {r && <span className="muted" style={{ fontSize: 12 }}>Generated {when(r.generatedAt)} by {r.generatedBy}</span>}
        </div>
      </Card>

      {!ref && (
        <Card>
          <EmptyState
            title="Select a deal"
            sub="The company rating document is per-obligor. Pick an application that has been rated."
          />
        </Card>
      )}

      {reportAsync.loading && <div className="loading">Assembling the rating document…</div>}
      {reportAsync.error && <div className="alert err">{reportAsync.error}</div>}

      {r && (
        <>
          <Card title="Document completeness" sub="Each section reports its own status, so a degraded upstream is visible rather than rendering as absent data.">
            <DegradedBanner sections={r.sections} />
            <div className="muted" style={{ fontSize: 12 }}>{r.basis}</div>
          </Card>

          <div className="grid cols-4">
            <Stat label="Final grade" value={<GradeBadge grade={r.rating.finalGrade} />}
              delta={r.rating.investmentGrade ? "investment grade" : "sub-investment grade"}
              tone={r.rating.investmentGrade ? "var(--ok)" : "var(--bad)"} />
            <Stat label="Model grade" value={r.rating.modelGrade}
              delta={`score ${num(r.rating.modelScore, 1)} · ${r.rating.gradeSource ?? dash}`} />
            <Stat label="PD" value={pct(r.rating.pd, 4)} delta={r.rating.pdSource ?? dash} />
            <Stat label="LGD" value={pct(r.rating.lgd, 2)} delta={r.rating.lgdSource ?? dash} />
            <Stat label="EAD" value={money(r.rating.ead, ccy)} delta={`${r.rating.scoringRuns} scoring run(s)`} />
          </div>

          <Card title="Obligor" sub="Identity and deal envelope, quoted from the origination credit-inputs snapshot.">
            <SectionNotice section={sectionOf(r, "obligor")} />
            {r.obligor && (
              <div className="grid cols-2">
                <div className="kv">
                  <div className="k">Counterparty</div>
                  <div className="v">{r.obligor.counterpartyName ?? dash}</div>
                  <div className="k">Reference</div>
                  <div className="v mono">{r.obligor.counterpartyRef ?? dash}</div>
                  <div className="k">Application</div>
                  <div className="v mono">{r.applicationReference}</div>
                  <div className="k">Jurisdiction</div>
                  <div className="v">{r.obligor.jurisdiction ?? dash}</div>
                  <div className="k">Segment</div>
                  <div className="v">{r.obligor.segment ?? dash}</div>
                  <div className="k">Sector</div>
                  <div className="v">{r.obligor.sector ?? dash}</div>
                </div>
                <div className="kv">
                  <div className="k">Facility type</div>
                  <div className="v">{r.obligor.facilityType ?? dash}</div>
                  <div className="k">Requested</div>
                  <div className="v">{money(r.obligor.requestedAmount, ccy)}</div>
                  <div className="k">Tenor</div>
                  <div className="v">{r.obligor.tenorMonths} months</div>
                  <div className="k">Security</div>
                  <div className="v">{r.obligor.secured ? (r.obligor.collateralType ?? "SECURED") : "UNSECURED"}</div>
                  <div className="k">Collateral value</div>
                  <div className="v">{money(r.obligor.collateralValue, ccy)}</div>
                  <div className="k">Spread confirmed</div>
                  <div className="v">
                    <Badge kind={r.obligor.spreadConfirmed ? "ok" : "warn"}>
                      {r.obligor.spreadConfirmed ? "confirmed" : "not confirmed"}
                    </Badge>
                  </div>
                </div>
              </div>
            )}
          </Card>

          <Card
            title="Scorecard factor breakdown"
            sub="The deterministic factors that produced the model grade. score × weight is recomputed here only to evidence that the stored contribution is internally consistent — it never replaces it."
            right={
              r.scorecard
                ? <Badge kind={r.scorecard.internallyConsistent ? "ok" : "bad"}>
                    {r.scorecard.internallyConsistent ? "internally consistent" : "INCONSISTENT"}
                  </Badge>
                : undefined
            }
          >
            <SectionNotice section={sectionOf(r, "scorecard")} />
            {r.scorecard && (
              <>
                <div className="grid cols-4">
                  <Stat label="Stored factor total" value={num(r.scorecard.totalScore, 4)}
                    delta="scoreBreakdown.totalScore" />
                  <Stat label="Sum of contributions" value={num(r.scorecard.contributionTotal, 4)}
                    delta={`variance ${num(r.scorecard.contributionVariance, 6)}`} />
                  <Stat label="Sum of weights" value={num(r.scorecard.weightTotal, 3)} delta="should be 1.000" />
                  <Stat label="Factors" value={String(r.scorecard.factors.length)}
                    delta={r.rating.scorecardSource ?? dash} />
                </div>
                <div style={{ overflowX: "auto" }}>
                  <DataTable
                    id="companyrating-factors"
                    columns={factorCols}
                    rows={r.scorecard.factors}
                    rowKey={(f) => f.factor}
                    initialPageSize={25}
                    empty="No factors in the stored breakdown."
                  />
                </div>
                {Object.keys(r.scorecard.quantitativeSource ?? {}).length > 0 && (
                  <div className="muted" style={{ fontSize: 12, marginTop: 8 }}>
                    Quantitative source: {String(r.scorecard.quantitativeSource.template ?? dash)}
                    {" · "}
                    {String(r.scorecard.quantitativeSource.note ?? "")}
                  </div>
                )}
              </>
            )}
          </Card>

          <Card
            title="Override & approval provenance"
            sub="Who moved the grade, by how many notches, on what reason code — and the named human who signed it at the routed authority."
            right={
              <div className="gov-chips">
                <Badge kind={r.provenance.overridden ? "warn" : "ok"}>
                  {r.provenance.overridden ? "OVERRIDDEN" : "no override"}
                </Badge>
                <Badge kind={r.provenance.confirmed ? "ok" : "warn"}>
                  {r.provenance.confirmed ? "CONFIRMED" : "not confirmed"}
                </Badge>
              </div>
            }
          >
            <div className="grid cols-2">
              <div className="kv">
                <div className="k">Overridden</div>
                <div className="v">{r.provenance.overridden ? "Yes" : "No"}</div>
                <div className="k">Signed notches</div>
                <div className="v">{r.provenance.overridden ? r.provenance.overrideNotches : dash}</div>
                <div className="k">Reason code</div>
                <div className="v">{r.provenance.reasonCode ?? dash}</div>
                <div className="k">Override note</div>
                <div className="v">{r.provenance.overrideNote ?? dash}</div>
                <div className="k">Overridden by</div>
                <div className="v">{r.provenance.overriddenBy ?? dash}</div>
                <div className="k">Escalated</div>
                <div className="v">{r.provenance.escalated ? "Yes" : "No"}</div>
              </div>
              <div className="kv">
                <div className="k">Approval required</div>
                <div className="v">
                  {r.provenance.approvalRequired == null ? dash : (r.provenance.approvalRequired ? "Yes" : "No")}
                </div>
                <div className="k">Required authority</div>
                <div className="v">{r.provenance.requiredAuthority ?? dash}</div>
                <div className="k">Approval status</div>
                <div className="v">{r.provenance.approvalStatus}</div>
                <div className="k">Confirmed by</div>
                <div className="v">{r.provenance.confirmedBy ?? dash}</div>
                <div className="k">Confirmed at</div>
                <div className="v">{when(r.provenance.confirmedAt)}</div>
              </div>
            </div>
          </Card>

          <Card title="Capital & RWA" sub="Deterministic capital of record with its rule-pack provenance.">
            <SectionNotice section={sectionOf(r, "capital")} />
            {r.capital && (
              <>
                <div className="grid cols-4">
                  <Stat label="RWA" value={money(r.capital.rwa, ccy)}
                    delta={`density ${pct(r.capital.rwaDensity, 2)}`} />
                  <Stat label="Capital required" value={money(r.capital.capitalRequired, ccy)}
                    delta={`ratio ${pct(r.capital.capitalRatio, 2)}`} />
                  <Stat label="Applied risk weight" value={pct(r.capital.appliedRiskWeight, 2)}
                    delta={`base ${pct(r.capital.baseRiskWeight, 2)}`} />
                  <Stat label="Exposure class" value={r.capital.exposureClass ?? dash}
                    delta={r.capital.jurisdiction ?? dash} />
                </div>
                <div className="kv" style={{ marginTop: 10 }}>
                  <div className="k">EAD</div>
                  <div className="v">{money(r.capital.ead, ccy)}</div>
                  <div className="k">Secured / unsecured portion</div>
                  <div className="v">
                    {money(r.capital.securedPortion, ccy)} / {money(r.capital.unsecuredPortion, ccy)}
                  </div>
                  <div className="k">Collateral haircut</div>
                  <div className="v">{pct(r.capital.collateralHaircut, 2)}</div>
                  <div className="k">Rule packs</div>
                  <div className="v mono">{r.capital.capitalPack ?? dash} · {r.capital.ecraPack ?? dash}</div>
                  <div className="k">Computed at</div>
                  <div className="v">{when(r.capital.computedAt)}</div>
                </div>
              </>
            )}
          </Card>

          <Card title="RAROC pricing of record"
            sub="The authoritative risk-adjusted price. Quoted, not re-derived — the pricing of record is untouched by this report."
            right={r.pricing
              ? <Badge kind={r.pricing.belowHurdle ? "bad" : "ok"}>
                  {r.pricing.belowHurdle ? "BELOW HURDLE" : "clears hurdle"}
                </Badge>
              : undefined}
          >
            <SectionNotice section={sectionOf(r, "pricing")} />
            {r.pricing && (
              <>
                <div className="grid cols-4">
                  <Stat label="Recommended rate" value={pct(r.pricing.recommendedRate, 3)} />
                  <Stat label="RAROC" value={pct(r.pricing.raroc, 2)}
                    delta={`hurdle ${pct(r.pricing.hurdleRaroc, 2)}`}
                    tone={r.pricing.belowHurdle ? "var(--bad)" : "var(--ok)"} />
                  <Stat label="Expected loss" value={money(r.pricing.expectedLoss, ccy)} />
                  <Stat label="Capital charge" value={money(r.pricing.capitalCharge, ccy)} />
                </div>
                <div className="kv" style={{ marginTop: 10 }}>
                  <div className="k">Cost of funds / opex</div>
                  <div className="v">
                    {money(r.pricing.costOfFundsAmount, ccy)} / {money(r.pricing.opexAmount, ccy)}
                  </div>
                  <div className="k">EAD used</div>
                  <div className="v">{money(r.pricing.ead, ccy)}</div>
                  <div className="k">Computed at</div>
                  <div className="v">{when(r.pricing.computedAt)}</div>
                </div>
              </>
            )}
          </Card>

          <Card
            title="Peer positioning"
            sub="Deterministic percentiles over comparable BOOKED exposures. Advisory statistics — never a figure of record."
            right={r.peers ? <Badge kind="info">{r.peers.basis} · n={r.peers.cohortSize}</Badge> : undefined}
          >
            <SectionNotice section={sectionOf(r, "peers")} />
            {r.peers && (
              <div style={{ overflowX: "auto" }}>
                <DataTable
                  id="companyrating-peers"
                  columns={peerCols}
                  rows={r.peers.metrics}
                  rowKey={(m) => m.metric}
                  initialPageSize={25}
                  empty="No metrics in the cohort."
                />
                {r.peers.note && <div className="muted" style={{ fontSize: 12, marginTop: 8 }}>{r.peers.note}</div>}
              </div>
            )}
          </Card>

          <Card title="Obligor rollup (Customer-360)"
            sub="The booked-exposure rollup for this obligor. Absent until the deal is booked — reported explicitly, not as an empty panel.">
            <SectionNotice section={sectionOf(r, "obligorRollup")} />
            {rollupRows.length > 0 && (
              <div style={{ overflowX: "auto" }}>
                <DataTable
                  id="companyrating-rollup"
                  columns={[
                    { key: "k", header: "Field", render: (row: { k: string; v: string }) => <span className="mono">{row.k}</span> },
                    { key: "v", header: "Value" },
                  ]}
                  rows={rollupRows}
                  rowKey={(row) => row.k}
                  initialPageSize={25}
                  empty="Nothing in the rollup."
                />
              </div>
            )}
          </Card>

          <Card title="Grade history"
            sub="Every scoring run merged with the append-only grade events (proposed / overridden / confirmed) and their named actors — oldest first.">
            <SectionNotice section={sectionOf(r, "history")} />
            {historyRows.length > 0 && (
              <div style={{ overflowX: "auto" }}>
                <DataTable
                  id="companyrating-history"
                  columns={historyCols}
                  rows={historyRows}
                  rowKey={(h) => String(h._i)}
                  initialPageSize={25}
                  empty="No grade movements recorded."
                />
              </div>
            )}
          </Card>
        </>
      )}
    </div>
  );
}
