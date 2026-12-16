/**
 * Company Rating — the per-deal rating DOCUMENT (the last of the five rating reports).
 *
 * This is a report a credit officer reads top-to-bottom, not a dashboard: completeness → the grade
 * of record → its validity → the scorecard factors that produced it → who moved / signed it →
 * capital (with the external-rating ECRA readout beside the RWA of record) → pricing → where the
 * obligor sits against its peers → the Customer-360 rollup → the grade history.
 *
 * Governance stance stated on the screen, not just here:
 *  - every figure is ASSEMBLED — quoted verbatim from an authoritative row. The response states its
 *    own provenance (`aiInvolved`), and the document head renders it through ProvenanceBadge rather
 *    than asserting it; the figures carry DeterministicBadge "OF RECORD";
 *  - a degraded section is VISIBLE. The server publishes a status per section
 *    (AVAILABLE / NOT_APPLICABLE / UNAVAILABLE) and this page renders every non-AVAILABLE one as an
 *    explicit notice naming the upstream and the reason. A rating document that silently dropped its
 *    peer section would still look complete — that is the failure mode this guards against;
 *  - nothing here writes: the validity panel is mounted read-only (its review gate lives on Risk
 *    Lab) and the ECRA readout is a read-only projection.
 *
 * Print/PDF reuses the existing dependency-free print pipeline's window helper
 * (`printing.openHtmlWindow` — blob URL, `noopener`, auto-print, revoked object URL). The
 * server-side `/print` endpoints in decision-service render artifacts that are STORED as HTML; this
 * document is JSON, so the standalone page is composed here from the already-fetched payload and
 * handed to the same helper rather than duplicating that HTML shell into risk-service.
 */
import { useMemo } from "react";
import {
  companyRating, fmt, printing,
  type CompanyRatingFactor, type CompanyRatingMovement, type CompanyRatingPeerMetric,
  type CompanyRatingReport, type CompanyRatingSection,
} from "../api";
import { useApp } from "../app-context";
import { authorityLabel } from "../authz";
import {
  ActorTypeChip, Button, Card, DataTable, DegradedNotice, DeterministicBadge, EmptyState, ErrorState, Fold,
  GradeBadge, KeyValue, LoadingState, NavLink, Notice, PageHeader, ProvenanceBadge, RequireDeal, Stat,
  StatGrid, StatusChip, useAsync, useDeal, type AsyncResult, type Col,
} from "../ui";
import { EcraReadout } from "./EcraReadout";
import { ObligorRollup } from "./obligor-rollup";
import { RatingValidityPanel } from "./RatingValidityPanel";

/* ─────────────────────────── section-status helpers ─────────────────────────── */

const sectionOf = (r: CompanyRatingReport | null, key: string): CompanyRatingSection | undefined =>
  r?.sections?.find((s) => s.key === key);

/**
 * The explicit notice for a section the server could not fill. UNAVAILABLE (an outage) is a
 * DegradedNotice — the reader must not mistake it for "no data"; NOT_APPLICABLE (the source is
 * healthy and simply has nothing for this subject) is an informational note.
 */
function SectionNotice({ section }: { section?: CompanyRatingSection }) {
  if (!section || section.status === "AVAILABLE") return null;
  if (section.status === "UNAVAILABLE") {
    return (
      <DegradedNotice source={section.source} error={section.detail}>
        {section.label} could not be read — it is reported here rather than rendered as absent data
      </DegradedNotice>
    );
  }
  return (
    <Notice kind="info" title={`${section.label} — not applicable`}>
      <span className="mono">{section.source}</span>{section.detail ? <> — {section.detail}</> : null}
    </Notice>
  );
}

/** Roll the non-AVAILABLE sections up to the head of the report so nothing is missed by scrolling. */
function Completeness({ sections }: { sections: CompanyRatingSection[] }) {
  const degraded = sections.filter((s) => s.status !== "AVAILABLE");
  if (degraded.length === 0) {
    return <Notice kind="ok">Complete document — all {sections.length} sections assembled.</Notice>;
  }
  const outages = degraded.filter((s) => s.status === "UNAVAILABLE");
  return (
    <Notice kind={outages.length > 0 ? "warn" : "info"}
      title={`${degraded.length} of ${sections.length} section(s) could not be filled${outages.length > 0 ? ` — ${outages.length} upstream outage(s)` : ""}`}>
      <ul className="mb-0">
        {degraded.map((s) => (
          <li key={s.key}>
            {s.label} — <StatusChip status={s.status} tone={s.status === "UNAVAILABLE" ? "bad" : "neutral"} />{" "}
            (<span className="mono">{s.source}</span>){s.detail ? <>: {s.detail}</> : null}
          </li>
        ))}
      </ul>
    </Notice>
  );
}

