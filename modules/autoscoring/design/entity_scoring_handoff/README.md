# Handoff: AI Entity Scoring Platform

## Overview

An internal analyst tool that produces a credit risk grade for a corporate entity from its
annual report and other supplied filings. An analyst creates an assessment (entity + industry +
documents), an automated pipeline extracts financial and qualitative factors, applies a versioned
scorecard, and publishes a grade with page-level evidence for every factor. The tool is **fully
automated** — there is no analyst override or approval step on an individual score. Analysts read
results, chase low-confidence extractions, and manage scorecard versions.

Nine screens are covered:

| # | Screen | Screenshot |
|---|--------|-----------|
| 1 | Portfolio dashboard | `screenshots/01-portfolio-dashboard.png` |
| 2 | Entity profile & score history | `screenshots/02-entity-profile.png` |
| 3 | Score result with evidence | `screenshots/03-score-result-evidence.png` |
| 4 | Document upload & intake | `screenshots/04-upload-intake.png` |
| 5 | Scoring run / progress | `screenshots/05-scoring-run.png` |
| 6 | Peer benchmarking | `screenshots/06-peer-benchmarking.png` |
| 7 | Scorecard config (rule builder) | `screenshots/07-scorecard-config.png` |
| 8 | Audit trail | `screenshots/08-audit-trail.png` |
| 9 | Admin — model versions | `screenshots/09-model-versions.png` |

Screenshots were captured at a reduced zoom so each full screen fits in one image; read pixel
values from this document, not by measuring the images.

## About the Design Files

`reference/Entity Scoring.dc.html` (plus its runtime `reference/support.js`) is a **design
reference created in HTML** — a prototype showing intended look and behaviour. It is not
production code to copy. The task is to **recreate these designs in the target codebase's
existing environment** (React, Vue, Angular, server-rendered templates, whatever is in place),
using its established component library, routing, state management and data layer. If no
front-end environment exists yet, choose the framework appropriate to the wider stack and
implement there.

The prototype holds all data in a single component class as hard-coded arrays. In the real
implementation every list, factor, citation and audit row comes from the scoring service.

Two things in the prototype are deliberately fake and must not be reproduced as-is:

- The PDF page thumbnail in the evidence panel is nine coloured `<div>` bars standing in for a
  rendered page. Replace with a real PDF page render (pdf.js or a server-side page image) with the
  cited region highlighted.
- All entities, CINs, figures, hashes and quoted passages are invented sample data.

## Fidelity

**High-fidelity.** Colours, typography, spacing, borders and interaction states are final and
should be recreated precisely. Where the target codebase already has an equivalent primitive
(table, input, badge), use it and align its tokens to the values below rather than introducing a
parallel component set.

The visual system is intentionally flat and dense: no border radius anywhere, no shadows,
1px hairline borders, monospace for every number.

## Design Tokens

### Colour

| Token | Hex | Use |
|---|---|---|
| Teal 900 | `#0B6A6A` | Sidebar background, primary buttons, AA/AAA grade badges, headline figures, the `Marudhar` bar in peer compare |
| Teal 800 | `#0E8080` | Primary button hover |
| Teal 700 | `#127373` | A-grade badges, pillar 1 bar, "good" numerics, pillar bars |
| Teal 600 | `#2C8E8E` | Pillar 3 bar |
| Teal 400 | `#64B2B2` | Pillar 4 bar |
| Sidebar text | `#CDEAEA` | Inactive sidebar row label |
| Sidebar muted | `#9ED2D2` | Sidebar section headers, row counts, key numerals |
| Sidebar dim | `#A8D8D8` | Sidebar subtitle ("CREDIT ANALYTICS") |
| Accent orange | `#FF6B35` | Active sidebar edge + key, "Run scoring" CTA, Publish CTA, in-progress stage marker, active parse bar, citation quote rule, highlighted page lines |
| Accent orange hover | `#E85D2A` | Run scoring hover |
| Ink | `#14211F` | Body text, input text |
| Ink 700 | `#41524F` | Secondary body text, table cell text |
| Ink 500 | `#6B7A78` | Labels, captions, metadata, monospace meta |
| Ink 300 | `#8D9996` | Queued/disabled text |
| Ink 200 | `#A9B4B1` | Chevrons, delete glyphs |
| Page background | `#F7F6F3` | App canvas, table group header rows |
| Surface | `#FFFFFF` | All panels, inputs |
| Surface hover | `#FBFAF8` | Row hover, expanded audit detail background |
| Border | `#E2E0DA` | Panel borders, header rule, table head rule |
| Border light | `#EFEDE7` | List item rules, progress track |
| Border lighter | `#F4F2EE` | Table body row rules |
| Input border | `#C9CFCC` | Inputs, selects, secondary buttons, dashed dropzone |
| Fill track | `#DCDAD4` | Page thumbnail lines (inactive) |
| Selected tint | `#EDF7F7` | Selected factor row, active rule band, self row in peer table, token pills |
| Selected border | `#BEDCDC` | Token pill border |
| Status tint (live) | `#ECF7F7` | "live" version badge background |
| Amber | `#8A7B2E` | BBB grade badge, mid-range scores, "active" band note |
| Orange dark | `#C2662B` | BB grade badge, weak scores, negative deltas, model actor badge, challenger regression |
| Red | `#B3261E` | Flag labels, low-confidence numerals, below-threshold counts |
| Red tint | `#FCF3F1` | Low-confidence callout background |
| Red text | `#7A2119` | Low-confidence callout text |
| Red border | `#E8C3BE` | Flag chip border |
| Peer grey | `#C9CFCC` | Peer median bar |

