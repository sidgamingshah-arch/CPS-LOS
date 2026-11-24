# Demo case — Kestrel Auto Forgings Pvt Ltd (end to end, live AI)

One fictional borrower, taken from first contact to a booked, monitored loan in the live UI. Every
document is a **specimen** marked as such; the company, people, banks and firms are invented.

> **Click-by-click in the UI:** [`../DEMO-USER-MANUAL.md`](../DEMO-USER-MANUAL.md) walks this exact case through the
> screens, persona by persona, and works both on a live stack and in the offline HTML copy of the app
> (`offline/helix-demo-app.html`). `manual_walkthrough.mjs` proves it in both.

**The deal:** ₹150 Cr term loan · 84 months · capex for a new 4,000-tonne forging line · secured on
the Chakan plant (market value ₹225 Cr) · borrower revenue ₹684 Cr, EBITDA ₹134 Cr.

Start the platform and switch on live AI first: see [`../DEMO-MANUAL.md`](../DEMO-MANUAL.md).
Before a live demo, run `python3 docs/demo-case/run_case.py`. It drives this exact case through the
API with these exact files, so you know the documents extract and what the engines will show. It
takes under a minute.

## The kit

| File | Use it at step | What it gives the AI |
|---|---|---|
| `documents/02_Certificate_of_Incorporation_and_KYC.pdf` | 1 Onboarding | legal name, CIN, PAN, address, nature of business → pre-fills the new counterparty |
| `documents/01_Audited_Financial_Statements_FY2025.pdf` | 3 FinExtract (Financial Spreading) | Three pages in Schedule III layout: P&L, balance sheet, cash flow. FinExtract maps 14 figures onto the spread, each with its page and position |
| `documents/03_GST_Registration_and_Returns.pdf` | 3 | GSTIN, aggregate turnover |
| `documents/04_Bank_Statement_Summary.pdf` | 3 | lead bank, banking arrangement, account conduct, average balance |
| `documents/05_Commercial_Credit_Bureau_Report.pdf` | 3 | bureau score, defaulter / willful-defaulter / CRILC status |
| `documents/06_Facility_Term_Sheet_CPs_and_Covenants.pdf` | 3 | facility type, amount, tenor, rate, benchmark, spread; CPs and covenants as text |
| `documents/07_Valuation_Report_Chakan_Plant.pdf` | 6 Collateral | valuer, date, address, area, market value, distressed value |
| `documents/08_Insurance_Policy_Fire_and_Perils.pdf` | 6 | policy no, insurer, beneficiary, sum insured, premium, validity |
| `paste/covenants.txt` | 8 Covenants | the four financial covenants, one per line |
| `paste/compliance_certificate.txt` | 13 Monitoring | the Q1 FY2026 certificate, one covenant per line |
| `documents/09_Compliance_Certificate_Q1_FY2026.pdf` | 13 | the same certificate as a document, for show |

## Walk-through (≈25 min; personas in brackets)

**Sign in as the persona shown for each step:** Logout, then Sign in and pick it. Steps that need a
*different* person from the previous step demonstrate segregation of duties. The platform refuses a
self-approval.

1. **Onboard** *(rm.user)*: **Counterparties → + New**, then upload `02_…KYC.pdf` to pre-fill.
   - AI reads the legal name, CIN and address; you review and create.
   - Set jurisdiction **IN-RBI**, segment **MID_CORPORATE**, sector **MANUFACTURING**.
   - On the profile, set incorporation date 2011-03-14, ownership **PRIVATE** and risk category **MEDIUM**.
   - If a Kestrel counterparty with CIN `U29300MH2011PTC219877` is already ACTIVE, open it rather than
     creating a second one (`run_case.py` does exactly that).
1b. **Due diligence** *(compliance.officer)*, before any application.
   - Run **screening** and disposition any hit.
   - Record the **ownership** the incorporation document states: Kulkarni family trust 74%, private
     equity 26%. The document names no natural person behind the trust, so complete the UBO
     look-through yourself; the kit does not invent one.
   - Run **group identification** *(rm.user)*. It is advisory: it proposes a parent group or siblings
     and a human tags. The kit declares no parent group, so expect nothing to tag.
   - Verify **KYC**. The sign-off must be a different person from the creator.