/* ─────────────────────────── formatting ─────────────────────────── */

const dash = "—";
const money = (v: number | null | undefined, ccy: string | null | undefined) =>
  v == null ? dash : fmt.money(v, ccy ?? "");
const pct = (v: number | null | undefined, dp = 2) => (v == null ? dash : fmt.pct(v, dp));
const num = (v: number | null | undefined, dp = 2) => (v == null ? dash : fmt.num(v, dp));
const when = (v: string | null | undefined) => (v ? fmt.dateTime(v) : dash);
const yesNo = (v: boolean | null | undefined) => (v == null ? dash : v ? "Yes" : "No");
/**
 * The document carries only the legacy `overrideNotches` (and the history rows' `notches`), signed
 * the other way round from the canonical convention — fmt.notchMovement renders it as an undirected
 * magnitude; the direction is read from the grade pair shown beside it.
 */
const notches = (n: number | null | undefined) => (n == null ? dash : fmt.notchMovement({ overrideNotches: n }));

/** The peer percentile is served on a 0–100 scale (not a fraction), so it is never run through fmt.pct. */
const percentile = (v: number | null | undefined) => (v == null ? dash : fmt.num(v, 0));

/** A history movement plus its position, so the table key is unique even on identical content. */
type HistoryRow = CompanyRatingMovement & { _i: number };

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
.chip.ns{background:#f3f4f6;color:#4b5563;border-color:#d1d5db}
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

/** One print cell: a value, `n` right-aligns a figure, `th` makes it a header cell. */
type PrintCell = { v: unknown; n?: boolean; th?: boolean };
const pc = (v: unknown, n = false): PrintCell => ({ v, n });
const ph = (v: unknown, n = false): PrintCell => ({ v, n, th: true });

function printRow(cells: PrintCell[]): string {
  return `<tr>${cells.map((c) => {
    const tag = c.th ? "th" : "td";
    return `<${tag}${c.n ? ' class="n"' : ""}>${esc(c.v)}</${tag}>`;
  }).join("")}</tr>`;
}

/** The one table builder of the print document (a static HTML string for the print window). */
function printTable(head: PrintCell[] | null, rows: PrintCell[][], cls?: string): string {
  const thead = head ? `<thead>${printRow(head)}</thead>` : "";
  const open = cls ? `<table class="${cls}">` : "<table>"; // ui-contract: allow raw-table — static HTML string composed for the print window, not React markup
  return `${open}${thead}<tbody>${rows.map(printRow).join("")}</tbody></table>`;
}

const kvTable = (rows: [string, string][]) => printTable(null, rows.map(([k, v]) => [pc(k), pc(v)]), "kv");

/** A fresh CSP nonce for one print page (128 bits). */
function printNonce(): string {
  const b = new Uint8Array(16);
  crypto.getRandomValues(b);
  return Array.from(b, (x) => x.toString(16).padStart(2, "0")).join("");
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
      ["Deal", r.applicationReference],
      ["Jurisdiction", r.obligor.jurisdiction ?? dash],
      ["Segment / sector", `${r.obligor.segment ?? dash} · ${r.obligor.sector ?? dash}`],
      ["Facility", `${r.obligor.facilityType ?? dash} · ${money(r.obligor.requestedAmount, ccy)} · ${r.obligor.tenorMonths} months`],
      ["Security", r.obligor.secured
        ? `${r.obligor.collateralType ?? "SECURED"} · ${money(r.obligor.collateralValue, ccy)}`
        : "UNSECURED"],
      ["Spread confirmed", yesNo(r.obligor.spreadConfirmed)],
    ])
    : `<div class="errbox">Obligor identity could not be read from origination-service.</div>`);
  parts.push(`</section>`);

  parts.push(`<section><h2>Rating of record</h2>`);
  parts.push(kvTable([
    ["Grade of record", r.rating.finalGrade],
    ["Model grade", r.rating.modelGrade],
    ["Model score", num(r.rating.modelScore, 2)],
    ["PD", pct(r.rating.pd, 2)],
    ["LGD", pct(r.rating.lgd, 2)],
    ["EAD", money(r.rating.ead, ccy)],
    ["Investment grade", yesNo(r.rating.investmentGrade)],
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
      printTable(
        [ph("Factor"), ph("Value", true), ph("Score", true), ph("Weight", true), ph("Contribution", true), ph("Share", true)],
        [
          ...r.scorecard.factors.map((f) => [
            pc(f.factor), pc(num(f.value, 4), true), pc(num(f.score, 2), true), pc(num(f.weight, 3), true),
            pc(num(f.contribution, 4), true), pc(pct(f.contributionShare, 1), true),
          ]),
          [ph("Total"), ph("", true), ph("", true), ph(num(r.scorecard.weightTotal, 3), true),
            ph(num(r.scorecard.contributionTotal, 4), true), ph("", true)],
        ],
      ) +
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
    ["Overridden", yesNo(r.provenance.overridden)],
    ["Notch movement", r.provenance.overridden ? notches(r.provenance.overrideNotches) : dash],
    ["Reason code", r.provenance.reasonCode ?? dash],
    ["Override note", r.provenance.overrideNote ?? dash],
    ["Overridden by", r.provenance.overriddenBy ?? dash],
    ["Escalated", yesNo(r.provenance.escalated)],
    ["Approval required", yesNo(r.provenance.approvalRequired)],
    ["Required authority", r.provenance.requiredAuthority ? authorityLabel(r.provenance.requiredAuthority) : dash],
    ["Approval status", r.provenance.approvalStatus],
    ["Confirmed", yesNo(r.provenance.confirmed)],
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
      ["Hurdle", r.pricing.belowHurdle ? "Below hurdle" : "Meets hurdle"],
      ["Expected loss", money(r.pricing.expectedLoss, ccy)],
      ["Capital charge", money(r.pricing.capitalCharge, ccy)],
      ["Cost of funds / opex", `${money(r.pricing.costOfFundsAmount, ccy)} / ${money(r.pricing.opexAmount, ccy)}`],
      ["Computed at", when(r.pricing.computedAt)],
    ])
    : `<div class="warnbox">${esc(sectionOf(r, "pricing")?.detail ?? "No pricing result.")}</div>`);
  parts.push(`</section>`);

  parts.push(`<section><h2>Peer positioning (deterministic · advisory)</h2>`);
  if (r.peers) {
    parts.push(
      `<div>Cohort basis ${esc(r.peers.basis)} · ${r.peers.cohortSize} comparable booked exposure(s)</div>` +
      printTable(
        [ph("Metric"), ph("P25", true), ph("Median", true), ph("P75", true), ph("Subject", true), ph("Percentile (0–100)", true)],
        r.peers.metrics.map((m) => [
          pc(m.label), pc(num(m.p25, 4), true), pc(num(m.p50, 4), true), pc(num(m.p75, 4), true),
          pc(num(m.subjectValue, 4), true),
          pc(m.subjectValue != null && m.subjectPercentile == null ? "not positioned" : percentile(m.subjectPercentile), true),
        ]),
      ),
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
    parts.push(printTable(
      [ph("When"), ph("Event"), ph("From → to"), ph("Notches", true), ph("Reason"), ph("Actor")],
      (r.history ?? []).map((h) => [
        pc(when(h.at)), pc(h.event), pc(`${h.fromGrade ?? dash} → ${h.toGrade ?? dash}`), pc(notches(h.notches), true),
        pc(h.reasonCode ?? dash), pc(`${h.actor ?? dash} (${h.actorType ?? dash})`),
      ]),
    ));
  } else {
    const hs = sectionOf(r, "history");
    parts.push(`<div class="${hs?.status === "UNAVAILABLE" ? "errbox" : "warnbox"}">` +
      `Grade history — <b>${esc(hs?.status ?? "NOT_APPLICABLE")}</b>` +
      (hs?.detail ? `: ${esc(hs.detail)}` : "") + `</div>`);
  }
  parts.push(`</section>`);

  // The provenance line follows the response's own flag; it is never asserted.
  const provenance = r.aiInvolved === false
    ? `<span class="chip det">DETERMINISTIC &middot; ASSEMBLED</span>`
    : r.aiInvolved === true
      ? `<span class="chip ns">AI STEP INVOLVED &middot; SEE BASIS</span>`
      : `<span class="chip ns">PROVENANCE NOT STATED</span>`;
  const provenanceNote = r.aiInvolved === false
    ? "the response states that no AI step contributed to this document"
    : r.aiInvolved === true ? "the response states that an AI step was involved" : "the response does not state whether an AI step was involved";

  // The print window is a blob page in THIS app's origin, so its policy allows only its own nonce'd script:
  // every value above is escaped, and this keeps an unescaped one from ever running (defence in depth).
  const nonce = printNonce();
  return `<!DOCTYPE html>
<html lang="en"><head><meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; img-src data:; script-src 'nonce-${nonce}'; base-uri 'none'; form-action 'none'"/>
<meta charset="utf-8"/>
<meta name="viewport" content="width=device-width, initial-scale=1"/>
<title>Company Rating ${esc(r.applicationReference)} — Helix</title>
<style>${PRINT_CSS}</style></head><body>
<div class="toolbar"><span class="tbnote">Print-optimised rendering. Use &ldquo;Print / Save as PDF&rdquo;
 and choose &ldquo;Save as PDF&rdquo; as the destination.</span>
<button type="button" id="helix-print">Print / Save as PDF</button></div>
<div class="page">
<header class="letterhead">
 <div class="brand"><span class="mark">H</span><span class="name">HELIX BANK</span></div>
 <div class="promise">Governed AI for wholesale credit &middot; AI where it helps &middot;
  humans where regulation demands &middot; deterministic figures throughout</div>
</header>
<section class="gov">
 <div class="chips">${provenance}
  <span class="chip unch">&#9679; OF RECORD &middot; UNCHANGED</span></div>
 <div class="note">${esc(r.basis)}<br/>
  Generated ${esc(when(r.generatedAt))} by ${esc(r.generatedBy)} &middot; ${esc(provenanceNote)}; producing it
  moved no figure of record.</div>
</section>
${parts.join("\n")}
<footer class="docfoot">Rendered ${esc(new Date().toISOString())} &middot; Helix &middot; a faithful
 rendering of already-persisted figures of record — nothing recomputed, nothing changed.</footer>
</div>
<script nonce="${nonce}">document.getElementById("helix-print").addEventListener("click",function(){window.print();});setTimeout(function(){try{window.print();}catch(e){}},350);</script>
</body></html>`;
}