Derived colour functions (implement as helpers, do not hard-code per row):

```
gradeColour(g):  /^AA|^AAA/ → #0B6A6A ; /^A/ → #127373 ; /^BBB/ → #8A7B2E ;
                 /^BB/ → #C2662B ; else → #B3261E
scoreColour(s):  s>=75 → #0B6A6A ; s>=60 → #127373 ; s>=45 → #8A7B2E ; else → #C2662B
confColour(c,t): c<t → #B3261E ; c<0.90 → #8A7B2E ; else → #127373
```

`t` is the low-confidence threshold, default `0.80`, configurable (see State).

### Typography

- Body: **IBM Plex Sans** 400/500/600/700
- Numerals, identifiers, hashes, timestamps, formulas, ratios: **IBM Plex Mono** 400/500/600
- Loaded from Google Fonts. `-webkit-font-smoothing: antialiased` on body.

| Role | Size | Weight | Other |
|---|---|---|---|
| Page title (header h1) | 21px | 600 | `letter-spacing:-.01em` |
| Big grade glyph (result) | 44px | 600 | mono, `line-height:1` |
| KPI value | 28px | 600 | mono, `letter-spacing:-.02em` |
| Admin metric value | 26px | 600 | mono |
| Run percentage | 24px | 600 | mono |
| Entity name (profile header) | 19px | 600 | — |
| Entity name (result card) | 17px | 600 | — |
| Run entity name | 16px | 600 | — |
| Evidence panel title | 15px | 600 | — |
| Factor name input (config) | 15px | 500 | — |
| Form input text | 14px | 400 | — |
| Section heading | 13px | 600 | `letter-spacing:.04em; text-transform:uppercase` |
| Body / table cell | 13px | 400 | 500 on first column |
| Sidebar row | 13px | 400 | 600-ish weight not used; active row is colour-only |
| Caption / label | 12px | 400 | colour `#6B7A78` |
| Column header | 11px | 500 | `letter-spacing:.08em; uppercase` |
| Eyebrow label | 11px | 400 | `letter-spacing:.10em; uppercase` |
| Sidebar section header | 10px | 400 | `letter-spacing:.14em; uppercase` |
| Chip / flag label | 10px | 400 | `letter-spacing:.06em; uppercase` |
| Doc-kind glyph | 8px | 400 | mono |

Line-height is default except: rationale and prose blocks `1.6–1.75`; audit detail `1.75`;
rationale uses `text-wrap: pretty`.

### Spacing, borders, radius

- Radius: **0 everywhere**. Shadows: **none**.
- Borders: `1px solid` hairlines. Dropzone `1.5px dashed #C9CFCC`. Selected-row left edge
  `2px solid`. Callout left edge `2px solid`.
- Panel padding: `18–22px` vertical, `20–24px` horizontal.
- Grid gap between panels: `20px`. KPI card grid gap `16px`.
- Content area padding: `24px 28px 64px`.
- Header padding: `16px 28px`.
- Table cell padding: `13px 12px`, first and last cells `13px 20px`; compact density `8px`.
- Bar heights: table score bar `4px` (width 56px); pillar bar `5px` (80px); peer composite `5px`
  (90px); confidence bar `5px` full width; peer-compare bars `9px`; weight allocation strip `10px`.

## Screens

Global chrome, present on every screen:

**Sidebar** — `236px` fixed (`flex:0 0 236px`), `#0B6A6A`, `position:sticky; top:0; height:100vh`,
column flex. Brand block: `20px 18px 18px` padding, bottom rule `1px solid rgba(255,255,255,.09)`,
a `26px` square with `1.5px solid #FF6B35` border containing an `8px` orange square, then
"Entity Score" (13px/600, white) over "CREDIT ANALYTICS" (10px, `.14em` tracking, uppercase,
`#A8D8D8`). Nav below in two groups — "WORKSPACE" (`01` Portfolio ·248, `02` New assessment,
`03` Peer benchmarking, `04` Scorecard config ·6) and "GOVERNANCE" (`05` Audit trail,
`06` Model versions). Each row: `9px 10px` padding, `13px` label, mono `11px` two-digit key on the
left, mono `11px` count right-aligned, `2px` transparent left border. Active row: white label,
`rgba(255,255,255,.09)` background, `#FF6B35` left border and key. Hover on inactive:
`rgba(255,255,255,.07)`. Footer pinned bottom with top rule: "Model v4.2.0" (white) over
"live · since 14 Jul 2026" (mono, `#9ED2D2`).

**Header** — white, `1px solid #E2E0DA` bottom, `position:sticky; top:0; z-index:5`, items aligned
to baseline. Breadcrumb line above the title: mono 11px, `#6B7A78`, with linked segments in
`#0B6A6A` and `cursor:pointer`. Right side actions are screen-specific:
dashboard → "New assessment" (teal solid); result → "Audit trail" (white/bordered) + "Export
evidence pack" (teal solid); scorecard → "Test on entity" (white/bordered) + "Publish v4.3.0"
(orange solid). Button metrics: `10px 16px` padding, 13px, weight 500, no radius; secondary
`1px solid #C9CFCC` with hover border `#0B6A6A`.

