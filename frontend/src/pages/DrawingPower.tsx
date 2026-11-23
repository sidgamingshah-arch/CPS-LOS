import { useMemo, useState, type ReactNode } from "react";
import { fmt, limits, origination, portfolio } from "../api";
import { useApp } from "../app-context";
import { isSanctionedDeal, SANCTIONED_LABEL } from "../screens";
import {
  AsyncState, Badge, Button, Card, DataTable, DeterministicBadge, Field, KeyValue, NavLink, Notice, PageHeader,
  RefusalNotice, RequireDeal, Select, Stat, StatGrid, StatusChip, Unchanged, useAction, useAsync,
} from "../ui";

/**
 * Working-capital drawing-power monitoring (RBI DP norms). Deterministic and advisory:
 * DP = stock×(1−stockMargin) + eligibleDebtors×(1−debtorMargin) − creditors, where aged book debts
 * (beyond the pack's ageing threshold) are ineligible. Capped at the sanctioned limit; a shortfall
 * is flagged when outstanding exceeds the eligible DP.
 *
 * The sanctioned limit and the outstanding are QUOTED from limit-service (read-only) when the
 * facility's limit line can be identified, and only those quoted values wear `Unchanged`. The
 * borrowing-base figures are typed by the human from the stock statement — nothing is prefilled.
 */
export default function DrawingPower() {
  return (
    <div className="grid">
      <PageHeader lanes={["det"]} context="deal" dealFilter={isSanctionedDeal} dealFilterLabel={SANCTIONED_LABEL} />
      <RequireDeal filter={isSanctionedDeal} filterLabel={SANCTIONED_LABEL}>
        {(ref, deal) => <DrawingPowerBody key={ref} reference={ref} deal={deal} />}
      </RequireDeal>
    </div>
  );
}

type Quote = { state: "quoted"; node: any } | { state: "none" | "ambiguous" | "currency"; reason: string };

/**
 * The limit line of one facility. limit-service's tree view carries no facilityRef (backend
 * follow-up: expose GET /api/limits/by-facility through api.ts), so the line is identified as the
 * single facility-level node whose product, sanctioned amount and currency equal the facility's.
 * Anything else is "not quoted" — never a guess.
 */
function quoteFor(view: any, facility: any): Quote {
  if (!view || !facility) return { state: "none", reason: "No limit tree for this counterparty yet." };
  const nodes: any[] = (view.nodes ?? []).filter((n: any) => n.level >= 1
    && String(n.productType ?? n.code ?? "") === String(facility.facilityType ?? "")
    && Number(n.sanctioned) === Number(facility.amount));
  if (nodes.length === 0) return { state: "none", reason: "No limit line in the tree matches this facility." };
  if (nodes.length > 1) return { state: "ambiguous", reason: `${nodes.length} limit lines match this facility — not quoted.` };
  if (nodes[0].currency !== facility.currency) {
    return { state: "currency", reason: `The limit line is in ${nodes[0].currency}, the facility in ${facility.currency} — not quoted.` };
  }
  return { state: "quoted", node: nodes[0] };
}

const num = (s: string) => (s.trim() === "" ? NaN : Number(s));