/* ─────────────────────────── columns ─────────────────────────── */

const FACTOR_COLS: Col<CompanyRatingFactor>[] = [
  { key: "factor", header: "Factor", render: (f) => <span className="mono">{f.factor}</span> },
  { key: "value", header: "Value", align: "right", render: (f) => num(f.value, 4), value: (f) => f.value },
  { key: "score", header: "Band score", align: "right", render: (f) => num(f.score, 2), value: (f) => f.score },
  { key: "weight", header: "Weight", align: "right", render: (f) => num(f.weight, 3), value: (f) => f.weight },
  { key: "contribution", header: "Contribution", align: "right", render: (f) => num(f.contribution, 4), value: (f) => f.contribution },
  {
    key: "recomputed", header: "score × weight (server)", align: "right",
    render: (f) => num(f.recomputedContribution, 4), value: (f) => f.recomputedContribution,
  },
  { key: "share", header: "Share of score", align: "right", render: (f) => pct(f.contributionShare, 1), value: (f) => f.contributionShare },
];

const PEER_COLS: Col<CompanyRatingPeerMetric>[] = [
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
    key: "percentile", header: "Percentile (0–100)", align: "right",
    // A subject value with no percentile was deliberately NOT positioned (portfolio-service takes EAD
    // percentiles in one currency and does not place an EAD whose currency it was not told) — say so.
    render: (m) => (m.subjectValue != null && m.subjectPercentile == null
      ? <span className="muted" title="The service did not position this obligor on this metric — an EAD whose currency is not stated is not placed among the peers' EAD in another currency">not positioned</span>
      : percentile(m.subjectPercentile)),
    value: (m) => m.subjectPercentile ?? -1,
  },
];