---

### 1. Portfolio dashboard

**Purpose** — the analyst's landing view: portfolio shape, what needs attention, and the run log.
Breadcrumb reads "248 entities · 6 scorecards".

**Layout** — vertical stack, `20px` gaps:
1. KPI row — `grid-template-columns: repeat(auto-fit, minmax(150px,1fr))`, `16px` gap, each card
   white with `1px solid #E2E0DA`, `16px 18px` padding. Eyebrow label, then value (28px mono 600)
   with a 12px caption on the same baseline.
   Cards: Entities scored **248** "this quarter"; Median grade **BBB+** "stable q/q";
   Low-confidence factors **31** "across 14 entities" (value in `#B3261E`);
   Runs this month **96** "avg 4m 12s".
2. Two-up row — `repeat(auto-fit, minmax(320px,1fr))`, `20px` gap.
   - **Grade distribution** — heading + `n=248` on the right. Seven bars in a `150px`-tall flex
     row, `10px` gap, each column `flex:1` bottom-aligned: count above (mono 11px `#6B7A78`), bar
     filled with `gradeColour`, grade label below (mono 11px 600). Heights are percentages of a
     90 maximum: AAA 8, AA 34, A 71, BBB 82, BB 38, B 12, C 3.
   - **Needs analyst attention** — heading, then sub "Low extraction confidence or grade
     migration". Rows: a `3px × 28px` colour bar (`#B3261E` if confidence < 0.75 else `#FF6B35`),
     entity name (13px/500, ellipsised), reason below (11px `#6B7A78`), right-aligned mono meta
     "grade · confidence%". Row padding `11px 0`, top rule `#EFEDE7`, hover `#FBFAF8`.
     Populated by filtering entities where `confidence < 0.85 || grade !== previousGrade`, first 4.
     Reason text: below-threshold count if confidence < 0.85, else "grade migration X → Y".
3. **Recent assessments** table — panel header row holds the heading plus four filter chips
   ("All", "Migrations", "Flagged", "This week"); chip is `5px 11px`, 12px, first one filled teal,
   others white with `#C9CFCC` border. Table `min-width:840px` inside `overflow-x:auto`.
   Columns: Entity (500 weight) · Industry (`#6B7A78`) · Grade (mono 600 12px white-on-`gradeColour`
   badge, `3px 8px`, followed by outlook in 11px `#6B7A78`) · Prev (mono `#6B7A78`) · Score
   (56px track + mono value) · Confidence (mono, `confColour`, plus a "FLAG" chip when below
   threshold) · Exposure (mono) · Run (mono 12px `#6B7A78`). Row rule `#EFEDE7`, hover `#FBFAF8`,
   whole row clickable → entity profile.

**Sample rows** (8): Marudhar Cements Ltd / Cement & Building Materials / A Stable / prev A− / 68 /
86% / ₹1,240 Cr / 12 Sep · Velan Specialty Chemicals / Specialty Chemicals / AA− Stable / AA− / 79 /
94% / ₹860 Cr / 11 Sep · Nandan Auto Components / Auto Components / BBB Negative / BBB+ / 54 / 71% /
₹430 Cr / 11 Sep · Sarvodaya Finserv Ltd / NBFC — Retail Lending / A+ Positive / A / 74 / 91% /
₹2,105 Cr / 10 Sep · Trident Logistics Park / Warehousing & Logistics / BBB− Stable / BBB− / 48 /
83% / ₹295 Cr / 09 Sep · Kaveri Agro Foods / Packaged Foods / BB+ Negative / BBB− / 38 / 68% /
₹176 Cr / 08 Sep · Shakti Renewables / Power — Renewables / A− Stable / BBB+ / 64 / 88% / ₹1,020 Cr /
08 Sep · Orbit Pharma Labs / Pharmaceuticals / AA Stable / AA / 84 / 96% / ₹1,480 Cr / 05 Sep.

---

### 2. Entity profile & score history

**Purpose** — one entity over time: current grade, exposure, the score trend, its document set and
every run.

**Layout** — stack, `20px` gaps:
1. Identity bar — white panel `20px 24px`, wrapping flex, `28px` gaps. Left: entity name (19px/600)
   over "industry · CIN" (12px `#6B7A78`). Right (pushed with `margin-left:auto`): "CURRENT"
   → `A Stable` (20px mono 600, outlook in 12px/400 `#6B7A78`); "EXPOSURE" → `₹1,240 Cr`;
   then a teal "Latest assessment" button → score result.
2. **Score history** — 10 bars, `160px` tall, `6px` gap. Grade label above (mono 10px), bar
   coloured by `gradeColour`, period below (mono 10px). Heights are percentages of an 85 maximum:
   Q1 24 52 BBB, Q2 24 54 BBB, Q3 24 51 BBB, Q4 24 57 BBB+, Q1 25 58 BBB+, Q2 25 61 A−,
   Q3 25 60 A−, Q4 25 63 A−, Q1 26 66 A−, Q2 26 68 A.
