# Walkthrough video: narration script

The voiceover and subtitles of the walkthrough video, one beat per line, in the order they are spoken. The film is
recorded from the live application (`scripts/video/record_video.mjs`), voiced with `scripts/video/make_voice.py`
and assembled with `scripts/video/assemble_video.py`; the narration source is `scripts/video/beats.json`.

Total narration: 5.1 minutes over 33 beats, plus title cards and on-screen action.

## 1. Your workspace
*On screen: My Workspace: the next-step hero, the counters, the queue; the step sidebar; the search palette.* *Signed in: Relationship manager.* (21 s of narration)

- **s0.1** (12 s) This is Helix, a credit workspace for wholesale lending. Each person signs in to their own desk. Here, a relationship manager sees the tasks, approvals and deals that are waiting on them.
- **s0.2** (9 s) Screens are grouped into workbenches, so everything about a borrower, a deal stage or the portfolio sits together. And the search bar reaches any screen in a keystroke.

## 2. Onboarding the borrower
*On screen: Counterparties: New counterparty with the incorporation certificate, onboarding; screening with the AI rationale and a false-positive disposition; KYC sign-off.* *Signed in: Relationship manager, then compliance officer.* (42 s of narration)

- **s1.1** (12 s) We'll follow one new borrower, Kestrel Auto Forgings, from first contact to a monitored loan. The relationship manager starts a new counterparty and simply drops in the certificate of incorporation.
- **s1.2** (11 s) Helix reads the document and fills in the legal name, the CIN, the PAN and the registered address. The relationship manager checks them, sets the segment and sector, and onboards the borrower.
- **s1.3** (11 s) Compliance screens the borrower against sanctions and adverse media. Where there's a hit, the AI explains why it matched, and the compliance officer decides. Kestrel is clear.
- **s1.4** (8 s) KYC is then signed off by someone other than the person who created the borrower. Helix enforces that separation of duties at every step.

## 3. Opening the credit application
*On screen: New deal: ₹150 Cr term loan, 84 months, secured on the Chakan plant; the case opens at its active stage with its next action.* *Signed in: Relationship manager.* (19 s of narration)

- **s2.1** (10 s) Now the relationship manager opens the credit application: a one hundred and fifty crore term loan over eighty-four months, for a new forging line, secured on the Chakan plant.
- **s2.2** (9 s) The deal opens as a case. The stepper shows where it stands, and the next action tells the team exactly what to do: attach the financial documents.

## 4. Documents and financials
*On screen: Document Intelligence: four documents uploaded and classified, fields extracted with confidence and source line; Financial Spreading: FinExtract, side by side, adopt as one batch; a second person confirms the spread.* *Signed in: Credit analyst, then credit officer.* (52 s of narration)

- **s3.1** (11 s) The credit analyst uploads the GST returns, the bank statement, the bureau report and the term sheet in one go. Each document is stored, scanned, and classified from its content.
- **s3.2** (10 s) For every document, the AI extracts the fields that matter, each with a confidence score and the exact line it came from, so the analyst can verify it at a glance.
- **s3.3** (12 s) The audited financial statements go to FinExtract. It reads the profit and loss, the balance sheet and the cash flow, and maps fourteen figures onto the spread, each tied to its page and position.
- **s3.4** (10 s) Side by side, the analyst sees the extraction on one side and the spread on the other. The figures are adopted as one batch, but they are not yet the spread of record.
- **s3.5** (10 s) A credit officer, a different person, confirms the spread. From here on, every ratio, from debt service cover to leverage, is computed by the engine, not by the AI.

## 5. Rating and pricing
*On screen: Rating (grade AA, PD 0.05%); Risk Lab: RAG view and the stagflation macro stress beside the unchanged grade; confirm rating, capital, pricing (8.61%, RAROC 15%), the optimiser and accepting the price of record.* *Signed in: Credit analyst, credit officer, relationship manager.* (39 s of narration)