const HISTORY_COLS: Col<HistoryRow>[] = [
  { key: "at", header: "When", nowrap: true, render: (h) => when(h.at), value: (h) => h.at ?? "" },
  {
    key: "event", header: "Event",
    // OVERRIDDEN / SCORED are grade-event words, not workflow statuses: an override is the one event
    // that moves the grade, so it reads warn; everything else takes the shared tone (neutral if unknown).
    render: (h) => <StatusChip status={h.event} tone={h.event === "OVERRIDDEN" ? "warn" : h.event === "SCORED" ? "info" : undefined} />,
    value: (h) => h.event,
  },
  {
    key: "move", header: "Grade", nowrap: true,
    render: (h) => <span className="mono">{h.fromGrade ?? dash} → {h.toGrade ?? dash}</span>,
    value: (h) => `${h.fromGrade ?? ""}→${h.toGrade ?? ""}`,
  },
  { key: "notches", header: "Notches", align: "right", nowrap: true, render: (h) => notches(h.notches), value: (h) => Math.abs(h.notches ?? 0) },
  { key: "reasonCode", header: "Reason", render: (h) => h.reasonCode ?? dash, value: (h) => h.reasonCode ?? "" },
  {
    key: "actor", header: "Actor", nowrap: true,
    render: (h) => <span className="row gap-6">{h.actor ?? dash} <ActorTypeChip type={h.actorType} /></span>,
    value: (h) => h.actor ?? "",
  },
  { key: "source", header: "Source", render: (h) => <span className="mono">{h.source}</span>, value: (h) => h.source },
];