3. Two-up row (`minmax(320px,1fr)`):
   - **Document set** — name (13px) over mono 11px "filed date · sha256 …", page count right.
     Rows: Annual Report FY 2025-26 (filed 28 Jun 2026, 284 p) · Q4 FY26 investor presentation
     (12 May 2026, 42 p) · Management accounts H2 FY26 (received 04 Jul 2026, 9 sheets) ·
     Annual Report FY 2024-25 (30 Jun 2025, 271 p).
   - **Assessment runs** — mono run id (110px column), scorecard version, grade (mono 600),
     date; row clickable → score result. Rows: 2026-0918-MCL v4.2.0 A 12 Sep 26 ·
     2026-0312-MCL v4.1.3 A− 12 Mar 26 · 2025-0919-MCL v4.1.3 A− 19 Sep 25 ·
     2025-0314-MCL v4.0.2 BBB+ 14 Mar 25.

---

### 3. Score result with evidence

**Purpose** — the published grade and the proof behind every factor. This is the most important
screen; it is what "AI shows its work" means in this product.

**Layout**
1. Summary band — one white panel, wrapping flex. Left cell (`flex:1; min-width:300px`,
   right rule): the grade glyph (44px mono 600 teal) with "Stable outlook" under it, a `1px × 52px`
   divider, then entity name (17px/600), "industry · FY 2025-26", and mono 11px
   "composite 68/100 · prev A− · 12 Sep". Right cell (`22px 26px`, `30px` gap): "EXTRACTION
   CONFIDENCE" → `86%` (22px mono 600) beside "3 factors flagged" in `#B3261E`; "PAGES CITED" → `41`.
   The flagged count is computed, not stored: factors where `flag === true || confidence < threshold`.
2. Body — `grid-template-columns: minmax(0,1.25fr) minmax(300px,.75fr)`, `20px` gap,
   `align-items:start`.

**Factor breakdown (left)** — panel header "FACTOR BREAKDOWN" with the hint "click a factor for its
evidence" in 11px `#6B7A78`. For each pillar: a group header row on `#F7F6F3` with bottom rule —
pillar name (13px/600), mono "weight 40%", an `80px × 5px` track filled to the pillar score in the
pillar colour, then the score (13px mono 600, 26px right-aligned column). Then its factor rows:
`11px 20px`, bottom rule `#F4F2EE`, `2px` transparent left border, hover `#FBFAF8`. Each shows
factor name (13px) over mono 11px "value · document · page", then optionally a "LOW CONF" chip
(`#B3261E` on `1px solid #E8C3BE`), the confidence % (mono 11px, `confColour`, 34px column), a
`56px × 4px` score track (`scoreColour`), and the score (mono 12px, 24px column).
Selected row: background `#EDF7F7`, left border `#0B6A6A`.

**Evidence panel (right)** — `position:sticky; top:96px`. Header: "EVIDENCE" eyebrow over the
factor name (15px/600). Body `18px 20px`, `18px` gaps:
- Three figures in a row — Extracted (value, 20px mono 600), Band score (`scoreColour`), Weight.
- Confidence — label row with the percentage in `confColour`, a `5px` track filled to that
  percentage. When flagged, a callout below: `#FCF3F1` background, `2px solid #B3261E` left edge,
  `9px 11px`, 12px `#7A2119`, text "Below the 80% threshold. Analyst confirmation is recommended
  before the grade is relied on." (threshold interpolated).
- Rationale — eyebrow + 13px prose, `line-height:1.65`, `text-wrap:pretty`.
- Source — `74px` page thumbnail on the left (see caveat above; `1px solid #C9CFCC`, `7px 6px`
  padding, nine `2px` bars at widths 92/78/96/40/88/84/72/96/60%, bars 4 and 5 in `#FF6B35`, rest
  `#DCDAD4`), and on the right: document name (12px/500), mono 11px "p. 48 · Note 18 — Borrowings",
  the quoted passage in 12px with a `2px solid #FF6B35` left rule and `10px` left padding, then an
  "Open page in viewer" affordance (`7px 10px`, `1px solid #C9CFCC`, hover border `#0B6A6A`).
- Provenance footer — top rule, mono 11px `#6B7A78`: "rule: band 2.5–3.5x → 65" and
  "model: v4.2.0 · extractor v2.8".

**Factor model** — 13 factors across 4 pillars. Every factor carries: name, extracted value,
band score 0–100, weight %, confidence 0–1, optional hard `flag`, source document, page citation,
table/note reference, quoted passage, matched rule, and rationale prose. Pillars and weights:
Financial Risk 40% (score 64, `#0B6A6A`) — Debt/EBITDA 3.4x 65 12% 0.94 · Interest coverage 3.1x
62 10% 0.88 · EBITDA margin 17.4% 71 9% 0.96 · Cash flow from ops/debt 21% 55 9% 0.72 **flagged**.
Business & Industry Risk 25% (73, `#127373`) — Operating scale 8.2 MTPA 76 8% 0.93 · Regional
diversification "4 states · 61% south" 64 7% 0.81 · Industry cyclicality "Moderate-high" 70 10%
0.68 **flagged**. Management & Governance 20% (79, `#2C8E8E`) — Board independence "5 of 9
independent" 82 7% 0.97 · Auditor qualifications "None" 90 6% 0.99 · Related-party exposure
"2.1% of revenue" 68 7% 0.85. Liquidity & Flexibility 15% (61, `#64B2B2`) — Unencumbered cash
₹312 Cr 64 6% 0.92 · Undrawn bank lines ₹450 Cr 70 5% 0.76 **flagged** · Debt maturity profile
"₹640 Cr < 12m" 48 4% 0.89. Full rationale and quote strings are in the reference HTML.