- **s4.1** (8 s) The analyst rates the deal. The scorecard computes the grade and the probability of default directly from the confirmed financials.
- **s4.2** (8 s) Beside the grade, the AI adds an advisory red, amber, green view of the credit, and explains in plain words which factors drive it.
- **s4.3** (10 s) It can also stress the name under a macro scenario, such as stagflation. Both views sit beside the grade of record, which stays exactly as the engine computed it.
- **s4.4** (14 s) Once a credit officer confirms the rating, capital is projected and the deal is priced on risk-adjusted return. The optimiser can goal-seek rate, fees or collateral to reach a target, but the price of record only changes when a person accepts it.

## 6. The credit proposal
*On screen: Covenants extracted from the term sheet and confirmed; Proposal Commentary drafted per section and confirmed by a reviewer; Credit Proposal generated and signed off.* *Signed in: Credit officer and credit analyst.* (36 s of narration)

- **s5.1** (12 s) Covenants come straight from the term sheet. The AI reads the clauses and proposes four financial covenants with their thresholds, and each one becomes a covenant of record only when the credit officer confirms it.
- **s5.2** (10 s) Now the proposal. For each section, the AI drafts the narrative from the deal's own records, quoting the figures of record exactly and listing every source it used.
- **s5.3** (8 s) Each draft stays advisory until a reviewer who did not write it confirms it. Only confirmed commentary is woven into the credit proposal.
- **s5.4** (6 s) The proposal is then generated in the bank's format, and signed off by someone other than the person who generated it.

## 7. Approval
*On screen: Routing to the board committee (quorum of two); two votes with rationale and conditions.* *Signed in: Credit operations, then the board committee.* (16 s of narration)

- **s6.1** (9 s) The deal is routed by the delegation-of-authority matrix on its total exposure. At one hundred and fifty crore, it needs the board committee, with a quorum of two.
- **s6.2** (7 s) Each member votes with a rationale and conditions. The second vote decides: approved with conditions, and every vote is on the record.

## 8. Documentation and limit setup
*On screen: Sanction letter generated and locked; CAD checklist complied and completed by a second officer; limit tree and release; CPs cleared, ₹50 Cr drawdown requested, authorised and released.* *Signed in: Credit officer, credit administration (maker and checker), credit operations, treasury.* (34 s of narration)

- **s7.1** (9 s) After sanction, the sanction letter is generated from the bank's approved templates and clause library, and it's locked only when a CAD officer confirms it.
- **s7.2** (10 s) The CAD checklist is built for this product and this security. Each item is complied with its document evidence, and a second CAD officer completes the checklist.
- **s7.3** (5 s) The limit tree is built straight from the sanctioned facilities, and the limit is released for drawdown.
- **s7.4** (11 s) Conditions precedent are cleared with evidence, and the first drawdown of fifty crore is requested, authorised and released by three different people. The utilisation lands on the limit ledger at once.

## 9. Monitoring
*On screen: Compliance certificate assessed line by line against the engine's recompute; monitoring and Customer-360; Credit Intel answering with sources.* *Signed in: Credit officer, portfolio manager.* (34 s of narration)

- **s8.1** (8 s) Monitoring starts on day one. When the borrower sends its quarterly compliance certificate, the AI reads every line and matches it to the covenants.
- **s8.2** (9 s) At the same time, the engine recomputes each ratio from the financials of record. If the borrower's number and the engine's number disagree, Helix flags it.
- **s8.3** (8 s) Across the book, early-warning signals, deferred documents and renewals are tracked, and every borrower has a single three-sixty view of its exposure.
- **s8.4** (9 s) And anyone can ask Credit Intel about the case. It answers from the case's own records, shows its sources, and never takes an action on its own.

## 10. Every act on the record
*On screen: The audit trail of every act on the case; the case workspace.* *Signed in: Compliance officer.* (15 s of narration)

- **s9.1** (8 s) Every step we've seen is on the audit trail, stamped as an AI, human or system act, with the person behind each decision.
- **s9.2** (8 s) That's Helix. The AI does the reading and the drafting, your people make the decisions, and every figure is computed, never guessed.
