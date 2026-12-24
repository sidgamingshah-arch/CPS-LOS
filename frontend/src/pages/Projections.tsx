/**
 * Financial projections — a multi-year proforma (P&L / cashflow / debt-service / projected DSCR)
 * built from the deal's base-year actuals × analyst driver assumptions × the resolved
 * PROJECTION_TEMPLATE, plus its depth tabs (scenarios, rolling TTM, group consolidation, Monte
 * Carlo) and its version chain.
 *
 * Governance: an analyst (human) sets the drivers; the proforma is deterministic arithmetic; a
 * named human confirms it. No model is called anywhere on this screen, so it declares no AI lane.
 * Nothing here moves the rating, capital or pricing of record — every tab shows the rating of
 * record marked UNCHANGED beside its output.
 */
import { useEffect, useState } from "react";
import { fmt, projections } from "../api";
import { useApp } from "../app-context";
import type { AsyncResult } from "../ui";
import {
  Button, Card, DeterministicBadge, EmptyState, ErrorState, Field, GateButton, GovFlow, HumanBadge, LoadingState, NavLink,
  Notice, PageHeader, RefusalNotice, RequireDeal, Select, Stat, StatGrid, StatusChip, Tabs, useAction,
  useAiCapability, useAsync, useFocus,
} from "../ui";
import { ConsolidatedTab, MonteCarloTab, RatingOfRecord, ScenariosTab, TtmTab, YearGrid, gridNum } from "./ProjectionDepth";
import { VersionsTab } from "./ProjectionVersions";
import { ProjectionValidationCard } from "./ProjectionValidationCard";

const TAB_DEFS = [
  { key: "base", label: "Base" },
  { key: "scenarios", label: "Scenarios" },
  { key: "ttm", label: "Rolling TTM" },
  { key: "consolidated", label: "Group consolidated" },
  { key: "montecarlo", label: "Monte Carlo" },
  { key: "versions", label: "Versions" },
];

export default function Projections() {
  const [tab, setTab] = useState("base");
  // Focus `tab:<key>` (contract §2.6) preselects a tab.
  useFocus("tab", (v) => { if (TAB_DEFS.some((t) => t.key === v)) setTab(v); });
  return (
    <div className="grid">
      <PageHeader context="deal" lanes={["human", "det"]}
        laneLabels={{ human: "ANALYST DRIVERS · HUMAN CONFIRMS", det: "PROFORMA · DETERMINISTIC" }} />
      <RequireDeal sub="Choose a deal in the Deal picker above. Its projection seeds from the deal's spread (base-year actuals).">
        {(ref, deal) => <ProjectionBody key={ref} dealRef={ref} deal={deal} tab={tab} setTab={setTab} />}
      </RequireDeal>
    </div>
  );
}

function ProjectionBody({ dealRef, deal, tab, setTab }: { dealRef: string; deal: any; tab: string; setTab: (t: string) => void }) {
  const mcOn = useAiCapability("monte-carlo-projection");
  const viewQ = useAsync<any>(() => projections.view(dealRef), [dealRef]);
  const view = viewQ.data;
  const tabs = TAB_DEFS.filter((t) => t.key !== "montecarlo" || mcOn);
  const active = tabs.some((t) => t.key === tab) ? tab : "base";
  return (
    <>
      <Tabs tabs={tabs} active={active} onChange={setTab} />
      {tab === "montecarlo" && !mcOn && (
        <Notice kind="warn">
          AI capability monte-carlo-projection is switched off — see <NavLink to="governance" opts={{ focus: "capability:monte-carlo-projection" }}>AI Governance</NavLink>. Showing the base projection.
        </Notice>
      )}
      <div role="tabpanel" id={`tabpanel-${active}`} aria-labelledby={`tab-${active}`} className="stack">
        {active === "base" && <BaseTab dealRef={dealRef} deal={deal} viewQ={viewQ} />}
        {/* Its own read (the prior deal's projection against this deal's spread), shown whatever this deal's projection says. */}
        {active === "base" && <ProjectionValidationCard dealRef={dealRef} />}
        {active === "scenarios" && <ScenariosTab dealRef={dealRef} grade={view?.authoritativeGrade} gradeUnchanged={view?.gradeUnchanged} />}
        {active === "ttm" && <TtmTab dealRef={dealRef} grade={view?.authoritativeGrade} gradeUnchanged={view?.gradeUnchanged} />}
        {active === "consolidated" && <ConsolidatedTab dealRef={dealRef} grade={view?.authoritativeGrade} gradeUnchanged={view?.gradeUnchanged} />}
        {active === "montecarlo" && <MonteCarloTab dealRef={dealRef} />}
        {active === "versions" && <VersionsTab dealRef={dealRef} view={view} onCaptured={viewQ.reload} />}
      </div>
    </>
  );
}