---

### 4. Document upload & intake

**Purpose** — start an assessment: name the entity, pick its industry, attach documents, confirm
the scorecard, run.

**Layout** — `grid-template-columns: minmax(0,1.4fr) minmax(260px,.6fr)`, `20px` gap, `align-items:start`.

**Left column**
1. **1 · Entity** — `repeat(auto-fit, minmax(220px,1fr))` field grid, `16px` gap. Fields: Legal
   entity name (text, "Marudhar Cements Ltd") · Identifier (CIN / LEI) (mono,
   "L26940MH1994PLC078123") · Industry (select: Cement & Building Materials, Specialty Chemicals,
   Auto Components, NBFC — Retail Lending, Pharmaceuticals) · Financial year (select: FY 2025-26,
   FY 2024-25). Label above field: 12px `#6B7A78`, `6px` gap. Input: `1px solid #C9CFCC`,
   `10px 12px`, 14px.
   Below, an inference note: `#EDF7F7` background, `2px solid #0B6A6A` left edge, `10px 12px`,
   mono "auto" tag then "Industry pre-filled from NIC code 23941 in the uploaded filing. Scorecard
   selected accordingly."
2. **2 · Documents** — heading with mono "3 of 4 required" on the right. Dropzone:
   `1.5px dashed #C9CFCC`, `#FBFAF8`, `26px`, centred — "Drop annual report, filings or management
   accounts" (14px/500) over "PDF, XBRL, XLSX · up to 80 MB each · signed PDFs retain their hash",
   then a teal "Browse files" button. File rows below: a `30px × 38px` bordered glyph box with the
   kind (mono 8px, bottom-aligned), name (13px/500) over mono 11px "size · pages · sha256 …", and a
   right-aligned status (12px) with a `100px × 3px` progress track beneath. Rows: annual_report_fy26.pdf
   38.2 MB / 284 pages — "Parsed" `#127373` 100% · q4_investor_presentation.pdf 6.1 MB / 42 pages —
   "Parsed" 100% · management_accounts_h2.xlsx 1.4 MB / 9 sheets — "Parsing 64%" `#FF6B35` 64%.
   A final dashed-box row reads "Optional · Auditor's report, rating rationale, covenant certificate".

**Right column** (`position:sticky; top:96px`)
- **3 · Scorecard** — a bordered `1px solid #0B6A6A` block naming "Corporate — Manufacturing" with
  mono "v4.2.0 · live · 13 factors", then the four pillar names with weights, then a note:
  "Rules, thresholds and weights are locked to this version. The run records the version hash."
- **Run scoring** — full-width orange CTA, `14px 18px`, 14px/600, hover `#E85D2A`.
- Caption: "Fully automated · typical run 3–5 min / You will be notified when the evidence pack is
  ready" (11px `#6B7A78`, centred).

---

### 5. Scoring run / progress

**Purpose** — show the pipeline working, with enough specificity that a stall is diagnosable.

**Layout** — `max-width:760px`, centred. One panel `26px 28px`:
- Header row: a `34px` spinner (`2px solid #EFEDE7` ring, `border-top-color:#FF6B35`, `border-radius:50%`,
  `animation: spin 1s linear infinite`), entity name (16px/600) over mono "run 2026-0918-MCL ·
  scorecard v4.2.0 · 3 documents", and the percentage right-aligned (24px mono 600 teal). Bottom rule.
- Six stage rows, `13px 2px`, rule `#F4F2EE`: a 16px marker column, the label (13px), and a
  right-aligned mono 11px detail. Stage states — done: `✓` in `#127373`, label `#14211F`, detail
  shows its real value; active: `●` in `#FF6B35` with `animation: pulse 1.2s ease-in-out infinite`,
  detail "running"; queued: `·` in `#C9CFCC`, label `#8D9996`, detail "queued".
  Stages and their done-details: Ingesting documents ("3 files · 412 pages") · OCR and layout
  parsing ("2 scanned exhibits") · Extracting financial statements ("balance sheet, P&L, cash flow") ·
  Mapping to scorecard factors ("13 of 13 mapped") · Applying rules and weights ("v4.2.0") ·
  Composing evidence pack ("41 citations").
- Below the panel, two centred buttons: "Run in background" (secondary → dashboard) and
  "Skip to result" (teal → result). The second exists only to make the prototype navigable; in
  production it is not needed.

**Behaviour** — the prototype advances one stage every 900ms and routes to the result when all six
are done. Real implementation: subscribe to run events (SSE/WebSocket/poll) and drive the same
three-state marker from server-reported stage status. Percentage = `stagesComplete / totalStages`.
Leaving the screen must cancel the subscription, not the run.

---

### 6. Peer benchmarking

**Purpose** — place the entity against a comparable set, factor by factor.

