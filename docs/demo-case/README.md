# Demo case — Kestrel Auto Forgings Pvt Ltd (end to end, live AI)

One fictional borrower, taken from first contact to a booked, monitored loan in the live UI. Every
document is a **specimen** marked as such; the company, people, banks and firms are invented.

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
| `documents/01_Audited_Financial_Statements_FY2025.pdf` | 3 Doc Intelligence | 18 fields: P&L, balance sheet, cash flow, auditor → drafts the spread |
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
   - Run **screening** and verify **KYC** *(compliance.officer)*.
2. **Application** *(rm.user)*: **Deals → new application**.
   - TERM_LOAN, ₹1,500,000,000, INR, 84 months.
   - Purpose "Capex for a new 4,000-tonne forging line at Chakan".
   - Collateral PROPERTY, ₹2,250,000,000, secured.
3. **Doc Intelligence** *(analyst.user)*: pick the deal, upload files 01, 03, 04, 05 and 06, and **Extract** each.
   - Each document is classified, and each field comes with a confidence and the line it came from.
   - **Confirm** the financial-statement extraction. A **draft, unconfirmed** spread appears.
4. **Financial Spreading** *(credit.officer)*: review the draft, then **Confirm spread**.
   - Expect DSCR ≈ 4.57x, net leverage ≈ 1.79x, current ratio ≈ 1.65x and interest cover 5.0x.
5. **Risk Lab**: **rate** *(analyst.user)*, then **confirm the rating** *(credit.officer)*.
   - Expect grade **A**, PD **0.10%**, LGD 15%, EAD ₹150 Cr.
   - Then run **Governance (RAG)** and **Macro**: AI overlays beside the grade, marked **● PRESERVED**.
6. **Collateral Journey** *(analyst.user)*: upload `07_…Valuation` and `08_…Insurance`.
   - AI extracts the fields (valuation 6, insurance 7) with no mandatory field missing.
   - **Confirm** to record the collateral.
7. **Pricing Lab** *(rm.user)*: run capital and pricing.
   - Expect rate ≈ **8.67%** and RAROC **15.0%**, at the 15% hurdle.
   - Run the **optimiser** to a higher target RAROC (AI goal-seek). Optionally raise a concession and
     approve it at **L1** *(credit.officer)* and **L2** *(cro)*. The pricing of record stays **PRESERVED**.
8. **Covenants** *(credit.officer)*: covenant intelligence. Paste `paste/covenants.txt`, then **Extract**.
   - Four candidates: DSCR ≥ 1.30, net leverage ≤ 3.0, current ratio ≥ 1.25, interest cover ≥ 3.0.
   - **Confirm** each one; it becomes a real covenant.
9. **AI Commentary** (from Deal Workspace → *Open in*) *(analyst.user)*.
   - **Draft section** for executive summary and risk, then **Approve** *(credit.officer)*.
   - Then **Credit Proposal → Generate proposal**.
10. **Decision Cockpit**: **Route** *(credit.ops)* sends it to **BOARD_COMMITTEE** under the DoA matrix.
    **Decide → APPROVE** *(cro)* with the conditions "First pari passu charge on the Chakan plant" and
    "DSCR ≥ 1.30x".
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
kit. With a live model, the extracted values come from the model. Once a human confirms the same
spread, the figures below are identical, because the figure path is deterministic.

| Figure | Value |
|---|---|
| Grade · PD · LGD · EAD | A · 0.10% · 15% · ₹150 Cr |
| DSCR · net leverage · current · interest cover | 4.57x · 1.79x · 1.65x · 5.0x |
| RWA · capital (9%) | ₹7.5 Cr · ₹0.675 Cr (see note) |
| Rate · RAROC · hurdle | 8.67% · 15.0% · 15.0% |
| DoA routing | BOARD_COMMITTEE (decide as `cro`) |
| IFRS 9 stage · ECL on booking | Stage 1 · ₹2.48 lakh |

## Notes found while building the kit

- **Capital treats the property as credit-risk mitigation.** The capital pack gives the plant a 40%
  haircut and weights the secured ₹135 Cr at 0%, so RWA is 5% of exposure (base risk weight 50%).
  Under RBI's standardised approach, immovable property is generally not eligible financial
  collateral for a corporate exposure. Check the `rbi_sa_directions_2026` capital pack before showing
  RWA to a risk audience.
- **Covenant wording matters on the deterministic reader.** "The current ratio *shall not be less
  than* 1.25x" was read as `< 1.25`, the wrong direction. "*Maintain a current ratio of not less
  than* 1.25x" reads correctly, and the kit uses that wording. With a live model the model proposes
  the candidates. Either way a human confirms each covenant, which is the gate that catches this.
- **Re-running on the same stack.** A second "Kestrel" counterparty triggers the dedup check, which
  makes a good governance moment. For a clean run, reset the data (see the demo manual).