2. **Application** *(rm.user)*: **Deals → new application**.
   - TERM_LOAN, ₹1,500,000,000, INR, 84 months.
   - Purpose "Capex for a new 4,000-tonne forging line at Chakan".
   - Collateral PROPERTY, ₹2,250,000,000, secured.
3. **Doc Intelligence** *(analyst.user)*: pick the deal, upload files 03, 04, 05 and 06, and **Extract** each.
   - Each document is classified, and each field comes with a confidence and the line it came from.
3b. **Financial Spreading → FinExtract** *(analyst.user)*: choose file 01 and **Send to FinExtract**.
   - The snapshot lists 14 figures in one period (31 March 2025, standalone). Click any "read from" link
     and the source page opens with that figure highlighted.
   - Operating expenses is shown as the sum of its two printed lines. Lines the spread has no place for
     (inventories, trade payables, …) are listed under "held back", each with its reason.
   - Pick the basis (**Standalone**) and click **Adopt as one batch of 14 figures**. A **draft,
     unconfirmed** spread appears below, and the printed EBITDA, PBT and profit are shown agreeing with
     the engine's own figures.
   - Try **Confirm spread** as analyst.user: it is refused, because the person who adopted the batch
     cannot release it.
   - If FinExtract is offline, the panel says so. Extract file 01 on Doc Intelligence instead, confirm
     it, and use **Populate from built-in extraction (fallback)**. The built-in reader takes fewer lines
     (it cannot tell current from non-current "Borrowings"), so complete the draft by hand.
4. **Financial Spreading** *(credit.officer)*: review the draft, then **Confirm spread**.
   - Expect DSCR ≈ 4.57x, net leverage ≈ 1.22x, current ratio ≈ 1.65x and interest cover 5.0x.
5. **Risk Lab**: **rate** *(analyst.user)*, then **confirm the rating** *(credit.officer)*.
   - Expect grade **AA**, PD **0.05%**, LGD 15%, EAD ₹150 Cr.
   - Then run **Governance (RAG)** and **Macro**: AI overlays beside the grade, marked **● PRESERVED**.
6. **Collateral Journey** *(analyst.user)*: upload `07_…Valuation` and `08_…Insurance`.
   - AI extracts the fields (valuation 6, insurance 7) with no mandatory field missing.
   - **Confirm** to record the collateral.
7. **Pricing Lab** *(rm.user)*: run capital and pricing.
   - Expect rate ≈ **8.61%** and RAROC **15.0%**, at the 15% hurdle.
   - Run the **optimiser** to a higher target RAROC (AI goal-seek). Optionally raise a concession and
     approve it at **L1** *(credit.officer)* and **L2** *(cro)*. The pricing of record stays **PRESERVED**.
8. **Covenants** *(credit.officer)*: covenant intelligence. Paste `paste/covenants.txt`, then **Extract**.
   - Four candidates: DSCR ≥ 1.30, net leverage ≤ 3.0, current ratio ≥ 1.25, interest cover ≥ 3.0.
   - **Confirm** each one; it becomes a real covenant.
9. **AI Commentary** (from Deal Workspace → *Open in*) *(analyst.user)*.
   - **Draft section** for executive summary and risk, then **Approve** *(credit.officer)*.
   - Then **Credit Proposal → Generate proposal**.
10. **Decision Cockpit**: **Route** *(credit.ops)* sends it to BOARD_COMMITTEE · committee · quorum 2 ·
    votes cro + demo.user (router credit.ops excluded).
    - ₹150 Cr is above the ₹100 Cr CREDIT_COMMITTEE ceiling, so it lands on the open-ended top tier
      (the rule reads "amount with no upper limit"). A committee-class authority is always a committee
      of at least two distinct members, and the person who routed the deal cannot vote.
    - **Vote → APPROVE** as *cro*, then as *demo.user*, with the conditions "First pari passu charge on
      the Chakan plant" and "DSCR ≥ 1.30x". After the first vote the decision is still pending; the
      second distinct member's vote decides it, and the decision reads **decided by COMMITTEE**.
    - demo.user is the demo super-user persona. Whether it keeps committee roles is an open owner
      decision, so treat it as a demo convenience, not a model of a real committee.