**Layout** — stack, `20px` gaps:
1. Peer-set bar — "Peer set" label, then chips: Same industry, Similar scale (both filled teal),
   Same region, Rated FY26, Custom set (white with `#C9CFCC` border). `6px 11px`, 12px.
   Right-aligned caption "Cement & building materials · 6 entities · FY26".
2. Comparison table (`min-width:700px`) — Entity · Grade (badge) · Debt/EBITDA · Int. cover ·
   EBITDA margin · Composite (`90px × 5px` track + mono value). The subject row is tinted `#EDF7F7`
   with a 600-weight name. Rows: Orbit Pharma Labs AA 1.6x 8.2x 22.1% 84 · Velan Specialty
   Chemicals AA− 2.1x 6.4x 19.8% 79 · **Marudhar Cements Ltd A 3.4x 3.1x 17.4% 68** · Shakti
   Renewables A− 3.8x 2.9x 24.6% 64 · Nandan Auto Components BBB 4.2x 2.2x 11.9% 54 · Trident
   Logistics Park BBB− 4.9x 1.8x 15.2% 48.
3. **Factor position vs peer set** — heading with a legend (`10px` swatches: `#0B6A6A` Marudhar,
   `#C9CFCC` Peer median). Each row is
   `grid-template-columns: minmax(120px,200px) minmax(0,1fr) 74px`, `14px` gap: factor name (12px),
   two stacked `9px` bars (subject in teal above, peer median in grey below, `4px` apart), and the
   delta right-aligned in mono 11px — `#127373` when `>= 0` and `#C2662B` when negative,
   signed with `+`. Pairs (subject / peer): Debt/EBITDA 65/72 · Interest coverage 62/74 ·
   EBITDA margin 71/66 · Operating scale 76/70 · Governance 79/75 · Liquidity 61/70.
   The peer bar collapses to `0%` when the peer-median toggle is off.

---

### 7. Scorecard config — full rule builder

**Purpose** — author a scorecard version: pillar weights, factor definitions, scoring bands,
guardrails, and see the backtested impact before publishing.

**Layout** — `display:flex; flex-wrap:wrap; gap:20px; align-items:flex-start` with three panels
that reflow rather than a fixed 3-column grid:
- Factor tree — `flex:1 1 260px; min-width:260px; max-width:420px`
- Editor stack — `flex:3 1 380px; min-width:300px`
- Preview stack — `flex:1 1 260px; min-width:260px`, wrapping, `align-content:flex-start`

**Factor tree** — header names the scorecard with mono "v4.3.0 draft · from v4.2.0". Per pillar: a
`#F7F6F3` header row with the pillar name (12px/600), a `38px` right-aligned mono weight input, and
"%". Factor rows: `9px 16px`, 12px, name left and mono weight right, `2px` transparent left border;
selected row `#EDF7F7` with `#0B6A6A` edge. Footer action "+ Add factor" in teal.

**Editor stack**
1. Factor header panel — "FACTOR" eyebrow over a full-width name input (15px/500), plus "WEIGHT"
   (mono, 70px) and "DIRECTION" (select: Lower is better / Higher is better). Below a rule,
   "EXTRACTION SOURCE": two mono token pills (`#EDF7F7` on `1px solid #BEDCDC`, `6px 10px`) —
   `balance_sheet.total_borrowings` ÷ `p_and_l.ebitda` — with an "edit formula" link, then the note
   "Consolidated basis. Falls back to standalone when consolidated statements are absent, and drops
   confidence by 15 points."
2. **Scoring rules** — header with the hint "first matching band wins". Each band row is
   `grid-template-columns: 34px minmax(0,1fr) 120px 90px 26px`, `12px` gap, `11px 20px`:
   mono index (01…), then "if value" + an operator select + a right-aligned mono threshold input
   (62px); then "score" + a 48px mono input; then a mono note; then a `×` delete glyph.
   Bands: 01 ≤ 1.50 → 100 · 02 ≤ 2.50 → 85 · 03 ≤ 3.50 → 65 (note "active", row tinted `#EDF7F7`,
   note in teal) · 04 ≤ 4.50 → 45 · 05 > 4.50 → 20 (note "floor"). Footer actions "+ Add band" and
   "+ Add qualitative override".
3. **Guardrails** — three rows, each a `32px × 18px` toggle (track `#0B6A6A` on / `#C9CFCC` off,
   `14px` white knob at `left:16px` / `left:2px`, no radius), a 13px label, and a mono value:
   "Cap grade at BBB when auditor opinion is qualified" — on · "Notch down when near-term maturities
   exceed 30% of debt" — "−1 notch", on · "Suppress grade when confidence falls below threshold" —
   off.

**Preview stack**
- **Weight allocation** — a `10px` stacked strip with one segment per pillar (width = weight,
  pillar colour), then a legend of `9px` swatch + name + weight, and a "Total 100%" footer row.
- **Draft impact** — "Backtested on 248 rated entities against v4.2.0." then three rows:
  Grades unchanged 214 (86%) · Upgraded one notch 19 (`#127373`) · Downgraded one notch 15 (`#C2662B`).

The header's "Publish v4.3.0" is the orange CTA — publishing is the one destructive-ish action in
the tool and should confirm, then route through the approval chain on screen 9.

---

### 8. Audit trail

