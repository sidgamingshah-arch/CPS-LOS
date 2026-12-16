# ADR-0040 — An industry report is fetched once, from its publisher's own site, and each case keeps its own copy as evidence

**Status:** accepted · **Date:** 2026-10-29
**Amends:** ADR-0026 (an industry report fetched from its publisher's own site under a
permission receipt is evidence, by the user's decision, although nobody chose its
publisher)
**Builds on:** ADR-0039 (the hard boundary, every check and every barrier rule, unchanged)

**Amended by ADR-0041:** the library's staleness and the lookup's year floor follow the
published `industry_report` rule of the document validity master, and
`CAM_RETRIEVAL_INDUSTRY_MAX_AGE_YEARS` decides only where no rule is published. A stale
entry that rule finds valid again is revived, but only on the evidence the startup sweep
asks of an active entry, and held otherwise (Decision 6). So that revival cannot file
past what a lookup met, a wall withdraws a stale or superseded entry and a doubt holds a
stale one, as each does an active one, a download refused once its bytes were read
included (Decision 6), and an approval of a report the rule, or with none published the
setting, has expired leaves it stale (Decision 10). Bytes any wall recorded as refused are
refused for good, whatever the record's age, by the lookup, by what it files from the
library and by approve, as revival and the file route already read them (Decisions 6 and
10); an active entry the library will not file, of such bytes, of bytes withdrawn under
another entry, or of bytes a reviewer rejected for another industry while nobody approved
it, is counted among none of the reports the library holds, is no later edition of a
report a lookup finds, and supersedes no edition an approval or a revival makes active
(Decisions 4, 6 and 10). This ADR's "It
does not revive a stale entry"
(*What this does not do*) now holds only where no rule is published.

**Amended by ADR-0042:** while the master switch for documents from the internet is off,
or cannot be read, the library keeps every report it holds and serves none of them. An
industry lookup is refused at its route (`409 internet_documents_off`, `503` when the
switch cannot be read), even one the library alone would answer, because filing a library
copy into a case is serving it; a lookup already running stores no new report, opens and
files no library copy, and skips each with `internet_documents_off`. The file route and
approve are refused, and so is retiring a `held` entry, the reject that would delete its
bytes; any other entry can still be retired. So "a lookup with no operator contact still
files from the library" (*Consequences*) holds only while the switch is on.

## Context

ADR-0039 fetches one **entity's** own published reports into a case. A credit memo's
industry passages need a different document: an outlook or a sector review about
the borrower's industry, written by somebody who is not the borrower. That might be a
consultancy, a trade body, a ratings agency's research arm or a statistics office.
Until now those passages had only connector material (ADR-0025). ADR-0026 kept that
material out of the evidence, so no figure in it could be cited.

The user took four decisions for industry reports. They are the user's, and this ADR
records them rather than argues them:

1. **Open search only.** Industry reports come from open web search. There is no
   curated register of publishers.
2. **Evidence, everything.** Every industry report fetched becomes a case document.
   The drafter reads it, and its figures can be cited and traced to it. This
   deliberately amends ADR-0026 for industry reports.
3. **A shared industry library.** A report is fetched once for an industry and a
   country into a shared library, and linked into every case of that industry.
4. **Record, don't block.** A commercial-use or redistribution clause is quoted on
   the receipt and flagged. It is never a check.

The integrator then made nine rulings (R1–R9) that turn those decisions into rules
the existing service can hold. The Decision below follows them. The places where the
build reads a ruling one way rather than another are stated where they arise.

The first build was then reviewed adversarially. The review found two breaches of
the rulings: a paywalled report fetched when the search linked its file directly,
and an industry report given a party. It also found twelve lesser defects. The
integrator ruled on each finding (I-F1 to I-F14, and I-R1 for a residual the review
left to the integrator). The notes marked *Corrected after review* below are those
rulings, each with the regression test that pins it. Where a ruling differs from
the reviewer's suggestion, the ruling is what was built.

The fixes were then reviewed adversarially a second time. That review found the
hard boundary still open, in two ways with one cause. A paid report the search linked
directly was filed whenever no query of the lookup returned the page that sells it.
And a query that would have returned that page was never run, because the query
before it had already found enough. The review also found that three round-one
fixes reached too far. Shop wording on a host's root walled every report on the
host. One word of the industry's name anywhere in the first pages put a report on
topic. Any country named in the opening, a publisher's address included, scoped a
report to it. It also found that open-licence lines read as licensed copies, and six
lesser defects. The integrator ruled on each finding: J-N1 to J-N10, J-P for the
party on an analyst's upload, and J-S1 to J-S5 for the SPA items left open. The
notes marked *Corrected after review (round 2)* below are those rulings. Each names
its item and the regression tests that pin it, and says where the build reads the
ruling one way rather than another.

The second round's fixes were then reviewed adversarially a third time. That review
found the hard boundary open again, in three new ways, each brought in by a narrowing
round two had made so that free reports would not be refused. A page selling a report
was followed to the report's file. The rule that a page naming one year sells only
that year's edition outranked the rule that a page linking one file sells that file,
so a page titled "… to 2030" sold the 2026 report it linked and walled nothing. And an
open-licence phrase anywhere in the first pages, a data source's licence among them,
cancelled a buyer's licensed-copy stamp. It also found that every title-stem wall and
the landing check rested on the cover's first line of two words, so a series banner
above the title hid the report from the page that sold it. Lesser defects followed: a
home page selling its one report, a selling page at a download-shaped address, a
quoted search that was no phrase the selling page prints, one word of a name read
anywhere in the title region, a regional report read as global, and nine low ones.
The integrator ruled on each finding under one principle, which this
ADR now states in its Decision: **the paywall boundary fails closed.** The notes marked
*Corrected after review (round 3)* below are those rulings: K-H1 to K-H4, K-M1, K-M2,
K-M4 and K-M5 (M3 is folded into K-H4), L1 to L7 (L7 into K-M4), and S1 and S2 for the
SPA. L8 and L9 changed nothing and are recorded as residuals. Where a round-3 ruling
reversed a round-2 one, the round-2 note says so.

The third round's fixes were then reviewed adversarially a fourth time. That review
found the hard boundary open in five more ways, one of them brought in by round three
itself. A cover title in capitals ("STEEL OUTLOOK") read as a series banner, so the
report was known neither by the page that sold it nor by the landing check, and it was
filed although the lookup had just met its wall. A selling page that linked the
report's exact address among other files covered nothing. A shop heading ("Choose your
licence") read as the title of a different report. A buyer whose name began like "the
public" ("Licensed to: The Public Investment Fund") was read as no buyer, so the stamp
cancelled itself. And the landing check searched only the title line, so a dated header
taken as the title hid the real one from the search. Five lesser fail-open paths
followed: a "free to subscribers" line read as a free release, a release date or a
programme's name read as the one year a page sells, a sale the text reader could not
see, a publisher printed otherwise than its domain read as the title, and a body
sentence read as the title. Three low ones and four free reports that round three's own
rules refused came after them. Every finding had the shape of the three rounds before
it: the lookup filed a report unless it detected a sale, and a sale can be worded in
more ways than any list holds. So the integrator turned the rule round, and this ADR
now states it in its Decision: **a report is filed only on positive evidence that its
publisher releases it free. A clear sale refuses it, and everything in between is held
for an analyst.** The notes marked *Corrected after review (round 4)* below are those
rulings: the outcome lattice and the held queue, F1 to F10, L2 and L3, the Gulf rule
(K-M5), the four fail-closed regressions and the SPA's held queue. Where a round-4
ruling reversed an earlier one, the earlier note says so.

The fourth round's fixes were then reviewed adversarially a fifth time. That review
found the hard boundary open again in one place that round four had brought in: a
buyer's stamp saying the copy was "licensed to you" read as a licence to the whole
public, so the purchaser's copy was the file's own open release (E2), and it was
filed. It found the opposite failure too, and rated it as high: ordinary page
furniture (a footer's newsletter form, a "Client access" link, a bare cart link, a
table of contents) counted as a doubt, and E1's strict compare kept the scheme and
every tracking parameter, so three free reports in four went to the held queue. Five
lesser fail-open paths followed. E2 accepted a "free of charge" line that a
subscriber's copy prints too. A sale or a members' page worded in a way the reader did
not know was a clean page. And the library's memory of a report was kept per industry
and per address rather than by its bytes, in three ways: a report a reviewer rejected,
or held for a doubt, was filed by another industry's lookup; a doubt on a page that
linked an entry's own address reached nothing; and bytes refused at one address stayed
active at another. Two LOW paths and the held queue's own gaps followed: no route served
the held bytes, an approval re-ran no supersession, and the counts read 0 for what was
held. The integrator ruled on each finding: N-H1 and N-H7 (HIGH), N-M2 to N-M6, N-L1
to N-L3, and the SPA's items. The notes marked *Corrected after review (round 5)*
below are those rulings.

The fifth round's fixes were then reviewed adversarially a sixth time. That review
found no HIGH finding of either kind, and one MEDIUM fail-open: the parent-page read
that round five added took a web server's automatic directory listing for a clean page
of the publisher's, so any file in a listable folder was filed on E1. It found two
MEDIUM fail-closed regressions, each refusing genuine free reports outright rather than
holding them: a commodity price ("the iron ore price averaged USD 105 in 2025") read
as a price on sale, and a free line naming "members of the public" or "member
countries" read as a subscriber's copy. Lesser findings followed: sale and members'
wording the reader still missed; a clean page vouching for the same path on another
host of the domain; bytes another industry held still filed here; E2 read on a cover
photo's licence or on a licence given to an audience; a startup sweep that held a
purchaser's copy, which a reviewer could then approve; a file route that served a
withdrawn paid copy; a newsletter form labelled by an earlier section's heading; and a
cache-busting parameter that kept a clean page from vouching for its file. The
integrator ruled on each: P-O1 to P-O7 and P-C2 to P-C4, with C1 folded into P-O2 and
C5 into P-C2. The notes marked *Corrected after review (round 6)* below are those
rulings. Where a round-5 or round-6 ruling reversed an earlier one, the earlier note
says so.

The sixth round's fixes were then reviewed adversarially a seventh time. That review
found no HIGH finding of either kind, and one MEDIUM fail-open that round six brought
in: the amount rules read a market's figure before a sale, so a "per <word>" unit, a
"k" scale or a market verb cancelled the sale forms round five walled ("Single-site
licence: USD 4,950 per site", "Price: USD 4.95k"), and ten selling pages became clean
pages that filed their reports on E1. It found two MEDIUM fail-closed regressions, each
refusing genuine free reports: an ordinary amount on a free page was walled as a sale,
because a sale word's window ran past the amount's sentence into a "Download PDF" link
and plural price words and "costs" counted as labels; and a buyer's stamp words matched
ordinary prose ("Last year's edition was downloaded by more than 20,000 readers"), so
the startup sweep withdrew an approved free report and walled its bytes for good.
Lesser findings followed: a listing marker on a shop page hid its wall, and two more
server listings went unseen; a cache-busting parameter's value could name another
file; an email gate wrapped one element below its section's heading had no label;
members' exclusions lost their "only"; a cover photo's credit swallowed the report's
own licence sentence after it; and two paid copies were still served by the file
route. The integrator ruled on each under one principle for the readers themselves:
**ambiguity holds**. An amount, a marker or a listing the reader cannot place is held
for a reviewer, never filed past and never refused. The notes marked *Corrected after
review (round 7)* below are those rulings, Q-O1 to Q-O6 and Q-C1 to Q-C5, with Q-C1
ruled together with Q-O1 and Q-C3 with Q-O3. Where a round-7 ruling reversed an earlier
one, the earlier note says so.

The seventh round's fixes were then reviewed adversarially an eighth time, together with
ADR-0041's retrieval hook. That review found no HIGH finding of either kind, and one
MEDIUM fail-open that rounds six and seven had both left open: the market's move, the
rule that read an amount after a market verb as a market's figure, read a page's own
price the same way. So "Introductory price fell to USD 3,960" and "The annual
subscription rose to USD 4,950" were clean pages, and the selling pages filed their
reports on E1. It found one MEDIUM fail-closed regression of round seven's: a market's
figure counted "per subscriber", "per firm" or "per site" read as a sale by what a shop
sells by, so free telecom and regulation reports were refused, and a refresh withdrew one
already filed. Lesser findings followed. A zero that a sale form puts on sale read as
nothing. Buyers' stamps worded a little off their label forms gave E2, and a stamp's
words wrapping onto a PDF's next line refused a free report. Members narrowed in words
the reader did not list read as no audience. An email gate straight under the page's
body had no label. Prices in the Gulf's own currency forms were no amounts. A year read
as a cache-buster. Three servers' listings went unseen. And a head label's qualifiers,
the forward window and a missing "ton" refused or held free reports. The validity review
of the same tree found two MEDIUM fail-opens in the hook, which ADR-0041 records. Every
MEDIUM so far had come from a reading that made something clean on wording it could not
be sure of. So the integrator closed the structures rather than the shapes: **the
market's move is gone, and every loose match holds**. A change may move an outcome toward
held, and toward filed only where a ruling names it. The notes marked *Corrected after
review (round 8)* below are those rulings, S1 to S12. Where a round-8 ruling reversed an
earlier one, the earlier note says so.

The eighth round's fixes were reviewed adversarially a ninth time, beside a second review
of ADR-0041's hook. That review found no HIGH finding of either kind and no new MEDIUM
fail-open in the readers, but two MEDIUM fail-closed regressions of round eight's that
did worse than hold. Round eight's restricting words read "which", "who" or "that"
followed by any verb as narrowing a members' exclusion, so an intergovernmental body's
own release line ("available free of charge to all member countries, which use it to
plan their budgets") refused its free report as a subscriber's copy, and a page saying
"Available to members and the public, who can download it below" walled the report it
linked. And "is for the exclusive use of" a capitalised name was a buyer's stamp wherever
it stood, so a report's prose about a terminal or a pipeline refused it. For both, the
startup sweep withdrew a report a reviewer had approved and walled its bytes for good,
overriding the reviewer on loose wording. Lesser findings followed. A selling page that
asked to buy the report in plain words, with no amount, was clean. More buyers' stamps,
more narrowing words, more currency forms, three more listings and a zero put on sale
outside the forms were still unread. The other way, ordinary words ("Euro 5 diesel", a
postcode, "Try 14 days") read as amounts, a market's figures in the units of real
estate, ore, hotels and shipping held free reports, and a bulleted "Licensee:" in a key
facts list refused one. The validity review found one MEDIUM fail-open in the hook, which
ADR-0041 records. The integrator added one rule to round eight's: **a reading new in
round eight or nine that matches on loose wording holds, and never refuses, walls or
withdraws**. A refusal stays for the strict forms alone: a clear wall, a strict stamp,
round seven's members' forms, and a sale under a price label. The notes marked *Corrected
after review (round 9)* below are those rulings, T1 to T11. Where a round-9 ruling
reversed an earlier one, the earlier note says so.

The ninth round's fixes were reviewed adversarially a tenth time, beside a third review of
ADR-0041's hook. That review found no HIGH finding of either kind. It rated one fail-open
LOW that the integrator rated MEDIUM, because round nine brought it in and it files a sold
report: round nine's guard read a Gulf code or a currency word before one or two digits as
no amount whatever stood beside it, so "Price: KD 75 per user" was a clean page, and E1
filed the report the page sold; a Kuwaiti or a Bahraini dinar and an Omani rial are each
worth more than USD 2.5, so a two-digit price is a real one. It found two MEDIUM
fail-closed, each refusing free reports outright and withdrawing an approved one on a
refresh. Round nine's currency codes that are also words read as a strong sale before a
small number, so "The price of RON 95 petrol" and "Edition: COP 28 special" refused the free
reports they stood in front of. And a free page's "The full report is available to members
of the public free of charge" was the page's "available to members", a wall, because
round six's exclusions of the public and of member countries reached only the file. Lesser
findings followed. Members narrowed by a purchase, a seat or clients, by a negation three
words off, or by "Ferrum Public only" read as no audience, and the members' copy was
filed; a sale asked for with a word more than round nine's forms, or an exclusive-use stamp
with no capitalised name after it, was clean. The other way, round nine's print copy and
its prose stamps held free reports, a title's "Purchase Study" refused one, and a bulleted
fact or a "Licensee: … | Users" row from a regulator's register refused others, which the
startup sweep would have withdrawn. The third validity review found one MEDIUM fail-open in
the hook, which ADR-0041 records. The integrator kept round nine's rule and widened it to
round ten's own readings: **a reading new in rounds eight to ten that matches on loose
wording holds, and never refuses, walls or withdraws**, and a change may move an outcome
toward held, and toward filed or refused only where a ruling names it. The notes marked
*Corrected after review (round 10)* below are those rulings, W1 to W7. Where a round-10
ruling reversed an earlier one, the earlier note says so.

The tenth round's fixes were reviewed adversarially an eleventh time, beside a fourth
review of ADR-0041's hook. That review found no HIGH finding of either kind. It rated one
fail-open MEDIUM, and the integrator agreed: round ten left T9's guard standing wherever
no sale form was put to a Gulf code, so a shop's own price element (`<p class="price">KD
75</p>`, `<dd>BD 95</dd>`), "Price KD 75" and "The report is priced at KD 75" were clean
pages, and E1 filed the sold report, where the same price in KWD held it. It found one
MEDIUM fail-closed of R10-C1's class: round ten's guarded wall read "Euro 6", "Euro 7",
"Euro 95" or "Euro 2024" under any of rule 2's forms as a price, so "This report examines
demand for Euro 6 trucks", "The cost of Euro 7 compliance" and "Edition: Euro 2024
special" refused free reports, and a refresh withdrew one a reviewer had approved. The
integrator rated a second fail-closed MEDIUM that the review rated LOW: round ten's plural
subjects made "The files are for the exclusive use of Saudi Aramco engineers", in a free
report's prose, a licensed copy, so the report was refused, and the startup sweep withdrew
an approved one and walled its bytes. Lesser findings followed, five of them LOW fail-open
regressions of round ten's own readings: a free phrase anywhere in a sale's sentence freed
it, whatever it was said of ("Purchase a copy, free of charge to subscribers"); "members
and non-members for a fee" and "members of the Public Relations Society" were the public;
buyers' stamps round nine held ("licensed by Ferrum Research to <bank>", a footer's "·
Purchased by <email>", a username after "downloaded by") were nothing, and beside the
copy's CC line E2; "Licensed to <Name>" with no colon was no marker on any tree; and "an
account for the Ferrum Pro portal" was read as the verb. The other way, an insurer's
"Premium Report" title refused a free report on every tree, and round ten's gap words held
a free page offering a printed copy beside its free PDF. The fourth validity review found
no HIGH and no MEDIUM in the hook, and three LOW findings, which ADR-0041 records. The
integrator kept round ten's rule and widened it to round eleven's own readings: **a
reading new in rounds eight to eleven that matches on loose wording holds, and never
refuses, walls or withdraws**, and a change may move an outcome toward held, and toward
filed or refused only where a ruling names it. The notes marked *Corrected after review
(round 11)* below are those rulings, Y1 to Y10. Where a round-11 ruling reversed an
earlier one, the earlier note says so.

The eleventh round's fixes were reviewed adversarially a twelfth time, beside a fifth review
of ADR-0041's hook. That review found no HIGH finding of either kind, and one MEDIUM
fail-open, a regression of round eleven's own: Y2 took "for" in a sentence that only names
a report out of the forms that put a guarded token on sale, and put no doubt in its place,
so "Full report for SR 18500", "Download the full report for SR 1999", "Annual access for
QR 18000" and "Full report for riyals 18500" were clean pages, and E1 filed the sold
reports round ten had refused, while the same pages in USD were still refused. The
integrator rated a second fail-open MEDIUM that the review left out of its count as ruled:
round eleven kept T9's guard on a Gulf code before a year-like number or five digits, so a
shop's own price element (`<p class="price">SR 18500</p>`), "The price of this report is
SR 18500" and "A fee of BD 1999 applies" were clean pages too, for prices a Gulf research
house really charges. It found one MEDIUM fail-closed, of the guarded tokens again: a sale
verb anywhere in a guarded token's sentence walled it, so "Order books for Euro 6 trucks
rose 20% in 2025" and "Order intake for RO 2 plants doubled" refused free reports, and a
refresh withdrew one a reviewer had approved. The integrator rated a second fail-closed
MEDIUM that the review rated LOW: round eleven read title-case "Members of the Public"
before any capitalised word as a body's name, so "available to Members of the Public
Worldwide" refused a free report, and a refresh withdrew an approved one. Lesser findings
followed, four of them LOW fail-opens: a page selling the PDF with a printed copy ("Buy a
printed copy of the report and the PDF") was clean, because round eleven's gap words
exempted the print copy whatever digital copy its sentence named; a free phrase past "and",
"with" or a bracket, or before "if" or "as", still freed a sale ("Purchase the report and
receive the data annex free of charge"); a members' page priced "at a price", "for a small
charge" or "pricing on request" was the public; and a buyer's stamp after a full stop, a
comma or a slash, "Sold to", "Customer:" and "Licence holder:" were nothing, so beside the
copy's CC line the buyer's copy was E2. The other way, a free report's own open-licence line
worded as a buyer's ("licensed by its authors to Ferrum Research under CC BY 4.0"), "a
study purchased by the Ministry of Energy" and "downloaded by analysts at 40 banks" held
free reports, a topic's "rates, costs and fees" after the page's exclusion held another,
and an insurer's "Motor Insurance Premium Study", or "Our annual premium report is free to
download", refused free reports on every tree. The fifth validity review found no HIGH and
no MEDIUM in the hook, and four LOW findings, which ADR-0041 records. Rounds nine to eleven
had each moved the guarded tokens, and each move had opened the other side, so the
integrator re-ruled them rather than narrowing them again: **only the ambiguous tokens are
guarded**, in three shapes, and every other token round nine guarded is an amount, read as
"USD" before the same number is read. The rule for loose readings stands, widened to round
twelve's own: **a reading new in rounds eight to twelve that matches on loose wording
holds, and never refuses, walls or withdraws**, and a change may move an outcome toward
held, and toward filed or refused only where a ruling names it. The notes marked
*Corrected after review (round 12)* below are those rulings, G1 to G8. Where a round-12
ruling reversed an earlier one, the earlier note says so.

The twelfth round's fixes were reviewed adversarially a thirteenth time, beside a sixth
review of ADR-0041's hook and a review of the price reader alone. None of the three found
a HIGH finding of either kind or a MEDIUM fail-open, so all three met the ship criteria.
The thirteenth review found round twelve breaking its own rule in four places, each LOW
on its merits: G4's access test, G5's noun list, G6's narrowed stamps and G6's open-licence
exception each sent a sold shape that round eleven held or refused back to filed, and no
ruling named the move (R13-O1 to R13-O4). It found one fail-closed new in round twelve,
which G1 names: a Gulf code before a year-like number, read as "USD" is, put a free
report's "The outlook tracks orders for QR 2025 deliveries." under rule 2c, which refused
it (R13-C1). And it
rated MEDIUM on its merits a fail-closed every tree from round seven had: rule 2c read a
free report's own "villas sold for SAR 850,000" as a sale (R13-C2). The price reader's
review found one MEDIUM fail-closed that every tree from round eight had and that G1's own
reasoning left open: a Gulf code or a currency word after a bare year ("The outlook for
2026 euro area growth is weak.") is a plain amount, so rule 2c refuses the free report
and a refresh withdraws an approved one (A13-C1). The sixth validity review found four LOW
findings in the hook, all already on the tenth and eleventh rounds' trees, which ADR-0041
records. The integrator ruled that no further fix round runs, and that the library and the
hook would ship after one more change, S1, the price reader's reviewer's own patch for
A13-C1, on the condition that nothing moved to filed by it. S1 was applied and then
verified adversarially, and the verifier refuted it: a doubt does not reach as far as a
wall, so a selling page priced number first at a year-like number ("Price: 1999 riyals")
that links no copy no longer refused the report a free page on the same site links, and
that report was filed. S1 was withdrawn, and the library ships as the three reviews read
it. Every finding of the three reviews, A13-C1 among them, is accepted for this release
as a residual, with its id, its rating and its reach (*What this does not do*), and the
ones that need a ruling are follow-ups. The note marked *Tried after review (round 13)
and withdrawn* below records S1.

Three things made this harder than pointing the entity engine at a new query.

**Nothing about an industry report says who it came from.** ADR-0039's case for
treating a fetched annual report as evidence rested on custody, and named three
things a web snippet lacks: a counterparty, a chain of custody, and something to
re-read against. A permission receipt supplies the second and the third for an
industry report exactly as it does for an annual report. The first does not carry
over. An entity's report has a counterparty the bank already knows: the entity
itself, proved on its own page by its exact legal name and an identifier. An
industry report found by open search has a publisher that nobody chose and nothing
proves. The publisher is whoever's site the search ranked.

**Most copies of a report are not the publisher's.** A report that is worth citing
gets re-uploaded to document-sharing sites, library mirrors and course-notes
platforms, and those copies often rank above the publisher's own. A paid study that
somebody uploaded to one of them looks, to a search, exactly like a free one.

**A report shared between cases outlives each of them.** A case's documents are
swept by that case's retention and frozen by that case's legal hold (ADR-0035). A
report that serves twenty cases belongs to none of them, and any design that keeps
one document for all twenty has to say whose retention and whose hold apply to it.

## Decision

**An industry report is fetched through ADR-0039's boundary, unchanged, from its
publisher's own site and never from a copy, and only after it is confirmed as a
recent, full report about the industry. It is filed only on positive evidence that its
publisher releases it free. A report the evidence ties clearly to a sale is refused, and
one that nothing shows to be free is held for an analyst. A filed report is kept once in
a library and filed into every case of the industry as that case's own document, under
that case's retention and legal hold. Its licence clauses are quoted and decide
nothing. By the user's decision, its figures can be cited.**

**A report is filed only on positive evidence of a free release.** In four review
rounds, each review found a sale worded in a way the reader did not know, and each time
the report was filed on "no sale found". Detecting a sale is a deny-list, and a
deny-list fails open. So each report a lookup decides on gets exactly one outcome. A
report here is its bytes, at every address it was reached at, and in every industry
the library holds it for (Decision 6). The outcome is the strongest of these three
that applies:

1. **Refused, on a clear wall.** One of these holds:

   - a paywall met on this lookup, or kept from an earlier one, covers the report by the
     covers rule (Decision 1). That means its walled address, the one report file a
     selling page links, or a title stem the page's own title or heading names, in the
     one plain year the page names;
   - the landing check's search for its title found a page that answers 402, or that
     sells, names no report and links one report file at most (Decision 4);
   - its own first pages carry a licensed-copy marker with no line beside it saying that
     this copy is open or free; or, whatever else they say, a marker that names a buyer
     or the user the copy was prepared for, a buyer's stamp, or a subscriber's line
     (Decision 1);
   - the same bytes are withdrawn from the library for any industry, or a wall met on
     this lookup or an earlier one refused them at another address (Decision 6).

   The report is skipped `paywalled` (`withdrawn` for bytes the library withdrew), its
   receipt is `unconfirmed`, and the wall withdraws any active or held library entry it
   covers, in every industry (Decision 6).

2. **Held for an analyst, on a doubt short of a wall.** Its `held_reason` is the first
   of these that applies, strongest first:

   - `selling_page_links_it`: a selling page that is not the host's root links its exact
     address among two report files or more (rule (c), Decision 1);
   - `selling_page_names_it`: a selling page the lookup read prints one of its title
     stems, whether the walk reached it, it is a host's root, or the landing check
     found it;
   - `doubt_on_page`: a page in front of it, the host's root in front of a direct link
     included, or a page the landing check read, carries a doubt signal (Decision 1),
     a currency amount nothing explains among them;
   - `licence_conflict`: its own pages carry a marker that names no buyer, and beside it
     a line saying that this copy is open or free, or a free phrase in the marker's own
     clause; or, with no marker, a stamp's words in a looser form than its label, or a
     release line whose members only a restricting word read since round seven narrows
     (Decision 1);
   - `sample_of_paid`: the file says it is a sample of a report sold in full;
   - `unchecked_paywall`: the landing check could not be made or finished;
   - `no_free_release`: neither E1 nor E2, below, was found.

   The first five are **doubts**; the last two are a check not made and no evidence
   found. Bytes another industry holds for a doubt are held here too, for that reason,
   whatever evidence this lookup found (Decision 6). A held report is filed into no
   case until a reviewer approves it (Decision 10).

3. **Filed, only with E1 or E2, and nothing above.**

   - **E1: the publisher's own clean page links this exact file.** The page is on any
     host of the report's registrable domain, is no re-upload host, and is no server's
     directory listing. Its text, read by the widened sale reader, carries no selling
     wording and no doubt signal. It links the downloaded file's own host and path, or
     the address the file answered at after a redirect, compared strictly (Decision 1).
     The page is the landing page the walk reached the file through, the host's root in
     front of a file the search linked directly, a page the landing check read, or one of
     the two directory pages the file's address sits under (Decision 4).
   - **E2: the file states its own release under a named open licence.** A line on its
     first pages says that this copy is released under Creative Commons, under the Open
     Government Licence, or into the public domain (Decision 1). "Free of charge", "free
     to download" and "freely available" are no E2. No licensed-copy marker stands
     anywhere on those pages, a subscriber's line included, and the file has no sample
     wording.

A wall beats a doubt, and a doubt beats evidence, wherever in the lookup each is met. A
clean page vouching for the file does not file it past a doubt or a wall that another
page carries. A reviewer's approval beats a doubt met later, and never a wall: a doubt
moves no approved entry back to held, and a wall withdraws it (Decision 6). The receipt
records the outcome and the reason for it, as the check `free_release` (Decision 5).

**The boundary still fails closed.** A held report is filed nowhere. A free report held
costs a reviewer one approval in the held queue. A sold report filed is the breach R1
check 4 exists to prevent, and it cannot be taken back from the cases already filed it
(Decision 6). This replaces the integrator's round-three principle, that a report the
evidence ties to a sale even ambiguously is refused. A clear wall still refuses, as it
did. Ambiguous evidence now holds, so a person decides the cases that round three
refused on a guess. This is the spec's own fallback (§5: a barrier means stop, and fall
back to the analyst). It matches the user's choice for terms of use: record, don't
block, and let compliance decide. A wall is still narrowed only where its page shows it
selling a **different** report: another title, or, for a report the page covers by name
alone, one other plain year. The free reports the rules still refuse or hold are
recorded as residuals (*What this does not do*). This is the integrator's round-four
principle. It governs every rule in Decisions 1, 4, 5, 6 and 10 below. Round seven
applied it to the readers themselves: **ambiguity holds**. An amount, a marker or a
listing the reader cannot place goes to a reviewer, and is never filed past and never
refused. Only a form that plainly sells is a wall, and only a figure plainly counted in
a market's units is clean. Round eight closed the readers' structures to match: no market
verb makes an amount clean, and a stamp's words that miss its label form are a licence
conflict, held, never nothing. Round nine bounded what a loose reading may do, and rounds
ten to twelve kept the bound for their own readings: **a reading new in rounds eight to
twelve that matches on loose wording holds, and never refuses, walls or withdraws**. A
refusal, a page's wall and a withdrawal stay for the strict forms
alone: a clear wall, a strict stamp, round seven's members' forms and a sale under a
price label. Read as a refusal, a loose match overrode the reviewer as well as the
reader: the startup sweep withdrew an approved free report for it and walled its bytes
for good. Round nine's guard on the region's currency tokens was moved by each round
after it, and each move opened the other side; round twelve re-ruled it as one scheme
(G1, below): only a token that may be no currency at all is guarded, and every other is
an amount like any ISO code's. The library ships with the residuals the integrator
accepted after the thirteenth review (*What this does not do*); the one further change
tried then, S1, was refuted and withdrawn (below).

> **Corrected after review (round 4), the outcome lattice.** Rounds one to three filed
> a report unless the lookup detected a sale: a landing check that met no wall filed
> the report it checked, a vendor that did not answer skipped it, and a sale worded or
> drawn some way the reader did not know was filed. The lattice above is built in
> `_file_found`, once per report's bytes, on everything the lookup met for any address
> of them, so a wall or a doubt met for one address holds or refuses the bytes reached
> at another. E1 is recorded from three places: the walk's landing page, the root in
> front of a direct link, and a clean page the landing check read. E2 is
> `licence_reading` reading "open". The build reads the ruling in two places, each
> failing closed. A report that the confirmation's own teaser check already ends as
> `not_full_report` is skipped, not held, because a skip files nothing either. And the
> same bytes already held ACTIVE, met at another address with no evidence or with a
> check not made, stay active and are filed into the case from the library, as the
> library would file them anyway; only a doubt moves them to held (Decision 6). Pinned
> by `test_a_report_is_filed_on_e1_by_the_landing_page_the_walk_reached_it_through`,
> `test_a_report_linked_directly_is_filed_on_e1_by_a_clean_page_the_landing_check_found`,
> `test_a_report_linked_directly_is_filed_on_e1_by_a_clean_root_that_links_it`,
> `test_a_clean_page_that_links_the_report_without_naming_it_vouches_for_it_once_checked`,
> `test_a_report_stating_its_own_open_release_is_filed_on_e2`,
> `test_a_doubt_on_any_page_beats_the_e1_another_page_gave`,
> `test_a_named_buyer_beside_an_open_line_is_still_refused`, and one test per held
> reason, end to end: `test_a_report_with_no_positive_evidence_is_held_and_filed_into_no_case`
> (`no_free_release`), `test_a_selling_page_linking_the_reports_exact_address_among_two_files_holds_it`
> (`selling_page_links_it`), `test_a_selling_page_the_landing_search_finds_that_names_another_report_holds_it`
> (`selling_page_names_it`), `test_a_doubt_on_the_landing_page_holds_the_report_it_links`
> (`doubt_on_page`), `test_a_licence_marker_beside_a_free_phrase_in_its_own_clause_is_held`
> (`licence_conflict`), `test_a_file_that_says_it_is_an_excerpt_of_a_paid_report_is_held`
> (`sample_of_paid`) and the inverted landing-check tests below (`unchecked_paywall`).
> `test_a_wall_met_anywhere_beats_the_e1_the_walk_gave` is the control: round three
> already refused it. Round three's tests of the landing check that filed on "no wall
> found" were inverted to HELD, each with a comment naming this ruling:
> `test_a_report_linked_directly_is_not_filed_when_its_page_cannot_be_searched_for`
> (the vendor answering 429 and 500),
> `test_a_report_whose_page_no_search_finds_is_held_and_its_receipt_says_what_was_searched`
> (renamed from *…is_filed…*), `test_a_barrier_on_the_reports_own_page_halts_the_publisher_and_files_nothing`
> (the barrier still halts the publisher), `test_a_page_the_search_found_that_robots_txt_shuts_leaves_the_report_unfiled`
> and `test_a_vendor_that_refused_a_search_is_not_asked_again_by_the_landing_check`.
> Tests about something else (an edition, a withdrawal, the cap, the stems) were given
> a clean page that links their file, so they file as before with their assertions
> unchanged. Every test of a refusal still refuses.

The code is `cam.services.retrieval.industry`. Its HTTP surface is in the retrieval
service (`/api/retrieval/industry-lookups`, `/api/retrieval/library`; contracts §9).

### 1 — The boundary is ADR-0039's, and a publisher is a site

The industry run, `_IndustryRun`, is a subclass of the entity engine's `_Run` (R1,
R9). It does not reimplement anything the boundary rests on. It inherits each of
these unchanged:

- the one fetcher per lookup, built on first use and only when
  `CAM_RETRIEVAL_CONTACT` names the operator;
- the site screen on every hop, redirects included;
- robots.txt read on the visit and matched against the path as the server will
  serve it;
- the terms the visited page itself links, with §8's re-read rules and the model
  rung for a soft unclear only;
- the withholding of a file that answers a page request;
- the barrier memory and its cool-downs.

The static guard that fails the build when a module in the package builds its own
HTTP client covers `industry.py` like every other module. A publisher's host is the
"site".

The four checks, as they read for a publisher:

| check | for an entity (ADR-0039) | for a publisher |
|---|---|---|
| 1 terms permit bots | the terms the verified page links | the terms linked from the page that links the report, else from the host's root. Unclear means no |
| 2 robots.txt | allows the page and the file | allows the page and the file |
| 3 own site | the entity's verified registrable domain, or a host a reviewer allowed | the registrable domain of the page that linked the report, and never a re-upload, file-sharing, aggregator, exchange, regulator or government host (Decision 2) |
| 4 no barrier | no login, human check, block or rate limit | the same, **and no paywall**. A paywall is never got past, but it is not a barrier (below) |

**A paywalled report is never fetched or filed** (R1 check 4). A paywall is
recognised in four places:

- **Selling wording on a page of the publisher's.** That is the landing page the
  search returned, the host's root when the search linked the file itself and the
  root stands in as its page, a page another search of the lookup returned, a page
  the landing check found, or a directory page of the file's address that it read
  (Decision 4). It covers only the reports that page sells
  (below), and a landing page that carries it is followed to no file it links at
  all. The wording is matched as **phrases**, never
  as lone words: "subscribe to download", "log in to download", "members-only", "for
  subscribers only", "available to" or "exclusive to" subscribers, members or clients,
  "buy now", "buy this report", "buy report", "order now", "purchase this report" or
  "the full report", "add to
  cart", "add to bag", "add to basket", "proceed to checkout", "premium report", a
  single-user, multi-user, enterprise or corporate licence offered by name, "get
  instant access for" a price, "enquire about pricing", "enquire to buy", "request
  pricing", and a **currency amount on sale**. **A title's words that are a shop's too**
  ("Purchase Report", "Purchase Study" or "Purchase Publication", with no article and no
  "full") wall only as the whole text of a link or a button, surrounding punctuation
  aside, where a shop puts them; anywhere else they are a doubt (below), because a title
  carries them as readily: "Our 2026 Car Purchase Study is free to download" is held, not
  refused. "Premium report" stays a wall everywhere but in **an insurer's title**: with
  insurance, insurer(s), written, gross, net, earned, ceded, retained, reinsurance,
  takaful, GWP, motor, medical, life, health, property or marine within two words before
  it, "Premium Report", in any case, names the premiums an insurer writes, and is a doubt
  (below), so "Gulf Insurance Premium Report 2026" and "The Gross Written Premium Report
  for Q3" are held, not refused, while "Premium report. Purchase to download." and "Our
  Premium Report is available to subscribers" still wall. Every currency amount on the page is
  read by four rules, and the first that holds decides. Ambiguity holds: only a form
  that plainly sells is a wall, an amount is clean only when it is plainly counted in a
  market's units or is a zero in a shop's basket, cart or total, and an amount the reader
  cannot place is a doubt.
  1. **Counted in a market's units, clean.** A big scale (billion, million, trillion,
     bn, mn, tn, crore, lakh crore, Mrd) or a physical unit follows the amount directly,
     after "/", or after "per", "a" or "an": tonne(s), t, ton(s), a metric, short or long
     ton(s), a dry metric ton(ne)(s), dmt, wmt, mt, oz, troy oz or troy ounce(s),
     ounce(s), lb(s), kg, barrel(s), bbl, MWh, kWh, GWh, GJ, MMBtu, TEU, FEU, sq ft, sq
     m, sqm, a square foot, feet, metre or meter, m2, litre(s) or liter(s), gallon(s),
     bushel(s) or carat(s). A hotel's, a box's and a head's units count after "per" only:
     room night(s), available room(s), night(s), a 20ft or 40ft box, capita and share; and
     "m²" after "/" or "per". "T", "B" and "M", in capitals, count fixed to the number
     ("$1.2T", "$4.9B", "450M"). So does "%". A bare "t" counts straight after the amount
     only in lower case, so "USD 4,950 T&Cs" counts nothing. So "prices averaged USD
     650/t", "USD 600 per tonne", "Cement: USD 60 per ton", "AED 1,450 per sq ft", "USD
     105/dmt", "AED 650 per room night", "USD 4,950 per 40ft box" and "The 2025 edition:
     USD 4.9 billion" wall nothing. This rule is read first, and a unit counts only after
     the amount: "GDP per capita USD 4,950" is a doubt. "k", "K", a lower-case "m",
     "lakh" alone, "thousand", "unit(s)" and "per" any other word are no market's units:
     read as one, they priced a licence per site, per organisation and in thousands, and
     an Indian report's or a small report's price is counted in lakh or in K.
  2. **A strong sale is a wall.** Any one of these:
     - **the amount beside what a shop sells by.** The word is a user, a seat, a PDF, an
       edition, a copy or a typed licence (below), followed by ":", "-" or "|" right
       before the amount ("Single User PDF - USD 4,950"), or after "per", "a" or "each"
       right after it ("USD 9,900 per seat"). After "per", "a" or "each" a licence of any
       kind counts too ("USD 4,950 per licence"). **Who a licence is bought for is no
       word a shop sells by**: a site, an organisation, a company, a firm, an
       institution, a department, a team, a location or a subscriber after "per", "a"
       or "each" counts a market's ARPU, a regulation's cost or a tower's revenue as readily as a report's
       price, so "Mobile ARPU averaged AED 85 per subscriber per month" is a doubt;
     - **a singular price label put to the amount, heading its line, its cell or its
       sentence.** The label is price, cost or fee followed by ":", "|", "is", "at",
       "from" or "of", or "priced at" or "priced from", and only the words that qualify a
       document's own sale may stand before it: the, our, this, its, report, report's,
       PDF, copy, edition, list, introductory, launch, special, offer, sale, discounted,
       early-bird, single-user, multi-user, enterprise, corporate, subscription, purchase
       and retail. So "Price: USD 4,950", "Report price from USD 4,950", "Introductory
       price: USD 3,960", "priced at" and "Price | USD 4,950" across a table's cells wall.
       A label any other word qualifies is no label: "Steel price:", "Membership fee:",
       "Iron ore price:", and a price or fee headed by member, non-member, standard,
       regular, full, annual, site or global, which name a membership's or a market's
       price as readily as a report's ("Annual fee: USD 500", "Member price: USD 3,960",
       "Full price: USD 82 (Brent…)"); nor are a plural ("prices", "fees") and the verb
       "costs". "Single-site licence: USD 4,950" and
       "Global licence USD 9,900" still wall, as typed licences;
     - **"for <amount>"** in a sentence that names a report noun (report, study,
       publication, outlook, PDF, copy, edition, download, access) or a sale verb (get,
       buy, order, purchase, unlock): "Get the full report for $499", never "Tickets for
       $95";
     - **a sale word within three words**: buy, order, purchase, pay, checkout, "add to"
       a cart, a basket or a bag, single-user, multi-user, seat(s), PDF(s), edition(s),
       copy or copies, "+ VAT", "excl. VAT", "incl. VAT", or a TYPED licence
       (single-user, multi-user, user, site, single-site, multi-site, enterprise,
       corporate, global, team, department or PDF licence). A bare "Licence" counts
       only at the head of its line or cell ("Licence: USD 4,950", "Licence | USD
       4,950"), so "Mining licence: USD 2,000" and "Licence fees from USD 2,000" sell
       nothing. A download link after an amount ("Download PDF") never counts.

     **A print copy alone is a doubt, never a wall.** A sale whose own sentence names
     only a print, printed, hard, paper, paperback, hardback, hardcover or bound copy,
     edition or version is a free PDF's priced print ("Order a print copy for USD 45"),
     unless the same sentence names a PDF, digital, electronic, e-copy, online or
     download version.
  3. **Zero is nothing only in a shop's furniture.** An amount of zero (0, 0.00, 0,00)
     is neither a sale nor a doubt only when no sale form above puts it on sale, no
     singular price label is put to it, its own line or table cell names a basket, a
     cart, a bag, a total, a subtotal or a checkout, and its line names no price,
     pricing, member, non-member, membership, subscriber, subscription or "on request"
     ("Cart £0.00", "Your basket: £0.00", "Total EUR 0,00"). Every other zero is a doubt
     and never a wall: "Member price: USD 0.00", "Price: USD 0 (with an annual
     subscription)", "Subscribers pay USD 0 for this report", "Member price USD 0", "USD
     0 for subscribers", "Members USD 0 | Non-members on request". Shop wording beside a
     zero ("Add to cart", "Buy now") still walls by the phrases above.
  4. **Any other amount is a doubt**, below, and never a wall ("This report costs USD
     4,950", "Steel prices: USD 640", "Membership fee: USD 500", "Licence fees from USD
     2,000", "Order a print copy for USD 45"). So is **a market's price printed without
     its unit**: "The iron ore price averaged USD 105 in 2025", "The copper price hit a
     record USD 11,000", "Freight cost per TEU rose to USD 3,200", and the USD 640 of
     "The cost of steel rose 12% to USD 640" (its 12% is counted, and clean).

  **No market verb makes an amount clean.** Rounds six and seven read an amount with a
  market verb among the four words before it ("averaged", "rose", "dropped", "hit a
  record") as a market's move, and so read a page's own price the same way:
  "Introductory price fell to USD 3,960" and "The annual subscription rose to USD 4,950"
  were clean pages, and E1. A market's figure is clean only when it is counted in its
  units.

  **Every window stays inside the amount's own sentence**, never past ".", "!", "?",
  ";" or a line's end, and so inside its own block: a paragraph, a heading, a list item,
  a table row or a button. "excl." and "incl." end no sentence, so "USD 4,950 (excl.
  VAT)" stays a wall. The cells of one table row are one line, so
  `<td>Single User PDF</td><td>USD 4,950</td>` still walls. One exception runs forward
  only: a next sentence on the same line that asks the reader to buy something. It
  begins with buy, order, purchase, checkout or "add to" a cart, a basket or a bag, and
  that verb is followed by a buyer's object: the, your, this, a, an, now, today, online,
  copy, copies, report or PDF. So "USD 4,950. Buy the report" and "USD 4,950. Purchase
  the PDF here." stay walls, while "Iron ore averaged USD 105. Order books at Gulf mills
  remain full." and "USD 4,950. Purchase it here." extend nothing, and the amount is a
  doubt. An amount ends on its last digit, so the full stop after it is its sentence's.
  The amount reader reads a text pass of its own that also keeps a button's end as a
  block's end; the text every other reader sees, the entity path's included, is
  unchanged.

  **An amount is a number beside a currency's code, sign or name**: the ISO codes and
  signs a sale is priced in (USD, EUR, GBP, AED, SAR, QAR, KWD, OMR, BHD, EGP, INR, CHF,
  JPY, CNY, SGD, HKD, AUD, CAD, ZAR, "$", "US$", "€", "£", "¥", "₹"), and the Gulf's and
  the region's own forms: SR, QR, KD, BD, RO, TL and RM, in capitals only and with no
  letter on either side, so "PRO 2026" is no "RO 2026"; JOD, MAD, TRY and MYR, in
  capitals only too, so "Try 14 days" is no amount; Dhs in any case, with or without its
  full stop ("Dhs."); "₺"; and riyal(s), dirham(s), dinar(s), dollar(s) and euro(s) by
  name. Each of the region's forms is read before the number or after it, and "$" after
  it too ("4,950 $"), but never a sign that a number follows: in "2025 $4.9 billion" the
  "$" is the size's, which is then counted.

  **Three shapes of the region's forms are guarded, because each may be no currency at
  all**, and only these three:
  - **(a)** SR, QR, KD, BD, RO, TL or RM before a bare one- or two-digit number with no
    decimal part ("RO 2 plant", "SR 14", "KD 75");
  - **(b)** a currency word, euro(s), dollar(s), riyal(s), dirham(s) or dinar(s), before a
    bare one- or two-digit number or a year from 1900 to 2100 ("Euro 6", "Euro 2024", "the
    dollar 2025 outlook");
  - **(c)** "RO" before a bare six-digit number, a Romanian postcode ("RO 010101").

  **Every other of the region's forms before a number is an amount**, read by rules 1 to
  3 exactly as "USD" before the same number is read: a two-letter code before a
  year-like number or five digits or more ("SR 1999", "QR 18500", "TL 2000"), and a
  currency word before five digits or more ("riyals 18500"). Those are the prices a Gulf
  research house charges, so "Full report for SR 18500", "Download the full report for
  SR 1999", "The full report is available for TL 2000" and "Price: riyals 18500" wall,
  and a shop's own price element (`<p class="price">SR 18500</p>`), "The price of this
  report is SR 18500" and "A fee of BD 1999 applies" are doubts, exactly as the same
  pages in USD read. So is a flight's number ("Flight QR 2025"), an effect of the rule.
  After the number every form reads as before ("304 SR" is an amount), an ISO code or a
  sign is an amount before any number ("USD 1995", "$2000", "€2024"), and rule 1 is read
  first, so "Cost: SR 50 million" is counted and clean. A year before a code or a
  currency word is an amount too, so "Price: 1999 riyals" walls, and so does a free
  report's "The outlook for 2026 euro area growth is weak." under rule 2c, an accepted
  residual (A13-C1, *What this does not do*); a year after the words is no amount ("Our
  outlook for the euro area in 2026").

  **Shape (a) walls only under a strict form**: a word a shop sells by ("Price: KD 75 per
  user", "Single-user PDF - KD 75"); a singular price label closed by ":" or "|" right
  before it ("Price: KD 75", "Price | KD 75"); a bare "Licence" heading its line or cell,
  so "Licence: SR 22 filings" walls, a residual the integrator accepts; "for" in a
  sentence that has both a sale verb (get, buy, order, purchase or unlock) and a report
  noun ("Get the full report for KD 75"); and the forward window's next sentence that
  asks to buy ("KD 75. Buy your copy today."). **Under every other form it is a doubt**:
  a price label ending in "is", "at", "from" or "of" ("The price is KD 75", "Priced at
  KD 75", "Prices from RO 96 for a single user", "Price of RO 25 membranes"), or one
  joined to it by a dash ("Price - KD 75"), a form the label reader reads for no
  currency; "for" in a sentence with only a report noun ("Download the full report for
  KD 75", "Full report for RM 95") or only a sale verb ("Order intake for RO 2 plants
  doubled"); and a sale word within three words in its own sentence ("pay SR 50 a
  month", "KD 75 + VAT"). **Beside no form at all it is a doubt too**, because a dinar or
  a rial that size is a real price: a shop's own price element (`<p class="price">KD
  75</p>`, `<dd>BD 95</dd>`, `<p class="price">RM 95</p>`), "Price KD 75" and "Annual
  subscription: KD 75" hold the report, as the same price in KWD does, and so, an effect
  the integrator accepts, do Gulf prose that writes such a code in another sense ("Exit
  SR 12", "Traffic on SR 14", "QR 2 code", "RO 16-inch membranes", "The report covers RM
  2 to RM 5 trucks").

  **Shapes (b) and (c) never wall.** Under any form of rule 2, beside a sale word, or
  before a next sentence that asks to buy, each is a doubt: "Price: Euro 95 petrol",
  "The cost of Euro 7 compliance", "Edition: Euro 2024 special", "This report examines
  demand for Euro 6 trucks", "Order books for Euro 6 trucks rose 20% in 2025", "Carmakers
  get ready for Euro 7 in this outlook", "Get the full report for euros 50", "The Euro
  2024 edition" and "Edition: RO 010101". With none of these each is no amount: "Euro 5
  diesel", "Euro 2024 drew record crowds" and the postcode "RO 010101" are a free
  report's words. **A Gulf code with stops, or joined to its number by a hyphen** ("S.R.
  75", "KD-75"), is a form the amount reader does not read, so it is a doubt, never a
  wall, wherever it stands, and rule 1 still counts a market's figure in it ("S.R. 50
  billion"). A zero, or a print copy alone, put on sale is a doubt, as for any amount.
  **The rest of
  the IMF list's own forms are amounts too**: the ISO codes SEK, NOK, DKK, PLN, CZK, HUF,
  RON, KRW, RMB, IDR, NGN, THB, VND, ILS, NIS, MXN, COP, CLP, ARS, TWD, RUB, KZT, PKR,
  BDT, LKR, NPR and KES, in capitals only, either side of the number; the signs "₩",
  "₦", "₱", "฿", "₫", "₪", "₽", "₸", "₨", "﷼", "円" and "元", either side; "Rs", "Rs.", "Rp"
  and "Rp." (capital R) before the number, and "zł", "Kč", "kr", "kr." and "lei" after it; and
  the Arabic riyal, dirham and dinar (ريال, ر.س, د.إ, درهم, دينار) beside Western or
  Arabic-Indic digits, Arabic's own separators read as a number's. These read after any
  number, a following number notwithstanding, so "2025 ₩4.9 trillion" is a doubt. **Those
  ISO codes are words too** (petrol's "RON 95", a summit's "COP 28", a directive's
  "NIS2"), so beside a bare number of one or two digits, before it or after it, such a
  code is a doubt at most, read after rule 1 and never a sale, whatever label stands
  before it: "The price of RON 95 petrol", "Edition: COP 28 special", "95 RON" and
  "Price: SEK 49" are doubts. **A space and exactly three digits after that small number
  make one amount**, a price written with a space for its thousands, read by rules 1 and
  2 as any amount is, so "Price: SEK 49 500", "Price: NOK 49 500 per user", "Price: CZK
  95 000" and "Price: PLN 9 900" wall, as round nine read them, and "SEK 49 500 for a
  single user" is a doubt. Fused to the digits, with no space, it is no amount at all
  ("Price: RON95 petrol is subsidised", "Cost of NIS2 compliance", "COP28"). The codes
  read before round nine and every sign are unchanged. JD,
  LE, Tk, Ft, "Fr." and "SFr." are not read, each a common word, initials or a title.
  So "Price: SR 18,500 per user", "Price: Dhs 18,500 per user", "Price: 4,950 $ per
  user", "Price: Rs. 1,25,000 (single user)" and "Price: SEK 49,500" wall, and a page
  printing "Fiyat: 4.950 TL" or "السعر: 18,500 ريال" holds the report it stands in front
  of as a doubt.

  "Available to members and the public" is read as "the public", so it walls nothing
  and is no doubt either, unless the public is a sector's, a service's, an authority's
  or a body's ("available exclusively to members and the public sector"), or round
  seven's words follow it: "who" or "that" and hold, have, pay, subscribe or "are
  subscribed" ("members and the public who subscribe"). Those stay a members' wall.
  Narrowed only by a restricting word read since (the restricting words of a
  subscriber's line, below), anywhere later in its clause, a comma ending nothing and
  its block's end ending it, it is a **doubt, never a wall**, when the page's members'
  forms then read: "… the public with a Ferrum Pro subscription", "… the public who are
  Ferrum Pro subscribers", "… who are Ferrum Pro clients", "… that buy the Ferrum Pro
  package", "… only after they subscribe". A relative clause with no restricting word, a
  negated one, and "only" after the public in lower case with no restricting word after
  it narrow nothing, so "Available to members and the public, who can download it below",
  "… and the public only", "… with no login required" and "…, registered or not" are the
  public. **The file's other exclusions are read on the page too**: "members of the
  public" (unless a sector, a service, authorities or bodies follow), member countries,
  states, economies, governments and institutions, "members and non-members" and
  non-members are no members to the page's members' forms, by the file's own two steps
  (below). Narrowed by round seven's words they are a wall as before ("Available to
  members of the public who hold a Ferrum Pro subscription"); narrowed only by a
  restricting word read since, a doubt ("… members of the public with a Ferrum Pro
  subscription", "… in good standing"); and otherwise the public, so "The full report is
  available to members of the public free of charge" and "… to members and non-members
  alike" wall nothing and are no doubt. **A body's name is no public**: "Public" in title
  case names a body only when up to three capitalised words follow it on its line, the
  last of them a body's noun (Society, Association, Fund, Committee, Authority,
  Commission, Council, Board, Institute, Institution, Agency, Corporation, Company, Union,
  Federation, Foundation, Trust, Bank, Group, Forum, Chamber, League, Network, Office,
  Department, Ministry, Body, Utility or Utilities), read in case: "members of the Public
  Relations Society", "… of the Public Accounts Committee" and "… of the Public
  Investment Fund" name bodies, so the page's members' form walls, as rounds seven to nine
  read it, while "Members of the Public", "Members of the Public Worldwide", "… Online",
  "… In Full" and "… <b>Free</b>" are the public. C5's own "members and the public" is
  read by the same test, so "available to members and the Public Investment Fund" is no
  public, and the members' wall stands. And **a sale's terms narrow these exclusions the
  loose way**, a doubt and never a wall, but only as an access's terms: purchase, buy,
  bought, a seat, clients, customers, a package, a fee, a cost, a rate, paying, paid, a
  subscription, a shop, a price, priced, pricing, a charge, charged or chargeable after
  the exclusion in its block, within three words after for, at, by, on, upon, via,
  through, against or with, and never with "of" after it ("… to members and non-members
  for a fee", "… by subscription", "… on purchase", "… at a cost", "… at a price", "… for
  a small charge", "… via the shop", "Available for members and non-members at member
  rates"); a fixed form in the block ("pricing on request", "price on application",
  "paying members" or "fee-paying subscribers"); or paying, paid or fee-paying right
  before it ("… to paying members and non-members"). A term no such preposition leads to
  is the report's topic, and narrows nothing: "… available to members of the public and
  covers rates, costs and fees" and "… to members and non-members on the costs of steel"
  are the public. A negated term narrows nothing, so "… to members of the public at no
  cost" is the public. Lone words are not enough because
  "members" is an association's word, "premium" an insurer's, "purchase" the
  Purchasing Managers' Index's, and every publisher's footer offers a newsletter.
  **The wording is also read where the text reader cannot see it**: in the `value`,
  `aria-label`, `title` and `alt` of a page's buttons, inputs, links and images, and in
  its SVG `<text>`. A frame that loads an address made of a till's words (cart,
  basket, checkout, payment, purchase or buy, in its host or its path), or a form that
  sends to one, is a sale too. So is a link that puts something in a cart: a whole path
  segment `cart`, `basket` or `checkout` with an add, product, sku, item, quantity or
  qty parameter (`/cart?add-to-cart=4711`). A sale drawn only by a script, or only in
  an image, or worded in a way no form here covers, is still unseen, and that bounds E1
  (*What this does not do*).
- **The same wording on an HTML page that answers a request for the file.**
- **HTTP 402.**
- **Licensed-copy markers on the report's own first pages** (the first 12,000
  characters): "licensed to:", "this copy is licensed to …", "for the exclusive use
  of", "for the sole use of", "single-user licence", "purchased by:", "complimentary
  copy for" or "provided to" a name, "not for redistribution", "not for resale", and
  a buyer's other stamps, "Licensee:", "Downloaded by", "Copy no. … issued to", "Issued
  to:" and "Licensed copy for". These are
  what a paid report prints to say whose copy it is. **A buyer's stamp is a label, not
  prose**: it stands at the start of a line and is followed by a name. **A line's start
  takes no bullet**: after a leading bullet (•, -, * or ·) a line is a key-facts list's
  as readily as a stamp, so every strict form that heads a line is the loose form below
  there, but the "Licensee: … | field" row, which keeps its bullet. And **a line that
  continues a sentence is no line's start**: a line opening in lower case, after a line that ends with no ".", "!"
  or "?", is the same sentence wrapped, so a stamp's label opening it is no stamp.
  - "Licensee:" (or "Licensee –") heads a line of twelve words or fewer that carries no
    ";", no "|" and no second "label:" pair, with no bullet before it, so "Licensee:
    Etisalat; licence type: unified" is a table row, not a stamp, and a key-facts list's
    "· Licensee: Ooredoo Qatar" is a fact, not a stamp; or heads a row of fields after
    "|", however long and bulleted or not, of which one names an order or an invoice by
    its no., number, id or # or by a value with a digit in it, a download by its date or
    id or by a date, or a copy by its no., number, id or # ("Licensee: Gulf Commercial
    Bank PJSC | Order no: 77812", "… | Invoice 2026-0412", "… | Downloaded on 2 March
    2026", "… | Copy no: 4"). A row whose fields name users, seats, a licence's number
    or an expiry is a regulator's register as readily, and is the loose form below;
  - "Downloaded by" heads a line, with no bullet before it, and is followed by ":", an
    email address or a capitalised name, never by a number or a quantity word (more,
    over, some, about, nearly, around);
  - "Issued to:", with its colon, heads a line, with no bullet before it;
  - "Copy no. N" or "Copy number N" heads a line, with no bullet before it, N followed
    only by an optional "–", ":" or "is", then "issued to", then ":" or a capitalised
    name;
  - "Licensed copy for" counts anywhere, because it is specific enough;
  - "for the sole use of" and "for the exclusive use of" count after prepared,
    produced, provided, supplied, licensed or printed, at the head of a line with no
    bullet before it ("For the exclusive use of …"), or with the single document itself
    as the subject of "is" and a capitalised name or an email address after it, "the"
    allowed before the name: this, the or your, then optionally licensed, single-user or
    personal, then copy, document, report, publication, file, PDF, edition or study
    ("This document is for the exclusive use of Gulf Commercial Bank PJSC", "This
    licensed copy is for the exclusive use of …", "This copy is for the sole use of
    jane.doe@gcb.example"). The same subject with anything else after "use of" ("the
    recipient", "the subscriber", "the client named on the cover", a name in lower case)
    is the loose form below; so is a plural subject or "pages", whatever follows ("These
    copies are …", "The files are for the exclusive use of Saudi Aramco engineers",
    "These pages are for the sole use of …"), because a report's prose says it of a
    design pack or a delegation's papers as readily; and so is the phrase said of
    anything else ("The Jebel Ali terminal is for the exclusive use of DP World's
    container fleet").

  **A stamp's words in any looser form are a licence conflict, and are held**
  (`licence_conflict`), whatever stands beside them, never nothing and never a refusal
  on their own: any other "Licensee:" line, long, with other fields, or anywhere in a
  line ("Licensee: Etisalat; licence type: unified; expiry: 2031."), a bare one after a
  bullet ("· Licensee: Ooredoo Qatar"), a "Licensee:" row whose fields name users,
  seats, a licence's number or an expiry, or nothing a stamp's field names ("Licensee:
  Etisalat | Licence number: 001 | Expiry: 2030", "Licensee: du | Users: 9.2 million",
  "Licensee: Zain KSA | Copy of licence available on request", "Licensee: … | Riyadh"),
  and "Licencee:" misspelt; every strict stamp's label after a bullet ("• For the sole
  use of NEOM's construction traffic, …", "• Downloaded by Gulf banks and regulators,
  …", "* Downloaded by: j.smith", "• Issued to: …"); "downloaded by"
  followed by a capitalised name or an email address anywhere in a line ("This copy
  was downloaded by Jane Doe on 2 March 2026"); "issued to:", with its colon, anywhere
  ("Copy issued to: Gulf Commercial Bank PJSC", "Mining licences issued to: Ma'aden");
  "Copy no." or "Copy number" N, then "issued to" within three words ("Copy number 17,
  issued to the Treasury desk"); "(this) copy (is) issued to" with no colon; "for the sole
  (or exclusive) use of" a capitalised name anywhere else, prose that says a facility is
  for one included ("The terminal operates for the sole use of Vale's Valemax fleet",
  "The East-West pipeline is for the exclusive use of Saudi Aramco"); the document "for
  the sole (or exclusive) use of" anything but a capitalised name or an email address
  ("This copy is for the sole use of the recipient"), and a plural document or "pages"
  for anyone's use ("The files are for the exclusive use of Saudi Aramco engineers",
  "These copies are for the exclusive use of Gulf Commercial Bank PJSC"); a purchase or
  a download said of the document, this, the or your copy, report, document, file, PDF or
  publication, then was, is or has been, then purchased, bought or downloaded by a
  capitalised name ("the" allowed before it) or an email address ("This copy was
  purchased by Gulf Commercial Bank PJSC", "This report has been downloaded by
  jane.doe@gcb.example"); the same purchase or download by anything else that names a
  buyer, read by its subject, a quantity never: after this, the or your copy, PDF or file,
  any single token ("This copy was downloaded by jdoe from Gulf Commercial Bank", "This
  copy was bought by gcb-treasury."); after this, the or your report, document, edition or
  study, a token like an id, with a digit, "_", "-", "." or "@" in it, a user's, an
  account's, a customer's, a client's, a member's or a subscriber's id ("This report was
  downloaded by user 77812."), or a token followed by from, at or of and a capitalised
  name, or by "on" and a date ("This report was downloaded by jdoe on 12 October 2026");
  and after this, the or your publication, one token that ends its sentence or line or
  stands before "on", "at", "(", ",", "·" or "|". So "The report was downloaded by
  analysts at 40 banks" is a readership, and nothing, and so, by the rule's own words, is
  "This report was downloaded by jdoe."; "purchased by", "bought by" or "downloaded by" a
  capitalised name or an email address in a stamp's place, whatever its subject: after a
  separator mid-line ("·", "|", ":", "–", "—" or a spaced "-": "© Ferrum Research 2026 ·
  Purchased by jane.doe@gcb.example · 12 Oct 2026"), or right after a document's noun, a
  study and an edition among them, with an optional comma and "was", "is", "were", "are",
  "has been" or "have been", when the noun is definite or demonstrative (this, the,
  these, that, those or your, with up to two words between, never an article) or bare at
  a line's or a cell's start ("PDF purchased by Gulf Commercial Bank PJSC on 12/10/2026",
  "This edition was purchased by …"), so "Figures are from a study purchased by the
  Ministry of Energy" names a study somebody bought, and is nothing; "licensed by" up to
  six words "to" a capitalised name or an email address, never the public ("This report
  is licensed by Ferrum Research to Gulf Commercial Bank PJSC"); and "Licensed to" a
  capitalised name with no colon, never the public, opening its line or cell, a bullet
  allowed, or after "·", "|", "-", "–" or "—" ("© Ferrum Research 2026 | Licensed to Gulf
  Commercial Bank PJSC"). None of the last three is a stamp in a sentence that names an
  open licence, which is the report's own release, E2's to read: "This report is licensed
  by its authors to Ferrum Research under CC BY 4.0", "… licensed by Ferrum Research to
  Everyone under CC BY 4.0". **A buyer's stamp in a stamp's place** is a conflict too,
  whatever else its sentence says: at a line's or a cell's start, after "·", "|", "/",
  ",", "-", "–" or "—", or at a sentence's start after ".", "!" or "?", "purchased",
  "bought" or "downloaded by" a capitalised name or an email address ("© Ferrum Research
  2026, purchased by …", "© Ferrum Research 2026 / Purchased by …"); "Licensed to" a
  capitalised name or an email address ("© Ferrum Research 2026. Licensed to Gulf
  Commercial Bank PJSC.", "Licensed to jane.doe@gcb.example"); "this" or "the" report,
  copy, document, publication or edition "has been licensed to" one; "Sold to",
  "Customer:", "Registered to", "Licence holder:" and "Prepared exclusively for" a
  capitalised name or an email address; and "Downloaded by user" an id. A line's start is
  read there as the text has it, so a wrapped prose line that opens "purchased by the
  Ministry …" is a conflict as well; "Purchased by"
  or "Bought by", capitalised and opening a line, before a name or an email address;
  "downloaded on <date> by"; "Licensed user:" or "Licensed users:"; "Prepared for:",
  plain or after exclusively, specially, specifically or especially; and a strict stamp's
  label opening a wrapped line. A label the reader cannot place is no
  evidence of a free release, so beside the copy's own CC line it is no E2 either. A
  stamp's words with no name after them are still a free report's prose, and do
  nothing: "Last year's edition was downloaded by more than 20,000 readers", "This report
  was downloaded by more than 20,000 readers", "Downloaded
  by over 4,000 analysts last year", "This report was downloaded by thousands", "Copy no.
  3 of the ministerial brief was issued to the cabinet", "The port is for the exclusive
  use of the national carrier". **A purchase said of anything but the document, in no
  stamp's place, is a report's prose too** ("The stake was bought by Saudi Aramco in
  2025", "The mill was purchased by Emirates Steel Arkan"); and **"licensed
  by" with no buyer after "to" is no stamp**: "Telecom operators licensed by CITRA to
  operate 5G networks" is a regulator's, and whether a report "licensed by" its publisher
  is open ("This report is licensed by Ferrum Research under CC BY 4.0") is E2's to say.
  A report
  reached by a direct
  link has no page in front of it, so its own pages, and the pages its landing
  check finds (Decision 4), are where its sale shows. "Licensed to" and "purchased
  by" are read in their marker forms only,
  because "banks licensed to operate" and "steel purchased by automakers" are
  ordinary sentences in the reports this library files. **A marker that names a buyer
  refuses the copy, whatever else the pages say** ("Licensed to: Gulf Commercial Bank
  PJSC", "purchased by: …", "complimentary copy for …", a name in quotes included),
  because the stamp is the one statement on the page about whose copy it is. So does a
  marker that names the user a copy was prepared for ("Prepared for the exclusive use
  of the Ministry of Industry", "For the sole use of" a name at a line's head), and a buyer's other
  stamp followed by a name ("Licensee: Gulf Commercial Bank PJSC", "Downloaded by …",
  "Copy no. 0042 issued to …", "Issued to: …", "Licensed copy for …"). "You" is a
  buyer: "Licensed to: You" and "This copy is licensed to you, the purchaser" are the
  purchaser's own stamp. "The public", "everyone" or "all" is no buyer only as the
  **whole** object of the marker, ending at the line's end or at punctuation or a dash
  right after it; a quote mark does not end it, and "anyone" is never the whole public.
  So "Licensed to: The Public Investment Fund", "All Nippon Airways" and "Everyone at
  Gulf Commercial Bank PJSC" each name a buyer.

  **A subscriber's line is a licensed-copy marker, and refuses the copy whatever else
  is said.** It is a clause whose subject is this report or copy and that ties it to
  an audience or a condition: the copy available, free, provided, licensed, shared or
  the like to, for, from, within or as part of a subscription, subscribers, members or
  a members' area, purchasers, clients or customers ("This report is free of charge as
  part of your Ferrum Pro subscription", "… freely available within your
  organisation"); "your organisation", "your account", "as part of your", "subject to
  an active" subscription; or a named licence given to an audience ("This report is
  released under CC BY-NC 4.0 to Ferrum Pro subscribers", "published under … for
  members"). A free report's newsletter lines ("Subscribe to our newsletter",
  "subscribers to our mailing list") are never one, and nor are members who are no
  audience: members of the public, member countries, states, economies, governments and
  institutions, members and non-members, non-members, and all (its) members and the
  public. So "free to download for members of the public" and "available free of
  charge to all member countries" refuse nothing. Each keeps its audience, though, when
  what follows narrows it again, read in two steps:
  - **round seven's words, right after it**: "only"; "who" or "that" and hold, have,
    pay, subscribe or "are subscribed"; "with a subscription" or "with a membership".
    Then it is an audience, and the clause is a subscriber's line, refused as before:
    "available free of charge to member institutions only" and "to members of the public
    who hold a Ferrum Pro subscription";
  - **a restricting word read since**, anywhere later in the same clause, a comma
    ending nothing: only, alone, exclusively or solely; with, holding or having a
    subscription, a membership, a licence, a login or an account; subscribed,
    subscribing or logged in; registered, or register, as a verb or before a user, a
    member, a subscriber, a reader, a customer, a client or an account it names; in good
    standing; a payment ("upon payment"), an annual, a membership, a subscription, a
    licence, an access, a joining or an entry fee, dues, paid-up, fee-paying or paying; a
    subscription's word after a colon or a dash on the line ("member institutions:
    Ferrum Pro subscribers"); "under their (a, an, the) … licence, subscription,
    membership or account", never a named open licence E2 accepts; and "which", "who" or
    "that" followed by a verb, but only when the same clause carries a **restricting
    word**: subscribe and its forms, subscriber(s) or subscription; pay, paid, paying,
    payment or fee(s); licence or license, licensed or licensee; login, log in, logged
    in, sign in, signed in, account or password; register as above; membership, paid-up,
    premium or "in good standing"; and the words of a sale and its buyers: purchase,
    purchased, purchasing or purchases, buy, buys, bought or buying, a seat or seats,
    clients, customers and a package. "Pay" and "paying" before attention (close,
    particular or special attention) are no payment, and "account" before "for" is no
    account, the verb, unless a, an, the, one, your, our, their, each, every or per
    stands right before it, when it is the noun and restricts ("… to member institutions
    with an account for the Ferrum Pro portal"; "…, each with their account for Ferrum
    Pro"). What only these narrow is a **licence conflict**, held (`licence_conflict`),
    never a subscriber's line: "… to member institutions, only", "… to member
    institutions which subscribe to Ferrum Pro", "… in good standing", "… upon payment of
    the annual fee", "… under their Ferrum Pro licence", "… which have purchased a Ferrum
    Pro seat", "members of the public, who are Ferrum Pro clients".

  With none of these, the exclusion stands. So "available free of charge to all member
  countries, which use it to plan their budgets", "to member states that request it",
  "to members of the public who wish to obtain a copy", "member countries, which account
  for 80% of world output", "…, which pay close attention to its forecasts" and "to member
  countries under a Creative Commons licence" refuse nothing. **A negated word restricts
  nothing**, and the negation must stand right beside it: "no", "not", "without" or
  "never" right before the phrase or its last word, with at most one of a, an, any or
  the between ("not logged in", "with no login"); "or not", "not required", "not needed"
  or "optional" right after it, a comma allowed; or the word as the verb of "whether or
  not they (you, it) …". So "with no login required", "registered or not", "without
  registration", "with login optional" and "whether or not they subscribe" restrict
  nothing, while "member institutions, not individuals, subscribing to Ferrum Pro" and
  "… without delay that subscribe" are narrowed. **A list is not a clause**:
  "registered" before another noun ("members of the public, registered charities and
  schools") narrows nothing. And **the public alone is everyone**: "members of the public"
  is narrowed by none of only, alone, exclusively or solely anywhere in its clause, and
  the four narrow nothing straight after "the public" or "the general public", so "free
  to download for members of the public only" and "to all members and the public only"
  refuse nothing. Round seven's reading takes that in every phrasing; for the restricting
  words read since, it holds only where "public" is in lower case after "the", "the
  general" or "members of the", and never when a restricting word follows later in the
  clause, so "member institutions listed as Ferrum Public only" and "members of the Public
  only" are licence conflicts, and on a page "members and the public only after they
  subscribe" is a doubt. The conflict is read only where the copy's pages carry no
  marker, so it never outranks a buyer's stamp.

  **A marker that names no buyer, with a line beside it saying that this copy is open
  or free, is a licence conflict, and is held** (`licence_conflict`). So is such a
  marker with a free phrase in its own clause ("Single-user licence, published free of
  charge"). A stamp and a release that contradict each other are a question for a
  person. A marker with no such line refuses the copy. Only a statement whose subject
  is this report or copy counts as that line, and only these:
  - **a named open licence**, which is also E2: "this report" (or copy, publication,
    document, study, edition, work) "is" or "has been" licensed, published, released,
    made available, distributed, available or issued "under" (or "under the terms of")
    Creative Commons in any form (CC BY, CC BY-SA, CC BY-NC, CC BY-ND, CC0, "CC zero",
    "a Creative Commons Attribution licence"), with any version, or the Open Government
    Licence (OGL); "this report is in", or "has been placed in", "released into" or
    "dedicated to", "the public domain"; and "Licensed to: the public, under" such a
    licence;
  - **a free or open line with no named licence**, which is no E2: "this report is free
    of charge", "free to download", "free to read" or "freely available", where none of
    them is followed by "to", "for", "with", "only", "by" or "on" an audience other than
    all, everyone or the public; "this report is free", where its clause ends there;
    "this report is released under an open licence"; and a marker whose whole object is
    the public ("Licensed to: the public.").

  "Free to Ferrum Pro subscribers", "free for clients" and "free with an annual
  membership" are a sale's terms. "Complimentary copy" says whom a copy was given to,
  not that it is free to all, and is no open release. A line that names a source,
  data, statistics, a figure, a table, a chart or a note, or a photo, a photograph, an
  image, a picture, an illustration or a credit, never counts, whatever licence it
  quotes ("Cover photo: … This work is licensed under CC BY-SA 4.0" is the photo's
  licence). **A credit owns only its own sentences**: on a line that opens with a
  photo's, an image's or the cover's credit, the credit owns the text up to the first
  sentence whose subject is this report, publication, document, paper or study, and
  that sentence is read as any line is. So "Cover photo: Reuters. This report is
  licensed under CC BY 4.0." is the report's own release, while "This work …" after a
  credit is still the photo's. The rest of such a line is the document's, unless it
  attributes something else too, when the credit owns the whole line; any other line
  that attributes anything is owned whole. Nor does an open phrase whose subject is something else ("freely
  available at imf.org", "Open access to the Jebel Ali port", "published free of
  charge" with no subject). So "Not for resale. Free to download from our website." is
  a licensed copy, and refused, because nothing in it says that this copy is free.
  "This publication is licensed to the public under CC BY" names neither a buyer nor
  this copy's release, and is held. **A named open licence with no marker anywhere on
  those pages is E2**, the file's own open release. A free line alone is no E2: the
  report is filed only when a clean page vouches for it (E1), and is otherwise held. **A
  licensed copy walls its own file and nothing else**, by its addresses and its
  SHA-256, the bytes at any address and on any domain. It builds no title-stem wall, so
  it refuses no other edition and no other report, and it withdraws only a library
  entry with the same bytes.

**A doubt is not a wall, but it stops a page vouching for a free release.** Each of
these sells nothing in words, so it walls nothing. A page that carries one is no E1,
and the report it stands in front of is held (`doubt_on_page`):

- an **offer** of a sample, a preview, an excerpt or an extract, read only on what a
  link or a button says ("Download a free sample", "Request a sample", "Sample pages",
  "Preview the report"). Said in a sentence it is narrative, and offers nothing ("An
  excerpt from the report appeared in the Gulf Times");
- "request a copy", "request access" or "request the report";
- a form, or wording, that asks for an email address or details before the report:
  "fill in the form to download", "enter your email to receive the report", or a form
  with an email field whose own label, submit text or heading names getting the report
  ("Download", "Get the report", "Send me the report"). A form's heading is found by
  walking up through its ancestors: the last heading inside the nearest ancestor that
  holds one before the form, stopping after the first sectioning element (section,
  article, aside, nav, header, footer, main). A walk that reaches the body (or a page
  with no body) with no sectioning element on the way takes the last heading closed
  before the form, in document order. So a gate wrapped in a `<div>` inside the section
  headed "Download the full report" is labelled by it, and so is an email form standing
  straight under the body below "Get the full report"; a footer's newsletter box takes
  no heading from above the footer, because the footer is the stop. A newsletter, "Sign
  up", "Subscribe" or "Contact us" form is none, and nor is a form under an earlier
  section's heading;
- **members' or subscribers' access**: "for members only", "available to our members"
  or subscribers, "members can download", "subscription required", "member access";
  "log in", "sign in", "create an account", "register" or "join" within eight words
  of "to download", "to access", "to read" or "to view"; "exclusive to" a named group
  of subscribers, members or clients ("Exclusive to Ferrum Pro subscribers");
  "Members:" or "Subscribers:" over a download or an access. "Members only",
  "subscribers only", "available to members" and, with nothing between, "log in to
  download", "sign in to read" or "register to access" are walls already, and a wall
  beats a doubt. "Available to members and the public" is no doubt, unless the public
  is a sector's, a service's, an authority's or a body's, or a subscription narrows it:
  narrowed by round seven's words it is a wall, and by a restricting word read since, a
  doubt (above). So are the file's other exclusions on a page, members of the public and
  member countries among them, read the same two ways, and so is such an exclusion a
  sale's terms narrow ("… to members and non-members for a fee") (above);
- **a title's words that are a shop's too**, "Purchase Report", "Purchase Study" or
  "Purchase Publication" anywhere but as a link's or a button's whole text, where they
  wall (above): "Our 2026 Car Purchase Study is free to download"; an insurer's
  "Premium Report", "Premium Study", "Premium Studies" or "Premium Survey", with an
  insurer's word within three words before it (insurance, insurer(s), written, gross,
  net, earned, ceded, retained, reinsurance, takaful, GWP, motor, medical, life, health,
  property or marine): "Gulf Insurance Premium Report 2026", "Our Motor Premium Report
  covers 40 insurers", "Gross Written Premium Report", "Motor Insurance Premium Study
  2026"; and any such title that a free phrase for everyone stands beside in its own
  clause, read with the free phrase's clause and audience below ("free of charge", "at no
  cost", "free to download", "free to read", "freely available", or "free" ending its
  clause): "Our annual premium report is free to download". Round one's "Premium report"
  wall stands everywhere else ("Premium report. Purchase to download.", "Our Premium
  Report is available to subscribers");
- **the plain words of a sale, with no amount**: buy, order or purchase, then
  optionally "now", then up to three words, none of them to, of, for, in, on, at, by,
  from, with, and, or, than, as, is, are, was or were, then a report, a PDF, a copy or
  copies, a study, an
  edition, a publication, an e-book or "a print copy" ("Buy the report", "Order your
  copy", "Buy the PDF", "To purchase a copy, contact sales"); contact us, sales or our
  sales team, up to three words, then to buy, purchase, order, access or obtain ("Contact
  our sales team today to obtain it"); become a or an, up to three words, a subscriber, a
  member, a client or a customer, up to three words, then to access, read, download, view
  or get ("Become a Ferrum Pro member to read the full report"); sign up (sign-up,
  signup), register, log in or subscribe, up to three words, then to download, access,
  read, view or get the (full) report, study or PDF ("Subscribe today to read the full
  report", "Sign up now to download the report"); "(the) (full) report" or study "(is)
  available (only) to" members, subscribers, clients or customers within six words
  ("Full report available to Ferrum Pro members"); "included in your", up to three
  words, then a subscription, a membership or a plan ("The full report is included in
  your Ferrum Pro subscription"); "buy access to"; and "reserved for (our) members",
  subscribers, clients or customers. "In order to report emissions" orders no report.
  **Neither a print copy alone nor a copy said to be free is such a doubt**: a match
  whose object is "a print copy", in a sentence that names no PDF, digital, electronic,
  e-copy, online or download one, sells paper and ties no PDF to a sale ("Order a print
  copy"); a match that reaches a copy or copies through its gap words with a print,
  printed, hard, paper or bound word among them, or the contact form's copy after its
  verb, sells paper, in a sentence that names no digital copy or names each one only as
  free: "free" right before it ("the free PDF"), a free phrase for everyone after it in
  its own clause ("the PDF free of charge"), or a download whose object, within three
  words, is so named ("download the PDF for free"). So "Order a hard copy", "Contact us to
  order printed copies" and "Download the free PDF or order a printed copy from our
  bookshop" sell paper, while "Buy a printed copy of the report and the PDF", "Purchase a
  printed copy, PDF included", "Buy a hard copy with PDF access", "Buy your
  print-and-digital copy", "Download the PDF or order a printed copy" and "Read online,
  download the PDF or order a hard copy" are doubts, a digital copy beside the paper
  being sold with it as readily. And a match that "free of charge", "at no cost", "at no
  charge", "for free" or "without charge" stands beside in its own clause, or that has
  "free" right before its object, says the copy is free to everyone ("Order your copy
  free of charge", "Order your free copy", "The report is available to all customers free
  of charge"). The clause ends at a comma, a semicolon, a colon, a dash, a bracket, "or",
  "and", "with" or "plus", and the phrase frees nothing when an audience or a condition
  follows it: to, for, with, only, by or on anyone but all, everyone or the public, or
  if, as, when, once, provided, subject to, upon, after or while. A free phrase in another
  clause, or free to an audience or on a condition, frees nothing: "Buy the report, or
  download the executive summary for free", "Purchase the report and receive the data
  annex free of charge", "Order your copy of the report with shipping at no cost", "Buy
  the report (summary free of charge)", "Purchase a copy, free of charge to subscribers",
  "Buy the report free of charge if you subscribe to Ferrum Pro", "Order your copy free of
  charge as a Ferrum Pro member" and "Order your copy free of charge with a Ferrum Pro
  subscription" are doubts. "Free shipping" frees nothing, "Order a print copy or the PDF"
  and the inline links "Download PDF | Order a print copy" are still doubts, and a print
  copy's price is still a doubt by the amount's fourth rule ("Order a print copy for USD
  45"). "Get your copy
  (now)" is not read, because free pages say it as often (*What this does not do*). The
  wall forms are unchanged: "Buy the full report", "Buy this report" and "Buy report"
  still wall;
- **a price given only on asking**: "contact us for pricing", "request a quote";
- **any other currency amount**, the fourth rule above: one that no market's unit or
  scale explains and that no sale form puts on sale, a market's price printed without
  its unit among them ("This report costs USD 4,950", "Steel prices: USD 640",
  "Membership fee: USD 500", "Tickets for $95", "Order a print copy for USD 45", "The
  iron ore price averaged USD 105 in 2025"), a zero outside a shop's furniture
  ("Member price: USD 0.00", "Member price USD 0"), one of the IMF list's codes beside a
  bare number of one or two digits ("The price of RON 95 petrol", "Edition: COP 28
  special"), a Gulf code before a bare one- or two-digit number under any form but a
  strict one, or under none ("The price is KD 75", "Download the full report for KD
  75", `<dd>BD 95</dd>`, "Price KD 75", `<p class="price">RM 95</p>`), a currency word
  before a bare small number or a year, or the postcode, under any form or beside a sale
  word ("The price of Euro 95 petrol", "Edition: Euro 2024 special", "Order books for
  Euro 6 trucks rose 20%", "The Euro 2024 edition"), and a Gulf code with stops or a
  hyphen ("S.R. 75", "KD-75").

**Page furniture is no doubt.** A bare link to a cart or a basket ("Cart (0)",
`/basket`), a "Client access" link, "research for clients", a report's table of
contents and a path that only contains a till's word (`/sectors/payments`,
`/cartography/`) are what free publishers' pages carry, and hold nothing. A link that
puts something in a cart is a sale (above).

**A file that says it is a sample of a paid report is held** (`sample_of_paid`), when
anywhere in it it calls itself a sample, a preview, an excerpt or a teaser, or points
to buying the full report ("to purchase the full report", "the full report is
available to subscribers"). The same wording on its cover or in its opening pages
already ends it as `not_full_report` (Decision 3), which files nothing and holds
nothing.

**A wall covers only the reports its page sells.** Generic shop wording on a host's
root or on a catalogue page walls no report by itself. A wall met on a page covers a
report on the same registrable domain when one of these holds:

- **The report's own address is walled.** A request for the report's file was
  answered by the selling page (a redirect), or by HTTP 402. A 402 also walls the
  title its address spells.
- **(b) the page is that one report's page.** It links the report's address, and no
  other report file. A host's root is read the same way: a home page with selling
  wording that links exactly one report file walls that file. A root, or any page,
  that links two report files or more walls none of them by (b), because a publisher
  links its free reports from its home page as a matter of course. A page that is
  not the root then holds them by (c), below.
- **(a) the page names it.** The page's own `<title>` or `<h1>` stem and **any of the
  stems the report is known by** name one report (below). A title counts whole, and
  so does each part of it of three words or more, split at a separator such as " — "
  or " | ". Neither counts when it is only the publisher's own name. So "Global Steel
  Market Outlook 2026 — Ferrum Research" names "global steel market outlook". The
  page's link texts and its own address name no report.

**(c) A selling page that links a report among other report files holds it, and never
refuses it.** The page is not the host's root, and it links the report's exact address
among two report files or more. That does not wall the report, because a catalogue
lists free reports beside paid ones. It holds it (`selling_page_links_it`), and holds
an active library entry at that address too (Decision 6). The address is compared both
strictly and as a wall compares it, so a link written another way still holds the
report. A root's links hold nothing by (c), for the reason (b) gives.

**A report is known by all its title stems.** They are the stem of its title line
(Decision 4 says how that line is chosen); the stem of every other cover line that
reads as a title and is neither an imprint line nor the publisher's name by its host's
words, with a series banner in capitals, an organisation's name and a publisher
printed otherwise than its domain all included, because a stem only widens what a wall
covers; the stem of the PDF's own `/Title` (unless it names a tool or a file,
"Microsoft Word - …"); and the stems its addresses spell. Every wall check uses every
stem known at that point. Before a candidate is sent anything, that is the stem its
address spells. Once it is downloaded, it is the whole set: after confirmation, at
filing, in the landing check, and at withdrawal, where a library entry keeps the set
(`stems`). Any match covers. The other way round, when a page is judged to **name**
the report (Decision 4), a stem made only of the publisher's own words names nothing:
otherwise every page whose title ends in the publisher's name would name the report.

**A wall compares addresses leniently, and E1 compares them strictly.** Before a wall
compares two addresses, each has its scheme and host put in lower case, `http` and
`https` read as one, and a leading `www.` dropped. Its default port, its fragment, its
**query** and a trailing slash are dropped, its path is percent-decoded, its dot
segments are resolved and its case is folded. So a shop linking
`GSO-2026.pdf?ref=shop` walls the `gso-2026.pdf` the search listed. A
`download.php?id=1` wall covers `?id=2` too, which fails closed. E1 compares the other
way. The path's case is kept, and so is every query parameter except the ones that only
track a visit (`utm_*`, `gclid`, `fbclid`, `mc_cid`, `mc_eid`, `_hsenc`, `_hsmi`,
`_ga`) and, on an address whose path ends in `.pdf` or `.docx`, a cache-busting one
(`v`, `ver`, `version`, `cb`, `ts`, `t` or `_`) when it is the only parameter left and
its value is a cache-buster's: all digits, a hex string of six characters or more, or
a date with an optional time ("20261030", "2026-10-30", "1730246400"), but never a
four-digit year from 1900 to 2100, which names an edition. Any other value names a file,
so `?version=summary` and `?version=full` are two files, and so are `?version=2025` and
`?version=2026`.
Only unreserved characters are percent-decoded. `http` and `https` are one, and only
the host's case, a leading `www.`, the default port, the fragment and a trailing slash
are dropped. So `gso-2026.pdf?v=3` and `gso-2026.pdf?utm_source=mail` are the file
`gso-2026.pdf`, while `download.php?id=1&v=3` keeps both its parameters. **The page may
stand on any host of the report's registrable domain, but the address it links must be
the downloaded file's own host and path**, or the address the file answered at after a
redirect. A public page linking `ferrum-research.example/files/x.pdf` vouches for
nothing at `members.ferrum-research.example/files/x.pdf`, and a page that links the
file at its CDN's address vouches for the file downloaded there. So a clean page vouches
only for the file it links. The lenient form is never used for E1. A file is fetched at
most once per address per lookup, by the strict form. A page that reaches the same file
a second way is read for that one download, and may vouch for it.

**Only (a) is narrowed by a year, and only by one plain year.** A walled address and
(b) cover the report whatever years the page names. A report covered by (a) alone is
not covered when the page's title and heading name exactly one year, as a plain year,
and the report is of exactly one other year. None of these names one period:

- a range ("2025–2030", "2025 to 2030", "2024/25");
- a horizon ("to 2030", "through 2030", "until", "by 2030");
- a forecast phrasing ("forecast for 2026", Decision 3);
- a date, a month and its year ("Global Steel Outlook | December 2025", "2025-12");
- a programme's name, a capitalised word before the year that is no report's word
  ("Vision 2030", "Agenda 2030", but "Outlook 2026" is a plain year);
- a year in a "published", "updated", "released" or "issued" phrase.

A page that says any of them, like a page that names no year, covers every period.
When in doubt, it covers. Before a download, a report's period is the years its
address spells, with upload folders (`/2025/10/`, `/2025/`) left out. Once it is
downloaded, the period is the years its cover's title prints, and nothing else: never
its address, never its publication year. So an outlook titled 2026 but published the
October before is still the 2026 edition. A page selling "Global Steel Outlook 2026" by
name, and naming no other year, does not wall the free 2025 edition, unless it links
that edition as its one report file. And a cover that prints no year is covered by a
page selling it by name, whatever year that page names. The host's root is still read
for its terms, and its selling wording walls what it names and the one report file it
links.

**A landing page whose wording sells is followed to no file it links.** Not the
report, not a sample, nothing: every candidate the search reached through that page is
skipped `paywalled`. Before a download, all that is known of a link is its address,
and a page that sells a report by name can link its full report at an address that
spells no title. So (a) and (b) decide only whether a report reached some **other**
way is covered: one the search linked directly, with the host's root read in front of
it, or one met through another page.

**Two stems name one report** when they are equal; or when the shorter, of two words
or more, sits inside the longer as a phrase; or when, in any order, every word of
the shorter, of three words or more, is in the longer, and the longer adds one word
at most. So "Global Steel Outlook" and "Global Steel Market Outlook" are one report,
and "Steel Outlook" and "Steel Market Outlook" are not. One word is too little to
claim a report by. The publisher's other reports are judged on their own.

A paywall is a judgement on a page's wording about **one report**, not the site's
refusal of a request. So it is the skip reason `paywalled`, and it writes **no
barrier record**. It is kept in the library's own memory instead, as a
`PaywallRecord` (table `industry_paywalls`). That record holds the publisher's
registrable domain, where the wall was met, the quoted words, and what the wall
covers by the rule above: the addresses walled themselves (`urls`), the stems the
page's title and heading name (`stems`), the one report file it sells (`sold`), the
years it names (`years`), the one plain year that narrows (a) when it names exactly
one (`period`), every report file it links, which holds and never refuses by (c)
(`files`), for a licensed copy its bytes (`sha256`), and every set of bytes a lookup
downloaded and refused under it, whatever its kind (`refused_sha256`), which the record
then covers at any address and on any domain (Decision 6). The startup sweep keeps a
licensed copy's record of its own, met by no lookup (Decision 10). One written before
`refused_sha256` existed covers no bytes that way. One written before `files`
existed holds nothing by (c). A record an earlier
build kept is read with the cover that build gave it, which is broader, and so fails
closed until its window ends. One written before `period` existed narrows nothing by
year. One written before `sold`, `years` and `sha256` existed, by round one, holds
in `urls` every report file its page linked and in `stems` the stems of its link texts
and their addresses beside its title's, and a licensed copy's record holds the copy's
title stem with no bytes, so it may refuse or
withdraw a free report its page did not sell, or another edition of a licensed copy.
The record is kept for one terms
re-read window (`CAM_RETRIEVAL_TERMS_REREAD_DAYS`), because the wording is read
again as a publisher's terms are. Only industry lookups, and the approve route's check
(Decision 10), read it. The paywall reading
sits in `industry.py` rather than in the fetcher, so the entity path reads pages
exactly as it did.

> **Corrected after review.** The first version read the paywall only on a landing
> page, and on an HTML answer to the file request. For a file the search linked
> directly, the page read was the host's root, and the root was never checked. Every
> query says `filetype:pdf`, so a direct link is the normal case. The same "Purchase
> the full report now for $2,400" that the shipped test refused through the landing
> page was fetched and filed through the PDF's own address, under a receipt saying no
> paywall was met. The wording also missed the common forms of a sale. A
> members-only page selling its report at USD 4,950 was followed to the report, and
> the report was filed. The phrases above were added, and the lone word "checkout"
> was narrowed to the step of a sale ("proceed to checkout"), because "Checkout our
> latest insights" heads many free pages and the root is now read for a wall too.
> Reading the root catches a wall only where the root carries it. In the review's own
> case the wall sat on a landing page that the search never returned, and that case is
> closed only partly. The page is read first whenever a search of the lookup returns
> it (Decision 4). Its wall is remembered for later lookups. And the first lookup that
> meets it withdraws a copy already in the library (Decision 6). A report whose
> selling page no lookup has met is still read as a free release (*What this does not
> do*). Pinned by `test_the_common_wordings_of_a_paywall_are_read_as_one` and
> `test_a_members_only_page_selling_its_report_is_not_followed_to_it`;
> `test_lone_words_of_a_paywall_are_not_one` is the control.

> **Corrected after review.** A paid report whose own pages say it is somebody's
> licensed copy was filed as a free release when nothing in front of it carried the
> wall. The licensed-copy markers are now read on the report's first pages after
> download and before confirmation. Such a copy is skipped `paywalled`, and its
> receipt is `unconfirmed` with the `no_barrier` check failed, naming the marker.
> Pinned by `test_a_licensed_copy_reached_by_a_direct_link_is_paid_not_free` and
> `test_a_licensed_copy_marker_on_the_reports_first_pages_is_read`;
> `test_ordinary_report_sentences_are_not_licensed_copy_markers` is the control.

> **Corrected after review.** A paywall was raised as a `barrier_login` and written
> as an ordinary barrier record with a day's cool-down. The entity path honours every
> such record as the site refusing everyone. A company's shop page carrying "Add to
> cart", visited by an industry lookup, kept that company's own entity lookup from
> its annual report for a day, ending `barrier_login` with a reason saying the site
> had put up a barrier, which it had not. Under the ruling, a paywall is the skip
> reason `paywalled` and writes no barrier record. Real barriers (401, 403, 407,
> 429, 451, a human check, a block page, a login) are recorded and shared exactly as
> before. Dropping the barrier record alone would have let the next lookup fetch a
> report through its direct link the day after its paywall was seen, which is why the
> `PaywallRecord` was added. Pinned by
> `test_an_add_to_cart_page_does_not_keep_a_company_from_its_own_entity_lookup` and
> `test_a_paywall_is_remembered_by_the_library_and_not_as_a_barrier`.
> `test_a_paywall_is_never_got_past_and_is_not_a_barrier` (formerly *…is a
> barrier…*) and `test_payment_required_is_a_paywall` were rewritten to the ruling.
> In the SPA, *card (I-F10): a paywalled report is told as a paid report, not filed,
> and not as a barrier the site put up*; the industry card's login wording no longer
> speaks of paywalls.

> **Corrected after review (round 2), J-N3.** Round one read the host's root for a
> wall when the search linked a file directly. A wall on any page covered every
> report file the page linked, and every stem of its title, its heading, its link
> texts and their addresses. So shop wording on a root ("Premium report: Steel Price
> Forecast 2027. Buy now.") refused every free report on that host linked directly.
> It also withdrew the free reports the root linked from the library, each with a
> note calling it a paid report, and the wall was remembered for a terms re-read
> window. A wall now covers only what its page sells, by (a), (b) or a walled
> address, in the period the page names, and a withdrawal uses exactly the same rule
> (Decision 6). The build reads the ruling in three places. (b) is not applied to a
> host's root: the review's root linked exactly one report file, the free outlook,
> and (b) read literally still withdrew it. A landing page with shop wording is
> followed to a report its wall does not cover, where round one never followed such
> a page, because otherwise the wall would still refuse a report its page does not
> sell. And a report is no longer covered just because the landing page it came
> through is walled; that page is judged by (a) and (b) like any other. Pinned by
> `test_shop_wording_on_the_hosts_root_walls_no_report_linked_directly`, a test that
> the root withdrew no free report from the library, and
> `test_a_sold_edition_does_not_wall_or_withdraw_the_free_edition_before_it`.
> `test_a_selling_page_that_names_the_report_walls_it` (a),
> `test_a_selling_page_that_links_one_report_file_walls_that_file` (b) and
> `test_a_selling_page_that_names_no_year_covers_every_edition` are the controls.
> `test_a_paywall_is_never_got_past_and_is_not_a_barrier` was updated to the ruling:
> the report's address is now the wall's `sold` file, not one of its `urls`.
> *Round three reversed the first two of those readings, because each let a sold
> report through (K-M1 and K-H1, below), and narrowed the period to (a) and to one
> plain year (K-H2). The withdrawal test is now
> `test_shop_wording_on_a_root_linking_one_report_withdraws_that_report`, inverted
> back: its root links the free outlook as its one report file, and the outlook is
> withdrawn. The sold-edition test's selling page no longer links last year's edition
> as its one file, because (b) now covers that file whatever the years.*

> **Corrected after review (round 2), J-N2.** A page selling "Global Steel Market
> Outlook 2026" was met in the same lookup as a file whose cover reads "Global Steel
> Outlook 2026". The shorter stem is not a phrase inside the longer one, so the wall
> did not cover the file, and the file was filed. Stems one word apart, of three words
> or more, now name one report, in any word order. Pinned by
> `test_stems_one_word_apart_name_one_report` (its False cases are the controls:
> two words apart, two-word stems, one word, another metal) and, end to end,
> `test_a_wall_covers_the_report_whose_title_is_one_word_shorter`. The same publisher
> selling on one registrable domain and serving the file from another is still two
> publishers to the wall, a residual the ruling keeps (*What this does not do*).

> **Corrected after review (round 2), J-N4.** "This copy is licensed under a Creative
> Commons licence", "Complimentary copy, not for resale", "prepared for the exclusive
> use of the Ministry ... published free of charge" and "Licensed to: the public,
> under CC BY" each read as a licensed-copy marker, and refused the free report they
> were printed in. Worse, the copy's wall was matched by title stem, so a CC-BY 2026
> edition withdrew the free 2025 edition already in the library. An open or free line
> now outranks a marker, and a licensed copy walls its own file alone, withdrawing
> only an entry of its own bytes. The build also reads "licensed to: everyone" and
> "licensed to: all" as open lines. Pinned by
> `test_an_open_or_free_line_beside_a_marker_is_not_a_licensed_copy` (the review's
> four lines and three more) and
> `test_an_open_licence_edition_is_filed_and_withdraws_no_earlier_edition` and
> `test_a_licensed_copy_refuses_its_own_file_and_withdraws_no_other_edition`, end to
> end. `test_a_marker_with_no_open_or_free_line_is_still_a_licensed_copy` and
> `test_a_licensed_copy_withdraws_the_library_entry_of_its_own_bytes` are the
> controls, beside round one's
> `test_ordinary_report_sentences_are_not_licensed_copy_markers`.
> *Round three narrowed the open line to a statement about this copy (K-H3, below).
> Of the seven lines this note's first test held, four still read as free and stay
> in it; the Ministry line and two more now read as licensed copies, a residual
> recorded in* What this does not do. *Round four no longer lets an open line outrank
> a marker. A marker with this copy's open line beside it is a licence conflict, and
> is held. "Complimentary copy, not for resale" is a licensed copy again, and refused,
> because a complimentary copy says whom it was given to (F6). The Ministry line is
> held, as a conflict. The lines that say this copy is open with no marker on the
> page are E2, and are filed.* *Round five narrows E2 to a named open licence (N-M2,
> below), so of those lines only the two that name Creative Commons still file on their
> own. Round six refuses the Ministry line, because it names its user (P-O5, below).*

> **Corrected after review (round 3), K-H1.** Round two followed a landing page with
> selling wording to the report file it linked whenever the page's wall did not cover
> that file. Before a download, all a wall can judge a link by is its address. A page
> selling "Global Steel Outlook 2026" by name, linking a free sample and the full
> report at `/dl/4471.pdf`, had the full report requested, and refused only after
> download. With the shop's own wording of the title ("Steel Market Report 2026 |
> Buy | Ferrum"), the report was fetched and filed, and its landing check read that
> same page and counted it as selling another report. Round one had never asked for
> the file. A landing page with selling wording is now followed to no file it links,
> and every candidate reached through it is skipped `paywalled`; (a) and (b) judge
> only a report reached some other way. This reverses the second of round two's
> readings in J-N3, above, and it fails closed: a free report reached only through a
> page that sells something else is refused too, and the analyst uploads it by hand.
> What the ruling leaves as it was: a file the search links **directly** is judged
> before its download by its address alone. When a selling page met in the lookup
> links two files or more, the file among them, and names the report by a title its
> address does not spell, the file is downloaded, then refused by its cover's title
> and not filed. Pinned by
> `test_a_page_whose_wording_sells_is_never_followed_to_any_file_it_links` (the
> review's three probes inverted: no request is sent for any file the page links).
> *Round four closed what this note left: when the cover's title does not name the
> page's report, the file that page links among others is held by (c) (F2, below),
> and is never filed past it.*

> **Corrected after review (round 3), K-H2.** Round two read the period before (b).
> A page that linked exactly one file, `/files/global-steel-outlook-2026.pdf`, and
> was titled "Global Steel Outlook to 2030" or "… 2025–2030", named years the 2026
> report is not of, so its wall covered nothing, and the report was fetched and
> filed. Round one had not fetched it. A walled address and (b) now cover the report
> whatever years the page names. Only (a) is narrowed, and only by exactly one plain
> year (`plain_period`, kept as the wall's `period`, a new `PaywallRecord` column
> added at startup): a range, a horizon or a forecast phrasing names every period.
> The build reads the ruling in one place: a record written before `period` existed
> covers every period until it runs out, which fails closed. Pinned by
> `test_a_page_selling_its_one_report_file_covers_it_whatever_years_it_names` (the
> horizon and the range of the review's probes, and a plain other year) and
> `test_a_page_naming_a_range_or_a_horizon_covers_the_report_it_names_in_any_year`.
> Round two's `test_a_sold_edition_does_not_wall_or_withdraw_the_free_edition_before_it`
> is kept for the plain year, with its selling page no longer linking last year's
> edition as its only file: with (b) first, that link would withdraw the free edition.

> **Corrected after review (round 3), K-H3.** Round two read any open or free phrase
> in the first 12,000 characters as outranking a licensed-copy marker, as its ruling
> said to. On a paid copy stamped "Licensed to: Gulf Commercial Bank PJSC.
> Single-user licence.", each of these cancelled the stamp: a "Source: World Bank WDI,
> licensed under CC BY 4.0" note, "freely available at imf.org", "licensed under the
> Open Government Licence", and "Open access to the Jebel Ali port". A buyer-stamped
> copy linked directly, with no selling page indexed, the one case where the stamp is
> the only defence, was filed. Round one had refused all of them. An open line now
> counts only when its subject is this copy (Decision 1), never on a source, data,
> statistics, figure, table, chart or note line, and a marker naming a buyer wins over
> any open line. The build reads the ruling in three places, each failing closed. It
> inverts three of round two's free lines, not one: beside the Ministry line, "Free
> to download from our website" has no this-copy subject, and "For the exclusive use
> of members; freely available to all under CC0" names its users after a marker. It
> reads a buyer in the "purchased by: <name>" and "exclusive use of <name>" forms too.
> And "this report is free from …", or free "of" anything but charge, is no free
> line, and "Licensed to: all members" is no open one. Pinned by
> `test_an_open_line_about_something_else_leaves_a_licensed_copy_standing` (the
> review's four probes and two more), `test_a_named_buyer_wins_over_an_open_line_about_the_copy`
> and, end to end, `test_a_buyer_stamped_copy_citing_a_cc_by_source_is_refused`.
> `test_a_free_line_with_no_this_copy_subject_leaves_the_marker_standing` holds the
> three inverted lines, with a comment saying why.
> `test_an_open_or_free_line_beside_a_marker_is_not_a_licensed_copy` keeps the
> ruling's controls: "This copy is licensed under a Creative Commons …",
> "Complimentary copy, not for resale", "Licensed to: the public, under CC BY" and
> "Licensed to: everyone. Open access."
> *Round four replaced "a named buyer wins, else the open line wins" with the outcome
> lattice. A named buyer still refuses. A marker with an open line beside it, and no
> buyer named, is now a licence conflict, and is held rather than filed. The Ministry
> line left `test_a_free_line_with_no_this_copy_subject_leaves_the_marker_standing`
> for `test_a_marker_and_a_free_phrase_in_its_own_clause_are_a_licence_conflict`,
> because it is held now. "Complimentary copy, not for resale" left the controls,
> because F6 refuses it. Each move carries a comment in the test file.* *Round six
> refuses the Ministry line again, as a copy that names its user
> (`test_the_ministrys_prepared_for_line_is_a_buyers_copy`, P-O5), and the two
> conflict tests now hold "Single-user licence, published free of charge." instead.*

> **Corrected after review (round 3), K-M1.** Round two applied (b) to no host's
> root. A home page reading "Global Steel Outlook 2026. Single-user licence USD 4,950.
> Buy now", linking that report's PDF, did not wall the PDF the search linked
> directly, and it was filed. Round one had refused it. A root is now read as any page
> is: with selling wording and exactly one report file linked, it walls that file. A
> root linking two report files or more walls none of them by (b), and walls by (a)
> only. This reverses the first of round two's readings in J-N3, above, and fails
> closed: a shop root whose one linked report is free refuses and withdraws it, a
> residual recorded in *What this does not do*. Pinned by
> `test_a_root_that_sells_its_one_linked_report_walls_it` (the review's probe
> inverted) and `test_shop_wording_on_a_root_linking_one_report_withdraws_that_report`
> (round two's withdrawal test, inverted back, with a comment saying why).
> `test_a_shop_root_linking_three_free_reports_walls_none_of_them` is the control:
> all three are filed. The review's round-two refusal probe still fails, because the
> report it links directly is not the root's one report file, so (b) does not reach
> it.

> **Corrected after review (round 3), L3.** (b) needed the exact address string. A
> shop linking its report at `www.<host>` did not cover the file the search listed at
> the bare host. Every address is now written one way before any wall compares it
> (Decision 1). The build also reads `http` and `https` as one, beyond the ruling's
> list. Pinned by `test_a_wall_reads_one_address_however_it_is_written` (upper case,
> the default port, a fragment, `http` with `www.`) and, end to end,
> `test_a_shop_linking_the_report_at_the_www_host_covers_the_file_listed_at_the_bare_host`.
> *Round four split this rule in two: a wall now also drops the query, decodes the
> path and folds its case, and E1 compares strictly (L3, below).*

> **Corrected after review (round 4), F2.** (b) needed the selling page to link
> exactly one report file. A page that sold "Global Steel Outlook 2026" in its body,
> under a variant title ("Global Steel Industry Outlook Report 2026"), linked the
> report's exact address and one more file. Rule (a) missed the variant, and L1 read
> it as another report, so the file the search listed directly was fetched past the
> page and filed. It was fetched twice, once at each way the lookup reached it. A
> selling page that is not the root now holds a report whose exact address it links
> among two files or more, by (c). A catalogue that lists a free report beside a paid
> one therefore holds the free one, where round three refused it. And a file is
> fetched at most once per address per lookup. The build reads the ruling in one
> place, which fails closed: (c) matches an address strictly or as a wall does, not
> strictly alone. Pinned by
> `test_a_selling_page_linking_the_reports_exact_address_among_two_files_holds_it`
> (the review's two probes, `[both]` and `[file_only]`, inverted),
> `test_a_catalogue_listing_a_free_report_beside_a_paid_one_holds_the_free_report`,
> `test_an_active_entry_is_held_when_a_selling_page_links_it_among_other_files` and
> `test_a_file_is_fetched_once_per_lookup_and_the_page_reached_later_vouches_for_it`.

> **Corrected after review (round 4), F4.** "The public", "everyone" and "all" were
> read as no buyer by their opening words alone. So "Licensed to: The Public
> Investment Fund", "Licensed to: All Nippon Airways" and "Licensed to: Everyone at
> Gulf Commercial Bank PJSC" licensed the copy to nobody, the stamp cancelled itself,
> and a buyer's copy linked directly was filed. Those words are no buyer now only as
> the whole object of the marker, in the buyer rule and in the open line alike. The
> build reads the ruling in one place, which holds rather than files. Read literally,
> "This publication is licensed to the public under CC BY" would name a buyer, and
> round two's control expects no refusal there. It is now neither a buyer nor an open
> release, but a licence conflict, held. Round three read it as free. Pinned by
> `test_a_buyer_whose_name_begins_like_the_public_is_a_buyer`,
> `test_a_buyers_copy_linked_directly_is_refused_by_its_own_first_pages` (`[Public
> Investment Fund]`, end to end) and
> `test_the_public_under_an_open_licence_is_no_buyer_and_no_open_release`. The control
> was a test that the public as the whole object of a licence was still an open release.
> *Round five renamed it `test_the_public_as_the_whole_object_of_a_licence_is_no_buyer`:
> a licence to the whole public with no named open licence is no E2 any more (N-M2),
> only no buyer. Round five also took "you" out of the whole public (N-H1).*

> **Corrected after review (round 4), F6.** Round three accepted "is free" followed by
> anything but "of" or "from", as its ruling's own words allowed. So "This report is
> free to Ferrum Pro subscribers", "free for clients" and "free with an annual
> membership" each cancelled a marker, and a paid copy was filed end to end.
> "Complimentary copy for Gulf Commercial Bank PJSC", and a buyer's name in quotes,
> named no buyer. Only a release to everyone counts now (Decision 1). "Complimentary
> copy" is no open release, and "complimentary copy for" or "provided to" a name is a
> buyer's marker. The build reads the ruling more strictly than it is written, in
> three places, each refusing or holding. "Free of charge", "free to download" and
> "freely available" do not count either when followed by an audience other than
> everyone. "Distributed free" counts no longer. And a comma does not end the clause
> after "is free". Pinned by
> `test_a_free_line_to_an_audience_or_a_complimentary_copy_is_no_open_release`,
> `test_only_a_release_to_everyone_is_this_copys_open_release` (its "open" cases are
> the controls),
> `test_a_buyers_copy_linked_directly_is_refused_by_its_own_first_pages` (`[free for
> subscribers]`, `[complimentary for]`) and
> `test_a_reports_own_pages_read_as_a_licensed_copy_a_licence_conflict_or_an_open_release`,
> whose "Complimentary copy, not for resale." case was inverted to a licensed copy with
> a comment naming F6. *Round five keeps these lines as the free lines that make a
> licence conflict beside a marker, but none of them is E2 any more (N-M2), and a line
> tying the copy to an audience is a subscriber's line, which refuses it.*

> **Corrected after review (round 4), F7.** Three year forms read as one plain year:
> a release date ("Global Steel Outlook | December 2025"), a programme's name
> ("Vision 2030"), and a "published" phrase. Each narrowed the page's wall to that
> year, so the 2026 file was fetched past the page selling it, and was filed when the
> landing search did not return that page. On the report's side, a WordPress upload
> folder (`/2025/10/`) read as the report's period, so the file was fetched past a 2026
> wall and only then refused. And a cover printing no year was dated by its
> publication year, so the page selling "Global Steel Outlook 2026" did not withdraw
> the undated "Global Steel Outlook" already in the library, and the same lookup filed
> it into the new case. None of those forms is a plain year now. An upload folder is
> no period. Once a report is downloaded, its period is its cover's printed year
> alone, for filing, for withdrawal and for the approve route's check (Decision 10).
> The build reads the ruling more widely than it is written, in four places, each
> covering more. The address year is no fallback after a download either. A title
> taken from the file's name prints no year. A capitalised word before a year that
> is no report's word ("Steel 2026") is a programme's name. And on the wall's side,
> too, an upload folder in an address is no plain year. Pinned by
> `test_a_date_a_programmes_name_or_a_release_phrase_is_no_plain_year`,
> `test_an_upload_folder_in_the_address_is_not_the_reports_period`,
> `test_a_selling_page_dated_by_its_release_or_a_programme_covers_any_year`,
> `test_an_upload_folders_year_does_not_let_a_walled_report_be_fetched` and
> `test_an_undated_cover_filed_earlier_is_withdrawn_by_its_named_selling_page`.
> `test_a_reports_own_titled_year_is_still_a_plain_year` is the control.

> **Corrected after review (round 4), F8.** The sale reader read a page's rendered
> text alone. "Price | USD 4,950" across two table cells, `<input value="Add to
> cart">`, a checkout loaded in an iframe and a "Buy now" drawn as SVG text sold
> nothing to it, and nor did "Order now", "Buy report" or "Purchase: USD 4,950". Each
> page was no wall, and the report behind it was filed. The reader now reads the
> attributes, the SVG text, a frame's or a form's till, the new calls to action and a
> price with its currency (Decision 1). It feeds the walls and E1 alike, so a page
> that sells in any of these ways vouches for nothing. The doubt signals are new. The
> build reads the ruling more widely than it is written, in three places, each
> walling more. "Purchase" is a price word, which the review's "Purchase: USD 4,950"
> needs. A till's words are read in a frame's or a form's host as well as its path.
> And the currency list is longer. Pinned by
> `test_a_sale_the_text_reader_cannot_see_is_a_wall`,
> `test_the_calls_to_action_a_selling_page_was_read_past_with_are_walls`,
> `test_a_selling_page_the_text_reader_could_not_see_is_a_wall` (the review's six
> probes inverted, end to end),
> `test_an_offer_a_request_or_a_restricted_access_is_a_doubt_on_the_page`, a test
> that a link into a cart or a checkout was a doubt,
> `test_a_form_that_asks_for_an_email_before_the_download_is_a_doubt` and
> `test_an_offer_or_a_request_on_the_landing_page_holds_the_report_it_links`.
> `test_a_market_figure_is_no_price` and, end to end,
> `test_a_steel_reports_own_page_printing_a_market_price_files_it` are the controls the
> ruling asked for. `test_lone_words_of_a_paywall_are_not_one` lost its "A single-user
> licence is available on request." case, because F8 makes a licence tier offered by
> name a call to action. A sale drawn only by a script or only in an image is still
> unseen (*What this does not do*). *Round five made a bare cart link page furniture
> and a link that puts a report in a cart a sale (N-H7, below): the cart test is now
> `test_a_link_into_a_cart_or_a_checkout_is_never_a_doubt_on_the_page`, inverted. It
> also added sale and doubt forms (N-M3), round six replaced the price with its
> currency by the three rules for an amount (P-O2, below), and round seven reordered
> them, each read inside the amount's own sentence (Q-O1 and Q-C1, below).*

> **Corrected after review (round 4), L3.** A wall compared addresses with their
> query, their path's case and their escapes kept. A shop linking
> `gso-2026.pdf?ref=shop`, `GSO-2026.pdf` or `gso%2D2026.pdf` did not cover the
> `gso-2026.pdf` the search listed, and the report was filed. A wall now reads all of
> these as one address. E1 needs the opposite, so that a clean page can vouch only for
> the file it links. It compares strictly, and the lenient form is never used for it.
> The build reads the ruling in two places, each covering more. The lenient form
> resolves dot segments too. And an address that cannot be parsed is compared as its
> case-folded text. A `download.php?id=1` wall covers `?id=2`, which fails closed (*What
> this does not do*). Pinned by `test_a_wall_reads_an_address_written_another_way_as_its_own`,
> `test_a_shop_writing_the_reports_address_another_way_still_walls_it` (the review's
> three probes inverted), `test_the_strict_address_keeps_the_query_the_path_case_and_reserved_escapes`,
> `test_the_strict_address_tells_apart_what_a_wall_reads_as_one` and, end to end,
> `test_a_clean_page_vouches_only_for_the_exact_address_it_links` (its four filing
> cases are the controls). *Round five made the strict form read `http` and `https` as
> one and drop the tracking parameters (N-H7), round six drops a sole
> cache-busting parameter on a report file's address (P-C4) and compares the file's own
> host as well as its path (P-O3), and round seven drops it only with a cache-buster's
> value (Q-O4), all below.*

> **Corrected after review (round 5), N-H1.** This was a fail-open regression that
> round four brought in. "You" was read as the whole public beside "the public",
> "everyone" and "all", though F4 named only those three. So "Licensed to: You", "This
> copy is licensed to you, the purchaser, under the terms of your Ferrum Pro
> subscription" and "This copy is licensed to you - please do not share it" read as a
> licence to everyone: the stamp became the copy's own open release, and a purchaser's
> copy linked directly was filed on E2. Round three had refused it. "You" is no whole
> public now, and each of those lines is a licensed copy. The ruling also asked for every
> list round four had widened to be audited for entries no ruling named. Four were
> removed, each failing closed: "open access" as a free phrase in a marker's clause,
> "anyone" as the whole public, an "all" that is not the whole object, and a quote mark
> as the end of "the public". The removals are recorded as that test's cases; no record
> says whether the title-word and publisher-word lists were audited. Pinned by
> `test_a_copy_licensed_to_you_is_a_licensed_copy` (the review's three stamps and one
> more), `test_the_round_4_lists_widened_past_the_rulings_no_longer_cancel_a_marker`
> (the four removals) and, end to end,
> `test_a_copy_licensed_to_you_linked_directly_is_refused_as_a_licensed_copy`.

> **Corrected after review (round 5), N-M2.** E2 read any line saying this copy was free
> of charge, free to download or freely available, and a subscriber's copy says that
> too. "This report is free of charge as part of your Ferrum Pro subscription", "… free
> of charge, subject to an active … subscription", "… free to download from the members'
> area" and "… freely available within your organisation" each read as the copy's own
> open release, and the subscriber's copy was filed. E2 is now a named open licence
> only (above). A free line gives no E2, though beside a marker it still makes a licence
> conflict, held. A subscriber's line is a licensed-copy marker and refuses the copy,
> and a free report's newsletter lines are none. The build reads the ruling in two
> places beyond its words. One files more: E2 also takes "is distributed", "available"
> or "issued under", "has been … under" and "under the terms of" a named licence, "OGL"
> and "CC zero", and "placed in", "released into" or "dedicated to" the public domain.
> Each still needs a named open licence on the copy itself, and round six accepted them.
> The other fails closed: the startup sweep reads again every entry that was filed on E2
> alone, and holds one whose file no longer states a named licence (Decision 10). The
> E2 tests that filed on a free line were inverted to held, or given a named licence,
> each with a comment naming the ruling
> (`test_a_reports_own_pages_read_as_a_licensed_copy_a_licence_conflict_or_an_open_release`
> among them). Pinned by `test_only_a_named_open_licence_is_this_copys_open_release`,
> `test_a_subscribers_line_about_this_copy_is_a_licensed_copy` (the review's four
> lines), `test_a_free_line_beside_a_marker_is_still_a_licence_conflict` and, end to end,
> `test_a_copy_released_under_a_named_open_licence_is_filed_on_e2`,
> `test_a_copy_said_only_to_be_free_with_no_page_vouching_for_it_is_held`,
> `test_a_subscribers_copy_linked_directly_is_refused_by_its_own_line` and
> `test_startup_holds_an_entry_filed_on_a_line_that_is_no_longer_e2`.
> `test_a_free_reports_newsletter_lines_are_no_subscribers_copy` is the control the
> ruling asked for. *Round six found that reading "members" as an audience refused free
> lines about members of the public and member countries (P-C2 and C5, below), and
> round seven gave those exclusions back their "only" (Q-C4, below).*

> **Corrected after review (round 5), N-M3.** E1 is the absence of every sale and doubt
> form the reader knows, and the review showed pages that sold or restricted a report in
> forms it did not know: "Single User PDF - USD 4,950", "Price: 4,950 USD … Add to bag",
> "Report price from USD 4,950. Enquire about pricing.", "Available to our members.
> Members can download the full report below." and "Subscription required". Each page
> was clean, and the full file it linked was filed on E1. New sale forms are walls: a
> price word and a currency amount within six words in either order, or the amount
> first; an amount next to user, PDF, licence, edition, copy or seat; and "enquire about
> pricing", "enquire to buy", "request pricing" and "add to bag". New doubts hold the
> report: "available to (our) members or subscribers", "members or subscribers can
> download or access", "subscription required", "for members only", "member access",
> and "log in" or "sign in" to access, download or read. The build reads the ruling in
> one place beyond its words, which holds more: "to view" counts beside access,
> download and read. The bound this leaves on E1 is a LOW residual the ruling keeps
> (*What this does not do*). Pinned by `test_a_shops_other_ways_of_asking_are_walls`,
> `test_a_members_or_subscribers_access_is_a_doubt_on_the_page` and, end to end,
> `test_a_page_selling_by_a_price_form_the_reader_did_not_know_refuses_the_report` and
> `test_a_members_page_linking_its_full_file_holds_it` (the review's probes inverted).
> `test_a_market_figure_beside_a_price_word_is_still_no_price` keeps the steel-price
> controls and adds the ruling's two ("a market worth USD 4.9 billion in 2025", "capex
> of USD 2.1 bn"). *Round six replaced the six-word price window, which walled
> commodity prices, by the three rules for an amount (P-O2, below), and round seven
> reordered them into five (Q-O1 and Q-C1, below).*

> **Corrected after review (round 5), N-H7.** This was the round's second HIGH finding,
> and it failed closed. A footer's newsletter form counted as a download gate, because
> its label held a bare "receive"; "Enter your email to receive our briefing", a press
> line ("An excerpt from the report appeared in the Gulf Times"), a "Client access"
> link, a `/cart` link, "research for clients", a `/sectors/payments` link and "Download
> the table of contents" each counted as a doubt. E1's strict compare kept the scheme
> and every tracking parameter, so a page linking the very file by `http://` or with
> `?utm_source=` vouched for nothing, and it vouched only within the host it stood on,
> so a CDN subdomain's file had no E1. In the review's survey of nineteen genuine free
> shapes, four were filed, fourteen held and one refused. Furniture is no doubt now
> (above): a form gates the report only when its label, its submit text or its heading
> names getting the report; a sample, a preview or an excerpt counts only as an offer
> on a link or a button; "table of contents", "client access", "for clients" and
> "research for clients" are dropped; a bare cart link is nothing, a link that puts
> something in a cart is a sale, and only whole path segments are a till's. The strict
> address reads one scheme and drops only the known tracking parameters. A clean page on
> any host of the report's registrable domain may vouch for the file, and when no search
> gives E1 the two directory pages the file's address sits under are read for it
> (Decision 4). The build reads the ruling in one place beyond its words, which walls
> more: "qty" puts something in a cart, beside the ruling's add, product, sku, item and
> quantity. On the survey, round five filed sixteen, held two and refused one. The two
> held have no clean page anywhere the lookup may look: no page and no listing links the
> file, or the search does not find a page that prints another title and is no parent
> of the file. The one refused is the members-only navigation case, which refused before.
> Pinned by `test_a_free_reports_page_furniture_does_not_hold_it` (the survey's shapes
> inverted), `test_a_form_gates_the_download_only_when_it_names_getting_the_report`,
> `test_a_sample_offered_by_a_link_or_a_button_is_a_doubt`,
> `test_a_pages_furniture_is_no_doubt`,
> `test_a_link_into_a_cart_or_a_checkout_is_never_a_doubt_on_the_page` (inverted),
> `test_a_link_that_puts_the_report_in_a_cart_is_a_sale`,
> `test_an_add_to_cart_link_on_the_landing_page_is_a_sale`,
> `test_the_strict_address_reads_one_scheme_and_drops_only_tracking_parameters`,
> `test_the_strict_address_keeps_every_other_parameter` and
> `test_a_pdf_listed_directly_is_vouched_for_by_its_page_linking_it_another_way`.
> `test_a_page_linking_the_same_path_on_another_domain_vouches_for_nothing` is the
> control: any host of the publisher's own domain, never another domain's. *Round six
> compares the file's own host as well as its path (P-O3), so the CDN shape is held
> again unless the page links the CDN's address; reads a form's label only in its own
> container (P-C3), which round seven widened to its section (Q-O5); and drops a sole
> cache-busting parameter (P-C4), only with a cache-buster's value since round seven
> (Q-O4), all below.*

> **Corrected after review (round 5), N-L2.** The host's root in front of a direct link
> could vouch for the file (E1), but a doubt on it was read as nothing, so a report was
> filed over the root's "Request access" on another page's word. A doubt on the root in
> front of a direct link now holds the report, as a doubt on any page in front does.
> Pinned by `test_a_doubt_on_the_root_in_front_of_a_direct_link_holds_it` (the review's
> probe inverted).

> **Corrected after review (round 6), P-O2 and C1.** Two findings with one cause, one of
> each kind. Round five's price window walled a price word and a currency amount within
> six words of each other, and read the sold-by adjacency before the market units. So a
> free page printing "The iron ore price averaged USD 105 in 2025", "Gold price averaged
> USD 2,400/oz", "copper price hit a record USD 11,000", "The cost of steel rose 12% to
> USD 640" or "The 2025 edition: USD 4.9 billion" was a wall: the free report was
> refused, the wall was kept for a year, and a refresh withdrew the report already filed.
> And sale or members' wording the reader still did not know made a clean page and E1:
> "USD 4,950. Buy the report", "Buy for USD 4,950", "Get the full report for $499", "Pay
> USD 4,950 to download", "£1,995 + VAT. Order your copy", "Log in to your account to
> download", "Exclusive to Ferrum Pro subscribers", "Members: download the full report
> below", "Create an account to download", "Join Ferrum Pro to download". Every amount is
> now read by three rules, as round six built them: a market figure first, then a strong sale, then
> any other amount as a doubt. The new members' forms and "contact us for pricing" and
> "request a quote" are doubts. And a doubt no longer moves back to held an entry a
> reviewer approved, because the reviewer saw the bytes and a doubt is weaker than that
> judgment; a wall still withdraws it (Decision 6). The build reads the ruling in four
> places, each failing closed. "Per" is no market unit before what a shop sells by or a
> subscription's period, so "USD 9,900 per seat" stays a wall and "USD 4,950 per year"
> a doubt. The four words before an amount are read for a market verb only within its
> own sentence. Plural sale words count, and round five's sold-by adjacency stays a
> wall. And "members only" and "subscribers only" stay walls. Two of the review's sale
> lines end held rather than refused, which the ruling allows: "This report costs USD
> 4,950." (no word puts the amount on sale) and "Contact us for pricing. Request a
> quote." (a ruled doubt). "USD 4,950 is the price of the full report." left
> `test_a_shops_other_ways_of_asking_are_walls` with a comment, because it is now a
> doubt. A side effect a reviewer will see: any amount nothing explains on a page in
> front of a report is a doubt, so a "Cart £0.00" in the navigation or a "Donate $25" on
> a root holds the reports that publisher links directly (*What this does not do*).
> Pinned by `test_a_market_figure_is_neither_a_sale_nor_a_doubt`,
> `test_a_strong_sale_beside_an_amount_is_a_wall`,
> `test_any_other_currency_amount_is_a_doubt_never_a_wall`,
> `test_a_members_page_in_the_wording_round_5_did_not_know_is_a_doubt_or_a_wall` and,
> end to end, `test_a_free_page_printing_a_market_price_files_the_report` (the review's
> six commodity lines inverted),
> `test_a_market_price_added_to_a_free_page_does_not_withdraw_the_filed_report`,
> `test_a_page_in_the_sale_or_members_wording_round_5_missed_files_nothing` (each form,
> by the walk and by a direct link), `test_an_amount_no_unit_or_sale_explains_holds_the_report`,
> `test_a_doubt_never_moves_back_to_held_an_entry_a_reviewer_approved` and
> `test_a_doubt_met_for_an_approved_entrys_bytes_elsewhere_files_it_from_the_library`.
> `test_a_wall_still_withdraws_an_entry_a_reviewer_approved` is the control, and the
> ruled steel-price controls still hold. *Round seven found that reading a market's
> figure first cancelled the sale forms round five walled, and that the windows ran past
> the amount's sentence: the rules were reordered, "per" any word, "k", "m", "valued"
> and "worth" left the market's units and verbs, and a zero is now nothing (Q-O1 and
> Q-C1, below). A "Cart £0.00" therefore holds nothing now.* *Round eight took the
> market's move out, so the review's lines without a unit ("The iron ore price averaged
> USD 105 in 2025", "copper price hit a record USD 11,000", "The cost of steel rose 12%
> to USD 640") are held now, and only those with a unit or a scale still file (S1,
> below).*

> **Corrected after review (round 6), P-C2 and C5.** This was a fail-closed regression
> that round five's subscriber's line brought in: "members" was read as an audience
> wherever it stood. "This report is free to download for members of the public",
> "available free of charge to all member countries" and "available to members and
> non-members alike" were refused as subscribers' copies, a clean page's E1 included,
> and a development bank's report with them. And on a page, "available to members and
> the public free of charge" was a paywall, so a chamber's free report was refused
> (C5, which round four had too). Members of the public, member countries, states,
> economies, governments and institutions, members and non-members, non-members, and
> all (its) members and the public are no audience now, and are taken out of a clause
> before it is read as a subscriber's line. On a page, "members and the public" is read
> as the public. The build reads the ruling in one place, as ruled: the full list applies
> to the file's subscriber's line, and on pages only "members and the public" is read
> so. So "available to members of the public" on a page is still a wall, and a file
> saying "available to members and non-members alike" ends `not_full_report` by the
> confirmation's own teaser check, neither filed nor refused (*What this does not do*).
> The survey's chamber and development-bank shapes now file on their E1. Pinned by
> `test_a_free_line_naming_members_that_are_no_audience_is_no_subscribers_copy`,
> `test_available_to_members_and_the_public_is_no_paywall_and_no_doubt` and, end to end,
> `test_a_free_line_naming_members_of_the_public_is_no_subscribers_copy` (the review's
> three lines inverted) and `test_a_page_available_to_members_and_the_public_files_the_report`.
> `test_a_free_line_naming_members_as_its_audience_is_still_a_subscribers_copy` is the
> control. *Round seven gives each exclusion back its "only", and keeps "members and the
> public sector" and "members and the public who subscribe" members' walls (Q-C4,
> below). Round eight keeps its audience when any restricting word follows in the clause,
> and reads "members of the public only" as everyone again (S9, below). Round ten reads
> these exclusions on the page too, so "available to members of the public" there is no
> wall any more (W2, below).*

> **Corrected after review (round 6), P-C3.** A form with no heading of its own took the
> last heading before it as its label. So a footer's email box that followed the page's
> own "Download the report" heading was a download gate, and the free report above it
> was held. A form now takes its label only from its own content, or from a heading in
> the container that holds it, never from an earlier section's. The build reads "the
> container that holds it" as the form's immediate parent element. Pinned by
> `test_a_gate_forms_label_is_its_own` (three of its cases are controls, where a heading
> in the same container still gates) and, end to end,
> `test_a_newsletter_form_under_the_download_heading_gates_nothing`. *Round seven found
> that the immediate-parent reading failed open, and replaced it: a form's label is its
> section's heading (Q-O5, below). Round eight gives a form straight under the body the
> last heading before it (S10, below).*

> **Corrected after review (round 6), P-C4.** A page that linked its report with a
> cache-busting `?v=3` gave no E1 for the file the search listed bare, so the free
> report was held (round four had the same). The strict address now drops a sole
> cache-busting parameter (`v`, `ver`, `version`, `cb`, `ts`, `t` or `_`) on an address
> whose path ends in a report file's extension, and keeps every other parameter. The
> build reads the ruling in two places, each keeping more: a parameter's name is matched
> in its own case, and it is dropped only when it is the one parameter left once the
> tracking ones are gone. Pinned by
> `test_a_sole_cache_busting_parameter_is_no_part_of_a_reports_address` and, end to end,
> `test_a_cache_busting_parameter_on_the_pages_link_still_vouches_for_the_file`.
> `test_every_other_parameter_is_kept_with_a_cache_busting_one` is the control:
> `download.php?id=1&v=3` keeps both. *Round seven drops the parameter only when its
> value is a cache-buster's, because `?version=summary` names another file (Q-O4,
> below), and round eight keeps a year, because `?version=2025` names an edition (S11,
> below).*

> **Corrected after review (round 6), P-O3.** Round five let a page on any host of the
> domain vouch for the file at any host of the domain, comparing the path alone. So a
> public page linking `ferrum-research.example/files/x.pdf` vouched for different bytes
> at `members.ferrum-research.example/files/x.pdf`, and the receipt said the page
> linked this exact file. E1 now compares the strict address of the downloaded file,
> its own and the one it answered at, with the page's links: host and path. The page
> itself may still stand on any host of the domain. This holds one survey shape that
> round five filed: a page linking the file at its CDN host, where the search listed it
> on the main host and the file was downloaded there. Filing it would mean fetching the
> CDN's copy and comparing bytes, which no ruling allows (*What this does not do*).
> Pinned by `test_a_clean_page_does_not_vouch_for_the_same_path_on_another_host` (the
> review's probe inverted) and `test_a_page_vouches_for_the_exact_file_at_its_own_host_and_path`
> (round five's any-host test, renamed and inverted). Round five's CDN case is now
> `test_a_page_linking_the_cdn_copy_vouches_for_no_other_hosts_file`, inverted to held.
> `test_a_cdn_file_the_page_links_by_its_cdn_address_is_vouched_for` is the control,
> for a file listed at the CDN and for one redirected there.

> **Corrected after review (round 6), P-O5.** E2 read lines that are not this copy's own
> open release, and filed the copy: a cover photo's credit ("This work is licensed under
> CC BY-SA 4.0"), "This report is released under CC BY-NC 4.0 to Ferrum Pro
> subscribers", "… published under CC BY-NC 4.0 for … members", and a CC line beside
> "Licensee: Gulf Commercial Bank PJSC", a stamp that was no marker. A line about a
> photo, a photograph, an image, a picture, an illustration or a credit now gives no E2.
> A named licence given to an audience is a subscriber's line, so the copy is refused,
> with P-C2's exclusions. "Licensee:", "Downloaded by", "Copy no. … issued to", "Issued
> to:", "Licensed copy for" and "for the sole use of" are buyers' markers, and refuse
> the copy. The build reads the ruling in one place beyond its words, which refuses
> more: any "for the sole or exclusive use of" a name names a buyer, not only one that
> starts "Prepared for". That ends round four's licence-conflict exception for it, so
> the Ministry line is refused rather than held. Pinned by
> `test_a_line_about_a_photo_an_image_or_a_credit_is_no_e2`,
> `test_a_named_licence_given_to_an_audience_is_a_subscribers_copy`,
> `test_a_buyers_stamp_is_a_licensed_copy_whatever_stands_beside_it`,
> `test_the_ministrys_prepared_for_line_is_a_buyers_copy` (inverted, with a comment
> naming the ruling) and, end to end,
> `test_a_line_that_is_not_this_copys_open_release_files_nothing` (the review's four
> probes inverted) and `test_the_ministrys_prepared_for_line_is_refused_as_a_buyers_copy`.
> `test_a_named_licence_to_no_audience_is_still_e2` is the control. The other E2 forms
> round five added are accepted (N-M2, above), because each still needs a named open
> licence on the copy. *Round seven found the new stamps matching a free report's prose:
> a stamp is now a label at a line's head, and "for the sole use of" counts only after
> the verb a copy is made with or at a line's head, which reverts the reading above
> (Q-C2, below). It also gives a photo's credit only its own sentences, so a report's
> own CC line after its cover photo's credit is E2 again (Q-C5, below). Round eight
> holds a stamp's words in any looser form as a licence conflict (S8, below).*

> **Corrected after review (round 7), Q-O1 and Q-C1.** Two findings with one cause, one
> of each kind, both in round six's three rules. The market rule was read first and was
> too wide: "per" any word not on a short list was a unit, "k" and "m" were scales, and
> a market verb among the four words before an amount cancelled a price label put to it
> or a sold-by word beside it. So "valued at USD 4,950 per licence", "Introductory price
> reached USD 4,950 per copy", "Single-site licence: USD 4,950 per site", "Global
> licence USD 9,900 per site", "Order your copy: USD 4,950 per organisation", "Price:
> USD 4.95k" and "the report's price dropped to USD 3,960" were a market's figures on a
> clean page, and ten selling pages filed their reports on E1, where round five had
> refused them (O7-1, the round's MEDIUM fail-open). The sale rule was too wide the
> other way: its three-word window ran past the amount's sentence and its block, so a
> "Download PDF" link under any amount made it a sale; plural price words and "costs"
> were labels; and "for <amount>" beside "copy" walled a print copy. Nine free pages
> printing ordinary amounts ("Steel prices: USD 640", "Membership fee: USD 500",
> "Licence fees from USD 2,000", "A mining licence costs USD 2,000", "Order a print copy
> for USD 45") were refused, the wall kept for a year, and a commodity price added to a
> free page withdrew the report already filed (C7-1, MEDIUM fail-closed). And a
> WooCommerce "Cart £0.00" on a host's root held every report linked directly from it
> (C7-3, LOW); a zero is now nothing, and those reports file. Every amount
> is now read by five rules (above, less the third, which round eight took out), in
> their order, each window inside the amount's
> own sentence and block, on a text pass of the amount reader's own. The build reads the
> ruling in six places. One does not lean toward held: zero is read straight after the
> first rule rather than fourth, because the ruling's own example "Price: USD 0" would
> otherwise be walled by the price label first, so a zero under a sale label is nothing;
> shop wording beside it still walls by the phrase list. One walls more: "per licence"
> after an amount is a sold-by word whether the licence is typed or not, because the
> ruled end state needs "USD 4,950 per licence" refused. Four fail toward held: the
> forward exception never crosses a block's end; a download link after an amount never
> counts, even in its own block; a bare "t" counts straight after an amount only in
> lower case, so "USD 4,950 T&Cs" counts nothing; and an abbreviation's full stop ("Co.")
> ends a sentence. And the third rule's "no head price label" is read as no label of the
> second rule put to any amount in the same sentence, not as the words "cost of"
> anywhere, so "The cost of steel rose 12% to USD 640", a round-six line that must file,
> still files. Spelt as round six spelt them, "excl." and "incl." end no sentence, so "USD
> 4,950 (excl. VAT)" stays a wall, qualifier and sale words take a space or a hyphen
> ("single user", "early bird", "non member"), and brackets, dashes, bullets and quotes
> between qualifiers are passed over. Two round-six cases moved, each with a comment
> saying why: "Licence fee: EUR 1,200" left
> `test_the_calls_to_action_a_selling_page_was_read_past_with_are_walls`, because a label
> any other word qualifies is a doubt, and "Fees from GBP 900." moved from
> `test_a_strong_sale_beside_an_amount_is_a_wall` to
> `test_any_other_currency_amount_is_a_doubt_never_a_wall`, because a plural price word
> is no label. Pinned by `test_a_sale_behind_a_per_word_a_scale_or_a_market_verb_is_still_a_wall`,
> `test_a_report_price_that_dropped_is_a_doubt_not_a_market_figure`,
> `test_an_ordinary_amount_on_a_free_page_is_a_doubt_never_a_wall`,
> `test_a_window_stays_inside_its_sentence_and_its_block`,
> `test_only_a_next_sentence_that_asks_to_buy_extends_the_window`,
> `test_a_zero_amount_is_neither_a_sale_nor_a_doubt`,
> `test_a_print_copy_alone_is_a_doubt_never_a_wall`,
> `test_only_a_markets_own_units_and_verbs_make_a_figure_clean`,
> `test_a_price_label_walls_only_as_the_head_of_its_line_cell_or_sentence`,
> `test_a_licence_sells_only_when_its_type_is_named_or_it_heads_its_line`,
> `test_for_an_amount_sells_only_beside_the_report_or_a_word_that_buys` and, end to end,
> `test_a_page_selling_the_report_behind_a_per_word_or_a_scale_refuses_it` (the review's
> sale lines and round five's "per site" lines, by the walk and by a direct link),
> `test_a_report_price_that_dropped_holds_the_report`,
> `test_a_free_page_printing_an_ordinary_amount_holds_the_report_and_walls_nothing` (the
> review's nine pages inverted),
> `test_a_commodity_price_added_to_a_free_page_holds_and_never_withdraws_the_report`
> and `test_a_basket_total_of_zero_on_the_hosts_root_holds_no_report_it_links`. Round
> five's walls are the controls, and still wall ("Price: USD 4,950", "priced at", "Price
> | USD 4,950" across a table's cells, "USD 4,950. Buy the report", "£1,995 + VAT. Order
> your copy", "Get the full report for $499", "Single User PDF - USD 4,950", "USD 9,900
> per seat"), as do round six's market lines
> (`test_a_market_figure_is_neither_a_sale_nor_a_doubt`,
> `test_a_free_page_printing_a_market_price_files_the_report`) and every steel-price
> control. One shape a reviewer will see moved the other way: a "Donate $25" box beside
> a PDF link on a host's root, filed in round six only because the window ran into
> "Annual report (PDF)" and made the donation a sale that covered no directly linked
> report, is now a doubt on the root, and holds the reports linked directly from it
> (N-L2). Filing it would fail open. *Round eight took the third rule out (S1), made a
> zero a sale form puts on sale a doubt, replacing the zero reading above (S2), took who a
> licence is bought for out of the sold-by words (S3), narrowed the head label's
> qualifiers to a document's own sale (S4), gave the forward window a buyer's object (S5)
> and counted tons (S6), below. Round six's market lines without a unit are held now, as
> amounts no rule places.*

> **Corrected after review (round 7), Q-C2.** A fail-closed regression in round six's
> new stamps (C7-2, MEDIUM): "Downloaded by", "Licensee:", "Issued to:", "for the sole
> use of" and "Copy no. … issued to" were read anywhere in the first pages, so a free
> report's prose ("Last year's edition was downloaded by more than 20,000 readers",
> "Licensee: Etisalat; licence type: unified", "Mining licences issued to: Ma'aden",
> "The terminal operates for the sole use of Vale's fleet", "Copy no. 3 … was issued to
> the cabinet") refused it as a licensed copy. The startup sweep then withdrew a free
> report a reviewer had approved, on such a line, and walled its bytes for good, with no
> way back: approve answered `409`, the file route `410`, and every lookup refused the
> bytes. A stamp is now a label at a line's head, followed by a name (above), and a line
> in its words but not its form does nothing. The markers from before round six
> ("Licensed to", "This copy is licensed to", "Prepared for the exclusive use of") are
> unchanged. This reverts round six's reading that any "for the sole or exclusive use
> of" a name names a buyer. The build reads the ruling in three places. "Licensee:"
> keeps round six's label punctuation, a colon or a dash, and may be followed by any
> word, because the ruling asks for "a name" there and for a capitalised one only of the
> other stamps. "Copy no." no longer takes "#", which the ruling does not name. And a
> "Licensee:" label that fails only the twelve-word count gives no marker, but beside the
> copy's own open licence the copy is read as a licence conflict, held, rather than as
> E2. Read literally, round six's probe line "Licensee: Gulf Commercial Bank PJSC. This
> report is licensed under CC BY 4.0." is thirteen words on one line, so it is no stamp,
> it gives E2, and the buyer's copy files again; so that probe, and its case in
> `test_a_line_that_is_not_this_copys_open_release_files_nothing`, now end held
> `licence_conflict` rather than refused, the case re-expected with a comment.
> `test_a_buyers_stamp_is_a_licensed_copy_whatever_stands_beside_it` now puts the line
> beside each stamp on the next line, because a stamp is a label on a line of its own;
> its "Copy number 17, issued to the Treasury desk" became "Copy number 17 – issued to:
> the Treasury desk", and the old form is now one of the prose cases. Four "For the
> exclusive use of …" fixtures that ran on mid-line now stand at a line's head. Pinned by
> `test_prose_in_a_stamps_words_is_no_buyers_stamp`,
> `test_a_buyers_stamp_in_its_label_form_is_a_licensed_copy`,
> `test_a_licensee_label_on_a_line_too_long_for_a_stamp_holds_an_open_line` and, end to
> end, `test_a_free_reports_prose_in_a_stamps_words_files_it_on_e1` (the review's five
> lines inverted) and
> `test_the_sweep_leaves_an_approved_free_report_whose_prose_uses_a_stamps_words`.
> *Round eight reads every looser form of a stamp's words as a licence conflict, held,
> rather than nothing, which replaces the long-"Licensee:" reading above; of the five
> prose lines, the "Licensee:" row, "issued to:" and the Vale line are held now. It adds a
> bulleted line, a "|" row and "is for the exclusive use of" to the label forms, and reads
> a wrapped line as no line's start (S8, below).*

> **Corrected after review (round 7), Q-C5.** A fail-closed edge of round six's photo
> rule (C7-3, LOW): a line naming a photo was the photo's whole, so "Cover photo:
> Reuters. This report is licensed under CC BY 4.0." gave no E2, and the free report was
> held; round five had filed it. A credit now owns only its sentences up to the first
> whose subject is the document itself (above). The build reads the ruling in one place,
> which fails toward held: the rest of such a line after the document's sentence is read
> as usual unless it attributes something else, when the credit owns the whole line.
> Pinned by `test_a_photo_credit_owns_its_sentences_up_to_one_about_the_document`
> ("This work …" after a credit still gives no E2) and, end to end,
> `test_a_reports_own_cc_line_after_its_cover_photos_credit_is_e2`. Round six's photo
> credit probe stays held.

> **Corrected after review (round 7), Q-C4.** Round six's exclusions were taken out of a
> clause whatever followed them (O7-6, LOW fail-open). So "available free of charge to
> member institutions only" and "… to members of the public who hold a Ferrum Pro
> subscription" named no audience, and a subscriber's copy a clean page linked was filed
> on E1; on pages, "available exclusively to members and the public sector" and
> "available to members and the public who subscribe" were read as the public and
> walled nothing. Each exclusion now keeps its "only", and on a page "members and the
> public" is read as the public only when neither a sector, a service, authorities or
> bodies nor a subscription verb follows (above). Pinned by
> `test_a_members_exclusion_narrowed_again_is_a_subscribers_copy`,
> `test_members_and_a_narrowed_public_are_still_a_members_wall` (the review's two page
> lines among them) and, end to end,
> `test_a_member_institutions_only_copy_linked_by_a_clean_page_is_refused` (the review's
> probe inverted). Round six's P-C2 and C5 tests are unchanged, and pass; "available to
> members and non-members alike" still ends `not_full_report`, as ruled. *Round eight
> reads any restricting word later in the clause, not only these (S9, below).*

> **Corrected after review (round 7), Q-O5.** Round six read "the container that holds
> it" as a form's immediate parent, and declared that this failed closed; it failed open
> (O7-5, LOW). An email gate wrapped in a `<div>` inside the section headed "Download
> the full report" took no label, so the page was clean, and the report it linked was
> filed on E1. A form's label is now its section's heading, found up through its
> ancestors (above), and a form with no sectioning ancestor takes no heading from the
> body. Round five's case `<h2>Get the report</h2><form>…` stood directly under
> `<body>`, which the ruling never reads, so it was moved into a `<section>` in
> `test_a_form_gates_the_download_only_when_it_names_getting_the_report`, with a comment.
> Pinned by `test_a_gate_forms_label_is_its_sections_heading` and, end to end,
> `test_an_email_gate_wrapped_below_its_sections_heading_holds_the_report`. A hero
> heading with the form in a later container still files, as ruled, and so does round
> six's footer newsletter: the footer is the stop. *Round eight found the body's headings
> unread a fail-open: a form with no sectioning ancestor takes the last heading before it,
> round five's case is back under `<body>`, and the hero case is held (S10, below).*

> **Corrected after review (round 7), Q-O4.** Round six dropped a sole `version` or `t`
> parameter whatever its value (O7-4, LOW). So a page linking the free summary at
> `?version=summary` vouched for the full report the search listed at
> `?version=full`, which serves other bytes, and it was filed. The ruling keeps both
> names, and the parameter is now dropped only with a cache-buster's value (above).
> Pinned by `test_a_sole_cache_busting_parameter_is_dropped_only_with_a_cache_busters_value`
> and, end to end, `test_a_version_parameter_naming_another_file_vouches_for_nothing_else`.
> Round six's P-C4 tests are unchanged, and pass. *Round eight keeps a year, which names
> an edition (S11, below). Round nine keeps an all-digits value dropped, a residual
> (R9-O5, What this does not do).*

> **Corrected after review (round 8), S1.** The round's MEDIUM fail-open (R8-O1), which
> round six brought in and round seven left: the third rule read an amount with a market
> verb among the four words before it as a market's move, unless its sentence named a
> sale word, a report noun or a head label. A page's own price qualified by any other
> sale word passed that test, and the forward window did not run into "Get the report
> today". So "Introductory price fell to USD 3,960.", "Special price dropped to …",
> "Early-bird price dropped to …", "Sale price dropped to …", "Member price dropped to
> …", "Our price dropped to USD 3,960 until 31 March. Get the report today." and "The
> annual subscription rose to USD 4,950." were clean pages, and the reports they sold
> were filed on E1, by the walk and by a direct link. The market's move is gone: an
> amount is clean only when it is counted in a market's units, or is a zero that nothing
> puts on sale (S2), and every other amount is a wall or a doubt (above). The ruled
> residual is a market's price printed without its unit, which is now held for a
> reviewer: "The iron ore price averaged USD 105 in 2025", "The copper price hit a record
> USD 11,000", "The cost of steel rose 12% to USD 640" and "Freight cost per TEU rose to
> USD 3,200" (*What this does not do*). Round six's market lines with a unit or a scale
> still file ("Gold price averaged USD 2,400/oz", "The 2025 edition: USD 4.9 billion").
> Round six's market probes assert a refusal, so a hold still fails them, and they stay
> fixed. Re-fixtured, each with a comment naming the ruling:
> `test_a_market_figure_is_neither_a_sale_nor_a_doubt` lost its four market-move lines,
> and its nickel and coking-coal figures now carry "/t";
> `test_a_free_page_printing_a_market_price_files_the_report` keeps the gold and the
> edition lines, and its other four moved to the new held test; and
> `test_a_market_price_added_to_a_free_page_does_not_withdraw_the_filed_report` now adds
> the gold line. One survey shape moved with them, as ruled: a mining association's page
> printing "The iron ore price averaged USD 105 in 2025" is held. Pinned by
> `test_no_market_verb_makes_an_amount_clean` (the seven own-price lines and the four
> ruled-residual lines) and, end to end,
> `test_the_pages_own_price_put_as_a_market_move_holds_the_report` (the review's seven
> probes inverted, each held `doubt_on_page`),
> `test_a_page_putting_its_price_as_a_market_move_vouches_for_no_file_listed_directly`
> and `test_a_free_page_printing_a_market_price_without_its_unit_holds_the_report`.
> `test_a_figure_counted_in_a_markets_units_is_still_clean` is the control. *Round nine
> counts the market units this left held, the five held for the next review among them
> (T10, below).*

> **Corrected after review (round 8), S2.** A LOW fail-open that round seven's reading of
> zero brought in (R8-O2): zero was read before the sale forms and cancelled them, so
> "Member price: USD 0.00", "Price: USD 0 (with an annual subscription)" and
> "Subscribers pay USD 0 for this report." were clean pages that filed their reports on
> E1, where round six had refused them. A zero that a sale form puts on sale is now a
> doubt, and one that nothing puts on sale is still nothing (above). This replaces round
> seven's reading of zero, the one reading of its amount rules that did not lean toward
> held. The build reads the ruling in one place, which holds more: a zero that any
> singular price label is put to is a doubt too, not only one under a head label's
> qualifiers, because once "member" left those qualifiers (S4), "Member price: USD 0.00"
> would have been nothing and filed. "Price: USD 0." left
> `test_a_zero_amount_is_neither_a_sale_nor_a_doubt`, with a comment. Pinned by
> `test_a_zero_a_sale_form_puts_on_sale_is_a_doubt` ("Your basket: £0.00", "Total EUR
> 0,00" and a navigation's "Cart £0.00" are its controls, still nothing) and, end to end,
> `test_a_zero_put_on_sale_holds_the_report` (the review's three probes inverted).
> *Round nine reads a zero as nothing only in a shop's furniture (T7, below).*

> **Corrected after review (round 8), S3.** The round's MEDIUM fail-closed (R8-C1), which
> round seven's sold-by words brought in: after "per", "a" or "each", a site, an
> organisation, a company, a firm, an institution, a department, a team, a location and
> a subscriber were what a shop sells by, so a market's figure counted that way was a
> wall. "Mobile ARPU averaged AED 85 per subscriber per month.", "The average compliance
> cost was USD 4,950 per firm." and "Tower tenancy revenue reached USD 12,000 per site."
> refused free telecom, banking-regulation and infrastructure reports, and an ARPU figure
> added to a free page withdrew the report already filed. Who a licence is bought for is
> now no sold-by word (above), so those figures are doubts: the reports are held, and
> nothing is withdrawn. "Per user", "per seat", "per licence" and "per copy" stay walls,
> round seven's "per licence" reading accepted, and so do "Single-site licence: USD
> 4,950" and "Global licence USD 9,900", as typed licences. "Cinema admissions averaged
> SAR 55 per seat." is still refused, the ruled residual (*What this does not do*). Every
> round-seven sale line that ruling needed refused is still refused, through its other
> forms. "USD 4,950 per company, USD 9,900 per institution." left
> `test_a_sale_behind_a_per_word_a_scale_or_a_market_verb_is_still_a_wall`, with a
> comment saying it is now a doubt. Pinned by
> `test_who_a_licence_is_bought_for_is_no_sold_by_word` and, end to end,
> `test_a_market_figure_per_subscriber_firm_or_site_holds_a_free_report` and
> `test_an_arpu_figure_added_to_a_free_page_holds_and_never_withdraws_the_report` (the
> review's probes inverted). `test_a_market_figure_per_seat_still_refuses_the_report` is
> the control.

> **Corrected after review (round 8), S4.** A LOW fail-closed edge of round seven's head
> label (R8-C6): its qualifiers included words that head a membership's fee or a market's
> price, so "Annual fee: USD 500.", "Standard fee: USD 500 for members." and "Full price:
> USD 82 (Brent, the 2025 average)." walled free reports. The qualifiers now name a
> document's own sale only (above): member, non-member, standard, regular, full, annual,
> site and global left them, and a label they head is a doubt. In
> `test_a_price_label_walls_only_as_the_head_of_its_line_cell_or_sentence`, "Our standard
> fee: USD 950." went from wall to doubt, and "Our special fee: USD 950." was added as a
> wall. Pinned by `test_a_price_label_walls_only_under_a_documents_sale_qualifiers`
> ("Introductory price:", "Single-user price from", "Enterprise price:", "The report's
> price is" and the typed licences "Single-site licence:" and "Global licence" are its
> walls) and, end to end,
> `test_a_label_a_membership_or_a_market_qualifier_heads_holds_the_report` (the review's
> three lines, each held).

> **Corrected after review (round 8), S5.** A LOW fail-closed edge of round seven's
> forward window (R8-C2): it ran into a next sentence that began with "order" or
> "purchase" whatever followed, so "Iron ore averaged USD 105. Order books at Gulf mills
> remain full." and "GDP per capita reached USD 4,950. Purchase prices for scrap rose 4%."
> refused free reports. The verb must now be followed by a buyer's object (above). The
> build reads the ruling in one place that no page shows: "add to" a cart, a basket or a
> bag needs the object too, but the phrase list walls "add to basket" anyway. In
> `test_only_a_next_sentence_that_asks_to_buy_extends_the_window`, "USD 4,950. Purchase it
> here." went from wall to doubt, and "… Purchase the PDF here." was added as a wall.
> Pinned by `test_the_forward_window_runs_only_into_a_sentence_that_buys_an_object`
> ("Order your copy today", "Purchase the PDF today", "Checkout online" and "Buy now"
> still wall) and, end to end,
> `test_a_next_sentence_opening_on_order_or_purchase_with_no_object_holds_the_report`
> (the review's two probes inverted, each held).

> **Corrected after review (round 8), S6.** A LOW fail-closed gap (R8-C3): "ton" and
> "metric ton" were no market's units, so "Cement: USD 60 per ton" was an amount nothing
> explained, and held the free report in front of it. Ton(s) and a metric, short or long
> ton(s) are units now (above), directly, after "/" and after "per", "a" or "an". This
> is the one move toward filed that the round's list names. A third ton probe ("USD 640
> a ton") moved with the two the ruling names, because "a ton" is the same unit. "Rebar
> sold at USD 600 per ton." left `test_only_a_markets_own_units_and_verbs_make_a_figure_clean`,
> with a comment. Pinned by `test_a_ton_is_a_markets_unit` and, end to end,
> `test_a_commodity_price_per_ton_files_the_free_report` (the review's three probes
> inverted, each filed).

> **Corrected after review (round 8), S7.** A LOW fail-open that every round had
> (R8-O6, the E1 bound): the amount reader knew none of the Gulf's own currency forms,
> so "Price: SR 18,500 per user", "Price: Dhs 18,500 per user", "Fiyat: 4.950 TL" and
> "Price: 4,950 $ per user" were no amounts, and pages selling reports in them were
> clean pages that filed them on E1. SR, QR, KD, BD, RO, Dhs, JOD, MAD, TL, TRY, RM and
> MYR, "US$", "₺", a trailing "$", and riyals, dirhams, dinars, dollars and euros by name
> are amounts now (above), read by the amount rules: under "Price:" each walls, and a
> free page printing one is held, the accepted consequence. Only the amount reader
> changed; the paywall phrases that quote a price keep their own currency list. The
> build reads the ruling in two places. A trailing sign never takes a sign that a
> number follows, so in "2025 $4.9 billion" the "$" is the size's, which is counted, as
> before; every amount is still read, and this decides only which number a sign belongs
> to. And the three-letter forms (Dhs, JOD, MAD, TRY, MYR) match in any case, as the ISO
> codes do, which holds more: "try 3 months" is an amount now, and a doubt. The
> two-letter codes match in capitals only, with no letter on either side. Pinned by
> `test_the_gulfs_own_currency_forms_are_amounts`,
> `test_a_price_in_the_gulfs_own_currency_forms_is_a_sale_by_its_form` and, end to end,
> `test_a_price_in_the_gulfs_own_currency_forms_files_nothing` (the review's four probes
> inverted: the three under "Price:" refused, the Turkish page held `doubt_on_page`).
> `test_a_two_letter_code_is_an_amount_only_in_capitals_beside_a_number` is the control.
> *Round nine reads JOD, MAD, TRY and MYR in capitals only, Dhs aside, reads no amount in
> a named currency or a two-letter code before a small number, a year or a long one, and
> adds the rest of the IMF list's forms (T8 and T9, below).*

> **Corrected after review (round 8), S8.** Two LOW findings in round seven's label
> forms, one of each kind. Buyers' stamps worded a little off their label forms were no
> marker (R8-O3), so beside the copy's own CC line the copy was E2, and a purchaser's copy
> listed directly was filed, as was one a clean page linked, on E1: "Licensee: Gulf
> Commercial Bank PJSC | Order no: 77812", "Licensee: Gulf Commercial Bank PJSC; single
> site", "Copy issued to: Gulf Commercial Bank PJSC", "This copy was downloaded by Jane
> Doe on 2 March 2026." and "This document is for the exclusive use of Gulf Commercial
> Bank PJSC.", and, read alone, a bulleted "• Licensee: …", "Copy no. 17, issued to …" and
> a "Licensee:" footer of more than twelve words. And a stamp's words opening a wrapped
> PDF line ("… is reserved" and, on the next line, "for the exclusive use of Ma'aden's
> phosphate exports.") stood at a line's head, and refused a free report (R8-C5). The
> strict label forms stay licensed copies, with three more: a leading bullet is a line's
> start, "is (or are) for the sole or exclusive use of" a capitalised name is a stamp,
> and so is a "Licensee:" row whose fields after "|" name an order, an invoice, a user,
> a seat, a licence's number or id, a download or a copy. Every looser match is now a
> licence conflict, held, and never nothing, and a line that continues a sentence is no
> line's start (above). This replaces round seven's reading of a long "Licensee:" line,
> which held it only beside an open line and did nothing otherwise. Of round seven's
> prose cases, as ruled, "Last year's edition was downloaded by more than 20,000 readers"
> and "Copy no. 3 of the ministerial brief was issued to the cabinet" still file, and
> "Licensee: Etisalat; licence type: unified; expiry: 2031.", "Mining licences issued to:
> Ma'aden (3), …" and "The terminal operates for the sole use of Vale's Valemax fleet."
> are held as conflicts. The build reads the ruling in seven places, each holding or
> refusing more. "Did not end a sentence" means both that the line before ends with no
> ".", "!" or "?" and that this line opens in lower case: read on the first alone, every
> stamp under a cover's "Published by …, October 2026" line would be a continuation, and
> the strict forms the ruling keeps refused would be held; ";" and ":" end no sentence.
> "The" may come before the capitalised name, in the strict form and the loose one ("…
> for the exclusive use of the Ministry"). The loose "downloaded by" takes a colon too,
> and its name may follow a line break. The loose "Licensee:" counts anywhere in a line.
> The "|" row's name carries no ":" and the row no ";", any field holding a ruled word
> counts, and the row has no twelve-word limit. "Within three words" is at most three
> words between N and "issued to". And a strict match that only the unwrapped text
> misses, a stamp's label opening a wrapped line, is a conflict. One control moved, as
> the ruling requires: the same Ma'aden sentence on one line ("… is reserved for the
> exclusive use of Ma'aden's phosphate exports."), which round seven filed, is now held
> `licence_conflict`. It is the loose "for the exclusive use of" a capitalised name, the
> shape of the Vale line the ruling holds, and filing it would take a reading toward
> filed. A consequence, not a change: the startup sweep reads by the same licence
> reading, so an active, unapproved E1 entry whose bytes show a loose stamp is held
> `licence_conflict` at the next start (Decision 10). Re-fixtured, each with a comment
> naming the ruling: `test_prose_in_a_stamps_words_is_no_buyers_stamp` now says what each
> of its ten lines reads as, five of them a conflict;
> `test_a_licensee_label_on_a_line_too_long_for_a_stamp_holds_an_open_line` reads the
> long line alone as a conflict; and three of
> `test_a_free_reports_prose_in_a_stamps_words_files_it_on_e1`'s five lines moved to the
> new held test. Pinned by `test_a_stamp_in_its_strict_label_form_is_a_licensed_copy`,
> `test_a_stamps_words_that_miss_its_label_form_are_a_licence_conflict` (three wrapped
> lines among them) and, end to end,
> `test_a_buyers_stamp_in_a_looser_form_beside_a_cc_line_files_nothing` and
> `test_a_buyers_stamp_in_a_looser_form_on_a_copy_a_clean_page_links_files_nothing` (the
> review's probes inverted: the "|" row and "is for the exclusive use of" refused, the
> others held `licence_conflict`),
> `test_a_stamps_words_opening_a_wrapped_line_hold_a_free_report_as_a_conflict` and
> `test_a_free_reports_prose_in_a_stamps_looser_form_holds_it_as_a_conflict`.
> `test_a_stamps_words_with_no_name_after_them_are_still_nothing` is the control.
> *Round nine makes "is for the exclusive use of" strict only with the document as its
> subject, and a bare bulleted "Licensee:" loose, and adds more of a stamp's words to
> the loose forms (T2, T3 and T5, below). "These pages are for the sole use of …" and
> the bulleted "Licensee:" lines are held now. Round ten refuses "These pages …" again,
> makes every strict form after a bullet loose but two, and makes a "Licensee:" row strict
> only by an order's, an invoice's, a download's or a copy's field (W4 and W7, below).*

> **Corrected after review (round 8), S9.** Two LOW findings in round seven's narrowing
> words, one of each kind. Members narrowed in words round seven did not list read as no
> audience (R8-O4): "available free of charge to member institutions which subscribe to
> Ferrum Pro", "… member institutions, only", "… alone" and "… exclusively", so a
> subscriber's copy a clean page linked was filed on E1; and on pages, "members and the
> public with a Ferrum Pro subscription" and "… the public who are Ferrum Pro
> subscribers" walled nothing. The other way, "free to download for members of the
> public only", which round six filed, was refused, because "only" narrowed the public
> (R8-C4). An exclusion now keeps its audience when any restricting word follows later in
> its clause, a comma ending nothing, and a page's "members and the public" follows the
> same rule; "members of the public" followed by only, alone, exclusively or solely is
> still everyone (above). That exception is a move toward filed the ruling names, and
> restores round six's reading. The build reads the ruling in two places. "Which, who or
> that followed by any verb" is read as one of them followed by a lower-case word that is
> no article, determiner or pronoun, and "with", "holding" or "having" may stand up to
> four words before the subscription's word. And on a page the clause also ends at its
> block's end. The P-C2, C5 and Q-C4 tests are unchanged, and pass. Pinned by
> `test_a_members_exclusion_a_restricting_word_follows_is_a_subscribers_copy`,
> `test_members_of_the_public_only_are_still_everyone`,
> `test_members_and_a_public_a_restricting_word_narrows_are_a_members_wall` and, end to
> end, `test_a_members_copy_narrowed_in_other_words_linked_by_a_clean_page_is_refused`
> (the review's four probes inverted, each refused),
> `test_members_and_a_narrowed_public_on_the_page_refuse_the_report` and
> `test_a_free_report_for_members_of_the_public_only_files_on_e1`. *Round nine found
> this ruling's narrowing refusing free reports and withdrawing approved ones. What only
> the words read since round seven narrow is now a licence conflict on the file and a
> doubt on the page, a relative clause narrows only with a restricting word, and the
> public alone is everyone in every phrasing (T1 and T6, below). Four of these tests are
> renamed to their new outcomes:
> `test_a_members_exclusion_only_round_8s_restricting_words_narrow_is_a_licence_conflict`,
> `test_members_and_a_public_only_round_8s_words_narrow_are_a_doubt_never_a_wall`,
> `test_a_members_copy_narrowed_in_other_words_linked_by_a_clean_page_is_held` and
> `test_members_and_a_narrowed_public_on_the_page_hold_the_report`.*

> **Corrected after review (round 8), S10.** A LOW fail-open that round seven's form
> label brought in (R8-O5): a walk that reached the body read no heading, so an email
> gate standing straight under `<body>` below "Get the full report", the shape of round
> five's own N-H7 case, had no label, the page was clean, and its report was filed on E1.
> A walk that reaches the body with no sectioning element on the way now takes the last
> heading before the form (above). A sectioning element is still the stop, the footer
> among them, so round six's footer newsletter still files. The build reads the ruling in
> one place, which holds more: a page with no `<body>` counts as reaching it, and the
> last heading may be one inside an earlier section. Round five's N-H7 case is restored
> directly under the body in `test_a_form_gates_the_download_only_when_it_names_getting_the_report`.
> In `test_a_gate_forms_label_is_its_sections_heading`, the hero case (a "Get the report"
> heading in a hero `<div>`, and the form in the next `<div>`) is now a gate, with a
> comment: the ruling moves it from filed to held, reversing round seven's reading in the
> holding direction. Pinned by `test_a_form_straight_under_the_body_takes_the_last_heading_before_it`
> (its three controls: a footer's form, a section's own heading, a newsletter heading)
> and, end to end, `test_an_email_gate_under_its_heading_directly_in_the_body_holds_the_report`.
> *Round nine keeps one shape this holds as a residual (R9-C5): a newsletter or contact
> form straight under the body below the page's own "Download the full report" heading
> takes that heading, and holds the free report (What this does not do).*

> **Corrected after review (round 8), S11.** A LOW fail-open in round seven's
> cache-buster's values (R8-O7): all digits counted, so a year did too. A page linking
> last year's edition at `?version=2025` vouched for the other bytes the search listed at
> `?version=2026`, and the report was filed. A four-digit year from 1900 to 2100 is now
> kept, as a value that names an edition (above); a date stamp ("20261030") and epoch
> seconds are still dropped. Pinned by
> `test_a_year_valued_cache_busting_parameter_names_an_edition` (its five other values
> are the controls, still dropped) and, end to end,
> `test_a_year_valued_version_parameter_vouches_for_no_other_edition` (the review's probe
> inverted, held `no_free_release`).

> **Corrected after review (round 9), T1.** The round's first MEDIUM fail-closed
> (R9-C1), which round eight's S9 brought in. Read as narrowing whatever verb followed,
> "which", "who" or "that" turned an intergovernmental body's and a ministry's own
> release lines into subscribers' lines: "available free of charge to all member
> countries, which use it to plan their budgets", "to member states that request it",
> "to members of the public who wish to obtain a copy", "members of the public, who may
> reproduce it …", "members and non-members alike, which reflects our mandate" and
> "members of the public, registered charities and schools". Each free report a clean
> page linked was refused as a licensed copy. On pages, "Available to members and the
> public, who can download it below", "… and the public only", "… with no login
> required" and "…, registered or not" were members' walls, and a refresh withdrew the
> report already filed. Worse, the startup sweep withdrew a reviewer's approved report
> for such a line and walled its bytes for good. What round eight's narrowing added now
> holds (above): an exclusion that round seven's reading would leave standing, and that
> only a restricting word read since narrows, is a licence conflict on the file and a
> doubt on the page, never a subscriber's copy and never a wall, so nothing is withdrawn
> for it and the sweep leaves an approved entry active, its bytes unwalled. Round seven's
> members' forms keep their outcomes exactly. A relative clause narrows only when it
> carries a restricting word, a negated one restricts nothing, the public alone is
> everyone in every phrasing, and a list is not a clause. The R9-C1 shapes now file:
> that is a move toward filed the ruling names. The build reads the ruling in five
> places, each holding or filing only where it names. Item 1 is read as what S9 turned
> into a refusal: on the file a conflict only when keeping the narrowed exclusion makes
> the clause tie an audience, and on the page a doubt only when the members' forms then
> read; a narrowed phrase with neither is still nothing, as in rounds seven and eight,
> where holding every such phrase would add holds round eight never made. Round seven's
> reading takes S9's exception and item 4 with it: "only" straight after the public never
> narrows, so "all members and the public only", a subscriber's line in round seven, is
> no audience now, as item 4 names; "members of the public" keeps round eight's wider
> exception. "Register" counts as a verb before a reader's noun with up to two words
> between, or before punctuation, the clause's end, a preposition, "and" or "or"; before
> another noun it does not. The restricting words are
> read with their inflections and plurals. And a negation is read on the word a
> restricting phrase ends on ("login" in "with no login"), and before "only" too ("not
> only"). The conflict is read only where no marker stands, so it never outranks a
> buyer's stamp. Re-fixtured, each with a comment naming the ruling:
> `test_a_members_exclusion_a_restricting_word_follows_is_a_subscribers_copy` is now
> `test_a_members_exclusion_only_round_8s_restricting_words_narrow_is_a_licence_conflict`,
> its nine lines conflicts rather than copies;
> `test_members_and_a_public_a_restricting_word_narrows_are_a_members_wall` is now
> `test_members_and_a_public_only_round_8s_words_narrow_are_a_doubt_never_a_wall`, its
> three pages doubts; and, end to end, round eight's
> `…_linked_by_a_clean_page_is_refused` and `…_on_the_page_refuse_the_report` are now
> `test_a_members_copy_narrowed_in_other_words_linked_by_a_clean_page_is_held` (held
> `licence_conflict`) and `test_members_and_a_narrowed_public_on_the_page_hold_the_report`
> (held `doubt_on_page`, no `PaywallRecord` written). Round eight's six probes of these
> shapes still fail on their own assertions, now ending held. Round seven's own tests
> are unchanged, and pass. Pinned by
> `test_a_members_exclusion_stands_unless_a_restricting_word_narrows_it` (the review's
> six lines, three negations and the public alone),
> `test_a_members_exclusion_narrowed_in_words_round_7_did_not_read_is_a_licence_conflict`,
> `test_members_and_the_public_no_restricting_word_narrows_are_the_public` and, end to
> end, `test_a_free_reports_release_line_with_no_restricting_word_files_on_e1` (the
> review's six probes inverted, each filed on E1),
> `test_members_and_the_public_no_restricting_word_narrows_files_the_report`,
> `test_members_and_the_public_who_can_download_never_withdraws_the_filed_report` and
> `test_the_startup_sweep_keeps_an_approved_free_report_whose_prose_round_8_refused`
> (an approved E1 entry, its prose read again at startup, left active and unwalled).
> *Round ten adds a purchase, buying, a seat, clients, customers and a package to the
> restricting words, reads a negation only right beside its word, which reverses the
> three-word reach read here, narrows the public's exception to "public" in lower case
> with no restricting word after it, and reads the file's exclusions on the page too (W2
> and W3, below).*

> **Corrected after review (round 9), T2.** The round's second MEDIUM fail-closed
> (R9-C2), the shape of C7-2 back again: round eight's "is (or are) for the sole or
> exclusive use of" a capitalised name counted wherever it stood, so a report's prose
> about a facility was a buyer's stamp. "The Jebel Ali terminal is for the exclusive use
> of DP World's container fleet", "The East-West pipeline is for the exclusive use of
> Saudi Aramco", "Both berths are for the exclusive use of Qatar Petroleum" and "The
> land bank is for the exclusive use of the Ministry of Housing" refused free reports,
> and the startup sweep withdrew an approved one and walled its bytes. The strict form
> now needs the document itself as its subject (above); every other match is S8's loose
> form, a licence conflict. R8-O3's "This document is for the exclusive use of Gulf
> Commercial Bank PJSC" is still refused. The build reads the ruling in one place: the
> subject's words are matched in any case. And one strict stamp of round eight's is held
> now, as the ruled list reads: "These pages are for the sole use of Gulf Commercial Bank
> PJSC", because "pages" is not in it; it moved from
> `test_a_stamp_in_its_strict_label_form_is_a_licensed_copy` to the new conflict test,
> with a comment. Pinned by
> `test_is_for_the_exclusive_use_of_said_of_anything_but_the_document_is_a_conflict`
> (alone and beside a CC line) and, end to end,
> `test_prose_saying_a_facility_is_for_the_exclusive_use_of_a_company_holds_a_free_report`
> (the review's four probes inverted, each held `licence_conflict`),
> `test_the_startup_sweep_holds_an_unapproved_report_whose_prose_is_a_loose_stamp` and
> the terminal case of
> `test_the_startup_sweep_keeps_an_approved_free_report_whose_prose_round_8_refused`.
> `test_the_document_said_to_be_for_the_exclusive_use_of_a_name_is_still_a_licensed_copy`
> is the control. *Round ten widens the subject to an adjective and the plurals, "pages"
> among them, so "These pages are for the sole use of …" is a licensed copy again, as are
> "This licensed copy …" and "These copies …", and makes the document's use by anything
> but a capitalised name or an email address a conflict (W4, below). Round eleven keeps
> only the singular document strict, so "These pages …", "These copies …" and every
> plural subject are licence conflicts again (Y8, below).*

> **Corrected after review (round 9), T3.** A LOW fail-closed that followed round
> eight's bullets (R9-C6): a bullet started the line for every strict form, so a key
> facts list's "· Licensee: Ooredoo Qatar" and "- Licensee: Ma'aden" were buyers'
> stamps, and refused the free telecom and mining reports they summed up. A bare
> "Licensee: <name>" after a bullet, with no stamp field after "|", is now the loose
> form, a licence conflict (above); a bullet still starts the line for every other
> strict form, and a bulleted "Licensee:" row with a stamp field is still a stamp. The
> build reads the ruling in one place, which holds more: a bulleted dash label
> ("• Licensee – Ooredoo Qatar") is loose too. "• Licensee: …" and "- Licensee: …" moved
> out of `test_a_stamp_in_its_strict_label_form_is_a_licensed_copy`, which gained
> "• Licensee: … | Order no: 77812", with a comment. Pinned by
> `test_a_bare_licensee_line_after_a_bullet_is_a_licence_conflict` and, end to end,
> `test_a_bulleted_licensee_line_in_a_free_reports_facts_holds_it` (the review's two
> probes inverted, each held). *Round ten makes every strict form after a bullet loose
> but the document-subject form and the "| field" row, and that row strict only by an
> order's, an invoice's, a download's or a copy's field (W7, below).*

> **Corrected after review (round 9), T4.** A fail-open round seven already had (R9-O1, LOW under
> the ruled N-M3 residual, MEDIUM on its merits): a selling page that asked to buy in
> plain words, with no amount, was clean, because the wall's phrases held "Buy the full
> report", "Buy this report" and "Buy report" but not "Buy the report". So "Buy the
> report", "Order your copy … today", "Buy the PDF", "To purchase a copy, contact
> sales@…", "Contact us to buy the report", "Become a subscriber to access the full
> report", "Sign up to download the report" and "Full report available to Ferrum Pro
> members" left their pages clean, and E1 filed the reports they sold. The plain words of
> a sale are now a doubt anywhere on a page, never a wall (above); the wall forms are
> unchanged. The build reads the ruling in three places, each holding more. "Sign up" is
> read as "sign-up" and "signup" too. "Within six words" is up to five words between "to"
> and the audience's word. And "Order a print copy" is a doubt, because the ruling lists
> "print copy" as the object: one survey shape moved with it, a development bank's free
> page whose "Order a print copy" link now holds the report (`doubt_on_page`), while
> "Order printed copy (free)" is not matched and still files. Other plain words stay
> unread, by no ruling: "Available for purchase", "Purchase options", "Enquire now", "Get
> access", "Unlock full access" and "Start your free trial to read the full report" (the
> first residual, *What this does not do*). Pinned by
> `test_the_plain_words_of_a_sale_are_a_doubt` and, end to end,
> `test_a_selling_page_that_asks_to_buy_in_plain_words_holds_the_report` (the review's
> eight probes inverted, each held, no `PaywallRecord` written);
> `test_the_wall_forms_of_a_sale_still_wall` is the control, and so is the review's
> "Buy the full report" probe, still refused. *Round ten lets up to three words stand in
> these forms, adds three more, and reads neither a print copy alone nor a copy its
> sentence says is free as a doubt, so "Order a print copy" is nothing and the
> development bank's page files again (W5, below). Round eleven reads the free phrase only
> in the match's own clause and for everyone (Y3), and a print copy reached through the
> gap words as no doubt whatever digital copy the sentence names (Y10, below).*

> **Corrected after review (round 9), T5.** A LOW fail-open of the R8-O3 class (R9-O3): a
> buyer's stamp in words no form read, beside the copy's own CC line, was E2, and the
> buyer's copy was filed: "This copy was purchased by …", "Downloaded on 2 March 2026 by
> Jane Doe", "Licensed user: …", "Prepared for: …", "Licencee: …" and "This copy issued
> to …" with no colon. Each is now a loose stamp, a licence conflict (above), with
> "bought by" and "licensed by" a name, and a copy, a report or a document "purchased,
> bought or downloaded by". "Licencee" is the one misspelling in the review's battery,
> read with "licensee" as `licen[cs]ee`. The build reads the ruling in four places, each
> holding more. "Prepared for:" also takes specifically and especially. The date in
> "downloaded on <date> by" may be one to five words. The copy's "was downloaded by" has
> no quantity exception, so "This report was downloaded by more than 20,000 readers" is
> held now, while "Last year's edition was downloaded by …" still files. And "licensed
> by" a capitalised name holds in prose too: "operators licensed by CITRA", and "This
> report is licensed by Ferrum Research under CC BY 4.0", which is the report's own
> open release, held for a reviewer. Pinned by
> `test_more_of_a_buyers_stamps_words_are_a_licence_conflict` (alone and beside a CC
> line) and, end to end, `test_a_buyers_stamp_in_more_words_beside_a_cc_line_holds_the_copy`
> (the review's six probes inverted, each held `licence_conflict`);
> `test_a_purchase_or_a_download_said_of_no_copy_is_still_nothing` is the control, and
> so is the review's looser "Licensee:" form beside a CC line, still held. *Round ten
> keeps "purchased by", "bought by" and "downloaded by" only with the document as their
> subject and a name or an email address after them, and drops "licensed by", so
> "operators licensed by CITRA" and "This report was downloaded by more than 20,000
> readers" are nothing again (W6, below). Round eleven makes a purchase or a download "by"
> a name in a stamp's place, whatever its subject, a username or an account's id after
> the document's own purchase, "licensed by" a publisher "to" a name, and "Licensed to"
> a name with no colon licence conflicts (Y5 and Y6, below).*

> **Corrected after review (round 9), T6.** A LOW fail-open of the R8-O4 class (R9-O4):
> members narrowed in words S9 did not list read as no audience, and the members' copy
> was filed on E1: "in good standing", "upon payment of the annual fee", "member
> institutions: Ferrum Pro subscribers", "under their Ferrum Pro licence". Each is now a
> restricting word read since round seven, so by T1 the line is a licence conflict, held
> (above). The build reads the ruling in one place, beyond its examples: more payment
> phrases (after, against, following, subject to, with a payment) and fee words (an
> access, a joining, an entry, a licence fee), bare "paying" and "fee-paying", a dash as
> well as a colon before a subscription's word, and "under" a licence, a subscription, a
> membership or an account with up to four words before it. One consequence holds more:
> "to member countries under a Creative Commons licence" is held now. Pinned by
> `test_a_members_exclusion_narrowed_in_words_round_7_did_not_read_is_a_licence_conflict`
> (with T1) and, end to end,
> `test_a_members_copy_narrowed_in_words_round_8_did_not_list_is_held` (the review's four
> probes inverted, each held `licence_conflict`). *Round ten reads no named open licence
> in "under … licence", nor "account for" or "pay attention" as narrowing, so "to member
> countries under a Creative Commons licence" files again (W6, below). Round eleven reads
> "account" after a determiner as the noun, which narrows: "with an account for the
> Ferrum Pro portal" is held again (Y7, below).*

> **Corrected after review (round 9), T7.** A LOW fail-open at unit level, of the R8-O2
> class (R9-O7): a zero that no form rules 2a to 2d list put on sale was still nothing:
> "Member price USD 0", "Price for members USD 0", "Subscriber price — USD 0.00", "USD 0
> for subscribers", "Members USD 0 | Non-members on request". A zero is now clean only in
> a shop's furniture: on a line or in a cell that names a basket, a cart, a bag, a total,
> a subtotal or a checkout, and no price, member, subscriber or "on request" (above).
> Every other zero is a doubt. "Your basket: £0.00", "Total EUR 0,00" and a navigation's
> "Cart £0.00" stay nothing. The build reads the ruling in three places, each holding
> more: the furniture word must be in the amount's own cell; the words that put a zero on
> sale count anywhere on its line, and include "pricing", "membership" and
> "subscription"; and round eight's condition still applies, so no sale form and no
> price label may be put to the zero. Pinned by `test_a_zero_is_clean_only_in_shop_furniture`
> (the review's five lines and a basket's total "at the member price", beside its
> furniture controls: "Your basket: £0.00", "Total EUR 0,00", "Subtotal: USD 0.00" and a
> navigation's "Cart £0.00") and, end to end, `test_a_members_zero_outside_shop_furniture_holds_the_report`.

> **Corrected after review (round 9), T8.** A LOW fail-open of the R8-O6 class (R9-O2):
> more currency forms no reader knew, so a price label beside them was a clean page, and
> the report filed: "Rs." (India), "Dhs." with its full stop, "السعر: 18,500 ريال",
> SEK, PLN, KRW and RMB, and at unit level the rest of the IMF list's codes and signs.
> India is in scope. Each is an amount now (above): under "Price:" each walls, and on a
> free page each is a doubt. JD, LE, Tk, Ft, "Fr." and "SFr." are not added, as ruled,
> each a common word, initials or a title, so a page priced in JD or LE still files (*What
> this does not do*). The build reads the ruling in three places. The new codes, signs
> and Arabic forms read after any number, with no guard against a number that follows
> them, which holds more: "2025 ₩4.9 trillion" is a doubt, where "2025 $4.9 billion"
> counts. "Rp." takes its stop, as "Rs." does. And Arabic's own separators ("٬", "٫")
> count inside a number; Arabic-Indic digits already did. Pinned by
> `test_more_currency_forms_are_amounts` and, end to end,
> `test_a_price_in_more_currency_forms_files_nothing` (the review's probes inverted: six
> refused under "Price:", the Arabic page held `doubt_on_page`);
> `test_a_currency_form_too_common_a_word_to_read_is_still_no_amount` pins the ruled
> residual, and the review's control under a form the reader knew still refuses. *Round
> ten reads the ISO codes that are also words as a doubt at most beside a bare one- or
> two-digit number, and as no amount fused to it, so "COP28" and "NIS2" hold nothing
> (W1, below).*

> **Corrected after review (round 9), T9.** A LOW fail-closed that round eight's S7
> brought in (R9-C4): its named currencies and two-letter codes read before any number,
> and its three-letter forms in any case, so "Euro 5 diesel", "Euro 6 emission standards"
> and "Euro 2024" read as amounts, as did the postcode "RO 010101" and "Try 14 days of
> Ferrum Pro free", and each held a free report. A named currency or a two-letter code
> before a bare number of one or two digits, a year from 1900 to 2100, or five digits or
> more with no separator is now no amount, and TRY, MAD, JOD and MYR are read in capitals
> only (above). This reverses round eight's reading of the three-letter forms, as the
> ruling names; Dhs stays in any case. After the number the words read as before, and an
> ISO code or a sign is untouched: "USD 1995", "$2000" and "€2024" are amounts, and "RM
> 204", "304 SR" and "4 TL" stay doubts, as ruled. The four probes now file, the move the
> ruling names. Pinned by
> `test_an_ordinary_word_before_a_small_number_a_year_or_a_long_one_is_no_amount` and,
> end to end, `test_an_ordinary_word_read_as_an_amount_no_longer_holds_a_free_report`
> (the review's four probes inverted, each filed);
> `test_an_amount_beside_an_ordinary_word_is_still_an_amount` is the control. *Round ten
> lets a strict sale form put to such a token make it a price again, so "Price: KD 75 per
> user" walls, and a sale word near it alone a doubt (W1, below). Round eleven makes SR,
> QR, KD, BD and RO before one or two digits a doubt wherever no sale form reaches them,
> so "Exit SR 12" holds a free report now, and walls a guarded token only under a sale
> (Y1 and Y2, below). Round twelve guards only the three shapes that may be no currency at
> all, and reads a code before a year-like number or five digits, and a currency word
> before five digits, as an amount like "USD" (G1, below).*

> **Corrected after review (round 9), T10.** A fail-closed MEDIUM by its count (R9-C3):
> rule 1's closed list of units lacked the units of whole markets, so a market's figure
> counted in them was held even with a market verb before it: "AED 1,450 per sq ft",
> Dubai real estate's standard unit, "per square metre" and "/m²", "USD 105/dmt", iron
> ore's, "/troy oz", "per liter", "$1.2T" and "$4.9B", and at unit level "lakh crore",
> "Mrd", "/FEU", "per room night", "per 40ft box" and "GDP per capita … USD 4,950". The ruling
> named the units, a move toward filed (above), and round eight's five S1 examples ("per
> sq ft", "per square metre", "per room night", "per available room", "per 40ft box")
> are clean now. "Lakh" alone, "K" and "k" are not added, because an Indian or a small
> report's price is counted in them. The build reads the ruling in its narrowest form:
> "m²" counts only after "/" or "per", and a hotel's, a box's, a head's and a share's
> units only after "per"; "metric tonne" without "dry" is still no unit; and a unit
> before the amount counts nothing, so "GDP per capita USD 4,950" is still a doubt.
> Pinned by `test_more_of_a_markets_units_make_a_figure_clean` (round eight's five S1
> examples among them) and, end to end,
> `test_a_market_figure_in_more_of_a_markets_units_files_the_free_report` (the review's
> six probes inverted, each filed); `test_a_figure_in_a_unit_still_unlisted_is_still_a_doubt`
> is the control.

> **Corrected after review (round 10), W1.** A fail-open the integrator rated MEDIUM
> (R10-O1; LOW at the review's rating), which T9 brought in, and a MEDIUM fail-closed that
> T8 brought in (R10-C1). T9's guard read a Gulf two-letter code or a currency word before
> one or two digits, a year-like number or a long bare number as no amount whatever
> stood beside it, so a selling page that priced its report "Price: KD 75 per user",
> "Price: BD 95 (single user)", "Single-user PDF - RO 96", "Price: SR 18500 per user",
> "QR 18500 per seat", "Price: RM 1999", "Get the full report for TL 2000" or "Price:
> riyals 18500" was clean, and E1 filed the sold report; round eight had refused all
> eight. The other way, T8's ISO codes that are also words read as a strong sale before
> one or two digits under a singular price label or a sold-by word: "The price of RON 95
> petrol rose to RM 2.05 per litre in 2025", "Price: RON95 petrol is subsidised", "Cost
> of NIS2 compliance for Gulf banks: USD 1.2 billion" and "Edition: COP 28 special"
> refused free reports, and on a refresh the RON 95 page withdrew a report a reviewer had
> approved. Now a sale form decides a guarded token (above): rule 2's strict forms and
> the forward window make it a price, read by rules 1 and 2 as any amount is, and
> everywhere else T9 stands. And the IMF list's codes beside a bare one- or two-digit
> number are a doubt at most, read after rule 1, never a sale; fused to the digits they
> read no amount, a move toward filed the ruling names, while the codes read before round
> nine and every sign are unchanged. The build started from the review's tested patch,
> which moved exactly its 13 target cases and none of the four survey tables on a scratch
> copy, and read the ruling in three places beyond it. A token that only a sale word
> within three words in its own sentence puts on sale is a doubt, where the patch walled
> it ("The Euro 2024 edition", "pay SR 50 a month", "KD 75 + VAT"), which moves those
> from filed in round nine to held. The guarded pass reads as the amount rules do: rule 1
> first, so "Cost: SR 50 million" stays clean where the patch walled it, and a zero or a
> print copy alone put on sale is a doubt. And an IMF-list code after a bare small number
> ("95 RON") is a doubt too, where a sale form put to it refused it before, though the
> ruling names only "before"; the
> fused no-amount reading covers a code before the digits alone, and "Rs" and "Rp" are
> unchanged. The eight R10-O1 probes now refuse; of the four R10-C1 probes, the RON 95
> price and COP 28 are held `doubt_on_page` and the fused RON95 and NIS2 file; and the
> refresh leaves the approved entry active, its bytes unwalled. Pinned by
> `test_a_gulf_code_or_a_currency_word_before_a_bare_number_a_sale_form_is_put_to_is_a_wall`,
> `test_a_guarded_token_is_a_wall_only_under_a_strict_sale_form` (its controls "Order a
> print copy for KD 15", "Cost: SR 50 million", "Exit SR 12" and "Euro 2024 drew record
> crowds"), `test_an_imf_list_code_before_a_small_number_is_a_doubt_at_most` and, end to
> end, `test_a_price_in_a_gulf_code_before_a_bare_number_under_a_sale_form_refuses_the_report`
> (the review's eight probes inverted, each refused `paywalled`),
> `test_an_imf_list_code_that_is_a_word_never_refuses_a_free_report` (two filed, two held,
> no `PaywallRecord` written) and
> `test_a_refresh_reading_a_word_code_or_the_public_never_withdraws_an_approved_report`;
> `test_an_iso_code_from_before_round_9_a_sign_or_a_larger_number_still_walls` is the
> control, and so are the review's "KD 75.000", "KWD 75" and "SR 18,500", still refused,
> and its fuel-line control, still held. *Round eleven walls a guarded token only under a
> sale: "for" only in a sentence with a sale verb, and a price label ending in "of", and a
> currency word under any label or sold-by word, only doubt it, so "Price: riyals 18500"
> is held now; it makes SR, QR, KD, BD and RO before one or two digits a doubt wherever
> no sale form reaches them, which reverses "everywhere else T9 stands" for those five;
> and it reads an IMF-list code before a space and three digits ("SEK 49 500") as one
> amount again (Y1 and Y2, below). Round twelve re-rules the guard as one scheme: only a
> code before one or two digits, a currency word before one or two digits or a year, and
> the postcode are guarded, every other token is an amount read as "USD" is, so "Price:
> riyals 18500" is refused again; and only the code before one or two digits ever walls,
> under a strict form (G1, below).*

> **Corrected after review (round 10), W2.** A MEDIUM fail-closed that every tree had
> (R10-C2): P-C2's exclusions reached only the file's subscriber's line, and C5 read only
> "members and the public" on the page, so a free page's "The full report is available
> to members of the public free of charge", and "… to members and non-members alike", was
> the page's "available to members", a wall. The free report was refused, and a refresh
> withdrew one a reviewer had approved. P-C2's exclusions are now read on the page by the
> file's own two steps (above): narrowed in round seven's words a wall as before,
> narrowed only in words read since a doubt, and otherwise the public, a move toward
> filed the ruling names. And a title's "Purchase Study" or "Purchase Report", with no
> article and no "full", walls only as the whole text of a link or a button; in running
> text it is a doubt, so "Our 2026 Car Purchase Study is free to download" is held, not
> refused. The build reads the ruling in two places. The exclusions leave alone what C5
> already reads: "members of the public" before a sector, a service, authorities or
> bodies stays members on the page, as C5's own form keeps them, and "all (its) members
> and the public" is C5's. And the title words are "Purchase Report", "Purchase Study"
> and "Purchase Publication" alone. "Premium Report" was tried among them and reverted,
> because it reopened a round-one fix of the paywall's wording ("Premium report.
> Purchase to download." read as no wall, and its report was filed) and broke the first
> review's control of it; "Premium report"
> stays a wall everywhere, and an insurer's free "Gulf Insurance Premium Report 2026"
> still refuses (*What this does not do*). "Buy report" stays a wall, as T4 ruled. Round
> one's "Purchase report: USD 4,950" probe still fails, now quoting the amount's sale
> rather than the bare "Purchase report". Re-fixtured with a comment:
> `test_a_sale_the_text_reader_cannot_see_is_a_wall` (round four) no longer lists
> "Purchase report", which moved to the new title-word test as a doubt. Pinned by
> `test_a_pages_members_of_the_public_are_no_members_wall_or_doubt`,
> `test_a_pages_members_of_the_public_narrowed_again_keep_their_audience`,
> `test_a_titles_purchase_report_walls_only_as_a_links_whole_text` (a link's and a
> button's whole text, the article forms and "Premium report" still wall) and, end to
> end, `test_a_free_page_naming_members_of_the_public_files_its_report` (the review's two
> probes inverted, each filed), the refresh test under W1, and
> `test_a_titles_purchase_study_in_running_text_holds_and_never_refuses` (held
> `doubt_on_page`, no `PaywallRecord` written). *Round eleven reads a capitalised "Public"
> before another capitalised word as a body's name, no public, so "members of the Public
> Relations Society" walls again, and a sale's terms after an exclusion as narrowing it to
> a doubt (Y4); and it reads an insurer's "Premium Report" as a doubt, so "Gulf Insurance
> Premium Report 2026" is held, not refused (Y9, below). Round twelve names a body only
> before a body's noun, so title-case "Members of the Public Worldwide" is the public
> (G5), lets a sale term narrow only as an access's term (G4), and reads an insurer's
> "Premium Study" or "Survey", and a premium title said to be free, as doubts (G8,
> below).*

> **Corrected after review (round 10), W3.** Two LOW fail-opens of the R9-O4 lineage
> (R10-O2 and R10-O3); round eight refused these shapes and round seven filed them.
> Members narrowed in words T1's lists lacked read as no audience, and the members' copy
> was filed on E1: "member institutions which have purchased a Ferrum Pro seat", "… that
> purchase Ferrum Pro", "…, which hold a Ferrum Pro seat" and "members of the public, who
> are Ferrum Pro clients". A negation read within three words cancelled a restricting word
> it did not govern ("…, not individuals, subscribing to Ferrum Pro", "… without delay that
> subscribe …"), and "… listed as Ferrum Public only" was read as "the public". On a page,
> "members and the public who are Ferrum Pro clients", "… that buy the Ferrum Pro package"
> and "… only after they subscribe" were the public, and E1 filed the report. The words of
> a purchase, buying, a seat, clients, customers and a package now restrict (above), so by
> T1 each line holds; a negation must stand right beside its word, which reverses the
> reach of round nine's reading that a negation within three words counts; and T1.4's
> exception needs "public" in lower case after "the", "the general" or "members of the",
> and never applies when a restricting word follows later in the clause. The build reads
> the ruling in three places. The new words are relative-clause words, read also by the
> later-word check of T1.4, and are not restricting phrases anywhere in a clause. The
> negation is checked before both a phrase's start and its last word, so "not logged in"
> and "with no login" both count, and the words after it may follow a comma. And round
> seven's own step keeps round nine's broad public exception, so what the narrower
> exception lifts is a conflict on the file or a doubt on the page, never refused:
> "members of the Public only" and "… the public only after they subscribe" are
> conflicts, where read literally the ruling would make them round seven's subscriber's
> copy. Pinned by
> `test_a_members_exclusion_narrowed_in_words_round_9_did_not_read_is_a_licence_conflict`,
> `test_a_restricting_word_negated_right_beside_it_narrows_nothing` ("with login optional"
> beside five negations that already narrowed nothing),
> `test_members_and_the_public_narrowed_in_words_round_9_did_not_read_are_a_doubt` and, end
> to end, `test_a_members_copy_narrowed_in_words_round_9_did_not_read_is_held` (the review's
> seven probes inverted, each held `licence_conflict`) and
> `test_members_and_the_public_narrowed_in_words_round_9_did_not_read_hold_the_report`
> (its three page probes inverted, each held `doubt_on_page`); the review's control in
> round seven's own words still refuses.

> **Corrected after review (round 10), W4.** A LOW fail-open all three trees had (R10-O4),
> and the review's observation on T2. An exclusive-use stamp with no capitalised name read
> as nothing, so the copy's own CC line beside it was E2: "This copy is for the sole use of
> jane.doe@gcb.example." and "… exclusive use of gulf commercial bank." filed buyers'
> copies. And T2's subject list held two genuine stamps round eight had refused, "This
> licensed copy is for the exclusive use of Gulf Commercial Bank PJSC" and "These copies
> are …", which approve then let through, because it refuses a licensed copy alone. The
> document's own words now take an optional licensed, single-user or personal and the
> plurals copies, documents, reports, pages and files, so those lines, and "These pages are
> for the sole use of <bank>", are licensed copies again; and what follows "use of" decides:
> a capitalised name or an email address refuses the copy, and anything else ("the
> recipient", "the subscriber", "the client named on the cover", a name in lower case) is a
> licence conflict, held (above). "Pages" reverses round nine's T2 reading. The build reads
> the ruling in one place, which refuses more: "these" is a determiner too, and "the" may
> stand before the capitalised name as before; only the ruled plurals are read.
> Re-fixtured with a comment: "These pages are for the sole use of Gulf Commercial Bank
> PJSC" moved from
> `test_is_for_the_exclusive_use_of_said_of_anything_but_the_document_is_a_conflict` to
> the new copy test. Pinned by
> `test_the_document_with_its_adjective_or_plural_for_a_named_users_use_is_a_licensed_copy`,
> `test_the_document_for_the_use_of_no_capitalised_name_is_a_licence_conflict` and, end to
> end, `test_an_exclusive_use_stamp_with_no_capitalised_name_beside_a_cc_line_files_nothing`
> (the review's two probes inverted: the email address refused `paywalled`, the name in
> lower case held `licence_conflict`). *Round eleven keeps only the singular document
> strict: the plurals, "these" and "pages" are licence conflicts whatever follows "use of",
> so "These copies …" and "These pages …" are held again, and "The files are for the
> exclusive use of Saudi Aramco engineers" no longer refuses a free report (Y8, below).*

> **Corrected after review (round 10), W5.** A LOW fail-open of the R9-O1 class all three
> trees had (R10-O5), and T4's part of a LOW fail-closed (R10-C4). T4's forms were matched
> word for word, so one word more escaped them: "Become a Ferrum Pro member to read the
> full report", "Subscribe today to read the full report", "Sign up now to download the
> report" and "The full report is included in your Ferrum Pro subscription" left selling
> pages clean, and E1 filed what they sold. The other way, "Order a print copy", "Order
> your copy free of charge", "Contact us to order printed copies" and "The report is
> available to all customers free of charge" held free reports. Up to three words may now
> stand between T4's verb phrase and its object or purpose clause, "included in your …
> subscription", "buy access to" and "reserved for members" are doubts, and neither a
> print copy alone nor a copy its sentence says is free is a doubt (above); the last two
> are moves toward filed the ruling names, and `development_bank`, one of the survey's 33
> shapes, files again. "Get your copy (now)" is not added, a residual the ruling keeps.
> The build reads the ruling in four places. Before an object none of the three words may
> be a preposition, a conjunction or a copula, or "In order to report emissions" would be
> a doubt; the purpose clause's gaps take any words. Round nine's "to purchase a copy" is
> folded into the object form. "Reserved for our …" counts. And a print copy is exempt
> only when its sentence names no digital one, so "Order a print copy or the PDF" is still
> a doubt. Re-fixtured with a comment: "Order a print copy." moved from
> `test_the_plain_words_of_a_sale_are_a_doubt` to the new no-doubt test. Pinned by
> `test_t4s_words_with_three_more_and_three_more_forms_are_a_doubt`,
> `test_t4s_words_for_a_print_copy_or_a_free_one_are_no_doubt` and, end to end,
> `test_a_selling_page_asking_in_t4s_words_with_more_holds_the_report` (the review's four
> probes inverted, each held `doubt_on_page`, no `PaywallRecord` written) and
> `test_a_free_page_selling_its_print_copy_or_giving_its_copy_free_files_the_report`.
> *Round eleven frees a match only by a free phrase in its own clause with no audience
> after it, so "Purchase a copy, free of charge to subscribers" is a doubt again (Y3), and
> reads a print copy reached through the gap words as no doubt whatever digital copy its
> sentence names, so "Download the free PDF or order a printed copy from our bookshop"
> files, as round nine filed it (Y10, below).*

> **Corrected after review (round 10), W6.** A LOW fail-closed (R10-C3), the rest of R10-C4,
> and round nine's readings beyond T5 and T6. T5's loose stamps held free reports for
> their own prose ("The stake was bought by Saudi Aramco in 2025", "The mill was purchased
> by Emirates Steel Arkan", "Telecom operators licensed by CITRA", "This report is
> licensed by Ferrum Research under CC BY 4.0"), and T1 and T6 held free release lines
> ("member countries, which account for 80% of world output", "…, which pay close
> attention to its forecasts", "…, paying particular attention to small states", "… to
> member countries under a Creative Commons licence"). "Purchased by", "bought by" and
> "downloaded by" are now stamps only with the document as their subject and a
> capitalised name or an email address after them, so a number after "by" is nothing and
> "This report was downloaded by more than 20,000 readers" files again; "licensed by"
> leaves T5 entirely, "licensed to" staying the strict stamp; "account for" and "pay (close,
> particular or special) attention" restrict nothing; and T6's "under … licence" never
> counts a named open licence (above). This reverses round nine's readings that "licensed
> by" a name and the copy's "was downloaded by" whatever followed are loose stamps, and that
> "under a Creative Commons licence" narrows. "Prepared for:" stays a licence conflict,
> as the integrator accepted: "Prepared for: Ministry of Economy" still holds a
> government-commissioned free report. The build reads the ruling in two places. A
> capitalised purchase label opening its line ("Purchased by jane.doe@…", "Bought by
> <bank>") stays a conflict, where read literally the ruling makes it nothing; and "the"
> may stand before the name after the document-subject form. And only "pay" and
> "paying" are exempt before attention, not "pays" or "paid". Re-fixtured with a comment:
> "Licensed by Gulf Commercial Bank PJSC for internal use" moved from
> `test_more_of_a_buyers_stamps_words_are_a_licence_conflict` to the new nothing test.
> Pinned by `test_t5s_and_t6s_words_in_a_free_reports_prose_are_nothing` and, end to end,
> `test_a_free_reports_prose_in_t5s_words_files_it` (the four of the review's probes the
> ruling names, each filed);
> `test_t5s_stamps_with_the_document_as_subject_and_t6s_narrowing_still_hold` and
> `test_a_free_reports_prepared_for_line_is_still_held` are the controls, and so is the
> review's same report without the line, still filed. *Round eleven reads a buyer's stamp
> in a stamp's place again, whatever its subject: "purchased by" a name after a separator
> or a document's noun, a username or an account's id after the document's purchase, and
> "licensed by" a publisher "to" a name are licence conflicts (Y5); and "account" after a
> determiner is the noun, which narrows (Y7, below). The stake, the mill, the operators
> and "licensed by … under CC BY" still file.*

> **Corrected after review (round 10), W7.** A LOW fail-closed: the shapes round nine left
> refused because T3 and S8 ruled them strict. A bullet started the line for every strict
> form but the bare "Licensee:", so a key-facts list's "• For the sole use of NEOM's
> construction traffic, …", "- for the exclusive use of the Saudi Ports Authority's tugs"
> and "• Downloaded by Gulf banks and regulators, …" were buyers' stamps; and a
> "Licensee:" row with any field naming a user, a seat, a licence's number or a copy was
> one too, so a regulator's register ("Licensee: Etisalat | Licence number: 001 | Expiry:
> 2030", "Licensee: du | Users: 9.2 million", "Licensee: Zain KSA | Copy of licence
> available on request") refused free telecom reports, and the startup sweep would have
> withdrawn an approved one and walled its bytes. After a bullet every strict form is now
> a licence conflict, held, but the document-subject form and the "| field" row; and that
> row is strict only by an order's or an invoice's number or id, a download's date or id,
> or a copy's number (above). R8-O3's "Licensee: Gulf Commercial Bank PJSC | Order no:
> 77812" is still refused. The build reads the ruling in two places, each holding more.
> An order's or an invoice's field may be a value with a digit as well as a no., a
> number, an id or a #, so "Invoice 2026-0412" stays strict; "| Downloaded by: Jane" is a
> conflict; and a bare "Licensee: <name> | <anything>" line is no longer the bare strict
> form ("| Riyadh" holds). And every strict form's body is read in the loose forms after
> a bullet, explicitly: without that, "* Downloaded by: j.smith" read as nothing, and was
> E2 beside a CC line. Re-fixtured with a comment:
> `test_a_stamp_in_its_strict_label_form_is_a_licensed_copy` no longer lists "* Downloaded
> by: j.smith", "· For the exclusive use of Gulf Commercial Bank PJSC", "Licensee: Gulf
> Commercial Bank PJSC | Licence ID: GCB-4471 | Date: 2026-03-02" or "Licensee: Gulf
> Commercial Bank PJSC | Seat 3 of 5", which moved to the new conflict test; "• Licensee: …
> | Order no: 77812" and "Licensee: … | Invoice 2026-0412" stay. Pinned by
> `test_a_bulleted_stamp_or_a_licensee_row_with_no_stamps_field_is_a_licence_conflict`
> (alone and beside a CC line) and, end to end,
> `test_a_free_reports_bulleted_fact_or_licensee_row_holds_it` (the bulleted fact, the
> bulleted sole use, the Users row and the licence-number row, each held
> `licence_conflict`) and
> `test_the_startup_sweep_keeps_an_approved_report_whose_bulleted_fact_round_9_refused`
> (left active, nothing walled, no `PaywallRecord` written);
> `test_a_licensee_row_with_a_stamps_field_and_an_unbulleted_stamp_still_refuse` is the
> control. The six lines of the review's battery the ruling names read "conflict" now,
> and R8-O3's row "copy".

> **Corrected after review (round 11), Y1.** A MEDIUM fail-open (R11-O1), the rest of
> R10-O1, which round nine brought in and round eight held: W1 left T9's guard standing
> wherever no rule-2 form was put to a Gulf code, so a shop's own price element
> (`<p class="price">KD 75</p>`), a definition list (`<dt>Price</dt><dd>BD 95</dd>`),
> "Price KD 75", "Prices from RO 96 for a single user", "Members: KD 50 | Non-members: KD
> 75", "The report is priced at KD 75" and "Annual subscription: KD 75" were clean pages,
> and E1 filed the sold report, where the same price in KWD held it. And the IMF list's
> codes before a space-thousands group ("Price: SEK 49 500", "NOK 49 500 per user", "CZK 95
> 000") read as the word-like "SEK 49", a doubt, so the sold report was held where round
> nine refused it. Now SR, QR, KD, BD and RO before a bare one- or two-digit number that
> neither a sale form nor a sale word reaches are a doubt, as round eight read them, and a
> code before one or two digits, a space and exactly three digits is one amount, read by
> rules 1 and 2 as round nine read it (above); "Price: SEK 49 500" walls again, a move
> toward refused the ruling names. TL, RM, the currency words, a year-like number and a
> long bare number are unchanged, rule 1 is still read first ("SR 50 billion", "QR 18
> million" are counted), and R9-C4's shapes ("Euro 5 diesel", "Euro 2024", the postcode)
> and the trial offer still file. As the ruling accepts, a free report that writes such a
> code before a small number in another sense is held: "Exit SR 12 leads to the port",
> "The KD 99 survey covered 12 states" and "Report for RO 2 desalination plant". The build
> reads the ruling in three places, each holding more: "KD 0" with no sale form is a
> doubt, with no shop-furniture exemption in the guarded pass; a fused "KD75" with no form
> is a doubt too; and the space-thousands amount is still read as "SEK 49", with " 500"
> after it, so rule 1 never meets "500 tonnes" and "SEK 49 500 tonnes" is a doubt rather
> than a market's figure, any space but a line break counting as the space, as round
> nine's reading did. Re-fixtured with a comment: "Exit SR 12 leads to the port." and "The KD 99
> survey covered 12 states." moved from
> `test_an_ordinary_word_before_a_small_number_a_year_or_a_long_one_is_no_amount` (T9) and
> `test_a_guarded_token_is_a_wall_only_under_a_strict_sale_form` (W1) to the new doubt
> test. Pinned by `test_a_gulf_code_before_a_small_number_with_no_sale_form_is_a_doubt`,
> `test_an_imf_list_code_before_a_space_thousands_group_is_one_amount` (its two cases with
> no English price label, "Pris: SEK 49 500 exkl. moms" and "SEK 49 500 for a single
> user", round nine's doubts, held on both trees) and, end to end,
> `test_a_gulf_price_beside_no_sale_form_holds_the_report` (the review's seven probes
> inverted, each held `doubt_on_page`, no `PaywallRecord` written);
> `test_t9_stands_for_currency_words_the_postcode_and_rule_1` (so named since round twelve)
> is the control, and so is the review's same price element in KWD, still held. *Round
> twelve guards only the ambiguous tokens: TL and RM before one or two digits join this
> doubt, and a Gulf code before a year-like number or five digits is an amount read as
> "USD" is, so a shop's `<p class="price">SR 18500</p>` holds the report too (G1, below).*

> **Corrected after review (round 11), Y2.** A MEDIUM fail-closed of R10-C1's class
> (R11-C1), which round eight had too and round nine filed: W1's guarded wall read a
> currency word or a Gulf code under any of rule 2's forms as a price, so "This report
> examines demand for Euro 6 trucks in the Gulf", "Sponsorship spending for Euro 2024 is
> analysed in this report", "The cost of Euro 7 compliance", "The price of Euro 95 petrol
> rose …" and "Edition: Euro 2024 special" refused free reports, an emission standard, a
> petrol grade and a tournament read as prices; and on a refresh the Euro 6 page withdrew a
> report a reviewer had approved. Rule 2c's "for" now walls a guarded token only in a
> sentence with a sale verb, never for naming a report alone; a currency word under a
> price label, a sold-by word, a head label or the Licence heading is a doubt, never a
> wall, "for" in a buying sentence and the forward window still walling it; and a price
> label ending in "of" puts a guarded token in doubt only (above). "Price: riyals 18500"
> moves from refused to held, the one move of R10-O1's shapes the ruling names; the other
> seven stay refused. The build reads the ruling in three places. A label ending in "of"
> never walls on its own, but a sold-by word beside it still does ("The price of KD 75
> per user"). "Get the facts on spending for Euro 2024 in our report" still refuses,
> because "Get" is a sale verb and the ruling keeps rule 2c with a sale verb as a wall.
> And "Download the full report for KD 75", whose "for" names a report and no sale verb,
> moves from refused to held, a Gulf code before a small number with no wall form being
> Y1's doubt. Re-fixtured with a comment: "Price: riyals 18500" moved from
> `test_a_gulf_code_or_a_currency_word_before_a_bare_number_a_sale_form_is_put_to_is_a_wall`
> and from
> `test_a_price_in_a_gulf_code_before_a_bare_number_under_a_sale_form_refuses_the_report`
> to the new tests. Pinned by
> `test_a_guarded_token_walls_only_under_a_sale_and_a_currency_word_only_doubts` and, end to
> end, `test_a_euro_standard_or_a_currency_word_under_a_rule_2_form_never_refuses` (the
> review's five probes inverted and the riyals price: "demand for Euro 6" and "spending for
> Euro 2024" filed, the other four held `doubt_on_page`, no `PaywallRecord` written) and
> `test_a_refresh_reading_demand_for_euro_6_never_withdraws_an_approved_report` (the
> approved entry stays active and approved, its bytes unwalled);
> `test_a_guarded_token_under_a_sale_verb_a_forward_sale_or_a_strict_form_still_walls` is
> the control, and so is the review's same standard with no sale form, still filed. The
> accepted residual "Licence: SR 22 filings", still a wall at unit level, is pinned by
> `test_a_licence_heading_before_a_gulf_code_still_walls_as_round_8_read_it`. *Round twelve
> re-rules the guarded tokens (G1, below): "for" beside a report noun alone is a form again,
> a doubt, so "demand for Euro 6" and "spending for Euro 2024" are held rather than filed;
> a currency word and the postcode never wall, under "for" with a sale verb included; a
> code before one or two digits walls under "for" only beside both a sale verb and a report
> noun; and a currency word before five digits or more is an amount like "USD", so "Price:
> riyals 18500" is refused again.*

> **Corrected after review (round 11), Y3.** A LOW fail-open of round ten's own (R11-O2;
> round nine held these shapes): W5's free phrase anywhere in the T4 match's sentence
> cancelled its doubt, whatever it was said of, another object or an audience, so "Contact
> our sales team to buy the report, free of charge for subscribers", "Buy the report, or
> download the executive summary for free", "Purchase a copy, free of charge to
> subscribers" and "Order your copy of the report, or read the summary online for free"
> left selling pages clean, and E1 filed what they sold. The phrase now frees the match
> only in its own clause, with no comma, semicolon, colon, dash or "or" between them, and
> only where no audience follows it, as F6 reads "free" on the file (above). The build
> reads the ruling in two places, each holding more. The phrase may stand before the match
> or after it, and a spaced hyphen counts as a dash. And four unit shapes that round ten
> and round nine read as clean are now doubts, a deviation toward held: "… reserved for
> members, free of charge", "Buy access … for free with a Ferrum Pro trial" ("with" names
> an audience), "Buy the print edition or download the PDF for free" (an "or" stands
> between them, and an edition is no print copy the exemption reads) and "Sign up today …,
> free of charge to members". No W5 test moved. Pinned by
> `test_a_free_phrase_frees_t4s_words_only_in_their_clause_and_for_everyone` and, end to
> end, `test_a_selling_page_whose_sale_words_share_a_sentence_with_a_free_phrase_holds`
> (the review's four probes inverted, each held `doubt_on_page`);
> `test_a_free_phrase_in_t4s_own_clause_for_everyone_still_frees_it` is the control, and so
> is the review's same sale words alone, still held. *Round twelve breaks the clause at
> "and", "with", "plus" and brackets too, and reads a condition after the phrase (if, as,
> when and the rest) as its audience (G3, below).*

> **Corrected after review (round 11), Y4.** A LOW fail-open of the R10-O3 class (R11-O3),
> new in round ten's W2; rounds seven to nine refused these shapes. The page's exclusions
> were read as the public unless round seven's words or a restricting word followed, and a
> sale's terms were none of those, so "The full report is available to members and
> non-members for a fee" ("… by subscription", "… on purchase", "… at a cost", "… via the
> shop", "… at member rates", "paying members and non-members") was the public; and the
> exclusions were read in any case, so "members of the Public Relations Society", "… of
> the Public Accounts Committee" and "… of the Public Investment Fund" were the public too.
> Each left a members' page clean, and E1 filed its report. A capitalised "Public" before
> another capitalised word now names a body, no exclusion, so the members' wall stands, a
> move back to refused the ruling names; and a sale's terms after the exclusion in its
> block narrow it the loose way, a doubt (above). The build reads the ruling in five
> places. "Paying", "paid" or "fee-paying" right before the exclusion counts, as the
> ruling's own "paying members" needs, though it says "after it". The terms' plurals
> count (fees, costs, rates, subscriptions, shops, packages). The terms are read through
> W3's negation, so "… members of the public at no cost" stays the public and files. The
> body's capitalised word must stand on the same line, and an all-capitals "PUBLIC" is
> read as no body. And neither change reaches C5's own "members and the public" or the
> file's subscriber's line, which read as round ten read them. Pinned by
> `test_a_pages_exclusion_naming_a_body_or_narrowed_by_sale_terms_keeps_its_members`
> (three bodies walled, seven sale terms a doubt) and, end to end,
> `test_a_members_page_narrowed_by_sale_terms_or_naming_a_body_files_nothing` (the review's
> four probes inverted: the three sale terms held `doubt_on_page`, the Public Relations
> Society refused `paywalled`);
> `test_a_pages_members_of_the_public_with_no_sale_term_are_still_the_public` is the
> control, W2's two free pages and their refresh still file, and the review's "available
> to members." still refuses. *Round twelve names a body only when its capitalised words
> end in a body's noun, so title-case "Members of the Public Worldwide" is the public
> again, and reads C5's "members and the public" by the same test (G5); and it lets a sale
> term narrow only as an access's term, adding a price, a charge and pricing (G4, below).*

> **Corrected after review (round 11), Y5.** A LOW fail-open of the R9-O3 class (R11-O4),
> new in round ten's W6; round nine held every shape. W6 made "licensed by" no stamp and
> "purchased by" one only after the document's own words with a capitalised name or an
> email address after it, so "This report is licensed by Ferrum Research to Gulf
> Commercial Bank PJSC", a footer's "© Ferrum Research 2026 · Purchased by
> jane.doe@gcb.example · 12 Oct 2026", "PDF purchased by Gulf Commercial Bank PJSC on
> 12/10/2026", "This edition was purchased by …" and a username after the document's
> purchase ("This copy was downloaded by jdoe", "… bought by gcb-treasury", "This report
> was downloaded by user 77812") were nothing, and beside the copy's CC line the buyer's
> copy was E2. "Licensed by" up to six words "to" a capitalised name or an email address,
> a purchase "by" a name in a stamp's place, and a username or an account's id after the
> document's own purchase are licence conflicts now, held, never refused; a quantity after
> "by" stays nothing (above). The build reads the ruling in one place that does not lean
> toward held, and declares it first. Read literally, "whatever the subject" re-holds two
> of W6's round-ten shapes ("The stake was bought by Saudi Aramco in 2025", "The mill was
> purchased by Emirates Steel Arkan"), which the round's rule says stay filed; so the
> subject is read as a stamp's place, whatever it is: a separator mid-line, the place
> right after a document's noun, or the document as subject. A company's purchase in
> prose with no stamp's place stays nothing, and so does a lower-case "purchased by"
> opening a line, a wrapped sentence as readily; reading the ruling literally would mean
> matching "purchased by" a name anywhere, which holds the stake and the mill again. The
> rest hold more: ":", "–", "—" and a spaced "-" count as separators; "study" is a
> document's noun too; "(" and "," end a username ("This copy was purchased by jdoe (Gulf
> Commercial Bank)"); an id needs a digit or an "@" unless it is the one token the rule
> reads; and quantity words ("thousands", "many") stay nothing. Pinned by
> `test_a_buyers_stamp_round_9_held_is_a_licence_conflict_again` (alone and beside a CC
> line) and, end to end, `test_a_buyers_stamp_round_9_held_beside_a_cc_line_files_nothing`
> (the review's four probes and its username inverted, each held `licence_conflict`);
> `test_a_companys_purchase_a_quantity_and_a_regulators_licence_stay_nothing` is the
> control, and so is the review's document purchased by a name beside a CC line, still
> held. The review's unit cases (jdoe twice, gcb-treasury, user 77812) read `conflict`, as
> at round nine. *Round twelve reads none of these forms in a sentence that names an open
> licence, needs a definite subject before "purchased by", and reads what follows "by" by
> the subject, so "This report was downloaded by jdoe." is nothing now; and it reads a
> purchase after a comma, a slash or a sentence's start as a stamp's place (G6 and G7,
> below).*

> **Corrected after review (round 11), Y6.** A LOW fail-open every tree had (R11-O5):
> "Licensed to Gulf Commercial Bank PJSC", with no colon and no subject, was no marker,
> so beside the copy's CC line it was E2, and the buyer's copy was filed. "Licensed to" a capitalised name, never the public, opening its line
> or cell, or after a separator, is now a licence conflict (above). The build reads the
> ruling in three places, each holding more: "—" counts as a separator, a bullet at a
> line's start counts as the line's start, and a lower-case "licensed to <Name>" opening a
> line is a conflict too. Pinned by
> `test_licensed_to_a_name_with_no_colon_in_a_stamps_place_is_a_licence_conflict` (a bare
> line, after "|" and "·", and bulleted, each alone and beside a CC line) and, end to end,
> by the "Licensed to" case of
> `test_a_buyers_stamp_round_9_held_beside_a_cc_line_files_nothing` (held
> `licence_conflict`). *Round twelve reads it as no stamp in a sentence that names an open
> licence, and reads "Licensed to" a name or an email address after a full stop, a comma
> or a slash as a conflict too (G6 and G7, below).*

> **Corrected after review (round 11), Y7.** A LOW fail-open at unit level (R11-O6), new
> in round ten's W6: the "account for" exemption caught the noun, so "… to member
> institutions with an account for the Ferrum Pro portal" named no audience, and the
> members' copy was E1's. After a determiner (a, an, the, one, your, our, their, each,
> every, per) "account" is the noun, and restricts, in the relative-clause words, in "with
> … an account" and in T6's "under their … account" (above); it is `conflict`, as round
> nine read it. The build reads the ruling in one place: only a determiner right before
> "account" counts, so "with a Ferrum Pro account for …" keeps the exemption, as round ten
> read it. "Member countries, which account for 80% of world output" stays nothing. Pinned
> by `test_an_account_after_a_determiner_is_the_noun_and_narrows` and, end to end,
> `test_a_members_copy_with_an_account_for_a_portal_is_held` (held `licence_conflict`).
> Both "with an account for" lines of the review's battery read `conflict`.

> **Corrected after review (round 11), Y8.** A fail-closed the integrator rated MEDIUM
> (R11-C4; LOW at the review's rating), which W4 named and round eight had too: W4's plural
> subjects made "The files are for the exclusive use of Saudi Aramco engineers", in a free
> report's prose, a licensed copy, so the report was refused, and the startup sweep
> withdrew an approved one and walled its bytes; "The reports …", "These documents …" and
> "The pages are for the exclusive use of <Capitalised name>" read the same way. Only W4's
> singular document subject, followed by a capitalised name or an email address, now
> refuses; the plurals, "these" and "pages" are licence conflicts whatever follows "use
> of" (above). This reverses W4's reading that "These copies …" and "These pages …" are
> licensed copies. Re-fixtured with its docstring:
> `test_the_document_with_its_adjective_or_plural_for_a_named_users_use_is_a_licensed_copy`
> no longer lists its five plural lines, which moved to the new conflict test. Pinned by
> `test_a_plural_exclusive_use_subject_is_a_licence_conflict` (alone and beside a CC
> line) and, end to end, `test_a_free_reports_plural_exclusive_use_line_holds_it` (held
> `licence_conflict`, no `PaywallRecord` written) and
> `test_the_startup_sweep_keeps_an_approved_report_whose_plural_exclusive_use_line_w4_refused`
> (the sweep changes nothing, and the approved entry stays active, its bytes unwalled,
> no `PaywallRecord` written).

> **Corrected after review (round 11), Y9.** A fail-closed every tree had, LOW to MEDIUM
> (round one's F2 trade-off, which round ten's W2 tried and reverted): round one's
> "Premium report" wall read an insurer's title as a sale, so a free "Gulf Insurance
> Premium Report 2026" on written premiums was refused. "Premium Report" with an insurer's
> word within two words before it is now a doubt, never a wall, and everywhere else round
> one's wall stands (above). The build reads the ruling in one place: only "Premium
> Report" is read, so "Premium Study", "premium research report" and "Motor Insurance
> Premium Study" stay round one's wall, and the insurer's word may stand one word or two
> before it. Round one's F2 tests and its `ok_f2a` control pass; one battery title that
> walled still walls, now on its body's "annual premium report", since "annual" is no
> insurer's word. Pinned by
> `test_an_insurers_premium_report_is_a_doubt_and_round_1s_wall_stands_elsewhere` (four
> insurers' titles a doubt; "Premium report. Purchase to download.", "Our Premium Report is
> available to subscribers" and "Get the Premium Report." still wall, on both trees) and,
> end to end, `test_an_insurers_premium_report_title_holds_a_free_report_and_never_refuses`
> (held `doubt_on_page`, no `PaywallRecord` written). *Round twelve reads "Premium Study",
> "Premium Studies" and "Premium Survey" as an insurer's titles too, three words back, so
> "Motor Insurance Premium Study" is held, and makes any premium title said in its own
> clause to be free a doubt (G8, below).*

> **Corrected after review (round 11), Y10.** A LOW hold of round ten's own (R11-C2): W5's
> gap words let "order a printed copy" match T4, and the digital copy its sentence also
> named, under the build's tenth deviation, made it a doubt, so "Download the free PDF or
> order a printed copy from our bookshop" held the free report round nine filed. W5's
> print-copy exemption now reaches through the gap words, whatever digital copy the
> sentence names (above), a move toward filed the ruling names; the direct object "a
> print copy" keeps the digital check. The inline links "Download PDF | Order a print
> copy" in one block stay held, as at round nine, an accepted residual, and so does "Order
> a print copy or the PDF". The build reads the ruling in one place: every shape the gap
> words reach returns to its round-nine state, so "Order a printed copy or the PDF" would
> file too, as round nine filed it, while "Order the printed report; the PDF is free to
> download" stays a doubt, its object a report, not a copy. Pinned by
> `test_a_print_copy_named_through_the_gap_words_is_no_doubt` (four shapes clean, the two
> residuals still doubts on both trees) and, end to end,
> `test_a_free_page_offering_a_printed_copy_through_the_gap_words_files_its_report` (the
> bookshop filed, the inline links held, a print copy in its own block filed). *Round
> twelve keeps the exemption through the gap words only where the sentence names no
> digital copy, or names each only as free (G2, below).*

> **Corrected after review (round 12), G1.** Three findings with one cause, round nine's
> guard on the region's currency tokens, which rounds ten and eleven each moved and each
> time opened the other side. A MEDIUM fail-open, a regression of Y2 (R12-O1; round ten
> refused these shapes and round nine filed them): Y2 took "for" in a sentence that only
> names a report out of the forms that put a guarded token on sale, and Y1's doubt
> reached only SR, QR, KD, BD and RO before one or two digits, so "Full report for SR
> 18500", "Download the full report for SR 1999.", "Annual access for QR 18000", "The
> full report is available for TL 2000.", "Full report for RM 95" and "Full report for
> riyals 18500" were clean pages, and E1 filed the sold reports, where the same pages in
> USD were refused. A fail-open the integrator rated MEDIUM that Y1 had left standing
> (R12-O5; rounds nine to eleven had it, round eight held these shapes): a Gulf code
> before a year-like number or five digits beside no form was still no amount, so `<p
> class="price">SR 18500</p>`, `<dd>QR 2000</dd>`, "The price of this report is SR
> 18500.", "Price of the report: SR 18500", "A fee of BD 1999 applies …" and `<p
> class="price">RM 95</p>` were clean, and E1 filed the sold report, where the same
> layout in USD held it. And a MEDIUM fail-closed under Y2's own words (R12-C5; rounds
> eight and ten had it, round nine filed these): "for" in a sentence with any sale verb
> walled the token, whatever the verb governed, so "Order books for Euro 6 trucks rose
> 20% in 2025.", "Purchase incentives for Euro 7 cars …", "Carmakers get ready for Euro 7
> in this outlook." and "Order intake for RO 2 plants doubled." refused free reports, and
> a refresh withdrew an approved one. Round nine's evidence for the guard was all of one
> kind, a token that may be no currency at all, so only that kind is guarded now, in three
> shapes, and every other token the guard held is an amount, read as "USD" before the same
> number is read (above). Shape (a), a code before one or two digits, walls only under a
> sold-by word, a price label closed by ":" or "|", the Licence heading, "for" in a
> sentence with both a sale verb and a report noun, or the forward window, and is a doubt
> under any other form and beside none; shapes (b) and (c), a currency word before a small
> number or a year and the postcode, never wall, and are a doubt under any form or beside
> a sale word, and no amount beside neither. The named moves: R12-O1's shapes end refused,
> but for "Full report for RM 95", shape (a) beside a report noun alone, which is held;
> R12-O5's six end held, as their USD layouts do; and "Price: riyals 18500" goes back to
> refused, as at round ten. The allowed moves toward held: Y2's "This report examines
> demand for Euro 6 trucks" and "Sponsorship spending for Euro 2024 is analysed in this
> report" go from filed to held, "for" beside a report noun being a form, which only
> doubts a currency word; and "Download the full report for KD 75" stays held. The build
> reads the ruling in three places, each holding more. The ruling names a dash right
> before the amount as closing a price label, but the label reader reads a dash for no
> currency ("Price - USD 4950" is a doubt too), so "Price - KD 75" stays a doubt. A Gulf
> code with stops or a hyphen ("S.R. 75", "KD-75"), which no tree read, so that a shop's
> price element in either form was a clean page, is a doubt and never a wall, rule 1
> still counting a market's figure in it ("S.R. 50 billion"); a model's name such as
> "SR-71" is held with it. And the ruling's own text moves some free shapes to held at
> unit level: "Flight QR 2025", "QR 2025 code scanning", "The report covers RM 2 to RM 5
> trucks" and "Turkey's TL 95 note" go from clean to doubts, and "Priced at KD 75", "Get
> the full report for euros 50.", "Price: Euro 95. Buy the report.", "Price: riyals 75.
> Buy your copy today." and "Get the facts on spending for Euro 2024 in our report" from
> walls to doubts. Re-fixtured with a comment, each move one G1 names: "Price: riyals
> 18500" moved back into
> `test_a_price_in_a_gulf_code_before_a_bare_number_under_a_sale_form_refuses_the_report`
> from Y2's held test; `test_a_euro_standard_or_a_currency_word_under_a_rule_2_form_never_refuses`
> now expects "demand for Euro 6" and "spending for Euro 2024" held; "Flight QR 2025" left
> T9's `test_an_ordinary_word_before_a_small_number_a_year_or_a_long_one_is_no_amount`;
> "RM 2 to RM 5 trucks" and "Flight QR 2025" left Y1's control, renamed
> `test_t9_stands_for_currency_words_the_postcode_and_rule_1`; Y2's four "for" cases
> beside a report noun and "Price: riyals 18500" left
> `test_a_guarded_token_walls_only_under_a_sale_and_a_currency_word_only_doubts`; and "Get
> the full report for euros 50." and "Price: Euro 95. Buy the report." left
> `test_a_guarded_token_under_a_sale_verb_a_forward_sale_or_a_strict_form_still_walls`,
> each into a G1 test. Pinned by
> `test_a_code_before_a_year_or_five_digits_and_a_word_before_five_are_read_as_usd_is`
> (each case beside its USD twin, both reading the same),
> `test_a_code_before_a_small_number_walls_only_under_a_strict_form`,
> `test_a_gulf_code_with_stops_or_a_hyphen_is_a_doubt_never_a_wall`,
> `test_a_currency_word_or_a_postcode_under_any_form_is_a_doubt_never_a_wall` and, end to
> end, `test_a_gulf_price_for_the_report_with_no_sale_verb_files_nothing` (R12-O1's six
> inverted: five refused `paywalled`, "Full report for RM 95" held `doubt_on_page`),
> `test_a_gulf_price_at_a_year_or_five_digits_beside_no_form_holds_the_report` (R12-O5's
> six, held `doubt_on_page`, no `PaywallRecord` written),
> `test_a_sale_verb_beside_a_currency_word_or_a_small_code_never_refuses_a_free_report`
> (R12-C5's four, held, no `PaywallRecord` written) and
> `test_a_refresh_reading_order_books_for_euro_6_never_withdraws_an_approved_report` (the
> approved entry stays active and approved, its bytes unwalled). The review's same price
> with a sale verb and its same layout in USD still refuse; R11-O1's seven are held; round
> ten's seven Gulf prices and the riyals price are refused; and R9-C4's three euro shapes,
> the postcode, the trial offer and the review's same standard with no sale form still
> file. Of every guarded-token shape rounds ten to twelve and the review's hunt named, no
> sold one ends filed, and no free one ends refused but "Licence: SR 22 filings", the
> residual Y2 accepted. The accepted effect
> R12-C3, Gulf prose writing such a code in another sense, still holds its free report
> (*What this does not do*).

> **Corrected after review (round 12), G2.** A LOW fail-open of round eleven's own
> (R12-O2; round ten held these shapes, rounds seven to nine filed them): Y10's print-copy
> exemption reached through the gap words whatever digital copy the sentence named, a
> sold one included, so "Buy a printed copy of the report and the PDF.", "Purchase a
> printed copy, PDF included.", "Buy a hard copy with PDF access." and "Buy your
> print-and-digital copy." left selling pages clean, and E1 filed what they sold. The
> exemption through the gap words now holds only where the sentence names no digital
> copy, or names each one only as free (above). The build reads the ruling in one place,
> holding more: a download counts as free only when its own object, within three words,
> is named free ("download the PDF for free"), so "Download the PDF or order a printed
> copy", "Order printed copies and download the PDF", "Read online, download the PDF or
> order a hard copy" and any print copy beside "online" are doubts again, as round ten
> read them. Re-fixtured with a comment: those three moved from Y10's
> `test_a_print_copy_named_through_the_gap_words_is_no_doubt` to the G2 test. Pinned by
> `test_a_print_copy_through_the_gap_words_beside_a_pdf_not_said_to_be_free_is_a_doubt`
> and, end to end, `test_a_page_selling_the_pdf_with_a_printed_copy_holds_the_report` (the
> review's four probes inverted, each held `doubt_on_page`);
> `test_a_print_copy_beside_a_pdf_said_to_be_free_or_beside_none_is_still_no_doubt` is the
> control, Y10's bookshop and a print copy in its own block still file, and the review's
> "Order a print copy or the PDF" is still held.

> **Corrected after review (round 12), G3.** A LOW fail-open, the rest of R11-O2
> (R12-O3; round ten had it, round nine held these shapes): Y3's clause broke at no
> "and", "with" or bracket, and its audience took no condition, so "Purchase the report
> and receive the data annex free of charge.", "Order a copy of the report and download
> the summary free of charge.", "Order your copy of the report with shipping at no
> cost.", "Buy the report (summary free of charge).", "Buy the report free of charge if
> you subscribe to Ferrum Pro." and "Order your copy free of charge as a Ferrum Pro
> member." left selling pages clean, and E1 filed what they sold. The clause now breaks
> at " and ", " with ", " plus " and brackets too, and if, as, when, once, provided,
> subject to, upon, after and while after the phrase are its audience (above). The build
> reads the ruling in one place: the condition words are T4's free phrase's alone, and
> the file's own free lines, which F6's audience reads, keep their words, because
> narrowing a free line beside a licence marker would turn a licence conflict into a
> refused copy. "As" also takes "free of charge as many times as you like", which holds.
> Pinned by
> `test_a_free_phrase_past_and_with_plus_or_a_bracket_or_before_a_condition_frees_nothing`
> and, end to end,
> `test_a_selling_page_whose_free_phrase_is_said_of_something_else_holds_the_report` (the
> review's six probes inverted, each held `doubt_on_page`); every W5 and Y3 test passes,
> and the review's round-eleven shape after a comma is still held.

> **Corrected after review (round 12), G4.** A LOW fail-open, the rest of R11-O3 (R12-O4;
> round ten had it, rounds seven to nine refused these shapes), and a LOW fail-closed of
> Y4's own (R12-C4). Y4's sale terms left out a price, a charge and pricing, so "… available
> to members and non-members at a price.", "… to members of the public for a small
> charge." and "… – pricing on request." were the public, and E1 filed the members'
> report; and a term narrowed wherever it stood in the block, so a topic's words ("It is
> available to members of the public and covers rates, costs and fees", "… to members and
> non-members on the costs of steel") held free reports. Price(s), priced, pricing,
> charge(s), charged and chargeable are terms now, and every term narrows only as an
> access's: within three words after for, at, by, on, upon, via, through, against or
> with, never with "of" after it, or in a fixed form (above). The two topic shapes go
> back to filed, as at round ten, the move the ruling names. The build reads the ruling
> in two places. The access test reads all of Y4's terms, verbs and nouns alike, as the
> ruling states it, so a term no such preposition leads to narrows nothing; in the
> review's hunts and batteries only the four topic lines moved. And the fixed forms are
> read anywhere in the exclusion's block, with Y4's "paying", "paid" or "fee-paying" right
> before the exclusion kept. Pinned by
> `test_a_sale_term_narrows_the_pages_exclusion_only_as_an_accesss_term` and, end to end,
> `test_a_sale_term_narrows_a_members_page_only_as_an_accesss_term` (the review's three
> fail-open probes held `doubt_on_page`, its two topic probes filed); the review's "for a
> fee" is still held, and every Y4 test passes.

> **Corrected after review (round 12), G5.** A fail-closed the integrator rated MEDIUM
> (R12-C1; LOW at the review's rating), new in Y4's literal form; round ten filed these
> shapes and rounds seven to nine refused them. "Public" in title case before any
> capitalised word on its line read as a body's name, so "The report is available to
> Members of the Public Worldwide." and "Available to Members of the Public Online." were
> members' pages, C5's wall refused the free reports, and a refresh withdrew one a
> reviewer had approved. A body's name now needs a body's noun: "Public" followed by up
> to three capitalised words, the last of them one of the ruling's nouns, read in case
> and on one line (above). The same test reads C5's "members and the public", so
> "members and the Public Investment Fund" is no public and the members' wall stands, a
> move to refused the ruling names; this reverses Y4's reading that C5 was untouched.
> Pinned by `test_title_case_public_names_a_body_only_before_a_bodys_noun` and, end to
> end, `test_title_case_members_of_the_public_files_a_free_report` (the review's two
> probes inverted, filed, no `PaywallRecord` written),
> `test_title_case_members_of_the_public_on_a_refresh_never_withdraws_an_approved_report`
> (the approved entry stays active and approved, its bytes unwalled) and
> `test_members_and_the_public_investment_fund_is_a_members_page` (refused `paywalled`);
> the review's lower-case control still files, Y4's Public Relations Society is still
> refused, and the review's "available to members." still refuses. The review's unit cases
> ("… Public <b>Free</b>", "… Public In Full") read as the public.

> **Corrected after review (round 12), G6.** A LOW fail-closed of round eleven's own
> (R12-C2), which held free reports and never refused them: Y5 and Y6 read a free report's
> own lines as buyers' stamps, so "This report is licensed by Ferrum Research to Everyone
> under CC BY 4.0", "This report is licensed by its authors to Ferrum Research under CC
> BY 4.0", "Figures are from a study purchased by the Ministry of Energy." and "The report
> was downloaded by analysts at 40 banks." each held a free report `licence_conflict`, and
> the startup sweep moved an unapproved active entry with such a line to held, where
> rounds seven to ten left it active. Y5's "licensed by … to" and "purchased by" forms and
> Y6's "Licensed to" are now no stamp in a sentence that names an open licence, as W6's
> exception reads "licensed by"; a document's noun is a stamp's subject only when it is
> definite or demonstrative, or bare at a line's or a cell's start; and what may follow
> "by" depends on the subject (above). The build reads the ruling in three places.
> "That", "those" and "your" count as definite, up to two words may stand between the
> determiner and the noun but never an article, a plural takes "were", "are" or "have
> been", and a bare noun after a separator counts as a cell's start. After a report, a
> document, an edition or a study, a token before "on" and a digit names a buyer too
> ("This report was downloaded by jdoe on 12 October 2026"), which holds more, and
> "publication" keeps round eleven's single token. And one reading does not lean toward
> held, and is declared: by the ruling's own words, "This report was downloaded by jdoe."
> and "This edition was purchased by jdoe." are nothing now, where round eleven held them,
> a lower-case token after a report's or an edition's purchase being no id. Pinned by
> `test_a_free_reports_own_line_in_a_buyers_words_is_no_licence_conflict` and, end to
> end, `test_a_free_reports_own_line_in_a_buyers_words_files_it` (the review's CC BY pair,
> the ministry and the analysts, filed) and
> `test_the_startup_sweep_keeps_an_approved_report_whose_line_y5_or_y6_reads` (an approved
> entry stays active and unwalled whatever the line, and an unapproved one is held only for
> the Table 3 line, still a conflict);
> `test_a_buyer_g6_names_by_the_documents_subject_is_still_a_licence_conflict` is the
> control, its six cases G6 makes conflicts by the subject's reading failing on the tree
> before; every Y5 and Y6 test passes, the review's CC line alone still files, and its
> document purchased by a name beside a CC line is still held. The review's "Table 3 |
> Licensed to Saudi Aramco | Licensed to SABIC" stays held, a residual the ruling accepts.

> **Corrected after review (round 12), G7.** A LOW fail-open (R12-O6): buyers' stamps in
> forms no reading held were nothing, so beside the copy's CC line the buyer's copy was E2,
> and filed. Three were open on rounds ten and eleven and held at round nine, after Y5's
> separators left out a comma and a slash: "© Ferrum Research 2026, purchased by …", "©
> Ferrum Research 2026 / Purchased by …" and "This copy was downloaded by jdoe from Gulf
> Commercial Bank". Four were open on every tree: "© Ferrum Research 2026. Licensed to
> Gulf Commercial Bank PJSC.", "This report has been licensed to …", "Licensed to
> jane.doe@gcb.example" and "Sold to …"; and so, at unit level, were "Customer:",
> "Registered to", "Licence holder:", "Prepared exclusively for" and "Downloaded by user
> 77812". Each is now a licence conflict, held and never refused, in a stamp's place
> (above). The build reads the ruling in two places. A line's start is read as the
> extracted text has it, so a wrapped prose line that opens in lower case ("purchased by
> the Ministry …") is a conflict, which for these forms replaces round eleven's reading
> that such a line is a wrapped sentence; it holds more. And G6's open-licence exception
> does not reach these forms, so where one of them and a Y5 or Y6 form match the same
> words, it stays a conflict. Pinned by
> `test_a_buyers_stamp_in_a_stamps_place_is_a_licence_conflict` and, end to end,
> `test_a_buyers_stamp_in_a_stamps_place_beside_a_cc_line_files_nothing` (the review's
> seven probes inverted, held `licence_conflict`, no `PaywallRecord` written); the
> review's same footer after "·" is still held, and G6's filed cases file. The review's
> unit cases read `conflict`, and so, in the batteries, do "Licence holder: Gulf
> Commercial Bank PJSC" beside a CC line and "Prepared exclusively for Gulf Commercial
> Bank PJSC".

> **Corrected after review (round 12), G8.** A fail-closed every tree had, LOW to MEDIUM:
> round one's "Premium" wall still read two insurers' shapes as a sale. Y9 read "Premium
> Report" alone, so a free "Motor Insurance Premium Study 2026" was refused; and an
> insurer's free page whose body says "Our annual premium report is free to download" was
> refused, "annual" being no insurer's word. "Premium Study", "Premium Studies" and
> "Premium Survey" are an insurer's titles too, the insurer's word may stand up to three
> words before, and a free phrase for everyone in the title's own clause, read with G3's
> clause and audience, makes any premium title a doubt, never a wall (above). The build
> reads the ruling in three places. The three-word reach applies to "Premium Report" too.
> "Premium Studies" and "Premium Survey" were no walls before, so with an insurer's word
> before them they are new doubts, the ruling's "also covers" read literally. And the free
> phrase is W5's, with "free to download", "free to read", "freely available" and "free"
> ending its clause, since the ruling's own example needs "free to download". Pinned by
> `test_an_insurers_premium_study_or_a_premium_report_said_to_be_free_is_a_doubt` (round
> one's walls and the shop's control still wall, on both trees) and, end to end,
> `test_an_insurers_premium_study_or_a_premium_report_said_to_be_free_holds_and_never_refuses`
> (held `doubt_on_page`, no `PaywallRecord` written) and
> `test_a_shop_page_whose_premium_report_follows_an_insurers_word_is_held_never_filed`
> ("Motor Premium Report. Purchase to download." held, never filed); round one's F2 tests
> and its `ok_f2a` control pass.

> **Tried after review (round 13) and withdrawn, S1.** The price reader's review found
> A13-C1, a MEDIUM fail-closed on every tree from round eight: a Gulf code or a currency
> word after a bare year is a plain amount, so rule 2c reads a free report's "The outlook
> for 2026 euro area growth is weak." as a year put on sale (*What this does not do*). The
> integrator ruled S1, the reviewer's own patch: such a token after a year from 1900 to
> 2100 a doubt at most, never a wall, a named move toward held on the condition that
> nothing moved to filed. S1 was applied, with regression tests, and then verified
> adversarially, and the verifier refuted it. The patch also turned the prices a selling
> page writes number first ("Price: 1999 riyals", "Price: 2026 SR", "Single-user PDF: 2026
> RO", "1999 riyals + VAT") from walls into doubts, and a doubt does not reach as far as a
> wall. A wall covers the report by its title across pages, candidates and later lookups
> (`_Wall.covers`, stored as a `PaywallRecord`); a doubt is read only once a report link
> is found on its own page, and a selling page that links no copy is skipped
> `no_report_link` first. So a shop page selling the report by title at such a price,
> beside a free page on the same site linking the file, went from refused to filed, and a
> refresh that met the shop page no longer withdrew an approved entry. On the verifier's
> battery of 409 single landing pages, 243 walls became doubts and none became clean, but
> the refresh of a reviewer's approved entry through those pages kept the entry and filed
> it for 199 sold cases; and across nine multi-page scenarios run with ten number-first
> prices, 60 outcomes moved from refused to filed and 30 to held. That broke the ruling's
> own condition, which the reviewer's run had tested on the landing page alone. S1 was
> reverted, code and tests, so the library is as the three reviews read it. A13-C1 stays a
> residual, MEDIUM fail-closed, and so does its remainder, a small number before a code
> ("Tenders for 2 RO plants rose in this outlook."), LOW. The verifier also showed the
> same gap already open on the reviewed tree for a price that is a doubt alone: a selling
> page whose only price is `<dd>KD 75</dd>` and that links no copy holds nothing, a new
> LOW fail-open residual (*What this does not do*). The follow-ups, in order: let a doubt
> on a selling page reach the report it names by title, as a wall does, holding and never
> refusing; and only then guard a code or a currency word after a year (the handoff).

Three rules differ from the entity path. They follow from two facts: a lookup's next
candidate is another publisher, not another page of the same entity, and a publisher
has no register entry and no review item.

- **A publisher's barrier stops that publisher, not the lookup.** The entity path
  ends the entity at its first barrier, because the entity has one site. Here the
  barrier ends what is asked of that publisher, and the lookup goes on to the next
  candidate, which is judged on its own. Within the lookup, every hop onto the
  publisher's domain is refused before it is sent.
- **A publisher's barrier opens no review item, and is kept for a cool-down
  instead.** The review queue is organised by entity, and open search would flood it
  with publishers that no analyst is looking at. So a publisher is treated as a host
  that has no item, like a feed or GLEIF: nothing is sent to its domain, by any
  lookup, until the cool-down ends. The cool-down is its own `Retry-After` capped at
  a day, or else an hour for a rate limit and a day for a login, a human check or a
  block. A paywall is none of these, and is kept as the library's (above).
- **The §8 window for a publisher's terms runs from its latest industry receipt.** A
  publisher has no register entry, so the last reading a download from that host
  rested on is read back from the receipt and used as the engine's memory. It is
  reused inside `CAM_RETRIEVAL_TERMS_REREAD_DAYS` while robots.txt and the page's
  terms link are unchanged. Only a permitting reading is ever on a receipt.

Every request is still asked once per lookup. A publisher's root that failed for one
candidate is not asked again for the next. A publisher whose terms said no on this
lookup is asked nothing more on it.

### 2 — A copy on somebody else's site is not the publisher's report

`countries.not_own_site_host` already refused Scribd, Issuu, SlideShare, Yumpu,
Studocu and the Internet Archive. It now also refuses the hosts that re-upload,
share or mirror documents (R1 check 3): `dokumen.pub`, `pdfcoffee.com`,
`documents.pub`, `kupdf.net`, `idoc.pub`, `pdfdrive.com`, `calameo.com`,
`coursehero.com`, `researchgate.net`, `academia.edu` and others. It also refuses,
by the first label of the registered name, the families that run one site per
top-level domain or move when a domain is seized: `vdocuments.*`, `fdocuments.*`,
`docplayer.*`, the Z-Library and Library Genesis mirrors (`annas-archive.*`,
`b-ok.*`, `singlelogin.*`), and aggregators such as `docslib.*`, `studylib.*`,
`1library.*`, `123dok.*`, `readkong.*`, `pdf4pro.*`, `doczz.*`, `anyflip.*` and
`pubhtml5.*`. A name that could also be somebody's own (`ebin`, `doku`, `silo`) is
listed by its exact domain instead (`ebin.pub`, `vdoc.pub`, `doku.pub`, `silo.pub`,
`documents.tips`, `lib.rus.ec`). Like every list in that module, these are
**curated from memory and unverified**.

> **Corrected after review.** The list left out names R1 itself gives: Library
> Genesis's own domain (`gen.lib.rus.ec`), the Z-Library login and mirror names
> (`annas-archive.org`, `b-ok.org`, `singlelogin.re`), the sibling names of listed
> families (`ebin.pub`, `vdoc.pub` and `doku.pub` beside `dokumen.pub`, `epdf.tips`
> beside `epdf.pub`, `silo.pub` beside `silo.tips`, `pdfslide.us` beside
> `pdfslide.net`), and the aggregators that rank for "<topic> report
> filetype:pdf". An `ebin.pub` copy was fetched and filed, its receipt's `own_site`
> passed as "the publisher's own site", and it entered the library. Pinned by
> `test_the_reviews_reupload_hosts_are_never_a_publishers_own_site` (every host the
> review named) and, end to end, `test_a_copy_on_ebin_pub_is_never_fetched`. The
> additions are still unverified.

A re-upload host is refused **before anything is sent to it**. A publisher's link
that redirects onto one is refused on that hop, because the site screen judges a
redirect as it would judge a direct link. The file itself must sit on the registrable
domain of the page that linked it.

A re-upload host is never "the publisher's own site", for four reasons:

- **The permission the checks read belongs to the host.** A sharing site's
  robots.txt and terms say what that site lets robots do with its pages. They say
  nothing about what the publisher allows for its report. Reading them would take
  permission from a party that has none to give.
- **"Released freely" is the publisher's choice, and the uploader is not the
  publisher.** A paid study uploaded to a sharing site is still a paid study.
  Fetching it there would go round the publisher's paywall by a side door, which is
  the access check 4 exists to refuse.
- **The copy has no custody.** Nobody vouches that it is the publisher's text,
  complete and unaltered. The receipt would name a host that holds no rights in the
  report, and the only thing to re-read it against would be another upload.
- **The same is true of a company's report**, so the extended list also applies to
  the entity path's own-site check. An annual report on `dokumen.pub` was never the
  company's own copy.

**A landing page is followed to one report and no further** (R5). When a search
result is an HTML page rather than a file, the page is read under the four checks
and followed to ONE link it offers, and never when its wording sells (Decision 1).
That link must be visible to a reader (no
ancestor hides it, by the fetcher's own rule), point at a `.pdf` or `.docx`, and sit
on the same registrable domain. Among such links, the one whose text and address read
most like the report wins, newest year first. Following anything further would be a
crawl of somebody else's site.

The refusal list is `not_own_site_host` itself, reused unchanged. So exchange,
regulator, registry and government hosts, and outlets such as Reuters, the FT and
Wikipedia, are refused for industry reports too. Consequences says what that costs.

### 3 — "Proof" is confirmation: about the industry, recent, and full

An industry report names no entity, so the entity path's proof test cannot apply,
and `confirm_document` refuses the industry kind outright rather than failing every
report quietly. `confirm_industry_report` runs R2's three checks, and all three must
pass:

| check | passes when | otherwise the candidate is skipped as |
|---|---|---|
| `topic` | the **industry's own** name of two words or more, as a phrase, appears in the title or the first 12,000 characters; or one word, a distinctive word of the name or a name that is one word, appears on the report's **title line** or the subtitle line under it. Singular and plural are one word. The sector's name alone is never enough | `off_topic` |
| `year` | the year the report was **published** is at or after the current year minus `CAM_RETRIEVAL_INDUSTRY_MAX_AGE_YEARS` (2) | `too_old`, or `period_unknown` when it states none: unknown is a fail |
| `full` | at least 8 pages, or 16,000 characters where the page count is not known; no summary, highlights, flyer, press-release, preview or teaser title on its cover, and no sentence in its first pages saying the full report is elsewhere | `not_full_report` |

**The industry master holds names only, not keywords.** So the distinctive words are
taken from the **industry's** name: words of four letters or more, without the words
every name and every report title shares. That list is a judgement list:
"services", "products", "industry", "sector", "business", "global", "market",
"outlook", "report", "review", "group", "general", "international", "national",
"world", "solutions", "management", "development" and others like them. It also
leaves out the adjectives and nouns a name shares with macroeconomic text: "real",
"higher", "public", "private", "new", "total", "gross", "net", "domestic",
"foreign", "retail", "wholesale", "primary", "secondary", "light", "heavy", "basic",
"special", "speciality", "specialty", "commercial", "consumer" and "industrial". And
it leaves out the words a publisher's or a place's name ends in: "centre",
"centres", "center", "centers", "house", "houses", "hub", "hubs", "office",
"offices", "park", "parks", "zone", "zones", "city" and "cities". A word the name
negates is none of them: "food" does not tell "Non-food Retail" apart. A single word
counts only on the report's **title line**, and on the subtitle line under it, because
a word such as "power", "security" or "bank" is in the body of reports about almost
anything. The title line is chosen as the landing check chooses it (Decision 4): never
a series banner, the publisher's name, an organisation's name ("World Bank Group") or
an imprint line, and a title taken only because nothing else on the cover reads as one
counts no single word. That holds for a name that is one word, too: "Banks" or
"Renewables" counts on the title line and its subtitle only. Elsewhere only the industry's whole name
does, as a phrase of two words or more, anywhere in the first pages. An industry left
with no distinctive word at all (Gas Distribution, General Trading, IT Services,
Professional Services, Non-food Retail and Data Centres among the seed's) is on topic
by its whole name alone. Singular and plural are folded on both sides of every
comparison, words and phrases alike, a single word only where it counts: "hotel" and "hotels", "clinic" and "clinics", "industry" and "industries",
"glass" and "glasses". An "ss" ending is not folded ("glass" stays "glass"), nor is a
word of three letters or fewer ("gas"). The title line's words are also read without
an "-ing" where four letters or more are left, so "banking" is "bank". That is done on
the report's side only: an industry's own "-ing" word stays whole, or "Cleaning and
Support Services" would be on topic for every "Clean Energy" title. A few industry
words that no ending joins are folded by name: telecommunications and telecoms are
"telecom", rail and railways "railway", and refining and refineries "refinery". A sector holds many industries, so a word of
the sector's name says nothing about which of them a report is about. The cover is
read up to the contents page, because a full
report's contents list "Executive summary" and "Key findings" as its first chapters,
and read as a title they would reject every full report as the summary it contains.

> **Corrected after review.** One word of the sector's name in the title passed the
> topic check. A "Higher Education Outlook 2026" was filed as a Hospitals and Clinics
> report (sector "Healthcare and Education"), and a "Global Business Outlook 2026" as
> a Security Services report ("business" is a word of its sector's name). The check
> now asks for the industry's own name or a distinctive word of it, and never the
> sector's name alone. Pinned by
> `test_one_word_of_the_sector_name_is_not_a_report_about_the_industry` (the
> review's two false matches), `test_the_sector_name_alone_never_puts_a_report_on_topic`
> and, end to end, `test_a_report_on_another_industry_is_not_filed_on_a_word_of_the_sector_name`.
> The test that said the sector name alone was enough is now
> `test_a_sector_review_is_on_topic_by_a_word_of_the_industrys_own_name`: its
> report passes on "metals", a word of the industry's own name.

> **Corrected after review (round 2), J-N5.** Round one's fix accepted one word of
> the industry's name anywhere in the first 12,000 characters, where the build before
> it had held a single word to the title. A "Global Economic Outlook 2026", with a
> cover, a contents page and its body from page three, was filed as a Real Estate
> Development report on the words "real GDP". The title-only rule for a single word
> is restored, the generic list gains the words above, and singular and plural fold
> both ways. The review's refusal side, a singular "Hotel" title refused for Hotels
> and Resorts, is relieved by the folding. The stopwords take no seed industry's last
> distinctive word: Specialty Chemicals loses "specialty", Real Estate Development
> and Real Estate Investment "real", Food Retail, Non-food Retail, Luxury Retail and
> Pharmacy Retail "retail", and Higher Education "higher", and each keeps another.
> Pinned by `test_real_gdp_in_the_body_of_an_economic_outlook_is_not_a_real_estate_report`,
> `test_a_word_a_name_shares_with_macroeconomic_text_is_not_distinctive` (each of the
> twenty-three words), `test_a_distinctive_word_in_the_body_alone_is_not_enough`,
> `test_a_singular_title_is_on_topic_for_a_plural_industry_name` ("UAE Hotel Market
> Review 2026"), `test_singular_and_plural_fold_both_ways_for_the_whole_name`,
> `test_ss_endings_and_short_words_are_not_folded` and, end to end,
> `test_a_macro_outlook_is_not_filed_as_a_real_estate_report`. The topic check's
> detail for a single word now says it is in the title.
> *Round three narrowed "the title region", the first twelve lines, to the title line
> and its subtitle, and added the words a publisher's or a place's name ends in to the
> generic list (K-M4, below). Those take Data Centres' last distinctive word, and
> Non-food Retail loses "food" as a word its name negates.*

> **Corrected after review (round 3), K-M4.** Round two's single word counted
> anywhere in the twelve-line title region, and folded. So "World Bank Group" under
> the title made an economic outlook a Banks report, "Gulf Publishing House" made one
> an Exchange Houses report, and "Dubai International Financial Centre" made a fintech
> outlook a Data Centres report. A one-word name's whole name is that word, so it
> counted anywhere in the first pages: "the central bank" on page two made a Banks
> report, "renewable" a Renewables one, and "petrochemical" a Petrochemicals one. And
> the title region reached the contents page (L7): "Food security" on a contents line
> put a food outlook on topic for Security Services. Round one accepted none of
> these. One word now counts on the title line
> and its subtitle only, a name of one word included, and never on a publisher's,
> banner, organisation or imprint line. The generic list gains the sixteen words
> above, and a word the name negates is no distinctive word (L7): "Non-food Retail"
> took a food retail report on "food". Of the seed's industries, Data Centres
> ("centres") and Non-food Retail are newly left with no distinctive word, and need
> their whole name; Non-bank Financial Institutions loses "bank", Exchange Houses
> "houses" and Family Office / Investment Holding "office", and each keeps another.
> This was listed under *What this does not do* (the title region of twelve lines),
> and is removed from there: the second review's three probes of it now fail. Pinned
> by `test_a_one_word_industry_name_counts_on_the_title_line_only` (Banks,
> Renewables, Petrochemicals), `test_a_publishers_or_a_places_name_on_the_cover_is_not_a_word_of_the_industry`
> (the review's three publisher lines), `test_a_contents_line_is_not_the_title`,
> `test_a_word_a_name_negates_is_not_distinctive` and
> `test_a_word_a_place_or_a_publisher_is_named_by_is_not_distinctive` (each of the
> sixteen). `test_a_word_on_the_subtitle_line_counts` is the control. Round two's
> test that a distinctive word in the opening was enough is now
> `test_a_distinctive_word_of_the_industrys_own_name_on_the_title_line_is_enough`,
> because its fixture's word was in the opening only, which is now off topic.

> **Corrected after review (round 4), the banking fold.** This was a fail-closed
> regression, brought in by K-M4. "UAE Banking Sector Outlook" and "GCC Banking
> Perspectives" were off topic for Banks, because "banking" did not fold to "bank" and
> the body's "banks" no longer counted. Telecom, Railway and Refinery titles fared the
> same. Round two had filed them. The title line's words now drop an "-ing", and the
> industry words above are folded by name. The build reads the ruling in one place: the
> "-ing" is dropped from the report's words only, never from the industry's, because
> folded both ways it put "Clean Energy" on topic for Cleaning and Support Services and
> "Contract Logistics" for Civil Contracting. Pinned by
> `test_an_industry_word_in_another_form_on_the_title_line_is_on_topic` (the review's
> two probes and their kin) and `test_an_ing_word_puts_no_unrelated_industry_on_topic`,
> the false-positive guard the ruling asked for ("building", "trading" and the like),
> which passes on both builds. With the fold applied both ways, four of its six cases
> fail.

> **Corrected after review (round 4), F10.** With the cover title in capitals read as
> a banner (F1, Decision 4), the opening sentence ("The central bank kept its policy
> rate unchanged …") became the title line, and its one word "bank" put a Global
> Economic Outlook on topic for Banks. A sentence is never the title now, and the title
> is never taken from beyond the title block. Pinned by
> `test_with_its_title_in_capitals_the_opening_sentence_is_not_the_title`.

**The period is the year the report was published, never a year it forecasts.** An
outlook names its target year far more often than its own, so a year is read in
this order, each step only when the one before it says nothing:

1. the file's own metadata (a PDF's creation date, then its modification date);
2. a copyright or publication line ("© 2025", "Published by … in 2025", "Publication
   date"), on the cover or at the start of a line in the first pages;
3. a year in the title;
4. the latest year the report mentions.

No step takes a year in the future. A year in a forecast phrasing is removed before
any step reads the text: "forecast for 2026", "projected to 2028", "outlook to
2028", "by 2030", "through 2027", "2026E", "2026F", "2026 (est.)". The same dates
also give the entry's `published_on`, the month or day within its year where the
report says it, which orders a reissue (Decision 6).

> **Corrected after review.** The period was the most-mentioned year. A "Global
> Steel Outlook 2019" that spoke of its "forecast for 2026" was filed, put in the
> library and tagged 2026, and would have stayed active until 2029. Pinned by
> `test_an_old_outlook_that_forecasts_a_later_year_reads_as_the_year_it_was_published`,
> `test_a_forecast_phrasing_never_sets_the_period` (five phrasings),
> `test_a_copyright_line_dates_the_report_before_its_title_does` and, end to end,
> `test_an_old_outlook_forecasting_this_year_is_too_old` and
> `test_a_pdfs_own_creation_date_is_its_period`. The PDF library the fixtures are
> built with stamps the wall clock into every file, which would have dated every
> fixture to the day the suite ran. So `tests/retrieval_harness.make_pdf` now gives
> a fixture a 1980 creation date, which every year reader ignores, unless the test
> names one.

Only a PDF or DOCX is a report. An HTML page in the file's place, or a text
rendering, clears a character floor as easily as a report does, and is skipped as
`not_a_report`.

### 4 — The library is read before anyone is asked, and the search finds links only

In this order:

1. **The gate** (Decision 8). An uncleared country reaches nothing, the library
   included.
2. **The library.** Every **active** entry for the industry that covers the lookup's
   country (names it among its markets, or is global) is **planned** for the case,
   to be filed from the library's own copy with no request to anyone. An active entry
   the library will not file (`will_not_file`: bytes a stored wall records, whatever the
   record's age, bytes withdrawn under another entry, or bytes a reviewer rejected for
   another industry while nobody approved this one) is neither planned nor counted, and
   the lookup's note names it (Decision 6): counted, an entry no lookup will ever file
   met the industry's minimum, and the lookup searched for nothing.
3. **The search**, only while the library holds fewer active entries than
   `CAM_RETRIEVAL_INDUSTRY_MIN_REPORTS` (3) for that industry and country (country
   entries and global ones both count), or when the analyst asks to refresh. Each
   candidate is **decided**: the four checks, the download, the scan, confirmation
   and the scope. Nothing is filed yet.
4. **The landing check** (below), for every report decided that no page read in
   front of it names.
5. **Withdraw, then decide, then file.** Once every candidate is decided and checked,
   the bytes each wall refused are recorded on it; an active or held entry, of any
   industry, that a paywall met on this lookup covers is withdrawn, with every entry of
   the same bytes; an active entry that a selling page links among other files is held;
   and an active entry at an address a doubtful page linked is held (Decision 6). Then
   each report the search decided on is refused, held or filed on the outcome lattice
   (the Decision's opening), each report the library already held when the search found
   its address is decided on everything the lookup met, and then the library's planned
   entries that are still active are filed.

**Evaluate, then file.** A paywall met anywhere in the lookup refuses every report
it covers, and a doubt met anywhere holds it, so the order of the search results
cannot decide what is filed. A report is its bytes: the same file reached at two
addresses is decided once, on everything the lookup met for either. Within
one search's results, the pages are read before the files, so a wall on a page is
known before the file behind it is asked for. Across searches the download cannot
wait for the page, so the filing waits instead. A report the first search downloaded
is refused at filing when the second search's page turns out to sell it. Its
download still gets its receipt, `unconfirmed`, with the `no_barrier` check failed
and naming the wall. A wall is checked before a candidate is sent anything, before
the download, after confirmation and before filing, against this lookup's walls and
the `PaywallRecord`s of earlier lookups that have not run out.

**The search stops early only when every report found has met its own page.** That
is a report reached through a landing page read in front of it whose own title or
heading names it (its stem and the stem of the report's title line name one report,
Decision 1; a page that names only a series banner or the words of an address has not
been shown to be the report's own). While any
report found came by a direct file link, or from a page that does not name it (a
news post, a catalogue), the remaining queries are still run, up to
`CAM_RETRIEVAL_INDUSTRY_QUERIES`. Their **pages** are read for a wall and followed
nowhere, their files are not asked for, and each page read counts against
`CAM_RETRIEVAL_INDUSTRY_MAX_CANDIDATES`. A selling page a later query returns is then
met before anything is filed, and evaluate-then-file refuses the report it sells. A
report already known to be held does not count toward the reports wanted: one with a
doubt on the page in front of it, a licence conflict or a sample's wording. Counted,
it would end the search for a report that could be filed.

**A report's title line is read from its cover's title block, never from a name, a
date or a sentence.** The cover is read line by line, up to its contents page. These
lines are never a title line:

- an imprint line ("Published by", "Prepared by", "©");
- the publisher's name by its host's words and corporate words, the rule a page's
  title is judged by in Decision 1;
- the publisher's name **whatever its domain spells**. That is a line of four words or
  fewer ending in a word publishers' names end in (Research, Consulting, Partners,
  Advisors, Advisory, Analytics, Insights, Intelligence, Group, Ltd, Limited, Inc, LLC,
  LLP, PLC, Associates, Capital, Institute, Council, Association, Federation, Ministry,
  Authority, Bank, Fund, Centre, Center, Agency, Bureau, Office). It is also a line
  equal to the `og:site_name`, or to the title suffix repeated across the publisher's
  pages that the lookup read;
- an organisation's name, a short line with no year that ends in a word such as Group,
  Ltd, PJSC, Centre, Bank, Authority, Ministry, Council, Fund or Institute ("World Bank
  Group", "Kuwait Financial Centre");
- a **date line**, a calendar date alone or beside a header's or the publisher's words
  ("March 2026", "Sector Report | March 2026", "2026-03");
- a **sentence**, a line of more than twenty words, or one of six words or more that
  ends a sentence.

A series or banner line is three words or fewer, with no year, in capitals or run as a
header across the opening pages ("INDUSTRY INSIGHT", "SECTOR REPORT", "STEEL
OUTLOOK"). Any other line of two to twenty words reads as a title. **The title block**
runs from the cover's first title or banner line to the first imprint or sentence
line, or to the first date line or bare year after it. The title is never taken from
beyond the block. Of the block's title lines, the first that carries a year is the
title, else the first. When the block holds only banners, the longest banner of two
words or more is the title, so a cover title in capitals is the title and counts for
the topic. A title line that follows, inside the block, a title-like line with no year
is a title wrapped over two lines, and the two are read as one, both lines' words
counting ("The Global Steel Industry" / "Outlook for 2026 and Beyond"). When nothing in
the block reads as a title or a banner, the first line before the block's end that
does is taken, so the report still has a name to be walled and searched for by. That
name counts no single word for the topic. An imprint or sentence line ends the block
wherever it stands, so a cover with an imprint above its title has only that kind of
name. The chosen line is what the topic check (Decision 3), the scope (Decision 8) and
the landing check read as the report's title. The block's other title lines and its
banners are what the landing check searches for after it. Every cover line that reads
as a title and is neither an imprint line nor the publisher's name by its host's words
is among the stems the report is known by (Decision 1).

**The landing check.** A report no page in front of it named is searched for by its
own page before it is filed:

- **One site-restricted search per distinct title phrase, at most three**,
  `site:<registrable domain> "<phrase>"`, through the same industry search,
  country-free. The phrases come, in this order, from the title line as printed, the
  title block's other title lines and banners (Decision 4's title block), the PDF's
  own `/Title`, the report's address, and the address that served it after a
  redirect; repeats are dropped. Each is the longest run of consecutive words, as
  printed, that holds no year or number and has two words or more, so "Global Steel
  Outlook 2026: Navigating Overcapacity" is searched as `"global steel outlook"`. A
  quoted phrase is one the page can print. The searches stop at the first that meets a
  wall covering the report. Cover lines outside the title block, and the
  organisation, publisher and date lines, stay among the report's stems but are not
  searched for.
- **Only pages on the report's own registrable domain are read** from each search's
  results: never a result the search marks as a PDF or whose address ends in a
  document file's extension, never another domain, never a re-upload host. A
  download-shaped address with no extension (`/download/…`, `/files/…`, `/dl/…`) is
  read as the page it may be, and the fetcher withholds a file that answers a page
  request, as it does for any page. The results are ranked by how many words of the
  report's stems their address and title share, ties in the order the search gave,
  and at most five of each search's are read. Each
  is read through `_page`, so it gets the same polite fetcher, robots.txt reading
  and barrier rules as any page, and a page this lookup has read already is not
  asked for again. A barrier there stops the publisher as on any page: its barrier
  record is kept, the report's `no_barrier` check fails, naming it, and the report is
  held (`unchecked_paywall`).
- **At most `CAM_RETRIEVAL_INDUSTRY_MAX_CANDIDATES` landing checks per lookup**,
  counted per report however many searches each makes. A report beyond them is not
  checked, and is held (`unchecked_paywall`).
- **A wall met there covers the report** when the covers rule says so (Decision 1),
  **or when the page names no different report and links one report file at most.** A
  page the search found for this report's title that answers HTTP 402 covers it. One
  that sells covers it unless its own title or heading names a stem of three words or
  more that names no report with any of the report's stems, once the publisher's own
  words and a shop's words are dropped from it. The shop's words are choose, select,
  your, licence, license, buy, basket, cart, add, order, online, shop, store, checkout,
  pricing, price, purchase, report, reports, research, industry, market and download.
  So "Choose your licence" and "Buy Industry Reports Online" name nothing. A page that
  sells and names nothing ("Shop", "Payment required") is that report's sale until it
  says otherwise. Another edition's year does not make a page of the same name a
  different report. The covering wall then walls the report's own addresses too: this
  lookup refuses it as `paywalled`, as a wall met anywhere in the lookup does, a later
  lookup sends its address nothing, and an active or held entry it covers is
  withdrawn. A selling page linking two report files or more does not cover the
  report this way; it holds it by (c) when it links it (Decision 1).
- **A selling page it does not cover may still hold it.** A page that sells and is not
  shown to sell this report, but prints one of the report's stems of two words or more
  anywhere in its text, holds it (`selling_page_names_it`). A page whose title names
  another report and whose text prints none of this report's stems is nothing. Every
  selling page the lookup read is read so, not only the landing check's: the walk's
  landing pages and the roots in front of direct links too.
- **A page that sells nothing is read for the report too.** A clean page, one that
  carries no doubt signal and links the downloaded file's own host and path, or the
  address it answered at, compared strictly (Decision 1), is E1, and the check reads
  on past it, because a wall or a doubt on another page still counts. A page carrying a
  doubt signal holds the report (`doubt_on_page`).
- **The directory pages the file's address sits under, when no search gave E1.** The
  nearest first, `/reports/2026/` and then `/reports/` for `/reports/2026/gso.pdf`,
  two at most, never the host's root (which stands in front of every direct link
  already), never a query or a fragment. They are read as pages, through the same
  polite fetcher, robots.txt reading and barrier rules, on the same wall and doubt
  rules, within the report's page cap of fifteen (five pages for each of three
  searches), and never as a file. A clean one linking the exact file is E1; one that
  sells and covers the report refuses it; one with a doubt holds it. One that cannot be
  read is no evidence and no finding, and the report is still held for want of E1.
- **A server's directory listing is evidence of nothing.** A page is the index a web
  server writes for a folder when one of these signs is where a server puts it: a title
  or first heading that starts "Index of /", "Directory: /" (Jetty's) or "listing
  directory /" (Express serve-index's), that is a whole "<host> - /…" (an IIS root's,
  which has no parent link to show it), that is a whole "Index of <bucket>" with no
  leading slash, "bucket" allowed before the name, the name lower case, digits, "." and
  "-", three to 63 of them (an S3-style index's), or that says "Directory listing for";
  a title that is a bare path, starting with "/" and holding no space (Caddy's); a
  "Parent Directory" or "[To Parent Directory]" link; a page that is one `<pre>` of
  links and nothing else, its document's shell aside (Go's `http.FileServer`); a first
  link up to the parent ("../", "..", "Go up") in a `<pre>`, or in a table whose header
  names "Name" and either "Last modified" or "Size", the first link past the header
  cells, which only sort it; or a server's own markup, whatever the title: S3's
  `ListBucketResult`, a Nextcloud or ownCloud public share's `filestable` table or
  `sharingToken` input, and Express serve-index's `<ul id="files">` under a `<body
  class="directory">` or with a first link up to "..". So "Index of steel" is a
  listing, and a report's own "Index of Industrial Production 2026" is not. It links every file the folder holds because the folder holds it,
  not because the publisher offers it. It is read as a page that is gone, whether the
  landing check's search returned it or it is a directory page of the file's address:
  no E1 and no doubt. As the walk's landing page, no file it lists is followed
  (`no_report_link`); as the root in front of a direct link, it vouches for nothing.
  **A listing never hides a wall**: a page's wall is read first, everywhere a listing is
  checked, and a page that sells stands as a wall whatever else it looks like. "Directory
  listing for" in a page's prose ("includes a directory listing for 400 producers"),
  and a layout table whose first link is "../", are no listing. A publisher's own
  report index, a page it wrote, is none of these. An Apache index with its own header
  and `IndexIgnore ..` shows none of the signs, and is read as a clean page (*What this
  does not do*).
- **It fails closed.** When the vendor refuses or cannot answer, when it refused
  earlier in the lookup (it is not asked again), when a page found cannot be read
  (robots.txt shuts it, or it fails to fetch), or when the report has no title phrase
  to search by, the report is **held** (`unchecked_paywall`), and filed into no case.
  That says the sale could not be checked, and is no finding that the report is
  sold. Its receipt is `held`, and its `no_barrier` check could not tell (`pass:
  null`), with a detail that begins "whether the report is sold could not be checked"
  and says why. A page found that answers 404 or 410 is taken as gone, and sells
  nothing.
- **When the check meets no wall and no doubt, the report is filed only on E1 or
  E2**, and is otherwise held (`no_free_release`). Either way, its receipt's
  `no_barrier` passes and its detail says exactly what was checked: every query made,
  and "no paywall on <n> page(s) of <domain> the search found for this title", or "the
  search found no page of <domain> for this title". When some pages found sell without
  being shown to sell this report, the detail adds how many do, and when directory
  pages of its address were read, "; <n> page(s) its address sits under were read for
  it".

A report whose selling page no search indexes, and whose own pages carry no
licensed-copy marker, is filed only when a clean page of the publisher's, one of its
address's directory pages included, links its exact file (E1), or the file states its
own release under a named open licence (E2). Otherwise it is held. A
page that sells only in a script or an image is clean to the reader, so it can still
give E1, and the first later lookup that meets a selling page in words withdraws the
report (*What this does not do*).

> **Corrected after review (round 2), J-N1.** Round one's evaluate-then-file read the
> pages of one search before its files, but the lookup stopped at the first query
> that found enough. With the file returned by the first query and its selling page
> by the second, the second was never run and the paid report was filed. With the
> shipped defaults that is the common case: a library holding two active entries
> makes a new case want one more. And a report linked directly, whose selling page
> no query returned, was fetched and filed with a receipt saying no paywall stood in
> front of it, although nothing in front of it had been read. Both parts of the
> ruling are built: every query runs while a report found has not met its page, and
> the landing check runs before such a report is filed. The build reads the ruling
> in four places. A report reached through a page that does not name it is checked
> as if it were linked directly, which is stricter. A page the landing check cannot
> read leaves the report unfiled, except a 404 or 410. The receipt's detail names the
> `site:` query and counts pages that sell another report. And once the vendor has
> refused or failed in a lookup, no landing check asks it again. Pinned by
> `test_search_order_across_queries_cannot_decide_that_a_paid_report_is_filed`
> (`[report_first]`, the review's probe inverted; `[landing_first]` is the control),
> `test_a_library_partly_full_still_runs_every_query_for_a_directly_linked_report`,
> `test_once_enough_reports_are_found_a_later_search_is_read_for_its_pages_only`,
> `test_a_report_linked_directly_is_refused_when_a_search_finds_the_page_selling_it`
> (the review's direct-link probe inverted),
> `test_a_report_linked_directly_is_not_filed_when_its_page_cannot_be_searched_for`
> (the vendor answering 429 and 500),
> `test_a_vendor_that_refused_a_search_is_not_asked_again_by_the_landing_check`,
> `test_a_report_whose_page_no_search_finds_is_held_and_its_receipt_says_what_was_searched`
> (round four's name for it),
> `test_a_report_whose_own_page_is_free_is_filed_and_its_receipt_counts_the_pages`,
> a test that the landing check read at most three pages and only on the report's own
> domain, `test_a_barrier_on_the_reports_own_page_halts_the_publisher_and_files_nothing`,
> `test_a_page_the_search_found_that_robots_txt_shuts_leaves_the_report_unfiled`
> and `test_a_report_reached_through_a_page_that_does_not_name_it_is_checked_as_if_linked_directly`.
> `test_a_report_found_through_its_own_page_still_ends_the_search_early` is the
> control: one search, and no landing check. The fake search index in
> `tests/industry_harness.py` answers a `site:` query from the pages the fake web
> serves, and a test can set its results (`site_results`) or refuse it
> (`site_status`). Two tests were updated to the ruling:
> `test_the_whole_flow_fetches_once_and_files_into_every_case_of_the_industry` now
> counts four searches (three queries and one landing check) where it counted one,
> and `test_a_later_lookup_that_meets_the_paywall_withdraws_the_library_entry` runs
> its first lookup with no `site:` results, the residual above.
> *Round three made the check search once per distinct title phrase, up to three
> times, and read up to five pages per search, ranked (K-H4 and L2, below). The
> three-page test is now
> `test_the_landing_check_reads_at_most_five_pages_and_only_on_the_reports_own_domain`,
> and the whole flow counts five searches. An unchecked receipt's `no_barrier` now
> could not tell rather than failed (S1, Decision 5), and the fake index is a phrase
> index.* *Round four holds, rather than skips or files, every report this note's
> landing check could not clear: one whose check could not be made is held
> `unchecked_paywall`, and one whose check met no wall and no page vouching for its
> file is held `no_free_release` (the outcome lattice, above). The vendor, no-page,
> robots.txt and barrier tests were inverted to that, each with a comment naming the
> ruling.*

> **Corrected after review.** Each report was filed as soon as it was confirmed. With
> results `[report, landing]`, the report was downloaded, filed into the case and put
> in the library, and only then was the landing page read and found to sell it. The
> report stayed active, and the next case of the industry was filed it with no
> request. The shipped test passed only because it listed the landing page first.
> Pinned by `test_a_paywall_met_anywhere_in_the_lookup_refuses_its_report_whatever_the_order`,
> run with the report first and with the landing page first, and by
> `test_a_paywall_met_by_a_later_search_refuses_the_report_an_earlier_one_downloaded`.

> **Corrected after review (round 3), K-H4.** The title was the cover's first line of
> two words or more, and every title-stem wall and the landing check rested on it. A
> series banner above the title ("INDUSTRY INSIGHT") became the title. The landing
> check searched for `"industry insight"`, found nothing, and the paid report was
> filed under that title. It was filed even when the selling page was read in the same
> lookup and its wall met, because the wall named the real title and the report was
> known only by the banner. The title line is now chosen as above, a report is known
> by all its title stems (Decision 1; `LibraryEntry.stems`, a new column added at
> startup), and the landing check searches once per distinct phrase, at most three
> times, stopping at the first wall that covers the report. M3 is folded in: the
> quoted phrase had its years and numbers taken out from anywhere in the title, so
> "Global Steel Outlook 2026: Navigating Overcapacity" was searched as `"global steel
> outlook navigating overcapacity"`, which no phrase search finds on its selling page.
> It is now the longest run of printed words with no number in it. The fake index in
> `tests/industry_harness.py` hid that, because it took the digits out of every page;
> it is now a phrase index that keeps them, so a quoted query matches only a page
> whose text holds that phrase. The build reads the ruling in five places. A short
> line with no year that ends in an organisation's word is not the title or the
> subtitle, but is kept among the stems. An imprint line is never the title. A title
> line has two to twenty words, and the year is preferred only within the title block,
> so a body sentence carrying a year is never the title. When nothing else reads as a
> title the first line that does is taken, and it counts no single word for the topic.
> And after the listed address, the address that served the report after a redirect is
> a fourth source of phrases, within the cap of three, while a `/Title` that names a
> tool or a file is ignored. Pinned by
> `test_a_report_under_a_series_banner_is_refused_by_the_page_selling_it` (the
> review's two probes inverted: through the landing check, and in the same lookup),
> `test_a_report_is_walled_by_its_files_own_title_and_the_check_stops_at_the_wall`,
> `test_the_landing_check_searches_once_per_distinct_stem_and_at_most_three_times`,
> `test_the_landing_check_finds_a_selling_page_that_prints_the_title_with_its_year`
> (the review's phrase-index probe inverted),
> `test_the_title_line_is_not_a_banner_or_an_organisations_name`,
> `test_a_banner_run_as_a_header_on_every_page_is_not_the_title` and
> `test_the_landing_check_quotes_the_longest_run_of_printed_words_with_no_number`.
> `test_a_cover_of_banners_only_still_has_a_title` is the control.
> `test_the_whole_flow_fetches_once_and_files_into_every_case_of_the_industry` now
> counts five searches, because one of its reports has two distinct phrases.

> **Corrected after review (round 3), K-M2.** The landing check never read a
> download-shaped address. A selling page at `/download/global-steel-outlook-2026`
> (or `/files/…`, `/dl/…`) was returned by the index, never read, and the report was
> filed. Such a result is now read as a page, and only a result with a document file's
> extension is never fetched by the check. A file answering there is withheld by the
> fetcher, as on any page request. Pinned by
> `test_a_selling_page_at_a_download_shaped_address_is_read_by_the_landing_check` (the
> review's probe inverted) and
> `test_the_landing_check_reads_at_most_five_pages_and_only_on_the_reports_own_domain`,
> which now asks for a download-shaped address once, as a page, and sends nothing to a
> `.pdf` or a `.docx`.

> **Corrected after review (round 3), L1.** An HTTP 402 page the landing search found
> at an address that spells no title was kept as a wall covering only what its address
> spelt. The report was filed, and its receipt said the search had found no page. A
> page the search found for this report's title now covers it when it answers 402, or
> sells and names no different report, and the wall it makes walls the report's
> addresses from then on. This fails closed. The build reads the ruling in two places.
> The publisher's own words do not count towards a different report's three words, so
> "Shop — Ferrum Research" names none. And a page of the same name selling another
> edition, in a plain other year, covers the report here: the refusal wins over the
> period, so a free edition whose landing search finds the next edition's selling page
> is refused too. Pinned by
> `test_a_payment_required_page_the_landing_search_finds_covers_the_report` (the
> review's probe inverted) and
> `test_a_selling_page_the_landing_search_finds_that_names_no_report_covers_it`.
> `test_a_selling_page_the_landing_search_finds_that_names_another_report_holds_it`
> was the narrowing kept, and the control, under the name *…does_not_cover_it*.
> *Round four holds that report (F3, below): a selling page the search for its title
> found, which prints its title, is a doubt the analyst settles. The test was renamed
> and inverted.*

> **Corrected after review (round 3), L2.** The landing check read the first three
> pages of its results in the order the search listed them, so a selling page fourth
> behind three news pages was never read. Results are now ranked by the report's stem
> words their address and title share, and up to five are read. The build applies the
> cap of five per search, not per report. Pinned by
> `test_the_landing_check_reads_first_the_pages_whose_address_names_the_report`, with
> six news pages ahead of the selling page.

> **Corrected after review (round 4), F1.** This was a regression that round three
> brought in. A cover line of three words or fewer, in capitals and with no year, was a
> banner, and banners were left out of the stems. So a cover title in capitals ("STEEL
> OUTLOOK", "GLOBAL STEEL OUTLOOK", "GCC CEMENT OUTLOOK") was in no stem, and the next
> title-like line became the title, even a body line after the imprint. Only the year
> preference had been held to the title block. The page selling "Steel Outlook 2026"
> was read and its wall met, yet the paid file was filed, and the landing check
> searched its subtitle alone. Round two had refused it. Banners now stay among the
> stems, and they are searched after the title line. The title is never taken from
> beyond the title block. With only banners in the block, the longest of two words or
> more is the title. The build reads the ruling in two places. An imprint or sentence
> line ends the block wherever it stands, while a date line or a bare year ends it only
> after its first title or banner line, being a header above it. And a cover with an
> imprint above its title gets only a fallback name, which counts no single word for
> the topic, while its lines stay stems. Pinned by
> `test_a_cover_title_in_capitals_is_among_the_stems_a_wall_knows_the_report_by`,
> `test_with_only_banners_in_the_title_block_the_longest_is_the_title_and_counts` and,
> end to end, `test_a_report_whose_cover_title_is_in_capitals_is_refused_by_the_page_selling_it`
> (the review's probes inverted, through the landing check and in the same lookup).
> The review's probe of a free report under such a title, refused as off topic, now
> files it on E1.

> **Corrected after review (round 4), F3.** L1 read any title stem of three words or
> more that was not the publisher's own as "a different report". So a page found by
> the site search for the title, which sold "Global Steel Outlook 2026" by name in its
> text under the heading "Choose your licence", "Buy Industry Reports Online" or "Add
> to your basket", covered nothing. The report was filed, and its receipt said the
> page sold another report. A shop's words are now dropped from the heading before L1
> reads it, and a selling page that is not shown to sell this report but prints its
> title holds it. The build reads the ruling in one place, which refuses more: fewer
> than three words left still names nothing, where the ruling cut at two. Pinned by
> `test_a_selling_page_headed_with_shop_words_sells_the_report_it_prints` (the
> review's three probes inverted), `test_a_page_prints_a_reports_stem_whatever_the_years_inside_it`
> and `test_a_selling_page_the_landing_search_finds_that_names_another_report_holds_it`.
> `test_a_selling_page_naming_another_report_and_printing_none_of_this_ones_is_nothing`
> is the control. *Round five reads every selling page the lookup read so, not only
> the landing check's (N-L1, below).*

> **Corrected after review (round 4), F5.** The landing check searched only the title
> line, `/Title` and the address, though the stems held every title-like cover line.
> And a dated header ("Sector Report | March 2026") was preferred as the title for its
> year. So the search asked only `"sector report march"`, and the report was filed,
> although the index returned its selling page for `"global steel outlook"`. A date
> line is never the title now. The check searches the title line, then the title
> block's other title lines and banners, then `/Title`, then the address, within its
> three searches. The build reads "the cover's other title-like lines" as the title
> block's title lines and banners. That is the one reading this round that does not
> strictly fail closed. Searching the body's lines too would spend the three searches
> before `/Title` and the address were reached, so a cover line outside the block is
> a stem but is never searched for. A wall on a page that only such a line finds
> stays unmet when another clean page gives E1. Pinned by
> `test_a_dated_header_is_never_the_title_line`,
> `test_the_landing_check_searches_the_title_under_a_dated_header` (the review's probe
> inverted) and `test_the_landing_check_searches_a_covers_other_title_lines_after_its_title`.
> *Round five accepted this reading, and keeps it as a LOW residual (What this does not
> do).*

> **Corrected after review (round 4), F9.** A publisher printed otherwise than its
> domain spells it ("Ferrum Research" at `frx.example`) was not the publisher's line
> by its host's words, so it became the title. Every page whose title ended in the
> publisher's name then "named" the report, no landing check was made, and it was
> filed. A short line ending in a word publishers' names end in, or one equal to a
> name the publisher's own pages give it, is now the publisher's line. A stem made
> only of the publisher's words names no page. The build reads the ruling in one
> place: such lines, and organisation lines, stay among the stems, so stems never
> narrow. Pinned by
> `test_a_publishers_printed_name_is_never_the_title_whatever_its_domain_spells`,
> `test_the_name_a_publishers_own_pages_give_it_is_not_the_title` and, end to end,
> `test_a_publisher_printed_otherwise_than_its_domain_is_not_the_title_and_names_no_page`
> (the review's probe inverted).

> **Corrected after review (round 4), wrapped titles.** This was a fail-closed
> regression, brought in by round three's year preference. For a cover reading "The
> Global Steel Industry" / "Outlook for 2026 and Beyond", the line with the year was
> the title, and the line above it no longer counted for the topic. A title-like line
> with no year directly above the title line, inside the block, is now read with it as
> one title, and the words of both count. Pinned by
> `test_a_title_wrapped_over_two_lines_is_read_as_one_and_both_lines_count`.
> `test_the_title_line_is_not_a_banner_or_an_organisations_name` was changed by the
> ruling: its `[cover4]` case now expects "Global Steel Outlook Navigating overcapacity
> in 2026".

> **Corrected after review (round 4), L2.** A selling page sixth behind five press
> pages that name the report as fully is still never read: the cap of five pages per
> search is a residual the ruling keeps. Under the outcome lattice, the report is held
> unless one of the five pages read links its file and gives E1. The review's probe now
> ends held. No test was added, because nothing was changed (*What this does not do*).

> **Corrected after review (round 5), N-L1.** F3's `selling_page_names_it` was read only
> on the pages the landing check found. A bundle's selling page that the walk read in
> the same lookup, printing the report's title, held nothing, and a clean landing page's
> E1 filed the report beside its sale. Every selling page the lookup read now holds a
> report whose title it prints and does not cover: the walk's landing pages, the roots in
> front of direct links and the landing check's pages alike. A wall remembered from an
> earlier lookup prints nothing, because a page's text is not stored. Pinned by
> `test_a_selling_page_the_walk_read_printing_the_title_holds_the_report` (the review's
> probe inverted).

> **Corrected after review (round 5), N-H7's parent pages.** A free report whose file
> sat on the publisher's own report index, with no page the search found naming its
> title as the search phrased it, was held for no reason a reviewer could act on. When
> no search gives E1, the landing check now reads the two directory pages the file's
> address sits under (above). This is part of N-H7's note in Decision 1, and the tests
> are its own: `test_a_listing_page_the_files_address_sits_under_is_e1_when_no_search_gives_it`,
> `test_a_parent_page_that_sells_the_report_refuses_it`,
> `test_a_parent_page_with_a_doubt_holds_the_report_and_gives_no_e1`,
> `test_parent_pages_are_two_at_most_never_the_root_and_never_a_file` and
> `test_the_parent_pages_of_an_address_are_its_directories_never_the_root`. *Round six
> found that a server's directory listing read this way was E1 for every file in it
> (P-O1, below).*

> **Corrected after review (round 6), P-O1.** This was the round's one MEDIUM fail-open
> finding, and round five brought it in. The parent-page read took Apache's "Index of
> /files/reports/" page, or a WordPress `/wp-content/uploads/2026/03/` listing, as a
> clean page of the publisher's linking the exact file, so any file in a listable folder
> was filed, and its receipt said a page of the publisher's own that sells nothing linked
> this exact file (E1). A listing the landing check's search returned did the same. A
> server's directory listing is now evidence of nothing, and is read as a page that is
> gone, wherever it is met (above). The build reads the ruling in two places on the walk:
> a listing reached as the walk's landing page is skipped `no_report_link`, and a listing
> that is the root in front of a direct link is not clean, so it gives no E1. A listing
> is never a wall either. Pinned by `test_a_servers_directory_listing_is_read_as_one`
> (each sign the ruling names) and, end to end,
> `test_a_servers_directory_listing_is_no_evidence_for_the_files_it_lists` (the review's
> four probes inverted: each ends held, `no_free_release`) and
> `test_a_directory_listing_the_search_returns_is_never_walked`.
> `test_a_publishers_own_report_index_is_no_directory_listing` is the control. *Round
> seven reads the wall before the listing and narrows the markers to where a server
> puts them (Q-O3 and Q-C3), and adds two listings the markers missed (Q-O2), below.*

> **Corrected after review (round 7), Q-O3 and Q-C3.** Round six read the listing before
> the wall, and its markers were loose (O7-3, LOW fail-open, and C7-3's listing phrase,
> LOW fail-closed). A page taken for a listing was read as gone before its wall was
> read, and no listing was ever a wall; "Directory listing for" counted anywhere in a
> page's text, and so did any table whose first link was "../". So a shop page that
> "includes a directory listing for 400 producers", or that laid itself out in a table
> whose first link went up, read its own wall as gone, and the report it sold was filed
> on a press page's E1; a walk that reached such a shop page skipped it
> `no_report_link`, its wall never met. And a free report's landing page saying the same
> in its prose was skipped `no_report_link`, its report neither filed nor held. The wall
> is now read first wherever a listing is checked (the walk's page, the root in front of
> a direct link and every page the landing check reads), and the markers count only
> where a server puts them (above). The build reads the ruling in two places, each
> finding more listings: a table's first link is the first one outside its header cells
> (`th`, `thead`), because a listing's header links only sort it, and its header is
> matched by cells that contain "name", and "last modified" or "size". Pinned by
> `test_a_listing_marker_counts_only_where_a_server_puts_it` and, end to end,
> `test_a_listing_marker_on_a_shop_page_never_hides_its_wall` (the review's two probes
> inverted, each refused) and
> `test_a_free_page_that_names_a_directory_listing_in_its_prose_files_the_report`. Round
> six's listing tests are unchanged, and pass, and its four listing probes still end
> held `no_free_release`.

> **Corrected after review (round 7), Q-O2.** Listings the round-six markers missed were
> still E1 for every file in them (O7-2, LOW, round five's mechanism): Caddy's browse
> page, whose title is its path and whose "Go up" link points to "..", and Go's
> `http.FileServer`, a bare `<pre>` of links. A title that is a bare path, a page that is
> one `<pre>` of links and nothing else, and a first link ".." or "Go up" under Q-O3's
> container rule are listings now (above). The build reads the ruling in one place,
> which finds more: Go's one-`<pre>` page may also carry its document's shell (`html`,
> `head`, `body`, `meta`, `link`, `title`). An Apache index with its own `HeaderName`
> and `IndexIgnore ..` shows none of the signs and stays open, as ruled (*What this does
> not do*). Pinned by `test_a_listing_the_round_6_markers_missed_is_read_as_one` and, end
> to end, `test_a_listing_the_round_6_markers_missed_is_no_evidence_for_its_files`
> (Caddy's and Go's, each reached two ways, each held `no_free_release`). *Round eight
> adds three more servers' titles (S12, below).*

> **Corrected after review (round 8), S12.** Three servers' listings showed none of the
> signs, and each was E1 for every file it listed (R8-O8, LOW, round five's mechanism
> again): Jetty's "Directory: /…" page and its root, Express `serve-index`'s "listing
> directory /files/" with its ".." in a `<ul>`, and an IIS listing titled "<host> - /…",
> whose root has no parent link to show it. Each title, in the title or the first
> heading, is a listing now (above), and a wall on such a page is still read first
> (Q-O3). The build reads the ruling in one place, which finds more listings: the host in
> "<host> - /…" need carry no dot, so "localhost - /" counts. Pinned by
> `test_three_more_servers_listing_titles_are_listings` (Jetty's page and its root,
> serve-index's, an IIS root's, and an IIS folder's with no parent link);
> `test_a_title_that_only_looks_like_a_listing_is_none` is the control. *Round nine adds
> three more listings, read by their own markup (T11, below), and keeps the dotless host
> a residual (R9-C7): "Ferrum - /reports" reads as a listing too.*

> **Corrected after review (round 9), T11.** Three listings were still unseen (R9-O6, LOW,
> at unit level, the R8-O8 class), each E1 for every file it listed: a Nextcloud or
> ownCloud public share page, an S3-style "Index of <bucket>" page with no leading slash
> and S3's own `ListBucketResult`, and Express serve-index under a title of its own. Each
> is a listing now, read by the server's own markup (above), and a wall on such a page is
> still read first (Q-O3). The build reads the ruling in two places. "Index of <bucket>"
> is any whole bucket-style name, lower case, digits, "." and "-", three to 63 of them,
> so "Index of steel" is a listing while "Index of Industrial Production 2026" is not.
> And a share is read by its own markup only: a page that links a share is no listing.
> Pinned by `test_three_more_listings_are_listings` and, end to end,
> `test_an_s3_style_index_is_no_evidence_for_the_files_it_lists` (held
> `no_free_release`); `test_a_publishers_own_page_like_a_share_or_an_index_is_no_listing`
> is the control.

The search is the market lookup's own SerpApi client (`lookup.search`), configured
once (`engine.serpapi_config`). So it is one vendor account, with one set of
refusals and one cool-down, and with `CAM_RETRIEVAL_LOOKUP_PROVIDER` empty it is
switched off too. It returns links and visits none of them. Up to
`CAM_RETRIEVAL_INDUSTRY_QUERIES` (3) queries are run, most specific first:

```
"<industry>" industry outlook <year> filetype:pdf
"<industry>" market report <country> <year> filetype:pdf
<sector> sector review <year> filetype:pdf
```

The master's bracketed gloss is dropped ("Power Generation (IPP)" becomes "Power
Generation"), because quoted, it would ask for the bracket too. A **global** lookup
(Decision 8) runs no country query, and sends its searches with no `gl` country
unless the deployment pins one (`CAM_CONNECTOR_SERPAPI_COUNTRY`). Each query runs
only when the candidates before it are spent, or while a report found has not met
its own page (above). So a first search that finds enough reports through their own
pages is the only paid call. A lookup that found a report by its file link runs every
query, and up to three landing-check searches for each such report. Results are
de-duplicated. At most
`CAM_RETRIEVAL_INDUSTRY_MAX_CANDIDATES` (8) candidates are **tried**, meaning sent a
request. A candidate refused on what is already known costs nobody anything and is
not counted: a re-upload host, a report a paywall already covers, a report the
library already holds, a publisher that said no on this lookup, a publisher still
cooling down.

Without a refresh, a landing page the library already knows is answered by the
library without a request. On a refresh the page is read again, because the analyst
is asking what the publisher offers now and the page may link a newer edition. The
report it still links is not downloaded again.

### 5 — Fetched once, filed as copies, and each case keeps its own

**The library holds a report's bytes once** (R3), in the retrieval service's own
storage at `<data_dir>/retrieval/library/<sha256>.<ext>`. The file is written under a
temporary name and renamed, so a crash part-way leaves no half file under the name
the next filing reads. It is checked against its hash every time it is read, so a
file that no longer hashes to its name is not filed as that report. A `LibraryEntry`
records:

- the report's industry and its scope (Decision 8): `countries`, the markets it
  covers (the ISO codes its title names, else the one to three its opening names
  twice; `[]` for a global report), and `country`, `""` for global, else the first
  of them;
- its title, title stem, every title stem it is known by (`stems`, Decision 1),
  period and `published_on`;
- the publisher host;
- the source, final and landing URLs;
- the hash, size and pages;
- its licence notes, its original receipt and its status;
- for a held report, why it was held and by which case and lookup, and once it is
  approved, by whom and when (Decision 10).

**Each filing is a case document of that case's own.** It goes through the same
service-only route as an entity's report (`POST /api/cases/{id}/documents/retrieved`),
with origin `retrieved`, doctype `industry_report`, kind `industry_report`, and
the licence notes in its retrieval metadata. It takes the full intake pipeline, with
nothing waived: the AV scan runs in the engine before anything parses the bytes, and
again in the document service. A `LibraryLink` records (entry, case, document, filed
at). A case that already holds the same SHA-256, filed through the library or by a
receipt and still on the case, is filed nothing new.

**An industry report never has a party.** It is the transaction's market, not an
obligor's. The library files it with `party_id` null, and the document service, on
a retrieved filing whose `kind` is `industry_report`, forces the party to null and
runs no party inference. The ruling allowed either of two signals: the report's
kind, or a case-level filing whose meta says the party is null. The narrower is
built, the kind. An entity's document filed with no party is still attributed by
the classifier, as it always was.

**The same holds on every route, whoever says it is an industry report.** An
analyst's own upload that the classifier types `industry_report` is given no
inferred party. A document the analyst tags, or re-tags, `industry_report` gives
back a party that was only inferred for it, with a `document.reattributed` event
saying why. A party the analyst chose, at upload or by re-attributing the document,
is the analyst's word and is kept. Which kind of party a document has is recorded
in `documents.party_inferred`, added at startup. A row written before that column
existed reads as chosen, so nothing is taken back unasked.

> **Corrected after review.** The report was filed with no party, and the document
> service then filled the blank from the tagging party scorer whenever the report
> named a party's full name in its first 6,000 characters. `p2_business_assessment`
> and `p2_financial_analysis` are per-entity sections. In a group case with two
> obligors, a UAE steel report naming the first was attributed to it, left out of
> the other obligor's blocks in both sections, and its market figures read as one
> company's facts. The JOIN test missed this because it replaced the classifier with
> one that named no party. Pinned by
> `test_an_industry_report_naming_one_obligor_reaches_every_obligors_sections`, which
> runs the real document service, the real classify call, the real tagging route and
> its scorer (only the tagging service's reads of the masters are stubbed), and shows
> the report in both obligors' blocks of both sections;
> `test_an_entity_document_filed_with_no_party_is_still_attributed` is the control.

> **Corrected after review (round 2), J-P.** Round one's fix covered the retrieved
> route only. An analyst's own upload of an industry report still ran party
> inference, and `_docs_for_job` has no exception for `industry_report`, so an upload
> naming one obligor was given it and left the other obligors' per-entity blocks.
> Party inference now skips any document whose established doctype is
> `industry_report`. The ruling's "by the analyst's choice" needs more than that,
> because a document is often typed after it was attributed: so the build adds
> `documents.party_inferred`, and a tag of `industry_report` takes back an inferred
> party and never a chosen one. Pinned by
> `test_an_analysts_upload_classified_an_industry_report_is_given_no_party` (through
> the real tagging route, with the report in both obligors' blocks) and
> `test_tagging_a_document_an_industry_report_takes_back_an_inferred_party`;
> `test_a_party_the_analyst_chose_for_an_industry_report_is_kept` is the control.

**Each copy names its publisher.** A case's copy is labelled with its period, its
publisher's host, its title stem and its hash, the period first so a case's reports
still sort by year. **Every label ends**, as its filename does, with "-" and the first
six hex characters of the report's SHA-256, so two reports never share a label or a
filename, not even two editions of one host, stem and year. The period label is
`2026 ferrum-research.example global-steel-outlook-4eb901`, and the filename is
`ferrum-research.example_global-steel-outlook_2026-4eb901.pdf`, where `4eb901` stands
for the start of that report's hash. A label is fitted to the 64 characters a tag's period
label holds by shortening the stem first, at a word's end. Only a host that would
leave the stem fewer than eight characters is shortened itself. A label filed earlier
is not rewritten. The label is what the
drafter and the fact extractor see as the document's `label=`, what a fact's
`source` and the evidence panel show, what the figure tracer groups operands by, and
what the Sources appendix prints. A copy filed before this, labelled with its bare
period, has its filename appended to that label when a run reads it, so it is told
apart too.

> **Corrected after review.** Every report of one year was labelled
> `industry_report:2026`. A fact's `source` named no single report. A ratio built
> from two publishers' reports was traced as `same_source: true`. The Sources
> appendix printed "Industry report — 2026 (file.pdf)" and named no publisher, while
> the SPA's industry card told analysts that each citation names the publisher.
> That sentence is now true. Pinned by
> `test_each_industry_report_is_labelled_with_its_publisher_title_and_period`
> (distinct labels for three reports of one year, `same_source` false across two
> publishers, and the appendix line naming the publisher) and
> `test_an_industry_report_filed_before_its_label_named_the_publisher_is_told_apart`.

> **Corrected after review (round 2), J-N9.** The label's docstring said the host was
> never shortened, but a host long enough to leave the title no room was cut, and two
> reports of that host came out under one label and one filename, which made them
> one source again. The host now gives way only to keep eight characters of the
> stem, and every cut label carries the hash. Where an entry carries no SHA-256
> (only a hand-built one, as the review's probe passes), the hash is of its host and
> title. Pinned by
> `test_a_host_too_long_for_its_title_is_cut_and_the_label_carries_the_hash` and
> `test_two_long_hosts_of_one_title_get_two_labels` (one long host, one long title,
> two sets of bytes, two labels and two filenames); a test that a label that fits is
> unchanged and carries no hash was the control.
> *Round three gives every label the hash (L6, below), and that control is now
> `test_a_label_that_fits_is_uncut_and_still_carries_the_hash`.*

> **Corrected after review (round 3), L6.** A label that fitted carried no hash, so
> two editions with the same host, title stem and year shared a label and a filename.
> One case held a January and a March monitor of one publisher under one label, and
> they were one source to the drafter, the figure tracer and the Sources appendix
> again. Every label and filename now ends with the hash. Labels filed earlier are not
> rewritten, and round one's rule for a bare-period label still tells those apart.
> Pinned by `test_two_editions_of_one_host_stem_and_year_get_two_labels` and, end to
> end, `test_one_case_holds_two_editions_of_one_year_under_two_labels` (the review's
> two probes inverted). `test_a_label_that_fits_is_uncut_and_still_carries_the_hash`,
> `test_each_industry_report_is_labelled_with_its_publisher_title_and_period` and
> `test_a_fetched_industry_report_reaches_the_memo_section_that_reads_it` were updated
> to the hash.

**A report is filed into a case once, ever.** One filing per library entry and
case: a report the analyst removed from the case is not filed back by a later
lookup, on a refresh or not, and the lookup's notes say why. Another case is still
filed it.

> **Corrected after review.** A report the analyst removed from the case was filed
> back by the next lookup. Only retiring it from the library, for every case, stopped
> that. Pinned by `test_a_report_the_analyst_removed_from_the_case_is_not_filed_back`.

**Why each case keeps its own copy, and not a link to one shared document:**

- **Retention.** The case is the retention anchor: under the platform's retention
  switch, the document service purges a case and its documents once the case is
  older than `CAM_RETENTION_DAYS`. A shared document would belong to whichever case
  filed it. Purged with that case, it would leave every later case's citations
  pointing at nothing. Kept for the others, it would sit outside the retention the
  first case was owed.
- **Legal hold** (ADR-0035). A hold freezes a case's documents and outranks
  retention. With a shared document, either one case's hold freezes it for every
  case, which extends everybody's retention, or it is not frozen at all, and a hold
  that a sibling case's purge can defeat is not a hold. With a copy per case, each
  hold and each retention policy applies to exactly what that case holds.
- **Scoping.** A document belongs to one case, and is read, cited and audited
  through that case, which decides who may see it. One document visible from twenty
  cases would cross the case-scoping line the platform draws everywhere else.
- **What a memo cited stays what it cited.** Retiring a library entry stops it
  reaching new cases. It does not reach into a case that already holds the report and
  remove evidence a memo rests on.

The bytes are kept once in the library because they are fetched once: the library
is what spares the publisher a fresh request for each new case. The copies are kept
per case because the case is the unit the platform retains, holds and scopes.

**A library entry is filed for the next case only when the fetching case accepted
the filing.** A download the document service quarantined or refused still writes its
receipt, but adds nothing to the library. Only what a case took is kept as an active
entry for the next case. A held report is the one entry no case took: the hold writes
it, filed into nothing, for a reviewer (Decision 10).

**Every download writes a receipt** (R8), whether or not it reaches the library. Its
route is `industry_library`, with outcome `filed`, `held`, `unconfirmed`,
`quarantined`, `refused` or `infected`. It names the publisher host (`publisher_host`), carries the
licence notes, and keeps the four check keys with details worded for a publisher.
**One receipt serves every case's copy.** The receipt was written for the case whose
lookup fetched the report. An analyst on a later case that the library filed it into
may open it, because it is the permission that analyst's copy rests on. That analyst
is shown the download and its permission, with the first case's `case_id`,
`lookup_id` and `document_id` blanked, because those belong to another analyst.
`GET /receipts?document_id=` for a library-filed copy returns that receipt. The SPA
reads an industry receipt with no `case_id` as that view, because the service always
records a receipt's case. It shows the receipt as filed, "for another case, into the
library", and says the case, its lookup and its document are another analyst's.

> **Corrected after review.** The SPA drew that view as a download that was filed but
> named no document: a red "no document named" chip, and no "made for another case's
> lookup" sentence. That is the misreading the blanking exists to prevent. Pinned in
> `frontend/tests/industry.test.tsx` by *receipt (I-F12): served to another case's
> analyst with its case withheld, it reads as that case's download, never as a filing
> with no document*; *receipt (I-F12 control): an industry receipt that names its own
> case but no document is still not drawn as on the file* is the control.

**A receipt says which outcome the lattice gave, as `free_release`.** Every receipt
of a report decided on the lattice carries it. It passes on a filed report, and its
detail names the page that vouched for the file (E1), or quotes the file's own line
(E2), or says that the library holds the same bytes as an active entry, filed on the
evidence an earlier lookup found, or on a reviewer's approval, which a doubt met since
does not undo. It could not tell (`pass: null`) on a held report,
and its detail begins with the held reason's plain words ("Held for an analyst's
review: …"). It fails on a refused report, naming the wall, as `no_barrier` does. **A
held report's receipt is `held`**, names no document, and keeps `no_barrier` as the
checks found it. It passed when every check was made and met nothing. It could not
tell (`pass: null`) when the landing check could not be made, and then its detail
begins "whether the report is sold could not be checked". It failed when a publisher
barrier stopped the landing check, because a barrier was met.

**A receipt that ends a report unfiled for any other reason says why**, with a failed
check. Its outcome is `unconfirmed`, and the check names the reason:

| failed check | the report was not filed because |
|---|---|
| `no_barrier` | it is sold: a wall covers it, and the check fails (`pass: false`), as does `free_release` |
| `in_scope` | it is about another market than the lookup's (`out_of_scope`) |
| `newest` | the library holds a newer copy of it, or a later printing (`superseded`) |
| `library_open` | the library no longer files it into this case: it was retired, a reviewer rejected the same bytes when they were held, for any industry (`rejected_by_reviewer`), or the analyst removed it from this case once |
| `topic`, `year`, `full` | the confirmation's own checks (Decision 3), and `full` also for a file that is not a report |

The same bytes, already held under a status that is not `active`, fail the check
that status stands for: withdrawn `no_barrier` (and `free_release`, for any industry),
superseded `newest`, stale `year`, retired or rejected `library_open`. The same bytes
held for review in this industry are not held again; their receipt is `held`, and the
lookup's row names the entry already held. The SPA
headlines a held receipt "Held for review: <the reason in plain words>", and reads a
receipt opened from a `held_for_review` row as held, whatever outcome it records. It
headlines an unfiled industry receipt by its first
failed check, in the order `no_barrier`, `in_scope`, `newest`, `library_open`, then
the permission checks, then the confirmation checks: "Not filed: the report is sold,
not released freely.", "Not filed: whether the report is sold could not be
checked.", "Not filed: the report is about another market.", "Not filed: a newer copy
of this report is in the library.", "Not filed: the library has retired this report,
or the analyst removed it from this case." A `no_barrier` is read from its own
`pass`, never from its detail's words: one that could not tell is a sale not checked,
and one that failed is a sale found. Where the receipt is opened from the lookup's
row, the row's code settles it first: `unchecked_paywall` a sale not checked,
`paywalled` a sale found, and a barrier's code "Not filed: the publisher's site put up
a barrier, so whether the report is sold could not be checked." Beside the paid
headline the SPA says that unclear means no: the publisher's site ties the report to
a sale, and a report the evidence only might tie to one is kept out too. It says the
report "could not be confirmed as a full report about this
industry, recent enough to rely on" only when the first failed check is a
confirmation check, or none failed. The checks made on the report itself are shown
in a table of their own, "Checked on the report itself, once downloaded", only on a
receipt that carries them.

> **Corrected after review (round 2), J-N7.** A paid copy's receipt was
> `unconfirmed` with only its `no_barrier` failed, an out-of-scope or superseded
> one had every check passed, and a confirmation failure kept its reasons off the
> receipt. Read generically, each was a report that merely failed confirmation.
> Every receipt that ends a report unfiled now carries the failed check that names
> why. The ruling names `in_scope` and `newest`; the build adds `library_open` for
> the two cases neither fits, a retired entry's bytes and a report removed from this
> case, and puts the confirmation's `topic`, `year` and `full` on the receipt.
> Pinned by `test_an_out_of_scope_download_receipt_fails_in_scope`,
> `test_a_superseded_download_receipt_fails_newest` and
> `test_a_download_that_fails_confirmation_carries_the_confirmation_checks`.

> **Corrected after review (round 2), J-S4.** The SPA headlined every unconfirmed
> industry receipt "could not be confirmed as a full report about this industry,
> recent enough to rely on", which was false for a paid copy, a report about another
> market and one the library holds a newer copy of. The review's receipt probe
> (`fe/run_walled.mjs`) now fails on its first assertion: the headline reads "Not
> filed: the report is sold, not released freely." The outcome chip follows the same
> reason. The build reads the ruling in two places. A `no_barrier` whose sale could
> not be checked gets a headline of its own rather than the paid one, because nobody
> found it sold. The SPA tells the two apart by the lookup row's skip code, then by a
> check that could not tell (`pass: null`), then by the detail's words (round three
> removed the words, S1, below). And
> `own_site`, `bots_permitted` and `investor_section_open`, which the ruling does not
> place, sit after `newest` and before the confirmation checks. Pinned in
> `frontend/tests/industry.test.tsx` by *receipt (J-S4): a paid copy's receipt says
> it is sold, not that it could not be confirmed as a full report*, *receipt (J-S4):
> out of scope and superseded say so, in the words the ruling gives*, *receipt
> (J-S4): the headline is the first failed check in the order no_barrier, in_scope,
> newest, then the confirmation checks*, *receipt (J-S4): a paywall that could not
> be checked is never told as a sale* and *receipt (J-S4/J-S5): the checks made on
> the report itself are named in plain words, and only where the receipt carries
> them*. *receipt (J-S4 control): an entity's unconfirmed receipt keeps the entity's
> words* is the control.

> **Corrected after review (round 2), J-S5.** The SPA had no words for the new skip
> code or the new check names. `unchecked_paywall` is in `IndustryReasonCode` and is
> told as a sale that could not be checked, never as a paid report or a bare code.
> The check names are a type of their own, `IndustryReceiptCheck`, because
> `IndustryReasonCode` is for `skipped[].reason_code`, and each has a plain label.
> `library_open` has none yet (*What this does not do*). Pinned by *card (J-S5): a
> report whose sale could not be checked is told so in plain words, never as a paid
> report or a bare code*, beside the J-S4/J-S5 receipt test above.
> *Round three gave `library_open` its words (S2, below).*

> **Corrected after review (round 3), S1.** The SPA told a sale found from a sale not
> checked partly by the words of the `no_barrier` detail, and the service failed both
> with `pass: false`. A detail quotes the publisher's page, so a sale whose quoted page
> said "unavailable" was headlined as a check not made, and a check not made whose
> detail named the rule it applied ("a paid report is not a free release") was
> headlined as a sale. The service now gives an unchecked receipt's `no_barrier` `pass:
> null`, could not tell, and every such detail begins "whether the report is sold could
> not be checked". The SPA reads `pass` and the row's code, never the words. The build
> reads the ruling in one place on each side. The service keeps `pass: false` on a
> landing check a publisher barrier stopped, because a barrier was met. The SPA reads
> a row's `barrier_*` code on such a receipt as a sale not checked, with a headline
> of its own, because without the wording that receipt read as a sale. Pinned by
> `test_a_report_linked_directly_is_not_filed_when_its_page_cannot_be_searched_for`
> (the vendor answering 429 and 500; it now expects `pass: null` and the opening
> words) and, in `frontend/tests/industry.test.tsx`, by *receipt (S1): a sale that
> could not be checked is read from its check saying "could not tell", whatever the
> words of its detail*, *receipt (S1): a failed no_barrier is a sale found, whatever
> words its detail quotes; only "could not tell" is a check not made* and *receipt
> (S1): a landing check a publisher barrier stopped is told, from its row, as a sale
> not checked, never as a sale*. *receipt (J-S4): a paywall that could not be checked
> is never told as a sale* now uses the receipt shape the ruling gives. The third
> review's SPA control (`fe/unchecked.probe.test.tsx`) now fails against its own
> fixture, a receipt round two's service wrote, whose `no_barrier` fails with `pass:
> false` and was read as unchecked only by the wording this round removes. Against the
> same fixture with `no_barrier` set by hand as the ruling gives, it holds. It has not
> been run against a receipt this round's service wrote. The wording gap was listed
> under *What this does not do*, and is replaced there by what remains of it.
> *Round four holds both kinds of report this note reads: one whose landing check could
> not be made and one a publisher barrier stopped. Each now has the row
> `held_for_review` and a `held` receipt, which the SPA headlines as held (Decision 10).
> `no_barrier` still could not tell, or failed, as this note says.*

> **Corrected after review (round 3), S2.** A receipt failing `library_open` was
> headlined with the service's own detail, so a retired report and one the analyst
> removed read as two unrelated failures, neither a decision someone made on purpose.
> It is now headlined "Not filed: the library has retired this report, or the analyst
> removed it from this case.", its chip reads "not filed — retired, or removed from
> this case", and the check has a label and sits after `newest`. This was listed
> under *What this does not do*, and is removed from there. Pinned in
> `frontend/tests/industry.test.tsx` by *receipt (S2): a report the library no longer
> files into this case says so in plain words, never as a bare check*, for a retired
> report and for one removed from the case.

> **Corrected after review (round 3), the SPA's words for a sale.** Under the
> fail-closed boundary, "the report is sold" can be said of a free report: a shop
> root's one free report, or a copy whose free line names no subject. The SPA's
> words now say how far the finding goes. The `paywalled` row names what tied the
> report to a sale (the page it was reached through, an HTTP 402, a page the search
> for its title found), says that unclear means no, and says that a report its
> publisher releases freely can be fetched by hand. The paid receipt keeps J-N7's
> headline and says beside it that unclear means no. A withdrawn entry names the
> title, the address or a licensed copy of the same bytes, and says the same. The
> `unchecked_paywall` row also covers a page the search found that could not be read.
> Pinned in `frontend/tests/industry.test.tsx` by *card (fail closed): a paywalled
> report is told what ties it to a sale, that unclear means no, and that a free one
> can be fetched by hand*, *receipt (fail closed): a paid receipt says unclear means
> no, beside the headline the ruling gives*, *library (fail closed): a withdrawn entry
> says what tied it to a sale, and that unclear means no* and *card (unchecked): a
> report whose page the search found but could not read is told so, not only a search
> that could not be made*.

**A receipt a library entry rests on is never swept.** Receipt retention keeps
every receipt that a `LibraryEntry` names, whatever its age and whoever's case it
was written for, because it is the permission every case's copy of that report
rests on. No entry is ever deleted, so in practice such a receipt is kept for good.
The sweep's summary counts them (`library`). Its `held` counts the receipts a legal
hold kept, so a receipt kept only because an entry rests on it is counted under
`library` alone.

> **Corrected after review.** The sweep kept a receipt only when its own `case_id`
> was under legal hold, and that is the case that happened to fetch the report.
> With `CAM_RETRIEVAL_RECEIPT_RETENTION_DAYS` set and that case not held, the receipt
> was destroyed while a held case's copy rested on it, and the entry's `receipt_id`
> pointed at nothing. This ADR's own argument applies: a hold that a sibling case's
> purge can defeat is not a hold. Pinned by
> `test_a_receipt_a_library_entry_rests_on_is_never_swept`.

> **Corrected after review (round 2), J-N10.** That fix counted a receipt kept only
> for the library under `held` as well, so `held` no longer said how many receipts a
> legal hold had kept. Nothing reads the count, so this was cosmetic. `held` now
> counts the receipts of held cases alone; a receipt kept for both reasons is counted
> in both. The entity sweep's numbers are unchanged. Pinned by
> `test_the_sweeps_held_count_leaves_out_receipts_kept_only_for_the_library`.

### 6 — A report goes stale, a newer edition supersedes it, and a paywall withdraws it

**Staleness is a fact of the calendar**, so it is applied wherever the library is
read: at the start of every industry lookup and on `GET /library`. **It follows the
published `industry_report` rule of the document validity master** (ADR-0041), read
once per lookup and once per library list, before any database session opens, so a
hung master holds no connection. An active entry whose validity under that rule ended
before today becomes `stale`. Under a rule measured from the end of the period, its
validity runs from 31 December of its period year; under a rule measured from receipt,
or for an entry with no period year, from when the library fetched it. Its note names
the rule, its version and the day ("its validity ended on 31 December 2025:
industry_report documents are valid for 1 year from the end of their period (2024)
under the document validity master (v1), as of 2026-10-30"), so the mark can be
explained after the rule changes again. **Where no rule is published**, an active
entry whose period is older than `CAM_RETRIEVAL_INDUSTRY_MAX_AGE_YEARS` becomes stale,
with the note it always had; for a rule of N whole years from the period's end, the two
are the same arithmetic. **When the master cannot be read**, or answers with a published
`industry_report` row that cannot be parsed (an unknown unit or basis, a length out of
range), with a body that is not a list of rows, or with a list holding a row that is no
rule (not an object, or no string doctype), nothing is marked stale or valid again
on that read: a stale mark is stored, and one made on a guess would outlive
the outage. The lookup's year floor falls back to the setting, and so does what it files
from the library: an active entry the setting's age limit would stale is not filed into
the case, and nothing is marked. The lookup's notes say so, and say that the reports
filed from the library were not checked against the published rule ("… the age limit in
retrieval_industry_max_age_years (2 years) applied instead"). A held entry does not go
stale while it is held. A reviewer's approval of one the published rule has expired,
or, with no rule published, the setting has, leaves it stale, its approval kept, so a
later, longer rule revives it on that approval (Decision 10). A stale entry is filed into no new case. The lookup's
floor for a new download is the same rule's: a report published before the earliest
period year still valid today is `too_old` (Decision 3), so a report the library would
stale is not fetched either. Under a rule measured from receipt the floor is the
setting's, because a report fetched today is always received today. A stale entry's
address found again by a search is skipped as `stale`, not downloaded again.

**A stale entry the rule finds valid again is revived, but only on evidence**
(ADR-0041). When the bank lengthens the rule, or replaces the shipped default, each
`stale` entry the published rule now finds valid is read as the startup sweep reads an
entry (Decision 10), oldest period first, so that revival leaves nothing the sweep
would change:
- **its own bytes read today as a licensed copy**: it is withdrawn and its bytes are
  walled, as the sweep withdraws one ("withdrawn on <date> as the document validity
  master made it valid again: its own first pages say it is a licensed copy …");
- **bytes a wall records** (a copy wall's, or bytes any wall refused, whatever the
  record's window), **bytes withdrawn for any industry, or a stored paywall that covers
  it**: it stays stale, as approval is refused for it;
- **bytes a reviewer rejected for any industry**, its own included: it stays stale,
  whatever approval the entry itself has, because no lookup files them either;
- **bytes another industry holds on a doubt, or its own first pages' licence
  conflict**: it is held, for the strongest of those reasons. An entry a reviewer
  approved stays stale instead, because a doubt never moves an approved entry to held,
  and bytes held elsewhere on a doubt are filed into no case anyway;
- **otherwise it is active again only on evidence of a free release**: a reviewer's
  approval, or a receipt whose `free_release` check passed, on E2 alone only while its
  bytes still state a named open licence. With none it is held `no_free_release`, its
  detail saying why in its own words: "Held when a longer document validity rule made it
  valid again: it has no approval and no evidence of a free release." The note keeps
  whether it had no receipt evidence or only a line that is no longer E2.

One pass sees its own changes: each is flushed as it is made, the entries no reviewer
approved are read before the approved ones, so an approved entry sees every doubt the
same pass holds beside it, and one copy wall is written per licensed copy's bytes,
however many industries hold them. The note keeps why the entry went stale and adds
"valid again under the document validity master (v…): industry_report documents are
valid for …, so this one is valid until …" (and, when it is held, why). Revived active,
the lookup's supersession rule decides between it and any other edition, so one with a
newer active edition ends `superseded`. The lookup's notes count what was revived, what
was superseded, what was held and what was withdrawn. Only a stale entry is read: a
withdrawal, a retirement or rejection, a hold and a newer edition are not about age.
With no rule published, nothing is revived, as before. A library list can therefore
write: a stale licensed copy revived by the rule is withdrawn and walled by `GET
/library` itself. So **what the rule changes is logged and audited**: a lookup or a
library list that stales, revives, holds or withdraws anything under the rule writes
one log line ("<where>: the industry library under the document validity master (vN):
a marked stale, b valid again, c held, d withdrawn, e superseded") and one audit event,
`settings.retrieval_library_validity_applied`, with the counts and the entry ids of each
of the five changes: marked stale, revived, held, withdrawn, and the active editions a
revived entry superseded. An entry the same pass revived and then saw superseded is
counted once, as revived. The event carries no case, so it is a configuration action,
beside the library's approve and retire events, and the Configuration log shows it. A
pass that changes nothing, and the no-rule path, write neither.

**Supersession is by edition.** A confirmed report whose publisher's registrable
domain and title stem match an active entry, with different bytes, supersedes it
unless that entry is the later edition. The older entry becomes `superseded`, with
`superseded_by` naming the newer and a note. One edition is later than another by
its period. Within one year it is later by `published_on`, when both copies say when
in the year they were published. When either says only its year, the one met later
is taken as the reissue. The stem is the title with its years, numbers, months,
quarters and edition words removed. That is what makes "Global Steel Outlook 2026" a
newer edition of "Global Steel Outlook 2025" and not of the same publisher's "Steel
Price Monitor 2025". One publisher never supersedes another's report. An older
edition found after the newer one is skipped as `superseded`, unless the library will not
file the newer one: a stored wall records its bytes, whatever the record's age, its bytes
are withdrawn under another entry, or a reviewer rejected them for another industry while
nobody approved this one (`will_not_file`, the one predicate the lookup's plan, its
filing from the library, its later-edition check and an approval's or a revival's
supersession all read). That edition is filed into no case, so it is no later edition of
anything, the next later edition decides, and with none left the older one found is
filed and the note names the edition passed over. Bytes the library
holds as a non-active entry, found again, are skipped with that entry's status. A
retired or withdrawn report is not put back by a search that finds it again. A held
entry supersedes nothing and is superseded by nothing while it is held, so **a
reviewer's approval re-runs supersession by the same rule**, in the entry's own
industry: approved beside a later edition already active, the entry becomes
`superseded` at once, and approved as the later edition, it supersedes the older
active ones (Decision 10). A later edition the library will not file supersedes nothing
there either, and is left as it is: kept `superseded` beside it, an approved or revived
free edition was filed into no case for an edition no case is filed.

> **Corrected after review.** Supersession needed a strictly later year. A revised
> reissue of the same year became a second active entry, and both the corrected
> outlook and the one it corrects were filed into every new case. Pinned by
> `test_a_same_year_reissue_supersedes_the_earlier_copy` and
> `test_an_earlier_printing_found_after_its_reissue_is_not_filed`.

**A paywall withdraws an active, a held, a stale or a superseded entry.** A paywall met
on a lookup that covers a report the library holds active, holds for review, holds
stale or holds superseded withdraws the entry, whatever industry it was filed under.
For a held entry, the wall settles the question its review was waiting on. A wall is
not about age, so a stale or superseded entry is withdrawn too, and its bytes are
recorded on the wall as refused (`refused_sha256`), which counts whatever the record's
window: left stale with only the wall's record, the paid report went back into every
new case once the record ran out and a longer validity rule revived it. It covers it by exactly the rule a filing is refused by (Decision 1): on the
publisher's registrable domain, a walled address of the entry's, the one report file
the page sells, or a report the page names by any of the stems the entry is known by
(`stems`), the last narrowed only by one plain year. An entry written before `stems`
existed is known by its title stem and the stems its addresses spell. A licensed copy
withdraws only an entry with its own bytes, and **any wall that refused a report's
bytes, whatever its kind, covers an entry of those bytes** at any address and on any
domain (`refused_sha256`, Decision 1). And a wall that covers one entry withdraws
**every entry with the same bytes, in every industry**. **Bytes a lookup downloads and
refuses under any wall withdraw every entry of them too**, whichever lookup met that
wall, on whatever domain: an active, held, stale or superseded entry of the bytes, in
every industry, is withdrawn by its bytes alone, never by the earlier wall's addresses,
and its note says so ("withdrawn on <date> by industry lookup <id>: its bytes were
downloaded on this lookup and refused as sold under a wall industry lookup <id> met: …").
Read for this lookup's own walls alone, a file
reached through a redirect onto the address an earlier lookup's shop sold was refused,
its bytes recorded on that wall, and the active entry of the same bytes went on being
filed into every new case. **Bytes refused as sold are refused for good**: bytes that a
stored wall records, a copy wall's own or bytes any wall refused, are refused whatever
the record's time, so a lookup refuses a download of them as paywalled once the record
has run out too, files no library entry of them (the lookup's note saying "a paywall the
library recorded refused these same bytes as a paid report (…), and bytes refused as sold
are refused for good"), and approve refuses them (Decision 10), as revival and the file route
already read them. Read only while the record had not run out, the bytes the file route
refused as a paid report's were filed by the next lookup, and approved straight to
active. A lapsed record's addresses, titles and years still cover nothing; only its
bytes are read. **An active entry the library will not file is counted among none of the
reports the library holds for the industry, and is no later edition** of a report a
lookup finds (Decision 4, above), nor one an approval or a revival gives way to: an entry
of such bytes, one whose bytes are withdrawn under another entry, and one whose bytes a
reviewer rejected for another industry while nobody approved it, read by one predicate,
`will_not_file`, as `_file_plan` refuses them. Counted, such an entry met the industry's
minimum, so the lookup searched for nothing; taken as the later edition it skipped a free
older one found on a refresh, or kept an approved or revived one `superseded`; and the
case got neither. Its status is left as it is, the startup sweep reads it as before, and
the lookup's note says once why it was passed over, naming a wall first where one records
the bytes ("'<title>' was not filed from the library, is not counted among the active
reports it holds for <industry>, and is no later edition of any report this lookup finds:
a paywall the library recorded refused these same bytes as a paid report (<where>,
'<quote>'), and bytes refused as sold are refused for good"; "…: the same bytes are
withdrawn from the library as '<title>'"; or "…: a reviewer rejected the same bytes as
'<title>' for the <industry> industry, and no reviewer has approved them for this one").
An entry a reviewer approved is
withdrawn too: an approval answers a doubt, never a wall. The entry was a paid study
filed as a free release, or one the evidence ties to a sale closely enough that the
boundary fails closed on it. It becomes `withdrawn`, with a
note giving the date, the lookup, where the wall was met and the quoted words. No
new case is filed it, the lookup that met the wall included. The cases that already
hold a copy keep it, each under its own retention and legal hold, as a retired
report's do. The lookup's notes say so, naming this case when it holds a copy and
counting the others, as a receipt shown to another analyst names none of them. The
lookup's `retrieval.industry_lookup` completion event lists each withdrawal in
`detail.withdrawn` (`entry_id`, the wall, `cases_holding`, `this_case_holds`), and
**every other library entry the lookup moved** that no other event names:
`detail.library_held`, each entry it moved to held by a doubt, from any path, with its
reason (`{id, reason}`); `detail.library_superseded`, each edition a report it filed
superseded; and `detail.library_stale`, each entry the age setting staled where no rule
is published. Said only in the lookup's notes, a report taken out of every new case was
named in no event of the lookup that moved it. `held` keeps its meaning, this
industry's entries held for a report the lookup decided (its `held_for_review` rows),
so an entry can be in both. An
auditor finds each holding case through the entry's `retrieval.industry_report_filed`
events. A lookup's withdrawal has no audit action of its own, because a new action must
be declared to the SPA's audit filter before the service may emit it. What the validity
rule withdraws, stales, revives, holds or supersedes is the one exception, declared to
that filter, and audited as `settings.retrieval_library_validity_applied` (above).

> **Corrected after review.** Nothing undid a report filed before its paywall was
> seen. A report linked directly, whose selling page no lookup had read, stayed
> active once a later lookup read that page, and was filed into every new case.
> Pinned by `test_a_later_lookup_that_meets_the_paywall_withdraws_the_library_entry`.
> In the SPA, *library (I-F2d): a withdrawn entry says why, that it is no longer
> filed, that filed copies stay, and shows its note*.

**A doubt holds an active or a stale entry.** A selling page this lookup met that is
not the host's root, and that links an active or stale entry's exact address among two
report files or more, holds the entry (`selling_page_links_it`), whatever industry it
was filed under. So do the same bytes met with a doubt: a selling page that links or
prints them, a doubt signal in front of them, a licence conflict or a sample's wording;
and so does a doubt met on the page in front of an entry's own address, when the search
found the entry by that address and downloaded nothing. A doubt moves **every active
and every stale entry of those bytes, in every industry**. A stale one is held as an
active one is, because a doubt is stored nowhere else: met while the entry was stale
and applied to nothing, it was lost, and a longer validity rule revived the report on
its old receipt into every new case. A doubt met on a download of bytes this industry
holds stale holds that entry before the library is asked about them, and when the
library's own answer ends the row (a later edition here, the bytes withdrawn, retired or
rejected), the doubt still holds every active or stale entry of the bytes before the
skip is raised. **A download refused once its bytes were read still speaks for those
bytes.** Refused as too old by the rule's floor, off its topic, out of its scope, with
no period, or as no full report, its bytes are in no report's pool, so what the lookup
met for them is kept for the bytes: the page's doubt, the file's own licence conflict or
sample wording (read before the confirmation for that reason), a selling page linking
the address among other files or printing a stem (rule (c) and N-L1), and a wall
covering an address, a stem, a year or the bytes themselves. Once every candidate is
decided, the wall withdraws every active, held, stale or superseded entry of the bytes
and records them as refused, and the strongest doubt holds every active or stale entry
of them, in every industry. Under a period-end rule the floor refuses a stale report's
own bytes as too old before they reach the hold, so a doubt met for them at a new
address ("Request a sample" on a page linking the same file elsewhere) was lost, and a
longer rule revived the report into every new case. Nothing is fetched for it that the
lookup would not have fetched. A held entry is filed into no new case until a
reviewer approves it. **An entry a reviewer approved is never moved back to held by a
doubt**: the reviewer saw the bytes, and a doubt is weaker than that judgment. It stays
active and is filed from the library, and only a wall withdraws it. A held entry's note
records when, by which lookup and why it was held, after any note it already had. The
cases that hold a copy keep it, as they keep a withdrawn report's. The same bytes found
at another address with no evidence, or with a check not made, leave the active entry
standing: it was filed on the evidence an earlier lookup found, and the library files
it into this case as it would anyway. Entries filed before round four, on a landing
check that met no wall, are held by the startup sweep (Decision 10).

**A report is its bytes across the whole library.** Every status decision about a
report's bytes holds by SHA-256 in every industry, and so does every match by address:
- **withdrawn** for any industry, the bytes are walled everywhere, and every lookup
  refuses them (above); an approval is refused too (Decision 10);
- **rejected** by a reviewer while they were held, for any industry: a lookup of an
  industry with no entry of its own for them neither files nor holds them, nor fetches
  their address again, and skips them `rejected_by_reviewer`. A rejection also
  overrules another industry's own active entry of the bytes, unless a reviewer approved
  that entry: it is filed into no new case, though it is still listed as `active`, and a
  search that finds it again gets `rejected_by_reviewer`. A plain retirement from active
  is read the same way by an industry with no entry of its own, which skips the bytes
  and the address as `retired`;
- **held for a doubt** in another industry (`selling_page_links_it`,
  `selling_page_names_it`, `doubt_on_page`, `licence_conflict` or `sample_of_paid`):
  held here too, whatever this industry's own lookup found. A new download is held in an
  entry of this industry's, with the other entry's reason and the detail "held for
  <industry> on a doubt". This industry's own active entry of the bytes is moved to held
  in the same words, and is filed from the library into no case; one a reviewer approved
  stays active, but is filed into no case either while the bytes are held there, and the
  lookup's row points at the other industry's held entry. Such an entry does not count
  toward the reports the library holds for the case, so the search still runs;
- **held for want of evidence** in another industry (`no_free_release` or
  `unchecked_paywall`): **no answer here.** Another industry's lookup not finding E1 or
  E2 is not a doubt, and it does not override this industry's own E1 or E2. Its own
  evidence files the bytes, and its own active entry of them stands.

What to **file** stays each industry's own decision: another industry's active entry
files nothing here, and supersession and staleness stay within one industry. Approving
one industry's entry approves only that entry.

> **Corrected after review (round 4), the library under the lattice.** A doubt met
> for a report the library held active left it active, and it was filed into every
> new case. A wall withdrew only active entries. A held entry is now withdrawn by a
> wall as an active one is, and an active entry is held by a doubt, through one rule
> shared with the approve route's check (`_covers_entry`, Decision 10). The build
> reads the ruling in one place, which opens no new filing path. Only the five doubts
> move an active entry to held; no evidence found, or a check not made, at another
> address leaves it as it was. Pinned by
> `test_an_active_entry_is_held_when_a_selling_page_links_it_among_other_files`,
> `test_the_same_bytes_met_with_a_doubt_move_the_active_entry_to_held` and
> `test_a_held_entry_is_withdrawn_when_a_wall_later_covers_it`. *Round five applies
> both rules by the bytes in every industry (N-M4, below), and round six keeps a doubt
> from moving an entry a reviewer approved (P-O2, Decision 1).*

> **Corrected after review (round 5), N-M4.** The library's memory of a report was kept
> per industry. A report a reviewer had rejected was filed by a lookup for another
> industry, against the retire route's own promise that a later search would not file
> it again. A report held for a doubt was filed by another industry's lookup on its E1,
> past the review. And an active entry whose bytes another industry's lookup met with a
> doubt stayed active, and was filed into its next case. A report is its bytes across
> the whole library now (above), and the retire route records the status it retired an
> entry from (`retired_from`, a column added at startup), so a rejection is told from a
> plain retirement. The build reads the ruling in five places, each failing closed.
> Approve answers `409` for bytes withdrawn in any industry (Decision 10). A plain
> retirement from active also holds across industries for an industry with no entry of
> its own. A rejection elsewhere overrules this industry's own unapproved active entry.
> Superseded and stale stay within one industry, since supersession is ruled per
> industry, and another industry's active or held entry never stops the download, so
> this industry's own topic check still runs on the bytes. And a held reason inherited
> from another industry moves no active entry of any third industry. An entry rejected
> before `retired_from` existed is read as rejected when it was retired with a held
> reason and no approval. Pinned by
> `test_a_report_a_reviewer_rejected_is_filed_by_no_lookup_of_any_industry`,
> `test_bytes_held_for_one_industry_are_held_not_filed_by_another_on_its_own_e1`,
> `test_a_doubt_met_for_bytes_holds_their_active_entry_in_every_industry`,
> `test_bytes_withdrawn_for_one_industry_are_refused_by_every_other`,
> `test_a_wall_met_for_bytes_withdraws_every_entry_with_those_bytes_in_every_industry`,
> `test_a_rejection_for_one_industry_overrules_another_industrys_unapproved_entry`
> (the review's three probes inverted, and their kin) and
> `test_approving_one_industrys_entry_approves_only_that_entry`.
> `test_retiring_a_held_report_rejects_it_and_deletes_its_bytes` now expects
> `rejected_by_reviewer`, with a comment naming the ruling. *Round six narrowed the
> held half to bytes held for a doubt, and applied it to this industry's own entry
> (P-O4, below).*

> **Corrected after review (round 5), N-M5.** An entry the search found by its own
> address was decided as it was met, before the lookup had read everything. A page with
> a doubt that linked the entry's own address left the row `already_in_library`, applied
> the doubt to nothing, and the entry went on being filed into every new case. An entry
> matched by its address now leaves its place in the lookup's rows and is decided last,
> on everything the lookup met for that address or its bytes: walls, every doubt kind and
> rule (c), by the strict address, the lenient one for walls, and the SHA-256. A doubt
> on the page in front of an address holds the entry at it, with every active entry of
> its bytes. Pinned by `test_everything_met_for_an_address_reaches_the_entry_matched_at_it`
> (a doubt with and without a refresh, a wall, rule (c), and the bytes).

> **Corrected after review (round 5), N-M6.** A refusal did not remember the bytes. When
> a lookup refused a file at one address, the active entry holding the same bytes at
> another was neither withdrawn nor held, and the same lookup even filed those bytes
> into its case from the library; and a reviewer approving them got `200`. A wall
> compared bytes for a licensed copy alone. Every set of bytes a lookup refuses, under
> any kind of wall, is now recorded on that wall's `PaywallRecord` (`refused_sha256`, a
> column added at startup), or on the earlier lookup's record when an older wall refused
> them, before anything is withdrawn. A wall covers those bytes first, at any address
> and on any domain, for withdrawal, for filing and for the approve route's check, and
> the lookup that refused them files them from the library into no case. The build
> reads the ruling in one place beyond its words, which fails closed: refused bytes are
> covered on any domain, not only the wall's own. Pinned by
> `test_bytes_refused_at_another_address_withdraw_the_entry_that_holds_them` (an active
> entry and a held one), `test_a_wall_covers_the_bytes_it_refused_whatever_its_kind`,
> `test_a_refusal_by_a_wall_an_earlier_lookup_met_records_the_bytes_on_that_wall`,
> `test_the_approve_route_refuses_bytes_a_lookup_refused_at_another_address` and
> `test_a_stored_wall_that_refused_the_bytes_refuses_their_approval` (the review's three
> probes inverted).

> **Corrected after review (round 6), P-O4.** Round five held a new download of bytes
> another industry held, whatever the other entry's reason, but left this industry's
> own active entry of them active and filed it from the library, even when the other
> industry held them for a doubt. So bytes another industry's reviewer had yet to clear
> on a doubt reached this industry's new cases. Bytes held anywhere for a doubt
> are held in every industry now, this industry's active entry included, and are filed
> from no industry's library (above). Bytes held elsewhere for want of evidence
> (`no_free_release`, `unchecked_paywall`) override nothing here: absence of evidence
> elsewhere is not a doubt, and held over this industry's own E1 or E2, a free report
> was held for what another lookup did not find. The build reads the ruling in one place
> beside P-O2: an approved entry of this industry's is not moved to held, but is filed
> into no case from this library while the bytes are held there. A held row now quotes
> the hold's own detail when this lookup held the entry, and another industry's entry is
> not counted in this lookup's `held`. Pinned by
> `test_bytes_held_elsewhere_on_a_doubt_hold_this_industrys_active_entry`,
> `test_bytes_held_elsewhere_on_a_doubt_hold_a_new_entry_here`,
> `test_bytes_held_elsewhere_on_a_doubt_hold_the_entry_reached_at_another_address` and
> `test_bytes_held_elsewhere_on_a_doubt_are_filed_from_no_approved_entry_either`.
> `test_bytes_held_elsewhere_for_want_of_evidence_do_not_override_this_industrys_e1`
> is the ruled control, for this industry's active entry and for a new one. Round five's
> `test_bytes_held_for_one_industry_are_held_not_filed_by_another_on_its_own_e1` now
> expects the ruled detail.

The cases that already hold a stale, superseded or withdrawn report keep their
copies (Decision 5). Staleness, supersession and withdrawal are recorded in the
entry's `note` and the lookup's `notes`. Staleness and supersession emit no audit
event of their own.

**Retiring keeps the note an entry already has.** A reviewer may retire an active,
stale, superseded, withdrawn or held entry, with a note. The entry records the status
it was retired from (`retired_from`). Retiring a held entry rejects it, for every
industry, and deletes its bytes too (Decision 10). A note the entry already has (why
it was withdrawn, went stale or was superseded) is kept, and the retirement's
follows it: `<earlier note> | then retired: <reviewer's note>`. An entry with no note
takes the retirement's alone. The library's status filter offers `withdrawn` beside
the other statuses, and the service accepts it.

> **Corrected after review (round 2), J-N8.** Retiring a withdrawn entry replaced its
> note with the retirement's. The record that it was a paid report filed as a free
> release was then gone from the library, and survived only in the lookup's notes and
> its completion event. This was listed under *What this does not do*, and is removed
> from there. Pinned by `test_retiring_a_withdrawn_entry_keeps_its_withdrawal_note`;
> `test_retiring_an_active_entry_records_its_note_alone` is the control.

> **Corrected after review (round 2), J-S3.** With the note kept, Retire stays
> offered on a withdrawn entry. Its dialog now says the existing note is kept and the
> reviewer's reason is added after it, and quotes the note. Pinned in
> `frontend/tests/industry.test.tsx` by *library (J-S3): Retire stays offered on a
> withdrawn entry, the dialog says its note is kept, and the retired row shows both
> notes*, which failed on the dialog before the change; the retired row already
> showed the whole note.

> **Corrected after review (round 2), J-S2.** The ruling asked that the library's
> status filter offer "withdrawn", in the SPA and on the route. Both already did:
> the SPA builds its options from the status wording, and the route's pattern is
> built from `LIBRARY_STATUSES`, which holds `withdrawn`. No change was made. The
> two tests pin it and passed before and after, so they could not be seen failing:
> `test_the_librarys_status_filter_lists_withdrawn_reports`, and *library (J-S2):
> the status filter offers "withdrawn" and sends it to the service as that word*.

### 7 — Licensing is recorded, never a check

The user's decision 4, and R6. `terms.licence_notes` reads the terms the download
rested on (the same text check 1 read) and quotes each clause that restricts
commercial use, redistribution or reproduction. Each quote is a sentence as the
publisher wrote it, at most 400 characters, and there are at most six, distinct and
in order. Each pattern needs a **restriction**, not a mention. "All content is
protected by copyright" restricts nothing, and quoted it would put a note on every
site in the world and make the real ones unreadable.

The quotes go onto the receipt, the library entry, the lookup's `filed` items, the
`retrieval.industry_report_filed` event and the filed document's retrieval metadata.
The document service records them in the `document.retrieved` event, where "on what
terms did this reach the file" is answered. The SPA flags them. Nothing reads them to
decide anything: `read_terms_deterministic` and `combine` never see them, and a
filing is never refused for carrying them. Check 1 asks only whether a robot may
fetch the report. What may be done with the report once it is read is a different
question. Whether a credit memo is commercial use under a given publisher's terms is
a legal question for the bank, and the receipt gives compliance the publisher's own
words to answer it from.

### 8 — The gate is the case's country's

The lookup's country goes through the same country gate as an entity lookup (R4),
**before the library is read**: clearance by a recorded sign-off or the demo overlay,
on hold, unclassified, or outside the fifty. A lookup the gate refuses builds no
fetcher, sends nothing and files nothing, not even a report the library already
holds. That is the same way an uncleared entity never reaches the register.

**The lookup's country must be one of the case's countries of exposure.** The
analyst names one, as an ISO code or an alias such as `uk`, or names none and gets
the case's first. A country the case is not exposed to is refused with a `422`
before anything is recorded. Otherwise any cleared country could be named, and a
case exposed only to an uncleared market would be filed another country's reports
under that country's clearance.

**"Global" is a choice of its own.** `country: "global"` asks for global reports
alone. It is gated on the case's first country of exposure, its searches are
country-free (Decision 4), and it is filed only global entries. The lookup records
`country: "global"` and, as `gate_country`, the country it was gated on. A case with
no country of exposure has nothing to gate a global lookup on, and stops at the
gate. A blank or absent country is still the case's first country of exposure, and
that lookup files the country's entries together with the global ones.

> **Corrected after review.** Nothing tied the named country to the case. A case
> exposed only to an uncleared country could be filed a cleared country's reports
> (the review's residual, left to the integrator, who ruled it closed). Pinned by
> `test_the_lookup_country_must_be_one_of_the_cases_exposure_countries`. The SPA's
> country select still offers every country, so an analyst who picks one the case
> is not exposed to learns of the refusal only from the error (until round 2: J-S1,
> below).

> **Corrected after review.** The SPA's "Global — reports not specific to one
> country" sent `country: ""`, which the service runs as the case's first country of
> exposure, country-specific reports and the country query included. The option now
> sends `"global"`, and the service runs it as above. Pinned by
> `test_global_is_its_own_choice_gated_on_the_first_exposure_country` and, in
> `frontend/tests/industry.test.tsx`, by *form (I-F14): Global is sent as the word
> "global", never as a blank the service reads as the case's country*, *gate
> (I-F14): the global choice is gated on the case's first exposure country, as the
> form now spells it* and *card (I-F14): a lookup the service records as "global" is
> labelled Global*.

> **Corrected after review (round 2), J-S1.** The SPA's country select still offered
> every country, so an analyst who chose one the case is not exposed to learned of
> the refusal only from the `422`. It now offers the case's countries of exposure,
> primary first, and Global. A blank first entry is skipped, as the service skips
> it. A chosen country outside the case's list is stopped before anything is sent,
> and the gate check still runs on the country chosen. A case with no country of
> exposure offers Global alone, and since Global is gated on the first country of
> exposure, the card says it cannot run and why. The hint no longer says "the
> service decides". This was listed under *What this does not do*, and is removed
> from there. Pinned in `frontend/tests/industry.test.tsx` by *form (J-S1): the
> country choice offers only the case's exposure countries, and Global*, *form
> (J-S1): a case with no exposure country offers Global alone*, *gate (J-S1): Global
> on a case with no exposure country is gated on nothing, so the card says it cannot
> run, and why* and *gate (J-S1): the gate still runs on the country chosen, and a
> country the case is not exposed to is stopped*. The earlier *form (I-F14)* test
> now passes the case's exposure countries, because the select no longer takes a
> single country.

**Scope is the list of countries a report covers, read from its title first.** A
new entry's scope is read from the report itself, not from the request. Its title
is its title line, chosen as Decision 4 says, so a series banner or the publisher's
name above the title is not it:

1. **A title that says global, world or worldwide** makes the report global.
2. **A title that names countries or a region** makes the scope exactly those
   countries and that region's members, however many, and the body is not read.
   Aliases count, cities included: Dubai, Abu Dhabi and Sharjah are the UAE's, KSA,
   Riyadh, Jeddah and Dammam Saudi Arabia's, and a market's capital and major
   commercial cities are its own (Doha Qatar's, Kuwait City Kuwait's, Manama
   Bahrain's, Muscat Oman's, Cairo Egypt's, Amman Jordan's, Mumbai and New Delhi
   India's, and so on for thirty-five markets). The cities a commodity price, an
   exchange or a benchmark is named after (London, New York, Tokyo, Shanghai,
   Rotterdam and the like) are left out, because a global metals report names them
   on every page, and so are cities that are also people's or other places' names.
   The regions are the GCC (AE, SA, QA, KW, BH, OM), MENA (the Middle East and North Africa: the GCC with EG, JO, LB, MA,
   TN, DZ and IQ) and ASEAN (SG, MY, ID, TH, PH, VN). The GCC is named by "GCC", "Gulf
   Cooperation Council", "Arabian Gulf", "Persian Gulf", "Gulf states", "Gulf region",
   "Gulf countries", and "the Gulf" when "of" or "Coast" does not follow it: "the Gulf
   of Mexico", "the Gulf Coast", "the Gulf of Thailand" and "the Gulf of Guinea" name no
   region. A country inside an
   organisation's name names no market: one followed within two words by "centre",
   "center", "bank", "authority", "ministry", "council", "chamber", "agency" or
   "fund" ("Kuwait Financial Centre", "Qatar Central Bank"), or after one of them
   and "of" ("Central Bank of Egypt").
3. **Otherwise the opening is read**, its first 6,000 characters, with two kinds of
   line taken out. One is every address, contact and registration line: a line with
   an email or web address, "Tel", "Fax", "P.O. Box", "Floor", "Street", "Road",
   "Suite", "Ltd", "Limited", "LLC", "Inc", "GmbH", "PLC", "Registered",
   "Copyright", "©" or a postcode. The other is every line of a publisher's imprint
   block: the line that starts it ("Published by", "Printed in", "©", "All rights
   reserved", "ISBN", "Contact us", "Head office", "Registered office" and the
   like) and the short lines after it. In what remains, a market is a country whose
   **name** appears at least twice. A nationality used as an adjective ("Saudi
   buyers") is no name, so "Saudi" counts in a title and not in the body.
4. **One to three such countries are the scope.** None is global. Four or more are
   global, unless every one of them is a member of one region, when they are the
   scope: a GCC report naming its six markets twice each is those six.

The names are the gate's fifty countries' names and aliases (UAE, UK, KSA and the
like) and thirty-two more markets a Gulf bank's reports cover (Qatar, Kuwait, Oman
and others). An entry is filed into a case when it is global or names the lookup's
country. Names that are also ordinary words or people ("Georgia", "Chad") are left
out, so a report on one of those markets reads as global. Jordan is read by its
capital and its formal name ("Hashemite Kingdom of Jordan") only, never by
"Jordan", which is a person's name too. The names, the cities, the regions, the
organisation words, the address lines and the imprint starts are curated from memory
and unverified.

A report outside the lookup's scope is skipped `out_of_scope`, with an
`unconfirmed` receipt, and is **not** put in the library: the lookup for its own
country fetches it then. A URL the library already holds is the same report. When
its scope does not cover this lookup's country, its scope is read again from the
library's own copy, and the entry is filed from the library when the new reading
covers the country. The same bytes found again at another address are re-scoped the
same way. An entry from a first build, with no `countries`, reads as scoped to its
one `country` until a lookup reads it again.

> **Corrected after review.** A report's scope was either the first case's country
> or global, and matching by URL ignored scope. A global outlook whose opening listed
> the UAE among its chapters was scoped AE. A US case's search then found it, skipped
> it as `already_in_library` and ended `none_found`, although the report named the
> United States too. The reverse also happened: a Saudi market report found by a UAE
> lookup was scoped global and filed into a US case. Pinned by
> `test_a_report_naming_many_countries_is_global_and_reaches_every_country`,
> `test_a_report_on_another_market_is_filed_into_that_markets_cases_only`,
> `test_a_url_already_in_the_library_has_its_scope_read_again_for_this_country` and
> `test_the_librarys_country_filter_reads_every_market_a_report_names`. In the SPA,
> *library (I-F5): a report naming several countries lists each, and one naming none
> is Global* and *library (I-F5): the country filter finds a report under every
> country it names; Global only finds the global ones*.

> **Corrected after review (round 2), J-N6.** Round one's fix read any country named
> once in the first 6,000 characters as a market. A publisher's address ("London,
> United Kingdom") scoped a UAE report `['AE', 'GB']`, and it was filed into a UK
> case. A Dubai report that named its buyers' nationalities was scoped `['IN', 'GB',
> 'RU']`, refused for the UAE case and filed for India. A UAE report naming three
> supplier countries counted four markets and became global. Scope is now read from
> the title first, and the body counts names said twice with addresses, imprints and
> nationalities taken out. The build reads the ruling's "title region" as the
> cover's title line, scopes a title naming four countries or more to exactly those
> (the title wins), and adds the UAE's and Saudi Arabia's cities as aliases. Pinned
> by `test_a_publishers_address_is_not_a_market`,
> `test_a_title_naming_its_market_wins_over_the_suppliers_its_body_names` (the
> ruling's "UAE Steel Market 2026" control), `test_a_city_in_the_title_names_its_country`,
> `test_a_nationality_or_a_name_said_once_is_not_a_market`,
> `test_address_contact_and_imprint_lines_name_no_market` and, end to end,
> `test_a_uae_report_with_a_london_publisher_is_not_filed_into_a_uk_case` and
> `test_a_dubai_report_is_the_uaes_whatever_its_buyers_nationalities`.
> `test_with_no_country_in_the_title_a_market_is_a_name_the_body_says_twice` (the
> ruling's "Steel in the GCC" control) and
> `test_four_markets_named_twice_in_the_body_are_global` are the controls.
> *Round three scopes a region to its members (K-M5, below), so both controls were
> retitled: "Steel in the GCC" and "Steel in the Gulf" now name a region. The first
> is now a "Regional Steel Review" whose body names three markets, and the second
> names four markets of no one region. Round three also keeps an organisation's name
> from scoping (L4) and adds capitals (L5).*

> **Corrected after review (round 3), K-M5.** A GCC report that named its six markets
> counted six countries, four or more, and was global, and so it was filed into a US
> case. Round two's own GCC control named only three. A title naming a region is now
> scoped to the region's members, and in the body, four or more countries that all
> belong to one region are those countries. The regions are a curated table, from
> memory and unverified, holding only countries the scope reader knows. This narrows
> what a regional report is shared with, and is no paywall question. Pinned by
> `test_a_title_naming_a_region_is_scoped_to_its_members` (GCC, the Gulf Cooperation
> Council, "the Gulf", MENA, ASEAN, and Egypt with the GCC),
> `test_four_markets_of_one_region_named_in_the_body_are_those_markets_not_the_world`
> and, end to end, `test_a_gcc_report_is_not_filed_into_a_us_case` (the review's two
> probes inverted). Four of round two's scope controls were titled "Steel in the GCC"
> or "Steel in the Gulf", and were retitled to keep testing what they tested.

> **Corrected after review (round 4), K-M5 and "the Gulf".** "The Gulf" counted as the
> GCC wherever it stood. So "Offshore Drilling in the Gulf of Mexico" was scoped to the
> six GCC markets and Mexico, and "Petrochemicals on the Gulf Coast" to the GCC. "The
> Gulf" now counts only when "of" or "Coast" does not follow it, beside the names the
> ruling lists. This narrows whom a report is shared with, and is no paywall question.
> Pinned by `test_the_gulf_is_the_gcc_only_when_no_of_or_coast_follows_it` (the
> review's two probes inverted, the Gulf of Guinea, and three of the ruling's names).

> **Corrected after review (round 3), L4.** "The title wins" let a Gulf research
> house's name scope its report: "Kuwait Financial Centre" on the first cover line
> scoped a GCC report `['KW']`, and every other GCC case refused it. The title line no
> longer is the publisher's or an organisation's name (Decision 4), and a country
> inside an organisation's name on the title line scopes nothing. The build reads the
> ruling in one place: the organisation's word may follow the country within two
> words, which is what makes "Kuwait Financial Centre" match, and "<organisation> of
> <country>" counts too. Pinned by
> `test_a_country_inside_an_organisations_name_on_the_title_line_scopes_nothing`
> ("Qatar Central Bank …", "Central Bank of Egypt …", "Kuwait Financial Centre" above
> a GCC title); "Kuwait Banking Sector Report 2026", scoped `['KW']`, is the control.
> "Turkey" the bird is a LOW residual the ruling keeps (*What this does not do*).

> **Corrected after review (round 3), L5.** A capital named no market, so a "Doha
> Hotel Market Review" was global. Capitals and major commercial cities now name their
> country, from memory and unverified. Pinned by
> `test_a_capital_or_a_major_city_in_the_title_names_its_country` (Doha, Manama,
> Muscat, Cairo, Amman, Mumbai, New Delhi, Jakarta).

**The publisher's own jurisdiction is not known, and nothing gates on it.** A host
name does not say where its owner is established or where its server sits, and the
§10 sign-off is per country of the case, not per publisher. A report whose publisher
sits in an on-hold or uncleared country is fetched whenever the case's country is
cleared. That is a residual, recorded here as R4 asks.

### 9 — Evidence, everything: what this changes for ADR-0026, and the concern that was overruled

`industry_report` ("Industry Report") is a doctype in `seed/doctypes.json`, off the
bank's list and never critical (R7). It is in the `source_doc_types` of
`p2_business_assessment`, `p2_key_risks_mitigants` and `p2_financial_analysis`. It is
**not** an `external_*` doctype, so the fact extractor reads it, and a figure the
memo takes from it is `quoted`, with a green chip, like a figure from any other case
document. A test files a report through the real document service and checks the
whole chain: the shipped configuration is resolved for the case's industry, and the
case's documents are grouped and handed to sections as a run hands them. The report
reaches the grounding of all three named sections and of no section the ruling did
not name (`test_a_fetched_industry_report_reaches_the_memo_section_that_reads_it`).

**The three sections' prompts ask for it, and say what it is for.** Each shipped
prompt in `seed/prompts/` carries `{{doc:industry_report}}`, and
`p2_financial_analysis` lists it in its GROUNDING blocks. Each says, in the prompt's
own words, that an industry report's figures are **benchmarks and context** for the
industry (market size, growth, capacity, pricing, sector norms), cited to the report
that gives them, and that the borrower's own figures still come only from its own
documents. An existing install's prompts are governed masters: they do not change
until the bank republishes them.

> **Corrected after review.** No shipped prompt named the report. Worse,
> `p2_financial_analysis` said "GROUNDING — use only these blocks; never any other
> figure" and listed six doctypes without it. The report was attached to the section
> and the drafter was told not to use its figures. Pinned by
> `test_the_sections_that_ground_on_industry_reports_ask_for_them_as_benchmarks`.
> `scripts/check_seed.py` and the prompt and seed tests pass with the new wording.

**What this changes for ADR-0026:**

- **Its definition of evidence widens again.** ADR-0039 widened it to *received from
  a named party, or fetched from the entity's own publication under a permission
  receipt*. This ADR adds *or an industry report fetched from its publisher's own site
  under a permission receipt, filed as `industry_report`*.
- **Its guard needs no change.** `is_external` keys on the `external_` prefix, and
  `industry_report` does not carry it
  (`test_the_industry_report_is_evidence_not_external_material`). Connector material
  is still withheld from the extractor. A search result is still not evidence. Only
  the document at the end of a permitted fetch is.
- **It does not inherit ADR-0039's argument whole.** ADR-0039 showed that an entity's
  fetched report has all three things ADR-0026 said a snippet lacks. An industry
  report has a chain of custody and something to re-read against, but its
  counterparty is whoever the search ranked. It is evidence because the user decided
  it is, and this ADR does not claim it follows from ADR-0026's own reasoning.

**The concern, and the user's decision over it.** The integrator raised this
concern. Open search plus "evidence, everything" means a figure from any freely
released PDF can be cited in a credit memo. The PDF need only sit on a site whose
terms permit robots, be about the industry, be recent and be long enough. Its figure
would carry the same green chip, in the same evidence panel, as a figure from the
audited accounts. The one mark that would tell a reader where it came from is the
publisher's name, and **nothing ranks publishers**: a consultancy's marketing study,
a trade body's lobbying paper and a statistics office's survey would be filed and
cited alike. The user heard the concern and kept "evidence, everything". That is the
user's decision, recorded as such. It is not a conclusion the build reached.

What stands between a weak report and a memo is narrower than for an entity's
accounts, and is stated plainly:

- **The doctype and the publisher.** The figure is cited as from an Industry Report,
  which is what the publisher published, just as an investor presentation is cited
  as the entity's own unaudited account (ADR-0039 §6). The citation's label names
  the publisher's host and the report's title (Decision 5).
- **Confirmation** (Decision 3), which rejects a report that is off-topic, old,
  undated or a teaser.
- **The four checks**, which keep out a copy, a paywalled study and a site that
  forbids robots.
- **The outcome lattice**, which files a report only where the publisher's own page
  shows it released free, or the file itself states a named open licence, and holds the
  rest for a reviewer (the Decision's opening, Decision 10).
- **The receipt**, which names the publisher host and the address the bytes came
  from.
- **The prompts**, which tell the drafter that an industry report's figures are
  benchmarks and never the borrower's own.

### 10 — A report that nothing shows to be free is held for a person

A report the outcome lattice holds (the Decision's opening) becomes a `LibraryEntry`
with status `held`. It records why (`held_reason`, one of the seven codes), the
receipt's `free_release` detail (`held_detail`), and the case and lookup that held it
(`held_case_id`, `held_lookup_id`). These columns, and `approved_by` and `approved_at`,
are added at startup to a library an earlier build made, which holds none. The entry
is served with `held: {reason, detail, case_id, lookup_id}` while it is held, and with
`held: null` otherwise.

**A held entry reaches no new case.** It is filed into no new case and planned for
none, and counts toward none of the reports a lookup wants or files. It supersedes
nothing and is superseded by nothing. A wall that later covers it withdraws it, as it
withdraws an active entry (Decision 6). Its `cases_filed` counts the cases that hold a
copy whatever its status, so an entry moved to held from active says how many cases
were filed it before the hold, and those cases keep their copies. Its bytes are stored
once by SHA-256 in the library's own storage, as any entry's are, so the bytes a
reviewer approves are the ones the next case is filed, not a fresh download. They are
filed as no case document, so nothing in them can be cited.

**The same report is held once in an industry.** The same bytes already held for this
industry are not held again: the new download's receipt is `held`, and the lookup's row
points at the entry already held, quoting the hold's own detail when this lookup held
it. An address the library holds as held is not fetched at all; the row names the
entry, with no receipt. The same bytes already active and met with a doubt move that
entry to held, in every industry, unless a reviewer approved it (Decision 6). Bytes
another industry holds for a doubt are held for this industry too, in an entry of its
own; bytes it holds for want of evidence are no answer here (Decision 6).

**The lookup says what it held.** A held report's row in `skipped` has the code
`held_for_review`, the entry's id (`library_entry_id`), the reason's code
(`held_reason`), and the reason in plain words ("Held for an analyst's review: …"). The
lookup's `held` lists each entry of its own industry it held, once, and a note says how
many were held and that a reviewer approves each in the library. A held report is never
in `filed`, and `fetched` counts every download the lookup made, held ones included.

**A reviewer reads the held copy.** `GET /api/retrieval/library/{id}/file`, under
`retrieval:review`, serves an entry's bytes as an attachment
(`Content-Disposition: attachment`, `X-Content-Type-Options: nosniff`), as its own type
only when the library files that type (a PDF or a DOCX) and otherwise as
`application/octet-stream`, because the bytes are a publisher's and are never rendered
from the platform's own origin. Each download is audited
(`retrieval.library_file_downloaded`, with the case that held the entry when it is held),
because the document service's own file route audits nothing and there was no convention
to follow. It serves held, active, stale and superseded entries, and a retired one whose
bytes the library still keeps. It answers `404` once the bytes are gone, as a rejected
entry's are unless another active or held entry rests on the same bytes, and **`410`
for bytes the library serves to no one**: a withdrawn entry's; one retired after it was
withdrawn, whether its `retired_from` says so or, retired before that column was kept,
its note records "withdrawn on <date>"; and **any entry whose bytes a wall records**,
whatever its status, a copy wall's SHA-256 or bytes any wall refused
(`refused_sha256`), whatever the record's window. The message is "Withdrawn as a paid
report; the library does not serve it." for a withdrawn entry, and for a copy a wall
took out that no record names; for an entry of any other status whose bytes a wall
records, held, active, stale, superseded or retired, which nothing withdrew, it is
"Refused as a paid report; the library does not serve it." (ADR-0041): told "Withdrawn",
a reviewer looked for a withdrawal of an entry nothing had withdrawn. A paid report's bytes are kept for the cases that already hold a copy, and are
served to no one. Every entry is served with `has_file`, whether the library keeps its
bytes to serve (false for every entry the route answers `410` for), `bytes_deleted`,
true for a rejected entry whose held copy is gone, and `bytes_refused`, true when a
stored wall records its bytes, whatever the record's window, so they are refused for
good: the library list, retire and approve all serve it. The library tab
says of a held entry with `bytes_refused` "Its file was refused as a paid report, so it
cannot be opened or approved.", where it said the library held no file for it, and
offers it Reject alone; and of an active, stale, superseded or retired entry with
`bytes_refused`, in its status cell, "Its file was refused as a paid report, so the
library will not file it or open it.", keeping Retire where it is offered. A withdrawn
row says nothing more, its status saying it already.

**A reviewer approves a held report, or rejects it.** Both need `retrieval:review`, and
both are configuration changes audited with no case, as a retirement is: each changes
what every later case of the industry is filed.

- **Approve**, `POST /api/retrieval/library/{id}/approve`, takes a note of 1 to 2,000
  characters, with whitespace collapsed. It reads the published document validity rule
  once, before its session opens, as the library list does (ADR-0041). It answers `404`
  for an entry that does not exist, and `409` unless the entry is held. While the
  validity master cannot be read, or answers with a published `industry_report` row
  that cannot be parsed, a body that is not a list of rows or a list holding a row that is
  no rule, it approves nothing, and
  answers `503`
  (`upstream_unavailable`): approved straight to active, a report the rule had expired
  would be filed by any lookup whose own master read then failed, since an outage marks
  nothing stale. It answers `409` too, with the reason, in three more cases, each a wall
  the approval would go past:
  - a stored `PaywallRecord` now covers the entry, by the covers rule a filing is refused
    by, against the entry's stems, addresses and bytes, and any wall that refused the
    bytes, on any domain. Approved past a wall met since, a sold report would reach every
    later case on one person's word against the publisher's own page. And a record of
    any age that records the entry's bytes, a copy wall's own or bytes any wall refused,
    refuses it too, whatever its time, because bytes refused as sold are refused for
    good: read only while the record had not run out, the held entry of bytes a wall
    had refused was approved straight to active while the file route refused them
    (`410`). A wall whose record is in its window and covers the entry, the
    publisher's by the covers rule or any domain's that refused the bytes or is a
    licensed copy of them, answers "a paywall now covers this report: <where>
    ('<quote>'), so it is not approved as a free release"; bytes only a record past its
    window holds answer, naming the newest such wall, "these bytes were refused as a
    paid report under <its url> on <the day it was met, yyyy-mm-dd>: '<quote>', and
    bytes refused as sold are refused for good, so it is not approved as a free
    release" (ADR-0041): told that a paywall "now" covered the report, the reviewer
    looked for a wall whose record had run out months before;
  - the entry's own bytes read today as a licensed copy, and the 409 quotes the marker.
    Held for want of E2 on a stamp an earlier build read as open, a purchaser's copy was
    approved and filed into every later case;
  - the same bytes are withdrawn from the library for another industry.

  Otherwise the entry becomes `active`, its note gains "approved: <note>" after any note
  it had, and `approved_by` and `approved_at` are set. **An approval of a report the
  published rule says has expired leaves it `stale`** (`200`): the approval is kept, the
  note gains the stale note after it ("… | then its validity ended on …"), and
  supersession is not run, because a stale entry supersedes nothing. **With no rule
  published, the age setting decides the same way**, by `mark_stale`'s own arithmetic:
  an entry whose period is older than `CAM_RETRIEVAL_INDUSTRY_MAX_AGE_YEARS` is left
  `stale`, its note gaining "… | then its period (2023) is older than 2 years
  (retrieval_industry_max_age_years), as of …", and there is no `503` on that path.
  Approved straight to active, such a report was promised to the case that held it, and
  the next list staled it. A later, longer
  rule revives it on that approval (Decision 6). **Supersession is re-run** by the
  lookup's own rule (Decision 6): approved beside a later edition or reissue already
  active, the entry is kept `superseded`, with `superseded_by` and a note saying so, and
  the approval still succeeds (`200`, the entry served as it now stands); approved as
  the later edition, it supersedes the older active ones. A later edition the library
  will not file (Decision 6) supersedes nothing: the approved entry is `active`, its
  `superseded_by` null, and that edition is left as it is. The audit action is
  `settings.retrieval_library_entry_approved`, and its detail says what became of the
  entry (`status`, `superseded_by`, `supersedes`). The route files nothing: the case that
  held the report is filed it on its next industry lookup, from the library, as every
  case of the industry is.
- **Reject** is the existing retire route. Retiring a held entry rejects it for every
  industry (Decision 6), and also deletes its bytes from the library, because no new
  case will be filed them. They are kept only while another active or held entry rests
  on the same bytes. The row, its SHA-256 and its addresses stay, so a later search that
  finds the same report neither files it nor holds it again, and skips it
  `rejected_by_reviewer`. The retirement's audit detail says whether the bytes went
  (`bytes_deleted`), and so does the entry itself.

`GET /api/retrieval/library?status=held` lists the queue through the existing filter.

**The library is read again at every start.** At service startup, with no migration
script for anyone to remember, every active and every held entry is read by today's
rules, and every stale and every superseded entry for a licensed copy alone, because
neither files into a new case but either could still be served. The sweep is
idempotent:
- **its own bytes, by today's licence reading.** A licensed copy is **withdrawn**,
  approved or not, whichever of those four statuses it had, as a wall withdraws one,
  and its bytes are recorded on a copy wall of the sweep's own (a `PaywallRecord` with
  the copy's `sha256`, `refused_sha256` and no lookup, for one terms re-read window), so
  every lookup refuses them, no approval passes them and the file route serves them to
  no one. An active or held entry's licence conflict is held as `licence_conflict`,
  unless a reviewer approved the entry or it is held already for a stronger reason;
- **its evidence.** An active entry with no reviewer's approval, whose receipt has no
  `free_release` check that passed, is held as `no_free_release`, with the detail "filed
  before free-release evidence was required; held for a reviewer". One whose receipt
  passed on E2 alone is held the same way unless its first pages still state a named
  open licence, with the detail that its line is no longer evidence of a free release;
  an unreadable copy is held too. An E1 cannot be read again without asking the
  publisher, and stands until a lookup meets the page again.

An entry the sweep holds is held for no case and by no lookup. The log says how many
entries were withdrawn and how many held.

**Why a queue, rather than a refusal.** A free report refused is gone from the library
until an analyst uploads it by hand. A report held keeps its bytes, its receipt and
the reason, and one approval files it into every case of the industry. The queue is
the spec's own fallback to the analyst (§5), and it follows the user's choice for
terms of use: record, don't block, and let compliance decide.

> **Corrected after review (round 4), the held queue.** Rounds one to three had two
> outcomes, filed or not, so a report nothing showed to be free was filed, and a report
> a doubt touched was refused. The held state, its columns, the lookup's `held` list,
> the `held` receipt outcome, the approve route, and the deletion of a rejected
> report's bytes are new. The build reads the ruling in two places. `held` is served
> only while the entry is held. And `cases_filed` reads 0 for every held entry, even
> one moved to held from active whose earlier cases keep their copies. Pinned by
> `test_a_held_report_is_listed_by_the_held_filter_with_its_reason`,
> `test_a_reviewer_approves_a_held_report_and_the_case_that_held_it_gets_it_next` (403
> without `retrieval:review`, 422 on a missing, blank or over-long note, 404, 200, the
> audit event, 409 once no longer held, and the next lookup filing it),
> `test_approving_a_held_report_keeps_the_note_already_there`,
> `test_a_held_report_a_stored_paywall_now_covers_is_not_approved` (409),
> `test_retiring_a_held_report_rejects_it_and_deletes_its_bytes`,
> `test_a_held_report_is_neither_fetched_nor_held_again_by_a_later_lookup`,
> `test_a_held_entry_is_filed_into_no_case_until_approved_then_by_the_next_lookup`,
> `test_a_held_report_does_not_count_toward_the_reports_a_lookup_wants` and
> `test_every_held_reason_has_plain_words`.
> `test_retiring_an_active_report_deletes_no_bytes` is the control.
> `test_the_library_entry_records_what_the_contract_names` gains the new keys. The
> audit service sorts actions into families by prefix and holds no list to extend, so
> `test_the_industry_events_are_case_family_and_retiring_is_configuration` now files
> the approval under configuration too. It passed before the change. *Round five counts
> `cases_filed` whatever the status, serves the held bytes, re-runs supersession on
> approval and sweeps the library at startup (N-L3, below); round six adds the sweep's
> licence reading and two more `409`s (P-O6, below).*

> **Corrected after review (round 4), the SPA's held queue.** The SPA had no held
> state. Its library tab now offers Held in the status filter and opens on
> `?status=held`. It shows how many reports are held, and says why each is held in
> plain words. A reviewer is offered Approve, which needs a note and says that the
> case that held the report gets it on its next industry lookup, and Reject, which is
> the retire route and says that the held copy is deleted and that a later search will
> not file it again. Retire is not offered on a held row, and neither action is offered
> without `retrieval:review`. A `409`, `404`, `403` or `422` is a sentence, never the
> bare code. The case's industry card shows a held report as "Held for an analyst's
> review", with its reason and a link to the held reports, never as filed. The receipt
> headlines a held download "Held for review: <the reason>", and says the
> `free_release` check in plain words. The build reads the ruling in four places, each
> showing less as filed. A receipt opened from a `held_for_review` row is drawn as
> held, whatever outcome it records. A `free_release` that failed is headlined as the
> sale, and one that could not tell never outranks a confirmation check. A copy already
> filed whose entry this lookup held stays shown as filed, with a note that it is now
> held, because the copy really is on the case. And a `none_found` lookup that held
> something is chipped "nothing filed — held for review". Pinned in
> `frontend/tests/industry.test.tsx` by the tests named *library (round 4)*, *card
> (round 4)*, *receipt (round 4)* and *audit (round 4)*, among them *library (round
> 4): a held row says why in plain words, never as a code*, one per reason, *library
> (round 4): a held row offers Approve and Reject to a reviewer, never Retire, and
> nothing to anyone else*, *library (round 4): a 409 on approve is a clear message
> that says why it may have happened, never the bare code*, *card (round 4): a held
> report is "Held for an analyst's review", with its reason in plain words and a link
> to the held reports, never as filed*, *receipt (round 4): a held receipt is
> headlined "Held for review", with the reason and the free_release check in plain
> words*, one per reason, and *audit (round 4): approving a held report is nameable in
> the trail, under configuration beside the retirement*.

> **Corrected after review (round 5), N-L3.** The held queue was hard to use. No route
> served the held bytes, so a reviewer saw only the reason and the source address, and
> an approval was a guess. Approval re-ran no supersession, so an approved older
> edition was filed beside the newer one already active. `cases_filed` read 0 for an
> entry moved to held from active although cases held copies, and a lookup that held its
> report said it had fetched nothing. And the entries filed before round four, on a
> landing check that met no wall, stayed active with nothing to move them. The file
> route, `has_file` and `bytes_deleted`, supersession on approval, the counts and the
> startup sweep are as above. The approve route's audit detail gains `status`,
> `superseded_by` and `supersedes`. The build reads the ruling in two places. The
> download is audited as `retrieval.library_file_downloaded`, the action the ruling named
> for want of a convention. And `fetched` counts every download, the refused and the
> off-topic ones included, which is the ruling's "every download" read literally. Old
> entries rejected before `retired_from` existed get no backfill, and are read as
> rejected by their held reason with no approval (Decision 6). Pinned by
> `test_a_reviewer_opens_a_held_copy_and_the_download_is_audited`,
> `test_the_held_copy_is_served_only_as_a_type_the_library_files`,
> `test_a_rejected_entry_has_no_file_and_says_its_held_copy_was_deleted`,
> `test_approving_an_older_edition_beside_a_newer_active_one_keeps_it_superseded`,
> `test_approving_a_newer_edition_supersedes_the_older_active_one`,
> `test_an_entry_counts_the_cases_holding_a_copy_whatever_its_status`,
> `test_startup_holds_an_active_entry_filed_without_evidence_of_a_free_release`
> (idempotent, and logged with the count), `test_approving_bytes_withdrawn_for_another_industry_is_refused`
> and `test_a_lookup_counts_every_download_as_fetched_held_ones_included`.
> `test_a_report_with_no_positive_evidence_is_held_and_filed_into_no_case` now expects
> `fetched` 1, with a comment naming the ruling, and
> `test_the_library_entry_records_what_the_contract_names` and
> `test_a_reviewer_approves_a_held_report_and_the_case_that_held_it_gets_it_next` gain
> the new keys. `test_the_industry_events_are_case_family_and_retiring_is_configuration`
> gains the download action; it passed before the change, because the audit service
> sorts actions into families by prefix.

> **Corrected after review (round 5), the SPA's held queue.** A held row now offers
> "Open the held copy" to a `retrieval:review` holder when the entry has a file, and to
> no one else; it downloads the file, matching the route's attachment, and never renders
> it in the app, and a refusal is a sentence. A rejected row whose held copy was deleted
> says "Held copy deleted". An approval the service kept as superseded says so, and
> Approve's dialog says that a newer edition already in the library keeps this one
> superseded. The held status says what is true: the report is filed into no case and
> cannot be cited until a reviewer approves it, where it said the copy was kept apart
> from the library. Reject says what stays on the cases and that a rejection holds for
> every industry, and its message says whether the held copy was deleted, as the service
> answered. `rejected_by_reviewer`, the startup sweep's held detail and the download's
> audit action have plain words, and a receipt whose bytes a reviewer rejected is
> headlined as that rejection. The held reasons' words follow the rulings, and the
> approve `409` for bytes withdrawn in another industry is a sentence. The build reads
> the ruling in six places, each changing words only or showing less: rows and dialogs
> add that cases filed before the hold keep their copies whenever `cases_filed` is above
> zero; four round-four tests share an updated doubt-wording pattern, two row fixtures
> pass the new file handler, and "deleted" is said only when `bytes_deleted` is true; the
> held reasons' words were written against the rulings, not against the doubt code as it
> landed; a swept entry is recognised by the words of its detail; the held copy is
> downloaded, never shown inline; and an entry served with no `has_file` is offered no
> button, so an older service gets no request that would answer `404`. Pinned in
> `frontend/tests/industry.test.tsx` by the tests named *library (round 5)*, *card
> (round 5)*, *receipt (round 5)* and *audit (round 5)*, among them *library (round 5): a
> held row offers "Open the held copy" to a reviewer when the library holds its file,
> and to no one else*, *library (round 5): opening the held copy GETs the file route
> under the entry, and a refusal is plain words*, *library (round 5): a rejected row
> whose held copy was deleted says "Held copy deleted"*, *library (round 5): an approval
> the service kept as superseded says so, never that a case gets it*, *library (round 5):
> a report the startup sweep held says it was filed before evidence was required, not
> that a search found none* and *card (round 5): a report a reviewer rejected is told in
> plain words, for this industry or any other, never as the code*.

> **Corrected after review (round 6), P-O6.** The startup sweep held a round-four entry
> filed on "Licensed to: You" as `no_free_release`, stored no wall for it, and a
> reviewer's approval then answered `200`: a purchaser's copy went into every later
> case on an approval of a stamp the rules now read as a sale. The sweep now reads the
> library's own bytes of every active and every held entry by today's licence reading
> (above): a licensed copy is withdrawn and its bytes walled, a conflict held. Approve
> answers `409` for bytes that read today as a licensed copy, quoting the marker. A
> stored wall written with no lookup was hidden from every caller that passed none, and
> is read by all of them now. The startup log counts the withdrawn and the held apart.
> The build reads the ruling in one place beside P-O2: the sweep does not re-hold an
> approved entry for a licence conflict, because every restart would otherwise undo the
> approval; it does withdraw an approved licensed copy. Pinned by
> `test_the_sweep_withdraws_a_purchasers_copy_and_walls_its_bytes` (an active entry and a
> held one), `test_the_sweep_withdraws_an_approved_licensed_copy_but_holds_no_approved_conflict`,
> `test_the_sweep_holds_a_held_entrys_conflict_as_one_and_is_idempotent` and
> `test_approve_refuses_bytes_that_read_today_as_a_licensed_copy` (the review's probe
> inverted: the entry is withdrawn, and approve answers `409`).
> `test_startup_holds_an_entry_filed_on_a_line_that_is_no_longer_e2` now expects "Licensed
> to: You" and the subscriber's line withdrawn rather than held. *Round seven reads stale and
> superseded entries too, for a licensed copy alone (Q-O6, below).*

> **Corrected after review (round 6), P-O7.** The file route served any entry's bytes, a
> withdrawn paid copy included, to any reviewer. The download was audited and nothing
> was filed, but the purchaser's copy a wall took out of the library stayed one click
> away. A withdrawn entry now has `has_file` false, and the route answers `410` with the
> code `gone` and "Withdrawn as a paid report; the library does not serve it." The build
> reads the ruling in one place, which serves less: an entry retired after it was
> withdrawn is read as withdrawn. No SPA change was needed, because the SPA offers the
> held copy only on a held row with `has_file` true; were the route to answer `410`, the
> SPA says "The held copy could not be opened: Withdrawn as a paid report; the library
> does not serve it." Pinned by `test_the_file_route_never_serves_a_withdrawn_paid_copy`
> (the review's probe inverted). `test_the_file_route_still_serves_every_other_kept_entry`
> is the control, for held, active, stale and superseded entries; a rejected entry is
> still `404`. *Round seven found two paid copies still served, and answers `410` for
> any bytes a wall records (Q-O6, below).*

> **Corrected after review (round 7), Q-O6.** Two paid copies were still served (O7-7,
> LOW). An entry withdrawn and then retired before `retired_from` was kept was read as
> an ordinary retirement, and the file route served its purchaser's copy `200`. And a
> purchaser's copy since superseded, or gone stale, was never read by the sweep and
> named by no wall, so it was served too. The file route now answers `410` for any entry
> whose bytes a wall records, a copy wall's SHA-256 or bytes any wall refused, whatever
> the record's window and whatever the entry's status, and `has_file` is false for it;
> and the sweep reads every stale and superseded entry's bytes for a licensed copy,
> withdraws one and walls its bytes, as it does an active one (above). The build reads
> the ruling in one place beyond its words, which serves less: the review's legacy entry
> has no wall record, so a retired entry with no `retired_from` whose note records
> "withdrawn on <date>" is read as withdrawn too. Every caller of `has_file` now passes
> the set of walled bytes, the list, retire and approve routes among them, so none can
> forget it. A cosmetic edge is left, which no ruling covers and which would need a model
> change: a rejected entry whose bytes a wall records has `has_file` false, so its
> `bytes_deleted` reads true even while its bytes are still on disk; they are served to
> no one either way. Pinned by
> `test_the_file_route_never_serves_bytes_a_wall_records_whatever_the_entrys_status`
> (retired, stale, superseded, held and active entries, each with a copy wall and with
> refused bytes), `test_the_file_route_never_serves_a_copy_retired_after_withdrawal_before_retired_from`
> and `test_the_sweep_withdraws_and_walls_a_stale_or_superseded_purchasers_copy` (each
> beside a free stale or superseded entry still served). `test_the_file_route_still_serves_every_other_kept_entry`
> is the control, unchanged. *Round eleven's `410` for a held entry of such bytes says
> "Refused as a paid report; the library does not serve it.", and every entry says
> whether a wall refused its bytes (`bytes_refused`; ADR-0041, Z3). Round twelve says
> "Refused" of every entry of such bytes but a withdrawn one, held, active, stale,
> superseded or retired, and the library tab says beside each such row but a withdrawn
> one that the library will not file it or open it (ADR-0041, M3).*

## Consequences

**An industry section can now quote a market figure as evidence.** ADR-0026's remedy
for a useful external datapoint was to "obtain it as a document". For industry
reports the product now does that, with a receipt. The other side of that is the
concern in Decision 9: what a reviewer sees on a figure's chip no longer tells an
audited figure from a figure in a report the search ranked. Telling them apart takes
the document's type and the publisher its label names, and the receipt behind it.

**The first case of an industry pays, and the rest are filed from the library.** A
second case of the same industry and country is filed every active report with no
request to anyone, and its lookup sends nothing unless the library holds fewer than
the minimum or the analyst refreshes. A thinly covered industry searches again on
each new case until three active reports are held.

**A lookup with no operator contact still files from the library.** Filing from the
library asks nothing of the outside world, so `CAM_RETRIEVAL_CONTACT` is needed only
for the search. A lookup that could not search, and leaves the case holding no
report, ends `blocked`.

**One publisher's barrier costs one publisher, and one paywall costs one report.**
The next candidate is tried, and the barrier is kept for its cool-down. A paywall
keeps nobody off the site. It refuses the reports it covers for one terms re-read
window, and the publisher's other reports are judged on their own. A company's shop
page carrying "Add to cart" refuses the industry report it fronts, and the company's
own entity lookup reaches its annual report exactly as before.

**Shop wording on a host's root walls what the root sells.** When the search links a
file directly, the host's root is still read for its terms. Its selling wording walls
a report the root's own title or heading names, and the root's one report file when
it links only one. A publisher whose home page sells one study and links several free
reports keeps them. One whose home page links a single report and carries selling
wording loses that report, even when it is the free one (*What this does not do*). A
selling page that is not the root and links several reports holds each of them for a
reviewer. A page that names no year, a range or a horizon, a date, or a programme's
name walls every edition of the report it names, which fails closed.

**A reviewer clears a queue, and some free reports linked directly wait in it.** Every
query says `filetype:pdf`, so the search usually links the file itself. Such a report
is filed only when its landing check finds a clean page of the publisher's that links
that exact file, at the file's own host and path, or one of the two directory pages its
address sits under does, or the file states its own release under a named open
licence. Ordinary page furniture does not stop a page vouching, so the common free
shapes file. On the reviews' survey of thirty-three genuine free-report shapes, each a
fictional publisher's page with ordinary furniture, round eight files twenty-seven, holds
five and refuses one, where round four filed sixteen of the same, round five twenty-six,
and rounds six and seven twenty-eight. The five held are a report no page and no listing
links, one whose page prints another title and is no parent of the file, two whose page
links the file at another host of the domain, a CDN or an asset host, than the one it
was downloaded from, and a mining association's page that prints a market's price
without its unit ("The iron ore price averaged USD 105 in 2025"), which round eight's S1
holds as ruled. The one refused is a site
whose navigation says members only. Each held report is one approval in the library's
held queue, and none of them reaches a case until it is approved. A reviewer can open
the held copy, and the case that held it is filed it on its next industry lookup. That
is the cost of filing on evidence rather than on "no sale found", and the integrator
chose it: a free report held costs a reviewer one approval, and a sold report filed is
the breach.

**The boundary still fails closed, and that refuses some free reports.** A free report
reached through a page that sells something else, a free copy whose free line names
no subject, the one free report a selling root links, a free edition whose landing
search finds the next edition's selling page, a free report whose own page carries a
promotion for a paid one, and a copy prepared "for the exclusive use of" a named user
whatever else it says are all refused. Each costs the analyst one upload by hand.
The SPA says, beside every such refusal, that unclear means no and that a report its
publisher releases freely can be fetched by hand.

**A report is its bytes across the whole library.** A reviewer's rejection holds for
every industry, bytes withdrawn for one industry are refused by all, and bytes held for
a doubt in one are held in all, the other industries' own active entries included.
Bytes held for want of evidence in one industry do not stop another industry filing
them on its own evidence (Decision 6). What to file is still each industry's own
decision, so a report another industry holds active is fetched and decided here on its
own bytes.

**A restart reads the library again.** The startup sweep withdraws any active or held
entry whose own bytes read today as a licensed copy, walls those bytes, holds a
licence conflict, and holds an entry with no evidence of a free release on its receipt,
or with only a file line that is no longer E2 (Decision 10). A rule tightened in a later
build therefore reaches the library's old entries at the next start, by their bytes, and
so does a loose one: that is why a reading new in rounds eight to twelve that matches on
loose wording only holds (the Decision's opening). Read as a licensed copy, round eight's
narrowed members and its "is for the exclusive use of" withdrew reviewer-approved free
reports at the next start and walled their bytes; as a conflict they hold an unapproved
entry and leave an approved one active, as a bulleted fact or a "Licensee: … | Users"
row does since round ten. The sweep's own withdrawals and holds are logged, and not
audited (*What this does not do*). A
rule that rests on a publisher's page cannot be re-read without a request, so an entry
filed on E1 stands until a lookup meets the page again.

**A report linked directly costs a search of its own, and every query.** Every
query says `filetype:pdf`, so a direct link is the normal case. A lookup that finds
a report that way runs all its queries rather than stopping at the first that found
enough, and makes up to three more searches, the landing check, for each such
report, one per distinct title phrase, plus up to five page reads on the publisher per
search. The whole flow's own test went from one search to four in round two, and to
five in round three. The searches are paid vendor calls, and the landing checks are
bounded by `CAM_RETRIEVAL_INDUSTRY_MAX_CANDIDATES`, counted per report.

**A vendor that stops answering sends directly linked reports to the queue.** A
landing check that cannot be made fails closed. When the vendor refuses or fails
part-way through a lookup, a report the lookup already reached only by its file link
is held (`unchecked_paywall`) and filed nowhere, and its download's receipt says why.
Reports reached through their own clean pages, and the library's entries, are filed as
before.

**A paid report is filed past its sale only where the sale is hidden from the reader
and a clean page vouches for the file.** A report linked directly, whose selling page
neither a query of the lookup nor its landing check returns, is held unless a page of
the publisher's that sells nothing, or a directory page its address sits under, links
its exact file, or the file states its own release under a named open licence. What
remains is a sale that only a script or an image shows, or that is worded in a way no
form covers, on a page that links the file: the reader sees no sale there, so the page
is E1. The first later lookup that meets a selling page in words withdraws the report
from the library (Decision 6), and the cases already filed it keep their copies.

**A withdrawal reaches past the lookup's own industry.** The entry's industry is not
the wall's business: a report found behind a paywall is not a free release for any
industry it was filed under, and every entry of the same bytes is withdrawn with it.

**Reports on government, regulator and exchange hosts are never fetched.** The
own-site check refuses those hosts for every route, because no company publishes
there. That also refuses a statistics office's or a central bank's industry review,
which a bank may trust more than anything the search returns. This fails closed, and
the analyst uploads such a report by hand.

**A publisher's "no" is asked again.** A publisher whose terms forbid robots is not
remembered past the lookup: no review item holds the reading, and the receipt that
carries the §8 window is written only for a permitting one. The next lookup whose
search returns it sends robots.txt, the page and its terms page again. This is
narrower than ADR-0039's *a "no" that still stands is not asked for again*, and is
listed below.

**Status is about the case, not the search.** `complete` means the case holds at
least the number of reports wanted (`max_reports`, else the minimum), from the
library, from the search, or already on it. `partial` means it holds some. `blocked`
means the gate stopped the lookup, or it could ask nobody (no contact, the vendor
refused or is cooling down, search switched off) and the case holds none. `none_found`
covers everything else. `failed` is an internal error or a restart. Asking for more
reports than the minimum starts no search while the library holds the minimum, and
`max_reports` caps the filing from the library too.

**Mutation-tested.** The build broke thirteen properties one at a time, and a test
caught each, with the files restored byte for byte. They were: the re-upload refusal,
the terms check, the paywall, HTTP 402, the topic check, staleness, supersession, the
same bytes filed once, the country gate, the licence notes on the document, barrier
memory within a lookup, library-before-search, and following only one link from a
landing page. The new tests were seen failing first: 48 of the 60 pure tests before
their code, and 42 of 43 flow tests against a stub engine.

**Reviewed adversarially thirteen times, and every finding ruled on.** Each review
attacked the build against the rulings. Each finding was reproduced by a probe that
asserted the defect. The integrator ruled on it, and a fix was pinned by a regression
test that was run against the unfixed code and seen to fail, except where a note says
there was no defect to see; after the thirteenth review no finding was fixed: the one
patch tried, S1, was refuted by its verifier and withdrawn, and every finding was accepted
as a residual for this release (*What this does not do*). The notes marked *Corrected
after review* are the first review's findings, and those marked *(round 2)* to *(round
12)* the second's to the twelfth's; the note marked *Tried after review (round 13) and
withdrawn* records S1. Run from copies, with bytecode writing off, after the fourth round's
fixes:

- **The first review's probes.** 43 of its 56 backend probes fail, the paid report
  linked directly now among them, and its SPA probe fails on its own first
  assertion. Thirteen still pass: nine are its controls, which must keep holding;
  one only captures the receipt the SPA probe renders; three no longer prove a
  defect (two facts given one source label by hand, where the fix is upstream in the
  label; a blank `country` still read as "not given", which is correct now that the
  SPA sends `"global"`; a probe of industry-specific prompts, which do not exist).
- **The second review's probes.** Its eight rewritten probes of round-one findings
  fail. Of its fourteen probes that round one's fixes hold, thirteen pass.
  `ok_f9_reissue_supersedes` fails, because no page links its reissue, so the reissue
  has neither E1 nor E2 and is held, as the ruling allows a control to be. Of its 45
  new probes, 23 fail, the three topic probes that put a report's whole body on its
  third line among them (K-M4). The 22 that pass are its nineteen controls, the
  direct-link probe's landing-first control, the root-shop withdrawal probe, and
  "Complimentary copy, not for resale" read as a licensed copy, which F6 rules it is.
  The withdrawal probe now passes in full, because the unrelated report it ends on is
  held rather than filed; the K-M1 withdrawal itself is unchanged. The two-domain
  publisher (a LOW residual) and the Ministry line now fail, because both are held. The
  root shop's refusal probe still fails: its report is not the root's one file. Its
  receipt probe (`fe/run_walled.mjs`) fails on its own first assertion.
- **The third review's probes.** Of its 44, 35 fail: 32 of its 33 probes of new
  findings, and its three rewritten topic probes, which already failed. The nine
  that pass are its eight controls and "Turkey" the bird, the one finding probe a
  LOW residual the ruling keeps. Its SPA
  probes (`fe/run.mjs`, `fe/run_walled.mjs`, `fe1/run.mjs`) fail on their own
  assertions. Its SPA control, `fe/unchecked.probe.test.tsx`, fails against its
  round-two fixture and holds against that fixture shaped by hand to S1 (Decision 5).
- **The fourth review's probes.** Of its 54, 46 fail: every probe of a finding but
  one, each ending refused or held. The eight that pass are its seven controls and the
  promotion on a free report's own page, which still refuses that report, a residual
  the ruling keeps (*What this does not do*). One probe of a finding ends filed, as it
  should: a free report titled in capitals, reached through its clean landing page,
  which the defect had refused as off topic. It wrote no SPA probe of its own. It re-ran
  the first three reviews' SPA probes against receipts the service wrote
  (`fe/r1`, `fe/r2`, `fe/r3`, `fe/r3fe1`), and those still fail on their own
  assertions. Its copy of the unchecked control, against a receipt the service wrote
  (`fe/r3/run_unchecked.mjs`), holds.

After the fifth round's fixes, the sixth review ran every earlier probe again, the same
way. Every fifth-review defect probe ended held or refused. The first four reviews'
probes changed no outcome: three fourth-review failure messages now quote a
subscriber's line rather than the marker, the copy still refused, and the two-domain
publisher's end state moved from `no_free_release` to `selling_page_names_it`, still
held. Every earlier review's SPA probe still failed on its own assertion, and every
control held; the two copies of `ok_f9_reissue_supersedes` fail, as accepted in round
four.

After the sixth round's fixes, run against the tree before them, the 551 industry probe
cases of all six reviews moved 43 outcomes and no failure message:
- forty are the sixth review's own. Every defect probe of its fail-closed file and of
  its sweep-and-file-route file fails on its own assertion, and so do 22 of its 24
  fail-open probes; the two that still pass are its bytes held elsewhere for want of
  evidence, which the ruling lets file. Three of its survey shapes now file. And its
  control that bytes held for another industry are held for a new one moved, as P-O4
  requires: those bytes were held there for want of evidence, so this industry's own
  E1 files them;
- one is the fifth review's CDN survey shape, now held (P-O3);
- two are the second review's Ministry probe, in its two copies, which passes again
  because the Ministry line is refused (P-O5).

Every other control holds: all 38 `ctl_*` cases, the third to fifth reviews' 15, 7 and
3, three of the sixth review's four, and 26 of the 28 `ok_*` cases, the same two
`ok_f9_reissue_supersedes` copies failing on both trees.

The entity path's probes from ADR-0039's rounds three to six give the same pass and
fail set, with the same failure messages, as before any round of fixes.

The seventh review ran every earlier probe again, the same way, against the sixth
round's fixes. Every sixth-review defect probe ended held or refused, apart from the
two its ruling let file, the entity path was unchanged, every control held or moved as
ruled, and the survey of 33 free-report shapes went from 26 filed, 3 held and 4 refused
to 28, 4 and 1. Its findings are the round-seven notes: one MEDIUM fail-open, two
MEDIUM fail-closed, and seven LOW.

After the seventh round's fixes, run against the tree before them, the 605 industry
probe cases of all seven reviews moved 43 outcomes, every one of them a seventh-review
probe, and one failure message:
- of the seventh review's 54 cases, its fail-open file went from 28 passing to 7 (the
  two Apache cases the ruling keeps open, the hero-heading case it rules as filed, and
  its four controls), its fail-closed file from 19 to 2 (its control, and the donation
  box on a root, now held, Q-O1 above), and its sweep-and-file-route file from 6 to 3
  (its three controls). Every other defect probe fails on its own assertion, in the end
  state its ruling names;
- the one message is a fifth-review probe that fails on both trees: its quote is now
  "PDF - USD 4,950" where it was "PDF - USD 4,950.", because an amount no longer takes
  its sentence's full stop;
- one end state moved outside round seven: the sixth review's "Licensee: … CC BY 4.0."
  probe is held `licence_conflict` rather than refused (Q-C2), and still fails its own
  assertion.

The survey's 33 shapes did not move: 28 file, 4 are held and 1 is refused, the CDN
shape held as ruled. Of the seventh review's 20 free shapes, round six filed 2, held 2,
refused 15 and skipped 1; they now file 9 and hold 11, and none is refused. Every
control holds: all 38 `ctl_*` cases, the third to fifth reviews' 15, 7 and 3, the
sixth review's but the one P-O4 moved, the seventh review's 4, 1 and 3, and 26 of the
28 `ok_*` cases, the same two `ok_f9_reissue_supersedes` copies failing on both trees.
The entity path's probes moved no outcome and no message. Of the 206 new test cases,
140 fail on the tree before the fixes and the other 66 are controls that pass on both;
the one re-expected round-six case fails there too. ADR-0041's retrieval hook, applied
after these fixes, moved none of the 605 cases, none of their end states and nothing on
the entity path, and its 40 new cases all fail on the tree before it.

The readings round six declared beyond its rulings were ruled on in round seven: those
numbered 1, 2, 3, 5, 7, 8, 9 and 11 were accepted (the first superseded by Q-O1's unit
list), the fourth was superseded by Q-O1's sale rule, the sixth was reverted by Q-C2
and the tenth replaced by Q-O5. The seventh round's own readings are stated in each of
its notes.

The eighth review ran every earlier probe again, the same way, against the seventh
round's fixes and ADR-0041's hook. Every seventh-review defect probe ended in its ruled
state: of its 54 cases, 21 of the fail-open file's 28, 18 of the fail-closed file's 20
and 3 of the sweep-and-file-route file's 6 failed on their own assertions, and the rest
were its controls and the cases its rulings kept (the Apache residual, the hero
heading, and the donation box, held as ruled). The earlier reviews' probes moved no
outcome, as the seventh round's own run had found. Every control held, the entity
path was unchanged, the survey's 33 shapes stood at 28 filed, 4 held and 1 refused, and
the seventh review's 20 free shapes at 9 filed and 11 held. Its findings are the
round-eight notes: one MEDIUM fail-open, one MEDIUM fail-closed and twelve LOW, and two
informational findings on the hook, one of which the integrator ruled LOW (ADR-0041's
H2), beside the validity review's own findings on the hook (ADR-0041).

After the eighth round's fixes, run against the tree before them, the 668 industry probe
cases of all eight reviews and the validity review moved 53 outcomes and 8 failure
messages:
- of the eighth review's 51 cases, its fail-open file went from 34 passing to 3, its
  three controls, and its fail-closed file from 14 to 2, the "per seat" residual and one
  of its two controls (the other moved, below); every defect probe fails on its own
  assertion, in the end state its ruling names. Its hook file went from 3 passing to 2:
  the rejected-bytes probe fails, and its control and its lapsed-wall probe, which no
  ruling names, still pass. Of the validity review's 12, 7 fail now: its six defect
  probes, and one control that moved as ruled (below);
- two outcomes moved outside round eight's own probes, each by a ruling: the sixth
  review's mining association's page, which prints "The iron ore price averaged USD 105
  in 2025", is held (S1), and the seventh review's hero-heading case is held (S10);
- the 8 messages are on probes that fail on both trees: round six's four market-price
  probes and their withdrawal probe now end held where they ended filed (S1), and three
  of round seven's prose-stamp probes end held `licence_conflict` where they ended filed
  (S8).

Two controls moved, each as its ruling requires. The eighth review's same Ma'aden
sentence on one line, which round seven filed, is held `licence_conflict`, because it is
S8's loose "for the exclusive use of" a capitalised name. And the validity review's
"within the wall's window" control now ends withdrawn rather than stale, because H1 has
a wall withdraw a stale entry; nothing is filed either way. Every other control holds:
all 38 `ctl_*` cases, the third to seventh reviews' as before, the eighth review's three
and its hook control, five of the validity review's six, and 26 of the 28 `ok_*` cases.
The entity path's probes moved no outcome and no message. The survey's 33 shapes now
file 27, hold 5 and refuse 1, the mining association's page held (S1). Of the seventh
review's 20 free shapes, 6 file and 14 are held: three prose-stamp shapes moved to held
`licence_conflict` (S8). Of the eighth review's 14 free shapes, round seven filed 2, held
3 and refused 9; they now file 5, hold 8 and refuse 1, the "per seat" figure refused as
ruled. Every move is toward held, or one a ruling names: the three ton shapes and
"members of the public only" now file. Of the reading fixes' 241 new test cases, 186
fail on the tree before them and the other 55 are controls that pass on both, and the
10 re-fixtured cases each fail there on the expectation its ruling changed. Of the hook
fixes' 24 new cases, 20 fail on the tree before them and 4 are controls, and the 4
re-fixtured cases fail there too; both new SPA tests were seen failing first.

The readings round seven declared beyond its rulings were ruled on in round eight: the
first (zero before the sale forms) was replaced by S2, the second ("per licence") was
accepted, and the third (the long "Licensee:" line) was replaced by S8's loose forms.
The hook's two readings, D1 and D2, were accepted (ADR-0041). The eighth round's own
readings are stated in each of its notes.

The ninth review ran every earlier probe again, the same way, against the eighth
round's fixes and ADR-0041's hook as round eight left them, with the second validity
review beside it. Every eighth-review defect probe ended in its ruled state: its
fail-open file went from 34 passing to 3, its three controls; its fail-closed file from
14 to 2, the "per seat" residual and one control; its hook file from 3 to 2. The earlier
reviews' probes moved no outcome, the entity path was unchanged, and every control held
or moved as round eight ruled. The survey's 33 shapes stood at 27 filed, 5 held and 1
refused. Its findings are the round-nine notes: two MEDIUM fail-closed (T1 and T2), one
MEDIUM fail-closed by its count (T10), one fail-open rated LOW under the ruled N-M3
residual and MEDIUM on its merits (T4), and ten LOW, seven of them ruled (T3, T5 to T9
and T11) and three kept as residuals unruled (R9-O5, R9-C5 and R9-C7, *What this does
not do*). Its 32 new
free-report lookups, which round seven filed every one of, filed 2, held 13 and
refused 17, and its three startup-sweep shapes withdrew three reviewer-approved
reports and walled their bytes. The second validity review's findings are ADR-0041's
U1 to U7.

After the ninth round's fixes, run against the tree before them, the 749 industry probe
cases of all nine reviews and both validity reviews moved 60 outcomes and 1 failure
message:
- of the ninth review's 66 cases, its fail-open file went from 31 passing to 6 (its
  three controls, the JD and LE prices the ruling does not add, and the all-digits
  version value, R9-O5), and its fail-closed file from 35 to 5 (its two controls and the
  three newsletter forms, R9-C5). Every other defect probe fails on its own assertion,
  in the end state its ruling names;
- of the second validity review's 15, 4 fail now: three of its four defect probes (V2-1,
  V2-2 and V2-3) and one replay of the first review's probes, `test_fix_v4`, which looks
  for the event under its old name and finds none; replayed under the new name its end
  state holds, and it fails only on the `superseded` count U2 adds. V2-5 still passes,
  and cannot fail as written: a malformed rule row is now an outage, but under the
  2-year setting an outage still files the 2024 report it looks for, H3's accepted
  residual (ADR-0041). Its probe of the shape ADR-0041 accepts, a doubt moving an entry
  the setting staled to held, still passes, as ruled;
- one outcome moved outside round nine's own probes: the survey's development bank's
  page, which links "Order a print copy", is held (T4);
- the one message is the first validity review's V-4, which fails on both trees and now
  quotes the event's new name;
- end states moved for round eight's six members' probes, which still fail on their own
  assertions: the four narrowed members' copies end held `licence_conflict` rather than
  refused, and the two members-and-the-public pages held `doubt_on_page` (T1).

Every control holds: all 38 `ctl_*` cases, the third to eighth reviews' as before, the
ninth review's 3 and 2, the second validity review's two, and 26 of the 28 `ok_*`
cases. The ones that fail are the ones ruled before: the sixth review's P-O4 control,
the two `ok_f9_reissue_supersedes` copies, the eighth review's one-line Ma'aden
sentence (S8) and the validity review's "within the wall's window" (H1). The entity
path's probes moved no outcome and no message. The survey's 33 shapes now file 26, hold
6 and refuse 1, the development bank's page held. The seventh and eighth reviews' free
shapes did not move (6 filed and 14 held; 5, 8 and 1). Of the ninth review's 32 free
lookups, 23 now file and 9 are held, and none is refused: eleven moved from refused to
filed and ten from held to filed, each a move T1, T9 or T10 names, and six from refused
to held `licence_conflict` (T2 and T3); the three newsletter forms stay held. Its three
sweep shapes leave the approved entries active and their bytes unwalled. Of the 325
cases of the reading fixes' 34 new test functions, 276 fail on the tree before them and
49 are controls that pass on both, the 18 re-fixtured cases each fail there on the
expectation its ruling changed, and two lines added to one test afterwards were seen
failing there too. Of the hook fixes' 23 new cases, 21 fail on the tree before them and
2 are controls that pass on both, and the 2 re-fixtured cases fail there too; the five
new SPA tests were seen failing first.

The readings round eight declared beyond its rulings were ruled on in round nine where
a ruling names them: reading the three-letter currency forms in any case was reversed
by T9, a relative clause narrowing with any verb was replaced by T1, and the dotless
host of "<host> - /…" is kept as a residual (R9-C7). In the hook, the event's
case-family prefix was replaced by U4's rename, and approval unchanged where no rule is
published by U3 (ADR-0041). The ninth round's own readings are stated in each of its
notes.

The tenth review ran every earlier probe again, the same way, against the ninth round's
fixes and ADR-0041's hook as round nine left them, on the seventh, the eighth and the
ninth round's trees, with the third validity review beside it. Every ninth-review defect
probe ended in its ruled state: its fail-open file went from 31 passing to 6 (its three
controls, JD, LE and R9-O5) and its fail-closed file from 35 to 5 (its two controls and
the three newsletter forms, R9-C5). Of the second validity review's 15, V2-1 and V2-3
fail on their own assertions; V2-2 and the `test_fix_v4` replay look for the event's old
name, and rewritten under the new one V2-2 fails on its own assertion and the replay's
end state holds; and V2-5 cannot fail as written, so it was rewritten three ways, each of
which fails now and passes on round eight's tree. The earlier reviews' probes moved no
outcome but the development bank's survey shape, which T4 held; every control held or
moved as ruled, and the entity path was unchanged. The survey stood at 26 filed, 6 held
and 1 refused, and the ninth review's 32 free lookups at 23 filed and 9 held. Its
findings are the round-ten notes: one fail-open it rated LOW and the integrator MEDIUM
(W1's R10-O1), two MEDIUM fail-closed (R10-C1 under W1, and R10-C2 under W2), four LOW
fail-opens (R10-O2 to R10-O5, under W3 to W5), two LOW fail-closed (R10-C3 and R10-C4,
under W5 and W6), the observation on T2's subject list (W4), the shapes round nine left
refused (W7), and one informational finding, the market's units read before a price
label (*What this does not do*). Its 28 fail-open probes passed 26 on round seven's
tree, 10 on round eight's and all 28 on round nine's; its 15 fail-closed probes, the
15 free-report lookups of the survey's round-ten shapes, filed 1, held 6 and refused 8.
It tested a narrow patch for R10-O1 and R10-C1 on a scratch copy, which moved exactly
its 13 target cases and none of the four survey tables, and the round started from it.
The third validity review's findings are ADR-0041's X1 to X5.

After the tenth round's fixes, run against the tree before them, the 1175 industry probe
cases of all ten reviews and the three validity reviews, their rewrites included, moved
42 outcomes and 3 failure messages:
- of the tenth review's 43 cases, its fail-open file went from 28 passing to 4, its
  controls, and its fail-closed file from 15 to 3: its two controls and "Prepared for:
  Ministry of Economy", which W6 keeps held. Every other defect probe fails on its own
  assertion, in the end state its ruling names;
- of the third validity review's 362, 5 moved: its four defect probes fail on their own
  assertions, and one control, the stale twin of bytes refused under an earlier wall,
  now ends withdrawn rather than stale, as X1 has it; it is still never revived and
  nothing is filed (ADR-0041). Its five replays and its 350-shape sweep matrix hold;
- one outcome moved outside round ten's own probes: the survey's development bank's
  page, whose "Order a print copy" round nine held, files again (W5);
- the 3 messages are round one's "Purchase report: USD 4,950" probe in its three
  copies, which fails on both trees and now quotes the amount's sale rather than the
  bare "Purchase report" (W2).

Every control holds but one, which moved as X1 rules: all 38 `ctl_*` cases, the third to
ninth reviews' as before, the tenth review's 5 and 2, the second validity review's two,
352 of the third validity review's 353, and 26 of the 28 `ok_*` cases. The ones that
fail are the ones ruled before: the sixth review's P-O4 control, the two
`ok_f9_reissue_supersedes` copies, the eighth review's one-line Ma'aden sentence (S8),
the validity review's "within the wall's window" (H1), and `test_fix_v4` in its two
copies, under the event's old name and on the `superseded` list U2 added. The entity
path's probes moved no outcome and no message. The survey's
33 shapes now file 27, hold 5 and refuse 1, the development bank's page filed. The
seventh, eighth and ninth reviews' free shapes did not move (6 filed and 14 held; 5, 8
and 1; 23 and 9), and the ninth review's sweep shapes leave the approved entries active
and unwalled. Of the tenth review's 15 free lookups, 11 now file and 4 are held, and
none is refused: under W1 two moved from refused to held `doubt_on_page`, and two and the
refresh from refused to filed; under W2 three moved from refused to filed; and under W6
four from held to filed. Of the reading fixes' 32 new test functions, every one of the
167 cases that fail on the tree before them is in 28 of them, each on its own assertion,
and the other 25 cases of those 28 are controls or forms that tree already read the
same way; the remaining four functions are controls that pass on both. The re-fixtured
tests keep only cases whose outcome did not change. Of the hook fixes' 34 new cases, 21
in the hook's test file and 13 in the document service's, 28 fail on the tree before
them and 6 are controls that pass on both; the one re-fixtured case moved to the new
outage test; and the new SPA test and the re-worded one were seen failing first.

The readings round nine declared beyond its rulings were ruled on in round ten where a
ruling names them: holding "under a Creative Commons licence" was reversed by W6, the
three-word reach of a negation by W3, reading "pages" as no document by W4, holding
"licensed by" a name and a copy "downloaded by" whatever followed by W6, and "Order a
print copy" as a doubt by W5. The hook's V2-5 probe stays open, as round nine left it,
for a ruling (ADR-0041). The tenth round's own readings are stated in each of its notes.

The eleventh review ran every earlier probe again, the same way, against the tenth
round's fixes and ADR-0041's hook as round ten left them, on the seventh, eighth and
ninth rounds' trees and the tenth's, with the fourth validity review beside it. Every
tenth-review defect probe ended in its ruled state: its fail-open file went from 28
passing to 4, its controls, and its fail-closed file from 15 to 3, its two controls and
"Prepared for: Ministry of Economy", which W6 keeps held. Of the third validity review's
362, its four defect probes fail on their own assertions, its five replays and its
350-shape sweep matrix hold, and its stale-twin control fails on its middle assertion
because X1 withdraws the stale entry; the review rewrote it so that it passes when the
entry is never revived and nothing is filed, on round nine's tree and on round ten's, and
the integrator accepted the rewrite in its place. The earlier reviews' probes moved no
outcome but those round ten's rulings named, every control held or moved as ruled, and
the entity path was unchanged. The survey stood at 27 filed, 5 held and 1 refused, and
the seventh to tenth reviews' free shapes at 6 and 14; 5, 8 and 1; 23 and 9; and 11 and 4.
Its findings are the round-eleven notes: one MEDIUM fail-open (R11-O1, under Y1), one
MEDIUM fail-closed (R11-C1, under Y2), one fail-closed it rated LOW and the integrator
MEDIUM (R11-C4, under Y8), five LOW fail-opens of round ten's readings (R11-O2 to R11-O6,
under Y3 to Y7), the insurer's "Premium Report" every tree refused (Y9), a LOW hold
(R11-C2, under Y10), the space-thousands prices round ten held (Y1), and residuals the
integrator accepted unruled (*What this does not do*). Its 24 fail-open probes passed 11
on round eight's tree, 12 on round nine's and all 24 on round ten's; its 13 fail-closed
lookups, the survey's round-eleven shapes, filed 2, held 3 and refused 8 on round ten's
tree, where round nine filed 9; and its 36 startup-sweep cases found round ten's sweep
withdrawing and walling one approved free report, which rounds seven and nine left
active. The fourth validity review's findings are ADR-0041's Z1 to Z3.

After the eleventh round's fixes, run against the tree before them, the 1,635 industry
probe cases of all eleven reviews and the four validity reviews, their rewrites included,
moved 37 outcomes and 2 failure messages:
- of the eleventh review's 73 cases, its fail-open file went from 24 passing to 4, its
  controls; its fail-closed file from 13 to 4, its two controls and two shapes the rulings
  accept (the inline links Y10 keeps held, and "The Euro 2024 edition drew record crowds",
  still held, R11-C3); and its sweep file from 6 to 5, the files line now failing on its
  own assertion with the approved entry active and unwalled. Every other defect probe fails
  on its own assertion, in the end state its ruling names;
- of the fourth validity review's 20, 7 now fail on their own assertions (Z1's five and
  Z2's two). Its three probes of a body that is not a list in the library list still pass,
  and cannot fail as written: they assert the 2024 entry stays active, which the ruled
  outage path, marking nothing, leaves it too. A rewrite that tells the two apart passes on
  the tree before the fixes and fails now (ADR-0041);
- one end state moved outside round eleven's own probes, as Y2 names: the tenth review's
  "Price: riyals 18500" ends held `doubt_on_page` where it was refused, and still fails its
  own assertion;
- the 2 messages are the third validity review's approve probe, in its own file and in
  the eleventh review's rewrite of that file, each failing on both trees on the `409`,
  which now names the wall that refused the bytes and the day it was met (ADR-0041's Z3). One truncated identifier in a failing message
  differs between any two runs, and is not counted.

Every control holds: all 38 `ctl_*` cases, the third to tenth reviews' as before, the
eleventh review's 4 and 2, the fourth validity review's 8, the 14 `test_end_*` replays and
352 of the third validity review's 353, and 26 of the 28 `ok_*` cases. The ones that fail
are the ones ruled before: the sixth review's P-O4 control, the two
`ok_f9_reissue_supersedes` copies, the eighth review's one-line Ma'aden sentence (S8), the
validity review's "within the wall's window" (H1), the stale twin in its two copies (its
accepted rewrite passes), and `test_fix_v4` in its two copies. The entity path's probes
moved no outcome and no message. The survey's 33 shapes still file 27, hold 5 and refuse 1,
and the seventh to tenth reviews' free shapes did not move. Of the eleventh review's 13
free lookups, 6 now file and 7 are held, and none is refused: under Y2 "demand for Euro 6"
and "spending for Euro 2024" moved from refused to filed and the refresh from refused and
withdrawn to filed, the approved entry active, and "The cost of Euro 7", "The price of
Euro 95" and "Edition: Euro 2024" from refused to held; under Y8 the files line, and under
Y9 the insurer's title, from refused to held; and under Y10 the bookshop from held to
filed. The four startup-sweep shapes, round nine's three and the files line, leave the
approved entries active and unwalled. Of the reading fixes' 28 new test functions, every
one of the 133 cases that fail on the tree before them is in the 22 that pin a defect,
each on its own assertion; the rest of those 22's cases, and the six control functions,
pass on both. The re-fixtured tests keep only cases whose outcome did not change, and the
15 cases moved between functions fail there under their new expectation. Of the hook
fixes' 25 new cases, 20 fail on the tree before them and 5 are controls that pass on both;
the 3 re-fixtured cases fail there too; and the new SPA test was seen failing first, its
control passing on both.

The readings round ten declared beyond its rulings were ruled on in round eleven where a
ruling names them: "Premium Report", tried among the title words and reverted, is read as
an insurer's title by Y9; a print copy exempt only in a sentence naming no digital copy
is narrowed to T4's direct object by Y10; and a Gulf code or a currency word that only a
sale word near it puts on sale stays a doubt ("KD 75 + VAT", "The Euro 2024 edition"),
which the integrator accepts unruled. Two of round ten's rulings, read literally, were
narrowed: W5's free phrase anywhere in the sentence by Y3, and W6's "account for" by Y7.
In the hook, round ten's reading that an active entry of walled bytes still counts toward
the library's reports is reversed by Z2, the stale twin's control is replaced by the
review's rewrite, and the V2-5 probe stays open (ADR-0041). The eleventh round's own
readings are stated in each of its notes.

The twelfth review ran every earlier probe again, the same way, against the eleventh
round's fixes and ADR-0041's hook as round eleven left them, on the eighth, ninth and
tenth rounds' trees and the eleventh's, with the fifth validity review beside it. Every
eleventh-review defect probe ended in its ruled state: its fail-open file went from 24
passing to 4, its controls; its fail-closed file from 13 to 4, its two controls and the
two shapes the rulings accept; and its sweep file from 6 to 5, the files line failing on
its own assertion with the approved entry active and unwalled. The fourth validity
review's seven probes of Z1 and Z2 fail on their own assertions, its three list probes
cannot fail as written, and the rewrite accepted in their place fails on the tree after Z1.
The earlier reviews' probes moved no outcome but those round eleven's rulings named, every
control held or moved as ruled, and the entity path was unchanged. The survey stood at 27
filed, 5 held and 1 refused, and the seventh to eleventh reviews' free shapes at 6 and 14;
5, 8 and 1; 23 and 9; 11 and 4; and 6 and 7. Its findings are the round-twelve notes: one
MEDIUM fail-open (R12-O1) and one the integrator rated MEDIUM (R12-O5), with one MEDIUM
fail-closed (R12-C5), all three under G1; a fail-closed it rated LOW and the integrator
MEDIUM (R12-C1, under G5); four LOW fail-opens (R12-O2, R12-O3, R12-O4 and R12-O6, under
G2, G3, G4 and G7); two LOW holds (R12-C4, under G4, and R12-C2, under G6); the insurer's
premium titles every tree refused (G8); and residuals the integrator accepted unruled
(*What this does not do*). Its 39 fail-open lookups filed 21 on round nine's tree, 25 on
round ten's and 32 on round eleven's; its 20 fail-closed lookups refused 6 on round
nine's tree, 5 on round ten's and 8 on round eleven's, and held 2, none and 10. The fifth
validity review's findings are ADR-0041's M1 to M3.

After the twelfth round's fixes, run against the tree before them, the 1,730 industry
probe cases of all twelve reviews and the five validity reviews, their rewrites included,
moved 69 outcomes and 2 failure messages:
- of the twelfth review's 63 cases, 47 moved: its fail-open file went from 38 passing
  to 6, its controls, and its fail-closed file from 22 to 7, its two controls and five
  cases the rulings accept (R12-C3's three Gulf codes in other senses, and the Table 3
  line, held on a lookup and by the startup sweep). Every other defect probe fails on its
  own assertion, in the end state its ruling names: R12-O1's five refused and its RM 95
  held, R12-O5's six held, every fail-open probe of G2 to G8 held, the title-case public
  and the CC BY, ministry and analysts lines filed, the topic words filed, R12-C5's four
  held, and both refreshes leaving the approved entry active and unwalled;
- of the fifth validity review's 29, the 22 probes of its findings now fail on their
  own assertions, and its seven controls hold (ADR-0041);
- the 2 messages are the eleventh review's "demand for Euro 6" and "spending for Euro
  2024", which fail on both trees and now end held rather than filed, the move G1
  allows. One end state moved outside round twelve's own probes without an outcome: the
  tenth review's "Price: riyals 18500" is refused again, as G1 names. One truncated
  identifier in a failing message differs between any two runs, and is not counted.

Every control holds: all 38 `ctl_*` cases, the third to eleventh reviews' as before, the
twelfth review's 6 and 2, the fifth validity review's 7, the 14 `test_end_*` replays and
352 of the third validity review's 353, and 26 of the 28 `ok_*` cases. The ones that fail
are the ones ruled before: the sixth review's P-O4 control, the two
`ok_f9_reissue_supersedes` copies, the eighth review's one-line Ma'aden sentence (S8), the
validity review's "within the wall's window" (H1), the stale twin in its two copies (its
accepted rewrite passes), and `test_fix_v4` in its two copies. The entity path's probes
moved no outcome and no message. The survey's 33 shapes still file 27, hold 5 and refuse 1,
the seventh to tenth reviews' free shapes did not move, and the eleventh review's 13 free
lookups now file 4 and hold 9, "demand for Euro 6" and "spending for Euro 2024" moved to
held. Of the twelfth review's 39 fail-open lookups, none now files, 32 are held and 7
refused; of its 20 fail-closed lookups, 12 file and 8 are held, and none is refused. The
startup-sweep shapes leave every approved entry active and unwalled. Of the reading fixes'
28 new test functions, every one of the 159 cases that fail on the tree before them is in
them or in a re-fixtured case, each on its own assertion, and the rest pass on both trees;
the re-fixtured tests keep only cases whose outcome did not change, and the cases moved
between functions fail there under their new expectation. Of the hook fixes' 56 new
cases, 45 fail on the tree before them and 11 are controls that pass on both; the
re-fixtured assertion of the plan's note fails there too, and the resolver test that lost
its unreadable row passes on both; and the new SPA test was seen failing first, its two
controls passing on both.

The readings round eleven declared beyond its rulings were ruled on in round twelve where
a ruling names them: "Get the facts on spending for Euro 2024 in our report", which Y2 kept
refused, is a doubt under G1; C5's case-blind "members and the Public Investment Fund" is
read by G5's body test; and "Motor Insurance Premium Study", which Y9 left to round one's
wall, is a doubt under G8. A company's purchase in prose stays nothing, as D1 read it, an
accepted residual. In the hook, Z2's reading that approval's and revival's supersession
still take an active edition of refused bytes as the later one is reversed by M1, its
"Withdrawn" for an active, stale or superseded entry of such bytes by M3, and its skipped
row that is not an object by M2 (ADR-0041). The twelfth round's own readings are stated in
each of its notes.

The thirteenth review ran every earlier probe again, the same way, against the twelfth
round's fixes and ADR-0041's hook as round twelve left them, on the ninth, tenth and
eleventh rounds' trees and the twelfth's (the seventh and eighth for the survey alone),
with the sixth validity review and a review of the price reader beside it. Every
twelfth-review defect probe ended in its ruled state: its fail-open file went from 38
passing on round eleven's tree to 6, its controls, and its fail-closed file from 22 to 7,
its two controls and the five cases the rulings accept. The fifth validity review's 22
probes of its findings fail on their own assertions, and its seven controls hold. The
earlier reviews' probes moved no outcome but those round twelve's rulings named, every
control held as ruled, and the entity path was unchanged. The survey stood at 27 filed,
5 held and 1 refused; the seventh to eleventh reviews' free shapes at 6 and 14; 5, 8 and
1; 23 and 9; 11 and 4; and 4 and 9; the twelfth review's 39 sold lookups at 32 held and 7
refused, none filed; and its 20 free ones at 12 filed and 8 held, none refused. Its
findings are residuals the integrator accepted (*What this does not do*): four LOW
fail-opens round twelve brought in that no ruling named (R13-O1 to R13-O4), four LOW
fail-opens of earlier rounds (R13-O5 to R13-O8), a LOW fail-closed G1 names (R13-C1), a
fail-closed MEDIUM on its merits that every tree from round seven had by rule 2c's design
(R13-C2), a LOW strict stamp (R13-C3), LOW holds round twelve brought in (R13-C4), and the
test fixtures' token lifetime, which is no product defect. Its 45 fail-open lookups,
controls included, filed 39, held 4 and refused 2; its 19 fail-closed lookups filed 1,
held 8 and refused 10. The price reader's review read 873 curated cases, 617 sold and 256
free, through the reader and through a full lookup on every tree from round eight, and a
grid of 9,000 through the reader alone. The reader and the lookup agreed on every case,
and no sold case moved to filed from round eleven. Its findings are A13-C1, the MEDIUM
fail-closed S1 was tried for, which stays a residual;
A13-C2, the consequence of G1's "exactly as USD" that R13-C1 also found; A13-C3, R13-C2's
class; A13-C4, holds; and two LOW fail-opens, A13-O1, as G1 rules, and A13-O2, spellings
no tree reads. The sixth validity review's findings are ADR-0041's V6-1 to V6-4.

The readings round twelve declared beyond its rulings were not ruled on again in round
thirteen; the integrator accepted their effects for this release. G4's access test read
literally files a members' page whose sale term no access preposition leads to, a move the
build's own count of it under-reported (R13-O1); G6's stamps the build no longer reads file
a buyer's copy beside its CC line, beyond the two lower-case tokens it declared (R13-O2);
and the holds its readings brought in, a print copy beside a PDF not said to be free, a
premium survey after an insurer's words, a Gulf code with a hyphen and a flight's number,
stay held (R13-C4 and A13-C4). In the hook, the paths that do not read the one predicate
and a twin retired after its withdrawal stay as round twelve read them, as residuals
(ADR-0041).

**The library ships as the three reviews read it.** The integrator ruled that no further
fix round runs. The one change ruled after the reviews, S1, was refuted by its verifier
and withdrawn (above), so what ships is the code the thirteenth review, the price reader's
review and the sixth validity review each found to meet the ship criteria, no HIGH finding
of either kind and no MEDIUM fail-open, with its full suite at 5924 passed and 2 skipped.
Each round so far found regressions the round before it had brought in, and round
twelve's fixes have had those three reviews and no fix after them. The places a later
review would look first are the residuals accepted for this release, four of them moves
toward filed that round twelve brought in and no ruling named, and two MEDIUM fail-closed,
A13-C1 and R13-C2 with A13-C3 (*What this does not do*); and the rulings the handoff lists
as follow-ups: a doubt on a selling page that reaches the report it names by title, as a
wall does, holding and never refusing, and only after it a guard on a code or a currency
word after a year (A13-C1, and the cross-page residual S1's verifier found); rules 2c and
2d over a free report's own market prices (R13-C2 and A13-C3); the buyers' labels and the
bodies' nouns (R13-O6 and R13-O4); an open-licence exception that checks what the licence
is said of (R13-O3); and, in the hook, a doubt elsewhere as the predicate's fourth reason
(V6-1) and supersession that reads an edition's scope (V6-4).

**Verified only against fixtures.** No publisher, re-upload host or search result
has been seen live. Every test runs through the real `PoliteFetcher` over
`tests/retrieval_harness.py` and `httpx.MockTransport`, against publishers built for
the tests.

## What this does not do

**It cannot see a sale that only a script or an image shows, or that is worded in a
way no form covers, and that bounds E1.** E1 is the absence of every sale and doubt
form the reader knows, bounded by needing the publisher's own page to link the full
file openly. A page whose sale is drawn by a script, shown only in an image, or worded
in a way no sale or doubt form here covers, carries no selling wording that the reader
can see. It is a clean page, and a clean page that links the file is E1, so the report
is filed. This is the one fail-open residual the outcome lattice leaves, and the
rulings keep it as LOW (N-M3). A sale worded in the page's text, its attributes, its
SVG text, a frame or a form, in the forms Decision 1 lists, is read, and any currency
amount nothing explains is at least a doubt. Plain words of a sale that no form lists
are still unread, by no ruling: "Available for purchase", "Purchase options", "Enquire
now", "Get access", "Unlock full access" and "Start your free trial to read the full
report" (round nine's T4 reads the plain words it names as doubts, and round ten's W5
those with up to three words more). So, by the thirteenth review's hunt, are a contact for
pricing and a list of licences, on every tree (R13-O7 and R13-O8, LOW, accepted for this
release): "For pricing, contact sales@…", "Contact sales for a quote.", "Talk to us about
licensing the full report." and "Licence options: single user, multi-user, enterprise."
"Get your copy (now)" is left unread by a ruling,
because free pages say it as often as selling ones (W5). The first later
lookup that meets a selling page in words withdraws the entry, and the cases already
filed it keep their copies (Decision 6). The landing check reads what the search
vendor's index holds, and has never been run against a live one. Whether a live
index matches a quoted phrase as the fake phrase index does is not known.

**It reads a directory listing that shows none of the signs as a clean page** (Q-O2's
residual, LOW). An Apache index configured with its own `HeaderName` and `IndexIgnore
..` has no "Index of /" title, no parent link and no bare-path title, so it is read as
a page of the publisher's, and it is E1 for the files it lists. The ruling keeps this
open. The listings Decision 4 names are read as evidence of nothing.

**It reads a page titled "<host> - /…" as a listing even when the host has no dot**
(R9-C7, LOW, kept unruled). Round eight's reading of the IIS title takes any word as the
host, so a publisher's own page titled "Ferrum - /reports" is read as gone, gives no E1, and the report it links is held for want of evidence.

**It reads no amount in a few currency forms, so a page priced in them is clean** (round
nine's T8, LOW, as ruled). JD, LE, Tk, Ft, "Fr." and "SFr." are not read, each a common
word, initials or a title, and nor are "Dh", "R", "S/", "L.E." or a price written in
words. A selling page priced only in one of them carries no amount the reader sees, so
it is E1 for the file it links, as a sale worded in no form is (the first residual
above): "Price: JD 18,500" and "Price: LE 18,500" file their reports. Round ten kept
these as ruled residuals. The thirteenth review and the price reader's review found more
forms no tree reads, each LOW and accepted for this release (R13-O7 and R13-O8, A13-O2):
currency words the reader does not list after the number ("Price: 18,500 rials", "4,950
lira", "ringgit", "rupees" or "pounds"), "4,950 Omani rials", "SR." with a stop and
title-case "Sr", the Arabic abbreviations د.ك, ر.ق, ر.ع and د.ب, a code and its number in
separate blocks or table cells (`<div>SR</div><div>18500</div>`), and "KD" joined to its
number by a non-breaking hyphen. A page priced only in one of them is E1 for the file it
links, as above.

**A currency word before a small number or a year, beside no form of rule 2, is no
amount, so a shop's price written that way is clean** (A13-O1 and R13-O8, LOW, as G1
rules; filed since round nine's T9, held at round eight). Shape (b) is no amount beside
neither a form nor a sale word, because a free report's own words carry "Euro 5 diesel"
and "Euro 2024" as readily as a price, so `<p class="price">Riyals 1999</p>`, `<dd>euros
95</dd>`, "Price - Euros 95" (the label reader reads a dash for no currency) and "Full
report: riyals 2025" leave the selling page clean, and E1 files the report, where the same
layouts in USD are held. "RO 125000" in a price element is shape (c), the postcode, and is
clean too. Accepted for this release: English pages in the region write "€95", "SAR 1,999"
or "95 euros", and rarely the word first.

**A selling page whose only price is a doubt, and that links no copy, holds nothing**
(LOW fail-open, on every tree; found by S1's verifier and accepted for this release). A
wall covers the report by its title across pages, candidates and later lookups
(`_Wall.covers`, stored as a `PaywallRecord`), but a doubt is read only once a report link
is found on its own page, so a shop page that sells the report by title at a price the
reader holds as a doubt (`<dd>KD 75</dd>`) and links no copy is skipped `no_report_link`
before its doubt is read. A free page on the same site that links the file is then E1, and
the report is filed: when the search returns the shop page and the free page in either
order, when an earlier lookup met the shop page and a later one finds only the free page,
when the shop page links only a sample, when another file address redirects to the shop
page, and on a refresh, which leaves a reviewer's approved entry active. Where the search
returns the report's file itself beside the shop page, or the host's root sells and links
it, the report is held. Accepted at LOW: E1 still needs the publisher's own clean page to
link the exact file, and the selling page's price is, by the reader's own rules,
ambiguous. The follow-up is a doubt on a selling page that reaches the report it names by
title, as a wall does, holding and never refusing; only after it may a code or a currency
word after a year be guarded (A13-C1, below), which S1 tried first (the handoff).

**A market's unit read first beats a price label** (informational, kept unruled). Rule 1
is read before rule 2, so a price label put to an amount counted in a market's unit or
scale sells nothing: "Price: USD 4,950 per share", "Price: USD 4,950 per night", "… per
sq ft", "Price: $4,950M" and "… Mrd" are clean. No realistic report price is counted in
these, and the class was there before for "/t" and "%".

**It drops a cache-busting parameter whose value is all digits** (R9-O5, LOW, Q-O4's
residual, kept unruled). A page linking `gso-2026.pdf?version=1` vouches for the other
bytes the search listed at `?version=2`, because a value of digits alone reads as a
cache-buster, and the report is filed on that E1. A four-digit year from 1900 to 2100 is
kept (S11), and so is any value that is not all digits.

**A company's purchase in prose is no stamp, so a buyer's stamp worded as such prose is
E2 beside the copy's own CC line** (round eleven's D1, an accepted residual in round
twelve). A purchase "by" a name in no stamp's place is nothing, because a report's prose
says it of a stake or a mill ("The stake was bought by Saudi Aramco in 2025") and must
file, as W6 ruled. Round twelve's stamp places read a purchase after a comma, a slash, a
full stop or at a line's start, so only a purchase inside a sentence, in no such place,
is left.

**Some buyers' stamps and sale lines are still unread, each filing on E1 or E2** (round
twelve, at unit level, kept unruled). None is a guarded currency token. A stamp in a
bracket ("© Ferrum Research 2026 (purchased by …)"), or after no separator ("© Ferrum
Research 2026 Licensed to …"); "Licensed to" or "This copy was licensed to" a lower-case
name ("jdoe"); "This study was downloaded by jdoe", and, by G6's own words, "This report
was downloaded by jdoe." and "This edition was purchased by jdoe.", a lower-case token
after a report's, a study's or an edition's purchase being no id; an order's or a copy's
number with no stamp's label ("Order 77812 — Gulf Commercial Bank PJSC", "Your licensed
copy: …", "Copy 3 of 5, …"); "licensed by" a publisher "to" a lower-case account
("gcb-treasury") beside a CC line; and "This report is licensed by Ferrum Research to
Gulf Commercial Bank PJSC under CC BY 4.0", which G6's open-licence exception itself
makes nothing. And four sale lines: "available to buy, the summary free of charge",
plain words of a sale no form lists, as in the first residual above, and a print copy
with "and" or "or" in its gap words ("Buy a printed and digital copy", "Order a printed
or digital copy", "Order your print and PDF copy"), which G2's digital check does not
reach. Two more are older than round twelve, each LOW and accepted for this release.
Buyers' labels G7 does not list (R13-O6, on every tree from round seven):
"Sold to:" with a colon, "Buyer:", "Purchaser:", "Client:", "Registered user:", "Ordered
by", "Billed to:", "Licensee name:", "Account holder:" and "Authorised user:" are nothing,
so beside the copy's CC line the buyer's copy is E2. And a print copy sold with a PDF
called "free" only for its buyer (R13-O5, the rest of R12-O2; filed at rounds nine and
eleven, held at round ten):
"Buy a hard copy, free PDF with every order.", "Buy a printed copy with a free PDF for
buyers.", "Order printed copies with free digital access for subscribers." and "Buy a hard
copy and get the free PDF." leave the selling page clean, and E1 files the report, because
"free" right before the digital copy (`_FREE_RIGHT_BEFORE`) frees it with no test of its
audience or a condition; the same sale with the PDF not called free is held.

**Round twelve's narrowings file four kinds of sold shape that round eleven held or
refused**
(R13-O1 to R13-O4, the thirteenth review, each LOW, accepted for this release). Each is a
move toward filed that no ruling names, so each breaks round twelve's own rule; each is a
literal consequence of a round-twelve ruling's text, made so that free pages would not be
refused; and each still needs E1 or E2 to file.

- **A members' page whose sale term no access preposition leads to is the public**
  (R13-O1, G4; refused at round nine, filed at round ten, held at round eleven). "… to
  members and non-members, fees apply.", "(fees apply)", "paid access", "purchase
  required", "… to members of the public subject to a fee", "for a modest one-off fee",
  "at member and non-member rates" and "priced per seat" narrow nothing, so E1 files the
  members' report; "for a fee" is still held. G4 read a term only as an access's so that a
  topic's "rates, costs and fees" would not hold free reports, and E1 still needs the
  publisher's own page to link the exact file. The build's own count of the move named
  four topic lines; the review's hunt moved nine sold shapes.
- **A buyer's stamp round twelve narrowed away is E2 beside the copy's CC line** (R13-O2,
  G6; held at rounds nine and eleven, filed at round ten): an adjective before the
  document's noun ("Single-user PDF purchased by Gulf Commercial Bank PJSC", "Electronic
  edition purchased by jane.doe@gcb.example"), "Our PDF purchased by", "PDF copy bought
  by", a stamp opening its sentence after a © line or an order number ("© Ferrum Research
  2026. PDF purchased by …", "Order 77812, single-user PDF purchased by …"), a username
  followed by punctuation or "at" a time ("This report was downloaded by jdoe (Gulf
  Commercial Bank PJSC).", "… downloaded by jdoe at 10:42 on 12 October 2026."), "on
  behalf of", and "This edition was downloaded by gcbtreasury.". On a clean page
  "Single-user PDF purchased by Gulf Commercial Bank PJSC" files with no CC line at all, on
  E1. Accepted at LOW because a publisher's own page rarely links a buyer's stamped copy.
- **The open-licence exception does not check what the licence is said of** (R13-O3,
  G6; filed at round ten, held at round eleven). A stamp whose sentence names a CC licence
  for something else is nothing: a separate "· CC BY 4.0 ·" in a footer before "PDF
  purchased by …", a cover photo's licence ("Licensed by Ferrum Research to Gulf
  Commercial Bank PJSC (cover photo: CC BY 2.0)"), map data's ("… (map data CC BY-SA
  OpenStreetMap)") and a negated licence ("This report is licensed by Ferrum Research to
  Gulf Commercial Bank PJSC, not under CC BY 4.0.", E1 on a clean page). Only the
  "licensed by … to", the noun and the ":" forms escape: G7's placed forms take no
  exception, so Y6 and the separator form of Y5's stamps are still conflicts.
- **A body whose name ends in a noun G5 does not list is the public** (R13-O4, G5;
  refused at rounds nine and eleven, filed at round ten): the Public Relations and
  Communications Association, the Public Media Alliance and Public Services International,
  and at unit level the Public Interest Registry and plurals ("Public Library
  Associations"), so E1 files the members' report; the Public Relations Society is still
  refused. G5 read a body by its noun so that "Members of the Public Worldwide" would not
  refuse free reports.

**It reads five pages per search, and a sale on the sixth is missed** (L2). A selling
page ranked sixth behind five pages that name the report as fully is never read. Under
the outcome lattice the report is then held, unless one of the five pages read links
its exact file and sells nothing, when it is E1 and the report is filed past the
unread page. The ruling keeps the cap as a residual, and the report it leaves is held,
not filed, unless one of the five pages read gives E1.

**The landing check searches only the title block's lines** (round four's F5 reading,
accepted in round five as a LOW residual). A cover line below the title block that
names the report is among the stems every wall knows it by, but no search is made for
it, because searching the body's lines would spend the three searches before the
`/Title` and the address were reached. So a selling page that only such a line finds
is not read, and stays unmet when another clean page gives E1.

**It holds some free reports, and refuses a few, on purpose.** The boundary fails
closed (the Decision's opening). A free report held costs a reviewer one approval in
the held queue (Decision 10), and one refused costs the analyst one upload by hand.
These are residuals the rulings keep.

Refused, because a clear wall covers them:

- **The one free report a selling root links** (K-M1, unchanged). A home page with
  selling wording that links exactly one report file walls it, and withdraws it from
  the library, even when that report is free and the wording sells another.
- **A free report whose own page promotes a paid one.** A sidebar promotion for
  another, paid study puts selling wording on the free report's own landing page, which
  is then followed to no file (K-H1). This was so before round four, and it is listed
  now.
- **A free copy whose free line names no subject, in another sentence than its
  marker** (K-H3). "Not for resale. Free to download from our website." and "For the
  exclusive use of members; freely available to all under CC0." are licensed copies,
  because nothing in them says that this copy is free.
- **A "complimentary copy", or a copy "free to" an audience, beside a marker** (F6).
  Round four reads neither as an open release.
- **A copy prepared "for the exclusive use of" or "for the sole use of" a named user,
  whatever else it says** (P-O5). "Prepared for the exclusive use of the Ministry of
  Industry and published free of charge" names its user, and is refused. It was a
  refusal residual until round four, held as a licence conflict in rounds four and
  five, and is a refusal again.
- **A page saying "available to members of the public sector"**, or of a public
  service, authorities or bodies (round ten's W2). These stay members on the page, as C5
  keeps "members and the public sector" members, so "available to members" in that
  wording is a wall. Every other "members of the public", member country and "members
  and non-members" on a page is the public, or a doubt when a restricting word read
  since narrows it; round seven's own words after it still wall, as a members' page.
- **A free report titled a "Premium Report" or a "Premium Study" with no insurer's word
  within three words before it and no free phrase in its own clause**, or a "premium
  research report" (round one's F2 wall, which Y9 and G8 narrowed). "Premium report"
  walls wherever it stands but an insurer's title or a title said to be free, as round
  one's fix of the paywall's wording needs; an insurer's "Gulf Insurance Premium Report
  2026" and "Motor Insurance Premium Study 2026", and "Our annual premium report is free to
  download", are held (`doubt_on_page`), where every tree before round eleven, or round
  twelve, refused them.
- **A free page whose Licence heading stands before a Gulf code and a small number**
  (Y2's accepted residual, which G1 keeps). A bare "Licence" heading its line or cell is a
  strict form, as round eight read it, so "Licence: SR 22 filings" walls at unit level.
  It is the one free shape of the guarded tokens that rounds ten to twelve and the
  review's hunt named and that is still refused.
- **A free report whose page puts one of the IMF list's word-like codes before a decimal
  under a label** (round ten, a residual for the next ruling). Only a code beside a bare
  one- or two-digit number is read as a doubt at most, so "Cost of NIS 2.0 compliance"
  is a price under a label, and walls.
- **A free report whose page prints a market's figure "per seat"** (round eight's S3,
  as ruled). "Cinema admissions averaged SAR 55 per seat." is read as what a shop sells
  by, a round-five form, so the free report in front of it is refused. A figure counted
  per subscriber, per firm or per site is a doubt, and held.
- **A free report whose own prose prints a market's price in a sale's sentence**
  (R13-C2 and A13-C3; MEDIUM fail-closed, on every tree from round seven; rules 2a, 2c
  and 2d by design). Rule 2c or 2d reads the report's own figure as a price on sale: "The
  report finds villas sold for SAR 850,000 on average.", "The price of RO 8040 membranes
  fell 5%" and, by the forward window, "Iron ore averaged USD 105. Order your free copy of
  the report." refuse the free report, and a refresh withdraws an approved entry. It is
  not fixed for this release because any narrowing that holds these also holds "Full
  report for USD 4950", which must refuse; it needs a ruling, and is a follow-up.
- **A free report whose own prose puts a Gulf code before a year-like number or five
  digits or more, or a currency word before five digits or more, under rule 2c or 2d**
  (R13-C1 and A13-C2, LOW, new in round twelve and named by G1). These are read exactly as
  "USD" is, so "The outlook tracks orders for QR 2025 deliveries.", "This report examines
  wages for TL 17002 a month.", "Apartments in Riyadh rent for SR 2000 a month, the report
  finds." and "Households pay SR 18500 a year for power." refuse the report, and a refresh
  withdraws an approved entry, where round eleven filed or held them. Accepted: it puts
  these tokens level with "SAR 2000", "SR 2,000" and "USD 2000", which refuse in the same
  sentences on every tree, and prose usually writes such figures with a separator, which
  was always an amount.
- **A free report whose prose puts a Gulf code or a currency word right after a bare year
  under rule 2c** (A13-C1, MEDIUM fail-closed, on every tree from round eight; the price
  reader's review). After the number every form reads as an amount, so a year before a code
  or a word is one too, and rule 2c reads it as a year put on sale: "The outlook for 2026
  euro area growth is weak.", "Our outlook for 2026 QR code payments is set out in the
  report.", "The outlook for 2026 riyal liquidity is tight." and "Order books for 2026 euro
  area deliveries are full." refuse the free report and store a `PaywallRecord`, and a
  refresh withdraws an approved entry. It is the class of R11-C1 and R12-C5, a currency
  token in another sense. S1, the reviewer's patch that made such a token a doubt at most,
  was tried and withdrawn, because it made a selling page's number-first price ("Price:
  1999 riyals") a doubt too, and a doubt does not reach the report a free page on the same
  site links (above, and *Tried after review (round 13) and withdrawn*); so "Price: 1999
  riyals" still walls. Its remainder is LOW, on every tree: a small number before a code
  ("Tenders for 2 RO plants rose in this outlook.") is refused the same way, and stays a
  residual. A guard on a code or a currency word after a year is a follow-up, only after a
  doubt on a selling page reaches the report it names by title.
- **A free report whose line opens "Downloaded by" a readership** (R13-C3, LOW, on every
  tree, a strict form by design). "Downloaded by Gulf banks and regulators, the dataset is
  updated monthly." at a line's start is a buyer's stamp, so the report is refused as a
  licensed copy, and the startup sweep withdraws an approved entry for it and walls its
  bytes for good. After a bullet the same words are held, as round ten read them.
- **A free report on a site whose navigation says "members only"**. The phrase is a
  wall wherever the page carries it. It is the one shape of the reviews' survey that is
  refused, and was refused before round five.
- **A free edition whose landing search finds the selling page of another edition
  by the same name** (L1), because another edition's year does not make that page a
  different report.
- **A free edition that a page selling the same title covers by its year** (F7),
  because the page dates itself, names a programme ("Vision 2030") or prints no plain
  year, or because the free edition's cover prints no year: no one period is sold.
- **A free file that a wall reads as its own address** (L3). A wall drops an
  address's query, case and escapes, so a `download.php?id=1` wall covers `?id=2`.
- **A free report behind a paywall record an earlier build wrote** (L8). The record
  is read with that build's broader cover until its window ends (Decision 1): a
  round-one record covers every report file its page linked and every stem its link
  texts named, and walls a licensed copy's other editions by title. A record from
  before `period` narrows nothing by year, and one from before `files` holds nothing by
  (c).

Neither filed nor refused:

- **A file saying it is "available to members and non-members alike"** ends
  `not_full_report` by the confirmation's own teaser check (Decision 3), which files
  nothing and holds nothing (P-C2). The analyst uploads it by hand. Round seven accepted
  this as LOW and left the teaser check alone.

Held, for a reviewer:

- **A free report no clean page links, and that states no named open licence of its
  own** (`no_free_release`). That is the case for a report linked directly whose page
  the vendor's index does not return and whose folder has no page of the publisher's
  linking it, and for a copy that says only that it is "free of charge" (N-M2).
- **A free report in a folder only a server's directory listing links** (P-O1). The
  listing is evidence of nothing, so the report is held unless another page vouches.
- **A free report whose page links the file at another host of the domain than the one
  it was downloaded from**, a CDN's or an asset host's copy of the same bytes included
  (P-O3). Filing it would mean fetching the other host's copy and comparing the bytes,
  which no ruling allows. One of the survey's shapes that round five filed
  (`cdn_subdomain`) is held for this, and round seven ruled it an accepted exception.
- **A free report whose selling-page search, or a page it found, could not be made or
  read** (L9, `unchecked_paywall`). Round three skipped it; it is now held. So is one
  beyond the lookup's landing-check cap (`CAM_RETRIEVAL_INDUSTRY_MAX_CANDIDATES`).
- **A free report whose page offers a sample, asks to be asked for a copy, gates its
  download behind an email form, or speaks of members' or subscribers' access**
  (`doubt_on_page`), and one a catalogue lists beside a paid one
  (`selling_page_links_it`).
- **A free report whose page in front prints a currency amount the reader cannot
  place** (the fourth rule, `doubt_on_page`; P-O2, Q-C1, S1). A commodity price with no
  unit ("Steel at USD 640", "Steel prices: USD 640"), a member's fee ("Membership fee:
  USD 500", "Annual fee: USD 500"), a mining licence's fees, a free PDF's priced print
  ("Order a print copy for USD 45"), "Tickets for $95" or a "Donate $25" on a root holds
  the reports in front of it, or, on the root, every report that publisher links
  directly. Held, never refused: the ruled residual of round seven, where nine such free
  pages had been refused. A zero holds nothing only in a shop's furniture ("Cart £0.00",
  "Total EUR 0,00"); any other zero is a doubt ("Member price: USD 0.00", "Member price
  USD 0"; S2 and T7). One of the IMF list's ISO codes that is also a word, spaced from a
  bare number of one or two digits, is a doubt, whatever label stands before it, so "COP
  28", "RON 95", "95 RON" and "KES 2" hold the free page they stand on (T8 and W1); fused
  to the digits ("COP28", "NIS2", "RON95") it reads no amount, and the page files. So
  does a new sign before a size a year precedes hold it ("2025 ₩4.9 trillion"). "RM 204",
  "304 SR" and "4 TL" stay doubts, as ruled (T9), and so, by round ten's reading, does a
  Gulf code or a currency word before a bare number that only a sale word within three
  words puts on sale ("The Euro 2024 edition", "pay SR 50 a month", "KD 75 + VAT"; W1),
  which round nine filed; "KD 75 (single user)", "Buy KD 75", a "Buy – KD 75" button and
  "The Euro 2024 edition drew record crowds" (R11-C3) are held for the same reason, as
  the integrator accepts. Under round twelve's guarded shapes (G1), a Gulf code, TL or
  RM before one or two digits is a doubt under any form but a strict one, and beside no
  form, which a free report's own words carry as readily as a price ("Exit SR 12 leads to
  the port", "Traffic on SR 14", "QR 2 code", "RO 16-inch membranes", "Report for RO 2
  desalination plant", "The report covers RM 2 to RM 5 trucks", "Turkey's TL 95 note";
  R12-C3, an effect the integrator accepts); a currency word before a small number or a
  year, and the postcode, are doubts under any form or beside a sale word ("The price of
  Euro 95 petrol", "The cost of Euro 7 compliance", "Edition: Euro 2024 special", "This
  report examines demand for Euro 6 trucks", "Sponsorship spending for Euro 2024 is
  analysed in this report", "Order books for Euro 6 trucks rose 20% in 2025"); a code
  before a year-like number, read as "USD" is, holds a flight's number ("Flight QR 2025",
  "QR 2025 code scanning"); and a Gulf code with stops or a hyphen holds a model's name
  ("SR-71") and a Romanian address ("RO-010101 Bucharest"), and a Romanian VAT id ("CUI:
  RO18547290", "CIF: RO 18547290") is held too, a code before eight digits being an amount
  beside no form. All are held, none refused. The thirteenth review and the price
  reader's review list these holds as R13-C4 and A13-C4, LOW, new in round twelve and
  allowed, since each holds and none refuses; the integrator accepts them for this
  release. A Gulf code or a currency word after a bare year is no guarded shape: it is an
  amount, and under rule 2c a wall, so "The outlook for 2026 euro area growth is weak."
  refuses its free report (A13-C1, above), while beside no form it is a doubt ("In 2025
  euro area inflation eased." is held). The IMF list's code before a space-thousands
  group is read as one amount and its "500" is not the market's unit, so "SEK 49 500
  tonnes" is a doubt rather than a counted figure (Y1's reading, an accepted residual).
- **A free report whose page prints a market's price without its unit** (round eight's
  S1, the ruled residual). With the market's move gone, "The iron ore price averaged USD
  105 in 2025", "The copper price hit a record USD 11,000", "The cost of steel rose 12% to
  USD 640" and "Freight cost per TEU rose to USD 3,200" are amounts no rule places, and
  hold the report; a mining association's page in the survey is held for this. So is a
  market's figure counted in a unit the first rule still does not list, or put before
  the amount: "lakh" alone and "K" or "k", left out as ruled because an Indian or a small
  report's price is counted in them ("INR 4 lakh", "USD 450K"), "per metric tonne"
  without "dry", "/night", and "GDP per capita USD 4,950" (T10). Round nine counts the
  units round eight held here for the next review to weigh ("per sq ft", "per square
  metre", "per room night", "per available room", "per 40ft box"), and the reports they
  stood in front of file. And so is a figure counted per subscriber, per firm or per
  site (S3), and one in the Gulf's own currency forms (S7).
- **Two sale lines a reviewer will see held, not refused**: "This report costs USD
  4,950." (the verb "costs" is no price label, and nothing else puts the amount on sale)
  and "Contact us for pricing. Request a quote." (a ruled doubt). Round seven accepted
  both as held.
- **A copy whose first pages carry a stamp's words in a looser form than its label**
  (`licence_conflict`, S8), whatever stands beside them: any "Licensee:" line that is no
  strict stamp, "issued to:", "downloaded by" a name, a copy number "issued to", "for the
  sole (or exclusive) use of" a capitalised name, or a stamp's label opening a wrapped
  line. A free report's prose in those words is held too, as ruled: "The terminal
  operates for the sole use of Vale's Valemax fleet", "Mining licences issued to:
  Ma'aden (3), …", "Licensee: Etisalat; licence type: unified; expiry: 2031." and "… is
  reserved for the exclusive use of Ma'aden's phosphate exports." Round nine adds more:
  prose saying a facility "is for the exclusive use of" a name ("The Jebel Ali terminal
  is for the exclusive use of DP World's container fleet", T2) and a bulleted bare
  "Licensee:" in a key-facts list (T3). Round ten adds every strict stamp's label after a
  bullet, so a key-facts list's "• For the sole use of NEOM's construction traffic, …",
  "- for the exclusive use of the Saudi Ports Authority's tugs" and "• Downloaded by Gulf
  banks and regulators, …" hold where they refused; a "Licensee:" row whose fields name
  users, seats, a licence's number or an expiry, a regulator's register as readily
  ("Licensee: du | Users: 9.2 million", "Licensee: Etisalat | Licence number: 001 |
  Expiry: 2030"; W7); the document "for the sole use of" no capitalised name ("the
  recipient", W4); and a capitalised "Purchased by" or "Bought by" label opening a line.
  "Prepared for:" stays a conflict, as accepted, so "Prepared for: Ministry of Economy"
  holds a government-commissioned free report (W6). Prose that a stake "was bought by" a
  name, "operators licensed by CITRA" and a report "downloaded by more than 20,000
  readers", which round nine held, are nothing again (W6). Round eleven adds a plural
  document or "pages" for anyone's use, so a free report's "The files are for the
  exclusive use of Saudi Aramco engineers" holds where W4 refused it, and the startup
  sweep no longer withdraws an approved one (Y8); a purchase or a download "by" a name in
  a stamp's place, a username or an account's id after the document's purchase,
  "licensed by" a publisher "to" a name, and "Licensed to" a name with no colon (Y5 and
  Y6); and, accepted unruled, "This report is for the exclusive use of the public". Round
  twelve frees a report's own open-licence line in a buyer's words, a study an indefinite
  article names and a readership after "downloaded by" (G6), and adds the stamps a stamp's
  place makes conflicts (G7): "Sold to", "Customer:", "Registered to", "Licence holder:",
  "Prepared exclusively for" and "Licensed to" a name after a full stop, a comma or a slash,
  which a free report's register or acknowledgements say as readily, and a wrapped prose
  line that opens "purchased by the Ministry …". Kept as an accepted residual: a regulator's
  "Table 3 | Licensed to Saudi Aramco | Licensed to SABIC" holds its free report. So do a
  free report's prose in a placed stamp's words, which rounds seven to eleven filed
  (R13-C4, LOW, held only): "Sold to Saudi Aramco in 2019, the plant …", "Registered to
  Emirates Steel, the mill …" and "Customer: Saudi Aramco | Volume: 2 Mt". The startup
  sweep holds an active, unapproved entry whose bytes show one at the next start, and
  leaves an approved one active and unwalled; revival reads no conflict for an approved
  entry.
- **A free report whose release line ties it to members a restricting word read since
  round seven narrows** (`licence_conflict`, T1, T6 and W3), and one whose page's
  "members and the public", or "members of the public", such a word narrows
  (`doubt_on_page`). "Available free of charge to member institutions, only", "… in good
  standing", "… upon payment of the annual fee" and "… which have purchased a Ferrum Pro
  seat" are held, never refused, and the startup sweep leaves an approved entry of them
  active. Some free lines are held for this as the next ruling's to weigh: a relative
  clause whose verb is a purchase or that names clients or customers ("member countries,
  which buy oil from Gulf producers", "…, which serve their customers"), an open licence
  named inside a relative clause ("… which may reuse it under a Creative Commons
  licence"), "members of the public, who may log in to comment" (kept unruled, R10-C4),
  and "members of the Public only" with a capital (W3). Round eleven reads "account" after
  a determiner as narrowing ("… with an account for the Ferrum Pro portal", Y7), and a
  sale's terms as narrowing the page's exclusions to a doubt ("available to members and
  non-members for a fee", "… at member rates", "paying members and non-members", Y4), and
  round twelve reads those terms only as an access's, so a topic's "rates, costs and fees"
  after the exclusion holds nothing, while "… at a price" and "… for a small charge" hold
  (G4).
- **A free report whose page asks to buy, order or purchase a copy in plain words** (T4
  and W5), up to three words more included. A print copy alone, a print copy reached
  through the gap words, and a copy its own clause says is free to everyone are not held,
  so the development bank's free page linking "Order a print copy", which round nine
  held, files again, and so does "Download the free PDF or order a printed copy from our
  bookshop" (Y10); a priced print is still a doubt by the amount's rule. A free phrase in
  another clause, or free to an audience, frees nothing (Y3), so a free page's "… reserved
  for members, free of charge", "Buy the print edition or download the PDF for free" and
  "Sign up today …, free of charge to members" hold it, a move toward held the build
  declares; and since round twelve a condition after the phrase is an audience too, so
  "Order a copy free of charge as many times as you like" and "Order your copy of the
  report free of charge after registering." hold it (G3; R13-C4, LOW, accepted). A print copy
  through the gap words beside a digital copy not said to be free is a doubt (G2), so a
  free page's "Download the PDF or order a printed copy", "Order printed copies and
  download the PDF" and "Read online, download the PDF or order a hard copy" hold it, as
  round ten held them (R13-C4, LOW, accepted), while the bookshop's "Download the free
  PDF or order a printed copy" files. Kept as residuals: the inline links "Download PDF |
  Order a print copy" in one block, and "Order a print copy or the PDF", hold the free
  report, as round nine held them (accepted, Y10); "Download the PDF. Order copies in
  Arabic." holds it (unruled); and so does "Subscribe to our newsletter to read the full
  report".
- **A free report whose page's running text carries a title's "Purchase Study" or
  "Purchase Report"** (W2): "Our 2026 Car Purchase Study is free to download" is held
  `doubt_on_page`, where every earlier tree refused it. A selling page's own "Purchase
  report now" and "Purchase report online" links, and its "Purchase Report (PDF)" buttons,
  are doubts too, not walls, because none is the title words alone (accepted unruled); the
  sold report is held, not refused. And an insurer's "Premium Report", "Premium Study",
  "Premium Studies" or "Premium Survey" title, or any premium title said in its own clause
  to be free, is held, never refused (Y9 and G8), so a shop's "Motor Premium Report.
  Purchase to download." is held, not refused, an insurer's word standing before it, and
  so is a free "Life and health insurance gross written premium survey." (R13-C4, LOW,
  accepted).
- **A free report whose page has an email form straight under the body below a heading
  that names getting the report** (S10). A walk that meets no sectioning element takes
  the last heading before the form, so a hero's "Get the report" heading labels a form in
  the next container, and the report is held; round seven filed that shape. So, kept
  unruled (R9-C5), is a newsletter or contact form standing straight under the body
  below the page's own "Download the full report" heading: the heading labels it, and
  the free report is held, though a box with a heading of its own files.
- **A copy "licensed to the public under" an open licence** (F4), a licence conflict
  too.
- **Bytes another industry holds for a doubt** (P-O4). Held here too, this industry's
  own E1 or E2 notwithstanding, until a reviewer of the other industry decides. An
  entry of them here that a reviewer approved stays `active`, because a doubt never
  moves an approved entry, but it is filed into no case while the bytes are held there.

Not held, by the rulings, though another industry holds the bytes:

- **Bytes another industry holds for want of evidence** (`no_free_release`,
  `unchecked_paywall`, P-O4). Another lookup not finding E1 or E2 is not a doubt, so it
  does not override this industry's own E1 or E2: this industry files them on its own
  evidence, and its own active entry of them stands. The other industry's entry stays
  held until its own reviewer approves it.

> **Corrected after review.** This section said the citation did not name the
> publisher, and the SPA's industry card said each citation did. A copy's label now
> names its publisher's host and its title, so the citation, the evidence panel and
> the Sources appendix name the publisher (Decision 5). The SPA's sentence is now
> true. Pinned by `test_each_industry_report_is_labelled_with_its_publisher_title_and_period`.

**It does not give a paywalled download an outcome of its own.** A held report has
the outcome `held`. A paid copy, one about another market and one the library holds a
newer copy of all have the outcome `unconfirmed`. What tells those apart is the failed
check the receipt carries (Decision 5), which the SPA headlines, reading
`no_barrier`'s `pass` and the lookup row's code, never the detail's words. Two kinds
of receipt written before round four read wrong when opened with no lookup row behind
them: one for a sale that could not be checked, written before round three, whose
`no_barrier` fails with `pass: false`, and one whose landing check a publisher barrier
stopped, which fails it because a barrier was met. Each reads as a sale. Their rows
read them right, and an unfiled receipt names no document and no library entry, so in
this bundle its row is the one way to reach it. Round four writes both kinds as
`held`.

**It reads one publisher on two registrable domains as two.** A wall is keyed by
the registrable domain it was met on. A publisher that sells a report on its shop's
domain and serves the file from another domain of its own is two publishers to the
wall, so the shop's wall does not cover the file. The file is then filed only on E1 or
E2 on its own domain, and is otherwise held. The ruling keeps this as a LOW residual
(J-N2).

**It cannot tell a publisher from a re-poster on its own domain.** "The publisher's
own site" means the registrable domain the report sits on, provided that domain is on
no refusal list. A blog, a reseller or a competitor that reposts a report on its own
domain, with terms that permit robots, passes check 3 as that report's publisher. The
re-upload list catches only the hosts it names.

**It does not rank, vet or prefer publishers.** Decision 9.

**It does not know the publisher's jurisdiction.** Decision 8.

**It does not remember a publisher's "no", or put a publisher in the review queue.**
A forbidding or unclear reading is asked again by the next lookup that finds the
publisher. A barrier is kept only for its cool-down, and no reviewer can see,
decide or lift it.

**Its re-upload hosts are curated from memory and unverified.** A missing host is
read as a publisher. Extend the list from real captures, as ADR-0039 asks of its
lists.

**It does not quote licence terms printed in the report itself.** Licence notes come
from the terms page that check 1 read. A report's own copyright page ("no part of
this publication may be reproduced …") is not read for them. The notes are a reading
by pattern: a restriction worded in a way the patterns do not catch is not noted, and
no note does not mean no restriction. The report's first pages *are* read for
licensed-copy markers (Decision 1), and those decide whether it is a free release at
all. They are a paywall, not a licence note.

**Its paywall, title and topic readings are judgement lists.** The selling phrases
and price words, the currency forms an amount is read in, the market's units and
scales it is counted in, the words a shop sells by, the sale qualifiers a price label
may follow, the report nouns and sale verbs that make "for <amount>" a sale, the sale
words beside an amount and the buyer's objects that carry its window forward, the print
and digital words, a till's words and a cart's parameters, the doubt signals, the plain
words of a sale and the members' forms, the members who are no audience, round seven's
words and the restricting words that narrow them again and the negations that undo one,
a shop's words and the furniture a zero is clean in, the licensed-copy markers and a buyer's stamps in their
label forms and their looser ones, the stamp fields a "Licensee:" row names, the named
open licences, the this-copy statements and the attribution, photo and credit words that
never count as one, the directory-listing signs, titles and servers' markup, the sectioning elements a
form's label stops at, the tracking and cache-busting parameters and a cache-buster's
values, the banner, publisher, organisation,
date and imprint lines a title line is never, the words a publisher's name ends in, the
generic words the topic check ignores, the singular-plural folding and the "-ing" and
named folds were written from the reviews' examples and from memory. Under the
outcome lattice, a sale worded otherwise leaves a report held, unless the page that
sells it also links its full file openly, when that page is E1 (the first residual
above). An open line worded otherwise leaves a free report held or refused, a banner
worded otherwise can
still be read as the title, and a distinctive word missing from the generic list can
put an unrelated report on topic. One word of the industry's name on the title line is still enough:
a "Global Precious Metals Outlook" is on topic for Steel and Metals. Extend them from
real captures.

**A title that names only the sector is refused, although its pages are about the
industry.** The sector's name is never enough, and a single word of the industry's
name counts only on the title line and its subtitle. So a "UAE Hospitality Market Review 2026" that
says "hotel" only in its body is refused for Hotels and Resorts. Folding relieves
part of it: a title saying "Hotel", or first pages saying "hotel and resort" in any
number, pass.

**Its scope names are curated from memory.** A market named only by a name that is
also an ordinary word or a person's ("Georgia", "Chad") is not read, and a report on
it alone is global; Jordan is read only by its capital and its formal name. A market
outside the eighty-two listed reads the same way, and so does a region outside the
three in the table. The cities, the regions' members and the organisation words are
a judgement list as well. The address lines and imprint starts that are taken out
before the body is read are a judgement list too: an address worded otherwise can
still name a market, and a market's name on a line that also carries "Ltd" or "Road"
is not counted.

**It reads "Turkey" in a title as the country.** A "Poultry Market Outlook 2026:
Chicken, Turkey and Duck" is scoped `['TR']`, and cases in the markets it is really
about refuse it. The ruling keeps this as a LOW residual and does not special-case
the word.

**It keeps the library's bytes indefinitely.** Retiring an entry deletes nothing,
except a held entry's bytes when no other active or held entry rests on them (Decision
10). The startup sweep changes entries' statuses and deletes no bytes; a withdrawn
entry's are kept for the cases that hold a copy, and served to no one. No retention
period applies to the library's own copy. Each
case's copy is under that case's retention and hold. The library's files are not
encrypted by the application, whereas the document service encrypts its copies when
`CAM_ENCRYPTION_AT_REST_ENABLED` is on. The reports are published documents, and the
volume encryption a deployment provides is what covers them.

> **Corrected after review.** This section said receipt retention did not keep a
> receipt for every case that relies on it, because the sweep keyed legal hold on the
> fetching case alone. A receipt a library entry rests on is now never swept
> (Decision 5), so every case's copy keeps its permission receipt whatever the
> retention period. Pinned by `test_a_receipt_a_library_entry_rests_on_is_never_swept`.

**It re-reads a library entry's bytes at startup, never the page that vouched for
it.** The startup sweep reads every active and held entry's own bytes by today's licence
reading, and its receipt for its evidence, and every stale and superseded entry's bytes
for a licensed copy (Decision 10). An entry filed on a page's E1
cannot be read again without a request to the publisher, so it stands until a lookup
meets that page again, even if a later build would read the page as a doubt.

**Its approval does not re-check the publisher's file.** A reviewer reads the held
copy the library kept, through the file route. A publisher that has since replaced the
file at its address is not detected by the approval, and the bytes approved are the
bytes filed.

**A rejection elsewhere leaves this industry's overruled entry listed as `active`.**
When a reviewer rejects bytes held for another industry, this industry's own unapproved
active entry of them is filed into no new case, and a search that finds it again is
skipped `rejected_by_reviewer`, but the entry itself is still listed as `active` (N-M4).

**Its approval files nothing at once.** The case that held a report is filed it on its
next industry lookup, from the library, as every case of the industry is. An analyst
waiting on it asks again after the approval.

**On an outage, what it files from the library is held to the setting, not the rule**
(ADR-0041). While the validity master cannot be read, or answers with a rule row that
cannot be parsed, a body that is not a list of rows or a list holding a row that is no
rule, a lookup files from the library
only what
`CAM_RETRIEVAL_INDUSTRY_MAX_AGE_YEARS` would leave active, marks nothing, and says that
the reports it filed went unchecked against the published rule. A published rule shorter
than the setting is not applied on that lookup: under a 1-year rule and the 2-year
default, a 2025 report is still filed on 4 January 2027, and under a malformed 1-year row
a 2024 report is still filed in 2026. The ruling accepts this, and the note says so.

**It does not revive a stale entry where no rule is published** (amended by
ADR-0041). With no `industry_report` rule published, raising
`CAM_RETRIEVAL_INDUSTRY_MAX_AGE_YEARS` makes no stale entry active again, and the next
search that finds the same address skips it as `stale`. Under a published rule, a stale
entry the rule finds valid is revived, but only on the evidence the startup sweep asks
for, and is held, withdrawn or left stale otherwise (Decision 6). Two things follow
from that reading. A stale entry the rule still finds expired is not read for a
licensed copy by revival, so a stale purchaser's copy is withdrawn by the next startup
sweep, or by the next wall a lookup meets for it, not by the next read. And a stale
entry the rule finds valid but that stays stale, behind a wall, a reviewer's rejection
or an approval beside a doubt elsewhere, has its bytes read again on every lookup and
every library list until something changes. What revival changes is audited
(`settings.retrieval_library_validity_applied`, the active editions a revival superseded
among it) and logged, beside the entry's note and the lookup's notes. And a stored wall
past its window covers nothing by its addresses, so a stale entry such a record names by
address alone, with no bytes recorded, is revived once the record runs out: a wall a
lookup meets today withdraws the entry and records its bytes for good, and bytes a
record holds are refused whatever its age, so this is reachable now only through data
planted before that rule (ADR-0041). With no rule published, approval
leaves `stale` an entry the setting has expired, as `mark_stale` would mark it, and
nothing revives it until a rule is published.

**Its supersession needs a matching title.** A publisher that renames its series
leaves both editions active. An older edition is recognised as older only after it
has been downloaded and its title read, so its receipt is the cost of finding out.

**It does not search every country of the case.** A lookup is gated, searched and
scoped on one country: the one named, which must be one of the case's countries of
exposure, or else the first of them. A case exposed to three markets searches the
other two only when the analyst names them. A blank or absent `country` is the
case's first country of exposure, and that lookup files the country's entries
together with the global ones. `"global"` files global entries alone (Decision 8).

**It keeps a party the analyst chose for an industry report.** An analyst who
attributes an industry report to one obligor, at upload or later, is taken at their
word, and the report then reaches only that obligor's blocks of a per-entity
section. A party inferred before `documents.party_inferred` existed reads as
chosen, and is not taken back when the document is tagged an industry report.

**It does not guard against two lookups at the same moment.** Two industry lookups
for the same industry running together can each fetch one report and create two
entries with the same hash.

**It does not recognise an analyst's own upload of the same report.** A file the
analyst uploaded by hand is not known to the library, so the library files its copy
as well, and the document service marks the duplicate.

**It adds nothing to the per-country counts, the review queue, the fallback pile or
the register.** Those belong to the entity path. An industry lookup's record is its
own row, its receipts and its audit events.

**It does not sweep the paywall memory.** A `PaywallRecord` past its window covers
nothing by its addresses, titles or years, and is not deleted. The bytes it records are
still refused for good, by every lookup, by what a lookup files from the library, by
approve, by revival and by the file route (Decision 6). No route lists, serves or lifts
one, so bytes a wall recorded under a reading since corrected (round nine's R10-C1 and
R10-C2 walls, in a deployment that ran round nine) can never be approved, and a record a
thousand days old still refuses them. An audited admin route that releases a record is
a follow-up (ADR-0041).

**It does not audit the startup sweep.** What the sweep withdraws, walls and holds at
service start is logged, with a count of each, and is on each entry's note, but no audit
event names it, because the sweep runs with no request and no actor. This predates the
validity hook, and the integrator keeps it as a follow-up.

**It has not run on PostgreSQL, and has met no live service.** The four new tables
(`library_entries`, `library_links`, `industry_lookups`, `industry_paywalls`), the
two receipt columns (`publisher_host`, `licence_notes`), the ten library columns
(`countries`, `published_on`, `stems`, `held_reason`, `held_detail`, `held_case_id`,
`held_lookup_id`, `approved_by`, `approved_at`, `retired_from`), the lookup column
`held`, the six paywall columns (`sold`, `years`, `sha256`, `period`, `files`,
`refused_sha256`) and the document
service's `documents.party_inferred`, each column added at startup to a table an
earlier build made, have run on SQLite only.
The library's country filter is matched in the service rather than in SQL, because a report's list of markets cannot be matched by
one column query on SQLite and PostgreSQL alike.

## Alternatives rejected

**A curated register of publishers.** It would answer Decision 9's concern, since a
register is a ranking someone signed off. The user chose open search instead
(decision 1).

**File industry reports as external material.** That would leave ADR-0026 exactly
as it was: context for prose, and no figure citable. The user chose evidence
(decision 2), and Decision 9 records the cost.

**One shared document, linked into every case.** It is cheaper on storage, and it
leaves no answer to whose retention and whose legal hold apply. See Decision 5.

**Fetch per case, with no library.** Every case of an industry would send a fresh
round of requests to the same publishers for the same report. ADR-0039 orders its
checks so that a site is asked as little as possible, and this would do the opposite.
The user chose a library (decision 3).

**Refuse a report whose terms restrict commercial use.** It would make a licence
reading into a permission check. The user chose to record it (decision 4).

**Take the re-uploaded copy when the publisher's own cannot be found.** That copy is
the side door Decision 2 refuses.

**Open a review item for each publisher barrier.** The queue is organised by entity,
and an open search across publishers that nobody asked about would bury the items
that a reviewer can actually decide. A cool-down keeps the publisher away without
asking anybody to decide anything.

**Gate on the publisher's jurisdiction as well.** Nothing in a host name establishes
it, and a guess presented as a gate would be worse than a residual that says so.

**Keep a paywall as a login barrier.** It was the first build's design, and it let a
judgement on one page's wording keep a company's own entity lookup off its site. A
barrier is the site refusing a request, and a paywall refuses none (Decision 1).

**File each report as soon as it is confirmed.** It was the first build's design,
and it let search order decide whether a paid report reached the library (Decision
4).

**Withdraw a paid report from the cases that hold it.** A memo may already cite it,
and taking it back would reach into a case's evidence after the fact, as retiring
does not (Decision 5). Each case keeps its copy under its own retention and hold.

**Stop the search at the first query that finds enough.** It was round one's design,
and it let search order across queries decide whether a paid report was filed: the
query that would have returned its selling page was never run (Decision 4).

**Leave the directly linked report as a documented residual.** The second review
offered it. A direct link is the normal case, since every query asks for a PDF, so
the residual would have covered most of what the library files. The landing check
narrows it to a selling page no search indexes (Decision 4).

**Read a host's root as selling every report it links.** It was round one's design,
and it refused and withdrew free reports for shop wording about another study
(Decision 1).

**Wall a licensed copy by its title stem.** It was round one's design, and one copy's
marker withdrew the free edition before it. A marker says whose copy one file is,
and says nothing about another edition (Decision 1).

**Follow a selling page to a file its wall does not cover.** It was round two's
design, and a page selling a report by name had its full report fetched past the sale,
through a link whose address spelt no title. Before a download, an address is all a
wall can judge a link by (Decision 1).

**Let the year a page names outrank the file it sells.** It was round two's design,
and a page titled "… to 2030" that linked only the 2026 report covered nothing for it.
A range or a horizon is no period, and a page's one report file is that page's sale
whatever its title says (Decision 1).

**Let any open phrase on the first pages cancel a licensed-copy marker.** It was
round two's ruling, built as written, and a data source's licence note cancelled a
buyer's stamp on a paid copy, which was filed (Decision 1).

**Exempt a host's root from (b).** It was round two's reading, and a home page
selling its one report left that report free to be filed through its direct link. A
root that links several reports still walls none of them by (b) (Decision 1).

**Know a report by its cover's first line of two words.** It was the design until
round three, and a series banner above the title hid a paid report from the page
selling it, the landing check included (Decision 4).

**Keep the narrowing whenever a free report would otherwise be refused.** Round two
weighed a refused free report as heavily as a filed sold one. The integrator ruled
that the boundary fails closed: the first costs one manual upload, the second is the
breach the boundary exists to prevent (the Decision's opening).

**File a report when no sale is found.** It was the design until round four. Detecting
a sale is a deny-list, and each review found a sale worded in a way the list did not
hold, so a paid report was filed on the absence of evidence. A report is now filed
only on evidence that it is free (the Decision's opening).

**Refuse every report that nothing shows to be free.** It would fail closed as surely
as holding does, and it was round three's answer to ambiguous evidence. But a refused
free report is gone from the library until an analyst uploads it by hand, and the
evidence the lookup gathered goes with it. A held one keeps its bytes, its receipt and
the reason, and one approval files it into every case of the industry (Decision 10).

**Keep the library's memory of a report per industry.** It was the design until round
five, and a report a reviewer had rejected, or held for a doubt, was filed by the next
industry's lookup on its own page's evidence. A report is its bytes, and a reviewer's
judgment of those bytes holds wherever they are (Decision 6).

**Count a free line as the file's own open release.** It was the design until round
five, and a subscriber's copy that said it was "free of charge as part of your
subscription" was filed as a free release. Only a named open licence is E2 now
(Decision 1).

**Let a later doubt undo a reviewer's approval.** It was the design until round six,
and an approved report went out of every new case because a page offered a sample. A
reviewer has seen the bytes, and a doubt is weaker than that; a wall still withdraws an
approved report (Decision 6).

**Hold bytes in every industry when another industry holds them for want of
evidence.** It would hold a free report in one industry because a lookup in another did
not find the page that vouches for it, although this industry's own lookup did. Absence
of evidence elsewhere is not a doubt (Decision 6).

**Let an approval file the report into the case that held it at once.** The ruling
keeps an approval a configuration change with no case, as a retirement is. The report
is filed from the library on the case's next lookup instead, through the one route
every library filing takes: under that lookup's country gate, and its check that the
case does not already hold the bytes.
