import { useState } from "react";
import { origination, portfolio } from "../api";
import { useApp } from "../app-context";
import { Badge, Button, Card, DeterministicBadge, EmptyState, Field, Select, Stat, Toast, Unchanged, useAsync } from "../ui";
import { fmt } from "../api";

/**
 * Working-capital drawing-power monitoring (RBI DP norms). Deterministic + advisory:
 * DP = stock×(1−stockMargin) + eligibleDebtors×(1−debtorMargin) − creditors, where aged book
 * debts (beyond the pack's ageing threshold, typically 90 days) are ineligible and drop out of
 * the debtor base first. Capped at the sanctioned limit; a shortfall is flagged when outstanding
 * exceeds the eligible DP. Drawing power is a FUND-BASED concept — the facility's fund/non-fund
 * classification comes from the FACILITY_MASTER and is shown alongside. It never moves the
 * authoritative utilisation — the ledger figure is UNCHANGED.
 */
export default function DrawingPower() {
  const { ref: ctxRef } = useApp();
  const apps = useAsync(() => origination.list(), []);
  const [ref, setRef] = useState(ctxRef ?? "");
  const [facilityRef, setFacilityRef] = useState("");
  const facs = useAsync(() => (ref ? origination.facilities(ref).catch(() => [] as any[]) : Promise.resolve([] as any[])), [ref]);
  const [stock, setStock] = useState("100000000");
  const [debtors, setDebtors] = useState("50000000");
  const [agedDebtors, setAgedDebtors] = useState("0");
  const [creditors, setCreditors] = useState("20000000");
  const [sanctioned, setSanctioned] = useState("200000000");
  const [outstanding, setOutstanding] = useState("120000000");
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<any>(null);
  const [toast, setToast] = useState<{ text: string; err?: boolean } | null>(null);

  const { data: history, reload } = useAsync(() => (ref ? portfolio.drawingPowerHistory(ref) : Promise.resolve([])), [ref]);

  // A malformed aged-debtor entry must NOT coerce to 0: `+"5,00,00,000"` is NaN, and passing
  // `NaN || 0` would silently reinstate the full-debtor balance — the very behaviour the aged
  // exclusion exists to prevent — with nothing on screen to distinguish it from a genuine zero.
  const agedNum = agedDebtors.trim() === "" ? 0 : Number(agedDebtors);
  const debtorsNum = Number(debtors);
  const agedError =
    !Number.isFinite(agedNum) ? "Enter a plain number (no commas or spaces)."
    : agedNum < 0 ? "Aged debtors cannot be negative."
    : Number.isFinite(debtorsNum) && agedNum > debtorsNum
      ? "Aged debtors cannot exceed total debtors."
      : null;

  async function compute() {
    setBusy(true);
    try {
      const r = await portfolio.drawingPower(ref.trim(), {
        facilityRef: facilityRef.trim(), stock: +stock, debtors: +debtors, creditors: +creditors,
        sanctionedLimit: +sanctioned, outstanding: +outstanding, currency: "INR",
        debtorsOver90Days: agedNum,
      }, "credit.ops");
      setResult(r);
      setToast({ text: r.capped ? "Drawing-power SHORTFALL flagged" : "Within drawing power" });
      reload();
    } catch (e: any) {
      setToast({ text: e.message, err: true });
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="stack">
      <Toast msg={toast} onClose={() => setToast(null)} />
      <Card title="Drawing-power monitoring"
        sub="Working-capital DP from the borrowing base (RBI norms). Deterministic + advisory — flags a shortfall; the authoritative utilisation ledger is never touched."
        right={<div className="gov-chips"><DeterministicBadge label="DETERMINISTIC · ADVISORY" /></div>}>
        <div className="btnrow" style={{ alignItems: "flex-end", gap: 12, flexWrap: "wrap" }}>
          <Field label="Deal">
            <Select value={ref} onChange={(v) => { setRef(v); setFacilityRef(""); }} placeholder="— select deal —"
              options={(apps.data ?? []).map((a: any) => ({ code: String(a.reference), label: `${a.reference} · ${a.counterpartyName} · ${a.status}` }))} />
          </Field>
          <Field label="Facility">
            <Select value={facilityRef} onChange={setFacilityRef} disabled={!ref} placeholder="— select facility —"
              options={(facs.data ?? []).map((f: any) => ({ code: String(f.reference), label: `${f.reference} · ${f.facilityType} · ${fmt.money(f.amount, f.currency)}` }))} />
          </Field>
          <Field label="Stock"><input value={stock} onChange={(e) => setStock(e.target.value)} /></Field>
          <Field label="Debtors"><input value={debtors} onChange={(e) => setDebtors(e.target.value)} /></Field>
          {/* Short hint by design: a long one becomes this field's flex base size inside the
              horizontal btnrow and blows the input out to several times its siblings' width. */}
          <Field label="of which aged (>90d)" error={agedError}
            hint="Aged book debts are ineligible for DP.">
            <input inputMode="decimal" value={agedDebtors} onChange={(e) => setAgedDebtors(e.target.value)} />
          </Field>
          <Field label="Creditors"><input value={creditors} onChange={(e) => setCreditors(e.target.value)} /></Field>
          <Field label="Sanctioned limit"><input value={sanctioned} onChange={(e) => setSanctioned(e.target.value)} /></Field>
          <Field label="Outstanding"><input value={outstanding} onChange={(e) => setOutstanding(e.target.value)} /></Field>
          <Button onClick={compute} busy={busy}
            disabled={!ref.trim() || !facilityRef.trim() || agedError !== null}>Compute</Button>
        </div>
      </Card>

      {result && (
        <Card title="Assessment"
          right={<div className="gov-chips">
            {result.facilityClassification && result.facilityClassification !== "UNKNOWN" && (
              <Badge kind={result.facilityClassification === "FUND_BASED" ? "info" : "warn"}>
                {result.facilityType ? `${result.facilityType} · ` : ""}
                {result.facilityClassification === "FUND_BASED" ? "FUND-BASED" : "NON-FUND-BASED"}
              </Badge>
            )}
            <Badge kind={result.capped ? "bad" : "ok"}>{result.capped ? "SHORTFALL" : "WITHIN DP"}</Badge>
          </div>}>
          {result.facilityClassification === "NON_FUND_BASED" && (
            <div className="alert info" style={{ marginBottom: 8 }}>
              Drawing power is a fund-based working-capital measure. The assessed facility
              {result.facilityType ? ` (${result.facilityType})` : ""} is classified NON-FUND-BASED
              in the FACILITY_MASTER — treat the assessment as indicative only.
            </div>
          )}
          <div className="statgrid">
            <Stat label="Drawing power" value={fmt.money(result.drawingPower)} />
            <Stat label="Sanctioned limit" value={<span>{fmt.money(result.sanctionedLimit)} <Unchanged label="LEDGER UNCHANGED" /></span>} />
            <Stat label="Outstanding" value={fmt.money(result.outstanding)} />
            <Stat label="Shortfall" value={fmt.money(result.shortfall)} tone={result.capped ? "var(--bad)" : undefined} />
            <Stat label="Stock margin" value={`${(result.stockMarginPct * 100).toFixed(0)}%`} />
            <Stat label="Debtor margin" value={`${(result.debtorMarginPct * 100).toFixed(0)}%`} />
            {result.debtorsOver90Days > 0 && (
              <Stat label={`Aged debtors excluded (>${result.debtorAgeingDays}d)`}
                value={fmt.money(result.debtorsOver90Days)} tone="var(--bad)" />
            )}
            {result.debtorsOver90Days > 0 && (
              <Stat label="Eligible debtor base" value={fmt.money(result.eligibleDebtors)} />
            )}
          </div>
          {result.components && (
            <div className="sub" style={{ marginTop: 8 }}>
              Eligible: stock {fmt.money(result.components.stockEligible)} + debtors {fmt.money(result.components.debtorsEligible)}
              {result.components.debtorsExcludedAged > 0 && (
                <> (after excluding {fmt.money(result.components.debtorsExcludedAged)} aged &gt;{result.components.debtorAgeingDays}d
                  from {fmt.money(result.components.debtorsGross)} gross)</>
              )}
              {" "}− creditors {fmt.money(result.components.creditors)} = DP {fmt.money(result.components.eligibleDrawingPower)}
            </div>
          )}
        </Card>
      )}

      {ref && (
        <Card title="History" sub={`${(history || []).length} assessment(s)`}>
          {(history || []).length === 0 ? <EmptyState glyph="◴" title="No assessments yet" /> : (
            <div className="table-scroll">
            <table>
              <thead><tr><th>When</th><th>Facility</th><th>Basis</th><th>DP</th><th>Aged excl.</th><th>Outstanding</th><th>Shortfall</th><th>Status</th></tr></thead>
              <tbody>
                {(history || []).map((h: any) => (
                  <tr key={h.id}>
                    <td className="mono" style={{ whiteSpace: "nowrap" }}>{fmt.dateTime(h.createdAt)}</td>
                    <td className="mono">{h.facilityRef}</td>
                    <td>{h.facilityClassification && h.facilityClassification !== "UNKNOWN"
                      ? <Badge kind={h.facilityClassification === "FUND_BASED" ? "info" : "warn"}>
                          {h.facilityClassification === "FUND_BASED" ? "fund" : "non-fund"}
                        </Badge>
                      : <span className="muted">—</span>}</td>
                    <td>{fmt.money(h.drawingPower)}</td>
                    <td>{h.debtorsOver90Days > 0 ? fmt.money(h.debtorsOver90Days) : <span className="muted">—</span>}</td>
                    <td>{fmt.money(h.outstanding)}</td>
                    <td>{fmt.money(h.shortfall)}</td>
                    <td><Badge kind={h.capped ? "bad" : "ok"}>{h.capped ? "shortfall" : "ok"}</Badge></td>
                  </tr>
                ))}
              </tbody>
            </table>
            </div>
          )}
        </Card>
      )}
    </div>
  );
}