**Purpose** — the append-only record of everything the pipeline did, readable well enough that an
auditor can reconstruct a grade without the tool.

**Layout**
1. Filter bar — a mono run-id input (`min-width:220px`, "run 2026-0918-MCL"), an actor select
   (All actors / System / Model / Analyst), an event-type select (All event types / Ingestion /
   Extraction / Scoring / Configuration), and a right-aligned mono caption
   "append-only · retained 7 years".
2. Event list — each row is `grid-template-columns: 150px 92px minmax(0,1fr) 128px 16px`, `14px`
   gap, `12px 20px`, rule `#F4F2EE`, hover `#FBFAF8`, clickable to expand: mono 11px timestamp ·
   an actor chip (10px uppercase `.06em`, centred, `3px 6px`; model = `#C2662B` on `1px solid
   #E8CDBA`, system = `#41524F` on `1px solid #D6DAD7`) · the event sentence (13px) · a mono 11px
   truncated hash · a chevron (`▾` open / `▸` closed). Expanded row: `#F7F6F3` background on the
   summary row and a detail block with `padding:16px 20px 18px 184px` (aligned under the event
   column) on `#FBFAF8`, mono 12px, `white-space:pre-wrap`, `line-height:1.75`.
   One row is open by default (the extraction-complete event).

