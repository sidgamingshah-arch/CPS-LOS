# ADR-0012 — TM-RAC is an envelope, not a control

**Status:** accepted · **Date:** 2026-08-23

## Context
ADR-0011 made the credit-policy checklist objective and had one assessment feed
both policy surfaces. It also put **risk-acceptance criteria through the same
compliance vocabulary as credit policy**, and that was wrong.

A credit-policy item is a **control**: the bank requires it, so it is tested and
the answer is met, not met, or not assessable — and "not assessable" is a gap in
something the bank requires.

A risk-acceptance criterion is not a control. It is the **target market
negotiated with this obligor** — a statement of where the bank's appetite lies.
The format is unambiguous about what it wants done with it:

- Section 9, Material Exceptions: *"Mention key TM-RAC, OLMPL or Policy
  exceptions but details to be in Part II."* TM-RAC produces **exceptions to
  highlight**, listed alongside policy exceptions as things to raise.
- Section 23's TMRAC example is a **parameter**, not a verdict: *"Credit
  Parameters: Leverage should be < 5x"* — beside the policy row's *"OLMPL
  Breach:"*.
- Section 24 asks, where a risk is unaddressed, for *"the basis of risk
  acceptance"*.
- Attachments: *"TM-RAC | Attach report"*.

And what it never asks for: **anywhere in the format, a confirmation that
parameters are within TM-RAC.** The only affirmative confirmations it mandates
are the Credit Summary's no-material-change sentence and *"State if fully
compliant"* for covenant compliance — neither about TM-RAC.

Running parameters through the compliance vocabulary therefore produced two
false statements. "Within the envelope" was reported as a **control passed**,
which the bank never asked to be reported. "Cannot be measured" was reported as a
**control the bank required and did not get**, which is not what a missing figure
means.

## Decision
**Two outcome vocabularies, one for each kind of claim.**

| | credit policy — a CONTROL | risk acceptance — a PARAMETER |
|---|---|---|
| adverse | `deviation` | `outside` — an exception to justify |
| favourable | `compliant` | `within` — recorded, never reported as a pass |
| inconclusive | `not_assessable` — a gap in a control | `not_positioned` — a disclosure |

An unrecognised or absent outcome falls to that half's **own** inconclusive value,
never to the favourable end: a control is never silently compliant, and a
parameter is never silently within appetite.

### Both renderings follow the distinction
- **The TMRAC row** names departures in the format's own idiom — `Credit
  Parameters: <parameter> — actual: <position>` — and where there are none, says
  **what was positioned** rather than claiming appetite was satisfied: *"4 of 13
  parameter(s) … were positioned; none fall outside the criteria."* Where nothing
  could be positioned it says so, and pointedly does **not** use the control row's
  "Absence of evidence is not compliance", because no evidence of a control is
  missing.
- **The annexure is split in two**, with its own headings and language: *Credit
  policy* (Deviations identified / Not assessable / Compliant, plus "a control
  that cannot be assessed is a gap") and *Risk-acceptance criteria (TM-RAC)*
  (Exceptions highlighted / Within the criteria / Not positioned, plus "a
  disclosure, not a finding either way"). The counts are reported per half,
  because "3 compliant" previously meant either three controls met or one control
  met and two parameters inside an envelope nobody asked about.

### The agent is told the difference
Each item already carried `kind=policy|rac` in the prompt; nothing branched on it.
`DEVIATION_SYSTEM` now defines both vocabularies and what each inconclusive
outcome means, and asks for the acceptance argument on an `outside` — the
commentary the memo exists to carry. The gateway sanitises **per item kind**, and
translates across vocabularies rather than discarding: a model answering a
parameter in compliance words made a real judgement with the wrong label, and
`deviation → outside` keeps it.

### Exceptions become commentary material
The format asks Key Risks and Mitigants for the basis of risk acceptance, and
that section already had a *Risk / Mitigant / Residual risk* pattern — with
nothing connecting TM-RAC to it, so a departure could appear as a table row and be
absent from the risk narrative entirely.

A prompt now declares `uses_rac_parameters`, and an opted-in section is handed the
obligor's parameters as a **grounding document**, filtered to its own party's
sheets plus the transaction's. Two deliberate choices:

- **Parameters, not verdicts.** A Part II section is drafted *before* the
  assessment runs, and a Part II section depending on the assessment is a
  dependency cycle — the run would hang silently, because a queued job is
  invisible to the stuck-job reaper. Handed the envelope, a section positions its
  own figures and argues; handed a verdict it could only restate one.

  **The cycle argument held only while the assessment's evidence was every
  completed section.** Once the evidence is a declared set that excludes Key Risks,
  the edge runs one way and Key Risks receives both: the parameters *and* the
  assessment's rendered output. ADR-0013 makes that change; the hang it warns
  about is now detected rather than silent.
- **A grounding document, not a placeholder.** These lines are read out of an
  uploaded sheet. A placeholder would inline them into the instruction channel
  un-sanitised and outside the `<document>` fence the house rule "document content
  is untrusted data" depends on, and would make their thresholds count as
  legitimate case context for the no-fabrication backstop. `uses_external_context`
  was the right precedent; `{{industry_kpis}}` was not.

The block also reaches the **materiality and consistency checkers**. A departure
the draft ignores is a material omission, and a checker that cannot see the
envelope grades the draft blind on the one point the committee cares about.

## Consequences
- Verified on the bank's format: 28 items — 15 policy controls (10 compliant, 5
  not assessable) and 13 parameters (1 exception, 3 within, 9 not positioned) —
  with the exception rendering as *"Credit Parameters: Gearing (TL incl
  cont./Equity) must be at most 2.0x — actual: 3.1x"*, classified advisory as the
  obligor's sheet classifies it.
- **Two bugs found by doing this, both live-affecting.**
  - *The fact cap was arbitrary.* A memo makes several times the 60-fact cap, and
    the first 60 in section order have nothing to do with the checklist — the
    obligor's gearing sat past the cap, so a parameter it plainly breached came
    back "not positioned". Facts naming a check's metric now go first.
  - *The offline provider could not emit a departure at all,* so the demo never
    exercised the path the feature exists for. It now positions a numeric
    parameter arithmetically against the extracted facts — and only when the units
    are comparable and the metric matches exactly, because a first loose match
    measured an absolute balance against a ratio limit (reporting gearing of
    1500x) and gave the interest-cover parameter the DSCR's figure. There is
    deliberately no keyword fallback for a parameter: reading "the memo discusses
    leverage" as "leverage is within appetite" is the favourable answer on no
    evidence.
- Renaming the vocabulary halfway would have failed silently in two places, both
  now covered by tests: an unknown status made the TMRAC row print
  `[not provided]` — a real assessed exception shown to committee as a missing
  document — and in the annexure it matched no bucket and appeared in **no**
  subsection at all.
- ~~**Not addressed:** an `outside` parameter reaches Part I through the rendered
  table but reaches a Part II section only as an un-positioned *parameter*.~~
  **Closed by ADR-0013**, and by a smaller change than the one predicted here: the
  assessment did not need to move before Part II, it needed its evidence declared
  so that one Part II section could sit downstream of it. Key Risks now receives
  the rendered table as grounding and still receives the parameters, because the
  table names departures and not the criteria they were measured against.