function DrawingPowerBody({ reference, deal }: { reference: string; deal: any }) {
  const ctx = useApp();
  const facs = useAsync(() => origination.facilities(reference), [reference]);
  const cif: string | undefined = deal?.counterpartyRef ?? undefined;
  const tree = useAsync(() => (cif ? limits.view(cif) : Promise.resolve(null)), [cif]);
  const history = useAsync(() => portfolio.drawingPowerHistory(reference), [reference]);
  const { run, busy, refusal, refusalKind } = useAction();

  const [facilityRef, setFacilityRef] = useState("");
  const [stock, setStock] = useState("");
  const [debtors, setDebtors] = useState("");
  const [agedDebtors, setAgedDebtors] = useState("");
  const [creditors, setCreditors] = useState("");
  const [typedSanctioned, setTypedSanctioned] = useState("");
  const [typedOutstanding, setTypedOutstanding] = useState("");
  const [result, setResult] = useState<any>(null);

  const facility = (facs.data ?? []).find((f: any) => f.reference === facilityRef) ?? null;
  const currency: string | undefined = facility?.currency ?? undefined;
  const quote = useMemo(() => (facility && !tree.loading && !tree.error ? quoteFor(tree.data, facility) : null), [facility, tree.data, tree.loading, tree.error]);
  const quoted = quote?.state === "quoted" ? quote.node : null;

  // A malformed entry must NOT coerce to 0: a NaN aged-debtor figure would silently reinstate the
  // full debtor balance — the very behaviour the aged exclusion exists to prevent.
  const errs = {
    stock: stock.trim() !== "" && !(num(stock) >= 0) ? "Enter a non-negative number (no commas)." : null,
    debtors: debtors.trim() !== "" && !(num(debtors) >= 0) ? "Enter a non-negative number (no commas)." : null,
    creditors: creditors.trim() !== "" && !(num(creditors) >= 0) ? "Enter a non-negative number (no commas)." : null,
    aged: agedDebtors.trim() === "" ? null
      : !(num(agedDebtors) >= 0) ? "Enter a non-negative number (no commas)."
      : num(debtors) >= 0 && num(agedDebtors) > num(debtors) ? "Aged debtors cannot exceed total debtors." : null,
    sanctioned: quoted || typedSanctioned.trim() === "" || num(typedSanctioned) > 0 ? null : "Enter a positive number.",
    outstanding: quoted || typedOutstanding.trim() === "" || num(typedOutstanding) >= 0 ? null : "Enter a non-negative number.",
  };
  const sanctioned = quoted ? Number(quoted.sanctioned) : num(typedSanctioned);
  const outstanding = quoted ? Number(quoted.outstanding) : num(typedOutstanding);
  const ready = !!facility && !!currency && num(stock) >= 0 && num(debtors) >= 0 && num(creditors) >= 0
    && sanctioned > 0 && outstanding >= 0 && Object.values(errs).every((e) => e === null);

  const compute = () => run(() => portfolio.drawingPower(reference, {
    facilityRef, stock: num(stock), debtors: num(debtors), creditors: num(creditors),
    sanctionedLimit: sanctioned, outstanding, currency,
    debtorsOver90Days: agedDebtors.trim() === "" ? 0 : num(agedDebtors),
  }, ctx.actor), {
    success: (r: any) => (r?.capped ? "Drawing-power shortfall flagged" : "Within drawing power"),
    reload: history.reload,
    onDone: (r: any) => setResult({ ...r, quotedFromLimits: !!quoted }),
  });

  const ccy = (v: any, c?: string) => fmt.money(Number(v), c ?? currency);

  return (
    <>
      <Card title="Borrowing base"
        sub="Choose the working-capital facility, then type the stock-statement figures. The assessment is advisory and never moves the limit ledger."
        right={<DeterministicBadge label="DETERMINISTIC · ADVISORY" />}>
        <AsyncState q={facs} what="facilities" isEmpty={(d) => (d ?? []).length === 0}
          empty={{ title: `No facilities on ${reference}`, sub: "Propose the facilities in Deal Structuring first.", action: <NavLink to="structuring" kind="button">Open Deal Structuring →</NavLink> }}>
          {(rows) => (
            <div className="form-grid">
              <Field label="Facility" required>
                <Select value={facilityRef} onChange={(v) => { setFacilityRef(v); setResult(null); setTypedSanctioned(""); setTypedOutstanding(""); }}
                  placeholder="— select facility —"
                  options={rows.map((f: any) => ({ code: String(f.reference), label: `${f.reference} · ${f.facilityType} · ${fmt.money(f.amount, f.currency)}` }))} />
              </Field>
            </div>
          )}
        </AsyncState>

        {facility && (
          <>
            <div className="mt-8">
              {tree.loading ? <span className="small muted">Reading the limit line from Limits…</span>
                : tree.error ? (
                  <Notice kind="warn" title="Limits unavailable — sanctioned and outstanding not quoted">
                    {tree.error} Type them from the sanction and the ledger, or <NavLink to="limits" showDisabled>open Limits →</NavLink>
                  </Notice>
                ) : quoted ? (
                  <div className="row gap-6">
                    <DeterministicBadge label="QUOTED FROM LIMITS" />
                    <Unchanged label="OF RECORD · UNCHANGED" />
                    <span className="small muted">line <span className="ref">{quoted.reference}</span> · {quoted.status}</span>
                  </div>
                ) : (
                  <Notice kind="warn" title="Sanctioned and outstanding not quoted from Limits">
                    {quote && "reason" in quote ? quote.reason : ""} Type them below, or{" "}
                    <NavLink to="limits" showDisabled>check the limit tree in Limits →</NavLink>
                  </Notice>
                )}
            </div>
            {quoted && (
              <div className="mt-8">
                <KeyValue items={[
                  ["Sanctioned limit", <span className="mono">{ccy(quoted.sanctioned, quoted.currency)}</span>],
                  ["Outstanding", <span className="mono">{ccy(quoted.outstanding, quoted.currency)}</span>],
                  ["Available", <span className="mono">{ccy(quoted.available, quoted.currency)}</span>],
                ]} />
              </div>
            )}
            <div className="form-grid mt-12">
              <Field label={`Stock (${currency})`} required error={errs.stock}>
                <input inputMode="decimal" value={stock} onChange={(e) => setStock(e.target.value)} />
              </Field>
              <Field label={`Debtors (${currency})`} required error={errs.debtors}>
                <input inputMode="decimal" value={debtors} onChange={(e) => setDebtors(e.target.value)} />
              </Field>
              <Field label="of which aged (>90 days)" error={errs.aged} hint="Aged book debts are ineligible. Blank = none.">
                <input inputMode="decimal" value={agedDebtors} onChange={(e) => setAgedDebtors(e.target.value)} />
              </Field>
              <Field label={`Creditors (${currency})`} required error={errs.creditors}>
                <input inputMode="decimal" value={creditors} onChange={(e) => setCreditors(e.target.value)} />
              </Field>
              {!quoted && (
                <>
                  <Field label={`Sanctioned limit (${currency})`} required error={errs.sanctioned} hint="Typed — not quoted from Limits.">
                    <input inputMode="decimal" value={typedSanctioned} onChange={(e) => setTypedSanctioned(e.target.value)} />
                  </Field>
                  <Field label={`Outstanding (${currency})`} required error={errs.outstanding} hint="Typed — not quoted from Limits.">
                    <input inputMode="decimal" value={typedOutstanding} onChange={(e) => setTypedOutstanding(e.target.value)} />
                  </Field>
                </>
              )}
            </div>
            <Button busy={busy} disabled={!ready} onClick={compute}>Assess drawing power</Button>
            {refusal && <div className="mt-8"><RefusalNotice message={refusal} kind={refusalKind ?? undefined} /></div>}
          </>
        )}
      </Card>

      {result && (
        <Card title="Assessment"
          right={
            <div className="row gap-6">
              <DeterministicBadge label="DETERMINISTIC · ADVISORY" />
              <StatusChip status={result.capped ? "SHORTFALL" : "WITHIN_DP"} />
            </div>
          }>
          {result.facilityClassification === "NON_FUND_BASED" && (
            <Notice kind="info">
              Drawing power is a fund-based working-capital measure. The assessed facility
              {result.facilityType ? ` (${result.facilityType})` : ""} is classified NON-FUND-BASED in the FACILITY_MASTER —
              treat the assessment as indicative only.
            </Notice>
          )}
          {result.capped && (
            <Notice kind="warn" title="Drawing-power shortfall">
              Outstanding exceeds the eligible drawing power by {ccy(result.shortfall, result.currency)}. Track it in{" "}
              <NavLink to="exceptions" showDisabled>Exceptions & Reminders</NavLink> and hold further draws in{" "}
              <NavLink to="disbursement" opts={{ focus: `facility:${result.facilityRef}` }} showDisabled>Disbursement & CPs</NavLink>.
            </Notice>
          )}
          <div className="mt-8">
            <StatGrid>
              <Stat label="Drawing power" value={ccy(result.drawingPower, result.currency)} />
              <Stat label="Shortfall" value={ccy(result.shortfall, result.currency)} tone={result.capped ? "bad" : undefined} />
              <Stat label="Stock margin" value={fmt.pct(result.stockMarginPct, 0)} />
              <Stat label="Debtor margin" value={fmt.pct(result.debtorMarginPct, 0)} />
              {result.debtorsOver90Days > 0 && (
                <Stat label={`Aged debtors excluded (>${result.debtorAgeingDays}d)`} value={ccy(result.debtorsOver90Days, result.currency)} tone="warn" />
              )}
            </StatGrid>
          </div>
          <div className="mt-8">
            <KeyValue items={[
              ["Sanctioned limit", (
                <span className="row gap-6"><span className="mono">{ccy(result.sanctionedLimit, result.currency)}</span>
                  {result.quotedFromLimits ? <Unchanged label="OF RECORD · UNCHANGED" /> : <span className="small muted">typed</span>}</span>
              )],
              ["Outstanding", (
                <span className="row gap-6"><span className="mono">{ccy(result.outstanding, result.currency)}</span>
                  {result.quotedFromLimits ? <Unchanged label="OF RECORD · UNCHANGED" /> : <span className="small muted">typed</span>}</span>
              )],
              ...(result.facilityClassification && result.facilityClassification !== "UNKNOWN"
                ? [["Basis", <Badge kind="info">{result.facilityType ? `${result.facilityType} · ` : ""}{result.facilityClassification === "FUND_BASED" ? "FUND-BASED" : "NON-FUND-BASED"}</Badge>] as [ReactNode, ReactNode]]
                : []),
              ...(result.debtorsOver90Days > 0 ? [["Eligible debtor base", <span className="mono">{ccy(result.eligibleDebtors, result.currency)}</span>] as [ReactNode, ReactNode]] : []),
              ...(result.provisioningPackCode ? [["Margins from", <span className="ref">{result.provisioningPackCode} v{result.provisioningPackVersion}</span>] as [ReactNode, ReactNode]] : []),
            ]} />
          </div>
          {result.components && (
            <div className="small muted mt-8">
              Eligible: stock {ccy(result.components.stockEligible, result.currency)} + debtors {ccy(result.components.debtorsEligible, result.currency)}
              {result.components.debtorsExcludedAged > 0 && (
                <> (after excluding {ccy(result.components.debtorsExcludedAged, result.currency)} aged &gt;{result.components.debtorAgeingDays}d
                  from {ccy(result.components.debtorsGross, result.currency)} gross)</>
              )}
              {" "}− creditors {ccy(result.components.creditors, result.currency)} = DP {ccy(result.components.eligibleDrawingPower, result.currency)}
            </div>
          )}
        </Card>
      )}

      <Card title="History" right={<DeterministicBadge label="DETERMINISTIC · ADVISORY" />}>
        <AsyncState q={history} what="drawing-power history" isEmpty={(d) => (d ?? []).length === 0}
          empty={{ title: "No assessments yet", sub: "Assess the borrowing base of a working-capital facility above." }}>
          {(rows) => (
            <DataTable<any> id="drawing-power-history" rows={rows} rowKey={(h) => String(h.id)} initialSort={{ key: "createdAt", dir: "desc" }}
              columns={[
                { key: "createdAt", header: "When", nowrap: true, render: (h) => fmt.dateTime(h.createdAt) },
                { key: "facilityRef", header: "Facility", nowrap: true, render: (h) => <span className="ref">{h.facilityRef}</span> },
                {
                  key: "facilityClassification", header: "Basis",
                  render: (h) => (h.facilityClassification && h.facilityClassification !== "UNKNOWN"
                    ? <Badge kind="info">{h.facilityClassification === "FUND_BASED" ? "FUND" : "NON-FUND"}</Badge>
                    : <span className="muted">—</span>),
                },
                { key: "drawingPower", header: "DP", align: "right", nowrap: true, render: (h) => ccy(h.drawingPower, h.currency) },
                { key: "debtorsOver90Days", header: "Aged excl.", align: "right", nowrap: true, render: (h) => (h.debtorsOver90Days > 0 ? ccy(h.debtorsOver90Days, h.currency) : "—") },
                { key: "outstanding", header: "Outstanding", align: "right", nowrap: true, render: (h) => ccy(h.outstanding, h.currency) },
                { key: "shortfall", header: "Shortfall", align: "right", nowrap: true, render: (h) => ccy(h.shortfall, h.currency) },
                { key: "capped", header: "Status", value: (h) => (h.capped ? "SHORTFALL" : "WITHIN_DP"), render: (h) => <StatusChip status={h.capped ? "SHORTFALL" : "WITHIN_DP"} /> },
              ]} />
          )}
        </AsyncState>
      </Card>
    </>
  );
}
