/**
 * RiskLab — advisory risk overlays: statistical RAG scoring + macro directional
 * impact assessments. Non-binding; never rewrites the authoritative deterministic
 * rating produced by the risk engine.
 */
import { useState } from "react";
import { origination, risk, models, peers, audit, fmt, withdrawalNotice, autoscoringAnswers } from "../api";
import { useApp } from "../app-context";
import { AiBadge, Badge, Button, Card, CodeSelect, DeterministicBadge, EmptyState, Field, GradeBadge, GovFlow, GovSplit, HumanBadge, InfoDot, ProvenanceBadge, Select, Stat, Tabs, Unchanged, useAsync } from "../ui";
import { CalibrationChip } from "./CalibrationPreview";
import { PeerBenchmark } from "../PeerBenchmark";
import { ExplainCard, type XaiFactor } from "../xai";
// ---- [R9-F] rating explainability + risk-entity manual reference (own tab below) ----
import { RatingExplainPanel } from "./RatingExplain";
// ---- [R9-F] end ----
import { useCodes } from "../code-values";
import { authorityLabel, canRole } from "../authz";

type SectorOutlook = string;

interface MacroForm {
  scenarioName: string;
  interestRateBps: string;
  gdpGrowthDeltaPct: string;
  fxDepreciationPct: string;
  sectorOutlook: SectorOutlook;
  commodityShockPct: string;
}

const BLANK_MACRO: MacroForm = {
  scenarioName: "",
  interestRateBps: "0",
  gdpGrowthDeltaPct: "0",
  fxDepreciationPct: "0",
  sectorOutlook: "STABLE",
  commodityShockPct: "0",
};

function ragBandKind(band: string): string {
  if (band === "RED") return "bad";
  if (band === "AMBER") return "warn";
  return "ok";
}

function directionKind(dir: string): string {
  if (dir === "UP") return "bad";
  if (dir === "DOWN") return "ok";
  return "info";
}

function approvalStatusKind(status?: string): string {
  if (status === "APPROVED") return "ok";
  if (status === "PENDING_APPROVAL") return "warn";
  return "info";
}

/**
 * Configurable, parameter-routed scoring approval. The score is computed deterministically (AI
 * where it helps stays out of the figure path); a named human holding the routed authority
 * APPROVES it. Approval is a gate — it never moves the authoritative grade / PD.
 */
function ScoringApproval({ approval, confirmed, busy, actor, onApprove }: {
  approval: any;
  confirmed: boolean;
  busy: boolean;
  actor: string;
  onApprove: () => void;
}) {
  const { roles } = useApp();
  const authority: string = approval?.requiredAuthority ?? "CREDIT_OFFICER";
  const status: string = approval?.approvalStatus ?? (confirmed ? "APPROVED" : "PENDING_APPROVAL");
  const required: boolean = approval?.approvalRequired !== false;
  const decided = status === "APPROVED" || confirmed;
  // Advisory authority hint — mirrors the server confirm-rank gate (default-permissive).
  const mayApprove = canRole(authority, roles, actor);
  return (
    <div style={{ marginTop: 14, paddingTop: 12, borderTop: "1px solid var(--border, #e5e7eb)" }}>
      <div className="inline" style={{ gap: 12, flexWrap: "wrap", alignItems: "center" }}>
        <GovFlow lane="deterministic" ai="SCORECARD SCORES" human="HUMAN APPROVES" note="deterministic figure · human gate" />
        <Badge kind="info">Routed to {authority}</Badge>
        <Badge kind={approvalStatusKind(status)}>{status}</Badge>
        {!required && <Badge>approval not required</Badge>}
        <Unchanged label="GRADE / PD PRESERVED" />
      </div>
      <div className="inline" style={{ gap: 10, marginTop: 10, alignItems: "center" }}>
        <span className="authz-gate"
          title={mayApprove ? undefined : `Requires ${authorityLabel(authority)} authority`}>
          <Button kind="primary" busy={busy} disabled={busy || decided || !mayApprove} onClick={onApprove}>
            {decided ? "Approved" : `Approve as ${authority}`}
          </Button>
        </span>
        <span className="muted" style={{ fontSize: 12 }}>
          Acting as {actor} · confirming actor must hold {authority} authority; the overrider cannot self-approve.
        </span>
      </div>
    </div>
  );
}