**Events** (timestamps 12 Sep, hashes truncated `sha256 …`): documents received (file names, sizes,
hashes, uploader, source) · entity resolved (match confidence, NIC-derived industry, scorecard
selected) · extraction complete (extractor and model versions, temperature, count above threshold,
which factors were flagged with their confidences, input token hash, replay availability) ·
factor flagged (expected vs found value, delta, tolerance, confidence reduction) · rules applied
(each pillar's `score × weight` product, the composite, rounding, band, guardrail status) ·
grade migration recorded (previous grade and run, driver attribution per factor) · evidence pack
sealed (citation count bound to document hashes, immutability, retention date, audience).
Exact strings are in the reference HTML and should be treated as the target format — the arithmetic
in the "rules applied" detail is the part auditors read first.

---

### 9. Admin — model versions

**Purpose** — model inventory and governance: performance of the live scorecard, the candidate
behind it, and who has signed off.

**Layout**
1. Metric cards — same grid as the dashboard KPI row. Gini (live) **0.71** "+0.02 vs v4.1.3"
   (`#127373`) · KS statistic **0.54** "within tolerance" · PSI vs build **0.08** "no material
   drift" · Override rate **0%** "fully automated".
2. **Scorecard versions** table (`min-width:760px`) — Version (mono 500) · Status (chip:
   candidate `#C2662B` on `#FDF3EC`/`#E8CDBA`; live `#0B6A6A` on `#ECF7F7`/`#BEDCDC`; retired
   `#6B7A78` on `#F4F2EE`/`#DCDAD4`) · Scope · Gini (mono) · Approved by · Effective (mono 12px).
   Rows: v4.3.0-rc candidate, Corporate — Manufacturing, 0.74, "pending 1 of 2", — ·
   v4.2.0 live, Corporate — Manufacturing, 0.71, "S. Rangan, Model Risk", 14 Jul 2026 ·
   v4.1.3 retired, Corporate — Manufacturing, 0.69, "S. Rangan, Model Risk", 09 Jan 2026 ·
   v2.6.0 live, NBFC — Retail Lending, 0.68, "A. Menon, Model Risk", 22 Apr 2026.
3. Two-up row:
   - **Champion vs challenger** — "v4.2.0 live against v4.3.0-rc on the same 248 entities", rows of
     `minmax(0,1fr) 70px 70px`: Gini 0.71 → 0.74 · Accuracy ratio 82.4% → 84.1% · Mean absolute
     notch error 0.41 → 0.36 · Flagged factor rate 12.5% → 14.8%. Challenger value coloured
     `#127373` when better, `#C2662B` when worse (note: lower is better for notch error, higher is
     worse for flagged rate — the direction is per-metric, not a plain numeric comparison).
   - **Approval chain — v4.3.0-rc** — "Two sign-offs required before publish". Rows: a 16px mono
     marker (`✓` `#127373` / `○` `#C2662B` / `·` `#A9B4B1`), role over who (11px `#6B7A78`), and a
     mono date. Model development sign-off — K. Bhatia, Credit Analytics, 08 Sep 26, done ·
     Independent validation — S. Rangan, Model Risk, pending · Business acceptance — Portfolio
     Monitoring, not started · Publish to production — automated on approval, —.

## Interactions & Behaviour

**Navigation** — a single-page app with nine views. Prototype routes: sidebar rows → dashboard,
upload, peers, scorecard, audit, admin; dashboard table row → entity profile; dashboard attention
row → score result; entity "Latest assessment" and any run row → score result; header breadcrumb
"Portfolio" → dashboard; result header "Audit trail" → audit; upload "Run scoring" → run → result.
Implement as real routes (`/portfolio`, `/entities/:id`, `/runs/:runId`, `/runs/:runId/audit`,
`/scorecards/:id`, `/admin/models`, `/peers?entity=:id`) so results are linkable — an evidence
citation that can't be pasted into an email loses most of its value.

**Factor selection** — clicking a factor row on the result screen or a factor in the config tree
sets the selected factor; the evidence panel or editor re-renders from it. Default selection is the
first factor (`Debt / EBITDA`). Selection state is local to the screen; reflect it in the URL if
deep links to a factor are wanted.

**Audit expansion** — accordion, one row open at a time in the prototype; clicking the open row
closes it. Multi-open is acceptable if preferred.

**Run animation** — `spin` (360° rotate, 1s linear infinite) on the ring; `pulse`
(opacity 1 → .35 → 1, 1.2s ease-in-out infinite) on the active stage marker. No other motion
anywhere: no fades, no slide transitions, no hover animations.

**Hover states** — sidebar inactive row `rgba(255,255,255,.07)`; table and list rows `#FBFAF8`;
primary teal button `#0E8080`; orange CTA `#E85D2A`; secondary button border → `#0B6A6A`.
Cursor is `pointer` on every clickable row, chip and breadcrumb link.

**Not designed yet** (ask before inventing): empty states, error and retry states for a failed
run, upload validation messaging, pagination or sort on the portfolio table, the PDF viewer that
"Open page in viewer" leads to, the peer-set editor behind "Custom set", and the confirm dialog for
Publish. All are needed for a real build.

**Responsive** — desktop-first; the prototype is designed for ~1280–1920px. Panels use
`auto-fit`/`minmax` grids and the config screen uses a wrapping flex, so the layout degrades
gracefully to roughly 900px. The sidebar is fixed-width and does not collapse, and wide tables
scroll horizontally inside `overflow-x:auto` with a `min-width`. Below ~900px this needs a real
mobile design — none exists.

## State Management

Prototype-local state, all in one component:

| State | Type | Default | Drives |
|---|---|---|---|
| `screen` | enum: dashboard, upload, run, result, entity, peers, scorecard, audit, admin | `dashboard` | which view renders; replace with routing |
| `factor` | factor id | `f_lev` | evidence panel and config editor contents |
| `runStage` | int 0–6 | `0` | stage markers and run percentage |
| `auditOpen` | audit row id or null | `a3` | expanded audit detail |

Configurable inputs (prototype exposes these as tweaks; in production they are user or admin
settings, not component props):

| Prop | Type | Default | Effect |
|---|---|---|---|
| `density` | `comfortable` \| `compact` | comfortable | portfolio table row padding 13px vs 8px |
| `lowConfidenceThreshold` | number 0.5–0.95 | 0.80 | which factors get flagged, the flag count on the result header, confidence colour, callout copy, the portfolio FLAG chip |
| `showPeerMedian` | boolean | true | peer-median bars on the factor comparison |

The threshold is a genuine business rule: changing it changes what the portfolio shows as needing
attention. It belongs in scorecard or tenant configuration, and its value at run time should be
recorded in the audit trail.

**Data the real implementation needs**

- Portfolio list: entity id, name, industry, CIN, grade, outlook, previous grade, composite score,
  aggregate confidence, flagged-factor count, exposure, last run date.
- Entity: identity, current grade, exposure, score history (period, score, grade), document set
  (name, filing date, hash, page/sheet count), run list (run id, scorecard version, grade, date).
- Run: id, entity, scorecard version, document ids, stage status, timestamps.
- Result: composite, grade, outlook, previous, aggregate confidence, citation count, and per pillar
  (name, weight, score, colour ordinal) and per factor (see the factor model above).
- Scorecard: version, status, parent version, pillars with weights, factors with weight, direction,
  extraction formula, bands (operator, threshold, score), guardrails, backtest impact.
- Audit: append-only events with timestamp, actor type, event text, hash, and a pre-formatted
  detail block.
- Admin: model metrics, version inventory, champion/challenger comparison, approval chain.

## Assets

None. No image files, no icon set, no logo files. Every mark in the design is CSS or a text glyph:
the brand mark is two nested squares (a `26px` orange-bordered box containing an `8px` orange
square); status markers are the characters `✓ ● · ○ ▾ ▸ ×`; the document glyph is a bordered box
with a three-letter monospace label; bars and tracks are plain `div`s.

Fonts are the only external dependency:
`https://fonts.googleapis.com/css2?family=IBM+Plex+Sans:wght@400;500;600;700&family=IBM+Plex+Mono:wght@400;500;600&display=swap`.
Self-host both families if the target environment blocks Google Fonts.

If your codebase already has an icon library, substituting real icons for the text glyphs is fine —
keep them monochrome, `#6B7A78` or the semantic colour, and no larger than the text beside them.

## Files

```
design_handoff_entity_scoring/
├── README.md                              this document
├── screenshots/
│   ├── 01-portfolio-dashboard.png
│   ├── 02-entity-profile.png
│   ├── 03-score-result-evidence.png
│   ├── 04-upload-intake.png
│   ├── 05-scoring-run.png
│   ├── 06-peer-benchmarking.png
│   ├── 07-scorecard-config.png
│   ├── 08-audit-trail.png
│   └── 09-model-versions.png
└── reference/
    ├── Entity Scoring.dc.html             the design prototype — open in a browser
    └── support.js                         runtime the prototype needs; not part of the design
```

`Entity Scoring.dc.html` opens directly in a browser with `support.js` beside it. Read it for exact
copy strings, the full rationale and quotation text, and the derived-colour helpers. Treat its
markup as a description of intent, not as code to port.
