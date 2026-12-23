# BDB open questions (verbatim)

These are the Bahrain-specific open questions from the week-3 and week-4 briefs and handoffs. Each is copied verbatim from
commit `aa72df5f` (the week-4 tip), with its source `path:line`. On `product/base` the same lines are being reworded to
neutral, any-bank wording, so this file is where the client-specific form is kept.

| # | Source (at `aa72df5f`) | Text, verbatim |
|---|---|---|
| 1 | `docs/handoff/w3-brief-c.md:225` | 5. One platform default language (`en`), no per-jurisdiction default; Bahrain could want `ar`. |
| 2 | `docs/handoff/w3-lane-c.md:194` | 5. One default language, `en`; or should Bahrain run Arabic as its default (this needs §5 #1)? |
| 3 | `docs/handoff/w4-brief-c.md:443` | 5. Default `en`, or Arabic for Bahrain: the switch is built. The shipped default stays `en`, and no pack changes it. |
| 4 | `docs/handoff/w4-brief-c.md:456` | 7. Per-jurisdiction clause text (Bahrain versus India wording), or one global text with placeholders? |
| 5 | `docs/handoff/w4-lane-c.md:195` | 5. Default `en`, or Arabic for Bahrain: the switch is built. The shipped default stays `en`, and no pack changes it. |
| 6 | `docs/handoff/w4-lane-c.md:207` | 7. Per-jurisdiction clause text (Bahrain versus India wording), or one global text with placeholders? |
| 7 | `docs/handoff/w3-brief-e.md:101` | - Capital is unchanged: CCF 1.0 funded and the standard exposure class. Record the CBB / IFSB risk weights as an open question, Musharaka especially. |
| 8 | `docs/handoff/w4-brief-e.md:431` | - **5 CBB / IFSB risk weights:** a governed block with illustrative values (T5). The real values are the owner's. |

The answers belong to the bank and the owner. When one arrives, record it here with its date and who gave it, and
turn it into overlay data under `client/bdb/overlay/` (a master record or a rule-pack payload), never into a base code change.