export default function RiskLab() {
  const { actor, notify, ref: ctxRef } = useApp();
  const apps = useAsync(() => origination.list(), []);
  const [ref, setRef] = useState<string>(ctxRef ?? "");
  // Which workflow tab is showing (Item: Risk Lab is a tabbed workspace, not one long scroll).
  const [tab, setTab] = useState<string>("rating");

  // Authoritative rating summary
  const ratingAsync = useAsync(
    () => (ref ? risk.summary(ref) : Promise.reject(new Error("no-ref"))),
    [ref],
  );

  // RAG history
  const ragAsync = useAsync(
    () => (ref ? risk.ragHistory(ref) : Promise.resolve([] as any[])),
    [ref],
  );

  // Macro history
  const macroAsync = useAsync(
    () => (ref ? risk.macroHistory(ref) : Promise.resolve([] as any[])),
    [ref],
  );

  // Scoring model — shared so the manual-override card can echo the advisory
  // composite as read-only context (stays in sync as answers are captured/confirmed).
  const modelAsync = useAsync(
    () => (ref ? models.render(ref).catch(() => null) : Promise.resolve(null)),
    [ref],
  );

  // Configurable, parameter-routed scoring approval — the routed authority + status.
  const approvalAsync = useAsync(
    () => (ref ? risk.scoringApproval(ref).catch(() => null) : Promise.resolve(null)),
    [ref],
  );

  // Rating trail (append-only rating history). Two sources, in preference order:
  //   1. risk-service GET /api/risk/{ref}/rating/trail — the purpose-built endpoint (delivered by
  //      a sibling unit; may not exist in a given build);
  //   2. the universal append-only audit trail for the deal (helix-common /api/audit/subject),
  //      filtered to the RATING_* events — always present, so the panel is useful today.
  // Fetched LAZILY (only while the trail tab is open) so no other Risk Lab visit pays for a
  // request, and wrapped in a result envelope so a failure is an in-panel notice, never a
  // page-level error.
  const trailAsync = useAsync<{ ok: boolean; source?: TrailSource; data?: any; error?: string } | null>(
    () => (ref && tab === "trail" ? loadRatingTrail(ref) : Promise.resolve(null)),
    [ref, tab],
  );

  // RAG busy state
  const [ragBusy, setRagBusy] = useState(false);
  const [approveBusy, setApproveBusy] = useState(false);

  // Macro form state
  const [macroForm, setMacroForm] = useState<MacroForm>(BLANK_MACRO);
  const [macroBusy, setMacroBusy] = useState(false);

  const reloadAll = () => {
    ratingAsync.reload();
    ragAsync.reload();
    macroAsync.reload();
    modelAsync.reload();
    approvalAsync.reload();
    trailAsync.reload();
  };

  // Human approval gate: confirming the score (the confirming actor must hold ≥ the routed
  // authority; the overrider cannot self-confirm). The authoritative figures never move.
  const handleApproveScore = async () => {
    if (!ref) return;
    setApproveBusy(true);
    try {
      await risk.confirmRating(ref, actor);
      notify("Score approved (rating confirmed)");
      ratingAsync.reload();
      approvalAsync.reload();
    } catch (e: any) {
      notify(e.message, true);
    } finally {
      setApproveBusy(false);
    }
  };

  const handleAssessRag = async () => {
    if (!ref) return;
    setRagBusy(true);
    try {
      await risk.assessRag(ref, actor);
      notify("RAG assessment complete");
      ragAsync.reload();
    } catch (e: any) {
      notify(e.message, true);
    } finally {
      setRagBusy(false);
    }
  };

  const handleMacroSubmit = async () => {
    if (!ref || !macroForm.scenarioName.trim()) {
      notify("Enter a scenario name first", true);
      return;
    }
    setMacroBusy(true);
    try {
      await risk.macroImpact(
        ref,
        {
          scenarioName: macroForm.scenarioName,
          interestRateBps: Number(macroForm.interestRateBps),
          gdpGrowthDeltaPct: Number(macroForm.gdpGrowthDeltaPct),
          fxDepreciationPct: Number(macroForm.fxDepreciationPct),
          sectorOutlook: macroForm.sectorOutlook,
          commodityShockPct: Number(macroForm.commodityShockPct),
        },
        actor,
      );
      notify("Macro impact assessment complete");
      macroAsync.reload();
    } catch (e: any) {
      notify(e.message, true);
    } finally {
      setMacroBusy(false);
    }
  };

  const applyPreset = (preset: Partial<MacroForm>) => {
    setMacroForm((f) => ({ ...f, ...preset }));
  };

  // The obligor name for the selected deal (from the applications list) so headers read
  // "Acme Ltd · APP-123" rather than a bare reference.
  const selectedApp = (apps.data ?? []).find((a: any) => a.reference === ref) ?? null;
  const dealTitle = ref ? [selectedApp?.counterpartyName, ref].filter(Boolean).join(" · ") : "";

  const sum = ratingAsync.data;
  const rating = sum?.rating ?? null;
  const capital = sum?.capital ?? null;
  const pricing = sum?.pricing ?? null;
  const perFacilityCapital: any[] = capital?.trace?.perFacility ?? [];

  // Peer-cohort benchmark — reuses the metrics already loaded by risk.summary (rating / capital /
  // pricing) + the deal's segment/sector. Segment is the only hard requirement; every other metric
  // is optional and simply enriches the subject's percentile position. Advisory & deterministic.
  const peerSegment: string | undefined = selectedApp?.segment;
  const peerReady = !!(ref && peerSegment);
  // Re-key the PeerBenchmark on the metric signature so it refetches once the summary arrives.
  const peersKey = [
    ref, peerSegment ?? "", rating?.finalGrade ?? "", rating?.pd ?? "", capital?.ead ?? "",
    capital?.rwa ?? "", pricing?.raroc ?? "", pricing?.recommendedRate ?? "",
  ].join(":");
  const loadPeers = () =>
    peers.adhoc({
      segment: peerSegment as string,
      sector: selectedApp?.sector,
      grade: rating?.finalGrade,
      pd: rating?.pd,
      lgd: rating?.lgd,
      ead: capital?.ead,
      rwa: capital?.rwa,
      raroc: pricing?.raroc,
      rate: pricing?.recommendedRate,
      excludeRef: ref,
    });
  const latestRag = (ragAsync.data ?? [])[0] ?? null;
  const latestMacro = (macroAsync.data ?? [])[0] ?? null;

  // Advisory RAG overlay — factor breakdown, mapped onto the unified XAI factor model.
  const ragFactors: XaiFactor[] = (latestRag?.factors?.breakdown ?? []).map((r: any) => ({
    label: <span className="mono">{r.key}</span>,
    value: fmt.num(r.value, 2),
    subScore: fmt.num(r.subScore, 1),
    weight: fmt.num(r.weight, 2),
    contribution: fmt.num(r.contribution, 2),
    tag: r.imputed ? { label: "imputed", kind: "info" } : undefined,
  }));

  // Advisory macro overlay — per-driver PD-multiplier contributions, unified XAI model.
  const macroFactors: XaiFactor[] = latestMacro?.contributions
    ? Object.entries(latestMacro.contributions).map(([k, v]: [string, any]) => {
        const isObj = v && typeof v === "object";
        const isNet = k === "net_multiplier";
        const deltaVal = isNet ? v : (isObj ? v.pdMultiplierDelta : v);
        const note = isNet ? "applied to baseline PD" : (isObj ? v.note : "");
        return {
          label: isNet ? <b>{k}</b> : <span className="mono">{k}</span>,
          contribution: isNet
            ? <b>×{typeof v === "number" ? v.toFixed(2) : String(v)}</b>
            : (typeof deltaVal === "number" ? (deltaVal >= 0 ? "+" : "") + (deltaVal * 100).toFixed(1) + "%" : String(deltaVal)),
          note: note ? <small className="prov">{note}</small> : undefined,
          emphasise: isNet,
        } as XaiFactor;
      })
    : [];

  // Authoritative scorecard — the QUANTITATIVE rating basis. Every factor is a ratio auto-derived
  // from the analyst-confirmed financial spread; the weighted roll-up is deterministic and AI-free.
  // Shown for transparency only — no advisory overlay ever moves it.
  const scorecardFactors: XaiFactor[] = Object.entries(rating?.scoreBreakdown?.factors ?? {}).map(
    ([k, v]: [string, any]) => ({
      label: <span className="mono">{k}</span>,
      value: fmt.num(v.value, 2),
      subScore: fmt.num(v.score, 1),
      weight: fmt.num(v.weight, 2),
      contribution: fmt.num(v.contribution, 2),
    }),
  );
  const gradeSource: string | undefined = rating?.scoreBreakdown?.gradeSource;
  const scorecardSource: string | undefined = rating?.scoreBreakdown?.scorecardSource;

  return (
    <div className="grid">
      {/* Governance banner */}
      <div className="gov-banner">
        <h3>AI recommends. Humans decide. The rating of record never moves. <InfoDot text={<>
          Risk Lab runs statistical RAG scoring and macro stress overlays as <b>advisory, non-binding</b> signals.
          They read the same ratios the deterministic scorecard reads — but they never rewrite the authoritative rating.
        </>} /></h3>
        <div className="gb-chips">
          <span className="gb-chip"><b>AI</b> · advisory overlays</span>
          <span className="gb-chip"><b>Human</b> · credit decision</span>
          <span className="gb-chip"><b>Deterministic</b> · PD / LGD / EAD</span>
          <span className="gb-chip">Every output <b>audited</b> as an AI event</span>
        </div>
      </div>

      {/* Deal selector */}
      <Card title="Deal selector">
        <div className="grid cols-2" style={{ alignItems: "end" }}>
          <Field label="Application">
            <Select
              value={ref}
              onChange={(v) => { setRef(v); }}
              placeholder="— select a deal —"
              options={(apps.data ?? []).map((a: any) => ({
                code: a.reference, label: `${a.reference} · ${a.counterpartyName} · ${a.status}`,
              }))}
            />
          </Field>
          <Button kind="subtle" onClick={reloadAll} disabled={!ref}>Refresh</Button>
        </div>

        {/* Selected-deal context — the obligor name concatenated with the reference. */}
        {ref && (
          <div className="inline" style={{ marginTop: 12, gap: 10, alignItems: "center", flexWrap: "wrap" }}>
            <span className="muted" style={{ fontSize: 12 }}>Selected deal</span>
            <b>{dealTitle}</b>
            {rating && <GradeBadge grade={rating.finalGrade} />}
            {rating && <CalibrationChip rating={rating} compact />}
          </div>
        )}
      </Card>

      {!ref && (
        <Card>
          <EmptyState
            glyph="◎"
            title="Select a deal to run advisory overlays"
            sub="Pick an application above. Risk Lab then offers a statistical RAG band and macro stress overlays — both advisory, neither ever rewrites the authoritative rating."
          />
        </Card>
      )}

      {ref && (
      <>
        {/* Tabbed workspace — the sections that used to stack in one long scroll. */}
        <Tabs
          tabs={[
            { key: "rating", label: "Rating & scorecard" },
            { key: "trail", label: "Rating trail" },
            /* ---- [R9-F] ---- */
            { key: "explain", label: "Explainability" },
            /* ---- [R9-F] end ---- */
            { key: "rag", label: "Governance (RAG)" },
            { key: "capital", label: "Capital" },
            { key: "macro", label: "Macro" },
            { key: "model", label: "Model" },
            { key: "peers", label: "Peers" },
            { key: "override", label: "Override" },
          ]}
          active={tab}
          onChange={setTab}
        />

        {/* ── Rating & scorecard ── */}
        {tab === "rating" && (
          <div role="tabpanel" id="tabpanel-rating" aria-labelledby="tab-rating" className="grid">
            <Card title="Rating & scorecard" sub={dealTitle}>
              {ratingAsync.loading && <div className="loading">Loading rating…</div>}
              {!ratingAsync.loading && ratingAsync.error && (
                <div className="muted">Rate the deal first to see the authoritative rating here.</div>
              )}
              {!ratingAsync.loading && rating && (
                <>
                  <div className="grid cols-3">
                    <Stat label="Final grade" value={<GradeBadge grade={rating.finalGrade} />} />
                    <Stat label="Model grade" value={<GradeBadge grade={rating.modelGrade} />} />
                    <Stat label="PD" value={fmt.pct(rating.pd, 2)} />
                  </div>
                  <div className="inline" style={{ gap: 8, marginTop: 6 }}>
                    <span className="muted" style={{ fontSize: 12 }}>Calibration of record</span>
                    <CalibrationChip rating={rating} />
                  </div>
                  <ScoringApproval
                    approval={approvalAsync.data}
                    confirmed={!!rating.confirmed}
                    busy={approveBusy}
                    actor={actor}
                    onApprove={handleApproveScore}
                  />

                  {/* Quantitative rating basis — the deterministic scorecard, auto from the spread. */}
                  {scorecardFactors.length > 0 && (
                    <div style={{ marginTop: 16, paddingTop: 12, borderTop: "1px solid var(--border, #e5e7eb)" }}>
                      <div className="inline" style={{ gap: 10, marginBottom: 8, alignItems: "center", flexWrap: "wrap" }}>
                        <DeterministicBadge label="QUANTITATIVE · AUTO FROM SPREAD" />
                        <span className="muted" style={{ fontSize: 12 }}>
                          The default scorecard is 100% quantitative — computed from ratios in the analyst-confirmed
                          spread. Deterministic and AI-free; qualitative parameters live in the scoring model below.
                          {gradeSource === "MODEL_OF_RECORD" &&
                            " (This deal's grade of record is the qualitative model composite; the scorecard is the quantitative reference.)"}
                        </span>
                      </div>
                      <ExplainCard
                        title="Quantitative scorecard — auto from spread"
                        subtitle="Each factor is a ratio derived from the analyst-confirmed financial spread; the weighted roll-up is the deterministic scorecard score. Deliberately AI-free."
                        compact
                        explanation={{
                          factors: scorecardFactors,
                          factorHeaders: { factor: "Factor", value: "Ratio", subScore: "Score / 100", weight: "Weight", contribution: "Contribution" },
                          method: `Deterministic scorecard · source ${scorecardSource ?? "built-in"}`,
                        }}
                      />
                    </div>
                  )}
                </>
              )}
            </Card>
          </div>
        )}

        {/* ── Rating trail — the append-only rating history (was missing entirely) ── */}
        {tab === "trail" && (
          <div role="tabpanel" id="tabpanel-trail" aria-labelledby="tab-trail" className="grid">
            <RatingTrailCard
              dealTitle={dealTitle}
              loading={trailAsync.loading}
              result={trailAsync.data}
              onReload={() => trailAsync.reload()}
            />

          </div>
        )}

        {/* ---- [R9-F] Explainability — deterministic per-factor contributions, band-boundary
             drivers, distance to the next grade, an advisory narrative beside the unchanged
             grade, and the risk-entity manual reference. ---- */}
        {tab === "explain" && (
          <div role="tabpanel" id="tabpanel-explain" aria-labelledby="tab-explain" className="grid">
            <RatingExplainPanel reference={ref} dealTitle={dealTitle} />
          </div>
        )}
        {/* ---- [R9-F] end ---- */}

        {/* ── Governance (RAG) — the signature AI-advisory ↔ authoritative-unchanged split + RAG assessment ── */}
        {tab === "rag" && (
          <div role="tabpanel" id="tabpanel-rag" aria-labelledby="tab-rag" className="grid">
            {rating && (
              <Card title="Governance view" sub="One glance: the AI overlay on the left, the figure of record on the right — untouched.">
                <GovSplit
                  advisoryLabel="Statistical RAG (advisory)"
                  advisory={
                    latestRag ? (
                      <div className="inline" style={{ gap: 14 }}>
                        <Badge kind={ragBandKind(latestRag.band)}>{latestRag.band}</Badge>
                        <span style={{ fontSize: 22, fontWeight: 750 }}>{latestRag.score}<span className="muted" style={{ fontSize: 13, fontWeight: 500 }}> / 100</span></span>
                      </div>
                    ) : <span className="muted">Run “Assess RAG” to generate the advisory band.</span>
                  }
                  authLabel="Authoritative rating"
                  auth={
                    <div className="inline" style={{ gap: 12 }}>
                      <GradeBadge grade={rating.finalGrade} />
                      <span className="muted" style={{ fontSize: 13 }}>PD {fmt.pct(rating.pd, 2)}</span>
                    </div>
                  }
                />
              </Card>
            )}

            {/* The chip follows the LATEST assessment's own persisted llmDrafted (RagAssessment
                publishes it, from the same observation as its RAG_ASSESSED stamp), so it is
                correct on BOTH branches. The band, the 0-100 score and every per-factor
                contribution are deterministic either way — only the prose narrative can be a
                model's. With no assessment yet there is no object whose provenance could be
                stated, so the card says what it IS rather than asserting a lane for nothing. */}
            <Card
              title="RAG Assessment"
              sub="Statistical scoring of deal-level risk indicators into RED / AMBER / GREEN bands. Advisory overlay — does not modify the authoritative rating."
              right={latestRag
                ? <ProvenanceBadge modelDrafted={latestRag.llmDrafted}
                    aiLabel="AI NARRATIVE · ADVISORY" engineLabel="ADVISORY · DETERMINISTIC" />
                : <Badge kind="det">ADVISORY OVERLAY</Badge>}
            >
              <div className="btnrow">
                <Button onClick={handleAssessRag} disabled={!ref || ragBusy} busy={ragBusy}>
                  Assess RAG
                </Button>
                <span className="muted">Acting as {actor}</span>
              </div>

              {ragAsync.loading && ref && <div className="loading">Loading RAG history…</div>}

              {latestRag && (
                <>
                  <div className="grid cols-3" style={{ marginTop: 12 }}>
                    <Stat
                      label="Band"
                      value={
                        <Badge kind={ragBandKind(latestRag.band)}>
                          {latestRag.band}
                        </Badge>
                      }
                    />
                    <Stat label="Score" value={`${latestRag.score} / 100`} />
                    <Stat label="Grade snapshot" value={<GradeBadge grade={latestRag.gradeSnapshot} />} />
                  </div>

                  {latestRag.advisory && (
                    <div className="prov" style={{ marginTop: 10 }}>{latestRag.advisory}</div>
                  )}

                  {latestRag && (
                    <div style={{ marginTop: 14 }}>
                      <ExplainCard
                        title="Why this RAG band"
                        subtitle="Statistical roll-up of deal-level risk indicators into the advisory band."
                        compact
                        explanation={{
                          factors: ragFactors,
                          factorHeaders: { factor: "Factor", value: "Value", subScore: "Sub-score", weight: "Weight", contribution: "Contribution" },
                          method: `Assessed ${new Date(latestRag.createdAt).toLocaleString()} · method: ${latestRag.method}`,
                        }}
                      />
                    </div>
                  )}
                </>
              )}

              {!ragAsync.loading && !latestRag && ref && (
                <div className="muted" style={{ marginTop: 8 }}>No RAG assessments yet — click Assess RAG.</div>
              )}
            </Card>
          </div>
        )}

        {/* ── Capital ── */}
        {tab === "capital" && (
          <div role="tabpanel" id="tabpanel-capital" aria-labelledby="tab-capital" className="grid">
            {capital ? (
              <Card
                title="Capital — deterministic RWA"
                sub="Standardised-approach RWA & capital. Multi-facility deals aggregate a per-facility RWA (each facility's CCF + its linked/apportioned collateral); a single facility is the historical single-figure computation."
                right={<DeterministicBadge label="CAPITAL · DETERMINISTIC" />}
              >
                <div className="grid cols-3">
                  <Stat label="Exposure class" value={capital.exposureClass} />
                  <Stat label="EAD (post-CCF)" value={<span className="num">{fmt.money(capital.ead)}</span>} />
                  <Stat label="Applied risk weight" value={fmt.pct(capital.appliedRiskWeight, 0)} />
                  <Stat label="Secured portion" value={<span className="num">{fmt.money(capital.securedPortion)}</span>} />
                  <Stat label="RWA" value={<span className="num">{fmt.money(capital.rwa)}</span>} />
                  <Stat label="Capital required" value={<span className="num">{fmt.money(capital.capitalRequired)}</span>} />
                </div>

                {perFacilityCapital.length > 0 ? (
                  <div style={{ marginTop: 12 }}>
                    <div className="prov" style={{ marginBottom: 6 }}>
                      Per-facility RWA (aggregates to the deal RWA above):
                    </div>
                    <table>
                      <thead>
                        <tr>
                          <th>Facility</th>
                          <th>Type</th>
                          <th className="num">Amount</th>
                          <th className="num">CCF</th>
                          <th className="num">Exposure</th>
                          <th className="num">Collateral cover</th>
                          <th className="num">RWA</th>
                          <th className="num">Capital</th>
                        </tr>
                      </thead>
                      <tbody>
                        {perFacilityCapital.map((f: any) => (
                          <tr key={f.facilityReference}>
                            <td className="mono">{f.facilityReference}</td>
                            <td>{f.facilityType}</td>
                            <td className="num">{fmt.money(f.nominalAmount)}</td>
                            <td className="num">{fmt.num(f.ccf, 2)}</td>
                            <td className="num">{fmt.money(f.exposureAfterCcf)}</td>
                            <td className="num">{fmt.money(f.collateralCover)}</td>
                            <td className="num">{fmt.money(f.rwa)}</td>
                            <td className="num">{fmt.money(f.capitalRequired)}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                ) : (
                  <div className="muted" style={{ marginTop: 10 }}>
                    Single-facility deal — RWA is the historical single-figure computation (no per-facility split).
                  </div>
                )}
              </Card>
            ) : (
              <Card title="Capital — deterministic RWA" right={<DeterministicBadge label="CAPITAL · DETERMINISTIC" />}>
                <div className="muted">No capital projection yet — rate the deal and compute capital on the deal workspace to see RWA here.</div>
              </Card>
            )}
          </div>
        )}

        {/* ── Macro ── */}
        {tab === "macro" && (
          <div role="tabpanel" id="tabpanel-macro" aria-labelledby="tab-macro" className="grid">
            {/* Same rule as the RAG card: every PD, Δbps, notch and direction is deterministic;
                a configured model only rewrites the rationale text. */}
            <Card
              title="Macro Impact Assessment"
              sub="Directional overlay estimating PD impact under macro scenario assumptions. Non-binding; never overwrites the authoritative rating."
              right={latestMacro
                ? <ProvenanceBadge modelDrafted={latestMacro.llmDrafted}
                    aiLabel="AI RATIONALE · ADVISORY" engineLabel="ADVISORY · DETERMINISTIC" />
                : <Badge kind="det">ADVISORY OVERLAY</Badge>}
            >
              <div className="btnrow" style={{ marginBottom: 10 }}>
                <Button
                  kind="ghost"
                  onClick={() =>
                    applyPreset({
                      scenarioName: "Stagflation",
                      interestRateBps: "200",
                      gdpGrowthDeltaPct: "-2",
                      sectorOutlook: "DETERIORATING",
                    })
                  }
                >
                  Stagflation
                </Button>
                <Button
                  kind="ghost"
                  onClick={() =>
                    applyPreset({
                      scenarioName: "Soft landing",
                      interestRateBps: "-100",
                      gdpGrowthDeltaPct: "2",
                      sectorOutlook: "IMPROVING",
                    })
                  }
                >
                  Soft landing
                </Button>
              </div>

              <div className="grid cols-2">
                <Field label="Scenario name">
                  <input
                    value={macroForm.scenarioName}
                    onChange={(e) => setMacroForm((f) => ({ ...f, scenarioName: e.target.value }))}
                    placeholder="e.g. Stagflation"
                  />
                </Field>
                <Field label="Sector outlook">
                  <CodeSelect
                    domain="SECTOR_OUTLOOK"
                    value={macroForm.sectorOutlook}
                    onChange={(v) =>
                      setMacroForm((f) => ({ ...f, sectorOutlook: v as SectorOutlook }))
                    }
                  />
                </Field>
                <Field label="Interest rate shift (bps)">
                  <input
                    type="number"
                    value={macroForm.interestRateBps}
                    onChange={(e) => setMacroForm((f) => ({ ...f, interestRateBps: e.target.value }))}
                  />
                </Field>
                <Field label="GDP growth delta (%)">
                  <input
                    type="number"
                    value={macroForm.gdpGrowthDeltaPct}
                    onChange={(e) => setMacroForm((f) => ({ ...f, gdpGrowthDeltaPct: e.target.value }))}
                  />
                </Field>
                <Field label="FX depreciation (%)">
                  <input
                    type="number"
                    value={macroForm.fxDepreciationPct}
                    onChange={(e) => setMacroForm((f) => ({ ...f, fxDepreciationPct: e.target.value }))}
                  />
                </Field>
                <Field label="Commodity shock (%)">
                  <input
                    type="number"
                    value={macroForm.commodityShockPct}
                    onChange={(e) => setMacroForm((f) => ({ ...f, commodityShockPct: e.target.value }))}
                  />
                </Field>
              </div>

              <div className="btnrow" style={{ marginTop: 8 }}>
                <Button onClick={handleMacroSubmit} disabled={!ref || macroBusy} busy={macroBusy}>
                  Run macro impact
                </Button>
              </div>

              {macroAsync.loading && ref && <div className="loading">Loading macro history…</div>}

              {latestMacro && (
                <>
                  <div className="grid cols-3" style={{ marginTop: 14 }}>
                    <Stat
                      label="Direction"
                      value={
                        <Badge kind={directionKind(latestMacro.direction)}>
                          {latestMacro.direction}
                        </Badge>
                      }
                    />
                    <Stat
                      label="PD delta (bps)"
                      value={<span className="num">{latestMacro.pdDeltaBps}</span>}
                      tone={latestMacro.pdDeltaBps > 0 ? "var(--bad)" : undefined}
                    />
                    <Stat label="Notch estimate" value={latestMacro.notchEstimate ?? "—"} />
                  </div>

                  <div className="grid cols-2" style={{ marginTop: 10 }}>
                    <Stat label="Baseline PD" value={fmt.pct(latestMacro.baselinePd, 2)} />
                    <Stat label="Stressed PD" value={fmt.pct(latestMacro.stressedPd, 2)} />
                  </div>

                  {latestMacro.rationale && (
                    <div className="prov" style={{ marginTop: 10 }}>{latestMacro.rationale}</div>
                  )}

                  {latestMacro.advisory && (
                    <div className="muted" style={{ marginTop: 6, fontSize: 12 }}>{latestMacro.advisory}</div>
                  )}

                  {latestMacro && (
                    <div style={{ marginTop: 14 }}>
                      <ExplainCard
                        title="Why this macro impact"
                        subtitle="Each driver's directional PD-multiplier contribution, and the net multiplier applied to the baseline PD."
                        compact
                        explanation={{
                          factors: macroFactors,
                          factorHeaders: { factor: "Driver", contribution: "PD multiplier Δ", note: "Basis" },
                          whatIf: `Under "${latestMacro.scenarioName}", modelled PD moves ${fmt.pct(latestMacro.baselinePd, 2)} → ${fmt.pct(latestMacro.stressedPd, 2)} (${latestMacro.pdDeltaBps >= 0 ? "+" : ""}${latestMacro.pdDeltaBps} bps). Directional overlay only — the authoritative rating is unchanged.`,
                          method: `Scenario: ${latestMacro.scenarioName} · assessed ${new Date(latestMacro.createdAt).toLocaleString()}`,
                        }}
                      />
                    </div>
                  )}
                </>
              )}

              {!macroAsync.loading && !latestMacro && ref && (
                <div className="muted" style={{ marginTop: 8 }}>No macro assessments yet — configure a scenario and run.</div>
              )}
            </Card>
          </div>
        )}

        {/* ── Model ── */}
        {tab === "model" && (
          <div role="tabpanel" id="tabpanel-model" aria-labelledby="tab-model" className="grid">
            <ModelCard
              refValue={ref}
              grade={ratingAsync.data?.rating?.finalGrade}
              model={modelAsync}
            />
          </div>
        )}

        {/* ── Peers — cross-cutting peer-cohort benchmark (deterministic, advisory) ── */}
        {tab === "peers" && (
          <div role="tabpanel" id="tabpanel-peers" aria-labelledby="tab-peers" className="grid">
            <Card
              title="Peer cohort benchmark"
              sub="Where this deal sits within comparable booked exposures — PD · LGD · RWA density · EAD · RAROC · priced rate. Deterministic statistics over the real book; advisory context, never a figure of record."
              right={<DeterministicBadge label="advisory peer view" />}
            >
              {peerReady ? (
                <PeerBenchmark key={peersKey} load={loadPeers} />
              ) : (
                <EmptyState
                  glyph="◴"
                  title="Segment unavailable"
                  sub="The peer cohort is keyed on the deal's segment. Once the application carries a segment, the benchmark appears here."
                />
              )}
            </Card>
          </div>
        )}

        {/* ── Override ── */}
        {tab === "override" && (
          <div role="tabpanel" id="tabpanel-override" aria-labelledby="tab-override" className="grid">
            {rating ? (
              <ManualOverrideCard
                refValue={ref}
                rating={rating}
                model={modelAsync.data}
                onChanged={reloadAll}
              />
            ) : (
              <Card title="Manual rating override" right={<HumanBadge label="HUMAN · MANUAL" />}>
                <div className="muted">Rate the deal first — a manual override changes the authoritative grade of record.</div>
              </Card>
            )}
          </div>
        )}
      </>
      )}
    </div>
  );
}

/**
 * Rating trail — the append-only history of the authoritative rating for one deal: when, what
 * happened, the from→to grade, the notch movement, the reason and the named actor. Risk Lab had
 * no rating-history surface at all before this panel.
 *
 * TWO sources, in preference order:
 *   1. risk-service {@code GET /api/risk/{ref}/rating/trail} — the purpose-built endpoint. It is
 *      delivered by a sibling unit and may be absent in a given build, so the rendering is
 *      deliberately DEFENSIVE: it accepts a bare array or an object wrapping one under
 *      entries/trail/events/history and tolerates alternative field names and extra fields.
 *   2. the universal append-only audit trail ({@code GET /api/audit/subject} on risk-service,
 *      auto-exposed by helix-common) filtered to the deal's RATING_* events. Always available, so
 *      the panel is useful with or without (1).
 *
 * Read-only surface: it displays history and never writes or moves a figure.
 *
 * NOTCH DIRECTION is DERIVED, never taken on trust. Two traps make every stored notch field
 * unusable as the movement:
 *   - the two services sign notches OPPOSITELY (risk-service {@code Rating.overrideNotches} is
 *     {@code index(from) - index(to)}, i.e. POSITIVE = UPGRADE; portfolio-service
 *     {@code GradeLadder.downgradeNotches} is the reverse); and
 *   - risk-service measures an override against the MODEL grade, which {@code overrideRating}
 *     never updates — so on a second override {@code model_grade}/{@code override_notches} is
 *     model-relative, NOT the movement from the previous grade of record.
 * So the movement is computed on the local ladder from the grade of record BEFORE the event to
 * the grade after it (for the audit-derived trail, the "before" is chained off the preceding
 * entry). Where a direction cannot be established we show an undirected magnitude rather than
 * inventing an arrow: rendering a credit-consequential figure upside-down here is not acceptable.
 */
type TrailSource = "RATING_TRAIL" | "AUDIT_TRAIL";

type TrailEntry = {
  at?: string; event?: string; fromGrade?: string; toGrade?: string;
  /** Signed, POSITIVE = DOWNGRADE (this component's single convention). */
  notchesDown?: number;
  /** Unsigned fallback when the direction cannot be established. */
  notchMagnitude?: number;
  reason?: string; actor?: string; actorType?: string;
};

/** The master ladder, best→worst — mirrors risk-service MasterScale.GRADES. */
const TRAIL_LADDER = ["AAA", "AA", "A", "BBB", "BB", "B", "CCC", "CC", "C", "D"];

/** HTTP statuses that mean "the route isn't deployed" — the only ones that fall back silently. */
const ROUTE_ABSENT = [404, 405, 501];

async function loadRatingTrail(ref: string):
    Promise<{ ok: boolean; source?: TrailSource; data?: any; error?: string }> {
  try {
    const rows = normaliseTrail(await risk.ratingTrail(ref));
    if (rows.length > 0) return { ok: true, source: "RATING_TRAIL", data: rows };
    // Reached the endpoint but it has nothing yet — the audit trail may still have history.
  } catch (e: any) {
    // A genuine failure of a DEPLOYED trail endpoint must NOT be masked by the fallback:
    // only an absent route (or a transport error with no status) degrades quietly.
    const status = e?.status;
    if (status !== undefined && !ROUTE_ABSENT.includes(status)) {
      return { ok: false, error: `rating-trail endpoint failed (HTTP ${status}): ${e?.message}` };
    }
  }
  try {
    const events = await audit.subject("risk", "Application", ref);
    return { ok: true, source: "AUDIT_TRAIL", data: trailFromAudit(events) };
  } catch (e: any) {
    return { ok: false, error: e?.message || "unavailable" };
  }
}

function firstOf(row: any, keys: string[]): any {
  for (const k of keys) {
    const v = row?.[k];
    if (v !== undefined && v !== null && v !== "") return v;
  }
  return undefined;
}

function asText(v: any): string | undefined {
  if (v === undefined || v === null) return undefined;
  if (typeof v === "string") return v;
  if (typeof v === "number" || typeof v === "boolean") return String(v);
  return undefined;
}

function asNumber(v: any): number | undefined {
  if (typeof v === "number" && Number.isFinite(v)) return v;
  if (typeof v === "string" && v.trim() !== "" && Number.isFinite(Number(v))) return Number(v);
  return undefined;
}

/**
 * Resolve the notch movement into this component's convention (positive = DOWNGRADE).
 *
 * ONLY the two grades decide it — they are unambiguous on the local ladder. Every stored notch
 * field is deliberately refused as a direction: risk-service's `overrideNotches` is signed the
 * other way round AND measured against the never-updated MODEL grade, so on a second override it
 * is not the movement at all. Such a field survives only as an UNDIRECTED magnitude, never as an
 * arrow.
 */
function resolveNotches(row: any, fromGrade?: string, toGrade?: string):
    { notchesDown?: number; notchMagnitude?: number } {
  const fi = fromGrade ? TRAIL_LADDER.indexOf(fromGrade.toUpperCase()) : -1;
  const ti = toGrade ? TRAIL_LADDER.indexOf(toGrade.toUpperCase()) : -1;
  if (fi >= 0 && ti >= 0) return { notchesDown: ti - fi };
  const magnitude = asNumber(firstOf(row,
    ["notches", "notchesDown", "notchChange", "notchDelta", "notchMovement", "overrideNotches"]));
  return magnitude === undefined ? {} : { notchMagnitude: Math.abs(magnitude) };
}

/** Pull a trail list out of whatever envelope the purpose-built endpoint returns. */
function normaliseTrail(payload: any): TrailEntry[] {
  const raw: any[] = Array.isArray(payload) ? payload
    : Array.isArray(payload?.entries) ? payload.entries
    : Array.isArray(payload?.trail) ? payload.trail
    : Array.isArray(payload?.events) ? payload.events
    : Array.isArray(payload?.history) ? payload.history
    : [];
  const rows: TrailEntry[] = raw
    .filter((r) => r && typeof r === "object")
    .map((r) => {
      // Deliberately NOT `modelGrade`: risk-service never updates it, so it is the scorecard
      // grade, not the grade of record this event moved away from.
      const fromGrade = asText(firstOf(r,
        ["fromGrade", "from", "previousGrade", "priorGrade", "oldGrade"]));
      const toGrade = asText(firstOf(r, ["toGrade", "to", "newGrade", "grade", "finalGrade"]));
      return {
        at: asText(firstOf(r,
          ["at", "occurredAt", "when", "timestamp", "createdAt", "recordedAt", "effectiveAt"])),
        event: asText(firstOf(r, ["event", "eventType", "type", "action", "stage"])),
        fromGrade,
        toGrade,
        ...resolveNotches(r, fromGrade, toGrade),
        reason: asText(firstOf(r, ["reason", "reasonCode", "rationale", "note", "summary", "comment"])),
        actor: asText(firstOf(r, ["actor", "actorName", "by", "user", "recordedBy"])),
        actorType: asText(firstOf(r, ["actorType", "actorKind"])),
      };
    });
  return timeOrder(rows);
}

/**
 * Map the deal's append-only audit events onto the same trail shape. Only the rating events are
 * kept, and the resulting grade of record is read from the detail map the writer actually stamps
 * (RiskService: RATING_PROPOSED → grade, RATING_OVERRIDDEN → final_grade, RATING_CONFIRMED →
 * final_grade).
 *
 * The from-grade is CHAINED off the preceding entry's grade of record — never read from the
 * event. `model_grade`/`override_notches` are stamped relative to the scorecard's model grade,
 * which an override never updates, so on a deal overridden twice they would report the wrong
 * movement (e.g. "A → B, 3 notches" for what was really AAA → B, 5 notches).
 */
function trailFromAudit(events: any[]): TrailEntry[] {
  const rows: TrailEntry[] = timeOrder((events ?? [])
    .filter((e) => e && typeof e === "object" && String(e.eventType ?? "").startsWith("RATING_"))
    .map((e) => {
      const d = (e.detail ?? {}) as Record<string, any>;
      return {
        at: asText(e.occurredAt),
        event: asText(e.eventType),
        toGrade: asText(firstOf(d, ["final_grade", "grade", "to_grade"])),
        reason: asText(firstOf(d, ["reason_code", "required_authority"])) ?? asText(e.summary),
        actor: asText(e.actor),
        actorType: asText(e.actorType),
      };
    }));
  let previous: string | undefined;
  for (const r of rows) {
    r.fromGrade = previous;
    Object.assign(r, resolveNotches({}, previous, r.toGrade));
    if (r.toGrade) previous = r.toGrade;
  }
  return rows;
}

/** Oldest-first when every row carries a parseable timestamp; otherwise trust the source order. */
function timeOrder(rows: TrailEntry[]): TrailEntry[] {
  const stamps = rows.map((r) => (r.at ? Date.parse(r.at) : NaN));
  if (rows.length > 1 && stamps.every((t) => Number.isFinite(t))) {
    return rows
      .map((r, i) => ({ r, t: stamps[i], i }))
      .sort((x, y) => (x.t - y.t) || (x.i - y.i))
      .map((x) => x.r);
  }
  return rows;
}

/** Renders the movement. An arrow is shown ONLY when the direction is established. */
function notchTag(r: TrailEntry) {
  if (r.notchesDown !== undefined) {
    if (r.notchesDown === 0) return <span className="muted">—</span>;
    if (r.notchesDown < 0) return <Badge kind="ok">{`↑ ${-r.notchesDown}`}</Badge>;
    return <Badge kind={r.notchesDown >= 3 ? "bad" : "warn"}>{`↓ ${r.notchesDown}`}</Badge>;
  }
  if (r.notchMagnitude !== undefined && r.notchMagnitude !== 0) {
    return (
      <span title="Direction not derivable from this record">
        <Badge>{`${r.notchMagnitude}`}</Badge>
      </span>
    );
  }
  return <span className="muted">—</span>;
}

function RatingTrailCard({ dealTitle, loading, result, onReload }: {
  dealTitle: string;
  loading: boolean;
  result: { ok: boolean; source?: TrailSource; data?: any; error?: string } | null;
  onReload: () => void;
}) {
  const rows: TrailEntry[] = result?.ok && Array.isArray(result.data) ? result.data : [];
  return (
    <Card
      title="Rating trail"
      sub={dealTitle}
      right={
        <div className="gov-chips">
          <DeterministicBadge label="APPEND-ONLY HISTORY" />
          {result?.source === "AUDIT_TRAIL" && <Badge>from the audit trail</Badge>}
          <InfoDot
            title="Rating trail"
            text="Time-ordered history of the authoritative rating for this deal — every proposal, override and confirmation, with the from→to grade, notch movement, reason and named actor. Sourced from the rating-trail endpoint where available, otherwise from the deal's append-only audit trail. A read-only view; nothing here changes a figure."
          />
        </div>
      }
    >
      {loading && <div className="loading">Loading rating trail…</div>}

      {!loading && result && !result.ok && (
        <EmptyState
          glyph="◷"
          title="Rating trail not available"
          sub={`Neither the rating-trail endpoint nor the audit trail answered (${result.error}). The authoritative rating above is unaffected — this panel is a read-only view.`}
          action={<Button kind="subtle" onClick={onReload}>Retry</Button>}
        />
      )}

      {!loading && result?.ok && rows.length === 0 && (
        <EmptyState
          glyph="◷"
          title="No rating history yet"
          sub="Rate the deal (and record any override / confirmation) — each step appears here in time order."
        />
      )}

      {!loading && result?.ok && rows.length > 0 && (
        <>
          <div className="table-scroll">
            <table>
              <thead>
                <tr>
                  <th>When</th>
                  <th>Event</th>
                  <th>Grade</th>
                  <th className="num">Notches</th>
                  <th>Reason</th>
                  <th>Actor</th>
                </tr>
              </thead>
              <tbody>
                {rows.map((r, i) => (
                  <tr key={`${r.at ?? "?"}-${r.event ?? "?"}-${i}`}>
                    <td className="mono">{r.at ? fmt.dateTime(r.at) : <span className="muted">—</span>}</td>
                    <td>{r.event ? <Badge kind="info">{r.event}</Badge> : <span className="muted">—</span>}</td>
                    <td>
                      {r.fromGrade || r.toGrade ? (
                        <span className="inline" style={{ gap: 6, alignItems: "center" }}>
                          {r.fromGrade ? <GradeBadge grade={r.fromGrade} /> : <span className="muted">—</span>}
                          <span className="muted">→</span>
                          {r.toGrade ? <GradeBadge grade={r.toGrade} /> : <span className="muted">—</span>}
                        </span>
                      ) : <span className="muted">—</span>}
                    </td>
                    <td className="num">{notchTag(r)}</td>
                    <td>{r.reason ?? <span className="muted">—</span>}</td>
                    <td>
                      <span className="mono">{r.actor ?? "—"}</span>
                      {r.actorType && <span className="muted" style={{ marginLeft: 6, fontSize: 11 }}>{r.actorType}</span>}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <div className="muted" style={{ fontSize: 12, marginTop: 10 }}>
            {rows.length} trail entr{rows.length === 1 ? "y" : "ies"}, oldest first
            {result.source === "AUDIT_TRAIL"
              ? " (from the deal's append-only audit trail; each row's from-grade is the grade of record"
                + " carried by the preceding entry)"
              : ""}.
            A downgrade shows as ↓ and an upgrade as ↑, computed on the AAA..D ladder from the
            from→to grades; a record that does not establish a direction shows an undirected
            magnitude. Read-only view — the authoritative grade of record is set only by the
            rating / override / confirm path.
          </div>
        </>
      )}
    </Card>
  );
}

/**
 * Manual rating override — a named human changes the authoritative grade. This is
 * deliberately 100% manual: nothing here is AI-derived, no notch is suggested, and
 * the qualitative composite is shown only as READ-ONLY CONTEXT the human may weigh.
 * The backend enforces the per-role notch limit, reason code, and segregation of
 * duties; the implied-notch hint below is plain arithmetic on the human's selection.
 */
function ManualOverrideCard({ refValue, rating, model, onChanged }: {
  refValue: string; rating: any; model: any; onChanged: () => void;
}) {
  const { actor, notify, roles: actorRoles } = useApp();
  const grades = useCodes("GRADE_SCALE");
  const roles = useCodes("OVERRIDE_ROLE");
  const gradeCodes = grades.map((g) => g.code);
  // Per-role notch ceilings, keyed by (upper-cased) role code — the SAME OVERRIDE_ROLE master
  // the backend now reads (its `score` is the notch limit). Editing the master moves both.
  const roleLimits: Record<string, number> = Object.fromEntries(
    roles.map((r) => [r.code.toUpperCase(), r.score ?? 1]),
  );
  // The acting identity's OWN override authority — the max notch ceiling across the roles the
  // ACTOR_ROLE master grants this actor. This MIRRORS the server's resolveNotchLimit: authority
  // comes from the authenticated actor's real roles, NEVER a picked/claimed role. When roles are
  // unknown (directory not yet loaded) we don't pre-block — the server stays the source of truth.
  const rolesLoaded = (actorRoles ?? []).length > 0;
  const knownActorRoles = (actorRoles ?? []).filter((r) => roleLimits[r.toUpperCase()] != null);
  // Actor's real notch authority. If roles are LOADED but none map to an OVERRIDE_ROLE, the actor
  // has no override authority (limit 0 -> block, matching the server's max-over-zero result). Only
  // when roles aren't loaded yet do we fail-open (99) and let the server stay the source of truth.
  const actorLimit = knownActorRoles.length
    ? Math.max(...knownActorRoles.map((r) => roleLimits[r.toUpperCase()]))
    : (rolesLoaded ? 0 : 99);
  const [proposedGrade, setProposedGrade] = useState("");
  const [reasonCode, setReasonCode] = useState("");
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);

  const modelGrade: string | undefined = rating?.modelGrade;
  const finalGrade: string | undefined = rating?.finalGrade;
  // + = upgrade (toward AAA), matching MasterScale.notches on the server.
  const notch = proposedGrade && modelGrade
    ? gradeCodes.indexOf(modelGrade) - gradeCodes.indexOf(proposedGrade)
    : 0;
  // Authority is the actor's own resolved limit (server is the source of truth). No "acting as"
  // picker and no separate can()-gate: exceedsLimit already reflects the actor's real notch ceiling
  // (including 0 for an actor with no mapped override role), which is the honest, non-decorative gate.
  const exceedsLimit = Math.abs(notch) > actorLimit;

  async function submit() {
    if (!proposedGrade) { notify("Pick the grade you are overriding to", true); return; }
    if (!reasonCode) { notify("Select a reason code", true); return; }
    setBusy(true);
    try {
      // `role` is intentionally NOT sent — the server resolves notch authority from the actor.
      const r: any = await risk.overrideRating(refValue, { proposedGrade, reasonCode, note }, actor);
      // Same receipt, same words, as the re-score button and the deal-workspace override dialog —
      // see withdrawalNotice. An override is where signed-off uplift actually gets overruled, so
      // this is the one screen that must not stay silent about it.
      const w = withdrawalNotice(r?.scoreBreakdown?.supersededModifiers);
      notify(w ? `Rating overridden to ${proposedGrade} — ${w}` : `Rating overridden to ${proposedGrade}`,
             Boolean(w));
      setProposedGrade(""); setReasonCode(""); setNote("");
      onChanged();
    } catch (e: any) { notify(e.message, true); } finally { setBusy(false); }
  }

  const bandKind = (b: string) => (b === "STRONG" ? "ok" : b === "WEAK" ? "bad" : "warn");
  const notchLabel = notch === 0
    ? "no change"
    : `${Math.abs(notch)}-notch ${notch > 0 ? "upgrade" : "downgrade"}`;

  return (
    <Card title="Manual rating override"
      sub="A named human changes the authoritative grade — notch-limited by the actor's own role authority, reason-coded, and segregation-of-duties checked. 100% manual: no AI recommendation pre-fills or drives this."
      right={<HumanBadge label="HUMAN · MANUAL" />}>

      {/* Authoritative figures of record (what an override would change). */}
      <div className="grid cols-3" style={{ marginBottom: 12 }}>
        <Stat label="Model grade" value={<GradeBadge grade={modelGrade} />} />
        <Stat label="Current final grade" value={<GradeBadge grade={finalGrade} />} />
        <Stat label="PD" value={fmt.pct(rating?.pd, 2)} />
      </div>

      {/* Read-only model composite — informs the human, never pre-fills the grade. */}
      <div className="prov" style={{ marginBottom: 14, display: "flex", alignItems: "center", gap: 12, flexWrap: "wrap" }}>
        <AiBadge label="ADVISORY CONTEXT" />
        {model && model.answeredCount > 0 ? (
          <>
            <span>Model composite</span>
            <b>{model.compositeScore.toFixed(1)}/100</b>
            <Badge kind={bandKind(model.compositeBand)}>{model.compositeBand}</Badge>
            {model.status !== "CONFIRMED" && <span className="muted">(not yet confirmed)</span>}
            <span className="muted">— read-only reference; it suggests no grade and does not drive this override.</span>
          </>
        ) : (
          <span className="muted">No model assessment yet — score the model above for advisory context. It is optional and never pre-fills the override.</span>
        )}
      </div>

      <div className="grid cols-3" style={{ alignItems: "end" }}>
        <Field label="Override to grade">
          <CodeSelect domain="GRADE_SCALE" value={proposedGrade} onChange={setProposedGrade}
            placeholder="— select grade —" />
        </Field>
        <Field label="Reason code">
          <CodeSelect domain="OVERRIDE_REASON" value={reasonCode} onChange={setReasonCode}
            placeholder="— select reason —" />
        </Field>
        <Field label="Your override authority">
          {/* Read-only — the server enforces this from the actor's ACTOR_ROLE roles, not a picker. */}
          <div className="prov" style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap", minHeight: 34 }}>
            <HumanBadge label={actor} />
            <span className="muted">
              {knownActorRoles.length ? knownActorRoles.map((r) => r.replace(/_/g, " ")).join(", ") : "no mapped override role"}
              {" · "}
              <b>{actorLimit >= 99 ? "unlimited notches" : `≤ ${actorLimit} notch`}</b>
            </span>
          </div>
        </Field>
      </div>

      <Field label="Justification note">
        <textarea rows={2} value={note} onChange={(e) => setNote(e.target.value)}
          placeholder="Why is the model grade being overridden? (audited)" />
      </Field>

      {proposedGrade && (
        <div className="prov" style={{ marginBottom: 10 }}>
          Implied move from model grade <b>{modelGrade}</b> → <b>{proposedGrade}</b>: <b>{notchLabel}</b>.
          {exceedsLimit && (
            <span style={{ color: "var(--bad, #c0392b)", marginLeft: 6 }}>
              Exceeds your authority of {actorLimit} notch(es) — will be rejected and must be escalated to a higher authority.
            </span>
          )}
        </div>
      )}

      <div className="btnrow">
        <span className="authz-gate"
          title={exceedsLimit ? `Beyond your override authority (≤ ${actorLimit} notch) — escalate to a higher authority` : undefined}>
          <Button kind="primary" busy={busy} onClick={submit} disabled={!proposedGrade || !reasonCode || exceedsLimit || busy}>
            Apply manual override
          </Button>
        </span>
        <span className="muted">Acting as {actor}</span>
        <Unchanged label="DETERMINISTIC PD/CAPITAL RE-DERIVED" />
      </div>
    </Card>
  );
}

/**
 * Scoring-model runtime — renders the MODEL_DEFINITION resolved for this deal
 * (sections of typed questions, visibility rules, master-driven options, iterative
 * groups), captures answers, computes a deterministic weighted composite, and
 * human-confirms. Advisory overlay: the composite never moves the authoritative grade.
 */
function bandKindOf(b: string) { return b === "STRONG" ? "ok" : b === "WEAK" ? "bad" : b === "N/A" ? "" : "warn"; }

/**
 * The words for a built-in fallback's reason code (module step 3a). The code is the server's
 * ("CODE" or "CODE: detail"); anything unknown is shown literally rather than guessed at.
 */
function fallbackText(reason?: string | null): string {
  if (!reason) return "";
  const i = reason.indexOf(":");
  const code = i < 0 ? reason : reason.slice(0, i);
  const detail = i < 0 ? "" : reason.slice(i + 1).trim();
  switch (code) {
    case "UNMAPPED": return "no Auto-scoring mapping for this question";
    case "MODULE_NO_ANSWER": return `Auto-scoring gave no answer${detail ? ` — ${detail}` : ""}`;
    case "MODULE_UNREACHABLE": return "Auto-scoring not reachable";
    case "MODULE_TIMEOUT": return "Auto-scoring did not answer in time (a later Auto-score replays its result)";
    case "MODULE_REFUSED": return "Auto-scoring refused the request";
    case "MODULE_KIND_REFUSED": return "Auto-scoring's parameter is not a qualitative one";
    case "OPTION_UNMAPPED": return "Auto-scoring's option has no mapped label";
    case "NO_DOCUMENTS": return "no mappable document with text on this deal";
    case "MAPPING_DISABLED": return "Auto-scoring switched off for this model";
    case "MAPPING_INVALID_TARGET": return `the mapping points at a question Auto-scoring may not answer${detail ? ` (${detail})` : ""}`;
    default: return reason;
  }
}

function ModelCard({ refValue, grade, model }: {
  refValue: string; grade?: string; model: { data: any; reload: () => void };
}) {
  const { actor, notify } = useApp();
  const [busy, setBusy] = useState(false);
  // Hooks before the early return below, so their order never changes between renders.
  const asStatus = useAsync(() => autoscoringAnswers.status().catch(() => null), []);
  const [openEvidence, setOpenEvidence] = useState<string | null>(null);
  const v = model.data;

  async function run(fn: () => Promise<any>, ok: string) {
    setBusy(true);
    try { await fn(); notify(ok); model.reload(); }
    catch (e: any) { notify(e.message, true); } finally { setBusy(false); }
  }
  const submit = (answers: any[]) =>
    run(() => models.answer(refValue, answers, actor), "Answer captured");

  if (!v) {
    // Nothing has been drafted yet, by anything: no AI chip.
    return (
      <Card title="Scoring model — qualitative path" right={<Badge>ADVISORY · CONFIGURABLE</Badge>}>
        <EmptyState glyph="◷" title="No scoring model resolved yet"
          sub="This is the QUALITATIVE path — where qualitative parameters live in the MODEL_DEFINITION model of record (human-input, or a machine recommendation a named human adopts). Rate the deal first; the engine resolves the model for this jurisdiction/segment, then score it here." />
        <Button kind="subtle" busy={busy} onClick={() => run(() => models.resolve(refValue, actor), "Model resolved")}>
          Resolve model
        </Button>
      </Card>
    );
  }

  // Every question whose slot holds an unadopted machine RECOMMENDATION — the set a named human has to
  // act on before the model can be confirmed. Deliberately NOT `heldQuestions`, which is only what
  // withholds the COMPOSITE: a recommendation on a hidden question holds no figure but still blocks
  // confirmation, so a screen driven by the narrower list would leave the flow with no way forward.
  const heldKeys: string[] = v.outstandingRecommendations || v.heldQuestions || [];

  // The latest Auto-scoring run on this instance (null when no Auto-scoring map was ever in play).
  const as = v.autoscoring || null;
  const asAnswered: number = as ? (as.answeredCount ?? (as.answered || []).length) : 0;
  const asFallbacks: number = as ? Object.keys(as.fallbacks || {}).length : 0;
  // The card's lane follows what actually produced the recommendations on file: true only when the
  // latest Auto-scoring run WROTE at least one recommendation a model produced (the module run's own
  // record). A run that answered nothing, a scripted client, or no run at all means every
  // recommendation here came from the built-in heuristic (a Java function) or the module's
  // no-model client — never an AI claim over output no model produced.
  const suggestModelDrafted: boolean = as ? (as.recommendationsFromModel ?? 0) > 0 : false;
  const asEngineLabel = asAnswered === 0 ? "BUILT-IN HEURISTIC RECOMMENDS"
    : asFallbacks > 0 ? "AUTO-SCORING + BUILT-IN FALLBACK · NO MODEL CALLED"
    : "AUTO-SCORING ANSWERS · NO MODEL CALLED";
  const asNote = as
    ? `Auto-scoring run #${as.runId} ${as.status}${as.status === "CONSULTED" ? "" : ` (${fallbackText(as.fallbackReason)})`} · ${asAnswered} answered · ${asFallbacks} built-in`
    : "no Auto-scoring map for this model · built-in heuristic recommends";

  // Section-level weights → the unified XAI factor model. The composite is a
  // deterministic weighted roll-up of these sections; shown here as explainability.
  const modelFactors: XaiFactor[] = (v.sections || []).map((s: any) => ({
    label: s.label,
    subScore: s.sectionScore != null ? fmt.num(s.sectionScore, 1) : undefined,
    weight: `${(s.weight * 100).toFixed(0)}%`,
    // A HELD section scored only the questions that are not awaiting a human, so its mean is a
    // partial figure — shown, but never as a weighted contribution to a composite that does not exist.
    contribution: s.sectionHeld || s.sectionScore == null
      ? undefined : fmt.num(s.sectionScore * s.weight, 1),
    tag: s.sectionHeld ? { label: "HELD", kind: "warn" }
      : s.sectionBand ? { label: s.sectionBand, kind: bandKindOf(s.sectionBand) } : undefined,
  }));

  return (
    <Card title={`Scoring model (qualitative path) · ${v.displayName}`}
      sub={`Model ${v.modelKey} v${v.modelVersion} · the QUALITATIVE model of record — qualitative parameters are human-input or a machine recommendation (Auto-scoring where mapped, the built-in heuristic elsewhere) that a named human adopts, alongside module-sourced quantitative inputs. Advisory & human-confirmed; the authoritative grade is never changed.`}
      right={<span className="btnrow" style={{ gap: 6 }}>
        {asStatus.data && (asStatus.data.available
          ? <Badge kind="ok">AUTO-SCORING ONLINE</Badge>
          : <Badge kind="warn">AUTO-SCORING OFFLINE · BUILT-IN FALLBACK</Badge>)}
        {asStatus.data?.available && asStatus.data.clientCallsAModel === false &&
          <Badge kind="info">MODULE CLIENT: SCRIPTED · NO MODEL</Badge>}
        <ProvenanceBadge modelDrafted={suggestModelDrafted} aiLabel="AI · ADVISORY" engineLabel="DETERMINISTIC · ADVISORY" />
      </span>}>
      <div className="inline" style={{ marginBottom: 10 }}>
        <GovFlow modelDrafted={suggestModelDrafted} lane="deterministic" ai="AUTO-SCORING ANSWERS"
          aiLabel="AUTO-SCORING ANSWERS · MODEL-ASSESSED" engineLabel={asEngineLabel}
          human="ANALYST ADOPTS → CHECKER CONFIRMS" note={asNote} />
      </div>
      {asStatus.data && !asStatus.data.available && (
        <div className="gate" style={{ marginBottom: 10 }}>
          {asStatus.data.message} Recommendations on this card come from the built-in heuristic and are marked
          BUILT-IN FALLBACK.
        </div>
      )}
      {as && (
        <div className="muted" style={{ fontSize: 12, marginBottom: 10 }}>
          Auto-scoring run #{as.runId}
          {as.moduleCaseId ? ` · module case ${as.moduleCaseId}` : ""}
          {as.moduleAssessmentRunId ? ` · run ${as.moduleAssessmentRunId}` : ""}
          {as.assessmentClient ? ` · client ${as.assessmentClient}` : ""}
          {as.replayed ? " · replayed" : ""} · {asAnswered} answered · {asFallbacks} built-in ·
          documents sent {as.documentsSent ?? 0} / withheld {as.documentsWithheld ?? 0}
          {as.textTruncated ? " · a document's text was cut at origination's 40,000-character limit" : ""}
          {as.status !== "CONSULTED" && as.fallbackReason ? ` · not used: ${fallbackText(as.fallbackReason)}` : ""}
        </div>
      )}
      <div className="btnrow" style={{ marginBottom: 10, flexWrap: "wrap", gap: 8 }}>
        <Button kind="primary" busy={busy} disabled={busy}
          onClick={() => run(() => models.suggest(refValue, actor), "Auto-scored — module params pulled; standalone params recommended (Auto-scoring where mapped, built-in fallback elsewhere); adopt or discard each")}>
          Auto-score
        </Button>
        <Stat label="Composite"
          value={v.compositeHeld ? "HELD" : `${(v.compositeScore ?? 0).toFixed(1)}/100`} />
        <Badge kind={bandKindOf(v.compositeBand)}>{v.compositeBand}</Badge>
        <Badge kind={v.status === "CONFIRMED" ? "ok" : "warn"}>{v.status}</Badge>
        <Badge kind="ok">grade {grade ?? v.authoritativeGrade ?? "—"} · UNCHANGED</Badge>
        {heldKeys.length > 0 && (
          <Button kind="subtle" busy={busy} disabled={busy}
            onClick={() => run(() => models.adopt(refValue, heldKeys, actor),
              `Adopted ${heldKeys.length} recommendation(s) — now human-owned and scored`)}>
            Adopt {heldKeys.length} recommendation(s)
          </Button>
        )}
        {heldKeys.length > 0 && (
          <Button kind="subtle" busy={busy} disabled={busy}
            onClick={() => {
              const reason = window.prompt("Discard the recommendation(s) — reason?");
              if (!reason) return;
              run(() => models.discard(refValue, heldKeys, reason, actor),
                `Discarded ${heldKeys.length} recommendation(s) — no answer written`);
            }}>
            Discard
          </Button>
        )}
        {/* Gated on the OUTSTANDING RECOMMENDATIONS as well as on `valid`, because those are two
            different refusals and only one of them shows up in `valid`. A recommendation on a
            question that is hidden, unscored or no longer defined leaves `valid` true while the
            server still answers 403 on the autonomy boundary -- so the button rendered live and
            was guaranteed to fail, for a reason the card right below it was already explaining. */}
        <Button kind="subtle" busy={busy}
          disabled={busy || !v.valid || heldKeys.length > 0}
          title={heldKeys.length > 0
            ? `A named human must adopt or discard ${heldKeys.length} recommendation(s) first`
            : !v.valid ? "Unmet constraints" : "Confirm this model"}
          onClick={() => run(() => models.confirm(refValue, actor), "Model confirmed")}>
          Confirm model
        </Button>
      </div>

      {/* A recommendation is not an answer: it is not scored, and the composite is WITHHELD
          (not quietly computed from the rest) until a named human adopts or discards each one. */}
      {heldKeys.length > 0 && (
        <div className="alert info" style={{ marginBottom: 10 }}>
          {v.compositeHeld
            ? `Composite withheld — ${heldKeys.length} machine recommendation(s) await a named human: `
            : `${heldKeys.length} machine recommendation(s) await a named human before this model can be confirmed: `}
          {heldKeys.join(" · ")}. Adopting one makes it a HUMAN answer and scores it; a different
          human must then confirm the model.
        </div>
      )}

      {!v.valid && (v.errors || []).length > 0 && (
        <div className="alert err" style={{ marginBottom: 10 }}>
          Unmet constraints: {v.errors.join(" · ")}
        </div>
      )}

      {modelFactors.length > 0 && (
        <ExplainCard
          title="Why this composite score"
          subtitle="Deterministic weighted roll-up of the model's sections — advisory context for the credit decision, never a driver of the authoritative grade."
          compact
          explanation={{
            factors: modelFactors,
            factorHeaders: { factor: "Section", subScore: "Score / 100", weight: "Weight", contribution: "Weighted" },
            method: `Model ${v.modelKey} v${v.modelVersion} · composite ${(v.compositeScore ?? 0).toFixed(1)}/100 (${v.compositeBand})`,
          }}
        />
      )}

      {(v.sections || []).map((s: any) => (
        <div key={s.key} style={{ marginBottom: 16 }}>
          <div className="flexbetween" style={{ marginBottom: 6 }}>
            <b>{s.label} <span className="muted">· {(s.weight * 100).toFixed(0)}% · {s.kind}</span></b>
            <span>
              <Badge kind={bandKindOf(s.sectionBand)}>{s.sectionBand}</Badge>
              {s.sectionScore != null && <span className="mono" style={{ marginLeft: 6 }}>{s.sectionScore.toFixed(1)}/100</span>}
            </span>
          </div>
          <table>
            <thead><tr><th>Question</th><th>Source</th><th>Recommendation</th><th>Answer</th><th className="num">Weight</th><th className="num">Score</th><th>Gate</th></tr></thead>
            <tbody>
              {(s.questions || []).filter((q: any) => q.visible).flatMap((q: any) => {
                const isModule = q.source && q.source !== "STANDALONE";
                const ev = q.autoscoring;
                const fromAutoscoring = q.recommendationOrigin === "AUTOSCORING"
                  || q.recommendationOrigin === "AUTOSCORING_OVERRIDDEN";
                const rows = [(
                <tr key={q.key}>
                  <td>{q.label}{q.required && <span style={{ color: "var(--bad,#c0392b)" }}> *</span>}
                    {q.visibleWhen && <div className="muted" style={{ fontSize: 11 }}>shown when {q.visibleWhen}</div>}
                    {q.rationale && <div className="muted" style={{ fontSize: 11 }} title={q.rationale}>ⓘ {q.rationale.length > 90 ? q.rationale.slice(0, 90) + "…" : q.rationale}</div>}</td>
                  <td title={isModule ? `Sourced from ${q.source}` : "Standalone — not fed by another module"}>
                    {isModule
                    ? <Badge kind="info">{q.source}</Badge>
                    : <Badge>standalone</Badge>}
                    {q.answerSource && <span className="muted" style={{ fontSize: 11, marginLeft: 4 }}>{q.answerSource}</span>}</td>
                  <td>
                    {fromAutoscoring && (
                      <span>
                        <Badge kind="info">AUTO-SCORING</Badge>{" "}
                        <ProvenanceBadge modelDrafted={q.recommendationModelCalled} aiLabel="MODEL-ASSESSED" engineLabel="NO MODEL CALLED" />
                        {ev && (
                          <Button kind="ghost" onClick={() => setOpenEvidence(openEvidence === q.key ? null : q.key)}>
                            {q.recommendationOrigin === "AUTOSCORING_OVERRIDDEN" ? "What the module proposed" : "Evidence"} ({(ev.citations || []).length})
                          </Button>
                        )}
                      </span>
                    )}
                    {q.recommendationOrigin === "BUILT_IN" && (
                      <span>
                        <DeterministicBadge label="BUILT-IN FALLBACK" />
                        {q.fallbackReason && <div className="muted" style={{ fontSize: 11 }}>{fallbackText(q.fallbackReason)}</div>}
                      </span>
                    )}
                    {q.held && q.recommendedValue != null && <div style={{ fontSize: 12 }}>recommends <b>{q.recommendedValue}</b></div>}
                    {q.adoptedBy && q.recommendationOrigin === "AUTOSCORING_OVERRIDDEN" &&
                      <div className="muted" style={{ fontSize: 11 }}>overridden by {q.adoptedBy}</div>}
                    {q.adoptedBy && q.recommendationOrigin !== "AUTOSCORING_OVERRIDDEN" &&
                      <div className="muted" style={{ fontSize: 11 }}>adopted by {q.adoptedBy}</div>}
                  </td>
                  <td><QuestionInput q={q} disabled={busy || isModule} onAnswer={submit} /></td>
                  <td className="num">{q.weight ? (q.weight * 100).toFixed(0) + "%" : "—"}</td>
                  {/* A held slot holds a RECOMMENDATION, so it has no score — say HELD, with what
                      adopting it would score, rather than a bare dash that reads like "unanswered". */}
                  <td className="num">{q.held
                    ? <span title="Machine recommendation — not scored until a named human adopts it">
                        HELD{q.recommendedScore == null ? "" : ` (${q.recommendedScore.toFixed(0)})`}
                      </span>
                    : q.score == null ? "—" : q.score.toFixed(0)}</td>
                  <td>
                    {q.held && (
                      <span className="btnrow" style={{ gap: 4 }}>
                        <HumanBadge label="NAMED HUMAN" />
                        <Button kind="subtle" busy={busy} disabled={busy}
                          onClick={() => run(() => models.adopt(refValue, [q.key], actor), `Adopted the recommendation on ${q.label}`)}>
                          Adopt
                        </Button>
                        <Button kind="subtle" busy={busy} disabled={busy}
                          onClick={() => {
                            const reason = window.prompt(`Discard the recommendation on ${q.label} — reason?`);
                            if (!reason) return;
                            run(() => models.discard(refValue, [q.key], reason, actor), `Discarded the recommendation on ${q.label}`);
                          }}>
                          Discard
                        </Button>
                      </span>
                    )}
                  </td>
                </tr>
              )];
                if (openEvidence === q.key && ev) {
                  rows.push(
                    <tr key={`${q.key}-evidence`}>
                      <td colSpan={7}>
                        <div style={{ padding: "6px 4px" }}>
                          <div style={{ marginBottom: 4 }}>
                            <b>{ev.parameter}</b>: module option <b>{ev.moduleOption}</b>
                            {ev.moduleOptionDescription ? ` — ${ev.moduleOptionDescription}` : ""} → '{ev.mappedValue}'
                            {ev.confidence != null ? ` · confidence ${ev.confidence}` : ""}
                            {ev.overridden && <span className="muted"> · a named human answered a different value; this is what the module proposed</span>}
                          </div>
                          {ev.rationale && <div className="muted" style={{ marginBottom: 6 }}>{ev.rationale}</div>}
                          {(ev.citations || []).map((c: any, i: number) => (
                            <div key={i} style={{ marginBottom: 8 }}>
                              <blockquote className="mono" style={{ margin: "2px 0", paddingLeft: 8, borderLeft: "2px solid var(--line,#ccc)" }}>{c.quote}</blockquote>
                              {c.claim && c.claim !== c.quote && <div style={{ fontSize: 12 }}>{c.claim}</div>}
                              <div className="muted" style={{ fontSize: 11 }}>
                                {c.fileName} · {c.docType} · {c.pageBasis === "chunk" ? "chunk" : "page"} {c.pageNo} · tier {c.sourceTier}
                                {" · "}{c.quoteVerified ? "✓ quote verified against the stored page" : "✗ quote not verified"}
                                {c.polarity ? ` · ${c.polarity}` : ""}
                              </div>
                            </div>
                          ))}
                          {(ev.reviewReasons || []).length > 0 && (
                            <ul className="muted" style={{ fontSize: 11, margin: "4px 0" }}>
                              {(ev.reviewReasons || []).map((r: string, i: number) => <li key={i}>{r}</li>)}
                            </ul>
                          )}
                          <div className="muted" style={{ fontSize: 11 }}>
                            module case {ev.moduleCaseId} · run {ev.moduleAssessmentRunId} · frozen snapshot {(ev.snapshotSha256 || "").slice(0, 12)}
                          </div>
                        </div>
                      </td>
                    </tr>);
                }
                return rows;
              })}
            </tbody>
          </table>
        </div>
      ))}
      <div className="prov">
        Composite is a deterministic weighted roll-up of the answers; it is advisory context for the
        credit decision and never pre-fills or moves the authoritative grade.
      </div>
    </Card>
  );
}


/** Renders the input for one question by type, submitting answers on change. */
function QuestionInput({ q, disabled, onAnswer }: { q: any; disabled: boolean; onAnswer: (a: any[]) => void }) {
  const [newItem, setNewItem] = useState<Record<string, string>>({});
  if (q.type === "DROPDOWN") {
    return (
      <Select disabled={disabled} value={q.answer ?? ""} autoSingle={false}
        onChange={(v) => onAnswer([{ questionKey: q.key, value: v }])}
        placeholder="— select —"
        options={(q.options || []).map((o: any) => ({ code: o.label, label: `${o.label} (${o.score})` }))} />
    );
  }
  if (q.type === "ITERATIVE") {
    const items: any[] = q.items || [];
    const fields: any[] = q.itemFields || [];
    const addItem = () => {
      const idx = items.reduce((m, it) => Math.max(m, (it._index ?? 0) + 1), 0);
      const answers = fields
        .filter((f) => (newItem[f.key] ?? "").trim() !== "")
        .map((f) => ({ questionKey: q.key, itemIndex: idx, itemFieldKey: f.key, value: newItem[f.key] }));
      if (answers.length) { onAnswer(answers); setNewItem({}); }
    };
    const removeItem = (it: any) =>
      onAnswer(fields.map((f) => ({ questionKey: q.key, itemIndex: it._index, itemFieldKey: f.key, value: "" })));
    return (
      <div>
        {items.length > 0 && (
          <table style={{ marginBottom: 6 }}>
            <tbody>
              {items.map((it) => (
                <tr key={it._index}>
                  {fields.map((f) => <td key={f.key} className="mono">{it[f.key] ?? "—"}</td>)}
                  <td><Button kind="ghost" onClick={() => removeItem(it)}>×</Button></td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
        <div style={{ display: "flex", gap: 4, flexWrap: "wrap" }}>
          {fields.map((f) => (
            <input key={f.key} placeholder={f.label} disabled={disabled} value={newItem[f.key] ?? ""}
              style={{ width: 110 }}
              onChange={(e) => setNewItem((m) => ({ ...m, [f.key]: e.target.value }))} />
          ))}
          <Button kind="subtle" disabled={disabled} onClick={addItem}>Add</Button>
        </div>
        <span className="muted" style={{ fontSize: 11 }}>{items.length} item(s){q.min ? ` · min ${q.min}` : ""}{q.max ? ` · max ${q.max}` : ""}</span>
      </div>
    );
  }
  // INPUT / NUMBER
  return (
    <input type={q.type === "NUMBER" ? "number" : "text"} disabled={disabled}
      defaultValue={q.answer ?? ""} style={{ width: 140 }}
      onBlur={(e) => { if ((e.target.value ?? "") !== (q.answer ?? "")) onAnswer([{ questionKey: q.key, value: e.target.value }]); }} />
  );
}