11. **Doc Generation** *(credit.officer)*: generate the sanction letter from the template and T&C
    library, then **Confirm** *(a different person)* to lock it to the deal.
12. **CAD · Documentation** and **Disbursement · CPs** *(cad.maker / credit.ops)*.
    - Work the CP register; the sanction conditions are already in it.
    - Clear the CPs, and the drawdown gate opens. **Limits** shows the limit tree built from the deal.
13. **Monitoring**: Covenants → certificate assessment. Paste `paste/compliance_certificate.txt`.
    - AI reads the four reported ratios.
    - Each is checked against the **engine's own recomputation** from the confirmed spread, and all agree.
14. **Close**: **Audit Trail** (filter to the deal; every act stamped AI / HUMAN / SYSTEM) and **LLM
    Usage** (the calls the demo just made).

## Expected engine outputs

These are from `run_case.py` on the seeded demo stack. They are computed by the platform, not by the
kit.

> **Not re-measured since the refute round** (`10f1bdf`, `6308e4b`, gate `20261121T062618`). The
> DoA row still holds by the rule: one INR 150 Cr facility in the INR DOA_MATRIX is above the
> ₹100 Cr CREDIT_COMMITTEE ceiling. Since `10f1bdf`, routing also adds the same counterparty's other
> live decisions. A second `run_case.py` on the same stack reuses the counterparty by CIN, so its
> routed exposure includes the first run's decision if that one is pending or approved. The tier is
> BOARD_COMMITTEE either way, but `routedExposure` is not ₹150 Cr. Regenerate this table from a run
> on a fresh data dir. With a live model, the extracted values come from the model. Once a human confirms the same
spread, the figures below are identical, because the figure path is deterministic.

| Figure | Value |
|---|---|
| Extraction path | FinExtract: 14 figures adopted as one batch (standalone) |
| Grade · PD · LGD · EAD | AA · 0.05% · 15% · ₹150 Cr |
| DSCR · net leverage · current · interest cover | 4.57x · 1.22x · 1.65x · 5.0x |
| RWA · capital (9%) | ₹3 Cr · ₹0.27 Cr (see note) |
| Rate · RAROC · hurdle | 8.61% · 15.0% · 15.0% |
| DoA routing | BOARD_COMMITTEE · committee · quorum 2 · votes cro + demo.user (router credit.ops excluded) |
| IFRS 9 stage · ECL on booking | Stage 1 · ₹1.24 lakh |

## Notes found while building the kit

- **Net leverage was overstated before.** Earlier runs of this kit showed 1.79x. The built-in reader put
  "Total borrowings" onto long-term debt as well as reading the split, which counted short-term debt
  twice. That is fixed: total debt is ₹218 Cr, net debt ₹164 Cr, and net leverage 1.22x. The better
  leverage is why the grade is now AA rather than A.
- **Capital treats the property as credit-risk mitigation.** The capital pack gives the plant a 40%
  haircut and weights the secured ₹135 Cr at 0%, so RWA is 2% of exposure (base risk weight 20% at AA).
  Under RBI's standardised approach, immovable property is generally not eligible financial
  collateral for a corporate exposure. Check the `rbi_sa_directions_2026` capital pack before showing
  RWA to a risk audience.
- **Covenant wording matters on the deterministic reader.** "The current ratio *shall not be less
  than* 1.25x" was read as `< 1.25`, the wrong direction. "*Maintain a current ratio of not less
  than* 1.25x" reads correctly, and the kit uses that wording. With a live model the model proposes
  the candidates. Either way a human confirms each covenant, which is the gate that catches this.
- **Re-running on the same stack.** The direct **Counterparties → + New** path
  (`POST /api/counterparties`, which `run_case.py` uses) runs no dedup check, so a second "Kestrel" is
  simply created. Dedup runs on the credit-initiation path (`/api/initiation` prospects). That is why
  `run_case.py` matches the ACTIVE counterparty carrying the kit's CIN and reuses it. For a clean run,
  reset the data (see the demo manual).
- **The expected outputs are regenerated, never hand-written.** `last-run.json` is git-ignored output
  of `run_case.py`, and it records the routing as well as the figures: committee mode, quorum, routed
  exposure, routing basis, rule applied, the router and the voters. Refresh the table above from a
  real run on the seeded stack.