/* ─────────────────────────── screen ─────────────────────────── */

export default function CompanyRating() {
  const { actor, notify } = useApp();
  const { ref } = useDeal();
  const q = useAsync<CompanyRatingReport | null>(
    () => (ref ? companyRating.get(ref, actor) : Promise.resolve(null)),
    [ref, actor],
  );
  // useAsync keeps the last successful payload across BOTH a failed reload and a dependency
  // change, so the reference must be matched explicitly: showing deal A's grade / PD / capital /
  // pricing while the Deal picker already says deal B would be a governance problem, and it is
  // exactly what happens for the duration of the in-flight request if we only guard on `error`.
  const loaded = q.error ? null : q.data;
  const r = loaded && loaded.applicationReference === ref ? loaded : null;

  const handlePrint = () => {
    if (r) printing.openHtmlWindow(buildPrintHtml(r), notify);
  };

  return (
    <div className="grid">
      <PageHeader context="deal" lanes={["det"]}
        actions={ref ? (
          <>
            <Button kind="subtle" onClick={q.reload}>Refresh</Button>
            <Button kind="ghost" onClick={handlePrint} disabled={!r}>Print / Save as PDF</Button>
          </>
        ) : undefined} />
      <RequireDeal title="Pick a rated deal"
        sub="The rating document is assembled per deal. Choose a deal in the Deal picker above.">
        {(dealRef, deal) => <DocumentBody reference={dealRef} deal={deal} q={q} r={r} />}
      </RequireDeal>
    </div>
  );
}