function BaseTab({ dealRef, deal, viewQ }: { dealRef: string; deal: any; viewQ: AsyncResult<any> }) {
  const { actor } = useApp();
  const view = viewQ.data;
  const { run, busy, refusal } = useAction();
  const [draft, setDraft] = useState<Record<string, string>>({});
  const [sens, setSens] = useState<any>(null);
  const [sensDriver, setSensDriver] = useState("");
  const [sensDelta, setSensDelta] = useState("");

  useEffect(() => {
    if (!view) return;
    setDraft(Object.fromEntries((view.drivers ?? []).map((d: any) => [d.key, String(d.value)])));
    setSensDriver((cur) => cur || view.drivers?.[0]?.key || "");
  }, [view]);

  if (viewQ.loading && !view) return <LoadingState label="Loading the projection" />;
  if (viewQ.error) return <ErrorState what="the projection" error={viewQ.error} status={viewQ.errorStatus} onRetry={viewQ.reload} />;
  if (!view) return null;

  const baseValues = Object.values(view.baseYear ?? {}) as number[];
  const noActuals = baseValues.length === 0 || baseValues.every((v) => !v);
  if (noActuals) {
    return (
      <Card title="Proforma">
        <EmptyState glyph="◴" title={`No base-year actuals for ${dealRef}`}
          sub="The proforma seeds from the deal's spread, and the spread states no base-year figures yet. Spread the financials first; the projection then computes from them."
          action={<NavLink to="spreading" kind="button">Open Financial Spreading →</NavLink>} />
      </Card>
    );
  }

  const confirmed = view.status === "CONFIRMED";
  const driverErr = Object.entries(draft).find(([, v]) => v.trim() === "" || !Number.isFinite(Number(v)));
  const lockedReason = confirmed ? "This projection is CONFIRMED — capture a new version (Versions tab) to reopen it" : null;
  const finalYear = view.years?.[view.years.length - 1];

  const recompute = () => run(
    () => projections.setDrivers(dealRef, Object.fromEntries(Object.entries(draft).map(([k, v]) => [k, Number(v)])), actor),
    { success: "Projection recomputed", reload: viewQ.reload, onDone: () => setSens(null) },
  );
  const confirmProjection = () => run(
    () => projections.confirm(dealRef, actor),
    {
      confirm: {
        title: "Confirm this projection?",
        body: <>You (<b>{actor}</b>) confirm the {view.horizonYears}-year proforma on the drivers shown. Once confirmed it cannot be
          edited; reopening it means a new version, superseded by a different named human with a written reason.</>,
        confirmLabel: "Confirm projection",
      },
      success: "Projection confirmed",
      reload: viewQ.reload,
    },
  );
  const deltaNum = Number(sensDelta);
  const sensErr = sensDelta.trim() === "" ? "Enter a delta" : (!Number.isFinite(deltaNum) ? "Enter a number" : null);
  const runSensitivity = () => run(
    () => projections.sensitivity(dealRef, sensDriver, deltaNum, actor),
    { onDone: setSens },
  );

  return (
    <>
      {!deal?.spreadConfirmed && (
        <Notice kind="warn">
          The spread behind these base-year actuals is not confirmed — they are working figures. <NavLink to="spreading">Review it in Financial Spreading</NavLink>
        </Notice>
      )}
      <Card title="Driver assumptions"
        sub={`${view.horizonYears}-year proforma; base year from the spread.`}
        right={<span className="gov-chips"><StatusChip status={view.status} /><HumanBadge label="NAMED HUMAN CONFIRMS" /></span>}>
        <GovFlow lane="human" ai="ANALYST SETS DRIVERS" human="NAMED HUMAN CONFIRMS" note="proforma arithmetic is deterministic" />
        <div className="row mt-8">
          <span className="small muted">Template</span>
          <NavLink to="masters" kind="chip" opts={{ focus: "type:PROJECTION_TEMPLATE" }}>{view.templateKey} v{view.templateVersion}</NavLink>
          {confirmed && view.confirmedBy && <span className="small">Confirmed by <b>{view.confirmedBy}</b></span>}
        </div>
        <div className="form-grid mt-8">
          {(view.drivers ?? []).map((d: any) => (
            <Field key={d.key} label={d.label} hint={`default ${d.defaultValue}`}>
              <input type="number" step="0.01" disabled={confirmed} value={draft[d.key] ?? ""}
                onChange={(e) => setDraft((m) => ({ ...m, [d.key]: e.target.value }))} />
            </Field>
          ))}
        </div>
        <div className="btnrow">
          <GateButton allowed={!confirmed} reason={lockedReason} busy={busy} disabled={!!driverErr} onClick={recompute}>Recompute</GateButton>
          {!confirmed && <GateButton kind="ghost" allowed busy={busy} onClick={confirmProjection}>Confirm projection</GateButton>}
        </div>
        {refusal && <div className="mt-8"><RefusalNotice message={refusal} /></div>}
      </Card>

      <Card title="Proforma" sub="Base year (actuals) then projected years. The projection API states no currency, so lines are unscaled."
        right={<DeterministicBadge label="DETERMINISTIC · ADVISORY" />}>
        <YearGrid lines={view.lineKeys ?? []} labels={view.lineLabels} base={view.baseYear} years={view.years ?? []} />
      </Card>

      <RatingOfRecord advisoryLabel="Projected DSCR (final year)" grade={view.authoritativeGrade} gradeUnchanged={view.gradeUnchanged}
        advisory={<span className="num">{finalYear ? `Y${finalYear.year} DSCR ${gridNum(finalYear.values?.DSCR)}` : "—"}</span>} />

      <Card title="Sensitivity" sub="Flex one driver and see the final-year DSCR move."
        right={<DeterministicBadge label="DETERMINISTIC · ADVISORY" />}>
        <div className="form-grid">
          <Field label="Driver">
            <Select value={sensDriver} onChange={setSensDriver} options={(view.drivers ?? []).map((d: any) => ({ code: d.key, label: d.label }))} />
          </Field>
          <Field label="Delta (absolute)" hint="e.g. -0.05 takes 5 points off the driver" error={sensDelta.trim() && sensErr ? sensErr : null}>
            <input type="number" step="0.01" value={sensDelta} onChange={(e) => setSensDelta(e.target.value)} placeholder="-0.05" />
          </Field>
        </div>
        <div className="btnrow">
          <Button kind="subtle" disabled={!!sensErr || !sensDriver} busy={busy} onClick={runSensitivity}>Run sensitivity</Button>
        </div>
        {sens && (
          <div className="mt-12">
            <div className="small muted mb-8">
              <span title={sens.driver}>{(view.drivers ?? []).find((d: any) => d.key === sens.driver)?.label ?? sens.driver}</span>{" "}
              {fmt.num(sens.baseValue, 3)} → {fmt.num(sens.flexedValue, 3)}
            </div>
            <StatGrid>
              <Stat label="Base final DSCR" value={gridNum(sens.baseFinalDscr)} />
              <Stat label="Flexed final DSCR" value={gridNum(sens.flexedFinalDscr)}
                tone={sens.flexedFinalDscr < sens.baseFinalDscr ? "warn" : "ok"} />
            </StatGrid>
          </div>
        )}
      </Card>
    </>
  );
}