function DocumentBody({ reference, deal, q, r }: {
  reference: string; deal: any; q: AsyncResult<CompanyRatingReport | null>; r: CompanyRatingReport | null;
}) {
  // Index-stamped so the React key is guaranteed unique: @CreationTimestamp is stored TRUNCATED,
  // so two scoring runs inside the same second yield two SCORED steps identical in timestamp, event
  // and model grade — a purely content-derived key would collide.
  const historyRows: HistoryRow[] = useMemo(() => (r?.history ?? []).map((h, i) => ({ ...h, _i: i })), [r]);


  if (q.error) {
    if (q.errorStatus === 404) {
      return (
        <EmptyState glyph="◴" title={`${reference} is not rated yet`}
          sub="The rating document is assembled from the rating of record. Rate the deal on Risk Lab first."
          action={<NavLink to="risklab" kind="button">Open Risk Lab →</NavLink>} />
      );
    }
    return <ErrorState what="the rating document" error={q.error} status={q.errorStatus} onRetry={q.reload} />;
  }
  if (!r) return <LoadingState label="Assembling the rating document" rows={4} />;

  const ccy = r.obligor?.currency ?? deal?.currency ?? "";
  const p = r.provenance;

  return (
    <>
      {/* The head of the document: what could not be filled (rolled up so nothing is missed by scrolling), then
          the grade of record. The document's own provenance badge sits beside the OF RECORD tag. */}
      <Card title="Rating of record"
        right={
          <span className="row gap-6">
            <ProvenanceBadge modelDrafted={r.aiInvolved} engineLabel="DETERMINISTIC · ASSEMBLED" aiLabel="AI STEP INVOLVED" />
            <DeterministicBadge label="OF RECORD" />
          </span>
        }>
        <Completeness sections={r.sections} />
        <SectionNotice section={sectionOf(r, "rating")} />
        <div className="mt-12">
          <StatGrid>
            <Stat label="Grade of record" value={<GradeBadge grade={r.rating.finalGrade} />}
              delta={r.rating.investmentGrade ? "investment grade" : "sub-investment grade"} />
            <Stat label="Model grade" value={<GradeBadge grade={r.rating.modelGrade} />}
              delta={`score ${num(r.rating.modelScore, 1)}`} />
            <Stat label="PD" value={pct(r.rating.pd, 2)} />
            <Stat label="LGD" value={pct(r.rating.lgd, 2)} />
            <Stat label="EAD" value={money(r.rating.ead, ccy)} />
          </StatGrid>
        </div>
        <div className="row mt-12">
          <NavLink to="risklab" opts={{ focus: "tab:rating" }} kind="chip">Rating on Risk Lab →</NavLink>
          <NavLink to="ratingtransitions" kind="chip">Rating Transitions →</NavLink>
        </div>
        <Fold label="Show the rating's sources and how this document is assembled">
          <KeyValue items={[
            ["Grade source", r.rating.gradeSource ?? dash],
            ["Scorecard pack", <span className="mono">{r.rating.scorecardSource ?? dash}</span>],
            ["PD map · LGD map", <span className="mono">{r.rating.pdSource ?? dash} · {r.rating.lgdSource ?? dash}</span>],
            ["Philosophy", r.rating.philosophy ?? dash],
            ["Rated at", when(r.rating.ratedAt)],
            ["Scoring runs", String(r.rating.scoringRuns)],
          ]} />
          <div className="small muted">
            Quoted verbatim from the stored rating — the document never recomputes it. Each section reports its own status,
            so a degraded upstream is visible rather than rendering as absent data.
          </div>
          <div className="small muted">{r.basis}</div>
          <div className="small muted">
            Generated {when(r.generatedAt)} by {r.generatedBy} · read-only; the run is stamped into the audit
            trail, so it requires a report-run role.
          </div>
        </Fold>
      </Card>

      <RatingValidityPanel reference={reference} confirmer={p.confirmedBy} readOnly />

      <Card title="Scorecard factor breakdown"
        sub="The deterministic factors that produced the model grade."
        right={r.scorecard ? (
          <span className="row gap-6">
            <DeterministicBadge label="FACTORS · DETERMINISTIC" />
            {/* the server's own internallyConsistent flag — not a browser check */}
            <StatusChip status={r.scorecard.internallyConsistent ? "CONSISTENT" : "INCONSISTENT"}
              tone={r.scorecard.internallyConsistent ? "ok" : "bad"}
              label={r.scorecard.internallyConsistent ? "INTERNALLY CONSISTENT" : "INCONSISTENT"} />
          </span>
        ) : undefined}>
        <SectionNotice section={sectionOf(r, "scorecard")} />
        {r.scorecard && (
          <Fold label="Show the factor breakdown" count={r.scorecard.factors.length}>
            <div className="small muted">
              score × weight is the server's recompute, shown only to evidence that the stored contribution is internally
              consistent — it never replaces it.
            </div>
            <StatGrid>
              <Stat label="Stored factor total" value={num(r.scorecard.totalScore, 4)} />
              <Stat label="Sum of contributions" value={num(r.scorecard.contributionTotal, 4)}
                delta={`variance ${num(r.scorecard.contributionVariance, 6)}`} />
              <Stat label="Sum of weights" value={num(r.scorecard.weightTotal, 3)} />
              <Stat label="Factors" value={String(r.scorecard.factors.length)} />
            </StatGrid>
            <DataTable minimal id="companyrating-factors" columns={FACTOR_COLS} rows={r.scorecard.factors}
              rowKey={(f) => f.factor} empty="No factors in the stored breakdown." />
            {Object.keys(r.scorecard.quantitativeSource ?? {}).length > 0 && (
              <div className="small muted">
                Quantitative source: {String(r.scorecard.quantitativeSource.template ?? dash)}
                {r.scorecard.quantitativeSource.note ? <> · {String(r.scorecard.quantitativeSource.note)}</> : null}
              </div>
            )}
          </Fold>
        )}
      </Card>

      <Card title="Override & approval provenance"
        sub="Who moved the grade, on what reason code — and the named human who signed it at the routed authority."
        right={
          <span className="row gap-6">
            {/* OVERRIDDEN is a grade-event word, not a workflow status: it moved the grade, so it reads warn */}
            {p.overridden ? <StatusChip status="OVERRIDDEN" tone="warn" /> : <StatusChip status="NONE" label="NO OVERRIDE" />}
            <StatusChip status={p.confirmed ? "CONFIRMED" : "PENDING_CONFIRMATION"} label={p.confirmed ? undefined : "NOT CONFIRMED"} />
          </span>
        }>
        <SectionNotice section={sectionOf(r, "provenance")} />
        {/* The signature leads (who confirmed, at what state); the override record and the routed authority fold. */}
        <KeyValue keyPrefix="sig" items={[
          ["Approval status", <StatusChip status={p.approvalStatus} />],
          ["Confirmed by", p.confirmedBy ?? dash],
          ["Confirmed at", when(p.confirmedAt)],
        ]} />
        <div className="row mt-12">
          <NavLink to="risklab" opts={{ focus: "tab:override" }} kind="chip">Override on Risk Lab →</NavLink>
          <span className="muted small">The override gate itself lives on Risk Lab.</span>
        </div>
        <Fold label="Show the override record and the routed authority">
          <div className="grid cols-2">
            <KeyValue keyPrefix="ovr" items={[
              ["Overridden", yesNo(p.overridden)],
              ["Notch movement", p.overridden ? <span className="num">{notches(p.overrideNotches)}</span> : dash],
              ["Reason code", p.reasonCode ?? dash],
              ["Override note", p.overrideNote ?? dash],
              ["Overridden by", p.overriddenBy ?? dash],
              ["Escalated", yesNo(p.escalated)],
            ]} />
            <KeyValue keyPrefix="apr" items={[
              ["Approval required", yesNo(p.approvalRequired)],
              ["Required authority", p.requiredAuthority ? authorityLabel(p.requiredAuthority) : dash],
            ]} />
          </div>
        </Fold>
      </Card>

      <Card title="Capital & RWA" right={<DeterministicBadge label="OF RECORD" />}>
        <SectionNotice section={sectionOf(r, "capital")} />
        {r.capital && (
          <StatGrid>
            <Stat label="RWA" value={money(r.capital.rwa, ccy)} delta={`density ${pct(r.capital.rwaDensity, 2)}`} />
            <Stat label="Capital required" value={money(r.capital.capitalRequired, ccy)}
              delta={`ratio ${pct(r.capital.capitalRatio, 2)}`} />
            <Stat label="Applied risk weight" value={pct(r.capital.appliedRiskWeight, 2)}
              delta={`base ${pct(r.capital.baseRiskWeight, 2)}`} />
          </StatGrid>
        )}
        <Fold label="Show the capital basis and the external-rating (ECRA) readout">
          <div className="small muted">
            The capital of record with its rule-pack provenance, and — beside it — what the ECRA pack would consume from the
            accepted external ratings.
          </div>
          {r.capital && (
            <KeyValue keyPrefix="cap" items={[
              ["Exposure class", r.capital.exposureClass ?? dash],
              ["Jurisdiction", r.capital.jurisdiction ?? dash],
              ["EAD", money(r.capital.ead, ccy)],
              ["Secured / unsecured portion", `${money(r.capital.securedPortion, ccy)} / ${money(r.capital.unsecuredPortion, ccy)}`],
              ["Collateral haircut", pct(r.capital.collateralHaircut, 2)],
              ["Rule packs", <span className="mono">{r.capital.capitalPack ?? dash} · {r.capital.ecraPack ?? dash}</span>],
              ["Computed at", when(r.capital.computedAt)],
            ]} />
          )}
          <EcraReadout counterpartyRef={r.obligor?.counterpartyRef ?? deal?.counterpartyRef} capital={r.capital} currency={ccy} />
        </Fold>
      </Card>

      <Card title="RAROC pricing of record"
        right={r.pricing ? (
          <span className="row gap-6">
            <DeterministicBadge label="OF RECORD" />
            <StatusChip status={r.pricing.belowHurdle ? "BELOW_HURDLE" : "MEETS_HURDLE"} />
          </span>
        ) : undefined}>
        <SectionNotice section={sectionOf(r, "pricing")} />
        {r.pricing && (
          <>
            <StatGrid>
              <Stat label="Recommended rate" value={pct(r.pricing.recommendedRate, 3)} />
              <Stat label="RAROC" value={pct(r.pricing.raroc, 2)} delta={`hurdle ${pct(r.pricing.hurdleRaroc, 2)}`}
                tone={r.pricing.belowHurdle ? "bad" : "ok"} />
              <Stat label="Expected loss" value={money(r.pricing.expectedLoss, ccy)} />
              <Stat label="Capital charge" value={money(r.pricing.capitalCharge, ccy)} />
            </StatGrid>
            <Fold label="Show cost of funds, opex and the EAD used">
              <div className="small muted">
                The risk-adjusted price of record. Quoted, not re-derived — producing this document leaves it untouched.
              </div>
              <KeyValue keyPrefix="prc" items={[
                ["Cost of funds / opex", `${money(r.pricing.costOfFundsAmount, ccy)} / ${money(r.pricing.opexAmount, ccy)}`],
                ["EAD used", money(r.pricing.ead, ccy)],
                ["Computed at", when(r.pricing.computedAt)],
              ]} />
            </Fold>
          </>
        )}
        <div className="row mt-12">
          <NavLink to="pricinglab" kind="chip">Pricing Lab →</NavLink>
        </div>
      </Card>

      <Card title="Peer positioning"
        right={
          <span className="row gap-6">
            <DeterministicBadge label="DETERMINISTIC · ADVISORY" />
            {r.peers && <span className="badge neutral nowrap">{r.peers.basis} · n={r.peers.cohortSize}</span>}
          </span>
        }>
        <SectionNotice section={sectionOf(r, "peers")} />
        {r.peers && (
          <Fold label="Show the peer percentiles" count={r.peers.metrics.length}>
            <div className="small muted">
              Percentiles over comparable BOOKED exposures. Advisory statistics — never a figure of record.
            </div>
            <DataTable minimal id="companyrating-peers" columns={PEER_COLS} rows={r.peers.metrics}
              rowKey={(m) => m.metric} empty="No metrics in the cohort." />
            {r.peers.note && <div className="small muted">{r.peers.note}</div>}
          </Fold>
        )}
      </Card>

      <Card title="Obligor rollup"
        sub="The booked-exposure rollup for this obligor, quoted field by field. Absent until the deal is booked."
        right={<NavLink to="customer360" kind="chip">Customer-360 →</NavLink>}>
        <SectionNotice section={sectionOf(r, "obligorRollup")} />
        {r.obligorRollup && (
          <Fold label="Show the obligor rollup">
            <ObligorRollup rollup={r.obligorRollup} ccy={ccy || undefined} />
          </Fold>
        )}
      </Card>

      <Card title="Grade history">
        <SectionNotice section={sectionOf(r, "history")} />
        {r.history && (
          <Fold label="Show the grade history" count={historyRows.length}>
            <div className="small muted">
              Every scoring run merged with the append-only grade events (proposed / overridden / confirmed) and their named
              actors — oldest first.
            </div>
            <DataTable id="companyrating-history" columns={HISTORY_COLS} rows={historyRows}
              rowKey={(h) => String(h._i)} initialPageSize={25} empty="No grade movements recorded." />
          </Fold>
        )}
      </Card>
    </>
  );
}
