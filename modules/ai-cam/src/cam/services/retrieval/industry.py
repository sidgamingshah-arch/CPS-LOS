"""Industry reports: general reports found by OPEN web search, fetched once into
a shared library and filed into every case of that industry as evidence.

The user's four decisions, which this module does not revisit:

  1  open search only — no curated register of publishers;
  2  evidence, everything — every report fetched becomes a case document the
     drafter reads and whose figures are citable (ADR-0026 amended for these);
  3  a shared library — fetched once per industry and country, linked into
     every case of that industry;
  4  record, don't block — a commercial-use or redistribution clause is
     quoted and flagged, never a check.

THE BOUNDARY IS THE ENTITY PATH'S, UNCHANGED (ruling R1). `_IndustryRun` is a
subclass of the engine's `_Run` and keeps, exactly as they are, everything the
entity lookup is held to: the one fetcher per lookup built on first use and
only with an operator contact, the site screen on every hop, robots.txt read on
the visit and matched as the server will serve the path, the terms the visited
page itself links (re-read on §8's rules), the withholding of a file that
answers a page request, the barrier memory and its cool-downs. A publisher's
host is the "site". What this module adds is the ORDER for a report that is
not on anyone's investor page, and what a report must be:

    gate      the case's country, exactly as an entity's (R4), before the
              library is even read: an uncleared country reaches nothing. The
              API holds the country to the case's own countries of exposure,
              and "global" to the first of them
    library   every ACTIVE entry for the industry that covers the country —
              names it among its markets, or is global — planned for the case,
              with no request to anyone (R3); one filing per entry and case,
              ever, so a report the analyst removed is not filed back
    search    only while the library holds fewer than
              `retrieval_industry_min_reports`, or on the analyst's refresh;
              the market lookup's SerpApi client, links only (R5). Of each
              search's results the pages are read before the files, and the
              searches stop early only when every report found came through
              a page that names it; otherwise the rest are run, their pages
              read for a wall and nothing more downloaded
    per candidate, the four checks before any download (R1):
      3  never a re-upload, file-sharing or aggregator host, and the file on
         the publisher's OWN registrable domain
      2  robots.txt allows the page and the file
      1  the terms the page that links the report links (else the host's
         root's) permit bots; unclear means no
      4  no barrier — a login, a human check, a block — and no PAYWALL: a
         page in front of the report that sells it, an HTTP 402, or a
         licensed-copy marker on the report's own first pages. A paywall
         is a judgement on wording about ONE report, "paywalled", kept in
         the library's own memory (`PaywallRecord`) and never as a barrier
         record, which the entity path would read as the site refusing
         everyone. A landing page whose wording sells is followed to no
         file it links at all
    confirm   ABOUT the industry (its own name, or one word of it on its title
              line), RECENT (the year it was PUBLISHED, never a year it
              forecasts), a FULL report (R2); its scope, the markets and
              regions its title line names, else those its opening names
              twice
    landing   a report no page in front of it named — linked directly, or from
              a page that is not its own — is searched for by its own page,
              once per distinct title stem and at most three times
              (`site:<domain> "<phrase>"`), and up to five of that domain's
              PAGES per search are read for a wall; a check the vendor or the
              site would not let it make keeps the report out
    decide    only once EVERY candidate is decided (evaluate, then file), one
              outcome per report — its bytes, at every address it was
              reached at — on THE OUTCOME LATTICE below
    file      through the document route, origin "retrieved", doctype
              "industry_report", party null and never inferred, labelled with
              its period, publisher, title and hash; a receipt for every
              download, filed, held or not (R8); a library entry and a link
              for what was filed

THE OUTCOME LATTICE (round 4): A REPORT IS FILED ONLY ON POSITIVE EVIDENCE OF A
FREE RELEASE. Four review rounds each found a sale worded some way the reader
did not know, and the report was filed on "no sale found": detection is a
deny-list, and a deny-list fails open. So, strongest first:

    REFUSED  a clear wall: a paywall met now or earlier covers the report (its
             address; the one report file the page links; a title stem the
             page's own title or heading names, in the one plain year it
             names), a 402 or a selling page naming no report and linking one
             report file at most that the landing check's search for its
             title found, or a licensed-copy marker on its own first pages
             with no open line beside it (a named buyer refuses whatever
             else). It withdraws an active or held library entry it covers.
    HELD     a doubt short of a wall (`models.HELD_REASONS`): a selling page,
             not the host's root, linking its exact address among two report
             files or more (rule (c)); a selling page the lookup read — the
             walk's, a root, the landing check's — printing its title (round
             5, N-L1); a doubt signal on a page in front of it, the root in
             front of a direct link included (N-L2), or on a page read for
             it; a marker beside an open or free line (a licence conflict); a
             file that says it is a sample of a paid report; a landing check
             not made; and no evidence at all. Kept in the library as "held", its bytes
             stored for a reviewer to read, filed into no case, counted
             toward nothing, superseding nothing, until a reviewer approves
             it (main.py: it becomes active, and every case of the industry
             is filed it as any library report is) or retires it (its bytes
             are deleted, and a later search neither files nor holds it).
    FILED    only with E1 — a page of the publisher's own, on any host of
             the report's registrable domain, that sells nothing, carries no
             doubt and links this exact file: the downloaded file's own host
             and path, or the address it answered at, compared strictly
             (`strict_address`: one scheme, tracking parameters and a sole
             cache-busting one dropped, every other kept; round 6, P-O3 and
             P-C4) — the walk's landing page, the host's root in front of a
             direct link, a page the landing check read, or a listing page
             the file's address sits under (`parent_pages`), never a
             server's directory listing (`directory_listing`, P-O1) — or E2,
             the file's own statement that this copy is released under a
             NAMED open licence (Creative Commons, the Open Government
             Licence, the public domain; round 5, N-M2), never a photo's or
             an image's, with no marker — a buyer's stamp, a subscriber's
             line, a licence given to an audience (P-O5) — and no sample
             wording; and nothing above.

A wall beats a doubt and a doubt beats evidence, wherever in the lookup each is
met. The receipt says which, as `free_release`: pass true with the page or the
line, null with the held reason, false with the wall. A missed free report is
one approval in the held queue; a filed sold report is the breach R1 check 4
exists to prevent. A reviewer's approval beats a doubt met later, never a wall
(round 6, P-O2). A currency amount on a page in front of a report is counted
in a market's units (clean), a strong sale (a wall), a zero (nothing only in a
shop's basket, cart or total, round 9; a doubt anywhere else) or a doubt, in
that order, each read inside the amount's own sentence and block (`_amounts`,
round 7); no market verb makes one clean (round 8). AMBIGUITY HOLDS — an
amount, a marker or a listing the reader cannot place is held for a reviewer,
never filed past and never refused — and so does every loose match (round 8):
a stamp's words that miss its label form are a licence conflict, held. A
reading new in rounds 8 to 10 that matches on loose wording holds and never
refuses, walls or withdraws (rounds 9 and 10): a members' exclusion only the
restricting words read since round 7 narrow is a licence conflict on the file
and a doubt on the page, and the plain words of a sale with no amount ("Buy
the report", "Contact us to buy the report") are a doubt; the IMF list's
codes beside a small number ("RON 95") are a doubt at most; a stamp's label
after a bullet is a conflict. A strict sale form decides a Gulf code or a
currency word before a bare number ("Price: KD 75 per user", a wall; round
10). Only the ambiguous tokens stay guarded (round 12, G1): a code before one
or two digits, walled only by a strict form and a doubt anywhere else; a
currency word before one or two digits or a year, and the Romanian postcode,
a doubt at most. Every other code or currency word before a number is a
price, read as "USD" before the same number is.

A REPORT IS ITS BYTES ACROSS THE WHOLE LIBRARY (round 5). Every decision about
a report's bytes holds by sha256 in EVERY industry, and so does every match by
address: bytes withdrawn for any industry are refused everywhere; bytes a
reviewer rejected while they were held (`rejected_by_reviewer`) or retired are
neither filed nor held by another industry that has no entry of its own for
them; bytes held for another industry ON A DOUBT are held, not filed, here
too, this industry's active entry of them included (round 6, P-O4), while
bytes held there for want of evidence do not override this industry's own E1
or E2; a doubt met for bytes holds every active entry of them a reviewer has
not approved, and a wall met for them withdraws every entry of them. The
bytes a lookup refuses are kept on the wall's record
(`PaywallRecord.refused_sha256`), which then covers them at any address. An entry matched by its address is decided last, on everything the
lookup met for that address or its bytes. What to FILE is still each
industry's own decision: another industry's active entry files nothing here.

STALENESS FOLLOWS THE DOCUMENT VALIDITY MASTER (ADR-0041). An active entry
past the published `industry_report` rule is "stale" and filed into no new
case, and the lookup refuses a candidate the rule finds too old
(`V.min_period_year`); `retrieval_industry_max_age_years` decides only where
no rule is published, exactly as before. The rule is read once per lookup and
once per library list, with no session open. A stale entry a longer rule
finds valid again is revived (`revive_valid`) to what the startup sweep would
leave: active only on a reviewer's approval or a receipt whose free_release
passed, held otherwise, and never past a wall, a licensed copy, a doubt held
elsewhere or a reviewer's rejection of its bytes. Staleness is the calendar's
mark alone, so what a lookup meets reaches a stale entry as it reaches an
active one: a wall withdraws it (a superseded one too) and records its bytes
as refused, and a doubt holds it; left stale, a longer rule revived the
report over a doubt no record kept, or over a wall whose record had run out.
A download refused once its bytes were read — too old by the rule's floor,
off its topic, out of its scope — still speaks for those bytes: the doubts and
walls the lookup met for it reach every library entry of them (V2-1), as they
reach a report found. A reviewer's approval of a report the rule — or, with
none published, the setting — has expired leaves it stale, the approval kept
for the rule that revives it. With the master unreadable, or answering with a
rule row that cannot be parsed, nothing is marked stale or valid again on that
read — a stale mark is stored, and one made on a guess would outlive the
outage — nothing is approved, and what is filed from the library is held to
the setting's age limit in memory, as the lookup's floor is; the lookup says
so. Each pass that changes an entry under the rule logs one line and writes
one `settings.retrieval_library_validity_applied` event, a library list's as a
lookup's, beside the library's approve and retire events on the Configuration
log.

WHAT IT DOES NOT KNOW. The publisher's own jurisdiction: the gate is the case's
country's, "global" reports included (R4), and a publisher in an uncleared
country is reached whenever the case's country is cleared. A publisher whose
terms said no is not remembered past the lookup (no review item is opened for
a publisher), so the next search that finds it asks robots.txt, the page and
the terms again. A publisher's barrier opens no review item either, and is kept
for the cool-down a host with no item gets (engine.cool_down). A paid report
whose selling page no search indexes is filed only when a clean page of the
publisher's links its exact file (E1). E1 is the ABSENCE of every sale and
doubt form the reader knows (round 5, N-M3), bounded by needing the
publisher's own page to link the full file openly: a page that sells in a way
the reader cannot see — in a script, in an image — or in wording no form
covers is no wall and no doubt to it, and such a page linking its full file
openly is E1 (LOW). The first lookup that meets the selling page withdraws the
report from the library. A directory listing no marker shows — an Apache index
with its own header and "IndexIgnore .." — is read as a clean page, and is E1
for the files it lists (LOW, round 7). The landing check searches the title
block's lines alone (round 4's F5, as ruled in round 5): a cover line below the
block that names the report is a stem every wall knows it by, but no search is
made for it, so a selling page indexed only under that line is not read (LOW).
Every
active and held entry's bytes are read again at startup by today's licence
reading (`hold_unevidenced`, round 6, P-O6): a licensed copy is withdrawn and
its bytes walled, a conflict held, and one filed on a line no longer read as
E2 held; those filed on a page's E1 cannot be re-read without a request, and
stand until a lookup meets the page again; a stale or superseded entry's bytes
are read for a licensed copy alone (round 7, Q-O6). The library serves a
withdrawn entry's bytes, and bytes any wall records, to no one, whatever the
entry's status (main.py, P-O7, Q-O6).
The same publisher selling a report on one registrable domain and serving its
file from another is two publishers to the wall (`_Wall.key`).

WHAT IT REFUSES OR HOLDS THAT IS FREE (the boundary failing closed, ADR-0040):
a free report that is the one report file a selling root links (refused); a
copy whose free line names no subject, in another sentence than its marker
(refused); a "complimentary copy", or a copy "free to" an audience, beside a
marker (refused: round 4 reads neither as an open release); a free edition
whose site search finds the selling page of another edition by the same name
(refused); a free report with a sidebar promotion for a paid one on its own
page (refused); a free edition a page selling the same title covers because
that page dates itself, names a programme ("Vision 2030") or prints no plain
year, or because the free cover prints no year (refused: no one period is
sold); a free file a wall covers because a wall reads an address without its
query, its case or its escapes (refused: a "download.php?id=1" wall covers
"?id=2"); a copy "licensed to the public under" an open licence
(held, a licence conflict); a copy said only to be free of charge, free to
download or freely available, under no named open licence, that no clean page
links (held: round 5's E2 is a named licence); a report whose first pages tie
the copy to members, subscribers, clients or "your organisation" in a sentence
saying it is available, free or provided to them (refused: a subscriber's
line); a free report whose page offers a sample by a link or a button, asks to
be asked for a copy, gates the download behind an email form or speaks of
members' or subscribers' access (held), or whose host's root does, when it is
linked directly (held, round 5's N-L2); a free report whose page in front
prints a currency amount no market's unit explains — "Steel at USD 640",
"Iron ore: USD 105", "Membership fee: USD 500", "Licence fees from USD 2,000",
a print copy's "Order a print copy for USD 45" (held, round 7's rule: an
amount the reader cannot place is a doubt), and since round 8 a market's
price printed without its unit whatever verb moves it ("The iron ore price
averaged USD 105", "Freight cost per TEU rose to USD 3,200"), a figure
counted per subscriber, per firm or per site, a fee or a price an annual, a
standard, a member's or a full qualifier heads, and a price in the Gulf's own
currency forms ("Fiyat: 4.950 TL") (held), and since round 9 a zero
outside a shop's basket, cart or total, and a price in the other currency
forms of the IMF list, whose ISO codes in capitals also stand in ordinary
names beside a small number ("RON 95", "COP 28"; fused, "COP28" and "NIS2"
read no amount since round 10) (held), and since round 10 a Gulf code or a
currency word before a bare number with only a sale word near it in its own
sentence ("The Euro 2024 edition") (held), and since round 11 a Gulf code
before one or two digits that no sale form reaches ("Exit SR 12", "Report
for RO 2 desalination plant"), a guarded token under a price label ending in
"of", and a currency word under any label or sold-by word ("The price of
Euro 95 petrol", "Edition: Euro 2024") (held), and since round 12 "TL" and
"RM" there too, a Gulf code at a year or five digits or more beside no sale
form ("Flight QR 2025"), a code before a small number under any form but a
strict one, and a currency word or the postcode under any form or sale word
at all ("Order books for Euro 6 trucks rose 20%", "This report examines
demand for Euro 6 trucks") (held); a free report whose page asks to
buy, order or purchase a report or a copy in plain words, with no amount,
one to three words more included, or says the full report is available,
included in a subscription or reserved for members or clients (held, round
9's T4 and round 10's W5) — but never a print copy alone, nor one named
through the gap words beside a digital copy said to be free or beside none
(rounds 11 and 12), nor a copy its own clause says is free to everyone; a
free phrase in another clause — past "and", "with", "plus" or a bracket
since round 12 — or free to an audience or on a condition, frees nothing
("Buy a copy, free of charge for members", round 11; "Download the PDF or
order a printed copy", "… free of charge as a Ferrum Pro member", round 12)
(held); a free report whose page's title says "Purchase Study" or "Purchase
Report" in running text (held, round 10's W2), or whose insurer's title is a
"Premium Report" (held, round 11's Y9), a "Premium Study", "Studies" or
"Survey", or a premium title its own clause says is free (held, round 12's
G8); a free
report whose own first pages use a buyer's stamp's words in a looser form
than its label — any "Licensee:" line but the stamp's own, a bulleted
"Licensee:" with no stamp field, a "Licensee:" row whose fields name users,
seats, a licence's number or an expiry, any stamp's label after a bullet
("• Downloaded by Gulf banks and regulators"), "issued to:", "downloaded
by" a capitalised name, "for the sole use of" one, prose that "is for the
exclusive use of" one with no document as its subject, the document "for
the exclusive use of" no capitalised name ("the recipient"), a copy number
"issued to", the document "purchased" or "bought by" a name, a purchase
label opening its line, "Prepared for:", or a stamp's words opening a line
that continues a wrapped sentence, and since round 11 a purchase or a
download "by" a name in a stamp's place or after a document's noun, a
username or an account's id after one, "licensed by" a publisher "to" a
name, "Licensed to" a name with no colon, and a plural document "for the
exclusive use of" anyone ("The files are for the exclusive use of Saudi
Aramco engineers"), and since round 12 "purchased by", "Licensed to", "Sold
to", "Customer:", "Registered to", "Licence holder:" and "Prepared
exclusively for" a name in a stamp's place, "This report has been licensed
to" one, and "Downloaded by user" an id — whatever stands beside them (held, a
licence conflict: round 7's Q-C2, rounds 8 to 11); a free report whose
release line ties it to member institutions or members of the public that a
restricting word only rounds 8 to 10 read narrows — "in good standing",
"upon payment of the annual fee", "which subscribe to Ferrum Pro", ",
only", "which have purchased a seat", "who are clients" (held, a licence
conflict), or whose page's "members and the public" or "members of the
public" such a word narrows, or P-C2's exclusions a sale's terms narrow as
an access's terms ("members and non-members for a fee", round 11; "at a
price", "pricing on request", round 12) (held, a doubt); a free
report whose page's email form sits straight under the body below a
heading that names getting the report (held, round 8); a free report a
selling page prices at a market figure per seat (refused, a ruled residual);
a free report whose title a selling page the lookup read prints, on any domain
(held, N-L1); a free report whose page links its file at another host of the
domain than the one it was downloaded from, a CDN's copy of the same bytes
included (held, P-O3); a free report in a folder only a server's directory
listing links (held, P-O1); a copy "Prepared for the exclusive use of
the Ministry … and published free of charge" (refused, P-O5: it names its
user); a free report whose selling-page search or page could not be made or
read, or that no clean page, nor any listing page its address sits under,
links (held).
"""
from __future__ import annotations

import hashlib
import io
import logging
import os
import re
import threading
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from html.parser import HTMLParser
from pathlib import Path, PurePosixPath
from urllib.parse import unquote, urljoin, urlsplit

from sqlalchemy import func, select

from cam.common import validity as V
from cam.common.correlation import set_correlation_id
from cam.common.db import new_id, utcnow
from cam.common.security import Principal

from . import countries as C
from . import engine as E
from . import lookup
from .confirm import (_FORECAST_YEAR, _INDUSTRY_TEASER_BODY, CORPORATE_WORDS, INDUSTRY_KIND,
                      _title_region, confirm_industry_report, html_to_text, name_keywords,
                      plain_words, publisher_words, read_cover, topic_phrases)
from .fetcher import _VOID, Barrier, FetchError, _hides, is_page
from .lookup import Candidate, LookupUnavailable
from .models import (HELD_REASONS, ROUTE_INDUSTRY, BarrierRecord, IndustryLookup, LibraryEntry,
                     LibraryLink, PaywallRecord, Receipt)
from .robots import robots_url
from .terms import FORBIDDEN, PERMITTED, licence_notes

log = logging.getLogger("cam.retrieval")

# The doctype the library's reports are filed as (ruling R7). Not an
# `external_` type, so the fact extractor reads it and its figures can be cited.
INDUSTRY_DOCTYPE = "industry_report"

# Why a candidate was not filed: `skipped[].reason_code`. The engine's own codes
# where the reason is the same (a check, a barrier), and the library's for the
# reasons only a library has.
SKIP_CODES = frozenset({
    # R1. "paywalled" is check 4's wording judgement — a page that sells the
    # report, an HTTP 402, a licensed copy — and not a barrier: the site
    # refused nothing, so nothing keeps anyone off it.
    "not_own_site", "robots_disallowed", "robots_unavailable", "terms_forbidden",
    "terms_unclear", "barrier_login", "barrier_human_check", "barrier_blocked",
    "barrier_rate_limited", "fetch_failed", "paywalled",
    # a report linked directly whose own selling page could not be searched
    # for or read (the vendor did not answer, robots.txt shut the page): not
    # filed, and NOT a finding that it is sold. Fails closed.
    "unchecked_paywall",
    # the candidate is not a report this lookup can use
    "no_report_link", "not_a_report", "infected",
    # R2, and the scope: a report on another market than this lookup's
    "off_topic", "too_old", "period_unknown", "not_full_report", "out_of_scope",
    # R3: the library already speaks for it
    "already_in_library", "retired", "superseded", "stale", "withdrawn",
    # round 5: a report a reviewer rejected while it was held, matched by its
    # bytes or its address in any industry — filed and held by no lookup again
    "rejected_by_reviewer",
    # the document service did not take it
    "quarantined", "filing_refused",
    # round 4: neither filed nor refused, but kept for an analyst's review —
    # nothing showed the publisher releasing it free, or something tied it to
    # a sale short of a clear wall (`HELD_REASONS`, the row's `held_reason`)
    "held_for_review",
    # the master switch for documents from the internet is off, or could not
    # be read (ADR-0042): neither kept in the library nor filed, and a library
    # copy not opened
    E.INTERNET_DOCUMENTS_OFF,
})

# The file formats a REPORT arrives in. A web article rendered to text clears
# a character floor as easily as a report, and is not one (R2: a full report).
_REPORT_EXTENSIONS = (".pdf", ".docx")

# Words a publisher titles the link to a report with, for choosing the ONE link
# a landing page is followed to (R5). They pick a link off a page the checks
# have cleared; what the file is, confirm decides.
_REPORT_WORDS = re.compile(
    r"report|outlook|review|study|survey|insight|overview|forecast|yearbook|monitor"
    r"|download|full|pdf", re.I)
_YEAR = re.compile(r"(?<!\d)(?:19|20)\d{2}(?!\d)")

# A PAYWALL, read on the page that links the report and on any page that
# answers a request for the file (R1 check 4). Specific, because every
# publisher's footer offers a newsletter: "subscribe" alone is not a wall,
# "subscribe to download" is. Read on visible text, so a script naming a
# checkout does not make one. PHRASES, never lone words: "members" is an
# association's, "premium" an insurer's, "purchase" the Purchasing Managers'
# Index's. The selling phrases a publisher puts in front of a paid study were
# missing, and a members-only page selling its report at USD 4,950 was
# followed to the report and filed.
_CURRENCY = (r"(?:us\$|\$|€|£|¥|₹|usd|eur|gbp|aed|sar|qar|kwd|omr|bhd|egp|inr|chf|jpy|cny|sgd"
             r"|hkd|aud|cad|zar)")
_PRICE = rf"{_CURRENCY}\s?\d"
_PAYWALL = re.compile(
    # a bare "Purchase Report" or "Purchase Study" is a title's words as
    # readily as a shop's (`_TITLE_WALL`, round 10): with an article or
    # "full" it is a sale's
    r"\b(?:(?:buy|order)\s+(?:the|this|our)?\s*|purchase\s+(?:(?:the|this|our)\s*"
    r"|(?=(?:full|complete)\s)))(?:full\s+|complete\s+)?"
    r"(?:report|study|publication)\s+(?:now|today|for|at|online)\b"
    r"|\b(?:buy|order)\s+(?:this|the\s+full|the\s+complete)\s+(?:report|study|publication)\b"
    r"|\bpurchase\s+(?:this\s+|the\s+full\s+|the\s+complete\s+)(?:report|study)\b"
    r"(?!\s+(?:of|on|from)\b)"
    # "checkout" as the step of a sale, never the word alone: "Checkout our
    # latest insights" heads many a publisher's free page, and the host's root
    # is read for a wall too
    r"|\bbuy\s+now\b|\badd\s+to\s+(?:cart|basket)\b"
    r"|\b(?:proceed\s+to|go\s+to|secure)\s+checkout\b|\bcheckout\s+now\b"
    r"|\b(?:for\s+)?(?:subscribers?|members?|paying\s+clients?)[\s-]+only\b"
    r"|\b(?:available|exclusive(?:ly)?)\s+(?:only\s+)?(?:to|for)\s+(?:paying\s+)?"
    r"(?:subscribers|members|clients)\b"
    r"|\b(?:subscribe|log\s?in|sign\s?in|register|become\s+a\s+member)\s+(?:now\s+)?to\s+"
    r"(?:download|access|read|view|unlock|get)\b"
    r"|\bunlock\s+(?:the\s+)?(?:full\s+)?(?:report|study)\b|\bpaywall\b"
    rf"|\bsingle[\s-]?user\s+licen[cs]e\b[^.\n]{{0,40}}?{_PRICE}"
    r"|\bpremium\s+(?:report|study|research\s+report|content)\b"
    rf"|\b(?:get\s+)?instant\s+access\s+(?:now\s+)?(?:for|from|at)\s+(?:only\s+)?{_PRICE}"
    # round 4, F8: calls to action a selling page was read past with —
    # "Order now", "Buy report" — and a licence tier offered by name. Last,
    # so the words an earlier rule quoted are still the ones quoted.
    r"|\border\s+now\b|\bbuy\s+(?:this\s+)?report\b"
    r"|\b(?:single|multi(?:ple)?)[\s-]?users?\s+licen[cs]es?\b"
    r"|\b(?:enterprise|corporate)[\s-]+licen[cs]es?\b"
    # round 5, N-M3: the shop's other ways of asking — "Enquire about
    # pricing", "Request pricing", "Add to bag" — each read past, a page
    # selling the report at USD 4,950 was a clean page that vouched for it
    r"|\b(?:enquire|inquire)\s+(?:about|for)\s+(?:the\s+)?(?:pricing|prices?)\b"
    r"|\b(?:enquire|inquire)\s+to\s+(?:buy|purchase|order)\b|\brequest\s+pricing\b"
    r"|\badd\s+to\s+(?:bag|basket|cart)\b", re.I)
# A TITLE'S WORDS THAT ARE A SHOP'S TOO (round 10, W2): "Purchase Report"
# and "Purchase Study" with no article. Read as a wall anywhere, "Our 2026
# Car Purchase Study is free to download" REFUSED the free study it titles.
# A wall only as the whole text of a link or a button, where a shop puts
# them; anywhere else a DOUBT, held for a reviewer. "Premium report" stays
# a wall everywhere: round 1 read "Premium report. Purchase to download."
# as no wall, and the selling page filed its report.
_TITLE_WALL = re.compile(r"\bpurchase\s+(?:report|study|publication)\b(?!\s+(?:of|on|from)\b)",
                         re.I)
# AN INSURER'S "PREMIUM REPORT" (round 11, Y9): with an insurer's word within
# two words before it, three since round 12 ("Gulf Insurance Premium Report
# 2026", "Gross Written Premium Report"), "Premium Report" is the premiums an
# insurer writes, and a DOUBT, never a wall. Read as round 1's wall, it
# REFUSED the free report on written premiums it titles. Anywhere else it
# stays round 1's wall.
# "Premium Study", "Premium Studies" and "Premium Survey" are an insurer's
# titles too, with its word within three words before (round 12, G8):
# "Motor Insurance Premium Study 2026" REFUSED the free study it titles. And
# a free phrase for everyone in the title's own clause ("Our annual premium
# report is free to download") makes it a doubt, not round 1's wall: an
# insurer's free report on its premiums said so, and was REFUSED.
_PREMIUM_REPORT = re.compile(r"\bpremium\s+(?:report|study|studies|survey)\b", re.I)
_INSURERS_WORD_BEFORE = re.compile(
    r"\b(?:insurance|insurers?|written|gross|net|earned|ceded|retained|reinsurance|takaful|gwp"
    r"|motor|medical|life|health|property|marine)\s+(?:[\w'’&-]+\s+){0,2}$", re.I)
_CONTROL_EDGES = " \t\r\n.,:;!?»›→←‹«<>()[]{}\"'“”‘’*•·–—-"
# A CURRENCY AMOUNT on a page in front of a report (round 7, Q-O1 and Q-C1;
# round 8). AMBIGUITY HOLDS: an amount the reader cannot place is a doubt,
# held for a reviewer, never filed past and never refused. Only a form that
# plainly sells is a wall, and an amount is clean in two cases only: counted
# in a market's units, or a zero no form puts on sale. Read in this order, the
# first that holds deciding:
#
#   1  COUNTED IN A MARKET'S UNITS, clean: a big scale ("USD 4.9 billion",
#      "USD 2.1 bn") or a physical unit ("USD 650/t", "USD 600 per tonne",
#      "USD 640 a tonne", "USD 60 per ton", "USD 120/MWh"), or "%", straight
#      after it. Read first, so "The 2025 edition: USD 4.9 billion" is a
#      market's size. Only a market's own units (round 7): read as one, "per
#      <any word>", "k" and "m" priced a licence per site, per organisation
#      and in thousands, and the selling page was a clean page that filed the
#      report;
#   2  a STRONG SALE, a wall: the amount beside what a shop sells by ("Single
#      User PDF - USD 4,950", "USD 9,900 per seat", "per licence"), a SINGULAR
#      price label heading its line, cell or sentence and put to it ("Price:
#      USD 4,950", "Report price from", "priced at", "Price | USD 4,950" in a
#      table's cells), "for <amount>" in a sentence that names the report or
#      asks to buy it ("Get the full report for $499"), or a sale word within
#      three words ("£1,995 + VAT. Order your copy", "USD 4,950. Buy the
#      report"). Never a print copy alone: "Order a print copy for USD 45" is
#      the free PDF's priced print, a doubt;
#   -  ZERO: nothing only in a shop's furniture — a line or cell naming a
#      basket, a cart, a bag, a total or a checkout and no price, member,
#      subscriber or "on request" ("Your basket: £0.00", "Cart £0.00"), with
#      no sale form and no price label put to it (`_shop_furniture`, round
#      9) — and a DOUBT anywhere else ("Member price: USD 0.00", "Price: USD
#      0 (with an annual subscription)", "Member price USD 0", "USD 0 for
#      subscribers"). Read before the sale forms (round 7), a zero cancelled
#      them, and a members' price of nothing made the page E1; read as
#      nothing wherever no listed form put it on sale (round 8), "Member
#      price USD 0" did the same;
#   3  ANY OTHER amount, a DOUBT ("This report costs USD 4,950", "Steel prices:
#      USD 640", "Membership fee: USD 500", "Licence fees from USD 2,000", and
#      a market's price printed without its unit, "The iron ore price
#      averaged USD 105"). Read as strong sales, ordinary amounts on free
#      pages walled the reports, kept the wall a year and withdrew one already
#      filed.
#
# NO MARKET VERB MAKES AN AMOUNT CLEAN (round 8). Read as a market's move — a
# verb such as "rose", "dropped" or "hit a record" before it — the page's OWN
# price ("Introductory price fell to USD 3,960", "The annual subscription
# rose to USD 4,950") was clean, so E1, and the sold report was filed.
#
# Every window stays inside the amount's own SENTENCE — never past ".", "!",
# "?", ";" or a line's end — and so inside its own block: a paragraph, a
# heading, a list item, a table row (whose cells are one line) or a button.
# Run past them, a "Download PDF" link under any amount made it a sale. One
# exception, forward only: a next sentence that begins by asking to buy an
# object ("Buy the report", "Order your copy").
#
# The CURRENCY FORMS the amount reader knows, beside a number: the codes and
# signs a sale is priced in, and the Gulf's own forms (round 8) — "SR",
# "QR", "KD", "BD", "RO", "TL" and "RM" in capitals only (as a word they are
# initials), "Dhs" (with its stop, "Dhs."), "₺", "US$", a trailing "$"
# ("4,950 $"), and riyals, dirhams, dinars, dollars and euros by name; and
# "JOD", "MAD", "TRY" and "MYR" in capitals only (round 9, T9): read in any
# case, "Try 14 days of Ferrum Pro free" was an amount, and held the free
# report. Read as no amount, "Price: SR 18,500 per user" was no sale and no
# doubt, and the selling page was E1.
#
# The rest of the IMF list's own forms (round 9, T8): the ISO codes of the
# Nordics, Central Europe, Asia, Latin America and Africa in capitals only,
# either side of the number ("SEK 49,500", "49,500 SEK"); their signs either
# side ("₩", "₦", "₱", "฿", "₫", "₪", "₽", "₸", "₨", "﷼", "円", "元"); "Rs",
# "Rs." and "Rp" before the number, "zł", "Kč", "kr" and "lei" after it; and
# the Arabic riyal, dirham and dinar, beside Western or Arabic-Indic digits
# ("السعر: 18,500 ريال"). Read as no amount, "Price: Rs. 1,25,000 (single
# user)" and "Price: SEK 49,500" left the selling page clean, so E1. Not
# read, each a common word, initials or a title: "JD", "LE", "Tk", "Ft",
# "Fr." and "SFr.".
#
# NO AMOUNT before a bare number (round 9, T9): a named currency or a
# two-letter code before one or two digits with no decimal part, a year from
# 1900 to 2100, or five digits or more with no separator. Read as amounts,
# "Euro 5 diesel", "Euro 2024" and the postcode "RO 010101" held free
# reports. After the number they read as before, and an ISO code or a sign
# is an amount before any number ("USD 1995", "€2024").
#
# A SALE FORM DECIDES SUCH A TOKEN (round 10, W1). Put to a price label, a
# sold-by word, "for" in a sentence that buys the report, or a next sentence
# that asks to buy, it is a price, read by rules 1 and 2 as any amount is:
# "Price: KD 75 per user", "QR 18500 per seat", "Get the full report for TL
# 2000". Read as no amount whatever stood beside it, a Kuwaiti report's own
# price left its selling page clean, and E1 filed the sold report; a dinar,
# a Bahraini dinar and an Omani rial are each worth over USD 2.5, so a
# two-digit price is a real one. A sale word within three words in its own
# sentence is the loose form, a DOUBT ("The Euro 2024 edition", "pay SR 50
# a month"): the token may be no currency at all, and is held, never
# refused (`_guarded_sale`).
#
# THE IMF LIST'S CODES ARE WORDS TOO (round 10, W1): beside a bare one- or
# two-digit number, before it or after it, such a code is a DOUBT at most,
# never a sale ("The price of RON 95 petrol", "Edition: COP 28 special"),
# read after rule 1; fused to the digits it is no amount ("RON95", "NIS2",
# "COP28"). Read as strong sales, petrol's octane under "The price of" and
# a summit under "Edition:" refused free reports, and a refresh withdrew one
# a reviewer had approved. The codes read before round 9 and every sign are
# unchanged. Before one or two digits, a space and a group of exactly three
# ("SEK 49 500", "NOK 49 500 per user"), the code is a price written with a
# space for its thousands, read by rules 1 and 2 as any amount (round 11,
# Y1): read as a word, "Price: SEK 49 500" was a doubt, and the selling
# page's sold report was held where round 9 refused it.
#
# A GULF CODE BEFORE A SMALL NUMBER IS A DOUBT WITH NO SALE FORM (round 11,
# Y1): "SR", "QR", "KD", "BD" and "RO" before a bare one- or two-digit number
# that no sale form and no sale word reaches. Read as no amount there, a
# shop's own price element ("<p class=price>KD 75</p>", "<dd>BD 95</dd>",
# "Price KD 75", "The report is priced at KD 75") left its selling page
# clean, and E1 filed the sold report, where the same price in KWD held it.
# A dinar or a rial that size is a real price. "TL" and "RM", the currency
# words, a year and a long bare number were unchanged: "Euro 5 diesel",
# "Euro 2024" and the postcode "RO 010101" stay no amount. (G1 below gives
# "TL" and "RM" the same doubt, and reads a year or a long number after any
# code as a price.)
#
# A GUARDED TOKEN WALLS ONLY UNDER A SALE (round 11, Y2). "For" before it
# puts it on sale only in a sentence with a sale verb ("Get the full report
# for TL 2000"), never for naming a report alone; a price label ending in
# "of" ("The price of", "The cost of") makes a doubt at most; and a currency
# word is a doubt under any label or sold-by word, walled only by "for" in a
# sentence that buys or by a next sentence that asks to buy. Walled, "This
# report examines demand for Euro 6 trucks", "The cost of Euro 7
# compliance" and "Edition: Euro 2024 special" REFUSED free reports — an
# emission standard, a petrol grade, a tournament — and a refresh withdrew
# one a reviewer had approved.
#
# ONLY THE AMBIGUOUS TOKENS ARE GUARDED (round 12, G1), three shapes: (a) a
# Gulf code, "TL" or "RM" before a bare one- or two-digit number ("RO 2
# plant", "SR 14", "KD 75"); (b) a currency word before a bare one- or
# two-digit number or a year from 1900 to 2100 ("Euro 6", "Euro 2024", "the
# dollar 2025 outlook"); (c) "RO" before a bare six-digit number, a Romanian
# postcode. Every other token T9 guarded is a plain price, an amount read by
# rules 1 to 3 as "USD" before the same number is: a code before a year-like
# number or five digits or more ("SR 1999", "QR 18500", "TL 2000"), and a
# currency word before five digits or more ("riyals 18500"). Guarded, "Full
# report for SR 18500" and "<p class=price>SR 18500</p>" were neither a wall
# nor a doubt, and E1 filed the sold report where the same page in USD was
# refused or held. Shape (a) walls only under a sold-by word, a price label
# closed by ":" or "|" right before it ("Price: KD 75"), the Licence
# heading, "for" in a sentence with both a sale verb and a report noun ("Get
# the full report for KD 75") or a next sentence that asks to buy; under any
# other form, beside a sale word or beside nothing at all it is a doubt.
# Shapes (b) and (c) never wall: under any form, beside a sale word or a
# next sentence that buys, a doubt; beside nothing, no amount (R9-C4). Read
# as walls, "Order books for Euro 6 trucks rose 20%" and "Order intake for
# RO 2 plants doubled" REFUSED free reports for a sale verb the sentence
# never put to them, and a refresh withdrew an approved one.
_CAPITAL_CODES = r"(?<![A-Za-z])(?-i:SR|QR|KD|BD|RO|TL|RM)(?![A-Za-z])"
_GULF_CODES = r"(?:\bdhs\b|(?<![A-Za-z])(?-i:JOD|MAD|TRY|MYR)(?![A-Za-z]))"
_NAMED_CURRENCY = r"(?:riyals?|dirhams?|dinars?|dollars?|euros?)"
_MORE_CODES = (r"(?<![A-Za-z])(?-i:SEK|NOK|DKK|PLN|CZK|HUF|RON|KRW|RMB|IDR|NGN|THB|VND|ILS|NIS"
               r"|MXN|COP|CLP|ARS|TWD|RUB|KZT|PKR|BDT|LKR|NPR|KES)(?![A-Za-z])")
_MORE_SIGNS = r"(?:₩|₦|₱|฿|₫|₪|₽|₸|₨|﷼|円|元)"
_ARABIC_CURRENCY = r"(?:ريال|ر\.س|د\.إ|درهم|دينار)"
_BEFORE_ONLY = r"(?<![A-Za-z])(?-i:Rs|Rp)\.?"
_AFTER_ONLY = r"(?:zł|kč|kr\.?|lei)"
# G1's three guarded shapes, each a token with the bare number it stands
# before: (a) a code before one or two digits, (b) a currency word before one
# or two digits or a year, (c) "RO" before a postcode's six.
_SMALL_BARE = r"\s?\d{1,2}(?!\d|[,.٬٫]\d)"
_SMALL_OR_YEAR_BARE = r"\s?(?:\d{1,2}|19\d{2}|20\d{2}|2100)(?!\d|[,.٬٫]\d)"
_POSTCODE_BARE = r"\s?\d{6}(?!\d|[,.٬٫]\d)"
_GUARDED_TOKEN = (rf"(?:{_CAPITAL_CODES}(?={_SMALL_BARE})"
                  rf"|(?<![A-Za-z])(?-i:RO)(?={_POSTCODE_BARE})"
                  rf"|\b{_NAMED_CURRENCY}\b(?={_SMALL_OR_YEAR_BARE}))")
# After the number, never the Gulf's forms or "$" that a number follows:
# "2025 $4.9 billion" is the year and a market's size, and read as "2025 $"
# it swallowed the sign the size is counted from. The IMF list's forms read
# after any number, as the ISO codes always have: a sign that might be the
# next number's is an amount the reader cannot place, a doubt.
_CODES = (r"(?:usd|eur|gbp|aed|sar|qar|kwd|omr|bhd|egp|inr|chf|jpy|cny|sgd|hkd|aud|cad|zar"
          rf"|€|£|¥|₹|{_MORE_CODES}|{_MORE_SIGNS}|{_ARABIC_CURRENCY}|{_AFTER_ONLY}"
          rf"|(?:{_GULF_CODES}|{_NAMED_CURRENCY}|₺|\$|{_CAPITAL_CODES})(?!\s?\d))")
_AMOUNT_CURRENCY = (rf"(?:{_CURRENCY}|₺|{_MORE_CODES}|{_MORE_SIGNS}|{_ARABIC_CURRENCY}"
                    rf"|{_BEFORE_ONLY}|\bdhs\b\.?|{_GULF_CODES}"
                    rf"|(?!{_GUARDED_TOKEN})(?:{_CAPITAL_CODES}|\b{_NAMED_CURRENCY}\b))")
# W1: the IMF list's code beside a bare one- or two-digit number, spaced
# from it on either side (a doubt) or fused before it (no amount); and a
# guarded token (G1), with its number.
_WORD_CODE_BESIDE = re.compile(rf"{_MORE_CODES}\s\d{{1,2}}|\d{{1,2}}\s?{_MORE_CODES}")
_WORD_CODE_FUSED = re.compile(rf"{_MORE_CODES}\d{{1,2}}")
_GUARDED_AMOUNT = re.compile(rf"{_GUARDED_TOKEN}\s?\d+", re.I)
# Y1: a space and exactly three digits after the code's small number, the
# rest of one amount. G1's shape (a), the only guarded token that walls, and
# a doubt beside no form.
_SPACE_THOUSANDS = re.compile(r"[^\S\n]\d{3}(?!\d)")
_GUARDED_CODE = re.compile(rf"{_CAPITAL_CODES}\s?\d{{1,2}}")
# A Gulf code in a form the amount reader does not read — with stops ("S.R.
# 75") or joined to its number by a hyphen ("KD-75") — is a DOUBT, never a
# wall (round 12, G1): read as nothing, a shop's price element in either
# form left its selling page clean, and E1 filed the sold report. Rule 1
# still counts a market's figure in it ("S.R. 50 billion").
_LOOSE_GULF_AMOUNT = re.compile(
    r"(?<![A-Za-z.])(?-i:S\.R\.|Q\.R\.|K\.D\.|B\.D\.|R\.O\.)[ \t]?\d(?:[\d,.]*\d)?"
    rf"|{_CAPITAL_CODES}-\d(?:[\d,.]*\d)?")
# An amount ends on a digit: the full stop after "USD 4,950." ends its
# sentence, and taken into the amount, the next sentence's words were read
# as the same one's. Arabic's own separators ("١٨٬٥٠٠") are a number's.
_AMOUNT = re.compile(rf"{_AMOUNT_CURRENCY}\s?\d(?:[\d,.٬٫]*\d)?"
                     rf"|(?<![\w.,٬٫])\d(?:[\d,.٬٫]*\d)?\s?{_CODES}(?![a-z])", re.I)
# Rule 1. The SCALES of a market's size and the UNITS its figures are counted
# in. A lone "t" only in lower case, so "USD 4,950 T&Cs" counts nothing. Tons
# (round 8): "Cement: USD 60 per ton" held a free report as an amount no
# unit explained.
# More of a market's own units (round 9, T10): area ("sq ft", "square
# metre", "sqm", and "m²" after "/" or "per"), ore's "dmt", "wmt" and "dry
# metric tonne", "troy oz", "liter", a hotel's "per room night", "per
# available room" and "per night", a box's "FEU", "per 40ft box" or "20ft",
# "per capita", "per share", India's "lakh crore" and "crore", "Mrd", and
# "T", "B" and "M" fixed to the number ("$1.2T", "$4.9B", "450M"). Read as
# no unit, "AED 1,450 per sq ft" and "USD 105/dmt" held the free Gulf
# real-estate and iron-ore reports they stand in front of. Not "lakh"
# alone, "K" or "k": an Indian report's or a small one's price is counted
# in them as readily as a market's figure.
_SCALE = r"(?:billion|million|trillion|bn|mn|tn|lakh\s+crores?|crores?|mrd\.?)"
_UNIT = (r"(?:tonnes?|(?:(?:metric|short|long)\s+)?tons?|dry\s+metric\s+ton(?:ne)?s?|dmt|wmt|mt"
         r"|troy\s+(?:oz|ounces?)|oz|ounces?|lbs?|kg|barrels?|bbl|mwh|kwh|gwh|gj|mmbtu|teu|feu"
         r"|sq\.?\s?ft\.?|sq\.?\s?m|sqm|square\s+(?:foot|feet|met(?:re|er)s?)|m2|lit(?:re|er)s?"
         r"|gallons?|bushels?|carats?)")
_PER_ONLY = (r"(?:m²|room\s+nights?|available\s+rooms?|nights?|(?:20|40)[\s-]?ft\s+box(?:es)?"
             r"|capita|share)")
_COUNTED = re.compile(
    rf"\s?(?:{_SCALE}|{_UNIT}|(?-i:t))(?![\w&])|(?-i:[TBM])(?![\w&])|\s?%"
    rf"|\s?/\s?(?:{_UNIT}|t|m²)(?![\w])|\s+(?:per|an?)\s+(?:{_UNIT}|t)(?![\w])"
    rf"|\s+per\s+{_PER_ONLY}(?![\w])", re.I)
# Rule 2a. WHAT A SHOP SELLS BY, beside the amount: "<word>: / - / |" right
# before it, "per / a / each <word>" right after it. A licence only when its
# type is named ("Single-site licence"), or as a bare "Licence" heading its
# line or cell: a mining licence is no sale. After "per", "a" or "each", a
# licence of any kind too ("USD 4,950 per licence"). Never who a licence is
# bought for (round 8): "per subscriber", "per firm" and "per site" count a
# market's ARPU, a regulation's cost and a tower's revenue as readily as a
# report's price, and walled free reports that print them.
_SOLD_BY = r"(?:users?|seats?|pdfs?|editions?|cop(?:y|ies))"
_TYPED_LICENCE = (r"(?:single[\s-]?users?|multi[\s-]?users?|users?|single[\s-]?site|multi[\s-]?site"
                  r"|site|enterprise|corporate|global|team|department|pdf)[\s-]+licen[cs]es?")
_SOLD_BY_BEFORE = re.compile(rf"(?:\b{_SOLD_BY}|\b{_TYPED_LICENCE})\s*[-–—:|]\s*$", re.I)
_SOLD_BY_AFTER = re.compile(
    rf"^\s*(?:per|a|each)\s+(?:{_TYPED_LICENCE}|{_SOLD_BY}|licen[cs]es?)\b", re.I)
# A bare "Licence" heading its line or cell, at most two words before the
# amount: "Licence: USD 4,950", "Licence | USD 4,950".
_HEAD_LICENCE = re.compile(r"(?:^|\|)[\s•·-]*licen[cs]es?\s*[:|]\s*(?:[^\s|]+\s+){0,2}$", re.I)
# Rule 2b. A SINGULAR PRICE LABEL put to the amount, walling only as the head
# of its line, cell or sentence: preceded by none but the qualifiers of a
# DOCUMENT'S sale. "Steel price:", "Membership fee:" and "Iron ore price:"
# are a market's or a member's, and plural "prices" and "fees" and the verb
# "costs" are no label: each is a doubt. So is a label a membership's or a
# market's qualifier heads (round 8): "Annual fee: USD 500", "Standard fee:
# USD 500 for members" and "Full price: USD 82 (Brent)" walled free reports.
_PRICE_LABEL = re.compile(r"\b(?:(?:price|cost|fee)\s*(?::|\||\bis\b|\bat\b|\bfrom\b|\bof\b)"
                          r"|priced\s+(?:at|from))\s*$", re.I)
_SALE_QUALIFIER = (
    r"(?:the|our|this|its|report(?:['’]s)?|pdf|copy|edition|list|introductory|launch|special"
    r"|offer|sale|discounted|early[\s-]?bird|single[\s-]?user|multi[\s-]?user|enterprise"
    r"|corporate|subscription|purchase|retail)")
_BETWEEN = r"[\s•·()\[\]\"'“”‘’–—-]*"
_LABEL_HEAD = re.compile(rf"^{_BETWEEN}(?:{_SALE_QUALIFIER}\b{_BETWEEN})*$", re.I)
# Rule 2c. "for <amount>", a sale only in a sentence that names the report or
# asks to buy it: "Get the full report for $499", never "Tickets for $95".
_FOR_AMOUNT = re.compile(r"\bfor\s*$", re.I)
_REPORT_NOUN = re.compile(r"\b(?:reports?|stud(?:y|ies)|publications?|outlooks?|pdfs?"
                          r"|cop(?:y|ies)|editions?|downloads?|access)\b", re.I)
_SALE_VERB = re.compile(r"\b(?:get|buy|order|purchase|unlock)\b", re.I)
# Rule 2d. The SALE WORDS that put an amount within three words of them on
# sale. "Add to" only into a cart, a basket or a bag.
_SALE_WORD = re.compile(
    r"\b(?:buy|order|purchase|pay|checkout|add\s+to\s+(?:cart|basket|bag)|single[\s-]?users?"
    rf"|multi[\s-]?users?|seats?|pdfs?|editions?|cop(?:y|ies))\b|\b{_TYPED_LICENCE}\b"
    r"|\+\s?vat\b|\b(?:excl|incl)\.?\s?vat\b", re.I)
_SALE_WORDS_NEAR = 3
# A download link after an amount sells nothing: "USD 105 Download PDF".
_DOWNLOAD_LINK = re.compile(r"\bdownloads?\b[^.!?;\n|]{0,30}?\bpdfs?\b\)?", re.I)
# A PRINT copy alone is a doubt, never a wall (round 7, Q-C1): an agency's
# free PDF beside its priced print copy. Not when the same words name a
# digital one.
_PRINT_COPY = re.compile(r"\b(?:print(?:ed)?|hard|paper|paperback|hardback|hardcover|bound)"
                         r"[\s-]+(?:cop(?:y|ies)|editions?|versions?)\b|\bhardcop(?:y|ies)\b", re.I)
_DIGITAL_COPY = re.compile(r"\b(?:pdfs?|digital|electronic|e-?cop(?:y|ies)|online"
                           r"|download(?:s|able)?)\b", re.I)
# A sentence's end: "Prices fell. USD 4,950 buys the report" names no market
# figure. Not the stop of "excl." or "incl.", which "excl. VAT" reads past.
_SENTENCE_END = re.compile(r"(?<!excl)(?<!incl)[.!?;](?=\s)|\n", re.I)
# The one way a window runs into the next sentence: one that asks the reader
# to buy, its verb followed by a buyer's object (round 8). Run into on the verb
# alone, "Iron ore averaged USD 105. Order books at Gulf mills remain full."
# and "… Purchase prices for scrap rose 4%." walled free reports.
_BUY_NEXT = re.compile(r"[ \t\"'“”‘’(]*(?:buy|order|purchase|checkout"
                       r"|add\s+to\s+(?:cart|basket|bag))\s+(?:the|your|this|an?|now|today"
                       r"|online|cop(?:y|ies)|report|pdf)\b", re.I)
# A ZERO IN SHOP FURNITURE (round 9, T7): the words of a basket's, a cart's
# or a checkout's line, and the words that put a zero on sale whatever line
# it is on (`_shop_furniture`).
_TILL_LINE = re.compile(r"\b(?:baskets?|carts?|bags?|(?:sub-?)?totals?|checkouts?)\b", re.I)
_NOT_TILL_LINE = re.compile(r"\b(?:pric(?:e|es|ed|ing)|(?:non-?)?members?(?:hip)?"
                            r"|subscri(?:bers?|ptions?))\b|\bon\s+request\b", re.I)
# The tags the amount reader reads as blocks beside the text reader's own: a
# button's words are no part of the amount before it.
_AMOUNT_BLOCKS = frozenset({"button"})
# A frame or a form whose address is a till (F8): a checkout in an iframe, a
# form posting to a cart. The words a sale's address is made of.
_TILL_WORDS = frozenset({"cart", "carts", "basket", "baskets", "checkout", "checkouts",
                         "payment", "payments", "purchase", "purchases", "buy"})

# A LICENSED COPY: what a paid report prints on its own first pages to say
# whose copy it is. A report reached by a direct link has no page in front of
# it to carry a paywall, and its own pages are then the only place the sale
# shows; a paid copy filed as a free release is the breach R1 check 4 exists
# to prevent. "Licensed to" and "purchased by" are read in their marker forms
# only — "banks licensed to operate", "steel purchased by automakers" are
# ordinary sentences of the reports this library files.
# "The public", "everyone" or "all" as the WHOLE object of a licence (round 4,
# F4): the words end there — at the line's end, or at punctuation (",;.)") or
# a dash right after them. Read by their opening words alone, "Licensed to:
# The Public Investment Fund", "All Nippon Airways" and "Everyone at Gulf
# Commercial Bank PJSC" licensed the copy to nobody, the stamp cancelled
# itself, and the buyer's copy was filed.
# Never "you" (round 5, N-H1): "This copy is licensed to you, the purchaser"
# and "Licensed to: You" are a buyer's stamp — the reader is the buyer — and
# read as a licence to the whole public, the stamp became the copy's own open
# release (E2) and the purchaser's copy was filed. Nor a quote mark after the
# words, which no ruling named: it let "the public”" end a buyer's name.
_WHOLE_PUBLIC = (r"(?:the\s+public|everyone|all)"
                 r"(?=[ \t]*(?:[,;.)\-–—]|\r?\n|$))")
# A buyer's name may be quoted: "Licensed to: “Gulf Commercial Bank PJSC”".
_QUOTE = r"[\"'“”‘’«»]?\s*"
# A BUYER'S STAMP IS A LABEL, NOT PROSE (round 7, Q-C2): it stands at the start
# of a line and is followed by a name. Read anywhere, "Last year's edition was
# downloaded by more than 20,000 readers", "Licensee: Etisalat; licence type:
# unified", "Mining licences issued to: Ma'aden", "The terminal operates for
# the sole use of Vale's fleet" and "Copy no. 3 … was issued to the cabinet"
# refused free reports as licensed copies, and the startup sweep withdrew one
# a reviewer had approved and walled its bytes for good.
#
# A LINE'S START is past a leading bullet ("• Licensee: …"), and never a line
# that continues a sentence the line before it did not end (round 8,
# `_unwrapped`): read as stamps, a bulleted "Licensee:" was no marker and the
# buyer's copy beside its CC line was E2, and a PDF's wrapped prose opening
# "for the exclusive use of Ma'aden's phosphate exports" refused a free report.
_LINE_HEAD = r"(?:(?<=\n)|(?<![\s\S]))"
_BULLET = r"(?:[•·*-][ \t]*)?"
_LINE_START = rf"{_LINE_HEAD}[ \t]*{_BULLET}"
# A line's start with no bullet (round 10, W7): every strict form that heads
# a line, but two, heads it bare. After a bullet it is a key-facts list's
# line as readily as a stamp — "• For the sole use of NEOM's construction
# traffic", "• Downloaded by Gulf banks and regulators" refused free
# reports, and the startup sweep would withdraw an approved one and wall
# its bytes — so there it is the loose form, a conflict. The two: the
# document as the subject (`_SOLE_USE_IS`) and the "Licensee: … | field"
# row (`_LICENSEE_FIELDS`).
_BARE_LINE_START = rf"{_LINE_HEAD}[ \t]*"
_BULLETED = rf"{_LINE_HEAD}[ \t]*[•·*-][ \t]*"
_LINE_END = r"(?=[ \t]*(?:\r?\n|(?![\s\S])))"
_CAPITAL_NAME = rf"{_QUOTE}(?-i:[A-Z0-9])"
_SOLE_USE_OF = (r"for\s+the\s+(?:sole\s+(?:and\s+exclusive\s+)?|(?:sole\s+and\s+)?exclusive\s+)"
                r"use\s+of\b")
# "For the sole use of" or "for the exclusive use of" only after the verb a
# copy is made for its user with, or heading its line ("For the exclusive
# use of …"): a copy prepared for one user is that user's. And with the
# document itself as the subject and a capitalised name after it (round 8;
# round 9, T2): "This document is for the exclusive use of Gulf Commercial
# Bank PJSC" names whose copy it is. Read after any "is" or "are", "The
# Jebel Ali terminal is for the exclusive use of DP World's fleet" refused
# a free report as a buyer's copy, and the startup sweep withdrew one a
# reviewer had approved and walled its bytes; said of anything else, it is
# the loose form (`_LOOSE_STAMP`), a conflict.
# The document's own words take an adjective ("licensed", "single-user",
# "personal") and the plurals copies, documents, reports, pages and files
# (round 10, W4): held as conflicts, "This licensed copy is …", "These
# copies are …" and "These pages are for the sole use of <bank>" were
# approved through. What follows "use of" decides: a capitalised name or an
# email address names whose copy it is; anything else ("the recipient",
# "the subscriber", a name in lower case) is a conflict, where read as
# nothing "This copy is for the sole use of jane.doe@gcb.example" beside the
# copy's CC line was E2, and the buyer's copy was filed.
# Only the SINGULAR document names whose copy it is (round 11, Y8): "The
# files", "The reports", "These documents" and "pages" are a report's prose
# as readily — "The files are for the exclusive use of Saudi Aramco
# engineers" is a design pack's — and read as strict they refused a free
# report, and the startup sweep withdrew an approved one and walled its
# bytes. The plurals are the loose form, a conflict, whatever follows.
_SOLE_USE = (r"(?:\b(?:prepared|produced|provided|supplied|licen[cs]ed|printed)\s+"
             rf"|{_BARE_LINE_START}){_SOLE_USE_OF}")
_SOLE_USE_SUBJECT = (r"\b(?:this|the|your|these)\s+"
                     r"(?:(?:licen[cs]ed|single[\s-]?user|personal)\s+)?"
                     r"(?:cop(?:y|ies)|documents?|reports?|publication|files?|pdf|edition|study"
                     rf"|pages)\s+(?:is|are)\s+{_SOLE_USE_OF}")
_SOLE_USE_SINGULAR = (r"\b(?:this|the|your)\s+(?:(?:licen[cs]ed|single[\s-]?user|personal)\s+)?"
                      r"(?:copy|document|report|publication|file|pdf|edition|study)\s+is\s+"
                      rf"{_SOLE_USE_OF}")
_SOLE_USE_IS = (rf"{_SOLE_USE_SINGULAR}\s+(?:the\s+)?(?:{_QUOTE}(?-i:[A-Z])"
                r"|[\w.+-]+@[\w-]+\.\w)")
# "Licensee:" heading a line, followed by a name, on a line with no ";", no
# "|" and no second "label:" pair — a table row is no stamp — or with fields
# after "|" of which one names an order or an invoice by its number or id, a
# download by its date or id, or a copy's number (round 8; round 10, W7):
# "Licensee: Gulf Commercial Bank PJSC | Order no: 77812" is a stamp's own
# row. A row whose fields name users, seats, a licence's number or an expiry
# is a regulator's register as readily: "Licensee: du | Users: 9.2 million"
# and "Licensee: Etisalat | Licence number: 001 | Expiry: 2030" refused the
# free telecom reports they stand in, and are the loose form, a conflict.
# The bare form never after a bullet (round 9, T3): a key-facts list's "·
# Licensee: Ooredoo Qatar" refused the free telecom report it summed up.
# Bulleted, it is the loose form, a conflict.
_LICENSEE_BODY = (rf"licensee\s*[:\-–—]\s*{_QUOTE}[^\W_]"
                  r"(?=[^\n;|]*" + _LINE_END + r")(?![^\n]*?\b[A-Za-z]+[ \t]*:(?!//)[ \t]*\S)")
_LICENSEE = (rf"{_LINE_HEAD}(?=[ \t]*\S+(?:[ \t]+\S+){{0,11}}{_LINE_END})[ \t]*"
             rf"{_LICENSEE_BODY}")
_STAMP_FIELD = (r"(?:(?:orders?|invoices?)[ \t]*(?:no\b\.?|number|id\b|#|:?[ \t]*[\w-]*\d)"
                r"|download(?:ed)?[ \t]+(?:on|date|id)\b|downloaded[ \t]*:?[ \t]*\d"
                r"|cop(?:y|ies)[ \t]*(?:no\b\.?|number|id\b|#))")
_LICENSEE_FIELDS = (rf"{_LINE_START}licensee[ \t]*[:\-–—][ \t]*{_QUOTE}[^\W_][^\n|;:]*"
                    rf"(?:\|[^\n|;]*)*?\|[ \t]*[^\n|;]*?\b{_STAMP_FIELD}[^\n;]*{_LINE_END}")
# "Downloaded by" heading a line, followed by ":", an email address or a
# capitalised name; never by a number or a quantity word.
_DOWNLOADED_BY_BODY = (r"downloaded\s+by\b"
                       r"(?![ \t]*:?[ \t]*(?:\d|(?:more|over|some|about|nearly|around)\b))"
                       rf"(?:[ \t]*:|[ \t]+[\w.+-]+@[\w-]+\.\w|[ \t]+{_CAPITAL_NAME})")
_DOWNLOADED_BY = rf"{_BARE_LINE_START}{_DOWNLOADED_BY_BODY}"
# "Copy no. N" or "Copy number N" heading a line, N followed only by "–", ":"
# or "is", then "issued to", then ":" or a capitalised name.
_COPY_ISSUED_TO_BODY = (r"copy\s+(?:no\.?|number)[ \t]*[\w-]+[ \t]*(?:[–:-]|\bis\b)?"
                        rf"[ \t]*issued\s+to(?:[ \t]*:|[ \t]+{_CAPITAL_NAME})")
_COPY_ISSUED_TO = rf"{_BARE_LINE_START}{_COPY_ISSUED_TO_BODY}"
# Round 6's other stamps, each in its label form: "Issued to:" heading a line,
# "Licensed copy for" anywhere.
_BUYER_STAMPS = (rf"{_LICENSEE}|{_LICENSEE_FIELDS}|{_DOWNLOADED_BY}|{_COPY_ISSUED_TO}"
                 rf"|{_BARE_LINE_START}issued\s+to\s*:|\blicen[cs]ed\s+copy\s+for\b"
                 rf"|{_SOLE_USE_IS}")
# A STAMP'S WORDS IN ANY LOOSER FORM are a licence CONFLICT, held for a
# reviewer, and never nothing (round 8): any other "Licensee:" line, long or
# with other fields; "downloaded by" a capitalised name or an email address;
# "issued to:"; a copy number "issued to" within three words; "for the sole
# or exclusive use of" a capitalised name. Read as nothing, "Copy issued to:
# Gulf Commercial Bank PJSC", "This copy was downloaded by Jane Doe" and
# "Licensee: …; single site" beside the copy's CC line were E2, and the
# buyer's copies were filed. A number or a quantity word after "downloaded
# by" is still prose: "downloaded by more than 20,000 readers".
# And the stamp's words no form read (round 9, T5): "purchased by" or
# "bought by" a capitalised name or an email address (since round 10 only
# with the document as subject, or as a label opening its line);
# "downloaded on <date> by"; "Licensed user:"; "Prepared for:", plain,
# exclusively or specially; "Licencee:"; "(this) copy (is) issued to" with
# no colon. Read as nothing, "This copy was purchased by Gulf Commercial Bank
# PJSC" and "Prepared for: Gulf Commercial Bank PJSC" beside the copy's CC
# line were E2, and the buyer's copies were filed.
# A purchase or a download is a stamp only with the document as its subject
# and a name or an email address after it (round 10, W6): "This copy was
# purchased by …", "This report has been downloaded by …". Read after any
# word, "The stake was bought by Saudi Aramco", "The mill was purchased by
# Emirates Steel Arkan" and "This report was downloaded by more than 20,000
# readers" held free reports; a purchase label opening its line stays one.
# "Licensed by" is no stamp at all: "operators licensed by CITRA" is a
# regulator's, and whether a report "licensed by" its publisher is open is
# E2's to say. After a bullet, each strict form that heads a line is this
# loose form (W7).
# A BUYER'S STAMP IN A STAMP'S PLACE, whatever its subject (round 11, Y5 and
# Y6): "licensed by <publisher> to" a capitalised name or an email address;
# "purchased by", "bought by" or "downloaded by" one after a separator
# mid-line ("© Ferrum Research 2026 · Purchased by jane.doe@…") or right
# after a document's noun ("PDF purchased by …", "This edition was purchased
# by …"); with the document as subject, a single token after "by" that ends
# its sentence or line or stands before "on", "at", "(", ",", "·" or "|",
# or a user's, an account's or a member's id ("This copy was downloaded by
# jdoe on …", "… by user 77812"); and "Licensed to" a capitalised name
# opening its line or cell, or after a separator, with no colon. Read as
# nothing, each beside the copy's CC line was E2, and the buyer's copy was
# filed. A company's purchase in prose ("The stake was bought by Saudi
# Aramco") and a quantity after "by" stay nothing (W6).
_A_BUYER = rf"(?:[\w.+-]+@[\w-]+\.\w|(?:the\s+)?{_QUOTE}(?-i:[A-Z]))"
_BUYER_NAMED = rf"[ \t]*:?\s*{_A_BUYER}"
_BOUGHT_BY = r"(?:purchased|bought|downloaded)\s+by"
_NOT_A_QUANTITY = (r"(?!(?:more|over|some|about|nearly|around|almost|thousands|hundreds|millions"
                   r"|dozens|tens|many|most|all|everyone|anyone|few|several|numerous)\b)")
_ONE_TOKEN = (rf"{_NOT_A_QUANTITY}(?=[\w.@+-]*[A-Za-z])[\w@+-](?:[\w.@+-]*[\w@+-])?"
              r"(?=[ \t]*(?:[.!?;]?[ \t]*(?:\r?\n|(?![\s\S]))|[.!?;]\s|[(,·|])"
              r"|\s+(?:on|at)\b)")
_ACCOUNT_ID = (r"(?:user|account|customer|client|member|subscriber)\s+#?"
               r"(?:(?=[\w.@-]*[\d@])[\w.@-]*[\w@-]|" + _ONE_TOKEN + ")")
# FEWER FALSE BUYERS (round 12, G6). A document noun before "purchased by"
# is the stamp's subject only when it is definite or demonstrative ("this",
# "the", "these", "that", "those", "your", up to two words before the noun)
# or bare in a stamp's place ("PDF purchased by …" opening a line or a
# cell): "Figures are from a study purchased by the Ministry of Energy"
# names a study somebody bought, not this copy's buyer. And what follows
# "by" depends on the subject: after this copy, PDF or file any single
# token names its buyer ("This copy was downloaded by jdoe from Gulf
# Commercial Bank"); after a report, document, edition or study it must
# look like an id (a digit, "_", "-", "." or "@" in it), follow "user",
# "account" and their kin, or stand before "from", "at" or "of" and a
# capitalised name, or before "on" and a date — "The report was downloaded
# by analysts at 40 banks" is a readership, and each held the free report
# it stands in. "Publication" keeps round 11's single token.
_DEFINITE = r"(?:this|the|these|that|those|your)"
_DOCUMENT_NOUNS = (r"(?:cop(?:y|ies)|reports?|documents?|files?|pdfs?|publications?|editions?"
                   r"|stud(?:y|ies))")
_STAMP_SEPARATOR = r"(?:[·|/,–—]|(?:(?<=\s)|(?<![\s\S]))-)"
_DOCUMENT_SUBJECT = (rf"(?:\b{_DEFINITE}\s+(?:(?!(?:an?|one)\b)[\w'’-]+\s+){{0,2}}?"
                     rf"{_DOCUMENT_NOUNS}"
                     rf"|(?:{_LINE_START}|{_STAMP_SEPARATOR}[ \t]*){_DOCUMENT_NOUNS})")
_ANY_TOKEN = rf"{_NOT_A_QUANTITY}(?=[\w.@+-]*[A-Za-z])[\w@+-](?:[\w.@+-]*[\w@+-])?"
_ID_TOKEN = rf"(?=[\w@+-]*(?:[\d_@-]|\.[\w@+-]))[\w@+-](?:[\w.@+-]*[\w@+-])?"
_TOKEN_THEN_A_NAME = (rf"{_ANY_TOKEN}(?=\s+(?:from|at|of)\s+(?:the\s+)?{_QUOTE}(?-i:[A-Z])"
                      r"|\s+on\s+\d)")
_ACCOUNT_STAMP = (
    rf"\b(?:this|the|your)\s+(?:copy|pdf|file)\s+(?:was|is|has\s+been)\s+{_BOUGHT_BY}\s+"
    rf"(?:{_ACCOUNT_ID}|{_ANY_TOKEN})"
    rf"|\b(?:this|the|your)\s+(?:report|document|edition|study)\s+(?:was|is|has\s+been)\s+"
    rf"{_BOUGHT_BY}\s+(?:{_ACCOUNT_ID}|{_ID_TOKEN}|{_TOKEN_THEN_A_NAME})"
    rf"|\b(?:this|the|your)\s+publication\s+(?:was|is|has\s+been)\s+{_BOUGHT_BY}\s+"
    rf"(?:{_ACCOUNT_ID}|{_ONE_TOKEN})")
# Y5.1, Y5.2 and Y6's buyers: no conflict where the same sentence names an
# open licence (round 12, G6), as "licensed by" was none in round 10 (W6):
# "This report is licensed by its authors to Ferrum Research under CC BY
# 4.0" is the report's own open release, and read as a buyer's stamp it held
# the free report (`_open_licence_beside`).
_LOOSE_BUYER = re.compile(
    rf"\blicen[cs]ed\s+by\s+(?:[\w&'’.-]+\s+){{1,6}}?(?-i:to)\s+(?!{_WHOLE_PUBLIC}){_A_BUYER}"
    rf"|(?:[·|:–—]|\s-)[ \t]*{_BOUGHT_BY}{_BUYER_NAMED}"
    rf"|{_DOCUMENT_SUBJECT}\s*,?\s+(?:(?:was|is|were|are|has\s+been|have\s+been)\s+)?"
    rf"{_BOUGHT_BY}{_BUYER_NAMED}"
    rf"|(?:{_LINE_START}|(?:{_LINE_HEAD}|\s)[ \t]*[·|–—-][ \t]*)licen[cs]ed\s+to\s+"
    rf"(?!{_WHOLE_PUBLIC}){_QUOTE}"
    r"(?-i:[A-Z])", re.I)
# MORE BUYERS' STAMPS, AS CONFLICTS (round 12, G7), each in a stamp's place —
# a line's or a cell's start, after "·", "|", "/", ",", "-", "–" or "—", or a
# sentence's start: "purchased", "bought" or "downloaded by" a name or an
# email address; "Licensed to" one; "This report has been licensed to" one;
# "Sold to", "Customer:", "Registered to", "Licence holder:" and "Prepared
# exclusively for" a name; "Downloaded by user" an id. Read as nothing, "©
# Ferrum Research 2026. Licensed to Gulf Commercial Bank PJSC.", "Sold to
# Gulf Commercial Bank PJSC" and "Licensed to jane.doe@gcb.example" beside
# the copy's CC line were E2, and the buyer's copy was filed. Held, never
# refused: each is a free report's prose as readily, and a line's start is
# read as the text has it, a wrapped line's too.
_STAMP_PLACE = rf"(?:{_LINE_START}|{_STAMP_SEPARATOR}[ \t]*|(?<=[.!?])[ \t]+)"
_PLACED_STAMP = re.compile(
    rf"{_STAMP_PLACE}(?:"
    rf"{_BOUGHT_BY}{_BUYER_NAMED}"
    rf"|licen[cs]ed\s+to\s+(?!{_WHOLE_PUBLIC}){_A_BUYER}"
    rf"|(?:this|the)\s+(?:report|copy|document|publication|edition)\s+has\s+been\s+"
    rf"licen[cs]ed\s+to\s+(?!{_WHOLE_PUBLIC}){_A_BUYER}"
    rf"|sold\s+to\s+{_A_BUYER}"
    rf"|customer[ \t]*:[ \t]*{_A_BUYER}"
    rf"|registered\s+to\s+{_A_BUYER}"
    rf"|licen[cs]e[\s-]holder[ \t]*:[ \t]*{_A_BUYER}"
    rf"|prepared\s+exclusively\s+for\s+{_A_BUYER}"
    r"|downloaded\s+by\s+user\s+#?[\w.@-]*[\w@-])", re.I)
_LOOSE_STAMP = re.compile(
    rf"\blicen[cs]ee[ \t]*:|{_LINE_START}licensee[ \t]*[\-–—]"
    r"|\bdownloaded\s+by[ \t]*:?\s*(?!(?:more|over|some|about|nearly|around)\b)"
    rf"(?:[\w.+-]+@[\w-]+\.\w|{_QUOTE}(?-i:[A-Z]))"
    r"|\bissued\s+to[ \t]*:"
    r"|\bcopy\s+(?:no\.?|number)[ \t]*[\w-]+(?:\W+\w+){0,3}?\W+issued\s+to\b"
    rf"|\b{_SOLE_USE_OF}\s+(?:the\s+)?{_QUOTE}(?-i:[A-Z])"
    rf"|{_SOLE_USE_SUBJECT}"
    rf"|{_BULLETED}(?:{_SOLE_USE_OF}|{_DOWNLOADED_BY_BODY}|{_COPY_ISSUED_TO_BODY}|issued\s+to\s*:)"
    rf"|{_LINE_START}(?-i:Purchased|Bought)\s+by[ \t]*:?\s*"
    rf"(?:[\w.+-]+@[\w-]+\.\w|{_QUOTE}(?-i:[A-Z]))"
    r"|\bdownloaded\s+(?:on|at)\s+(?:[\w,./:-]+\s+){1,5}?by\b"
    r"|\blicen[cs]ed\s+users?[ \t]*:"
    r"|\bprepared\s+(?:(?:exclusively|specially|specifically|especially)\s+)?for[ \t]*:"
    r"|\b(?:this\s+)?copy\s+(?:is\s+)?issued\s+to\b"
    r"|\b(?:this|the|your)\s+(?:copy|report|document|file|pdf|publication)\s+"
    r"(?:was|is|has\s+been)\s+(?:purchased|bought|downloaded)\s+by[ \t]*:?\s*"
    rf"(?:[\w.+-]+@[\w-]+\.\w|(?:the\s+)?{_QUOTE}(?-i:[A-Z]))"
    rf"|{_ACCOUNT_STAMP}", re.I)
# A line that does not end a sentence: its last word is followed by no ".",
# "!" or "?" (a closing quote or bracket after one aside).
_SENTENCE_ENDED = re.compile(r"[.!?][\"'”’)\]]*\s*$")
_LICENSED_COPY = re.compile(
    r"\blicen[cs]ed\s+to\s*[:\-–—]"
    r"|\b(?:this\s+)?(?:copy|report|document|publication|edition)\s+(?:is\s+)?"
    # an open licence grants it to everyone; a paid one names its buyer
    rf"licen[cs]ed\s+to\b(?!\s+{_WHOLE_PUBLIC})"
    r"|\bthis\s+copy\s+is\s+licen[cs]ed\b"
    rf"|{_SOLE_USE}"
    r"|\bsingle[\s-]?user\s+licen[cs]e\b"
    r"|\bpurchased\s+by\s*[:\-–—]|\b(?:copy|report|licence|license)\s+purchased\s+by\b"
    # F6: a complimentary copy FOR someone is that someone's copy
    rf"|\bcomplimentary\s+copy\s+(?:for|provided\s+to)\s+{_QUOTE}(?!{_WHOLE_PUBLIC})[^\W_]"
    r"|\bnot\s+for\s+(?:re-?distribution|onward\s+distribution|resale)\b"
    rf"|{_BUYER_STAMPS}", re.I)
# The first pages of a report, where a licensed copy says whose it is: its
# cover and the inside cover, and the running footer of the opening pages.
_LICENSED_COPY_CHARS = 12_000
# THIS COPY'S OWN RELEASE, said on the same first pages: what a marker beside
# it does not make a paid copy. Only a statement whose subject is this report
# or copy counts. Read as any open or free phrase on those pages, a data
# source's licence ("Source: World Bank WDI, licensed under CC BY 4.0"),
# "freely available at imf.org", even "Open access to the Jebel Ali port"
# cancelled the marker on a paid copy stamped with its buyer, and it was
# filed (round-3 H3).
#
# E2 IS A NAMED OPEN LICENCE ONLY (round 5, N-M2): this report, copy,
# publication or document released under Creative Commons in any form (CC
# BY, BY-SA, BY-NC, BY-ND, CC0, "a Creative Commons Attribution licence"),
# any version, under the Open Government Licence, or in the public domain.
# "Free of charge", "free to download" and "freely available" are what a
# subscriber's copy says too — "free of charge as part of your Ferrum Pro
# subscription" — and read as E2 they filed it. They no longer give E2; beside
# a marker they still make a licence conflict, held (`_FREE_COPY`).
_TO_AN_AUDIENCE = (r"(?!\s+(?:to|for|with|only|by|on)\b"
                   rf"(?!\s+{_WHOLE_PUBLIC}))")
_CLAUSE_STOP = r"(?=[ \t]*(?:[.;!?]|\r?\n|$))"
_COPY_NOUN = r"(?:report|copy|publication|document|study|edition|work)"
_NAMED_OPEN_LICENCE = (
    r"(?:the\s+terms\s+of\s+)?(?:(?:a|an|the)\s+)?"
    r"(?:creative\s+commons\b|cc[\s-]?by\b|cc0\b|cc\s+zero\b"
    r"|open\s+government\s+licen[cs]e\b|ogl\b)")
_OPEN_LICENCE_NAMED = re.compile(_NAMED_OPEN_LICENCE, re.I)
_OPEN_COPY = re.compile(
    rf"\bthis\s+{_COPY_NOUN}\s+(?:is|has\s+been)\s+"
    r"(?:licen[cs]ed|published|released|made\s+available|distributed|available|issued)\s+"
    rf"under\s+{_NAMED_OPEN_LICENCE}"
    rf"|\bthis\s+{_COPY_NOUN}\s+(?:is|has\s+been)\s+"
    r"(?:(?:placed|released|dedicated)\s+(?:in|into|to)\s+|in\s+)the\s+public\s+domain\b"
    # the stamp's own words a licence to the whole public under a named one
    rf"|\blicen[cs]ed\s+to\s*[:\-–—]?\s*{_WHOLE_PUBLIC}[ \t]*,?[ \t]*under\s+"
    rf"{_NAMED_OPEN_LICENCE}", re.I)
# THIS copy said to be FREE, or open under no named licence, or licensed to
# the whole public: no E2 (N-M2), but what a marker beside it, with no buyer
# named, makes a licence CONFLICT rather than a licensed copy — held, as round
# 4 held it. "Free" counts only as a release to everyone (round 4, F6): "free
# of charge", "free to download", "free to read", "freely available", or "is
# free" where the clause ends. "Free to Ferrum Pro subscribers", "free for
# clients", "free with an annual membership" are a sale's terms. A
# "complimentary copy" says whom it was given to, not that it is free to all.
_FREE_COPY = re.compile(
    r"\bthis\s+(?:report|copy|publication|document|study|edition)\s+is\s+"
    rf"(?:free\s+of\s+charge{_TO_AN_AUDIENCE}|free\s+to\s+(?:download|read){_TO_AN_AUDIENCE}"
    rf"|freely\s+available{_TO_AN_AUDIENCE}|free{_CLAUSE_STOP})"
    rf"|\bthis\s+{_COPY_NOUN}\s+is\s+(?:licen[cs]ed|published|released|made\s+available)\s+"
    r"under\s+(?:an?\s+)?open\s+licen[cs]e\b"
    rf"|\blicen[cs]ed\s+to\s*[:\-–—]?\s*{_WHOLE_PUBLIC}", re.I)
# A line that attributes something else — a source, data, a figure, a table,
# a note — says nothing about this copy, whatever licence it names. Nor does
# one about a photo, an image, a picture, an illustration or a credit (round
# 6, P-O5): "Cover photo: … This work is licensed under CC BY-SA 4.0" is the
# photo's licence, and read as E2 it filed the paid report under it.
_ATTRIBUTION_LINE = re.compile(
    r"\b(?:sources?|data|statistics|figure|figures|table|tables|chart|charts|notes?)\b"
    r"|\b(?:photos?|photographs?|photography|images?|pictures?|illustrations?|credits?)\b",
    re.I)
# A line that OPENS with a photo's, an image's or the cover's credit, and the
# first sentence on it whose subject names the document itself (round 7,
# Q-C5): from there on, the line is the document's (`_credit_owns`).
_CREDIT_HEAD = re.compile(r"[\W_]*(?:cover|photos?|photographs?|photography|images?|pictures?"
                          r"|illustrations?|credits?)\b", re.I)
_DOCUMENT_SENTENCE = re.compile(r"[.;!?]\s+(this\s+(?:report|publication|document|paper|study)\b)",
                                re.I)
# A BUYER: a marker followed by a name that is not the public. When a buyer is
# named, the copy is that buyer's, whatever open line stands beside it: the
# stamp is the one statement on the page about who this copy is for.
# Nor is the public followed by the open licence it is licensed under: "This
# publication is licensed to the public under CC BY" names no buyer. Not read
# as open either (F4), it is a marker beside a free phrase in its own clause:
# a licence conflict, held.
_PUBLIC_UNDER_AN_OPEN_LICENCE = (
    r"(?:the\s+public|everyone|all)\s+under\s+(?:a\s+|an\s+|the\s+)?"
    r"(?:creative\s+commons|cc[\s-]?by|cc0|open\s+(?:government\s+)?licen[cs]e)")
_NOT_A_BUYER = rf"(?!{_WHOLE_PUBLIC}|{_PUBLIC_UNDER_AN_OPEN_LICENCE})"
# The marker forms that NAME whose copy it is — licensed to, purchased by,
# for the sole or exclusive use of, a buyer's other stamps — and refuse it
# whatever else the pages say.
_NAMED_BUYER_FORMS = (
    rf"\blicen[cs]ed\s+to\s*[:\-–—]\s*{_QUOTE}{_NOT_A_BUYER}[^\W_]"
    r"|\b(?:copy|report|document|publication|edition)\s+(?:is\s+)?licen[cs]ed\s+to\s+"
    rf"{_QUOTE}{_NOT_A_BUYER}[^\W_]"
    rf"|\bpurchased\s+by\s*[:\-–—]\s*{_QUOTE}[^\W_]"
    rf"|\b(?:copy|report|licence|license)\s+purchased\s+by\s+{_QUOTE}[^\W_]"
    rf"|\bcomplimentary\s+copy\s+(?:for|provided\s+to)\s+{_QUOTE}{_NOT_A_BUYER}[^\W_]"
    # round 6, P-O5: the user a copy was prepared for, and a buyer's other
    # stamps, NAME whose copy it is. "Prepared for the exclusive use of the
    # Ministry of Industry and published free of charge" was a licence
    # conflict, held, by round 4's ruling; it names its user, and is refused
    rf"|{_SOLE_USE}\s+{_QUOTE}[^\W_]"
    # round 7, Q-C2: each stamp in its label form, a name after it; round 8,
    # the "Licensee:" row whose fields name an order or a seat, and a copy
    # that "is for the exclusive use of" a capitalised name
    rf"|{_LICENSEE}|{_LICENSEE_FIELDS}|{_DOWNLOADED_BY}\s*{_QUOTE}[^\W_]"
    rf"|{_COPY_ISSUED_TO}\s*{_QUOTE}[^\W_]|{_BARE_LINE_START}issued\s+to\s*:\s*{_QUOTE}[^\W_]"
    rf"|\blicen[cs]ed\s+copy\s+for\s+{_QUOTE}[^\W_]|{_SOLE_USE_IS}")
_NAMED_BUYER = re.compile(_NAMED_BUYER_FORMS, re.I)
# A FREE or OPEN phrase, read only inside a marker's own CLAUSE (round 4): a
# marker that names no buyer and, in the same clause, "published free of
# charge" ("Single-user licence, published free of charge") says of the one
# copy it is about both that it is sold and that it is free. That is a
# licence conflict, held for an analyst. A marker that names its buyer or
# user refuses whatever the clause says (round 6, P-O5: "Prepared for the
# exclusive use of the Ministry of Industry and published free of charge",
# round 4's conflict, names its user).
# Read as F6 reads "free": never free TO an audience — "free of charge to
# members" is a members' copy. Not "open
# access" (round 5, N-H1's audit: no ruling named it), which round-3 H3 found
# is said of ports and data as readily as of a copy.
_FREE_PHRASE = re.compile(
    rf"\bfree\s+of\s+charge\b{_TO_AN_AUDIENCE}|\bfreely\s+available\b{_TO_AN_AUDIENCE}"
    rf"|\bfree\s+to\s+(?:download|read)\b{_TO_AN_AUDIENCE}"
    r"|\bcreative\s+commons\b|\bcc[\s-]?by\b|\bcc0\b"
    r"|\bopen\s+licen[cs]e\b", re.I)
# A SUBSCRIBER'S LINE is a licensed-copy marker (round 5, N-M2), refused
# whatever else the pages say: a sentence whose subject is this report or copy
# that ties it to an audience or a condition — a subscription, subscribers,
# members or a members' area, a purchaser, clients, customers, "your
# organisation", "your account", "as part of your", "subject to an active".
# "This report is free of charge as part of your Ferrum Pro subscription"
# read as the copy's open release, and the subscriber's copy was filed. Tied:
# the clause says the copy is available, free, provided, licensed, shared or
# the like, and names the audience after a preposition ("to", "for", "from",
# "within", "as part of"), so "This report is based on a survey of our
# members" ties it to no one. A free report's newsletter lines — "Subscribe
# to our newsletter", "subscribers to our mailing list" — are never one.
_COPY_SUBJECT = re.compile(
    r"\b(?:this|the|your)\s+(?:report|copy|publication|document|study|edition|work|pdf)\s+"
    r"(?:is|was|are|has|have|had|may|can|will|shall|must|remains|comes)\b", re.I)
_AUDIENCE = (r"(?:subscriptions?|subscribers?|members?(?:['’]s?)?(?:\s+area)?|membership"
             r"|purchasers?|clients?|customers?)")
_AUDIENCE_TIED = re.compile(
    r"\b(?:to|for|with|within|from|via|through|under|in|by|as|only|part\s+of)\s+"
    rf"(?:[\w'’-]+\s+){{0,4}}?{_AUDIENCE}(?![\w'’])", re.I)
_AUDIENCE_HELD = re.compile(
    r"\b(?:free|freely|available|accessible|access(?:ed)?|download(?:ed|able)?|provided"
    r"|supplied|distributed|issued|offered|licen[cs]ed|intended|reserved|restricted"
    r"|exclusive(?:ly)?|included|complimentary|shared|sent|granted|only)\b"
    r"|\b(?:prepared|produced|written|published)\s+for\b|\b(?:is|are)\s+for\b", re.I)
_AUDIENCE_CONDITION = re.compile(
    r"\bas\s+part\s+of\s+your\b"
    r"|\bsubject\s+to\s+(?:(?:an?|your|the\s+terms\s+of(?:\s+(?:an?|your))?)\s+)?"
    r"(?:active|valid|current|paid)\b"
    r"|\bsubject\s+to\s+(?:[\w'’-]+\s+){0,4}?(?:subscriptions?|membership|licen[cs]e\s+agreement"
    r"|account)\b", re.I)
_YOUR_ORGANISATION = re.compile(r"\byour\s+(?:organi[sz]ation|account)\b", re.I)
# A NAMED LICENCE GIVEN TO AN AUDIENCE (round 6, P-O5): "This report is
# released under CC BY-NC 4.0 to Ferrum Pro subscribers", "published under
# ... for members". The licence is the audience's, not the public's: a
# subscriber's line, refused. Read as the copy's own open release (E2), it
# filed the subscriber's copy.
_LICENCE_TO_AN_AUDIENCE = re.compile(
    r"\b(?:released|published|distributed|issued|made\s+available)\s+under\s+(?:\S+\s+){1,8}?"
    rf"(?:to|for)\s+(?:[\w'’-]+\s+){{0,4}}?{_AUDIENCE}(?![\w'’])", re.I)
# "MEMBERS" THAT ARE NO AUDIENCE (round 6, P-C2): the public, a development
# bank's or an agency's member countries, states, economies, governments and
# institutions, members and non-members alike, non-members, and all (its)
# members and the public. Read as an audience, "free to download for members
# of the public" and "available free of charge to all member countries" were
# subscribers' lines, and the free reports a clean page vouched for were
# refused as licensed copies.
# Each keeps its audience when what follows narrows it again, read in two
# steps (`_exclusions_out`):
#
#   ROUND 7'S WORDS, right after it (Q-C4): "only", "who / that hold, have,
#   pay, subscribe or are subscribed", "with a subscription or a
#   membership". Taken out whatever followed, "available free of charge to
#   member institutions only" named no audience, and the subscribers' copy
#   was filed on E1. Their outcome is round 7's: a subscriber's copy;
#
#   THE RESTRICTING WORDS read since, anywhere later in the same clause, a
#   comma ending nothing (round 8; round 9, T1 and T6): "only", "alone",
#   "exclusively", "solely"; "with", "holding" or "having" a subscription, a
#   membership, a licence, a login or an account; "subscribed", "subscribing",
#   "logged in", "registered" as a verb or before a reader it names; "in good
#   standing", "upon payment", an annual or a membership fee, "dues", "paying";
#   a subscription word after a colon or a dash on the line; "under their …
#   licence, subscription, membership or account"; and a relative clause
#   ("which", "who", "that" and a verb) that carries a subscription, payment,
#   licence, login, registration or membership word (`_RESTRICTING_WORD`). What
#   only these narrow is a licence CONFLICT, held, never a subscriber's copy:
#   read as one, "to all member countries, which use it to plan their budgets"
#   and "to members of the public who wish to obtain a copy" refused the free
#   reports a clean page links, and the startup sweep withdrew a reviewer's
#   approved report for the same words and walled its bytes for good. A
#   relative clause with none of the words narrows nothing, nor does a
#   negated word, nor "registered" before a noun it names no reader by
#   ("registered charities and schools": a list is not a clause).
#
#   The words of a sale and its buyers narrow too (round 10, W3): a
#   purchase, buying, a seat, clients, customers and a package. Read as no
#   restricting word, "member institutions which have purchased a Ferrum
#   Pro seat" and "members of the public, who are Ferrum Pro clients"
#   named no audience, and E1 filed the members' copy. "Account for" and
#   "pay (close, particular or special) attention" are no account and no
#   payment (W6): "member countries, which account for 80% of world output"
#   held a free report. Nor is an open licence E2 accepts a licence that
#   narrows (W6): "to member countries under a Creative Commons licence".
#
#   A NEGATION STANDS RIGHT BESIDE ITS WORD (round 10, W3): "no", "not",
#   "without" or "never" right before it, one of "a", "an", "any" or "the"
#   at most between; "or not", "not required", "not needed" or "optional"
#   right after it; or "whether or not they, you or it <word>" ("with no
#   login required", "registered or not", "with login optional"). Read
#   within three words, "member institutions, not individuals, subscribing
#   to Ferrum Pro" negated the subscription, and E1 filed the members' copy.
#
# THE PUBLIC ALONE IS EVERYONE: "only", "alone", "exclusively" or "solely"
# straight after "the public" or "the general public" narrows nothing, and
# "members of the public" is narrowed by none of the four anywhere in its
# clause. Read as narrowed, "free to download for members of the public
# only" refused a free report. Round 7's reading takes it in every phrasing;
# the restricting words read since only where "public" is in lower case
# after "the", "the general" or "members of the", and never when a
# restricting word follows later in the clause (round 10, W3): read as the
# public, "member institutions listed as Ferrum Public only" and "members
# and the public only after they subscribe" were everyone, and E1 filed the
# members' copy. What the exception no longer covers is held, never refused.
_EXCLUSIONS = re.compile(
    r"\bmembers\s+of\s+the\s+public\b"
    r"|\bmember\s+(?:countries|states|economies|governments|institutions)\b"
    r"|\bmembers\s+and\s+non-?members\b|\bnon-?members\b"
    r"|\ball\s+(?:its\s+)?members\s+and\s+the\s+public\b", re.I)
_ROUND_7_NARROWED = re.compile(r"\s+(?:only\b|(?:who|that)\s+(?:hold|have|pay|subscribe"
                               r"|are\s+subscribed)\b|with\s+an?\s+(?:subscription|membership)\b)",
                               re.I)
_NOT_A_VERB = (r"(?:the|a|an|this|that|these|those|its|their|our|your|his|her|my|it|they|we|you"
               r"|he|she|i|there|one|some|any|all|each|every|no|many|most|such|both|either"
               r"|neither|other|another)\b")
_RELATIVE = re.compile(r"\b(?:which|who|that)\s+(?!" + _NOT_A_VERB + r")(?=(?-i:[a-z]))", re.I)
_LIMITING = re.compile(r"\b(?:only|alone|exclusively|solely)\b", re.I)
_THE_PUBLIC_BEFORE = re.compile(r"\bpublic[\s,]*$", re.I)
_THE_PUBLIC_IN_LOWER_CASE = re.compile(r"\b(?:the\s+(?:general\s+)?|members\s+of\s+the\s+)"
                                       r"(?-i:public)[\s,]*$", re.I)
_REGISTRANTS = r"(?:users?|members?|subscribers?|readers?|customers?|clients?|accounts?)"
# "Register" as a verb, or before a reader it names within three words:
# never before any other noun ("registered charities", "registered office").
_REGISTERED = (r"\bregister(?:ed|s|ing)?\b(?=(?:\s+[\w'’-]+){0,2}\s+" + _REGISTRANTS + r"\b"
               r"|\s*(?:[^\w\s]|$)|\s+(?:with|to|for|on|at|in|by|as|under|through|via|online"
               r"|and|or|before|first|here|now)\b)")
# "Pay attention" and "account for" are neither a payment nor an account.
_NOT_PAYMENT = r"(?!\s+(?:(?:close|particular|special)\s+)?attention\b)"
_NOT_AN_ACCOUNT = r"(?!\s+for\b)"
# The verb only (round 11, Y7): after a determiner "account" is the noun,
# and "for" names what it is for. Read as the verb, "member institutions with
# an account for the Ferrum Pro portal" named no audience, and E1 filed the
# members' copy.
_DETERMINED = "".join(rf"(?<=\b{w}\s)|" for w in ("a", "an", "the", "one", "your", "our", "their",
                                                   "each", "every", "per"))[:-1]
_ACCOUNT_WORD = rf"(?:(?:{_DETERMINED})accounts?\b|accounts?\b{_NOT_AN_ACCOUNT})"
_RESTRICTING_WORD = re.compile(
    r"\b(?:subscri(?:be[sd]?|bing|bers?|ptions?)|pay(?:ing)?\b" + _NOT_PAYMENT
    + r"|pays|payments?|paid(?:[\s-]+up)?|fees?"
    r"|licen[cs](?:e[sd]?|ees?)|log(?:s|ged)?[\s-]?(?:in|on)s?|sign(?:s|ed)?[\s-]?in"
    r"|" + _ACCOUNT_WORD + r"|passwords?|memberships?|premium|in\s+good\s+standing"
    r"|purchas(?:e[sd]?|ing)|buy(?:s|ing)?|bought|seats?|clients?|customers?|package)\b"
    rf"|{_REGISTERED}", re.I)
_RESTRICTING_PHRASE = re.compile(
    r"\b(?:with|holding|having)\s+(?:[\w'’-]+\s+){0,4}?(?:subscriptions?|memberships?"
    r"|licen[cs]es?|log-?ins?|" + _ACCOUNT_WORD + r")\b"
    rf"|\bsubscribed\b|\bsubscribing\b|\blogged\s+in\b|{_REGISTERED}"
    r"|\bin\s+good\s+standing\b"
    r"|\b(?:upon|on|after|against|following|with|subject\s+to)\s+(?:(?:the|a|an|full|prior"
    r"|annual)\s+)*payment\b"
    r"|\b(?:annual|membership|member|subscription|licen[cs]e|access|joining|entry)\s+fees?\b"
    r"|\bdues\b|\bpaid[\s-]+up\b|\b(?:fee|dues)[\s-]+paying\b|\bpaying\b" + _NOT_PAYMENT +
    r"|[:–—][^\n:–—]*?\bsubscri(?:be[sd]?|bing|bers?|ptions?)\b"
    rf"|\bunder\s+(?!{_NAMED_OPEN_LICENCE})(?:their|a|an|the)\s+(?:[\w'’-]+\s+){{0,4}}?"
    r"(?:licen[cs]es?|subscriptions?|memberships?|" + _ACCOUNT_WORD + r")\b", re.I)
_NEGATION_BEFORE = re.compile(r"\b(?:no|not|without|never)\s+(?:(?:a|an|any|the)\s+)?$", re.I)
_WHETHER_OR_NOT = re.compile(r"\bwhether\s+or\s+not\s+(?:they|you|it)\s+$", re.I)
_NEGATED_AFTER = re.compile(r"[\s,]*(?:or\s+not|not\s+(?:required|needed)|optional)\b", re.I)
_WORDS = re.compile(r"[\w'’-]+")
_CLAUSE_STOPS = re.compile(r"[.;!?]")
_NEWSLETTER = re.compile(
    r"\b(?:subscribe|sign\s+up|subscribers?|subscriptions?)\s+(?:to|for)\s+(?:our|the)\s+"
    r"(?:[\w'’-]+\s+){0,2}?(?:newsletters?|mailing\s+lists?|e-?mail\s+(?:lists?|alerts?|updates?)"
    r"|alerts|updates|briefings?)\b"
    r"|\b(?:newsletter|mailing[\s-]+list|e-?mail)\s+(?:subscribers?|subscriptions?)\b", re.I)
# A clause's longest reach, past which a sentence is another one: a PDF's text
# wraps its lines, so a clause may run over a line, but not over a paragraph.
_AUDIENCE_CLAUSE_CHARS = 280
# A clause ends at a sentence's end or a semicolon: "Not for resale. Free to
# download from our website." is two statements, the free one with no
# subject (K-H3), and the marker stands. "CC BY 4.0" ends nothing.
_CLAUSE_END = re.compile(r"[.;!?](?=\s|$)")
# A SAMPLE of a paid report, said by the file itself anywhere in it (round 4,
# `sample_of_paid`): it calls itself a sample, a preview, an excerpt or a
# teaser, or points to buying the full report. What the confirmation already
# reads on the cover and the opening pages ends a report as not a full one
# (`confirm._full_check`), which files nothing and holds nothing; this reads
# the rest of the file, where a teaser's last page says where the full report
# is sold, and holds it for an analyst.
_SAMPLE_OF_PAID = re.compile(
    _INDUSTRY_TEASER_BODY.pattern
    + r"|\bthis\s+(?:is\s+(?:a|an)\s+)?(?:free\s+)?(?:sample|preview|excerpt|extract|teaser)\b"
    r"|\b(?:sample|preview|excerpt|teaser)\s+(?:edition|version|copy|chapters?|pages?)\b"
    r"|\b(?:full|complete)\s+(?:report|study|version)\s+(?:is\s+)?(?:only\s+)?available\s+"
    r"(?:to|for|on)\s+(?:paying\s+)?(?:subscribers|members|clients|purchase|request)\b"
    r"|\bto\s+(?:purchase|buy|order)\s+the\s+(?:full|complete)\s+(?:report|study)\b", re.I)
# DOUBT on a page (round 4): what does not make a page a wall, but keeps it
# from vouching for a free release (E1) and holds the report it stands in
# front of for an analyst (`doubt_on_page`).
#
# FURNITURE IS NOT A DOUBT (round 5, N-H7). Read as doubts, a footer's
# newsletter form, "Enter your email to receive our briefing", a "Client
# access" or "Cart (0)" link, "research for clients", a "/sectors/payments"
# link, "Download the table of contents" and "An excerpt from the report
# appeared in the Gulf Times" held three free reports in four. What is left:
#
# GETTING THE REPORT, as a gate or a request for it names its object.
_GET_THE_REPORT = (r"(?:(?:the|this|our|a|your)\s+(?:free\s+)?(?:full\s+)?"
                   r"(?:report|study|publication|pdf|copy|document)\b)")
# The WORDING of a doubt, wherever the page says it: a copy, access or the
# report to be requested; a form to fill in, or an email to give, to download
# or to get the report; and access for members or subscribers (round 5,
# N-M3: "available to our members", "members can download", "subscription
# required", "member access", "log in to read"). ("Members only" and
# "subscribers only" are walls already, and a wall beats a doubt.)
_DOUBT_WORDING = re.compile(
    r"\brequest\s+(?:a\s+(?:free\s+)?copy|access|the\s+(?:full\s+)?report)\b"
    r"|\b(?:fill\s+(?:in|out)|complete|submit)\s+(?:the|this|our|a)\s+(?:short\s+)?form\b"
    rf"[^.\n]{{0,40}}?\bto\s+(?:download\b|(?:receive|get|access|read|view)\s+{_GET_THE_REPORT})"
    r"|\b(?:enter|provide|leave|share)\s+your\s+(?:details|e-?mail(?:\s+address)?|information"
    rf"|name)\b[^.\n]{{0,40}}?\bto\s+(?:download\b|(?:receive|get|access|read|view)\s+"
    rf"{_GET_THE_REPORT})"
    r"|\b(?:members|subscribers)[\s-]+only\b|\bfor\s+members\s+only\b"
    r"|\bavailable\s+(?:only\s+)?(?:to|for)\s+(?:our\s+)?(?:paying\s+)?(?:members|subscribers)\b"
    r"|\b(?:members|subscribers)\s+(?:can|may)\s+(?:download|access|read|view)\b"
    r"|\bsubscription\s+(?:is\s+)?required\b|\bmembers?['’]?\s+access\b"
    r"|\b(?:log\s?in|sign\s?in)\s+to\s+(?:access|download|read|view)\b"
    # round 6, P-O2: the members' wording round 5 did not know, each a clean
    # page linking its full file openly (E1) and filed — an account to log
    # into, create or join within eight words of what it lets you do;
    # exclusivity to subscribers, members or clients by name; a members'
    # label over the download; and a price given only on asking
    r"|\b(?:log\s?in|sign\s?in|create\s+an\s+account|register|join)\b"
    r"(?:\s+\S+){0,8}?\s+to\s+(?:download|access|read|view)\b"
    r"|\bexclusive(?:ly)?\s+(?:to|for)\s+(?:[\w'’-]+\s+){0,4}?(?:subscribers|members|clients)\b"
    r"|\b(?:members|subscribers)\s*:\s*(?:download|access)\b"
    r"|\bcontact\s+us\s+for\s+(?:pricing|prices?)\b|\brequest\s+a\s+quote\b", re.I)
# THE PLAIN WORDS OF A SALE (round 9, T4), with no amount beside them —
# buying, ordering or purchasing the report, a copy or the PDF; asking sales
# to buy it; becoming a subscriber, a client or a customer to read it;
# signing up to download it; the full report available to members. Read as
# nothing, "Buy the report", "Order your copy … today" and "Contact us to buy
# the report" left a selling page clean, so E1 for the report it links. A
# doubt, never a wall: the wall forms (`_PAYWALL`) are unchanged
# (`_plain_sale`).
#
# Up to THREE MORE WORDS between the verb's phrase and its object or its
# purpose clause, and three more forms: "included in your … subscription,
# membership or plan", "buy access to" and "reserved for members,
# subscribers, clients or customers" (round 10, W5). Matched word for word,
# "Become a Ferrum Pro member to read the full report", "Subscribe today to
# read the full report" and "The full report is included in your Ferrum Pro
# subscription" left the selling page E1. Before an object no preposition or
# conjunction is one of the three: "In order to report emissions" orders
# no report.
#
# NEITHER A PRINT COPY NOR A FREE ONE (round 10, W5): a print, printed,
# hard, paper or bound copy as the object, in a sentence that names no
# digital one, is no doubt — selling paper ties no PDF to a sale, and "Order
# a print copy" held a development bank's free report — nor is a match in a
# sentence that says the copy is free ("free of charge", "at no cost", "at
# no charge", "for free", "without charge", or "free" right before the
# object: "Order your free copy"). "Free shipping" frees nothing. "Get your
# copy (now)" is too common on free pages to read. Since round 11 the free
# phrase counts only in the match's own clause and for everyone (Y3; its
# clause and audience widened in round 12, G3), and a print copy named
# through the gap words is no doubt (Y10) unless its sentence names a
# digital copy it does not say is free (round 12, G2).
_GAP_WORD = r"[\w'’-]+\s+"
_OBJECT_GAP = (r"(?:(?!(?:to|of|for|in|on|at|by|from|with|and|or|than|as|is|are|was|were)\b)"
               rf"{_GAP_WORD}){{0,3}}?")
_PLAIN_SALE = re.compile(
    rf"\b(?:buy|order|purchase)\s+(?:now\s+)?(?P<gap>{_OBJECT_GAP})"
    r"(?P<object>report|pdf|cop(?:y|ies)|study|edition|publication|e-?book|print\s+copy)\b"
    rf"|\bcontact\s+(?:us|sales|our\s+sales\s+team)\s+(?:{_GAP_WORD}){{0,3}}?to\s+"
    r"(?P<verb>buy|purchase|order|access|obtain)\b"
    rf"|\bbecome\s+an?\s+(?:{_GAP_WORD}){{0,3}}?(?:subscriber|member|client|customer)\s+"
    rf"(?:{_GAP_WORD}){{0,3}}?to\s+(?:access|read|download|view|get)\b"
    rf"|\b(?:sign[\s-]?up|register|log\s?in|subscribe)\s+(?:{_GAP_WORD}){{0,3}}?to\s+"
    r"(?:download|access|read|view|get)\s+the\s+(?:full\s+)?(?:report|study|pdf)\b"
    r"|\b(?:the\s+)?(?:full\s+)?(?:report|study)\s+(?:is\s+)?available\s+(?:only\s+)?to\s+"
    r"(?:[\w'’-]+\s+){0,5}?(?:members|subscribers|clients|customers)\b"
    rf"|\bincluded\s+in\s+your\s+(?:{_GAP_WORD}){{0,3}}?(?:subscription|membership|plan)\b"
    r"|\bbuy\s+access\s+to\b"
    r"|\breserved\s+for\s+(?:our\s+)?(?:members|subscribers|clients|customers)\b", re.I)
_PRINT_WORD = re.compile(r"\b(?:print|printed|hard|paper|bound)\b", re.I)
_SOLD_ON_PAPER = re.compile(rf"\s+{_OBJECT_GAP}cop(?:y|ies)\b", re.I)
_FREE_OF_CHARGE = re.compile(r"\bfree\s+of\s+charge\b|\bat\s+no\s+(?:cost|charge)\b|\bfor\s+free\b"
                             r"|\bwithout\s+charge\b", re.I)
# A FREE PHRASE FREES ONLY ITS OWN CLAUSE, AND ONLY FOR EVERYONE (round 11,
# Y3): it cancels T4's doubt only with no comma, semicolon, colon, dash or
# "or" between it and the match, and only where no audience follows it, as
# F6 reads "free" on the file (`_TO_AN_AUDIENCE`). Read anywhere in the
# sentence, "Buy the report, or download the executive summary for free"
# and "Purchase a copy, free of charge to subscribers" left the selling page
# clean, and E1 filed the sold report.
# "And", "with", "plus" and a bracket break the clause too, and a condition
# after the phrase ("if", "as", "when", "once", "provided", "subject to",
# "upon", "after", "while") is an audience (round 12, G3): read as one
# clause, "Purchase the report and receive the data annex free of charge",
# "Buy the report (summary free of charge)" and "Buy the report free of
# charge if you subscribe to Ferrum Pro" left the selling page clean, and
# E1 filed the sold report. T4's reading only: the file's own free phrases
# (`_FREE_COPY`, `_FREE_PHRASE`) keep F6's audience.
_TO_AN_AUDIENCE_OR_CONDITION = (
    r"(?!\s+(?:to|for|with|only|by|on|if|as|when|once|provided|subject\s+to|upon|after"
    rf"|while)\b(?!\s+{_WHOLE_PUBLIC}))")
_FREE_TO_ALL = re.compile(rf"(?:{_FREE_OF_CHARGE.pattern}){_TO_AN_AUDIENCE_OR_CONDITION}", re.I)
# "Free" right before a digital copy names it free: "the free PDF" (G2).
_FREE_RIGHT_BEFORE = re.compile(r"\bfree[ \t]+$", re.I)
_CLAUSE_BREAK = re.compile(r"[,;:–—()\[\]]|\s-\s|\b(?:or|and|with|plus)\b", re.I)
# A premium title's free phrase (G8): W5.4's, and the file's own "free to
# download", "freely available" and "free" ending its clause, read with G3's
# audience.
_TITLE_FREE = re.compile(
    rf"(?:{_FREE_OF_CHARGE.pattern}|\bfree\s+to\s+(?:download|read)\b|\bfreely\s+available\b"
    rf"|\bfree{_CLAUSE_STOP}){_TO_AN_AUDIENCE_OR_CONDITION}", re.I)
# MEMBERS AND THE PUBLIC together (round 6, C5): "available to members and
# the public free of charge" restricts nothing, and read as "available to
# members" it walled the free report a chamber publishes for everyone. Read
# as the public before a page's members' forms are.
# Not when "the public" is a sector's, a service's, an authority's or a body's,
# nor when round 7's subscription words follow it (Q-C4): "available
# exclusively to members and the public sector" and "… the public who
# subscribe" are a members' page, and read as the public they walled nothing.
# Narrowed only by the restricting words read since (round 8; round 9, T1),
# as for P-C2's exclusions, it is a DOUBT, never a wall: walled, "Available
# to members and the public, who can download it below" refused a free
# report and withdrew it filed. A page's clause ends at its block's end too.
# A BODY'S NAME NEEDS A BODY'S NOUN (round 12, G5): "Public" in title case
# names a body only when up to three capitalised words follow it, the last
# a body's noun ("the Public Relations Society", "the Public Investment
# Fund"). Read as a body before any capitalised word, title-case "Members of
# the Public Worldwide" and "… Online" REFUSED free reports, and a refresh
# withdrew an approved one. The same test reads C5's "members and the
# public": "members and the Public Investment Fund" is no public, and the
# members' wall stands.
_BODY_NOUN = (r"(?:Society|Association|Fund|Committee|Authority|Commission|Council|Board"
              r"|Institute|Institution|Agency|Corporation|Company|Union|Federation|Foundation"
              r"|Trust|Bank|Group|Forum|Chamber|League|Network|Office|Department|Ministry|Body"
              r"|Utility|Utilities)")
_BODYS_NAME = (r"(?-i:Public(?:[ \t]+[A-Z][\w'’&-]*){0,2}?[ \t]+"
               rf"{_BODY_NOUN})(?![\w'’&-])")
_PUBLIC_MEMBERS = re.compile(
    rf"\b(?:all\s+(?:its\s+)?)?members\s+and\s+(?:to\s+)?the\s+(?!{_BODYS_NAME})public\b"
    r"(?!\s+(?:sector|service|authorities|bodies)\b)", re.I)
_ROUND_7_PUBLIC_NARROWED = re.compile(r"\s+(?:who|that)\s+(?:hold|have|pay|subscribe"
                                      r"|are\s+subscribed)\b", re.I)
# P-C2'S EXCLUSIONS ON THE PAGE (round 10, W2): "members of the public",
# "members and non-members", member countries, states and the rest, read by
# the file's own two steps (`_round_7_narrowed`, `_narrowed`). Read on the
# file only, a free page's "The full report is available to members of the
# public free of charge" was `_PAYWALL`'s "available to members", a wall:
# the free report was REFUSED, and a refresh withdrew one a reviewer had
# approved. C5 reads "members and the public" itself, and a public sector's,
# a service's, an authority's or a body's members stay members here as they
# do there.
#
# A BODY'S NAME IS NO PUBLIC, AND SALE TERMS NARROW (round 11, Y4): "Public"
# in title case before a body's name (`_BODYS_NAME`, round 12, G5) names a
# body ("members of the Public Relations Society", "the Public Accounts
# Committee"), and is no exclusion, so the members' wall stands; and a
# sale term after the exclusion in its block ("for a fee", "by
# subscription", "on purchase", "at a cost", "via the shop", "at member
# rates"), or "paying" or "paid" right before it, narrows it the loose way:
# a doubt, never a wall. Read as the public, each left a selling page clean,
# and E1 filed the members' report.
_PAGE_EXCLUSIONS = re.compile(
    rf"\bmembers\s+of\s+the\s+(?!{_BODYS_NAME})public\b"
    r"(?!\s+(?:sector|service|authorities|bodies)\b)"
    r"|\bmember\s+(?:countries|states|economies|governments|institutions)\b"
    r"|\bmembers\s+and\s+non-?members\b|\bnon-?members\b", re.I)
# A SALE TERM NARROWS ONLY AS AN ACCESS'S TERM (round 12, G4): within three
# words after "for", "at", "by", "on", "upon", "via", "through", "against"
# or "with" ("for a small charge", "at a price", "on purchase"), never with
# "of" after it, or in a fixed form ("pricing on request", "price on
# application", "paying members"). Read anywhere in the block, "It is
# available to members of the public and covers rates, costs and fees" and
# "… to members and non-members on the costs of steel" held free reports for
# their topic's words. Price, pricing and charge are terms too: left out,
# "available to members and non-members at a price" was the public, and E1
# filed the members' report.
_SALE_TERM = re.compile(
    r"\b(?:purchas(?:e[sd]?|ing)|buy(?:s|ing)?|bought|seats?|clients?|customers?|packages?"
    r"|fees?|costs?|rates?|paying|paid|subscriptions?|shops?"
    r"|prices?|priced|pricing|charges?|charged|chargeable)\b", re.I)
_PAID_BEFORE = re.compile(r"\b(?:paying|paid(?:[\s-]+up)?|fee[\s-]paying)\s+$", re.I)
_ACCESS_PREPOSITION = re.compile(
    r"\b(?:for|at|by|on|upon|via|through|against|with)\s+(?:[\w'’-]+\s+){0,2}$", re.I)
_OF_AFTER = re.compile(r"\s+of\b", re.I)
_FIXED_SALE_TERM = re.compile(
    r"\bpricing\s+on\s+request\b|\bprices?\s+on\s+application\b"
    r"|\b(?:paying|paid|fee[\s-]paying)\s+(?:members|subscribers)\b", re.I)
_BLOCK_STOPS = re.compile(r"[.;!?\n]")
# An OFFER of a sample, a preview or an excerpt, read only on what a link or
# a button says (N-H7): "Download a free sample", "Request a sample", "Sample
# pages", "Preview the report". Said in a sentence, it is narrative — "An
# excerpt from the report appeared in the Gulf Times" offers nothing — and a
# report's table of contents is no sample of it.
_OFFER = re.compile(
    r"\b(?:download|request|get|view|read|see|access|order)\s+(?:a\s+|an\s+|the\s+|our\s+)?"
    r"(?:free\s+)?(?:sample|preview|excerpt|extract)s?\b"
    r"|\bfree\s+(?:sample|preview|excerpt|extract)s?\b"
    r"|\b(?:sample|preview)\s+(?:pages?|chapters?|copy|report|pdf|edition|version)\b"
    r"|\bpreview\s+(?:the|this|our)\s+(?:full\s+)?report\b"
    r"|\b(?:excerpt|extract)\s+(?:from|of)\s+(?:the|this|our)\s+(?:full\s+)?report\b", re.I)
# The words a SHOP heads its pages with (round 4, F3), dropped from a selling
# page's own title stems before it is read as naming another report: "Choose
# your licence", "Buy Industry Reports Online" and "Add to your basket" name
# no report, and read as "a different report" they let the page selling this
# one by name in its text cover nothing.
SHOP_WORDS = frozenset({"choose", "select", "your", "licence", "license", "buy", "basket", "cart",
                        "add", "order", "online", "shop", "store", "checkout", "pricing", "price",
                        "purchase", "report", "reports", "research", "industry", "market",
                        "download"})

# ------------------------------------------------------------ storage

def library_dir(settings) -> Path:
    """Where the library keeps each report's bytes once, named by sha256: the
    retrieval service's own storage under data_dir, not the document service's.
    Each case's copy is the document service's, under that case's retention."""
    return Path(settings.data_dir) / "retrieval" / "library"


def _blob_path(settings, sha256: str, filename: str) -> Path:
    ext = PurePosixPath(filename or "").suffix.lower()
    if not re.fullmatch(r"[0-9a-f]{64}", sha256 or ""):
        raise ValueError("a library file is named by its sha256")
    return library_dir(settings) / f"{sha256}{ext if ext in _REPORT_EXTENSIONS else '.bin'}"


def store_report(settings, sha256: str, filename: str, content: bytes) -> None:
    """Keep the bytes once. Written to a temporary name and renamed, so a
    crash part-way leaves no half file under the name the next filing reads."""
    path = _blob_path(settings, sha256, filename)
    if path.exists():
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}")
    temporary.write_bytes(content)
    os.replace(temporary, path)


def read_report(settings, sha256: str, filename: str) -> bytes | None:
    try:
        content = _blob_path(settings, sha256, filename).read_bytes()
    except (OSError, ValueError):
        return None
    # what was stored is what is filed: a file that no longer hashes to its
    # name is not that report, whatever happened to it on disk
    return content if E._sha(content) == sha256 else None


# ------------------------------------------------------------ pure helpers

def title_stem(title: str) -> str:
    """A title with its years, numbers and edition words removed: what makes
    "Global Steel Outlook 2026" a newer edition of "Global Steel Outlook 2025"
    and not of the same publisher's "Steel Price Monitor 2025"."""
    return title_stem_words(title)[:300]


_STEM_DROP = frozenset({"edition", "update", "updated", "issue", "volume", "vol", "q1", "q2", "q3",
                        "q4", "h1", "h2", "january", "february", "march", "april", "may", "june",
                        "july", "august", "september", "october", "november", "december"})


class _OfferedLinks(HTMLParser):
    """The document links a VISITOR is offered, with their text: anchors no
    ancestor hides (the fetcher's own rule, `fetcher._hides`). A link the page
    hides from the people reading it is not one it offers them."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.stack: list[tuple[str, bool]] = []
        self.links: list[tuple[str, str]] = []
        self._open: tuple[str, list[str]] | None = None

    def handle_starttag(self, tag, attrs):
        attributes = {k.lower(): v for k, v in attrs}
        hidden = (bool(self.stack) and self.stack[-1][1]) or _hides(tag, attributes)
        if tag == "a":
            self._close()
            if not hidden and attributes.get("href"):
                self._open = (attributes["href"], [attributes.get("title") or ""])
        if tag not in _VOID:
            self.stack.append((tag, hidden))

    def handle_endtag(self, tag):
        if tag == "a":
            self._close()
        for index in range(len(self.stack) - 1, -1, -1):
            if self.stack[index][0] == tag:
                del self.stack[index:]
                return

    def handle_data(self, data):
        if self._open is not None:
            self._open[1].append(data)

    def _close(self):
        if self._open is not None:
            href, text = self._open
            self.links.append((href, " ".join(" ".join(text).split())))
        self._open = None


def report_link(html: str, base_url: str, site_key: str, keywords: list[str]) -> str | None:
    """The ONE report a landing page offers (R5): a visible link to a report
    file on the publisher's own registrable domain, the one whose text and
    address read most like the report, newest year first. None when there is
    none: following anything else would be a crawl of somebody's site."""
    parser = _OfferedLinks()
    try:
        parser.feed(html or "")
        parser.close()
    except Exception:  # malformed markup: what was parsed
        pass
    parser._close()
    scored: list[tuple[int, int, int, str]] = []
    for index, (href, text) in enumerate(parser.links):
        href = href.strip()
        if href.startswith(("#", "javascript:", "mailto:", "tel:")):
            continue
        absolute = urljoin(base_url, href).split("#", 1)[0]
        try:
            parts = urlsplit(absolute)
        except ValueError:
            continue
        if parts.scheme not in ("http", "https"):
            continue
        if not unquote(parts.path).lower().endswith(_REPORT_EXTENSIONS):
            continue
        if C.registrable_domain(E._host(absolute)) != site_key:
            continue
        label = f"{text} {unquote(parts.path)}".lower()
        words = len(_REPORT_WORDS.findall(label)) + sum(2 for k in keywords if k in label)
        years = [int(y) for y in _YEAR.findall(label)]
        scored.append((-words, -(max(years) if years else 0), index, absolute))
    return sorted(scored)[0][3] if scored else None


class _SaleSignals(HTMLParser):
    """What a page says beyond its rendered text (round 4, F8): the words of
    its buttons, inputs, links and images' attributes (`value`,
    `aria-label`, `title`, `alt`) and of its SVG `<text>`; the addresses its
    frames load and its forms send to; and whether a form asks for an email
    address before a download. Read as text alone, `<input value="Add to
    cart">`, a checkout in an iframe and a "Buy now" drawn in SVG sold
    nothing, and the page was no wall."""

    _ATTRIBUTES = ("value", "aria-label", "title", "alt")
    _LABELLED = frozenset({"button", "input", "a", "img", "area"})
    _HEADINGS = frozenset({"h1", "h2", "h3", "h4", "h5", "h6"})
    _SECTIONING = frozenset({"section", "article", "aside", "nav", "header", "footer", "main"})

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.words: list[str] = []
        self.frames: list[str] = []
        self.actions: list[str] = []
        # every link's address, and the text of every link and button —
        # what a page OFFERS by name (round 5, N-H7)
        self.hrefs: list[str] = []
        self.controls: list[str] = []
        self.gated_forms = 0
        self._svg = 0
        self._form: dict | None = None
        self._control: list[str] | None = None
        self._heading: list[str] | None = None
        # every open element, with the last heading closed inside it, and
        # the last heading closed anywhere on the page
        self._containers: list[list[str]] = []
        self._last_heading = ""

    def handle_starttag(self, tag, attrs):
        attributes = {k.lower(): (v or "") for k, v in attrs}
        if tag == "svg":
            self._svg += 1
        if tag in self._HEADINGS:
            self._heading = []
        if tag in ("a", "button"):
            self._close_control()
            self._control = []
            if tag == "a" and attributes.get("href"):
                self.hrefs.append(attributes["href"])
        if tag in self._LABELLED and (attributes.get("type") or "").lower() != "hidden":
            for name in self._ATTRIBUTES:
                if attributes.get(name, "").strip():
                    self.words.append(attributes[name])
                    if self._form is not None:
                        self._form["labels"].append(attributes[name])
                    if self._control is not None:
                        self._control.append(attributes[name])
                    elif tag == "input" and name == "value" and \
                            (attributes.get("type") or "").lower() in ("submit", "button"):
                        self.controls.append(attributes[name])
        if tag in ("iframe", "frame") and attributes.get("src"):
            self.frames.append(attributes["src"])
        if tag == "form":
            # A heading that labels the form is read with its own labels:
            # "Get the report" over a bare email field gates the report.
            self._form = {"email": False, "labels": [self._form_heading()]}
            if attributes.get("action"):
                self.actions.append(attributes["action"])
        if tag not in _VOID:
            self._containers.append([tag, ""])
        if self._form is not None and tag == "input":
            kind = (attributes.get("type") or "").lower()
            if kind == "email" or "mail" in (attributes.get("name") or "").lower():
                self._form["email"] = True

    def handle_endtag(self, tag):
        if tag == "svg":
            self._svg = max(0, self._svg - 1)
        heading = None
        if tag in self._HEADINGS and self._heading is not None:
            heading = " ".join(" ".join(self._heading).split())
            self._heading = None
        for index in range(len(self._containers) - 1, -1, -1):
            if self._containers[index][0] == tag:
                del self._containers[index:]
                break
        if heading is not None:
            self._last_heading = heading
            for element in self._containers:
                element[1] = heading
        if tag in ("a", "button"):
            self._close_control()
        if tag == "form" and self._form is not None:
            if self._form["email"] and _GATE_LABEL.search(" ".join(self._form["labels"])):
                self.gated_forms += 1
            self._form = None

    def handle_data(self, data):
        if self._svg and data.strip():
            self.words.append(data)
        if self._form is not None and data.strip():
            self._form["labels"].append(data)
        if self._control is not None and data.strip():
            self._control.append(data)
        if self._heading is not None and data.strip():
            self._heading.append(data)

    def close(self):
        super().close()
        self._close_control()

    def _form_heading(self) -> str:
        """The heading that labels a form (round 7, Q-O5): up from the form
        through its ancestors, the last heading inside the nearest one that
        holds one before the form, stopping after the first sectioning
        element. Read from the form's parent alone, an email gate in a
        wrapper inside the section headed "Download the full report" had no
        label, and the page was E1. A walk that reaches the body with no
        sectioning element on the way takes the last heading before the
        form, in document order (round 8): never reading the body's
        headings, an email gate straight under <body> below "Get the full
        report" had no label, and the page was E1. A sectioning element is
        still the stop (round 6, P-C3): read past it, a footer's newsletter
        box after the page's own "Download the report" was a download gate,
        and the free report was held."""
        for tag, heading in reversed(self._containers):
            if tag in ("body", "html"):
                return self._last_heading
            if heading:
                return heading
            if tag in self._SECTIONING:
                return ""
        # no <body> in the markup: the walk ran out where the body would be
        return self._last_heading

    def _close_control(self):
        if self._control is not None:
            text = " ".join(" ".join(self._control).split())
            if text:
                self.controls.append(text)
        self._control = None


# A DOWNLOAD GATE (round 5, N-H7): a form that asks for an email address and
# whose label, submit text or nearest heading names getting the report —
# "Download", "Get the report", "Receive the report", "Send me the report".
# A footer's "Sign up to receive our latest research", "Subscribe" or
# "Contact us" form gates nothing: read by a bare "receive", every
# publisher's newsletter sign-up held the free report above it.
_GATE_LABEL = re.compile(
    r"\bdownload\b"
    rf"|\b(?:get|access|receive|request)\s+{_GET_THE_REPORT}"
    rf"|\bsend\s+me\s+{_GET_THE_REPORT}", re.I)


def _sale_signals(html: str) -> _SaleSignals:
    parser = _SaleSignals()
    try:
        parser.feed(html or "")
        parser.close()
    except Exception:  # malformed markup: what was parsed
        pass
    return parser


def _sale_text(html: str, signals: _SaleSignals | None = None) -> str:
    """A page's text as the sale reader reads it (F8): its rendered text, then
    its attribute and SVG words, each on a line of its own."""
    signals = signals or _sale_signals(html)
    return "\n".join([html_to_text(html or ""), *(" ".join(w.split()) for w in signals.words)])


def _till(url: str, page_url: str = "") -> bool:
    """An address made of a till's words — a cart, a basket, a checkout, a
    payment, a purchase, "buy" — in its host or its path."""
    try:
        parts = urlsplit(urljoin(page_url, (url or "").strip()))
    except ValueError:
        return False
    words = set(re.split(r"[^a-z0-9]+", f"{parts.hostname or ''} {unquote(parts.path)}".lower()))
    return bool(words & _TILL_WORDS)


def _amount_text(html: str, signals: _SaleSignals) -> str:
    """A page's text as the amount reader reads it (round 7, Q-O1): the sale
    reader's, with a button's ends kept (`_AMOUNT_BLOCKS`), so no window runs
    from an amount into the button beside it. The text every other reader
    sees is unchanged."""
    return "\n".join([html_to_text(html or "", blocks=_AMOUNT_BLOCKS),
                      *(" ".join(w.split()) for w in signals.words)])


@dataclass
class _Amount:
    """One currency amount and its windows: the words of its own sentence
    before it and after it (`_window`), and its line up to it."""
    text: str
    start: int
    end: int
    begin: int
    stop: int
    line_start: int

    @property
    def amount(self) -> str:
        return self.text[self.start:self.end]

    @property
    def before(self) -> str:
        return self.text[self.begin:self.start]

    @property
    def after(self) -> str:
        return self.text[self.end:self.stop]

    @property
    def sentence(self) -> str:
        return self.text[self.begin:self.stop]


def _window(text: str, start: int, end: int) -> _Amount:
    """An amount's own sentence, on its own line (a block's end is a line's
    end), from the last sentence end before it to the first after it — and
    on, forward only, into a next sentence of the line that asks to buy:
    "USD 4,950. Buy the report"."""
    line_start = text.rfind("\n", 0, start) + 1
    ends = [m.end() for m in _SENTENCE_END.finditer(text, line_start, start)]
    begin = ends[-1] if ends else line_start
    found = _SENTENCE_END.search(text, end)
    stop = found.start() if found else len(text)
    if found is not None and text[found.start()] != "\n" and _BUY_NEXT.match(text, found.end()):
        following = _SENTENCE_END.search(text, found.end())
        stop = following.start() if following else len(text)
    return _Amount(text, start, end, begin, stop, line_start)


def _zero(amount: str) -> bool:
    digits = re.sub(r"\D", "", amount)
    return bool(digits) and not digits.strip("0")


def _head_label(found: _Amount) -> bool:
    """Rule 2b: a singular price label put to the amount, heading its line,
    its cell or its sentence (`_LABEL_HEAD`)."""
    label = _PRICE_LABEL.search(found.before)
    if not label:
        return False
    head = found.before[:label.start()].rsplit("|", 1)[-1]
    return bool(_LABEL_HEAD.match(head))


def _near(found: _Amount) -> tuple[str, str]:
    """The three words before the amount and the three after it, in its
    window; a download link after it taken out, since it sells nothing."""
    before = found.before
    starts = [m.start() for m in re.finditer(r"\S*\w\S*", before)]
    near_before = before[starts[-_SALE_WORDS_NEAR]:] if len(starts) >= _SALE_WORDS_NEAR else before
    after = _DOWNLOAD_LINK.sub(" ", found.after)
    ends = [m.end() for m in re.finditer(r"\S*\w\S*", after)]
    near_after = after[:ends[_SALE_WORDS_NEAR - 1]] if len(ends) >= _SALE_WORDS_NEAR else after
    return near_before, near_after


def _amounts(text: str) -> tuple[str | None, str | None]:
    """Every currency amount on a page's text, read by the rules (round 7,
    Q-O1 and Q-C1; round 8): the first STRONG SALE, quoted with the words
    that sell it (a wall), and the first amount the reader cannot place,
    quoted in its sentence (a doubt); None for each when there is none. A
    figure counted in a market's units, and a zero no form puts on sale, are
    neither. A guarded token (round 12, G1: a code before one or two
    digits, a currency word before one or two digits or a year, "RO" before
    a postcode) is read only by `_guarded_sale`; every other code or
    currency word before a number is an amount here, as "USD" is. An
    IMF-list code before a space and three digits is one amount (Y1)."""
    text = text or ""
    sale = doubt = None
    for match in _AMOUNT.finditer(text):
        one = _window(text, match.start(), match.end())
        # 1: counted in a market's units, read first
        if _COUNTED.match(text, one.end):
            continue
        # the IMF list's codes beside a bare small number (round 10, W1):
        # fused to it, no amount ("NIS2"); spaced, a doubt at most, so the
        # octane in "The price of RON 95 petrol" never walls a free report
        if _WORD_CODE_FUSED.fullmatch(one.amount):
            continue
        # a space and three digits after it make one amount, "SEK 49 500",
        # read by rules 1 and 2 as round 9 read it (round 11, Y1)
        if _WORD_CODE_BESIDE.fullmatch(one.amount) and not _SPACE_THOUSANDS.match(text, one.end):
            if doubt is None:
                doubt = " ".join(f"{one.before}{one.amount}".split()[-8:])
            continue
        # 2: a strong sale; a zero it puts on sale is a doubt, as is a zero
        # any price label is put to ("Member price: USD 0.00"), and a zero
        # nothing puts on sale is nothing ("Cart £0.00")
        sold = _strong_sale(one)
        if _zero(one.amount):
            if sold is None and not _PRICE_LABEL.search(one.before) and _shop_furniture(one):
                continue
        elif sold is not None:
            if not _print_copy_alone(one):
                sale = sold
                break
        # 3: any other amount, a doubt
        if doubt is None:
            doubt = " ".join(f"{one.before}{one.amount}".split()[-8:])
    if sale is None:
        # a guarded token (round 12, G1): a code before a small number is a
        # price where a strict sale form is put to it and a doubt anywhere
        # else; a currency word or a postcode is a doubt where any form or
        # sale word is put to it and nothing anywhere else — so "Price: KD
        # 75 per user" walls, "<dd>KD 75</dd>" is held, and "Euro 2024"
        # stays T9's no amount
        for match in _GUARDED_AMOUNT.finditer(text):
            one = _window(text, match.start(), match.end())
            if _COUNTED.match(text, one.end):
                continue
            read = _guarded_sale(one)
            if read is None:
                continue
            strength, sold = read
            if strength == "wall" and not _zero(one.amount) and not _print_copy_alone(one):
                sale = sold
                break
            if doubt is None:
                doubt = " ".join(f"{one.before}{one.amount}".split()[-8:])
    if sale is None and doubt is None:
        # a Gulf code with stops or a hyphen (round 12, G1): a doubt at most
        for match in _LOOSE_GULF_AMOUNT.finditer(text):
            one = _window(text, match.start(), match.end())
            if not _COUNTED.match(text, one.end):
                doubt = " ".join(f"{one.before}{one.amount}".split()[-8:])
                break
    return sale, doubt


def _print_copy_alone(found: _Amount) -> bool:
    """Does the amount's sentence sell only a print copy (Q-C1)?"""
    return bool(_PRINT_COPY.search(found.sentence)) and not _DIGITAL_COPY.search(found.sentence)


def _guarded_sale(found: _Amount) -> tuple[str, str] | None:
    """What a sale form makes of a guarded token (round 10, W1; round 11, Y1
    and Y2; round 12, G1): ("wall", quote) for a code before a small number
    (shape a) under a strict sale form (`_guarded_form`) or a next sentence
    that asks to buy; ("doubt", quote) under a form that only doubts it,
    for a sale word within three words in its own sentence, since the token
    may be no currency at all ("The Euro 2024 edition", "pay SR 50 a
    month"), or for a code before a small number that nothing puts on sale
    ("<dd>KD 75</dd>", "<p class=price>RM 95</p>"); None for none. A
    currency word or a postcode (shapes b and c) is never more than a
    doubt."""
    code = _GUARDED_CODE.fullmatch(found.amount) is not None
    strength, form = _guarded_form(found, code=code)
    if strength == "wall":
        return "wall", form
    near = _sale_near(found)
    if near is not None:
        end = _SENTENCE_END.search(found.text, found.end)
        own = _Amount(found.text, found.start, found.end, found.begin,
                      end.start() if end else len(found.text), found.line_start)
        if code and own.stop != found.stop and _sale_near(own) is None:
            # only the forward window's next sentence buys it: "KD 75. Buy your copy"
            return "wall", near
    if form is not None:
        return "doubt", form
    if near is not None:
        return "doubt", near
    if code:
        return "doubt", found.amount
    return None


def _guarded_form(found: _Amount, *, code: bool) -> tuple[str | None, str | None]:
    """Rules 2a to 2c for a guarded token (round 11, Y2; round 12, G1):
    ("wall", quote) for the first form that walls it, else ("doubt",
    quote) for the first that only doubts it, else (None, None). Only a
    code before a small number (`code`) is ever walled: by a sold-by word,
    a price label closed by ":" or "|" (`_label_closed`), the Licence
    heading, or "for" in a sentence with both a sale verb and a report
    noun. A label ending in "is", "at", "from" or "of", and "for" beside
    only one of the two, doubt it; every form doubts a currency word or a
    postcode."""
    doubt = None
    for kind, quote in _forms(found):
        if code and (kind in ("sold_by", "licence")
                     or (kind == "label" and _label_closed(found))
                     or (kind == "for_a_sale" and _REPORT_NOUN.search(found.sentence))):
            return "wall", quote
        doubt = doubt or quote
    return ("doubt", doubt) if doubt else (None, None)


def _label_closed(found: _Amount) -> bool:
    """Does the price label put to the amount end in ":" or "|" right
    before it ("Price: KD 75", "Price | KD 75")?"""
    label = _PRICE_LABEL.search(found.before)
    return bool(label) and label.group(0).rstrip()[-1:] in (":", "|")


def _shop_furniture(found: _Amount) -> bool:
    """Is a zero amount a shop's furniture (round 9, T7): on a line, or in a
    table's cell, that names a basket, a cart, a bag, a total or a checkout,
    on a line that names no price, member, subscriber or "on request"? Read
    as nothing wherever no sale form listed put it on sale, "Member price USD
    0" and "USD 0 for subscribers" left a members' page clean, so E1."""
    line_end = found.text.find("\n", found.end)
    line = found.text[found.line_start:line_end if line_end >= 0 else len(found.text)]
    at = found.start - found.line_start
    cell = line[line.rfind("|", 0, at) + 1:]
    cell = cell[:cell.find("|")] if "|" in cell else cell
    return bool(_TILL_LINE.search(cell)) and not _NOT_TILL_LINE.search(line)


def _strong_sale(found: _Amount) -> str | None:
    """Rule 2 for one amount: the words that put it on sale, quoted with it;
    None when none do."""
    return _sale_form(found) or _sale_near(found)


def _sale_form(found: _Amount) -> str | None:
    """Rules 2a to 2c: a sold-by word, a price label, "for" in a sentence
    that names the report or buys it, or a bare "Licence" heading the
    amount's line or cell; quoted with the amount."""
    return next((quote for _kind, quote in _forms(found)), None)


def _forms(found: _Amount) -> Iterator[tuple[str, str]]:
    """Each of rules 2a to 2c put to the amount, in their order, named —
    "sold_by", "label", "for_a_sale" (a sentence with a sale verb),
    "for_a_report" (one that only names the report) and "licence" — and
    quoted with the amount."""
    amount, before, after = found.amount, found.before, found.after
    by = _SOLD_BY_BEFORE.search(before)
    if by:
        yield "sold_by", " ".join(f"{before[by.start():]}{amount}".split())
    by = _SOLD_BY_AFTER.match(after)
    if by:
        yield "sold_by", " ".join(f"{amount}{after[:by.end()]}".split())
    if _head_label(found):
        yield "label", " ".join([*before.split()[-3:], amount])
    if _FOR_AMOUNT.search(before):
        if _SALE_VERB.search(found.sentence):
            yield "for_a_sale", " ".join([*before.split()[-4:], amount])
        elif _REPORT_NOUN.search(found.sentence):
            yield "for_a_report", " ".join([*before.split()[-4:], amount])
    line = found.text[found.line_start:found.start]
    head = _HEAD_LICENCE.search(line)
    if head:
        yield "licence", " ".join(f"{line[head.start():]}{amount}".split()).lstrip("| ")


def _sale_near(found: _Amount) -> str | None:
    """Rule 2d: a sale word within three words of the amount, in its window
    (forward into a next sentence that asks to buy); quoted with it."""
    near_before, near_after = _near(found)
    if _SALE_WORD.search(near_before) or _SALE_WORD.search(near_after):
        return " ".join(f"{near_before} {found.amount} {near_after}".split())
    return None


def paywall_on(html: str, page_url: str = "") -> str | None:
    """The words that make a page a paywall, quoted; None when it is not one.
    Read on its text and on what the text reader cannot see (F8): the words
    of its buttons, inputs, links and images, its SVG text, a frame or a form
    whose address is a till, and a link that adds to a cart (round 5,
    N-H7). Script-only and image-only sales remain unseen: they bound E1
    (module docstring). A currency amount is a wall only as a strong sale
    (`_amounts`, read on the amount reader's own text, round 7); members and
    the public together are no members' wall (C5), nor are P-C2's members of
    the public (round 10, W2) unless a body's name follows (round 11, Y4;
    one that ends in a body's noun, round 12, G5);
    a title's "Purchase Report" walls only as a link's or a button's whole
    text (`_TITLE_WALL`); an insurer's "Premium Report" is a doubt, never a
    wall (round 11, Y9), nor is a premium title its own clause says is free
    (round 12, G8)."""
    signals = _sale_signals(html)
    text = _sale_text(html, signals)
    found = _paywall_match(_members_and_the_public(text, now=False))
    if found:
        return " ".join(found.group(0).split())[:120]
    for control in signals.controls:
        # a title's sale words wall as a link's or a button's whole text
        # only (round 10, W2): "Purchase Report" there is a shop's
        if _TITLE_WALL.fullmatch(control.strip(_CONTROL_EDGES)):
            return f"a link or button that says '{' '.join(control.split())[:100]}'"
    price, _doubt = _amounts(_amount_text(html, signals))
    if price:
        return " ".join(price.split())[:120]
    for frame in signals.frames:
        if _till(frame, page_url):
            return f"a checkout in a frame ({frame.strip()[:100]})"
    for action in signals.actions:
        if _till(action, page_url):
            return f"a form sent to a till ({action.strip()[:100]})"
    for href in signals.hrefs:
        if _add_to_cart(href, page_url):
            return f"an add-to-cart link ({href.strip()[:100]})"
    return None


def _paywall_match(text: str) -> re.Match | None:
    """The first of `_PAYWALL`'s forms on `text` that is not an insurer's
    "Premium Report" (round 11, Y9) or a premium title said in its own
    clause to be free (round 12, G8), which are doubts."""
    for found in _PAYWALL.finditer(text):
        if not _insurers_premium_at(text, found):
            return found
    return None


def _insurers_premium(text: str) -> re.Match | None:
    """The first premium title on `text` that is a doubt, not a wall: an
    insurer's word within three words before it (round 11, Y9; round 12,
    G8), or a free phrase for everyone in its own clause (G8)."""
    return next((m for m in _PREMIUM_REPORT.finditer(text) if _insurers_premium_at(text, m)), None)


def _insurers_premium_at(text: str, found: re.Match) -> bool:
    if not _PREMIUM_REPORT.fullmatch(found.group(0)):
        return False
    if _INSURERS_WORD_BEFORE.search(text, max(0, found.start() - 80), found.start()):
        return True
    start = max((m.end() for m in _BLOCK_STOPS.finditer(text, 0, found.start())), default=0)
    end = _BLOCK_STOPS.search(text, found.end())
    return _free_in_clause(text, found, start, end.start() if end else len(text),
                           phrases=_TITLE_FREE)


# An ADD-TO-CART link (round 5, N-H7): an address with a whole path segment
# "cart", "basket" or "checkout" and a parameter that puts something in it —
# add, product, sku, item, quantity ("?add-to-cart=4711", "?item=gso"). A SALE.
# A bare link to the cart ("Cart (0)", "/basket") is every shop-enabled
# site's navigation, and read as a doubt it held most free reports; nor is a
# path that only contains such a word ("/sectors/payments", "/cartography/").
_CART_SEGMENTS = frozenset({"cart", "basket", "checkout"})
_CART_PARAMETERS = frozenset({"add", "product", "sku", "item", "quantity", "qty"})


def _add_to_cart(url: str, page_url: str = "") -> bool:
    try:
        parts = urlsplit(urljoin(page_url, (url or "").strip()))
    except ValueError:
        return False
    segments = {s for s in unquote(parts.path).lower().split("/") if s}
    if not segments & _CART_SEGMENTS or not parts.query:
        return False
    for pair in parts.query.split("&"):
        name = unquote(pair.split("=", 1)[0]).strip()
        first = re.split(r"[-_\[\]]|(?<=[a-z])(?=[A-Z])", name)[0].lower()
        if first in _CART_PARAMETERS:
            return True
    return False


def licensed_copy(text: str) -> str | None:
    """The words on a report's first pages that make it somebody's licensed
    copy, quoted: the copy is REFUSED. None when it carries no marker, or
    when the marker stands beside a line saying THIS copy is released openly
    or freely and no buyer is named — a licence conflict, which round 4 holds
    for an analyst instead (`licence_reading`). Fails closed: a marker that
    names a buyer is a licensed copy whatever else is said."""
    kind, quote = licence_reading(text)
    return quote if kind == "copy" else None


def licence_reading(text: str) -> tuple[str | None, str]:
    """What a report's first pages say about whose copy it is, and the words
    that say it: "copy", a licensed copy (REFUSED); "conflict", a marker and,
    beside it, a line saying this copy is released openly or freely, or a free
    phrase in the marker's own clause, with no buyer named (HELD,
    `licence_conflict`), or a stamp's words in a looser form than its label,
    whatever stands beside them (round 8, `_LOOSE_STAMP`); "open", this copy
    released under a NAMED open licence and no marker at all, which is E2
    (round 5, N-M2); None, neither — a copy said only to be free gives no E2,
    and is held unless a clean page of the publisher's links it (E1).

    An open or free statement is read only on a line that attributes nothing
    else (`_ATTRIBUTION_LINE`), and a marker whose own words ARE such a
    statement — "This copy is licensed under a Creative Commons licence",
    "Licensed to: the public" — is that statement, not a marker. Round 3 let
    an open line beside a marker win unless a buyer was named, and the copy
    was filed on a phrase the stamp contradicted; a conflict is a question for
    a person. A subscriber's line (`_audience_line`) names whose copy it is,
    as a buyer's stamp does, and refuses whatever else is said."""
    first = text[:_LICENSED_COPY_CHARS] if text else ""
    opens: list[tuple[int, int]] = []
    frees: list[tuple[int, int]] = []
    attribution: list[tuple[int, int]] = []
    at = 0
    for line in first.splitlines(keepends=True):
        # a photo's credit owns its line up to a sentence about the document
        # itself (round 7, Q-C5), which is read as any other line
        own = _credit_owns(line)
        if _ATTRIBUTION_LINE.search(line[:own]):
            attribution.append((at, at + own))
        if own < len(line) and not _ATTRIBUTION_LINE.search(line[own:]):
            rest = line[own:]
            opens += [(at + own + m.start(), at + own + m.end()) for m in _OPEN_COPY.finditer(rest)]
            frees += [(at + own + m.start(), at + own + m.end()) for m in _FREE_COPY.finditer(rest)]
        elif own < len(line):
            attribution.append((at + own, at + len(line)))
        at += len(line)
    audience, audience_at, audience_said = _audience_line(first)
    if audience == "copy":
        return "copy", audience_said
    statements = sorted(opens + frees)
    # the stamps are read where a line that continues a sentence is no line
    # start; the same offsets, so every quote is read off the text as it is
    stamps = _unwrapped(first)
    every = list(_LICENSED_COPY.finditer(stamps))
    markers = [m for m in every if not any(a < m.end() and m.start() < b for a, b in statements)]
    if not markers:
        # a stamp's words in a looser form than its label — or its label
        # opening a line that continues a sentence — are a question for a
        # person, whatever stands beside them (round 8): read as nothing,
        # "Copy issued to: Gulf Commercial Bank PJSC" beside the copy's CC
        # line was E2, and the buyer's copy was filed
        loose = [m.start() for m in _LOOSE_STAMP.finditer(first)]
        loose += [m.start() for m in _LOOSE_BUYER.finditer(first)
                  if not _open_licence_beside(first, m)]
        loose += [m.start() for m in _PLACED_STAMP.finditer(first)]
        loose += [m.start() for m in _LICENSED_COPY.finditer(first)
                  if not any(o.start() < m.end() and m.start() < o.end() for o in every)]
        if loose:
            return "conflict", _quote_line(first, min(loose))
        # a members' copy only the restricting words read since round 7
        # narrow is a question for a person too (round 9, T1): refused as a
        # subscriber's line, an intergovernmental body's own release line
        # refused its free report, and the startup sweep withdrew one a
        # reviewer had approved and walled its bytes
        if audience == "conflict":
            return "conflict", audience_said
        if not opens:
            return None, ""
        return "open", _quote_line(first, opens[0][0])
    marker = " ".join(markers[0].group(0).split())[:120]
    if _NAMED_BUYER.search(stamps):
        return "copy", marker
    for found in markers:
        clause = _clause(first, found.start(), found.end())
        if _FREE_PHRASE.search(clause) and not any(a <= found.start() < b
                                                   for a, b in attribution):
            return "conflict", " ".join(clause.split())[:160]
    if not statements:
        return "copy", marker
    return "conflict", _quote_line(first, statements[0][0])


def _open_licence_beside(text: str, found: re.Match) -> bool:
    """Does the sentence `found` stands in name an open licence (round 12,
    G6): "… licensed by its authors to Ferrum Research under CC BY 4.0"?"""
    ends = [m.end() for m in _SENTENCE_END.finditer(text, 0, found.start())]
    after = _SENTENCE_END.search(text, found.end())
    sentence = text[ends[-1] if ends else 0:after.start() if after else len(text)]
    return bool(_OPEN_LICENCE_NAMED.search(sentence))


def _unwrapped(text: str) -> str:
    """`text` with each line that continues a sentence joined to the line
    before it (round 8): a line opening in lower case after a line that ended
    no sentence (`_SENTENCE_ENDED`) is the same sentence wrapped, never a
    line's start. One character for one, so an offset into it is one into
    `text`. A title line, a label or a bulleted line opens in a capital or a
    bullet, and stays a line: "Licensee: Gulf Commercial Bank PJSC" under the
    cover's "Published by Ferrum Research, October 2026" is still a stamp."""
    out = list(text)
    at = 0
    previous = ""
    for line in text.split("\n"):
        opening = line.lstrip()
        if at and previous.strip() and not _SENTENCE_ENDED.search(previous) and \
                opening[:1].islower():
            out[at - 1] = " "
        previous = line
        at += len(line) + 1
    return "".join(out)


def _credit_owns(line: str) -> int:
    """How much of a line an attribution owns (round 7, Q-C5): on a line that
    opens with a photo's, an image's or the cover's credit, the sentences up
    to the first whose subject names the document itself (`_DOCUMENT_SENTENCE`)
    — "Cover photo: Reuters. This report is licensed under CC BY 4.0." is the
    report's own licence after the photo's credit, and read as the credit's,
    the free report was held. "This work …" after a credit is still the
    photo's. Any other line that attributes anything is owned whole (0 means
    none of it, `len(line)` all of it)."""
    if not _ATTRIBUTION_LINE.search(line):
        return 0
    if not _CREDIT_HEAD.match(line):
        return len(line)
    found = _DOCUMENT_SENTENCE.search(line)
    return found.start(1) if found else len(line)


def _audience_line(text: str) -> tuple[str, int, str]:
    """The first subscriber's line on a report's first pages (round 5, N-M2):
    a clause whose subject is this report or copy that ties it to an
    audience or a condition (`_AUDIENCE_TIED`, `_AUDIENCE_CONDITION`), or
    gives it a named licence for an audience (round 6, P-O5). A newsletter's
    words, and members who are no audience (P-C2), are taken out of the
    clause first. ("copy", where, quote) for one that round 7's reading of
    the exclusions leaves one; ("conflict", where, quote) for the first that
    only the restricting words read since make one (round 9, T1: held, never
    refused); ("", -1, "") for none."""
    narrowed: tuple[int, str] | None = None
    for found in _COPY_SUBJECT.finditer(text or ""):
        end = _CLAUSE_END.search(text, found.end())
        stop = min(end.start() if end else len(text), found.start() + _AUDIENCE_CLAUSE_CHARS)
        paragraph = text.find("\n\n", found.start(), stop)
        clause = text[found.start():paragraph if paragraph >= 0 else stop]
        plain = _NEWSLETTER.sub(" ", clause)
        quote = " ".join(clause.split())[:160]
        if _ties_an_audience(_exclusions_out(plain, now=False)):
            return "copy", found.start(), quote
        if narrowed is None and _ties_an_audience(_exclusions_out(plain, now=True)):
            narrowed = (found.start(), quote)
    return ("conflict", *narrowed) if narrowed else ("", -1, "")


def _ties_an_audience(plain: str) -> bool:
    return bool(_AUDIENCE_CONDITION.search(plain) or _LICENCE_TO_AN_AUDIENCE.search(plain) or (
        _AUDIENCE_HELD.search(plain) and (_AUDIENCE_TIED.search(plain)
                                          or _YOUR_ORGANISATION.search(plain))))


def _exclusions_out(clause: str, *, now: bool) -> str:
    """`clause` with every P-C2 exclusion that nothing narrows again taken
    out: round 7's words alone, or with `now` the restricting words read
    since too (`_narrowed`)."""
    def one(found: re.Match) -> str:
        if _round_7_narrowed(clause, found.end()):
            return found.group(0)
        if now:
            stop = _CLAUSE_STOPS.search(clause, found.end())
            if _narrowed(clause, found.end(), stop.start() if stop else len(clause),
                         of_the_public=found.group(0).lower().startswith("members of")):
                return found.group(0)
        return " "
    return _EXCLUSIONS.sub(one, clause)


def _round_7_narrowed(text: str, at: int) -> bool:
    """Round 7's narrowing words, right after the exclusion that ends at `at`
    (Q-C4) — but never "only" after the public, who alone are everyone."""
    found = _ROUND_7_NARROWED.match(text, at)
    if found is None:
        return False
    return not (found.group(0).split()[0].lower() == "only"
                and _THE_PUBLIC_BEFORE.search(text, 0, at))


def _narrowed(text: str, start: int, stop: int, *, of_the_public: bool = False) -> bool:
    """Does a restricting word in `text[start:stop]`, the rest of an
    exclusion's clause, narrow it again (rounds 8 to 10)? Never one that is
    negated (`_negated`), and never "only" and its kin straight after "the
    public" in lower case, or anywhere after "members of the public" in
    lower case, unless a restricting word follows it in the clause (round
    10, W3)."""
    for found in _LIMITING.finditer(text, start, stop):
        if _negated(text, found):
            continue
        if of_the_public:
            excepted = text[max(0, start - 6):start] == "public"
        else:
            excepted = bool(_THE_PUBLIC_IN_LOWER_CASE.search(text, 0, found.start()))
        if excepted and not _restricting_after(text, found.end(), stop):
            continue
        return True
    for found in _RESTRICTING_PHRASE.finditer(text, start, stop):
        if not _negated(text, found):
            return True
    for relative in _RELATIVE.finditer(text, start, stop):
        if _restricting_after(text, relative.end(), stop):
            return True
    return False


def _restricting_after(text: str, start: int, stop: int) -> bool:
    """A restricting word in `text[start:stop]` that nothing negates."""
    return any(not _negated(text, found) for found in _RESTRICTING_WORD.finditer(text, start, stop))


def _negated(text: str, found: re.Match) -> bool:
    """Is the restricting word `found` negated (round 10, W3): "no", "not",
    "without" or "never" right before it — before the match or before its
    last word, so both "not logged in" and "with no login" — with "a",
    "an", "any" or "the" at most between; "whether or not they, you or it"
    before it; or "or not", "not required", "not needed" or "optional"
    right after it? Read within three words, "member institutions, not
    individuals, subscribing to Ferrum Pro" negated the subscription."""
    words = list(_WORDS.finditer(found.group(0)))
    for at in {found.start(), found.start() + (words[-1].start() if words else 0)}:
        before = text[max(0, at - 60):at]
        if _NEGATION_BEFORE.search(before) or _WHETHER_OR_NOT.search(before):
            return True
    return bool(_NEGATED_AFTER.match(text, found.end()))


def _members_and_the_public(text: str, *, now: bool) -> str:
    """`text` with C5's "members and the public", and P-C2's other
    exclusions (round 10, W2), read as the public wherever nothing narrows
    them again: round 7's words alone, or with `now` the restricting words
    read since too, to the clause's or the block's end — and for P-C2's, a
    sale's terms after them in their block or a payment right before them
    (round 11, Y4), each term only as an access's (round 12, G4)."""
    def one(found: re.Match) -> str:
        if _ROUND_7_PUBLIC_NARROWED.match(text, found.end()):
            return found.group(0)
        if now:
            stop = _BLOCK_STOPS.search(text, found.end())
            if _narrowed(text, found.end(), stop.start() if stop else len(text)):
                return found.group(0)
        return "the public"
    public = _PUBLIC_MEMBERS.sub(one, text)

    def excluded(found: re.Match) -> str:
        if _round_7_narrowed(public, found.end()):
            return found.group(0)
        if now:
            stop = _BLOCK_STOPS.search(public, found.end())
            stop = stop.start() if stop else len(public)
            if _narrowed(public, found.end(), stop,
                         of_the_public=found.group(0).lower().startswith("members of")):
                return found.group(0)
            # a sale's terms after it, or a payment right before it, narrow
            # it the loose way too (round 11, Y4), each only as an access's
            # term (round 12, G4)
            if _PAID_BEFORE.search(public, max(0, found.start() - 20), found.start()) or any(
                    not _negated(public, term) and _access_term(public, term, found.end())
                    for term in _SALE_TERM.finditer(public, found.end(), stop)) or \
                    _FIXED_SALE_TERM.search(public, found.end(), stop):
                return found.group(0)
        return "the public"
    return _PAGE_EXCLUSIONS.sub(excluded, public)


def _access_term(text: str, term: re.Match, start: int) -> bool:
    """Is the sale term `term` an access's term (round 12, G4): led to by an
    access's preposition within three words, after the exclusion that ends
    at `start`, and not followed by "of"?"""
    if _OF_AFTER.match(text, term.end()):
        return False
    return bool(_ACCESS_PREPOSITION.search(text, start, term.start()))


def _quote_line(text: str, at: int) -> str:
    start = text.rfind("\n", 0, at) + 1
    end = text.find("\n", at)
    return " ".join(text[start:end if end >= 0 else len(text)].split())[:160]


def _clause(text: str, start: int, end: int) -> str:
    """The clause of the line around [start, end): from the last sentence end
    or semicolon before it to the next one after it."""
    line_start = text.rfind("\n", 0, start) + 1
    line_end = text.find("\n", end)
    line_end = len(text) if line_end < 0 else line_end
    before = [m.end() for m in _CLAUSE_END.finditer(text, line_start, start)]
    after = _CLAUSE_END.search(text, end, line_end)
    return text[before[-1] if before else line_start:after.end() if after else line_end]


def sample_of_paid(text: str) -> str | None:
    """The words by which a file says it is a sample, preview, excerpt or
    teaser of a report sold in full, quoted; None when it says none."""
    found = _SAMPLE_OF_PAID.search(text or "")
    return " ".join(found.group(0).split())[:120] if found else None


def _plain_sale(text: str) -> re.Match | None:
    """The first of T4's plain words of a sale on `text` (rounds 9 and 10)
    that neither sells a print copy alone nor says, in its own clause and
    for everyone, that the copy is free (round 11, Y3)."""
    for found in _PLAIN_SALE.finditer(text):
        start = max((m.end() for m in _BLOCK_STOPS.finditer(text, 0, found.start())), default=0)
        end = _BLOCK_STOPS.search(text, found.end())
        stop = end.start() if end else len(text)
        sentence = text[start:stop]
        if _free_in_clause(text, found, start, stop):
            continue
        on_paper = through_gap = False
        if found.group("object") is not None:
            if [w.lower() for w in found.group("gap").split()[-1:]] == ["free"]:
                continue
            through_gap = bool(found.group("object").lower().startswith("cop")
                               and _PRINT_WORD.search(found.group("gap")))
            on_paper = found.group("object").lower().startswith("print") or through_gap
        elif (found.group("verb") or "").lower() in ("buy", "purchase", "order"):
            after = _SOLD_ON_PAPER.match(text, found.end())
            on_paper = through_gap = bool(after and _PRINT_WORD.search(after.group(0)))
        # a print copy named through the gap words is no doubt (round 11,
        # Y10) where its sentence names no digital copy, or names one only
        # as free (round 12, G2): "Download the free PDF or order a printed
        # copy from our bookshop" sells paper beside a free PDF, and held,
        # the free report waited for a reviewer; but "Buy a printed copy of
        # the report and the PDF" and "Buy a hard copy with PDF access" sell
        # the PDF with the paper, and read as no doubt, E1 filed the sold
        # report. "Order a print copy or the PDF" and "Download PDF | Order
        # a print copy" stay doubts, as round 9 read them
        if (through_gap and _digital_only_free(sentence)) or \
                (on_paper and not _DIGITAL_COPY.search(sentence)):
            continue
        return found
    return None


def _digital_only_free(sentence: str) -> bool:
    """Does `sentence` name no digital copy, or each one only as free (round
    12, G2): "free" right before it ("the free PDF"), a free phrase for
    everyone after it in its clause ("the PDF free of charge", "the PDF for
    free"), or a download whose object is so named ("Download the free
    PDF", "download the PDF for free")?"""
    digital = list(_DIGITAL_COPY.finditer(sentence))
    free = [False] * len(digital)
    for i in range(len(digital) - 1, -1, -1):
        one = digital[i]
        if _FREE_RIGHT_BEFORE.search(sentence, 0, one.start()):
            free[i] = True
            continue
        clause = sentence[one.end():]
        cut = _CLAUSE_BREAK.search(clause)
        clause = clause[:cut.start()] if cut else clause
        if _FREE_TO_ALL.search(clause):
            free[i] = True
            continue
        # a download's own object, within three words, named as free
        if one.group(0).lower().startswith("download") and i + 1 < len(digital) and free[i + 1]:
            between = sentence[one.end():digital[i + 1].start()]
            free[i] = len(between.split()) <= 3 and not _CLAUSE_BREAK.search(between)
    return all(free)


def _free_in_clause(text: str, found: re.Match, start: int, stop: int, *,
                    phrases: re.Pattern = _FREE_TO_ALL) -> bool:
    """Does a free phrase for everyone (`_FREE_TO_ALL`, or `phrases`) stand
    in the match's own clause, in `text[start:stop]`, with no clause break
    between them (round 11, Y3; round 12, G3)?"""
    for free in phrases.finditer(text, start, stop):
        if free.start() >= found.end():
            between = text[found.end():free.start()]
        elif free.end() <= found.start():
            between = text[free.end():found.start()]
        else:
            return True
        if not _CLAUSE_BREAK.search(between):
            return True
    return False


def _doubt_wording(text: str) -> re.Match | None:
    """The first doubt's wording on `text`: `_DOUBT_WORDING`'s or T4's."""
    found = [m for m in (_DOUBT_WORDING.search(text), _plain_sale(text)) if m is not None]
    return min(found, key=lambda m: m.start()) if found else None


def doubt_on(html: str, page_url: str = "") -> str | None:
    """A DOUBT signal on a page, quoted (round 4): it sells nothing in words,
    but keeps the page from vouching for a free release (E1) and holds the
    report it stands in front of. None when it carries none. A request for a
    copy, access or the report, or a form to fill in or an email to give to
    get it; a members' or subscribers' access (F8, N-M3) — read on the same
    text as the sale reader; an offer of a sample, a preview or an excerpt,
    read on the page's links and buttons alone; and a form that gates the
    report behind an email address (N-H7). Never the page's furniture: a
    newsletter form, a bare cart link, "client access", a table of contents
    (round 5). A link that adds to a cart is a sale (`paywall_on`). A
    currency amount the reader cannot place — no market's unit explains it,
    no strong sale puts it on sale, and it is not a zero in a shop's
    furniture — is a doubt (round 7, Q-C1, and rounds 8 and 9: `_amounts`).
    So are the plain words of a sale with no amount, and members and a
    public that only the restricting words read since round 7 narrow, which
    round 8 walled (round 9) — and P-C2's members of the public narrowed
    the same way, and a title's "Purchase Study" in running text (round
    10) — and P-C2's exclusions a sale's terms narrow, and an insurer's
    "Premium Report" (round 11), and its "Premium Study" or "Survey", or a
    premium title said in its own clause to be free (round 12)."""
    signals = _sale_signals(html)
    text = _sale_text(html, signals)
    public = _members_and_the_public(text, now=False)
    found = _doubt_wording(public) or _TITLE_WALL.search(public) or _insurers_premium(public)
    if found:
        return f"'{' '.join(found.group(0).split())[:120]}'"
    # members and a public, or members of the public, only the restricting
    # words read since round 7 narrow (round 9, T1; round 10, W2): what
    # their members' forms say is a doubt, never the wall it was in round 8
    narrowed = _members_and_the_public(text, now=True)
    if narrowed != public:
        found = _paywall_match(narrowed) or _doubt_wording(narrowed)
        if found:
            return (f"'{' '.join(found.group(0).split())[:120]}', to members and a public "
                    "narrowed to an audience")
    _sale, amount = _amounts(_amount_text(html, signals))
    if amount:
        return f"a price with no sale or market unit to explain it: '{amount[:120]}'"
    for control in signals.controls:
        offered = _OFFER.search(control)
        if offered:
            return f"a link or button offering '{' '.join(offered.group(0).split())[:120]}'"
    if signals.gated_forms:
        return "a form that asks for an email address before the download"
    return None


# A SERVER'S DIRECTORY LISTING (round 6, P-O1): the index a web server writes
# for a folder with no page of its own — Apache's and nginx's "Index of /…",
# Python's "Directory listing for …", IIS's "[To Parent Directory]", an
# autoindex whose first link is "../". It links every file the folder holds
# because the folder holds it, not because the publisher offers it: read as
# a clean page linking the exact file, it was E1 for whatever sat in a
# listable folder, a client's pack beside the free outlook. It is evidence of
# nothing — no E1 and no doubt — and is read as a page that is gone; but a
# wall on it is read first, and stands (round 7, Q-O3).
#
# Each marker is a listing's own (round 7, Q-O3 and Q-O2): "Directory listing
# for" only in the title or the first heading — prose that "includes a
# directory listing for 400 producers" is a free report's page; a first link
# up to the parent ("../", "..", "Go up") only in a `<pre>`, or in a table
# whose header names "Name" and "Last modified" or "Size" — a shop's layout
# table whose first link is "../" is the shop's. Two more: a title that is a
# bare path (Caddy's "/files/reports/"), and a page that is one `<pre>` of
# links and nothing else (Go's `http.FileServer`). Three more titles, in the
# title or the first heading (round 8): Jetty's "Directory: /…", Express
# serve-index's "listing directory /…" and an IIS root's "<host> - /…" —
# each showed no other marker, and was E1 for every file in its folder. An
# Apache index with its own header and "IndexIgnore .." shows none of them,
# and stays unseen.
_LISTING_TITLE = re.compile(r"\s*(?:index\s+of|directory:|listing\s+directory)\s*/", re.I)
# IIS's title and heading at a site's root, which has no parent link to show
# it: "<host> - /…".
_HOST_PATH_TITLE = re.compile(r"\s*[\w-]+(?:\.[\w-]+)*(?::\d+)?\s+-\s+/\S*\s*")
# Three more listings (round 9, T11), each read by its own markup, each E1
# for every file in its folder: a Nextcloud or ownCloud public share (its
# "filestable" or its share token); an S3-style "Index of <bucket>" with no
# leading slash — "Index of bucket 'x'", or a bucket's own name (lower case,
# digits, "." and "-", three to 63 of them), never a report's own "Index of
# Industrial Production" — and S3's own `ListBucketResult`; and Express
# serve-index under a title of its own (`<body class="directory">` with its
# `<ul id="files">`, or that list's first link up to "..").
_BUCKET = r"[\"'‘’“”]?(?-i:[a-z0-9][a-z0-9.-]{2,62})[\"'‘’“”]?"
_S3_INDEX_TITLE = re.compile(rf"\s*index\s+of\s+(?:bucket\s+)?{_BUCKET}/?\s*", re.I)
_LISTING_FOR = re.compile(r"\bdirectory\s+listing\s+for\b", re.I)
_PARENT_DIRECTORY = re.compile(r"\s*\[?\s*(?:to\s+)?parent\s+directory\s*\]?\s*", re.I)
_UP_HREFS = frozenset({"../", ".."})
_UP_TEXT = re.compile(r"\s*go\s+up\s*", re.I)
_HEADER_NAME = re.compile(r"\bname\b", re.I)
_HEADER_FILE = re.compile(r"\blast\s+modified\b|\bsize\b", re.I)
# What a page that is nothing but a `<pre>` of links may hold besides: its
# document's shell and head.
_SHELL_TAGS = frozenset({"html", "head", "body", "meta", "link", "title"})


class _ListingSigns(HTMLParser):
    """What marks a page as a server's directory listing: its title's and
    first heading's text, its links' text, the first link of each `<pre>`
    and of each `<table>` (past its header cells) with the table's header
    cells, and whether the page holds nothing but one `<pre>` of links."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.title: list[str] = []
        self.h1: list[str] = []
        self.link_texts: list[str] = []
        # (container, first link's href, its text, the table's header cells)
        self.first_links: list[tuple[str, str, str, list[str]]] = []
        self.pres = 0
        self.pre_links = 0
        # anything on the page but its shell, its head and one <pre> of links
        self.more_than_a_pre = False
        self._in: str | None = None
        self._h1_done = False
        self._link: list[str] | None = None
        self._href = ""
        self._containers: list[dict] = []
        self._header = 0
        # a cloud share's, S3's and serve-index's own markup (round 9, T11)
        self.share = self.bucket = self.directory_body = self.files_list = False
        self.files_up = False
        self._files_list = False

    def handle_starttag(self, tag, attrs):
        in_pre = any(c["kind"] == "pre" for c in self._containers)
        if tag not in _SHELL_TAGS and tag != "pre" and not (tag == "a" and in_pre):
            self.more_than_a_pre = True
        named = {k.lower(): (v or "") for k, v in attrs}
        if tag == "listbucketresult":
            self.bucket = True
        elif tag == "table" and named.get("id", "").lower() == "filestable" or \
                tag == "input" and named.get("name", "").lower() == "sharingtoken":
            self.share = True
        elif tag == "body" and "directory" in named.get("class", "").lower().split():
            self.directory_body = True
        elif tag == "ul" and named.get("id", "").lower() == "files":
            self.files_list = self._files_list = True
        elif tag == "a" and self._files_list and named.get("title", "").strip() == "..":
            self.files_up = True
        if tag == "title":
            self._in = "title"
        elif tag == "h1" and not self._h1_done:
            self._in = "h1"
        elif tag in ("pre", "table"):
            self.pres += tag == "pre"
            self._containers.append({"kind": tag, "first": None, "header": []})
        elif tag in ("th", "thead"):
            self._header += 1
            if tag == "th" and self._containers:
                self._containers[-1]["header"].append("")
        elif tag == "a":
            self._href = (dict(attrs).get("href") or "").strip()
            self._link = []
            self.pre_links += in_pre

    def handle_endtag(self, tag):
        if tag == "ul":
            self._files_list = False
        if tag == "title" and self._in == "title" or tag == "h1" and self._in == "h1":
            self._h1_done = self._h1_done or tag == "h1"
            self._in = None
        elif tag in ("pre", "table") and self._containers:
            container = self._containers.pop()
            if container["first"] is not None:
                self.first_links.append((container["kind"], *container["first"],
                                         container["header"]))
        elif tag in ("th", "thead"):
            self._header = max(0, self._header - 1)
        elif tag == "a" and self._link is not None:
            text = " ".join(self._link)
            self.link_texts.append(text)
            container = self._containers[-1] if self._containers else None
            # a header cell's link sorts the listing; the first link past it
            if container is not None and container["first"] is None and not self._header:
                container["first"] = (self._href, text)
            self._link = None

    def handle_data(self, data):
        if self._in == "title":
            self.title.append(data)
            return
        if self._in == "h1":
            self.h1.append(data)
        if self._link is not None:
            self._link.append(data)
        if self._header and self._containers and self._containers[-1]["header"]:
            self._containers[-1]["header"][-1] += data
        if data.strip() and self._link is None:
            # words outside a <pre>'s links: a page of its own, not Go's
            self.more_than_a_pre = True


def directory_listing(html: str) -> str | None:
    """What makes a page a server's directory listing, quoted; None when it
    is not one (round 6, P-O1; each marker its own, round 7, Q-O2, Q-O3; a
    cloud share, an S3 bucket and serve-index by their own markup, round 9)."""
    signs = _ListingSigns()
    try:
        signs.feed(html or "")
        signs.close()
    except Exception:  # malformed markup: what was parsed
        pass
    title = " ".join(" ".join(signs.title).split())
    for part in (title, " ".join(" ".join(signs.h1).split())):
        if _LISTING_TITLE.match(part) or _HOST_PATH_TITLE.fullmatch(part) or \
                _S3_INDEX_TITLE.fullmatch(part):
            return f"'{part[:120]}'"
        found = _LISTING_FOR.search(part)
        if found:
            return f"'{found.group(0)}'"
    if title.startswith("/") and " " not in title:
        return f"a title that is a bare path ('{title[:120]}')"
    if signs.bucket:
        return "an S3 bucket's own listing (ListBucketResult)"
    if signs.share:
        return "a cloud share's file list"
    if signs.files_list and (signs.directory_body or signs.files_up):
        return "serve-index's own file list"
    parent = next((t for t in signs.link_texts if _PARENT_DIRECTORY.fullmatch(t)), None)
    if parent is not None:
        return f"a '{' '.join(parent.split())}' link"
    if signs.pres == 1 and signs.pre_links and not signs.more_than_a_pre:
        return "a page that is one <pre> of links and nothing else"
    for kind, href, text, header in signs.first_links:
        listed = kind == "pre" or (any(_HEADER_NAME.search(c) for c in header)
                                   and any(_HEADER_FILE.search(c) for c in header))
        if listed and (href in _UP_HREFS or _UP_TEXT.fullmatch(text)):
            return f"an index whose first link is '{href or text.strip()}'"
    return None


_UNRESERVED = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-._~")


def _unreserved_decoded(part: str) -> str:
    """Only UNRESERVED characters percent-decoded, every other escape kept
    and written in capitals: %41 is "A" whatever writes it, %2F is not "/"."""
    def one(found: re.Match) -> str:
        char = chr(int(found.group(1), 16))
        return char if char in _UNRESERVED else f"%{found.group(1).upper()}"
    return re.sub(r"%([0-9A-Fa-f]{2})", one, part)


# The query parameters that only TRACK a visit (round 5, N-H7): a campaign's,
# an ad click's, a mailing's, an analytics cookie's. The file is the same
# file with or without them.
_TRACKING_PARAMETER = re.compile(r"utm_[\w-]*|gclid|fbclid|mc_cid|mc_eid|_hsenc|_hsmi|_ga", re.I)
# A CACHE-BUSTING parameter (round 6, P-C4), dropped only when it is the one
# parameter left on an address whose path is a report file's: "gso.pdf?v=3"
# is the file "gso.pdf". Kept, a page linking "?v=3" vouched for nothing the
# search listed bare, and the free report was held. Beside any other
# parameter it is kept, so "download.php?id=1&v=3" still names its id.
_CACHE_BUSTING = frozenset({"v", "ver", "version", "cb", "ts", "t", "_"})
# ... and only when its VALUE is a cache-buster's (round 7, Q-O4): a number, a
# hash of six hex digits or more, or a date or time stamp ("20261030",
# "2026-10-30", "1730246400"). Any other value names a file: "?version=summary"
# and "?version=full" are two, and dropped, the page linking the free summary
# vouched for the full report the search listed.
_CACHE_BUSTING_VALUE = re.compile(
    r"\d+|[0-9a-f]{6,}|\d{4}-\d{1,2}-\d{1,2}(?:[T ]\d{1,2}:\d{2}(?::\d{2}(?:\.\d+)?)?Z?)?", re.I)
# ... but never a YEAR (round 8): "?version=2025" and "?version=2026" are two
# editions at one path, and dropped, the page linking last year's vouched for
# this year's other bytes. A date stamp ("20261030") and epoch seconds still
# bust a cache.
_YEAR_VALUE = re.compile(r"19\d{2}|20\d{2}|2100")


def strict_address(url: str) -> str:
    """An address as E1 compares it (L3, the STRICT half): the host in lower
    case, a leading "www.", the default port, the fragment and a trailing
    slash dropped, only unreserved characters percent-decoded; the path's
    case and every query parameter kept but the known TRACKING ones
    (`_TRACKING_PARAMETER`) and, on a report file's address, a sole
    cache-busting one (`_cache_buster`, round 6; its value a number, a hash
    or a date, round 7). "http" and "https" are
    one (round 5, N-H7):
    with the scheme, a campaign's "?utm_source=" or the "http://" a page
    still links kept, a clean page linking the very file vouched for nothing
    and the free report was held. Strict so that a clean page can vouch only
    for the file it links: compared as a wall compares addresses, a page
    linking "download.php?id=1" vouched for "?id=2" too. Never used for a
    wall, which compares leniently and fails closed."""
    try:
        parts = urlsplit((url or "").strip())
        port = parts.port
    except ValueError:
        return (url or "").strip()
    scheme = parts.scheme.lower()
    host = (parts.hostname or "").lower().removeprefix("www.")
    if port and port != _DEFAULT_PORTS.get(scheme):
        host = f"{host}:{port}"
    scheme = "https" if scheme == "http" else scheme
    kept = [pair for pair in parts.query.split("&") if pair and not _TRACKING_PARAMETER.fullmatch(
        unquote(pair.split("=", 1)[0]).strip())] if parts.query else []
    if len(kept) == 1 and _cache_buster(kept[0]) and \
            unquote(parts.path).lower().endswith(_REPORT_EXTENSIONS):
        kept = []
    query = f"?{_unreserved_decoded('&'.join(kept))}" if kept else ""
    return f"{scheme}://{host}{_unreserved_decoded(parts.path).rstrip('/')}{query}"


def _cache_buster(pair: str) -> bool:
    """A query parameter that only busts a cache: a cache-busting name
    (`_CACHE_BUSTING`) with a cache-buster's value (`_CACHE_BUSTING_VALUE`)
    that is no year (`_YEAR_VALUE`)."""
    name, _eq, value = pair.partition("=")
    value = unquote(value).strip()
    return unquote(name).strip() in _CACHE_BUSTING and \
        bool(_CACHE_BUSTING_VALUE.fullmatch(value)) and not _YEAR_VALUE.fullmatch(value)


def _strict(urls) -> set[str]:
    return {strict_address(u) for u in urls if u}


def _offered(html: str, page_url: str) -> set[str]:
    """Every link a page OFFERS its visitors (`_OfferedLinks`), absolute and
    without its fragment."""
    parser = _OfferedLinks()
    try:
        parser.feed(html or "")
        parser.close()
    except Exception:  # malformed markup: what was parsed
        pass
    parser._close()
    out = set()
    for href, _text in parser.links:
        href = href.strip()
        if href.startswith(("#", "javascript:", "mailto:", "tel:")):
            continue
        try:
            out.add(urljoin(page_url, href).split("#", 1)[0])
        except ValueError:
            continue
    return out


def _stem_text(text: str) -> str:
    """A page's whole text as title stems are written (`title_stem`, uncut):
    what a report's stem is looked for in, as a phrase."""
    return title_stem_words(html_to_text(text or ""))


def title_stem_words(text: str) -> str:
    words = topic_phrases(text).split()
    return " ".join(w for w in words if not w.isdigit() and w not in _STEM_DROP)


def prints_stem(html: str, stems) -> str | None:
    """The first of a report's title stems, of two words or more, that a
    page's text prints as a phrase; None when it prints none."""
    return prints_stem_text(_stem_text(html), stems)


def prints_stem_text(text: str, stems) -> str | None:
    """`prints_stem` on a page's text already written as stems are."""
    if not text:
        return None
    text = f" {text} "
    for stem in sorted((s for s in stems if s and len(s.split()) >= 2), key=len, reverse=True):
        if f" {stem} " in text:
            return stem
    return None


def _url_stem(url: str) -> str:
    """The title stem an address spells: ".../global-steel-outlook-2026.pdf"
    and ".../insights/global-steel-outlook/" both read "global steel outlook"."""
    return title_stem(_address_words(url))


def _address_words(url: str) -> str:
    """The words an address's last segment is printed in, for a search:
    ".../global-steel-outlook-2026.pdf" reads "global steel outlook 2026"."""
    try:
        path = unquote(urlsplit(url or "").path)
    except ValueError:
        return ""
    segments = [segment for segment in path.split("/") if segment]
    if not segments:
        return ""
    last = segments[-1]
    name = PurePosixPath(last).stem if last.lower().endswith(_REPORT_EXTENSIONS + (".html",
                                                                                ".htm")) else last
    return re.sub(r"[-_+.]+", " ", name)


def quoted_phrase(printed: str) -> str:
    """The phrase a search quotes for a title (K-H4 rule 4): the longest run
    of consecutive words AS PRINTED that has no year or number in it, of two
    words or more, in plain words; "" when there is none. A word with a digit
    in it ends a run; punctuation neither ends one nor counts as a word. For
    "Global Steel Outlook 2026: Navigating Overcapacity", "global steel
    outlook": a stem with its years taken out from the middle is a phrase no
    page prints."""
    runs: list[list[str]] = [[]]
    for token in (printed or "").split():
        if re.search(r"\d", token):
            runs.append([])
            continue
        runs[-1].extend(plain_words(token).split())
    best = max(runs, key=len)
    return " ".join(best) if len(best) >= 2 else ""


def same_report(a: str, b: str) -> bool:
    """Do two title stems name one report? Equal, or the shorter — two words
    or more — inside the longer as a phrase: the page "Global Steel Outlook
    2026 — Ferrum Research" sells the report whose cover reads "Global Steel
    Outlook 2026". Or, in any order, every word of a shorter stem of three
    words or more in a longer one that adds at most one word: the page
    "Global Steel Market Outlook 2026" sold the report whose cover reads
    "Global Steel Outlook 2026", and a wall met on it in the same lookup did
    not cover the file. One word is too little to claim a report by, even
    when the two agree: a shop's "Steel" page sells no particular study, and
    every "/report.pdf" is not the same report."""
    short, long_ = sorted((a or "", b or ""), key=lambda s: (len(s.split()), len(s)))
    if len(short.split()) < 2:
        return False
    if short == long_ or re.search(rf"(?:^|\s){re.escape(short)}(?:\s|$)", long_) is not None:
        return True
    words, longer = short.split(), long_.split()
    return len(words) >= 3 and set(words) <= set(longer) and len(longer) - len(words) <= 1


def _publisher_vocabulary(site_key: str, names=()) -> frozenset[str]:
    """The words of the publisher's own name (F9): its host's, the corporate
    words, and those of the names its cover prints and its pages give it."""
    words = set(publisher_words(site_key) or CORPORATE_WORDS)
    for name in names:
        words |= set(plain_words(name).split())
    return frozenset(words)


def _names(stem: str, page_names, vocabulary: frozenset[str] = frozenset()) -> bool:
    """Does a page that names `page_names` NAME the report whose title stem
    is `stem` (J-N1)? Never by a stem made only of the publisher's own words,
    on either side (F9): with the publisher's printed name taken as the title,
    every page whose title ended in it "named" the report, its landing check
    was never made, and it was filed."""
    def publisher_only(words: str) -> bool:
        return set(words.split()) <= vocabulary
    if not stem or publisher_only(stem):
        return False
    return any(same_report(stem, name) for name in page_names
               if name and not publisher_only(name))


_TITLE_TAG = re.compile(r"<title[^>]*>(.*?)</title>", re.I | re.S)
_SITE_NAME = re.compile(
    r"<meta\b(?=[^>]*\bproperty\s*=\s*[\"']og:site_name[\"'])[^>]*\bcontent\s*=\s*"
    r"[\"']([^\"']{1,120})[\"']", re.I)
_H1_TAG = re.compile(r"<h1[^>]*>(.*?)</h1>", re.I | re.S)
# What a page's title puts between the report's name and the site's: "Global
# Steel Market Outlook 2026 — Ferrum Research", "Ferrum | Steel Outlook".
_TITLE_PARTS = re.compile(r"\s+[—–|·•:]\s+|\s+-\s+")
# A part of a title this short names no report on its own (`same_report`).
_TITLE_PART_WORDS = 3


def _years_named(*texts: str) -> set[int]:
    return {int(y) for text in texts for y in _YEAR.findall(text or "")}


_DEFAULT_PORTS = {"http": 80, "https": 443}


def wall_address(url: str) -> str:
    """An address as a wall compares it (L3, the LENIENT half, which fails
    closed): scheme and host in lower case, "http" and "https" one, a leading
    "www." dropped, the default port, the fragment, the QUERY and a trailing
    slash dropped, the path percent-decoded, its dot segments resolved and
    its case folded. A shop linking its report at www.<host> and a search
    listing it at the bare host named one file twice, and the wall that sold
    it did not cover it; so did "?ref=shop", "GSO-2026.pdf" and "gso%2D2026"
    beside "gso-2026.pdf" (round 4). A "download.php?id=1" wall covers "?id=2"
    too, which fails closed. Never E1's: `strict_address`."""
    try:
        parts = urlsplit((url or "").strip())
        port = parts.port
    except ValueError:
        return (url or "").strip().casefold()
    scheme = parts.scheme.lower()
    host = (parts.hostname or "").lower().removeprefix("www.")
    if port and port != _DEFAULT_PORTS.get(scheme):
        host = f"{host}:{port}"
    scheme = "https" if scheme == "http" else scheme
    segments: list[str] = []
    for segment in unquote(parts.path).casefold().split("/"):
        if segment == "..":
            if segments:
                segments.pop()
        elif segment not in ("", "."):
            segments.append(segment)
    return f"{scheme}://{host}/{'/'.join(segments)}".rstrip("/")


def _addresses(urls) -> set[str]:
    return {wall_address(u) for u in urls if u}


# What makes a year on a page NOT the one period it sells: a range ("2025-2030",
# "2025 to 2030", "2024/25"), a horizon ("to 2030", "through 2030", "by 2030"),
# a forecast's phrasing (`confirm._FORECAST_YEAR`). A page that says any of
# these covers every period: "Global Steel Outlook to 2030" sold the 2026
# report its one link led to, and read as the 2030 edition it walled nothing.
_YEAR_RANGE = re.compile(r"(?<!\d)(?:19|20)\d{2}\s*(?:[-–—/]|\bto\b|\bthrough\b|\bthru\b"
                         r"|\buntil\b|\btill\b)\s*(?:(?:19|20)?\d{2})(?!\d)", re.I)
_TO_YEAR = re.compile(r"\b(?:to|through|thru|until|till|by|towards?|horizon)\s+(?:the\s+)?"
                      r"(?:year\s+|end\s+of\s+)?(?:19|20)\d{2}(?!\d)", re.I)


# Round 4, F7: a year that is not a period sold. A release date ("Global Steel
# Outlook | December 2025", "2025-12"), a programme's name ("Vision 2030",
# "Agenda 2030": a capitalised word before the year that is no report's word),
# a "published", "updated" or "released" phrase. Read as the one plain year,
# each narrowed a wall to that year, and the 2026 report was fetched past the
# page selling it and filed.
_NUMERIC_MONTH = re.compile(r"(?<!\d)(?:19|20)\d{2}[-/.](?:0?[1-9]|1[0-2])(?!\d)"
                            r"|(?<!\d)(?:0?[1-9]|1[0-2])[-/.](?:19|20)\d{2}(?!\d)")
_RELEASE_YEAR = re.compile(r"\b(?:published|updated|released|issued)\b[^\n.|—–]{0,25}?"
                           r"(?<!\d)(?:19|20)\d{2}(?!\d)", re.I)
_PROGRAMME_YEAR = re.compile(r"(?<![\w-])([A-Z][A-Za-z]+)\s+(?:19|20)\d{2}(?!\d)")
# The words a report's own title puts before its year: "Outlook 2026".
_PERIOD_WORDS = frozenset({
    "outlook", "outlooks", "report", "reports", "review", "reviews", "study", "survey", "monitor",
    "forecast", "forecasts", "yearbook", "edition", "update", "insight", "insights", "overview",
    "index", "analysis", "market", "markets", "sector", "industry", "prospects", "perspectives",
    "briefing", "bulletin", "guide", "handbook", "almanac", "factbook", "digest", "barometer",
    "tracker", "snapshot", "census", "statistics", "annual", "quarterly", "trends", "summary",
    "data", "factsheet", "scorecard", "ranking", "rankings", "atlas", "compendium", "results",
    "year", "fy"})


def _not_a_plain_year(text: str) -> bool:
    if any(pattern.search(text or "") for pattern in (
            _YEAR_RANGE, _TO_YEAR, _FORECAST_YEAR, _MONTH_YEAR, _NUMERIC_MONTH, _RELEASE_YEAR)):
        return True
    return any(found.group(1).lower() not in _PERIOD_WORDS
               for found in _PROGRAMME_YEAR.finditer(text or ""))


def plain_period(*texts: str) -> int | None:
    """The ONE period `texts` sell, when they name exactly one year as a plain
    year — no range, no horizon, no forecast phrasing, no date, no
    programme's name, no release phrase (F7); None otherwise, which covers
    every period (K-H2: when in doubt, a wall covers)."""
    years = _years_named(*texts)
    if len(years) != 1:
        return None
    if any(_not_a_plain_year(t) for t in texts):
        return None
    return years.pop()


def _address_path(url: str) -> str:
    """An address's path without its UPLOAD FOLDERS (F7): a segment that is a
    year alone, and the month segment after one ("/wp-content/uploads/2025/
    10/"). Read as the report's period, an upload folder's 2025 let a file be
    fetched past the page selling its 2026 edition."""
    try:
        path = unquote(urlsplit(url or "").path)
    except ValueError:
        return ""
    kept: list[str] = []
    after_year = False
    for segment in path.split("/"):
        if re.fullmatch(r"(?:19|20)\d{2}", segment):
            after_year = True
            continue
        if after_year and re.fullmatch(r"\d{1,2}", segment):
            continue
        after_year = False
        kept.append(segment)
    return "/".join(kept)


def address_period(url: str) -> int | None:
    """The one plain year an address spells, as `plain_period` reads it,
    upload folders left out (F7)."""
    return plain_period(re.sub(r"[-_+]+", " ", _address_path(url)))


def report_years(title: str, urls=()) -> set[int]:
    """The period(s) a report is OF, for a wall that names a year: the years
    its title names, else, for a report not read yet, those its address
    spells, upload folders left out; none when it says none (undated, which
    every wall covers). Once its file is read, the cover's title alone
    (`urls` empty): a report whose cover prints no year is covered by a page
    selling it by name whatever year that page names, and never by its
    publication year (F7) — dated by it, "Global Steel Outlook" published in
    2025 was neither refused nor withdrawn by the page selling "Global Steel
    Outlook 2026". The title first, because an outlook titled 2026 is often
    published the October before."""
    years = _years_named(title)
    if not years:
        years = _years_named(*(_address_path(url) for url in urls))
    return years


def _page_headings(html: str) -> list[str]:
    """A page's own <title> and <h1>, as text."""
    out = []
    for tag in (_TITLE_TAG, _H1_TAG):
        found = tag.search(html or "")
        if found:
            out.append(html_to_text(found.group(1)))
    return out


def page_title_stems(html: str, site_key: str = "") -> tuple[set[str], set[int]]:
    """The reports a page's own <title> and <h1> NAME, as title stems, and the
    years they name. Each title whole, and each part of it long enough to
    name a report, so "Global Steel Market Outlook 2026 — Ferrum Research"
    names "global steel market outlook"; never a part, or a whole title,
    that is only the publisher's own name (its domain's words)."""
    publisher = set(publisher_words(site_key) or CORPORATE_WORDS)
    stems: set[str] = set()
    years: set[int] = set()
    for text in _page_headings(html):
        years |= _years_named(text)
        parts = _TITLE_PARTS.split(text)
        for stem in {title_stem(text), *(title_stem(part) for part in parts
                                         if len(parts) > 1)}:
            words = stem.split()
            if not words or set(words) <= publisher:
                continue
            if stem == title_stem(text) or len(words) >= _TITLE_PART_WORDS:
                stems.add(stem)
    return stems, years


def _report_files(html: str, page_url: str) -> set[str]:
    parser = _OfferedLinks()
    try:
        parser.feed(html or "")
        parser.close()
    except Exception:  # malformed markup: what was parsed
        pass
    parser._close()
    files = set()
    for href, _text in parser.links:
        try:
            absolute = urljoin(page_url, href.strip()).split("#", 1)[0]
            path = unquote(urlsplit(absolute).path).lower()
        except ValueError:
            continue
        if path.endswith(_REPORT_EXTENSIONS):
            files.add(absolute)
    return files


def page_offers(html: str, page_url: str,
                site_key: str = "") -> tuple[set[str], set[int], set[str], int | None]:
    """What a wall met on a page covers (R1 check 4): only the reports that
    page SELLS. (a) The reports its own title or heading names, as stems —
    in the one period its title and heading name, when they name exactly one
    plain year (`plain_period`) — and (b) the one report file it links when
    it links only one, whatever the years: then it is that one report's page.
    Returns (stems, years named, sold, period). A host's ROOT is read the
    same way (K-M1): a home page selling the one report it links walls that
    report, and a root that links two report files or more walls none of them
    by (b) — a publisher links its free reports from its home page as a matter
    of course. Generic shop wording on a catalogue walls no report by itself:
    it links many files and names none of them."""
    stems, years = page_title_stems(html, site_key)
    files = _report_files(html, page_url)
    sold = files if len(files) == 1 else set()
    return stems, years, sold, plain_period(*_page_headings(html))


def pdf_dates(content: bytes) -> list[str]:
    """A PDF's own creation and modification dates, "YYYY-MM-DD", creation
    first; [] for anything else, or a PDF that records neither."""
    if not (content or b"")[:1024].lstrip().startswith(b"%PDF-"):
        return []
    try:
        from pypdf import PdfReader
        info = PdfReader(io.BytesIO(content)).metadata or {}
    except Exception:  # an unreadable info dictionary dates nothing
        return []
    dates = []
    for key in ("/CreationDate", "/ModDate"):
        found = re.match(r"\s*(?:D:)?((?:19|20)\d{2})(\d{2})?(\d{2})?", str(info.get(key) or ""))
        if found:
            dates.append("-".join(part for part in found.groups() if part))
    return dates


# A file's /Title that is a tool's or a file's name, not the report's.
_NOT_A_TITLE = re.compile(r"^\s*(?:microsoft\s+\w+\s*-|untitled\b|document\d*$|slide\s*\d*$)"
                          r"|\.(?:docx?|pdf|indd|pptx?|xlsx?)\s*$", re.I)


def pdf_title(content: bytes) -> str:
    """A PDF's own /Title, as its publisher set it; "" for anything else, a
    PDF that sets none, or one whose /Title names a tool or a file."""
    if not (content or b"")[:1024].lstrip().startswith(b"%PDF-"):
        return ""
    try:
        from pypdf import PdfReader
        info = PdfReader(io.BytesIO(content)).metadata or {}
        title = " ".join(str(info.get("/Title") or "").split())[:300]
    except Exception:  # an unreadable info dictionary names nothing
        return ""
    return "" if _NOT_A_TITLE.search(title) else title


def report_stems(cover, *, meta_title: str = "", urls=()) -> set[str]:
    """EVERY title stem a report is known by (K-H4): its title line's, every
    other cover line's that reads as a title and is no imprint line or the
    publisher's name by its host's words — banners among them (round 4, F1)
    — (`confirm.read_cover`), its file's own /Title's, and its addresses'.
    Every wall is checked against all of them: known by its first two-word
    cover line alone, a report under a series banner was "industry insight"
    to every wall, and the page selling it walled nothing; with a title in
    capitals left out as a banner, the page selling "Steel Outlook 2026"
    walled nothing either. A stem only widens what a wall covers."""
    texts = [cover.title, *cover.others, *cover.known, meta_title]
    return ({title_stem(t) for t in texts if t} | {_url_stem(u) for u in urls if u}) - {""}


_MONTH_NUMBER = {name: n for n, names in enumerate(
    [("jan", "january"), ("feb", "february"), ("mar", "march"), ("apr", "april"), ("may",),
     ("jun", "june"), ("jul", "july"), ("aug", "august"), ("sep", "sept", "september"),
     ("oct", "october"), ("nov", "november"), ("dec", "december")], 1) for name in names}
_MONTH_YEAR = re.compile(r"\b(" + "|".join(sorted(_MONTH_NUMBER, key=len, reverse=True))
                         + r")\.?\s+(?:\d{1,2},?\s+)?((?:19|20)\d{2})\b", re.I)


def published_on(text: str, dates: list[str], year: int) -> str:
    """When in `year` the report was published, as far as it says: the file's
    own date in that year, else a "<Month> <year>" on its cover; "" when it
    says only the year. What tells a same-year reissue from the edition it
    corrects."""
    for date in dates:
        if date.startswith(f"{year}-"):
            return date
    for line in _title_region(text or ""):
        for month, found_year in _MONTH_YEAR.findall(line):
            if int(found_year) == year:
                return f"{year}-{_MONTH_NUMBER[month.lower()]:02d}"
    return ""


# The names a market is written under, for a report's scope: the gate's fifty
# countries by their own names and the names they are also written under, and
# the markets a Gulf bank's industry reports cover that the gate does not list
# (curated from memory, unverified). A report on Qatar alone named none of the
# fifty, and so read as global. Names that are also ordinary words or people
# ("Jordan", "Georgia", "Chad") are left out: a missed market reads as global,
# a false one keeps a report from the cases it belongs to.
_SCOPE_ALIASES = {
    "AE": ("uae", "dubai", "abu dhabi", "sharjah"), "US": ("usa", "united states of america"),
    "GB": ("uk", "great britain", "britain"), "KR": ("korea", "republic of korea"),
    "SA": ("ksa", "saudi", "riyadh", "jeddah"), "CZ": ("czechia",),
    "RU": ("russian federation",), "TR": ("turkiye", "türkiye"), "VN": ("viet nam",),
    "NL": ("holland",), "CN": ("prc", "mainland china"), "HK": ("hong kong sar",)}
# Of those, the ones that are also a NATIONALITY used as an adjective —
# "Saudi buyers", "Saudi investors" — and so name no market in a report's
# body: a Dubai report that named its buyers' nationalities was scoped to
# India, the UK and Russia. Read in a title, where "Saudi Steel Market" is
# the market's own name.
_DEMONYM_ALIASES = frozenset({"saudi"})
_SCOPE_MORE = {
    "QA": ("qatar",), "KW": ("kuwait",), "OM": ("oman",), "BH": ("bahrain",), "IQ": ("iraq",),
    "IR": ("iran",), "LB": ("lebanon",), "MA": ("morocco",), "DZ": ("algeria",),
    "TN": ("tunisia",), "KE": ("kenya",), "ET": ("ethiopia",), "GH": ("ghana",),
    "TZ": ("tanzania",), "NZ": ("new zealand",), "GR": ("greece",), "HU": ("hungary",),
    "UA": ("ukraine",), "LK": ("sri lanka",), "NP": ("nepal",), "UZ": ("uzbekistan",),
    "LU": ("luxembourg",), "SK": ("slovakia",), "BG": ("bulgaria",), "HR": ("croatia",),
    "RS": ("serbia",), "CY": ("cyprus",), "EC": ("ecuador",), "VE": ("venezuela",),
    "UY": ("uruguay",), "AO": ("angola",),
    # Jordan by its capital and its formal name only: "Jordan" is a person
    "JO": ("amman", "hashemite kingdom of jordan")}
# A market's capital and its major commercial cities (L5), from memory and
# UNVERIFIED. A "Doha Hotel Market Review" named no market and was global.
# Left out: the cities a commodity price, an exchange or a benchmark is named
# after (London, New York, Tokyo, Shanghai, Rotterdam, Johannesburg, Chicago,
# Frankfurt, Zurich), which a global steel or metals report names on every
# page, and the cities that are people's or other places' names (Paris,
# Sydney, Lima, Santiago, Victoria). Singapore is its country's own name.
_SCOPE_CITIES = {
    "QA": ("doha",), "SA": ("dammam",), "KW": ("kuwait city",), "BH": ("manama",),
    "OM": ("muscat",), "EG": ("cairo",), "IN": ("mumbai", "new delhi", "bengaluru", "bangalore"),
    "PK": ("karachi", "lahore", "islamabad"), "BD": ("dhaka",), "NG": ("lagos", "abuja"),
    "KE": ("nairobi",), "ID": ("jakarta",), "MY": ("kuala lumpur",), "TH": ("bangkok",),
    "PH": ("manila",), "VN": ("hanoi", "ho chi minh city"), "KR": ("seoul",), "TW": ("taipei",),
    "KZ": ("almaty", "astana"), "TR": ("istanbul", "ankara"), "IL": ("tel aviv",),
    "CO": ("bogota", "bogotá"), "AR": ("buenos aires",), "BR": ("sao paulo", "são paulo"),
    "MX": ("mexico city",), "MA": ("casablanca", "rabat"), "DZ": ("algiers",),
    "TN": ("tunis",), "LB": ("beirut",), "IQ": ("baghdad",), "LK": ("colombo",),
    "NP": ("kathmandu",), "ET": ("addis ababa",), "GH": ("accra",), "AO": ("luanda",)}
# The regions a Gulf bank's industry reports are written about (K-M5), from
# memory and UNVERIFIED: a region's members, in the order they are scoped.
# Read as no market, a GCC report naming its six markets was global, and was
# filed into a US case.
_GCC = ("AE", "SA", "QA", "KW", "BH", "OM")
_REGIONS = {
    # "the gulf" by the pattern below, never the Gulf of Mexico or the Gulf Coast
    "GCC": (("gcc", "gulf cooperation council", "arabian gulf", "persian gulf", "gulf states",
             "gulf region", "gulf countries"), _GCC),
    "MENA": (("mena", "middle east and north africa"),
             (*_GCC, "EG", "JO", "LB", "MA", "TN", "DZ", "IQ")),
    "ASEAN": (("asean",), ("SG", "MY", "ID", "TH", "PH", "VN")),
}
# The words that make a country's name part of an ORGANISATION's on a title
# line (L4): "Kuwait Financial Centre", "Qatar Central Bank", "Bank of
# England" name who wrote or is written about, not the market a report covers.
_ORGANISATION = ("centre", "center", "bank", "authority", "ministry", "council", "chamber",
                 "agency", "fund")


def _scope_names() -> dict[str, tuple[str, ...]]:
    names = {row["iso2"]: (plain_words(row["name"]), *_SCOPE_ALIASES.get(row["iso2"], ()))
             for row in C.COUNTRIES}
    names.update(_SCOPE_MORE)
    for iso, cities in _SCOPE_CITIES.items():
        names[iso] = (*names.get(iso, ()), *cities)
    return names


def _scope_pattern(names) -> re.Pattern[str] | None:
    names = [n for n in names if n]
    return re.compile(r"\b(?:" + "|".join(re.escape(n) for n in sorted(names, key=len,
                                                                          reverse=True))
                      + r")\b") if names else None


_SCOPE_NAMES = _scope_names()
_SCOPE_PATTERNS = {iso: _scope_pattern(names) for iso, names in _SCOPE_NAMES.items()}
# Only the members the scope reader knows.
_REGION_MEMBERS = {region: tuple(iso for iso in members if iso in _SCOPE_NAMES)
                   for region, (_names, members) in _REGIONS.items()}
_REGION_PATTERNS = {region: _scope_pattern(names) for region, (names, _m) in _REGIONS.items()}
# "The Gulf" is the GCC only when no "of" or "Coast" follows it (round 4): read
# by its words alone, "Offshore Drilling in the Gulf of Mexico" was scoped to
# the six GCC markets and Mexico, and "Petrochemicals on the Gulf Coast" to the
# GCC. "Gulf of Thailand" and "Gulf of Guinea" never count either.
_REGION_PATTERNS["GCC"] = re.compile(
    _REGION_PATTERNS["GCC"].pattern + r"|\bthe\s+gulf\b(?!\s+(?:of|coast)\b)")
_ANY_MARKET = "|".join(re.escape(n) for n in sorted(
    {n for names in _SCOPE_NAMES.values() for n in names if n}, key=len, reverse=True))
_ORG_WORDS = "|".join(_ORGANISATION)
# A market's name inside an organisation's: followed within two words by one
# of `_ORGANISATION`, or after "<organisation> of (the)".
_IN_ORGANISATION = re.compile(
    rf"\b(?:{_ANY_MARKET})(?:\s+\w+){{0,2}}?\s+(?:{_ORG_WORDS})\b"
    rf"|\b(?:{_ORG_WORDS})\s+of\s+(?:the\s+)?(?:{_ANY_MARKET})\b")
# In a report's body a market is its NAME, never a nationality (above).
_BODY_PATTERNS = {iso: pattern for iso, pattern in (
    (iso, _scope_pattern([n for n in names if n not in _DEMONYM_ALIASES]))
    for iso, names in _SCOPE_NAMES.items()) if pattern is not None}
# How far into a report its markets are read when its title names none: the
# cover, the contents and the opening page. Further in, a market report names
# its trading partners.
_SCOPE_CHARS = 6_000
# Naming this many markets is covering the world, not a region of it.
GLOBAL_AT = 4
# A market the body names fewer times than this is one it mentions, not one it
# covers: a UAE report's line on its buyers from India, the UK and Russia, or
# on its suppliers in China, India and Turkey.
_SCOPE_MENTIONS = 2
_GLOBAL_TITLE = re.compile(r"\b(?:global|world|worldwide)\b", re.I)
_ADDRESS = re.compile(r"\S+@\S+|\b(?:https?://|www\.)\S+"
                      r"|\b[\w-]+(?:\.[\w-]+)*\.[a-z]{2,}\b(?:/\S*)?", re.I)
# A line of an address, a contact block or a company's registration: it says
# where the PUBLISHER is, never which market the report covers. "Published by
# Ferrum Research Ltd, 1 Fleet Street, London, United Kingdom" scoped a UAE
# report to the UK, and a UK case was filed it.
_ADDRESS_LINE = re.compile(
    r"\S+@\S+|\b(?:https?://|www\.)|\b(?:tel|telephone|fax|phone)\b\.?"
    r"|\bp\.?\s?o\.?\s+box\b|\b(?:floor|street|road|suite)\b|\bst\.\s"
    r"|\b(?:ltd|limited|llc|inc|gmbh|plc)\b\.?|\bregistered\b|\bcopyright\b|©|\(c\)"
    r"|\b(?:post\s?code|postal\s+code|zip\s+code|pin\s+code)\b", re.I)
# A postcode, in capitals as an address writes one: the UK's ("EC4Y 1AA") or a
# US state's ZIP ("NY 10001"). Case-sensitive, so "CO2 3Mt" is not one.
_POSTCODE = re.compile(r"\b[A-Z]{1,2}\d[A-Z\d]?\s\d[A-Z]{2}\b|\b[A-Z]{2}\s\d{5}(?:-\d{4})?\b")
# Where a publisher's IMPRINT begins: every line of it — its address, the
# country it is registered in — is the publisher's, not the report's.
_IMPRINT_START = re.compile(
    r"^\s*(?:published\s+by|publisher\s*:|printed\s+(?:by|in)|©|\(c\)|copyright|all\s+rights"
    r"\s+reserved|isbn|issn|imprint|contact\s+us|our\s+offices?|head\s+office"
    r"|registered\s+office)\b", re.I)
# An imprint block's further lines: short, as an address's are; the first
# long line is the report again. At most this many follow the line it starts on.
_IMPRINT_LINE_CHARS = 60
_IMPRINT_MORE = 6


def _named(pattern_by_iso: dict, text: str) -> list[tuple[int, int, str]]:
    """(first position, mentions, iso) for every market `text` names."""
    out = []
    for iso, pattern in pattern_by_iso.items():
        if pattern is None:
            continue
        found = list(pattern.finditer(text))
        if found:
            out.append((found[0].start(), len(found), iso))
    return sorted(out)


def _without_addresses(text: str) -> str:
    """`text` with its address, contact and registration lines and every line
    of a publisher's imprint block taken out."""
    kept: list[str] = []
    block = 0
    for line in text.splitlines():
        stripped = line.strip()
        if _IMPRINT_START.match(stripped):
            block = _IMPRINT_MORE
            continue
        if block and stripped and len(stripped) <= _IMPRINT_LINE_CHARS:
            block -= 1
            continue
        block = 0
        if _ADDRESS_LINE.search(stripped) or _POSTCODE.search(stripped):
            continue
        kept.append(line)
    return "\n".join(kept)


def report_scope(text: str, publisher: str = "", names=()) -> list[str]:
    """The markets a report covers (R3 sharing), read from its TITLE LINE
    first (`read_cover`, so a series banner or the publisher's name above
    the title is not it): [] for a GLOBAL report — one whose title says
    global or world; the countries and the REGIONS' members its title names,
    exactly, when it names any (aliases and capitals included: Dubai and
    Abu Dhabi are the UAE's, Doha Qatar's, KSA Saudi Arabia's; a GCC report
    the six GCC markets'), never a country inside an organisation's name
    ("Kuwait Financial Centre"); and only when the title names none, the
    countries the opening NAMES — never in an address, a contact or an
    imprint line, never by a nationality — at least twice each, in the order
    it first names them: none is global, and `GLOBAL_AT` or more is global
    unless every one of them is a member of one region (`_REGIONS`), when it
    is those. Read from the whole opening, a UAE report was scoped to the
    United Kingdom by its publisher's address, to India, the UK and Russia by
    its buyers' nationalities, and made global by its three suppliers; read
    as no market, a GCC report naming its six markets was global."""
    title = read_cover(text or "", publisher, names).title
    if _GLOBAL_TITLE.search(title):
        return []
    plain_title = _IN_ORGANISATION.sub(" ", plain_words(_ADDRESS.sub(" ", title)))
    named = [(at, iso) for at, _n, iso in _named(_SCOPE_PATTERNS, plain_title)]
    for region, pattern in _REGION_PATTERNS.items():
        found = pattern.search(plain_title) if pattern is not None else None
        if found:
            named += [(found.start(), iso) for iso in _REGION_MEMBERS[region]]
    if named:
        return list(dict.fromkeys(iso for _at, iso in sorted(named, key=lambda n: n[0])))
    # an address names no market: "ferrum-research.co.uk" read as words is "uk"
    body = _without_addresses((text or "")[:_SCOPE_CHARS])
    opening = plain_words(_ADDRESS.sub(" ", body))
    countries = [iso for _at, mentions, iso in _named(_BODY_PATTERNS, opening)
                 if mentions >= _SCOPE_MENTIONS]
    if len(countries) >= GLOBAL_AT and any(set(countries) <= set(members)
                                           for members in _REGION_MEMBERS.values()):
        return countries
    return countries if 0 < len(countries) < GLOBAL_AT else []


def document_label(entry: dict) -> tuple[str, str]:
    """What a case's copy of a library report is called (traceability): its
    period label and its filename, each carrying the period, the publisher's
    host and the title's stem — "2026 ferrum-research.example
    global-steel-outlook", "ferrum-research.example_global-steel-outlook_2026.pdf".
    Labelled by its year alone, every report of one year was one source to
    the drafter, to the figure tracer and to the Sources appendix, and none of
    them named a publisher. The period leads, so a case's reports still sort
    by year. EVERY label ends, as its filename does, with "-" and the first
    six hex characters of the report's sha256 (L6): with the hash only on a
    label cut to fit, a January and a March monitor of one host, stem and
    year were one label and one filename in one case, and one source again.
    Fitted to the 64 characters a tag's period label holds by shortening the
    stem first; only a host that leaves the stem fewer than `_LABEL_STEM_MIN`
    characters is shortened itself."""
    host = E._bare_host(E._wire_host(entry.get("publisher_host") or "")) or "unknown-publisher"
    period = entry.get("period") or "undated"
    slug = "-".join((entry.get("title_stem") or title_stem(entry.get("title") or "")).split())
    ext = PurePosixPath(entry.get("filename") or "").suffix.lower()
    ext = ext if ext in _REPORT_EXTENSIONS else ".pdf"
    digest = (entry.get("sha256") or hashlib.sha256(
        f"{host} {entry.get('title') or ''}".encode("utf-8")).hexdigest())[:6]
    suffix = f"-{digest}"
    room = _LABEL_CHARS - len(period) - len(host) - len(suffix) - 2
    if room < _LABEL_STEM_MIN:
        # the host alone leaves the title too little: the host gives way
        room = min(len(slug), _LABEL_STEM_MIN)
        host = host[:max(_LABEL_CHARS - len(period) - room - len(suffix) - 2, 1)].rstrip(".-")
    slug = _cut(slug, room)
    label = " ".join(part for part in (period, host, slug) if part) + suffix
    name = "_".join(part for part in (host, slug, period) if part) + suffix
    return label[:_LABEL_CHARS], E._safe_filename(f"{name}{ext}", "industry-report")


# The characters a tag's period label holds, and the fewest a shortened label
# keeps of the title before the publisher's host is shortened instead.
_LABEL_CHARS = 64
_LABEL_STEM_MIN = 8


def _cut(slug: str, room: int) -> str:
    """`slug` cut to `room` characters, at a word's end where one falls inside."""
    if len(slug) <= room:
        return slug
    cut = slug[:max(room, 0)]
    return cut.rsplit("-", 1)[0] if "-" in cut else cut


def default_industry_search(settings):
    """The industry search through the market lookup's own SerpApi client and
    configuration (R5): one vendor account, one set of refusals, one cool-down."""
    def run(fetcher, *, query: str, country: str) -> list[Candidate]:
        return lookup.search(fetcher, query=query, **E.serpapi_config(settings, country))
    return run


# ------------------------------------------------------------ the engine

class IndustryEngine:
    """The industry lookup's runner. The same collaborators as the entity
    engine, so a test counts the same outside calls."""

    def __init__(self, settings, session_factory, collaborators: E.Collaborators):
        self.settings = settings
        self.sessions = session_factory
        self.c = collaborators

    def demo(self) -> bool:
        return bool(self.settings.resolved_retrieval_demo_clear_all())

    def run(self, lookup_id: str) -> None:
        """Run one industry lookup to its end. Never raises, for the reason
        the entity lookup never does: a lookup left `running` is a request
        nobody will answer."""
        _IndustryRun(self, lookup_id).execute()

    def start(self, lookup_id: str) -> None:
        if self.settings.retrieval_run_inline:
            self.run(lookup_id)
            return
        threading.Thread(target=self.run, args=(lookup_id,), name=f"industry-{lookup_id[:8]}",
                         daemon=True).start()


class _PublisherStop(Exception):
    """This publisher is asked nothing more: it put up a barrier now, or one an
    earlier lookup met is still remembered. Raised, as `_Halt` is, so no code
    path can send it one more request; caught per candidate, because the next
    publisher is somebody else and is judged on its own."""

    def __init__(self, code: str, reason: str):
        super().__init__(reason)
        self.code, self.reason = code, reason


class _Skip(Exception):
    """This candidate is not filed, for `reason`; `receipt_id` when a download
    was made, which every download has (R8). `status`, the HTTP status of a
    page that could not be fetched, when there was one."""

    def __init__(self, code: str, reason: str, receipt_id: str | None = None, *,
                 status: int | None = None, wall: "_Wall | None" = None, sha256: str = ""):
        super().__init__(reason)
        self.code, self.reason, self.receipt_id = code, reason, receipt_id
        self.status = status
        # the wall an HTTP 402 made, for a landing check that met it
        self.wall = wall
        # the bytes a download was refused with once they were read, whose
        # evidence the lookup keeps (`_Unfiled`)
        self.sha256 = sha256


@dataclass
class _Unfiled:
    """A download this lookup read — its sha256 known — and then refused
    for a reason that is not about a sale: too old by the floor, off its
    topic, out of its scope, not a full report, no period. A report is its
    bytes (round 5), so what the lookup met for these bytes still speaks for
    every library entry of them: the doubt on each page in front of them, the
    file's own licence conflict or sample wording, a selling page linking or
    printing them, and a wall covering an address they were read at. Kept
    only on the row, all of it died with the skip, and an entry of the same
    bytes at its old address — stale, so a longer validity rule could revive
    it, or active in another industry — went on being filed over it (V2-1).
    Applied with the lookup's other doubts once every candidate is decided
    (`_refuse_walled`, `_hold_unfiled`), so a wall met later still withdraws
    first."""
    sha256: str
    key: str
    addresses: set[str] = field(default_factory=set)
    stems: set[str] = field(default_factory=set)
    years: set[int] = field(default_factory=set)
    doubts: list[tuple[str, str]] = field(default_factory=list)


@dataclass
class _Confirmed:
    """A report the lookup has decided on — every check passed, confirmed,
    in this lookup's scope — and not yet filed: nothing is filed until every
    candidate is decided (evaluate, then file)."""
    url: str                # the search result it was reached through
    download: E._Download
    rendering: E.Rendering
    year: int
    title: str
    stem: str
    sha256: str
    notes: list[str]
    site: E._Site
    countries: list[str]
    published_on: str
    # the period(s) it is of, for a wall that names a year (`report_years`)
    years: set[int] = field(default_factory=set)
    # EVERY title stem it is known by (K-H4, `report_stems`): its title
    # line's, its other cover lines', its file's own /Title, its address's.
    # Every wall is checked against all of them, and any match covers. The
    # cover's printed title line and the file's /Title, for the landing
    # check's searches.
    stems: set[str] = field(default_factory=set)
    title_line: str = ""
    meta_title: str = ""
    # the title block's other title lines and banners, searched for after the
    # title line (round 4, F5); and the words of the publisher's own name
    # (its host's, its cover's publisher lines', its pages' site name), which
    # name no report (F9)
    cover_lines: tuple[str, ...] = ()
    publisher_vocabulary: frozenset[str] = frozenset()
    # NAMED: reached through a page read in front of it whose own title or
    # heading names it, so the page that would sell it has been read. Every
    # other report — linked directly, or from a page that is not its own —
    # is put through the landing check before it is filed, and `landing` is
    # what that check found, or `unchecked` the (code, reason) it could not
    # be made for, which keeps the report out (J-N1).
    named: bool = False
    landing: str | None = None
    unchecked: tuple[str, str] | None = None
    # THE OUTCOME LATTICE (round 4). `e1`: a page of the publisher's own that
    # sells nothing, carries no doubt and links this exact file — the walk's
    # landing page, the host's root in front of a direct link, or a page the
    # landing check read — the positive evidence of a free release a filing
    # needs, unless `open_line` (E2) is the file's own. `doubts`: each reason
    # to hold it met so far, as (code, detail); `addresses`, every address
    # it was asked for or reached at.
    e1: str | None = None
    open_line: str = ""
    doubts: list[tuple[str, str]] = field(default_factory=list)
    addresses: set[str] = field(default_factory=set)


class _Slot(dict):
    """The place in the lookup's rows of a report the library already held
    when it was found by its address, kept until that row is decided
    (`_IndustryRun._decide_known`), so the rows stay in the order the reports
    were met."""


@dataclass
class _Front:
    """The page in front of a report as the walk read it (round 4): its
    address; whether it is the walk's LANDING page, or the host's root in
    front of a report the search linked directly; whether it is CLEAN — no
    sale wording, no doubt signal; the doubt it carries; and every address
    it links. A clean front page that links the report's exact address is
    E1, the publisher's own page offering the file and selling nothing."""
    url: str
    landing: bool
    clean: bool
    doubt: str | None
    links: set[str]


@dataclass
class _Wall:
    """A paywall in front of a report (R1 check 4): where it was met, the
    words that made it one, and the reports it covers on the publisher's
    registrable domain `key` — only those the page SELLS (`page_offers`):
    `urls`, the addresses walled themselves (the page, a file request it
    answered, a URL that answered 402); `stems`, the reports its own title or
    heading names; `sold`, the one report file it links when it links only
    one; `years`, the years its title or heading names; `period`, the one
    plain year they name, when they name exactly one (`plain_period`), the
    only year a wall is ever narrowed by. A licensed copy (`what` "copy")
    walls its own file alone, by its addresses and `sha256`: walled by its
    title stem, a CC-BY edition withdrew the free edition before it.
    `lookup_id` and `met_at` are an earlier lookup's when it is remembered
    rather than met now."""
    key: str
    url: str
    quote: str
    urls: set[str]
    stems: set[str]
    sold: set[str] = field(default_factory=set)
    years: set[int] = field(default_factory=set)
    sha256: str = ""
    what: str = "page"
    lookup_id: str = ""
    met_at: datetime | None = None
    period: int | None = None
    # every report file the page links (round 4, rule (c))
    files: set[str] = field(default_factory=set)
    # the bytes a lookup downloaded and refused under this wall, whatever its
    # kind (round 5, N-M6), and the id of the stored record an earlier
    # lookup's wall is read from, which they are added to
    refused: set[str] = field(default_factory=set)
    record_id: str = ""
    # the page's whole text as title stems are written (`_stem_text`), for
    # a wall THIS lookup met on a page it read (round 5, N-L1): a selling
    # page that prints a report's title holds it, wherever the lookup read
    # it; never stored, so an earlier lookup's wall prints nothing
    printed: str = ""

    @property
    def on_root(self) -> bool:
        """Met on a host's root, which links a publisher's free reports as a
        matter of course: rule (c) never holds a report by a root's links."""
        try:
            return urlsplit(self.url).path in ("", "/")
        except ValueError:
            return False

    def links_among_others(self, urls) -> bool:
        """Rule (c), a DOUBT and never a wall: a page that sells, is not the
        host's root, and links one of `urls` among two or more report files.
        Compared strictly and as a wall compares, so a link written another
        way still holds the report."""
        if self.what != "page" or self.on_root or len(self.files) < 2:
            return False
        return bool((_strict(urls) & _strict(self.files))
                    or (_addresses(urls) & _addresses(self.files)))

    def covers(self, key: str, *, urls=(), stems=(), years=(), sha256: str = "") -> bool:
        """FAILS CLOSED (K-H2). The report's own address walled, then (b) the
        one report file the page sells, cover it whatever the years; only
        then (a), a stem the page's title or heading names, and only (a) is
        narrowed by the period: when the page names exactly one plain year
        and the report is of exactly one other year. With the period read
        first, "Global Steel Outlook to 2030" (or "2025–2030") selling the one
        file it linked covered nothing for the 2026 report at that link, and
        the report was fetched past its sale and filed. Addresses compare as
        `wall_address` writes them.

        A report is its bytes (round 5, N-M6): the bytes this wall refused —
        and a licensed copy's own — are covered at any address, on any
        domain, whatever kind of wall it is. Compared for a licensed copy
        alone, a file refused at one address stayed active at another, was
        filed into the very case whose lookup refused it, and was approved."""
        if sha256 and (sha256 in self.refused or (self.what == "copy" and sha256 == self.sha256)):
            return True
        if key != self.key:
            return False
        mine = _addresses(urls)
        if mine & _addresses(self.urls):
            return True
        if self.what == "copy":
            return False
        if mine & _addresses(self.sold):
            return True
        if not any(same_report(stem, theirs) for stem in stems if stem for theirs in self.stems):
            return False
        # (a) only: a page selling the 2026 edition by name, and naming no
        # other year, does not wall the free 2025 edition
        years = set(years)
        return not (self.period is not None and len(years) == 1 and self.period not in years)

    @property
    def where(self) -> str:
        if self.what == "copy":
            return f"the report's own first pages ({self.url}) say it is a licensed copy"
        return f"{self.url} is a paywall"

    def reason(self, *, earlier: bool = False) -> str:
        when = (f", met by industry lookup {self.lookup_id} on {E._minute(self.met_at)}"
                if earlier and self.lookup_id else "")
        return (f"{self.where} ('{self.quote}'){when}: a paid report is not a free release, so "
                "it is not fetched or filed (R1 check 4)")


class _IndustryRun(E._Run):
    """One industry lookup. A `_Run`, for its fetcher, its site screen, its
    robots and terms reading and its barrier memory; its own flow and record."""

    LOOKUP_MODEL = IndustryLookup
    # The published `industry_report` validity rule (ADR-0041), read once at
    # the start of the flow; None when none is published, when the master
    # could not be read, or when there is no master to ask, and the setting
    # then decides the year floor.
    validity_rule: "V.Rule | None" = None

    def __init__(self, engine: IndustryEngine, lookup_id: str):
        self.e = engine
        self.c = engine.c
        self.s = engine.settings
        self.lookup_id = lookup_id
        self.now = E._aware(self.c.now())
        with engine.sessions() as db:
            row = db.get(IndustryLookup, lookup_id)
            self.case_id, self.case_owner = row.case_id, row.case_owner
            self.requested_by = row.requested_by
            self.request = dict(row.request or {})
            self.industry_code, self.industry_name = row.industry_code, row.industry_name
            self.iso = (row.country or "").upper()
            self.global_only = row.is_global
            correlation = row.correlation_id
        if correlation:
            set_correlation_id(correlation)
        self.principal = Principal(sub=self.request.get("requested_sub") or self.requested_by,
                                   username=self.requested_by,
                                   roles=list(self.request.get("requested_roles") or []))
        # The engine's entity state, empty: no kind is pending, so the entity
        # bookkeeping the shared checks touch (miss, flag) records nothing.
        self.party_id = None
        self.kinds: list[str] = []
        self.entity = {"legal_name": "", "country": self.iso or None}
        self._fresh_state()
        self.sector_name = str(self.request.get("sector_name") or "")
        self.refresh = bool(self.request.get("refresh"))
        self.max_reports = int(self.request.get("max_reports") or 0) or None
        self.want = self.max_reports or int(self.s.retrieval_industry_min_reports)
        self.keywords = name_keywords(self.industry_name, self.sector_name)
        self.country_name = ""
        self.filed: list[dict] = []
        self.skipped: list[dict] = []
        self.from_library = 0
        self.fetched = 0
        # Reports of this industry the case holds once the lookup is done:
        # filed now, or already there.
        self.in_case = 0
        self.unsearchable = False
        self.publisher_barriers: list[tuple[Barrier, datetime, str]] = []
        # Publishers whose terms said no on this lookup: asked nothing more.
        self.publisher_no: dict[str, tuple[str, str]] = {}
        self.licence: dict[str, list[str]] = {}
        # Pages that could not be read on this lookup, by URL, with why.
        self.failed_pages: dict[str, _Skip] = {}
        # EVALUATE, THEN FILE. The library entries this lookup will file and the
        # reports it found and confirmed, decided in full before any is filed:
        # filed as each was decided, a report was in the case and the library
        # before the page that sold it was read, and search order decided it.
        self.plan: list[dict] = []
        self.found: list[_Confirmed] = []
        # The paywalls met on this lookup, and those earlier lookups met, by
        # the publisher's registrable domain.
        self.walls: list[_Wall] = []
        self._earlier_walls: dict[str, list[_Wall]] = {}
        self.withdrawn: set[str] = set()
        self.withdrawals: list[dict] = []
        # Pages this lookup has read, by the address asked for, so a landing
        # check does not ask a publisher for a page twice.
        self.read_pages: dict[str, object] = {}
        # Why the search vendor cannot be asked again on this lookup — it
        # refused, or could not answer — so a landing check sends it nothing
        # and fails closed instead.
        self.vendor_down: str | None = None
        # The library entries this lookup HELD for an analyst (round 4), each
        # once, in the order held: filed into no case, counted toward nothing.
        self.held_ids: list[str] = []
        # Every library entry this lookup MOVED, for its audit event (round
        # 10, X2): to held by a doubt (`_hold_entry`, from any path), with
        # its reason; to superseded by a later edition it filed; and to stale
        # by the age setting where no rule is published, when no validity
        # event is written. Said only in the notes, a report that left every
        # new case was named in no event of the lookup that moved it.
        self.library_held: list[dict] = []
        self.library_superseded: list[str] = []
        self.library_stale: list[str] = []
        # Every report address this lookup has fetched, written strictly
        # (`strict_address`), and the report it became (None when it became
        # none): a file is fetched at most once per address per lookup.
        # Reached again, through a page or listed directly, the second way it
        # was reached is read as evidence about the first download, and
        # nothing more is sent. Strictly, because keyed as a wall reads an
        # address, "?id=2" would go unfetched once "?id=1" had been.
        self.fetched_files: dict[str, _Confirmed | None] = {}
        # A REPORT IS ITS BYTES ACROSS THE LIBRARY (round 5). The sha256 of
        # every download this lookup refused under a wall, whose library
        # entries it files into no case (N-M6); the earlier lookups' walls
        # that refused bytes, read once; the doubt met on the page in front of
        # each report address, written strictly, which reaches a library
        # entry at that address (N-M5); and the library entries matched by
        # address, each decided — and its row written in its place — only once
        # everything the lookup met is known.
        self.refused_bytes: set[str] = set()
        # The wall each of those was refused under, an earlier lookup's among
        # them (round 10, X1): read only for this lookup's own walls, the
        # withdrawal left every entry of bytes refused under an earlier
        # lookup's wall active, and it was filed into every later case. And
        # every sha256 a stored wall records, whatever its time, read once.
        self.refused_under: dict[str, _Wall] = {}
        self._for_good: dict[str, _Wall] | None = None
        self._refusing: list[_Wall] | None = None
        self.doubted_at: dict[str, tuple[str, str]] = {}
        self.known: list[tuple[_Slot, str, dict]] = []
        # The downloads read and then refused for a reason that is not a
        # sale, by sha256, and the bytes each address was read as, written
        # strictly: what the lookup met for them reaches every library entry
        # of those bytes once everything is decided (V2-1, `_Unfiled`).
        self.unfiled: dict[str, _Unfiled] = {}
        self.unfiled_at: dict[str, str] = {}
        # The earliest period year filed from the library while the document
        # validity master cannot be read: the setting's age limit, held in
        # memory and marked on no entry. None when the master was read.
        self.age_floor: int | None = None

    # ---------------------------------------------------------- stopping

    def halt(self, barrier: Barrier, *, site: E._Site | None = None) -> Exception:
        """A publisher's barrier ends what is asked of THAT publisher. The
        entity path's barrier ends the entity, because the entity has one site;
        an industry's next candidate is another publisher, judged on its own.
        Remembered at once for the rest of this lookup — every hop onto the
        publisher's domain is refused before it is sent — and kept beyond it
        for the cool-down a host with no review item gets. A REAL barrier
        only — a login, a human check, a block, a rate limit: a paywall is a
        judgement on a page's words and is a `_Wall`, never one of these."""
        if isinstance(barrier, E._RememberedBarrier):
            return self._remembered_halt(barrier.record)
        met = E._aware(self.c.now())
        site_host = site.host if site is not None else E._host(barrier.url)
        self.publisher_barriers.append((barrier, met, site_host))
        until, basis = E.cool_down(barrier, met)
        record = {"host": E._wire_host(barrier.url) or E._wire_host(site_host),
                  "site_host": E._wire_host(site_host), "kind": barrier.kind,
                  "reason_code": barrier.reason_code, "lookup_id": self.lookup_id,
                  "met_at_dt": met, "cool_until_dt": until, "cool_basis": basis}
        memory = self._remembered_barriers()
        for host in {record["host"], record["site_host"]} - {""}:
            for key in {host, C.registrable_domain(host)} - {""}:
                memory[key] = record
        self.note(f"stopped at a barrier on {site_host}: {barrier}")
        return _PublisherStop(barrier.reason_code,
                              f"{site_host} put up a {barrier.kind.replace('_', ' ')} barrier, "
                              f"so the tool asks it nothing more and does not try to get past "
                              f"it: {barrier}")

    def _remembered_halt(self, record: dict) -> Exception:
        where = record["host"] or record["site_host"]
        until = record.get("cool_until_dt")
        what = record["kind"].replace("_", " ")
        if until is not None:
            reason = (f"{where} put up a {what} barrier at {E._minute(record.get('met_at_dt'))} "
                      f"(lookup {record['lookup_id']}), and the tool sends it nothing until "
                      f"{E._minute(until)} — {record.get('cool_basis') or 'its cool-down'} (§5)")
        else:
            reason = (f"{where} put up a {what} barrier (lookup {record['lookup_id']}) that is "
                      "awaiting a reviewer, and the tool does not contact it until one decides "
                      "(§5)")
        return _PublisherStop(record["reason_code"], reason)

    # ---------------------------------------------------------- paywalls

    def _met_wall(self, site: E._Site, url: str, quote: str, *, urls: set[str],
                  stems: set[str] = frozenset(), sold: set[str] = frozenset(),
                  years: set[int] = frozenset(), sha256: str = "",
                  what: str = "page", period: int | None = None,
                  files: set[str] = frozenset(), printed: str = "") -> _Wall:
        """A paywall met now: kept for the rest of this lookup, and in the
        library's own memory for the next (`PaywallRecord`), never as a
        barrier record — the entity path reads every one of those as the
        site's refusal of every request, and a paywall is neither."""
        for wall in self.walls:
            if wall.key == site.key and wall.url == url and wall.what == what:
                wall.urls |= set(urls)
                wall.stems |= {s for s in stems if s}
                wall.sold |= set(sold)
                wall.files |= set(files)
                wall.years |= set(years)
                if wall.period != period:
                    # read twice and not alike: no one period, every period
                    wall.period = None
                wall.printed = wall.printed or printed
                self._remember_wall(wall)
                return wall
        wall = _Wall(key=site.key, url=url, quote=quote, urls=set(urls) | {url},
                     stems={s for s in stems if s}, sold=set(sold), years=set(years),
                     sha256=sha256, what=what, lookup_id=self.lookup_id,
                     met_at=E._aware(self.c.now()), period=period, files=set(files),
                     printed=printed)
        self.walls.append(wall)
        self._remember_wall(wall)
        self.note(f"a paywall was met: {wall.where} ('{quote}')")
        return wall

    def _remember_wall(self, wall: _Wall) -> None:
        until = wall.met_at + timedelta(days=int(self.s.retrieval_terms_reread_days or 365))
        with self.e.sessions() as db:
            row = db.scalars(select(PaywallRecord).where(
                PaywallRecord.lookup_id == self.lookup_id,
                PaywallRecord.site_key == wall.key, PaywallRecord.url == wall.url[:2048])).first()
            if row is None:
                row = PaywallRecord(site_key=wall.key, url=wall.url[:2048], quote=wall.quote[:200],
                                    lookup_id=self.lookup_id, met_at=wall.met_at, until=until)
                db.add(row)
            row.urls, row.stems = sorted(wall.urls), sorted(wall.stems)
            row.sold, row.years = sorted(wall.sold), sorted(wall.years)
            row.files = sorted(wall.files)
            row.period = wall.period
            row.sha256 = wall.sha256 or None
            row.refused_sha256 = sorted(wall.refused)
            db.commit()
            wall.record_id = row.id

    def _walls_for(self, key: str) -> list[_Wall]:
        """This lookup's walls on `key`, then those earlier lookups met there
        and whose time has not run out."""
        if key not in self._earlier_walls:
            with self.e.sessions() as db:
                self._earlier_walls[key] = _stored_walls(db, key, now=self.now,
                                                         not_lookup=self.lookup_id)
        return [w for w in self.walls if w.key == key] + self._earlier_walls[key]

    def _wall_for(self, key: str, *, urls=(), stems=(), years=(),
                  sha256: str = "") -> tuple[_Wall, bool] | None:
        """The wall that covers a report, and whether an earlier lookup met it:
        one of the publisher's, or any wall that refused these very bytes
        (N-M6), on whatever domain it was met — and, by its bytes alone,
        whatever its record's time (round 10, X1): bytes refused as sold
        are refused for good, and found again on a clean page once the
        record ran out, they were filed beside the file route's refusal of
        them."""
        walls = self._walls_for(key)
        if sha256:
            walls = walls + [w for w in self.walls + self._walls_refusing(sha256)
                             if w.key != key]
        for wall in walls:
            if wall.covers(key, urls=urls, stems=stems, years=years, sha256=sha256):
                return wall, wall.lookup_id != self.lookup_id
        if sha256:
            wall = self._refused_for_good(sha256)
            if wall is not None:
                return wall, True
        return None

    def _refused_for_good(self, sha256: str) -> _Wall | None:
        """The earlier wall that records `sha256`, whatever its time
        (`walls_recording_bytes`), read once per lookup."""
        if self._for_good is None:
            with self.e.sessions() as db:
                self._for_good = walls_recording_bytes(db, now=self.now,
                                                       not_lookup=self.lookup_id)
        return self._for_good.get(sha256)

    def _walls_refusing(self, sha256: str) -> list[_Wall]:
        """The stored walls of earlier lookups that refused `sha256`, on any
        domain, read once per lookup."""
        if self._refusing is None:
            with self.e.sessions() as db:
                self._refusing = [w for w in _stored_walls(db, None, now=self.now,
                                                           not_lookup=self.lookup_id)
                                  if w.refused]
        seen = {id(w) for key in self._earlier_walls for w in self._earlier_walls[key]}
        earlier = [w for key in self._earlier_walls for w in self._earlier_walls[key]]
        return [w for w in earlier + [w for w in self._refusing if id(w) not in seen]
                if sha256 in w.refused]

    def _refuse_bytes(self, wall: _Wall, sha256: str) -> None:
        """N-M6: bytes this lookup downloaded and REFUSED under `wall`, of any
        kind, recorded on the wall's own record — this lookup's, or the
        earlier lookup's that met it, kept until it runs out as it would have
        been. A report is its bytes: recorded nowhere, the same file filed at
        another address stayed active, was filed into this very case from the
        library, and passed the approve route's check."""
        if not sha256:
            return
        self.refused_bytes.add(sha256)
        self.refused_under.setdefault(sha256, wall)
        if sha256 in wall.refused:
            return
        wall.refused.add(sha256)
        if wall.lookup_id == self.lookup_id:
            self._remember_wall(wall)
            return
        if not wall.record_id:
            return
        with self.e.sessions() as db:
            row = db.get(PaywallRecord, wall.record_id)
            if row is not None:
                row.refused_sha256 = sorted(set(row.refused_sha256 or []) | {sha256})
                db.commit()

    def _walled_skip(self, key: str, url: str) -> bool:
        """Skip `url` as paywalled, before anything is sent for it, when a wall
        met now or earlier covers it: the address, the title its address
        spells, the year it names."""
        found = self._wall_for(key, urls={url}, stems={_url_stem(url)} - {""},
                               years=report_years("", [url]))
        if found is None:
            return False
        wall, earlier = found
        self._skip(url, "paywalled", wall.reason(earlier=earlier))
        return True

    # ---------------------------------------------------------- the flow

    def execute(self) -> None:
        try:
            self._flow()
        except E._Halt:
            pass
        except Exception:
            log.exception("industry lookup %s failed", self.lookup_id)
            self.failed = True
            self.note("the lookup stopped on an internal error; nothing was retried")
        finally:
            if self._fetcher is not None:
                self._fetcher.close()
        try:
            self._finish()
        except Exception:  # pragma: no cover - the database itself failed
            log.exception("industry lookup %s could not be recorded", self.lookup_id)
            self._mark_failed()

    def _flow(self) -> None:
        if not self.industry_code or not self.industry_name:
            raise ValueError("an industry lookup needs the industry's code and name")
        # R4, and BEFORE the library: an uncleared country reaches nothing, as
        # an entity in one reaches not even the register. Nothing here builds a
        # fetcher. "Global" reports are gated on the case's country too.
        if not self.iso:
            self._stop_at_gate(E.country_gate(None, self.demo))
            return
        if not self._country_gate(self.iso):
            return
        self.country_name = self.country_row["name"]
        # The document validity master, read ONCE per lookup and with no
        # session open (ADR-0041): a hung master would hold a connection for
        # its whole timeout. Unreadable, nothing is marked stale or valid
        # again on this lookup — a stale mark is stored, and one made on a
        # guess would outlive the outage — and the year floor is the setting's.
        # With the master switch for documents from the internet read off
        # (ADR-0042), neither the master is read nor the hook run, as on the
        # library list: the hook stales, revives, holds and withdraws, reading
        # stored copies to do it, and this lookup stops at its first send.
        hook = self.internet_documents_on()
        readable = True
        if hook and self.c.validity_rule is not None:
            try:
                # a row that cannot be parsed is the outage too (V2-5)
                self.validity_rule = read_validity_rule(self.c.validity_rule)
            except Exception:
                log.warning("industry lookup %s: the document validity master could not be "
                            "read", self.lookup_id)
                readable = False
        marked: list[str] = []
        revived: dict[str, int] = {}
        changes: dict[str, list[str]] = {}
        max_age = int(self.s.retrieval_industry_max_age_years)
        if hook and readable:
            with self.e.sessions() as db:
                marked = mark_stale(db, now=self.now, max_age=max_age, rule=self.validity_rule)
                if self.validity_rule is not None:
                    superseded: list[str] = []
                    back = revive_valid(db, now=self.now, rule=self.validity_rule,
                                        settings=self.s, superseded=superseded)
                    for entry_id in back:
                        status = db.get(LibraryEntry, entry_id).status
                        revived[status] = revived.get(status, 0) + 1
                    changes = validity_changes(db, marked, back, superseded)
                else:
                    # the setting's marks: no validity event names them
                    self.library_stale = list(marked)
                db.commit()
        elif not readable:
            # What it filed from the library went unchecked against the
            # published rule, and the note said only that nothing was marked
            # (V-3). The setting's age limit is applied instead to what is
            # filed — in memory, nothing marked (`_plan`) — as it is to the
            # lookup's own floor: filed unchecked, a report the setting would
            # have staled went into the case, which before the master existed
            # it never did.
            self.age_floor = self.now.year - max_age
            self.note("the document validity master could not be read, so no library report "
                      "was marked stale or valid again on this lookup, and the reports filed "
                      "from the library were not checked against the published document "
                      "validity rule: the age limit in retrieval_industry_max_age_years "
                      f"({max_age} year{'' if max_age == 1 else 's'}) applied instead")
        if any(changes.values()):
            # Said where every other withdrawal is said (V-4): a lookup's
            # revival can withdraw a report and write a wall, and nothing in
            # the trail or the log showed the validity master had done it.
            detail = validity_audit_detail(self.validity_rule, changes, via="industry_lookup",
                                           lookup_id=self.lookup_id)
            log_validity_applied(f"industry lookup {self.lookup_id}", self.validity_rule,
                                 changes)
            # the library's, no case's: every case of the industry is given
            # what it holds
            self.c.audit(action="settings.retrieval_library_validity_applied",
                         entity_type="retrieval_library", entity_id=V.INDUSTRY_REPORT,
                         principal=self.principal, entity_label="Industry library",
                         detail=detail)
        if marked:
            self.note(f"{len(marked)} library report(s) are now stale and are not filed into "
                      "new cases")
        if revived:
            self._revived_notes(revived)
        try:
            self._evaluate()
        finally:
            # What was decided is filed, whatever stopped the search — but a
            # report no page read in front of it names is first searched for
            # by its own page (J-N1), and one that check could not be made for
            # is not filed: the walls that check meets withdraw what they
            # cover before anything is filed.
            # A REPORT IS ITS BYTES (round 5): the bytes a wall refuses are
            # recorded on it before the library is withdrawn from, so the same
            # file at another address is withdrawn too; a doubt met for an
            # entry's address reaches it; and the entries matched by address
            # are decided last, on everything the lookup met.
            self._check_landings()
            self._refuse_walled()
            self._withdraw_walled()
            self._hold_doubted()
            self._hold_unfiled()
            self._file_found()
            self._decide_known()
            self._file_plan()

    def _revived_notes(self, revived: dict[str, int]) -> None:
        """What the rule's revival did, by where each entry ended (`revive_valid`)."""
        back = revived.get("active", 0) + revived.get("superseded", 0)
        if back:
            later = revived.get("superseded", 0)
            self.note(f"{back} library report(s) are valid again under the document validity "
                      "master" + (f", {later} of them superseded by a newer edition already "
                                  "in the library" if later else ""))
        if revived.get("held"):
            self.note(f"{revived['held']} library report(s) valid again under the document "
                      "validity master are held for a reviewer, not filed: nothing in the "
                      "library shows their free release, or a doubt is held against them")
        if revived.get("withdrawn"):
            self.note(f"{revived['withdrawn']} library report(s) valid again under the document "
                      "validity master read as a licensed copy, and are withdrawn")

    def _evaluate(self) -> None:
        active = self._plan_from_library()
        minimum = int(self.s.retrieval_industry_min_reports)
        if not self.refresh and active >= minimum:
            where = "globally" if self.global_only else f"in {self.country_name} or globally"
            self.note(f"the library holds {active} active report(s) for {self.industry_name} "
                      f"{where}, so nothing was searched")
            return
        wanted = self.want if self.refresh else self.want - self.in_case - len(self.plan)
        if wanted <= 0:
            return
        self._search(wanted)

    # ---------------------------------------------------------- library

    def _covers(self, entry: dict) -> bool:
        """Is a library entry filed into this lookup's case? A global report
        into every case; a country's into that country's; and a lookup that
        asked for "Global" only global reports."""
        if not entry["country"]:
            return True
        return not self.global_only and self.iso in (entry["countries"] or [entry["country"]])

    def _matching(self, db) -> list[dict]:
        rows = db.scalars(select(LibraryEntry).where(
            LibraryEntry.industry_code == self.industry_code, LibraryEntry.status == "active")
            .order_by(LibraryEntry.period_year.desc(), LibraryEntry.fetched_at.desc())).all()
        return [e for e in (_entry_snapshot(r) for r in rows) if self._covers(e)]

    def _plan_from_library(self) -> int:
        """R3: every active entry for this industry and country (or global),
        to be filed into the case from the library's own copy, with no request
        to anyone. Returns how many active entries the library holds for it.

        An entry the library will not file (`will_not_file`, the predicate
        `_file_plan` refuses by: bytes a stored wall records whatever its
        time, withdrawn under another entry, or rejected for another industry
        with no approval of this one) is neither planned nor counted, and the
        note names it: counted, an active entry `_file_plan` will never file
        met the industry's minimum, so the lookup searched for nothing and
        every case of the industry got no report until someone retired the
        entry or asked for a refresh. Its status is left as it is."""
        with self.e.sessions() as db:
            entries = self._matching(db)
            recorded = walls_recording_bytes(db, now=self.now) if entries else {}
            not_filed = {e["id"]: will_not_file(db, e, recorded=recorded) for e in entries}
        already = held_elsewhere = too_old = 0
        refused: list[tuple[dict, NotFiled]] = []
        reached: set[str] = set()
        for entry in entries:
            if self.max_reports and self.in_case + len(self.plan) >= self.max_reports:
                break
            reached.add(entry["id"])
            # held for another industry on a doubt (round 6, P-O4): never
            # filed from this library, and not counted, so the search still
            # runs for the reports the case is owed
            if self._doubted_elsewhere(entry) is not None:
                held_elsewhere += 1
                continue
            why = not_filed[entry["id"]]
            if why is not None:
                refused.append((entry, why))
                continue
            outcome = self._plan(entry)
            already += outcome == "held"
            too_old += outcome == "too_old"
        # past the case's cap, still not counted toward the minimum
        refused += [(entry, not_filed[entry["id"]]) for entry in entries
                    if entry["id"] not in reached and not_filed[entry["id"]] is not None]
        for entry, why in refused:
            self._refused_entry_note(entry["title"], why)
        if already:
            self.note(f"{already} report(s) from the library were already on the case and were "
                      "not filed again")
        if too_old:
            self.note(f"{too_old} library report(s) are older than the age limit in "
                      "retrieval_industry_max_age_years and were not filed; none was marked "
                      "stale")
        return len(entries) - held_elsewhere - too_old - len(refused)

    def _refused_entry_note(self, title: str, why: NotFiled) -> None:
        """What the lookup says of an ACTIVE entry the library will not file
        (`_plan_from_library`, `_library_says`): one sentence, said once,
        whichever reads it first, naming the wall first where one records
        its bytes, and otherwise in `_file_plan`'s words for the same
        refusal."""
        if why.wall is not None:
            said = (f"a paywall the library recorded refused these same bytes as a paid report "
                    f"({why.wall.where}, '{why.wall.quote}'), and bytes refused as sold are "
                    "refused for good")
        elif why.withdrawn is not None:
            said = f"the same bytes are withdrawn from the library as '{why.withdrawn['title']}'"
        else:
            said = (f"a reviewer rejected the same bytes as '{why.rejected['title']}' for the "
                    f"{self._industry_of(why.rejected)} industry, and no reviewer has approved "
                    "them for this one")
        self.note(f"'{title}' was not filed from the library, is not counted among the active "
                  f"reports it holds for {self.industry_name}, and is no later edition of any "
                  f"report this lookup finds: {said}")

    def _plan(self, entry: dict) -> str:
        """Plan one library entry for this case: "held" when the case holds it,
        "removed" when it was filed into the case once and the analyst removed
        it, "too_old" when the master could not be read and the setting's age
        limit would stale it, "planned" when it will be filed, "" when it is
        planned already."""
        if any(p["id"] == entry["id"] for p in self.plan):
            return ""
        if self._held_copy(entry["sha256"]) is not None:
            self.in_case += 1
            return "held"
        filed_at = self._filed_before(entry["id"])
        if filed_at is not None:
            # One filing per entry and case, ever: filed back, the analyst's
            # removal was undone by the next lookup, and only retiring the
            # report from the library for every case stopped it.
            self.note(f"'{entry['title']}' was filed into this case on "
                      f"{filed_at.date().isoformat()} and has been removed from it since; a "
                      "library report is filed into a case once, so it is not filed again")
            return "removed"
        year = int(entry["period"]) if str(entry["period"] or "").isdigit() else None
        if self.age_floor is not None and year is not None and year < self.age_floor:
            # mark_stale's own arithmetic with no rule: filed past it on an
            # outage, the report went into the case on no check at all
            return "too_old"
        self.plan.append(entry)
        return "planned"

    def _filed_before(self, entry_id: str) -> datetime | None:
        with self.e.sessions() as db:
            link = db.scalars(select(LibraryLink).where(
                LibraryLink.entry_id == entry_id, LibraryLink.case_id == self.case_id)
                .order_by(LibraryLink.filed_at.asc())).first()
            return E._aware(link.filed_at) if link is not None else None

    def _file_plan(self) -> None:
        if not self.plan:
            return
        # Every sha256 a stored wall records, read fresh as the file route
        # reads it (`walled_bytes`), whatever its record's time, this lookup's
        # own walls among them: so nothing filed here is bytes that route
        # refuses (410) as a paid report's.
        with self.e.sessions() as db:
            recorded = walls_recording_bytes(db, now=self.now)
        for entry in self.plan:
            with self.e.sessions() as db:
                row = db.get(LibraryEntry, entry["id"])
                current = _entry_snapshot(row) if row is not None else None
                # the one predicate the plan, the later edition and
                # supersession read too (`will_not_file`), read as the entry
                # stands now: this lookup's own walls and withdrawals among it
                refusal = (will_not_file(db, current, recorded=recorded)
                           if current is not None and current["status"] == "active" else None)
            if current is None or current["status"] != "active":
                # withdrawn, held or superseded by what this lookup found: the
                # lookup said so where it happened
                continue
            walled = refusal.withdrawn if refusal is not None else None
            rejected = refusal.rejected if refusal is not None and walled is None else None
            if entry["sha256"] in self.refused_bytes or walled is not None or rejected:
                # N-M6 and N-M4: bytes this lookup refused, or the library
                # withdrew for any industry, are walled everywhere — filed from
                # the library, the case was given the very bytes its own lookup
                # had just refused; and bytes a reviewer rejected for another
                # industry are filed on no lookup's evidence (`_overruled`)
                why = (f"the same bytes are withdrawn from the library as '{walled['title']}'"
                       if walled is not None else
                       f"a reviewer rejected the same bytes as '{rejected['title']}' for "
                       f"the {self._industry_of(rejected)} industry, and no reviewer has "
                       "approved them for this one" if rejected else
                       "this lookup refused the same bytes as a paid report")
                self.note(f"'{entry['title']}' was not filed from the library: {why}")
                continue
            sold = refusal.wall if refusal is not None else None
            if sold is not None:
                # Bytes a wall recorded, whatever its record's time (round 10,
                # X1), as revival and the file route read them: filed on the
                # lookup's own refusals alone, the bytes the file route
                # refused as a paid report's (410) went into the case.
                self.note(f"'{entry['title']}' was not filed from the library: a paywall the "
                          "library recorded refused these same bytes as a paid report "
                          f"({sold.where}, '{sold.quote}'), and bytes refused as sold are "
                          "refused for good")
                continue
            if self._held_copy(entry["sha256"]) is not None:
                # what this lookup found was these same bytes, filed and
                # counted already
                continue
            if self._doubted_elsewhere(current) is not None:
                # held for another industry on a doubt (round 6, P-O4): filed
                # into no case from this library
                continue
            if not self.internet_documents_on():
                # the switch (ADR-0042): the stored copy is kept, and neither
                # opened nor filed
                self._skip(entry["source_url"], E.INTERNET_DOCUMENTS_OFF, self.switched_off)
                continue
            content = read_report(self.s, entry["sha256"], entry["filename"])
            if content is None:
                self.note(f"the library's copy of '{entry['title']}' could not be read, so it "
                          "was not filed")
                continue
            try:
                document_id = self._file_copy(entry, content)
            except _Skip as skip:
                self._skip(entry["source_url"], skip.code, skip.reason)
                continue
            self._link(entry, document_id, from_library=True)
            self.from_library += 1

    def _held_copy(self, sha256: str) -> str | None:
        """The case's existing copy of exactly these bytes, filed through the
        library or by a receipt, and still on the case. Filing it again would
        put two copies in the case for the memo to cite (R3)."""
        with self.e.sessions() as db:
            ids = set(db.scalars(select(LibraryLink.document_id).where(
                LibraryLink.case_id == self.case_id, LibraryLink.sha256 == sha256)).all())
            ids |= set(db.scalars(select(Receipt.document_id).where(
                Receipt.case_id == self.case_id, Receipt.sha256 == sha256,
                Receipt.document_id.is_not(None))).all())
        ids.discard(None)
        ids.discard("")
        if not ids:
            return None
        present = self.c.case_document_ids(self.case_id)
        if present is None:
            # Unknown is not "still there", as the entity path reads it: filed
            # again, the document service marks the duplicate.
            return None
        return next((d for d in sorted(ids) if d in present), None)

    def _file_copy(self, entry: dict, content: bytes) -> str:
        """One filing through the document route (R3): origin retrieved, the
        industry doctype, no party — an industry report is the transaction's,
        not an obligor's — the licence notes in its retrieval metadata, and a
        label and filename that name its publisher, title and period."""
        period_label, filename = document_label(entry)
        meta = {"party_id": None, "doctype_code": INDUSTRY_DOCTYPE,
                "period_label": period_label,
                "source_url": entry["final_url"] or entry["source_url"],
                "lookup_id": self.lookup_id, "kind": INDUSTRY_KIND,
                "licence_notes": list(entry["licence_notes"])}
        if not self.internet_documents_on():
            raise _Skip(E.INTERNET_DOCUMENTS_OFF, self.switched_off)
        try:
            document = self.c.file_document(self.case_id, filename=filename,
                                            content=content, content_type=entry["content_type"],
                                            meta=meta)
        except Exception as exc:
            log.warning("filing %s for industry lookup %s failed: %s", filename,
                        self.lookup_id, exc)
            if E.switch_refused(exc):
                # the document service's own read of the switch (ADR-0042)
                self._switch_off(E.filing_switch_reason(exc))
                raise _Skip(E.INTERNET_DOCUMENTS_OFF, self.switched_off) from None
            raise _Skip("filing_refused", f"the report could not be filed into the case "
                                          f"({type(exc).__name__})") from None
        if document.get("status") == "quarantined":
            raise _Skip("quarantined", "the document service quarantined the file: "
                        f"{document.get('quarantine_reason') or 'quarantined at intake'}")
        return document["id"]

    def _link(self, entry: dict, document_id: str, *, from_library: bool,
              receipt_id: str | None = None) -> None:
        with self.e.sessions() as db:
            db.add(LibraryLink(entry_id=entry["id"], case_id=self.case_id,
                               case_owner=self.case_owner, document_id=document_id,
                               sha256=entry["sha256"], lookup_id=self.lookup_id,
                               filed_at=utcnow()))
            db.commit()
        self.in_case += 1
        receipt_id = receipt_id or entry["receipt_id"] or None
        self.filed.append({"library_entry_id": entry["id"], "document_id": document_id,
                           "title": entry["title"], "publisher_host": entry["publisher_host"],
                           "period": entry["period"],
                           "licence_notes": list(entry["licence_notes"]),
                           "receipt_id": receipt_id})
        self.c.audit(action="retrieval.industry_report_filed",
                     entity_type="retrieval_library_entry", entity_id=entry["id"],
                     principal=self.principal, case_id=self.case_id,
                     entity_label=entry["title"] or entry["publisher_host"],
                     detail={"lookup_id": self.lookup_id, "document_id": document_id,
                             "receipt_id": receipt_id or "", "from_library": from_library,
                             "industry_code": self.industry_code,
                             "publisher_host": entry["publisher_host"],
                             "source_url": entry["source_url"], "sha256": entry["sha256"],
                             "period": entry["period"],
                             "licence_notes": list(entry["licence_notes"])})

    def _skip(self, url: str, code: str, reason: str, receipt_id: str | None = None) -> None:
        if code not in SKIP_CODES:  # pragma: no cover - a programming error, loudly
            raise ValueError(f"unknown skip code {code!r}")
        row = {"url": url, "reason_code": code, "reason": reason, "receipt_id": receipt_id}
        if code == E.INTERNET_DOCUMENTS_OFF:
            # which read of the switch stopped it, "off" or "unreadable"
            row["switch"] = self.switch_state
        self.skipped.append(row)

    def _withdraw_walled(self) -> None:
        """A paywall met on this lookup for a report the library holds ACTIVE
        withdraws it, whatever industry it was filed under: it was a paid study
        filed as a free release. No new case is filed it; the cases that hold
        a copy keep theirs, each under its own retention and legal hold, as a
        retired report's do. Said in the lookup and on its own audit event
        (`retrieval.industry_lookup`) — this case by name, other analysts'
        cases by number, as a receipt shown to another analyst names none of
        them; an auditor finds each case through the entry's
        `retrieval.industry_report_filed` events.

        A STALE or SUPERSEDED entry too (ADR-0041): a wall is not about age.
        Left stale, the entry kept only the wall's record, which runs out
        after one terms re-read window, and a longer validity rule revived
        the paid report into every new case once it had (V-2). Its bytes are
        recorded on the wall as refused (`refused_sha256`), which
        `walled_bytes` reads whatever the record's time.

        Bytes this lookup downloaded and refused under ANY lookup's wall
        withdraw every entry of them too, in every industry (round 10, X1):
        read for this lookup's own walls alone, a file reached through a
        redirect onto the address an earlier lookup's shop sold was refused,
        its bytes recorded on that wall, and the active entry of the same
        bytes went on being filed into every new case."""
        if not self.walls and not self.refused_under:
            return
        withdrawn: list[tuple[dict, _Wall, list[str], str]] = []
        refuse: list[tuple[_Wall, str]] = []
        today = self.now.date().isoformat()
        with self.e.sessions() as db:
            # a HELD entry too (round 4): a wall met since it was held settles
            # the question its review was waiting on
            rows = db.scalars(select(LibraryEntry).where(
                LibraryEntry.status.in_(("active", "held", "stale", "superseded")))).all()
            covered: list[tuple[LibraryEntry, _Wall, str]] = []
            for row in rows:
                # The covers rule a filing is refused by, exactly (J-N3): a
                # page walls what it sells, in the period it names; a
                # licensed copy, or any wall that refused them, the entry of
                # its own bytes.
                wall = next((w for w in self.walls if _covers_entry(w, row)), None)
                if wall is not None:
                    covered.append((row, wall, ""))
                elif row.sha256 in self.refused_under:
                    # refused on this lookup under a wall another lookup met:
                    # by its bytes alone, never by that wall's addresses
                    wall = self.refused_under[row.sha256]
                    covered.append((row, wall, _refused_here(wall)))
            # A wall met for a report's bytes withdraws EVERY entry with those
            # bytes, in every industry (round 5, N-M4): one file at two
            # addresses, the shop selling one address withdrew its entry and
            # left the other filed into every new case.
            by_bytes = {row.sha256: (row, wall) for row, wall, _why in covered}
            for row in rows:
                if row.sha256 in by_bytes and all(row is not c for c, _w, _y in covered):
                    first, wall = by_bytes[row.sha256]
                    covered.append((row, wall, f"the same bytes as '{first.title}', which "))
            for row, wall, same in covered:
                if row.status in ("stale", "superseded"):
                    refuse.append((wall, row.sha256))
                row.status = "withdrawn"
                row.note = (f"withdrawn on {today} by industry lookup {self.lookup_id}: "
                            f"{same}{wall.where} ('{wall.quote}'), so it is a paid report and "
                            "not a free release (R1 check 4); the cases that already hold a "
                            "copy keep it")
                row.updated_at = utcnow()
                cases = sorted(set(db.scalars(select(LibraryLink.case_id).where(
                    LibraryLink.entry_id == row.id)).all()))
                said = same if same.startswith(_REFUSED_HERE) else ""
                withdrawn.append((_entry_snapshot(row), wall, cases, said))
            db.commit()
        for wall, sha256 in refuse:
            # after the commit: the wall's record is written in a session of
            # its own
            self._refuse_bytes(wall, sha256)
        for entry, wall, cases, said in withdrawn:
            self.withdrawn.add(entry["id"])
            n = len(cases)
            one = n == 1
            held = ("" if not n else
                    f"; the {n} case{'' if one else 's'} that already hold{'s' if one else ''} "
                    f"a copy keep{'s' if one else ''} it"
                    + (" (this case among them)" if self.case_id in cases else ""))
            self.note(f"'{entry['title']}' ({entry['publisher_host']}) is withdrawn from the "
                      f"library: {said}{wall.where} ('{wall.quote}'). No new case is filed "
                      f"it{held}")
            self.withdrawals.append({"entry_id": entry["id"], "title": entry["title"],
                                     "industry_code": entry["industry_code"],
                                     "publisher_host": entry["publisher_host"],
                                     "source_url": entry["source_url"],
                                     "sha256": entry["sha256"], "wall_url": wall.url,
                                     "quote": wall.quote, "cases_holding": n,
                                     "this_case_holds": self.case_id in cases})
        self._hold_linked()

    def _hold_linked(self) -> None:
        """Rule (c) on the library (round 4): a selling page this lookup met,
        not the host's root, that links an ACTIVE or STALE entry's exact
        address among two or more report files holds that entry for an
        analyst, as a wall withdraws one, whatever industry it was filed
        under. A doubt met for a report anywhere counts, the library's own
        copy included. A stale entry is held as an active one is (ADR-0041):
        doubts are not stored, so one met while it was stale was lost, and a
        longer validity rule revived the report on its old receipt (V-1)."""
        linking = [w for w in self.walls if w.what == "page" and not w.on_root
                   and len(w.files) >= 2]
        if not linking:
            return
        with self.e.sessions() as db:
            rows = [(r.sha256, C.registrable_domain(r.publisher_host), {r.source_url, r.final_url})
                    for r in db.scalars(select(LibraryEntry).where(
                        LibraryEntry.status.in_(_DOUBTED))).all()]
        for sha256, key, addresses in rows:
            wall = next((w for w in linking if w.key == key
                         and w.links_among_others(addresses)), None)
            if wall is not None:
                # every active or stale entry of those bytes, in every
                # industry (N-M4)
                self._hold_bytes(sha256, "selling_page_links_it", held_words(
                    "selling_page_links_it", f"{wall.url} sells ('{wall.quote}') and links it "
                    f"among {len(wall.files)} report files"), why=" from the library")

    def _hold_doubted(self) -> None:
        """N-M5: a doubt met on the page in front of a report address reaches
        the library entry at that address — and every active entry of its
        bytes, in every industry — before any row is decided. Matched by its
        address and never downloaded again, an entry a doubtful page linked
        read "already_in_library", the doubt was applied to nothing, and the
        entry went on being filed into every new case. A STALE entry is held
        as an active one is (ADR-0041, V-1): left stale, a longer validity
        rule revived it over the doubt, which no record kept."""
        if not self.doubted_at:
            return
        with self.e.sessions() as db:
            rows = [(r.sha256, {r.source_url, r.final_url} - {""})
                    for r in db.scalars(select(LibraryEntry).where(
                        LibraryEntry.status.in_(_DOUBTED))).all()]
        for sha256, addresses in rows:
            met = next((self.doubted_at[a] for a in sorted(_strict(addresses))
                        if a in self.doubted_at), None)
            if met is not None:
                code, detail = met
                self._hold_bytes(sha256, code, held_words(code, detail), why=" from the library")

    def _hold_bytes(self, sha256: str, code: str, words: str, *, why: str = "") -> list[str]:
        """A doubt met for a report's bytes moves EVERY active entry with those
        bytes, in every industry, to held (round 5, N-M4). Moved within one
        industry only, the entry another industry's lookup had met with a
        doubt stayed active and was filed into that industry's next case.
        Every STALE one too (ADR-0041, V-1), so a longer validity rule
        cannot revive what the doubt would have held. Returns the ids it
        held."""
        with self.e.sessions() as db:
            ids = db.scalars(select(LibraryEntry.id).where(
                LibraryEntry.sha256 == sha256, LibraryEntry.status.in_(_DOUBTED))
                .order_by(LibraryEntry.fetched_at.asc())).all()
        return [entry_id for entry_id in ids
                if self._hold_entry(entry_id, code, words, why=why)]

    def _stale_here(self, sha256: str) -> bool:
        """Does this industry's library hold these bytes STALE?"""
        with self.e.sessions() as db:
            return db.scalars(select(LibraryEntry.id).where(
                LibraryEntry.sha256 == sha256, LibraryEntry.status == "stale",
                LibraryEntry.industry_code == self.industry_code)).first() is not None

    def _bytes_rejected(self, entry: dict) -> dict | None:
        """Another industry's REJECTED entry of a library entry's bytes, when
        no reviewer approved the entry itself (`_overruled`)."""
        with self.e.sessions() as db:
            return _rejected_elsewhere(db, entry)

    def _bytes_withdrawn(self, sha256: str) -> dict | None:
        """The library's withdrawn entry of these bytes, in any industry: a
        wall met for them takes them out of the library everywhere."""
        with self.e.sessions() as db:
            return _withdrawn_twin(db, sha256)

    def _refuse_walled(self) -> None:
        """N-M6: every report a wall refuses, once every candidate and every
        landing check is in, has its bytes recorded on that wall BEFORE the
        library is withdrawn from: recorded as it was refused, at filing, the
        same bytes active at another address were filed into this very case
        from the library by the lookup that had refused them."""
        pools: dict[str, list[_Confirmed]] = {}
        for found in self.found:
            pools.setdefault(found.sha256, []).append(found)
        for sha256, pool in pools.items():
            walled = self._pool_wall(pool)
            if walled is not None:
                self._refuse_bytes(walled[0], sha256)
        # A download refused for its age, topic or scope is in no pool, so a
        # wall met after it for an address it was read at refused nothing,
        # and the stale entry of the same bytes was revived past that wall
        # once its record ran out (V2-1).
        for sha256, unfiled in self.unfiled.items():
            walled = self._wall_for(unfiled.key, urls=unfiled.addresses, stems=unfiled.stems,
                                    years=unfiled.years, sha256=sha256)
            if walled is not None:
                self._refuse_bytes(walled[0], sha256)

    def _hold_unfiled(self) -> None:
        """V2-1: the doubts met for a download refused once its bytes were
        read — the page in front of it, the file's own words, a selling page
        linking or printing it — hold every active or stale entry of those
        bytes, in every industry, for the strongest of them, as `_hold` holds
        the bytes of a report found. Refused as too old by the published
        rule's floor, a stale report met at a new address behind "Request a
        sample" was left stale, and a longer rule revived it and filed it
        into the next case. After the walls, which withdraw first; nothing
        is fetched for it that the lookup did not fetch."""
        for sha256, unfiled in self.unfiled.items():
            reasons = self._selling_pages_doubt({unfiled.key}, unfiled.addresses, unfiled.stems)
            reasons += unfiled.doubts
            if not reasons:
                continue
            code, detail = min(reasons, key=lambda reason: HELD_REASONS.index(reason[0]))
            self._hold_bytes(sha256, code, held_words(code, detail), why=" from the library")

    # ---------------------------------------------------------- search

    def _search(self, wanted: int) -> None:
        """R5: up to `retrieval_industry_queries` searches, each run only when
        the candidates before it are spent, so a first search that finds
        enough is the only paid call. Up to `retrieval_industry_max_candidates`
        candidates TRIED — sent a request — across all of them. Of each
        search's results, the pages are read before the files: a wall is on a
        page, and read first it is known before the file behind it is asked
        for, whichever the search listed first.

        ENOUGH is enough reports found through pages that name them (J-N1).
        While a report found came by a direct link, or from a page that is not
        its own, the remaining searches are still run and their PAGES read —
        for a wall, and nothing is followed or downloaded past `wanted` —
        because the page selling that report may be in them: stopped at the
        first search that found a report, the query that would have returned
        its selling page was never run, and the paid report was filed."""
        try:
            fetcher = self.fetcher      # no operator contact: nothing is sent
        except E._Halt:
            self.unsearchable = True
            return
        search = self.c.industry_search or default_industry_search(self.s)
        queries = lookup.industry_queries(self.industry_name, self.sector_name,
                                          "" if self.global_only else self.country_name,
                                          self.now.year,
                                          limit=int(self.s.retrieval_industry_queries))
        seen: set[str] = set()
        tried = 0
        cap = int(self.s.retrieval_industry_max_candidates)
        searched = False
        walls_only = files_passed = 0
        for query in queries:
            if self._enough(wanted) or tried >= cap:
                break
            try:
                # a global lookup's searches are country-free, its results too
                found = search(fetcher, query=query, country="" if self.global_only else self.iso)
            except LookupUnavailable as exc:
                self.vendor_down = exc.reason
                self.note(f"the industry search could not run: {exc.reason}")
                break
            except Barrier as barrier:
                # The vendor declined, not a publisher: kept for the cool-down a
                # host with no review item gets, and no publisher is affected.
                if isinstance(barrier, E._RememberedBarrier):
                    self.vendor_down = self._remembered_halt(barrier.record).reason
                    self.note(f"the search vendor was not asked: {self.vendor_down}")
                else:
                    self.vendor_barrier, self.vendor_barrier_at = barrier, E._aware(self.c.now())
                    self.vendor_down = f"the search vendor refused the request: {barrier}"
                    self.note(self.vendor_down)
                break
            searched = True
            fresh = []
            for candidate in found:
                if candidate.url not in seen:
                    seen.add(candidate.url)
                    fresh.append(candidate)
            fresh.sort(key=_is_file)        # stable: pages first, then files
            for candidate in fresh:
                if self._enough(wanted):
                    break
                if tried >= cap:
                    self.note(f"{cap} candidates were tried, the most one lookup may try "
                              "(retrieval_industry_max_candidates); the rest were not")
                    break
                if self._counted() >= wanted:
                    # enough found, one of them not through its own page: read
                    # this search for a page selling it, and download nothing
                    if _is_file(candidate):
                        files_passed += 1
                        continue
                    if self._read_for_wall(candidate):
                        tried += 1
                        walls_only += 1
                    continue
                if self._candidate(candidate):
                    tried += 1
        if walls_only or files_passed:
            self.note(f"enough reports were found, one of them not through a page naming it, so "
                      f"the remaining searches were run for a page selling it: {walls_only} "
                      f"page(s) read for a paywall only and {files_passed} file(s) not asked for")
        if not searched:
            self.unsearchable = True

    def _enough(self, wanted: int) -> bool:
        """Enough reports, every one found through a page that names it."""
        counted = [found for found in self.found if not found.doubts]
        return len(counted) >= wanted and all(found.named for found in counted)

    def _counted(self) -> int:
        """The reports found that count toward `wanted` (round 4): not those
        already known to be held — a doubt on the page in front of one, a
        licence conflict or a sample's wording on its own pages. A held
        report is filed into no case; counted, it ended the search for one
        that could be. A report linked directly counts until its landing
        check decides it, after the search."""
        return sum(1 for found in self.found if not found.doubts)

    def _read_for_wall(self, candidate: Candidate) -> bool:
        """A page a search returned once enough reports are found, read for a
        wall and nothing more (J-N1): robots.txt, the page, its wording —
        through the same fetcher, screen and barrier rules as any page read —
        and no link on it followed. Returns whether a request was sent."""
        url = candidate.url
        host = E._host(url)
        elsewhere = C.not_own_site_host(host)
        if elsewhere:
            self._skip(url, "not_own_site", f"{url} is not on a publisher's own site: {elsewhere}")
            return False
        key = C.registrable_domain(host)
        if self._walled_skip(key, url):
            return False
        if key in self.publisher_no:
            self._skip(url, *self.publisher_no[key])
            return False
        record = self._remembered_for(url)
        if record is not None:
            stop = self._remembered_halt(record)
            self._skip(url, stop.code, stop.reason)
            return False
        if url in self.failed_pages:
            return False
        site = self._publisher(key, host, url)
        # a page this lookup has read already (a root read for its terms) is
        # judged on that reading, and not asked for again
        sent = url not in self.read_pages
        try:
            page = self.read_pages.get(url) or self._page(site, url)
        except _PublisherStop as stop:
            self._skip(url, stop.code, stop.reason)
            return True
        except _Skip as skip:
            self._skip(url, skip.code, skip.reason)
            return True
        if not page.withheld and is_page(page):
            wall = self._page_wall(page, site, page.final_url or url)
            if wall is not None:
                self._skip(url, "paywalled", wall.reason())
        return sent

    def _candidate(self, candidate: Candidate) -> bool:
        """One search result, through the four checks before any download.
        Returns whether it was TRIED: sent a request. A candidate refused on
        what is already known — a re-upload host, a report the library holds, a
        publisher that has said no, a paywall met in front of it — costs
        nobody anything."""
        url = candidate.url
        host = E._host(url)
        elsewhere = C.not_own_site_host(host)
        if elsewhere:
            # R1 check 3, before anything is sent: a copy on someone else's
            # site is not the report released freely.
            self._skip(url, "not_own_site", f"{url} is not on a publisher's own site: {elsewhere}")
            return False
        key = C.registrable_domain(host)
        if self._walled_skip(key, url):
            return False
        known = self._library_by_url(url, page=not self.refresh)
        if known is not None:
            self._found_known(url, known)
            return False
        if _is_file(candidate) and strict_address(url) in self.fetched_files:
            # fetched once already, through a page that links it: not again
            self.note(f"{url} was fetched once on this lookup already, so it is not asked for "
                      "again")
            return False
        if key in self.publisher_no:
            code, reason = self.publisher_no[key]
            self._skip(url, code, reason)
            return False
        record = self._remembered_for(url)
        if record is not None:
            stop = self._remembered_halt(record)
            self._skip(url, stop.code, stop.reason)
            return False
        try:
            self._from_publisher(candidate, key)
        except _PublisherStop as stop:
            self._skip(url, stop.code, stop.reason)
        except _Skip as skip:
            self._skip(url, skip.code, skip.reason, skip.receipt_id)
        return True

    def _found_known(self, url: str, entry: dict) -> None:
        """A report the library already holds, found again by its address: not
        downloaded again, and decided — its row written in the place it was
        met — only once everything this lookup met is known (round 5, N-M5):
        a wall, a doubt or rule (c) met for its address, or its bytes met
        elsewhere, reaches the entry first (`_decide_known`). Decided as it
        was met, a doubtful page linking an active entry's own address left
        the row "already_in_library" and the entry active and filed."""
        slot = _Slot()
        self.skipped.append(slot)
        self.known.append((slot, url, entry))

    def _decide_known(self) -> None:
        """Every report the library already held when it was found by its
        address, decided on the entry as it now stands, each row put where
        the report was met."""
        known, self.known = self.known, []
        for slot, url, entry in known:
            start = len(self.skipped)
            self._known_row(url, entry)
            rows = self.skipped[start:]
            del self.skipped[start:]
            at = next(i for i, row in enumerate(self.skipped) if row is slot)
            self.skipped[at:at + 1] = rows

    def _known_row(self, url: str, entry: dict) -> None:
        """A report the library already holds, found again. The same URL is
        the SAME report: when its scope does not cover this lookup's country,
        its scope is read again from the library's own copy — an entry scoped
        before reports were scoped by every market they name was kept from
        the next country's cases — and filed from the library if it now does.
        One HELD for review is not fetched, held or filed again: the row points
        at the held entry, which only a reviewer releases."""
        with self.e.sessions() as db:
            row = db.get(LibraryEntry, entry["id"])
            entry = _entry_snapshot(row) if row is not None else entry
            held_now = row is not None and row.status == "held" and \
                row.held_lookup_id == self.lookup_id
            words_now = (row.held_detail or "") if row is not None else ""
            note = (row.note or "") if row is not None else ""
        if entry["id"] in self.withdrawn:
            # withdrawn by a wall this lookup met for its address or its bytes
            self._skip(url, "withdrawn", f"the library's entry for this report "
                                         f"('{entry['title']}') is {note.split(' | ')[-1]}")
            return
        if entry["status"] == "held":
            code = entry["held_reason"] or "no_free_release"
            # held by what THIS lookup met for its address or its bytes: the
            # row says that, not that it was already held
            words = words_now if held_now and words_now else held_words(
                code, f"the library already holds '{entry['title']}' for review")
            self._held_row(url, entry["id"], code, words, None)
            return
        if entry["status"] == "active":
            # its BYTES speak too (N-M4): withdrawn for any industry, or
            # rejected for another with no approval of this entry, the report
            # found at this entry's address is neither filed nor counted here
            other = self._bytes_withdrawn(entry["sha256"]) or self._bytes_rejected(entry)
            if other is not None:
                code, said = _known(other, elsewhere=self._industry_of(other))
                self._skip(url, code, f"the library holds these same bytes: {said}")
                return
            # held for another industry on a doubt (round 6, P-O4)
            elsewhere = self._doubted_elsewhere(entry)
            if elsewhere is not None:
                entry_id, code, words, held_here = elsewhere
                self._held_row(url, entry_id, code, words, None, held_here)
                return
        if entry["status"] == "active" and not self._covers(entry):
            if not self.internet_documents_on():
                # the switch (ADR-0042): the stored copy is not opened to read
                # its scope again, and the entry keeps the scope it has
                self._skip(url, E.INTERNET_DOCUMENTS_OFF, self.switched_off)
                return
            entry = self._rescope(entry)
            if not self._covers(entry):
                self._skip(url, "out_of_scope", _out_of_scope(
                    entry["title"], entry["countries"] or [entry["country"]], self))
                return
            if self._plan(entry) == "planned":
                self.note(f"'{entry['title']}' is in the library scoped to "
                          f"{_scope_text(entry['countries'])}; read again from its copy, it is "
                          "filed into this case from the library")
                return
        self._skip(url, *_known(entry, elsewhere=self._industry_of(entry)))

    def _industry_of(self, entry: dict) -> str:
        """The industry another industry's library entry was filed under, by
        the name its lookup gave it; "" for this lookup's own industry."""
        if entry["industry_code"] == self.industry_code:
            return ""
        with self.e.sessions() as db:
            lookup_row = db.get(IndustryLookup, entry["held_lookup_id"] or entry["lookup_id"]) \
                if (entry["held_lookup_id"] or entry["lookup_id"]) else None
            name = lookup_row.industry_name if lookup_row is not None else ""
        return name or entry["industry_code"]

    def _rescope(self, entry: dict) -> dict:
        content = read_report(self.s, entry["sha256"], entry["filename"])
        if content is None:
            return entry
        try:
            text = E.render(content, entry["content_type"], entry["filename"]).text
        except E._Unsupported:
            return entry
        countries = report_scope(text, C.registrable_domain(entry["publisher_host"]))
        with self.e.sessions() as db:
            row = db.get(LibraryEntry, entry["id"])
            row.country, row.countries = (countries[0] if countries else ""), list(countries)
            row.updated_at = utcnow()
            db.commit()
            return _entry_snapshot(row)

    def _library_by_url(self, url: str, *, page: bool) -> dict | None:
        """The library's entry for a report at `url`, or found through the
        landing page at `url` when `page`. A landing page is matched only off a
        refresh: on one, the analyst is asking what the publisher offers NOW,
        and the page may link a newer edition; its old report is still not
        downloaded again (`_fetch_report`).

        Matched in EVERY industry (round 5, N-M4): an entry withdrawn by a
        wall, wherever it was filed, refuses its address everywhere; this
        industry's own entry speaks next; and a report a reviewer rejected or
        retired for another industry is not downloaded, filed or held here.
        An entry another industry holds active or held is no answer here:
        what to FILE is this industry's own decision, so the file is fetched
        and decided by its bytes (`_library_says`). Matched in one industry
        only, a report the reviewer rejected was filed by the next
        industry's lookup."""
        with self.e.sessions() as db:
            match = (LibraryEntry.source_url == url) | (LibraryEntry.final_url == url)
            if page:
                match = match | (LibraryEntry.page_url == url)
            entries = [_entry_snapshot(r) for r in db.scalars(select(LibraryEntry).where(match)
                       .order_by(LibraryEntry.fetched_at.desc())).all()]
        walled = next((e for e in entries if e["status"] == "withdrawn"), None)
        if walled is not None:
            return walled
        own = next((e for e in entries if e["industry_code"] == self.industry_code), None)
        if own is not None and _overruled(own, entries):
            return _rejection(own, entries)
        if own is not None:
            return own
        retired = sorted((e for e in entries if e["status"] == "retired"),
                         key=lambda e: not e["rejected"])
        return retired[0] if retired else None

    def _publisher(self, key: str, host: str, page_url: str) -> E._Site:
        if key not in self.sites:
            self.sites[key] = E._Site(key=key, host=host, page_url=page_url, allowed={key})
        return self.sites[key]

    def _from_publisher(self, candidate: Candidate, key: str) -> None:
        parts = urlsplit(candidate.url)
        root = f"{parts.scheme}://{parts.netloc}/"
        is_file = _is_file(candidate)
        site = self._publisher(key, E._host(candidate.url), root if is_file else candidate.url)
        # The page that links the report, read before the checks are answered:
        # its file answer withheld, as the entity path's proof page is (N2).
        page_url = root if is_file else candidate.url
        doc_url = candidate.url if is_file else None
        page = self._page(site, page_url)
        landing = not is_file
        if page.withheld or not is_page(page):
            if page_url == root:
                raise _Skip("not_a_report", f"{root} answers with a file, not a page, so no "
                                            "terms of use could be found")
            # The landing address handed out the file itself: it is the
            # report's address, and the terms are read on the host's root.
            doc_url, page_url, landing = page_url, root, False
            page = self._page(site, root)
            if page.withheld or not is_page(page):
                raise _Skip("not_a_report", f"{root} answers with a file, not a page, so no "
                                            "terms of use could be found")
        # Check 4 on the page in front of the report: the landing page, or the
        # host's root where it stands in for one. A LANDING page whose wording
        # sells is never followed to any file it links — not the report, not a
        # sample, nothing (K-H1, fails closed): before a download, all that is
        # known of a link is its address, and followed whenever its wall did
        # not cover that address, a page selling "Global Steel Outlook 2026"
        # by name had its full report fetched past the sale through a link
        # that spelt no title. Only a report reached some OTHER way — the
        # search's direct link, with the host's root in front of it — is
        # judged by what the wall covers (`page_offers`, J-N3), since shop
        # wording on a host's root walls no report it does not sell.
        in_front = page.final_url or page_url
        wall = self._page_wall(page, site, in_front)
        if wall is not None and doc_url is None:
            raise _Skip("paywalled", f"{wall.reason()}; no link on a page that sells is followed")
        if wall is not None and wall.covers(site.key, urls={doc_url},
                                            stems={_url_stem(doc_url)} - {""},
                                            years=report_years("", [doc_url])):
            raise _Skip("paywalled", wall.reason())
        # A server's directory listing is no page of the publisher's (round
        # 6, P-O1): as the walk's landing page, no file it lists is followed;
        # as the root in front of a direct link, it vouches for nothing. Read
        # after the wall (round 7, Q-O3): read first, a shop page carrying a
        # listing marker was skipped unread, and its wall never met.
        listing = directory_listing(page.text) if wall is None else None
        if listing and landing:
            raise _Skip("no_report_link", f"{page_url} is a server's directory listing "
                                          f"({listing}), not a page of {site.key}'s, so no file "
                                          "it lists is followed")
        if doc_url is None:
            doc_url = report_link(page.text, in_front, site.key, self.keywords)
        terms = self._publisher_terms(site, page, page_url, root)
        if doc_url is None:
            raise _Skip("no_report_link", f"{page_url} links no report file on "
                                          f"{site.key}, and no further page is followed")
        # the reports the landing page itself names: one of them, found
        # through it, has met the page that would sell it (J-N1)
        names = page_title_stems(page.text, site.key)[0] if landing else set()
        # What the page in front says FOR the report (round 4): sold nothing
        # and carrying no doubt, and linking its exact address, it is E1.
        doubt = doubt_on(page.text, in_front) if wall is None and not listing else None
        front = _Front(url=in_front, landing=landing,
                       clean=wall is None and doubt is None and not listing,
                       doubt=doubt, links=_offered(page.text, in_front))
        self._fetch_report(candidate, site, doc_url, page_url if landing else "", terms,
                           page_names=names, front=front)

    def _page(self, site: E._Site, url: str):
        """robots.txt for `url`, then `url` itself as a page, withholding a
        file that answers it. Asked once per lookup: a publisher's root that
        failed for one candidate is not asked again for the next."""
        if url in self.failed_pages:
            raise self.failed_pages[url]
        try:
            self._robots_ok(site, url)
            try:
                page = self.get(url, site, expect="page", withhold_files=True)
            except E._HopRefused as refused:
                raise _Skip(_refused_code(refused), refused.reason) from None
            except FetchError as error:
                self._no_payment_required(error, site)
                raise _Skip("fetch_failed", f"{url} could not be fetched: {error}",
                            status=error.status) from None
        except _Skip as skip:
            self.failed_pages[url] = skip
            raise
        self.read_pages[url] = page
        return page

    def _robots_ok(self, site: E._Site, url: str) -> None:
        """Check 2: robots.txt, read on this visit, allows `url` (unknown is a
        fail). A barrier on the way to it stops the publisher (`halt`)."""
        allowed = self.robots_permit(url, site)
        site.robots = self.robots.get(robots_url(url))
        if allowed is True:
            return
        if allowed is False:
            raise _Skip("robots_disallowed", f"robots.txt places {url} off-limits to automated "
                                             "tools")
        status = site.robots.status if site.robots else "unread"
        raise _Skip("robots_unavailable", f"robots.txt for {url} could not be read ({status}); "
                                          "unknown is a fail (§4)")

    def _page_wall(self, fetched, site: E._Site, page_url: str, *,
                   answered: str | None = None) -> _Wall | None:
        """Check 4 read on a page: the wall its wording makes it, met and kept
        (`_met_wall`), covering only what the page sells (`page_offers`) and,
        when the page answered a request for a file, that file's address
        (`answered`); None when its wording sells nothing. The publisher's
        other reports are judged on their own. "paywalled", never a barrier.
        Read before a page is taken for a server's directory listing (round
        7, Q-O3): a wall on a page that also looks like one stands. Read
        after, a listing marker on a shop page — "includes a directory
        listing for 400 producers", a layout table whose first link is
        "../" — made its wall a page that is gone, and the report it sold was
        filed on a press page's E1."""
        found = paywall_on(fetched.text, page_url)
        if not found:
            return None
        stems, years, sold, period = page_offers(fetched.text, page_url, site.key)
        urls = {page_url} | ({answered} if answered else set())
        return self._met_wall(site, page_url, found, urls=urls, stems=stems, sold=sold,
                              years=years, period=period,
                              files=_report_files(fetched.text, page_url),
                              printed=_stem_text(fetched.text))

    def _no_paywall(self, fetched, site: E._Site, *, page_url: str, doc_url: str) -> None:
        """Check 4 on a page that answers a request for the report's FILE: a
        redirect from the report's address to a page that sells it walls that
        address, whatever the page names. Never fetched past (R1)."""
        wall = self._page_wall(fetched, site, page_url, answered=doc_url)
        if wall is not None:
            raise _Skip("paywalled", wall.reason())

    def _no_payment_required(self, error: FetchError, site: E._Site) -> None:
        """HTTP 402 is a paywall by name. The fetcher reads it as an error,
        which for an entity's site is "no document here"; for a report it is
        the publisher asking to be paid (R1 check 4) — a paywall, kept as the
        library's, not as a barrier the entity path would honour. It walls the
        address asked for, and the report that address spells."""
        if error.status == 402:
            url = error.url or ""
            wall = self._met_wall(site, url, "HTTP 402 Payment Required", urls={url},
                                  stems={_url_stem(url)}, years=report_years("", [url]),
                                  period=address_period(url))
            raise _Skip("paywalled", wall.reason(), wall=wall)

    def _publisher_terms(self, site: E._Site, page, page_url: str, root: str):
        """Check 1, once per publisher per lookup: the terms the page that
        links the report links, else those the host's root links (R1). Read
        through the engine's terms reading, so §8's re-read rules apply as
        they are: a reading from an earlier download on this host is reused
        inside its window while robots.txt and the page's terms link are
        unchanged. Unclear means no."""
        if site.terms is not None:
            return site.terms
        site.page, site.page_html, site.page_url = page, page.text, page_url
        if not self._own_terms_links(site) and page_url != root:
            try:
                rooted = self._page(site, root)
            except _Skip as skip:
                # the terms could not be read where R1 says to look: unclear,
                # which is no, for this publisher's every candidate
                reason = (f"{site.host}: the page links no terms of use, and the host's root "
                          f"could not be read for them ({skip.reason}); unclear means no (§4)")
                self.publisher_no[site.key] = ("terms_unclear", reason)
                raise _Skip("terms_unclear", reason) from None
            if not rooted.withheld and is_page(rooted):
                site.page, site.page_html, site.page_url = rooted, rooted.text, root
        site.robots = self.robots.get(robots_url(site.page_url)) or site.robots
        terms = self._terms_for(site, self._publisher_memory(site))
        site.terms = terms
        if terms.reused:
            self.note(f"terms of {site.host} reused from the reading of "
                      f"{terms.read_at.date().isoformat()} (re-read every "
                      f"{self.s.retrieval_terms_reread_days} days, when robots.txt changes, or "
                      "when the page links other terms)")
        if terms.verdict != PERMITTED:
            code = "terms_forbidden" if terms.verdict == FORBIDDEN else "terms_unclear"
            reason = f"{site.host}: {terms.reason}"
            self.publisher_no[site.key] = (code, reason)
            raise _Skip(code, reason)
        # R6: quoted, never acted on.
        self.licence[site.key] = licence_notes(terms.text)
        return terms

    def _publisher_memory(self, site: E._Site) -> dict | None:
        """The last reading of this host's terms that a download rested on,
        from its receipt, in the shape `_terms_for` reads a register entry's:
        what lets §8's window apply to a publisher, which has no register
        entry. Only a permitting reading is ever on a receipt."""
        bare = E._bare_host(E._wire_host(site.host))
        with self.e.sessions() as db:
            row = db.scalars(select(Receipt).where(
                Receipt.route == ROUTE_INDUSTRY,
                Receipt.publisher_host.in_((site.host, bare, f"www.{bare}")),
                Receipt.terms_read_at.is_not(None), Receipt.terms_text.is_not(None))
                .order_by(Receipt.created_at.desc())).first()
            if row is None:
                return None
            return {"site_host": row.publisher_host, "terms_url": row.terms_url,
                    "terms_text": row.terms_text, "terms_sha256": row.terms_sha256,
                    "terms_verdict": row.terms_verdict,
                    "terms_reason": "the terms as last read for an earlier download from "
                                    "this publisher",
                    "terms_read_at_dt": E._aware(row.terms_read_at),
                    "robots_sha256": row.robots_sha256}

    # ---------------------------------------------------------- download

    def _fetch_report(self, candidate: Candidate, site: E._Site, doc_url: str, page_url: str,
                      terms, *, page_names: set[str] = frozenset(),
                      front: _Front | None = None) -> None:
        doubt = _front_doubt(front) if front is not None else None
        if doubt:
            # the doubt the page in front of this address carries reaches a
            # library entry at it, whether or not it is downloaded (N-M5)
            self.doubted_at.setdefault(strict_address(doc_url), ("doubt_on_page", doubt))
        known = self._library_by_url(doc_url, page=False)
        if known is not None:
            # a landing page re-read on a refresh, still linking the report the
            # library holds: not downloaded again
            self._found_known(candidate.url, known)
            return
        host = E._host(doc_url)
        elsewhere = C.not_own_site_host(host)
        if elsewhere:
            raise _Skip("not_own_site", f"{doc_url} is not on the publisher's own site: "
                                        f"{elsewhere}")
        if C.registrable_domain(host) != site.key:
            raise _Skip("not_own_site", f"{doc_url} is linked from {site.host} but sits on "
                                        f"{host}, which is not the publisher's own site "
                                        f"({site.key})")
        walled = self._wall_for(site.key, urls={doc_url}, stems={_url_stem(doc_url)} - {""},
                                years=report_years("", [doc_url]))
        if walled is not None:
            raise _Skip("paywalled", walled[0].reason(earlier=walled[1]))
        if strict_address(doc_url) in self.fetched_files:
            # At most once per address per lookup (round 4): listed directly
            # and linked from a page, one file was fetched twice. The page it
            # is reached through now is evidence about that one download.
            self.note(f"{doc_url} was fetched once on this lookup already, so it is not asked "
                      "for again")
            earlier = self.fetched_files[strict_address(doc_url)]
            if earlier is not None and front is not None:
                self._take_front(earlier, front, doc_url, page_names)
            elif front is not None:
                # refused once read (V2-1): this page's doubt is about those
                # same bytes, not about this address alone
                self._unfiled_front(self.unfiled_at.get(strict_address(doc_url), ""), front)
            return
        try:
            self._robots_ok(site, doc_url)
            self.fetched_files[strict_address(doc_url)] = None
            try:
                fetched = self.get(doc_url, site)   # a document request: the strict reading
            except E._HopRefused as refused:
                raise _Skip(_refused_code(refused), refused.reason) from None
            except FetchError as error:
                self._no_payment_required(error, site)
                raise _Skip("fetch_failed", f"the report could not be fetched: {error}") from None
        except E._Halt:
            # The master switch, read off at the report's own request (ADR-0042):
            # its robots.txt, the request, or a hop of its redirect. The lookup
            # stops as it did, and the report already chosen has its row naming
            # the switch: with none, only the notes named it, and the lookup
            # read "blocked — nothing fetched" with its request on the wire.
            if self.switched_off is not None:
                self._skip(doc_url, E.INTERNET_DOCUMENTS_OFF, self.switched_off)
            raise
        if is_page(fetched):
            # a page answering a request for the file: a wall, or not a report
            self._no_paywall(fetched, site, page_url=fetched.final_url or doc_url,
                             doc_url=doc_url)
        final = fetched.final_url or fetched.url
        self.fetched_files.setdefault(strict_address(final), None)
        via = f" (redirected from {doc_url})" if final != fetched.url else ""
        final_host = E._host(final)
        notes = list(self.licence.get(site.key, []))
        checks = {
            "bots_permitted": E._check(True, terms.reason),
            "investor_section_open": E._check(True, f"robots.txt allows {final}{via}"),
            "own_site": E._check(True, f"{final} is on {final_host}, the publisher's own site "
                                       f"({site.key}), not a re-upload, file-sharing or "
                                       f"aggregator host{via}"),
            "no_barrier": E._check(True, "no login, human check or block was met, and no "
                                         "paywall on the page in front of the report, on a "
                                         "page answering for its file, or on its own first "
                                         "pages"),
        }
        name = PurePosixPath(urlsplit(doc_url).path).name or "industry-report.pdf"
        download = E._Download(url=fetched.url, final_url=fetched.final_url,
                               content=fetched.content, content_type=fetched.content_type,
                               filename=E._safe_filename(name, "industry-report"),
                               route=ROUTE_INDUSTRY, fetched_at=E._aware(utcnow()),
                               page_url=page_url, terms=terms,
                               robots=self.robots.get(robots_url(final)) or site.robots,
                               checks=checks, tried=[INDUSTRY_KIND])
        # every download, whatever becomes of it (round 5, N-L3): counted only
        # for a report filed, a lookup that held its report said it fetched
        # nothing from the web
        self.fetched += 1
        try:
            found = self._confirmed(candidate, download, site, notes, page_names=page_names)
        except _Skip as skip:
            # Refused once its bytes were read, for its age, its topic or its
            # scope (V2-1): the page in front of it still speaks for those
            # bytes, as `_take_front` would have had it speak for a report
            # found, and so does every address it was asked for at.
            unfiled = self.unfiled.get(skip.sha256) if skip.sha256 else None
            if unfiled is not None:
                unfiled.addresses |= {doc_url, final}
                for address in (doc_url, final):
                    self.unfiled_at[strict_address(address)] = skip.sha256
                if front is not None:
                    self._unfiled_front(skip.sha256, front)
            raise
        found.addresses |= {doc_url, final}
        if front is not None:
            self._take_front(found, front, doc_url, page_names)
        for address in found.addresses:
            self.fetched_files[strict_address(address)] = found
        self.found.append(found)

    def _take_front(self, found: _Confirmed, front: _Front, doc_url: str,
                    page_names: set[str]) -> None:
        """What the page in front of a report says for it (round 4): a doubt
        on it — the walk's landing page, or the root in front of a direct
        link (round 5, N-L2) — holds it (`doubt_on_page`); a clean page in
        front that links its exact address — the file's own host and path,
        strictly compared (round 6, P-O3) — is E1; and a landing page
        that names it has met the page that would sell it (J-N1), so no
        landing check is owed."""
        doubt = _front_doubt(front)
        if doubt:
            found.doubts.append(("doubt_on_page", doubt))
        if front.clean and found.e1 is None and \
                _strict(found.addresses | {doc_url}) & _strict(front.links):
            found.e1 = front.url
        if front.landing and _names(found.stem, page_names, found.publisher_vocabulary):
            found.named = True

    def _unfiled_bytes(self, sha256: str, site: E._Site, addresses: set[str],
                       stems: set[str], years: set[int],
                       doubts: list[tuple[str, str]]) -> None:
        """Keep what a refused download's bytes were met with (`_Unfiled`):
        the addresses and stems it was read by, and the file's own doubts.
        One record per sha256, however many addresses the bytes were read
        at."""
        unfiled = self.unfiled.setdefault(sha256, _Unfiled(sha256=sha256, key=site.key))
        unfiled.addresses |= set(addresses)
        unfiled.stems |= {s for s in stems if s}
        unfiled.years |= set(years)
        unfiled.doubts += [d for d in doubts if d not in unfiled.doubts]
        for address in addresses:
            self.unfiled_at[strict_address(address)] = sha256

    def _unfiled_front(self, sha256: str, front: _Front) -> None:
        """The doubt a page in front of a refused download carries, kept
        for its bytes; nothing when the page carries none or the bytes were
        never read."""
        unfiled = self.unfiled.get(sha256) if sha256 else None
        doubt = _front_doubt(front)
        if unfiled is not None and doubt and ("doubt_on_page", doubt) not in unfiled.doubts:
            unfiled.doubts.append(("doubt_on_page", doubt))

    def _receipt_for(self, download: E._Download, outcome: str, notes: list[str], site: E._Site,
                     document_id: str | None = None) -> str:
        """The receipt of one download (R8), in a transaction of its own."""
        with self.e.sessions() as db:
            receipt = self._receipt(db, download, document_id, outcome)
            receipt.publisher_host = site.host
            receipt.licence_notes = list(notes)
            db.commit()
            return receipt.id

    def _walled_receipt(self, download: E._Download, wall: _Wall, earlier: bool,
                        notes: list[str], site: E._Site) -> str:
        """The receipt of a download a paywall turned out to stand in front
        of: unconfirmed, and its no_barrier check failed, with where."""
        reason = wall.reason(earlier=earlier)
        return self._unfiled_receipt(download, notes, site, no_barrier=E._check(False, reason),
                                     free_release=E._check(False, reason))

    def _unfiled_receipt(self, download: E._Download, notes: list[str], site: E._Site,
                         **checks) -> str:
        """The receipt of a download that ends a report unfiled, "unconfirmed",
        carrying a FAILED check that names why (J-N7): `no_barrier` for a
        report sold or one whose sale could not be checked, `in_scope` for one
        about another market, `newest` for one the library holds a newer copy
        or a later printing of, `library_open` for one the library no longer
        files into this case, and the confirmation's own `topic`, `year` and
        `full`. Said only in the detail of a passing check, a paid copy read
        as a report that merely failed confirmation."""
        download.checks = {**download.checks, **checks}
        return self._receipt_for(download, "unconfirmed", notes, site)

    def _site_names(self, key: str) -> tuple[str, ...]:
        """The names the publisher's own pages, as this lookup read them, give
        it (F9): their og:site_name, and the part their titles end in when two
        pages or more end in it ("Publications — Ferrum Research", "Global
        Steel Outlook — Ferrum Research")."""
        names: list[str] = []
        suffixes: dict[str, int] = {}
        for url, page in self.read_pages.items():
            if C.registrable_domain(E._host(getattr(page, "final_url", None) or url)) != key:
                continue
            html = getattr(page, "text", "") or ""
            names += [html_to_text(m.group(1)) for m in _SITE_NAME.finditer(html)]
            found = _TITLE_TAG.search(html)
            parts = _TITLE_PARTS.split(html_to_text(found.group(1))) if found else []
            if len(parts) > 1 and parts[-1].strip():
                last = plain_words(parts[-1])
                suffixes[last] = suffixes.get(last, 0) + 1
        names += [suffix for suffix, n in suffixes.items() if n >= 2]
        return tuple(dict.fromkeys(n for n in names if n.strip()))

    def _confirmed(self, candidate: Candidate, download: E._Download, site: E._Site,
                   notes: list[str], *, page_names: set[str] = frozenset()) -> _Confirmed:
        """The scan, the format, a licensed copy, then R2 and the scope.
        Every way out of here after the download writes the receipt the
        download is owed, with the failed check that says why."""
        download.infected = self.c.scan(download.content, download.filename) or ""
        if download.infected:
            receipt = self._receipt_for(download, "infected", notes, site)
            raise _Skip("infected", f"the file failed the AV scan: {download.infected}", receipt)
        try:
            download.rendering = E.render(download.content, download.content_type,
                                          download.filename)
        except E._Unsupported as exc:
            download.unsupported = str(exc)
            receipt = self._unfiled_receipt(download, notes, site, full=E._check(False, str(exc)))
            raise _Skip("not_a_report", str(exc), receipt) from None
        rendering = download.rendering
        if rendering.filed_as != "original" or \
                not rendering.filename.lower().endswith(_REPORT_EXTENSIONS):
            why = f"{download.final_url or download.url} answered with a page, not a report file"
            receipt = self._unfiled_receipt(download, notes, site, full=E._check(False, why))
            raise _Skip("not_a_report", why, receipt)
        names = self._site_names(site.key)
        cover = read_cover(rendering.text, site.key, names)
        cover_title = cover.title
        title = cover_title or download.filename
        stem = title_stem(title)
        addresses = {download.url, download.final_url or download.url}
        meta = pdf_title(rendering.content)
        stems = report_stems(cover, meta_title=meta, urls=addresses) | ({stem} - {""})
        sha256 = E._sha(rendering.content)
        marked = licensed_copy(rendering.text)
        if marked:
            # This FILE only, by its addresses and its bytes (J-N4): walled by
            # its title stem, a licensed copy withdrew every other edition of
            # the report and every report of that title from the library.
            wall = self._met_wall(site, download.final_url or download.url, marked,
                                  urls=addresses, sha256=sha256, what="copy")
            self._refuse_bytes(wall, sha256)
            receipt = self._walled_receipt(download, wall, False, notes, site)
            raise _Skip("paywalled", wall.reason(), receipt)
        # the period a wall's year is read against: the cover's printed year
        # alone, now the file is read (F7)
        walled = self._wall_for(site.key, urls=addresses, stems=stems,
                                years=report_years(cover_title), sha256=sha256)
        if walled is not None:
            # refused, and remembered by the bytes (N-M6)
            self._refuse_bytes(walled[0], sha256)
            receipt = self._walled_receipt(download, *walled, notes, site)
            raise _Skip("paywalled", walled[0].reason(earlier=walled[1]), receipt)
        # What the file says of its own release (round 4): its open release is
        # E2; a marker beside an open line, or the wording of a sample, holds
        # it for an analyst. A plain licensed copy was refused above. Read
        # BEFORE the confirmation, which can refuse the file for its age or
        # its topic: read after, a stale entry of these bytes never met the
        # file's own conflict or sample wording, and a longer validity rule
        # revived it over them (V2-1).
        kind, said = licence_reading(rendering.text)
        doubts = ([("licence_conflict", f"its first pages say '{said}'")]
                  if kind == "conflict" else [])
        sample = sample_of_paid(rendering.text)
        if sample:
            doubts.append(("sample_of_paid", f"it says '{sample}'"))
        dates = pdf_dates(rendering.content)
        # the floor the library's staleness follows (ADR-0041): filed today
        # under a rule that stales it on the next read, a report was a stale
        # one in a new case
        min_year = V.min_period_year(self.validity_rule, today=self.now.date(),
                                     fallback_years=int(self.s.retrieval_industry_max_age_years))
        result = confirm_industry_report(rendering.text, industry_name=self.industry_name,
                                         sector_name=self.sector_name, keywords=self.keywords,
                                         min_year=min_year,
                                         page_count=download.page_count or rendering.page_count,
                                         metadata_years=[int(d[:4]) for d in dates],
                                         now=self.now, publisher=site.key,
                                         publisher_names=names)
        if not result.ok:
            checks = result.checks
            code = ("off_topic" if checks["topic"]["pass"] is not True else
                    "period_unknown" if checks["year"]["pass"] is None else
                    "too_old" if checks["year"]["pass"] is False else "not_full_report")
            receipt = self._unfiled_receipt(download, notes, site, **checks)
            self._unfiled_bytes(sha256, site, addresses, stems, report_years(cover_title),
                                doubts)
            raise _Skip(code, f"{download.filename} is not an industry report this case can "
                              "use: " + "; ".join(result.reasons), receipt, sha256=sha256)
        countries = report_scope(rendering.text, site.key, names)
        if not self._covers({"country": countries[0] if countries else "",
                             "countries": countries}):
            why = _out_of_scope(title, countries, self)
            receipt = self._unfiled_receipt(download, notes, site, in_scope=E._check(False, why))
            self._unfiled_bytes(sha256, site, addresses, stems, report_years(cover_title),
                                doubts)
            raise _Skip("out_of_scope", why, receipt, sha256=sha256)
        vocabulary = _publisher_vocabulary(site.key, (*cover.publishers, *names))
        return _Confirmed(url=candidate.url, download=download, rendering=rendering,
                          year=int(result.year), title=title, stem=stem,
                          sha256=sha256, notes=notes, site=site,
                          countries=countries,
                          published_on=published_on(rendering.text, dates, int(result.year)),
                          years=report_years(cover_title),
                          # by its title line's stem alone: a page that names
                          # only its series banner, or its address's words,
                          # has not been shown to be this report's own page;
                          # nor one that names only the publisher (F9)
                          named=_names(stem, page_names, vocabulary),
                          stems=stems, title_line=cover_title, meta_title=meta,
                          cover_lines=cover.others, publisher_vocabulary=vocabulary,
                          open_line=said if kind == "open" else "", doubts=doubts,
                          addresses=set(addresses))

    # ---------------------------------------------------------- filing

    def _file_found(self) -> None:
        """THE OUTCOME LATTICE (round 4), for every report this lookup decided
        on, once every candidate is decided; one outcome per report, and the
        strongest wins — a wall beats a doubt, a doubt beats evidence, and a
        wall or a doubt met for the report anywhere in the lookup counts even
        where a page vouched for it:

          REFUSED  a paywall met now or earlier covers it (the covers rule,
                   L1), or its own pages mark a licensed copy: as before,
                   with the receipt its download is owed;
          HELD     a doubt (`_held_reason`): kept apart for an analyst, its
                   bytes in the library as "held", filed into no case;
          FILED    only on positive evidence of a free release — E1, a page
                   of the publisher's own that sells nothing, carries no
                   doubt and links this exact file; or E2, the file's own
                   open release — and nothing above.

        Filed on "no sale found", every round of review found a sale worded
        some way the reader did not know, and the paid report was filed:
        a deny-list fails open. The receipt's `free_release` check says which
        (pass true, the page or the line; null, the held reason; false, the
        wall).

        A REPORT is its bytes: the same file reached at two addresses is
        decided once, on everything the lookup met for either — a wall or a
        doubt met for one address holds or refuses both, and the page that
        vouches for one vouches for the bytes. Decided per address, a mirror
        the clean page did not link moved the report it had just filed to
        "held"."""
        pools: dict[str, list[_Confirmed]] = {}
        for found in self.found:
            pools.setdefault(found.sha256, []).append(found)
        for found in self.found:
            pool = pools[found.sha256]
            download = found.download
            walled = self._pool_wall(pool)
            if walled is not None:
                self._refuse_bytes(walled[0], found.sha256)
                receipt = self._walled_receipt(download, *walled, found.notes, found.site)
                self._skip(found.url, "paywalled", walled[0].reason(earlier=walled[1]), receipt)
                continue
            self._barrier_check(found)
            held = self._held_reason(pool)
            try:
                if held is not None:
                    self._hold(found, *held)
                    continue
                download.checks = {**download.checks,
                                   "free_release": E._check(True, self._evidence(pool))}
                self._into_library(found)
            except _Skip as skip:
                self._skip(found.url, skip.code, skip.reason, skip.receipt_id)

    def _pool_wall(self, pool: list[_Confirmed]) -> tuple[_Wall, bool] | None:
        """The wall that covers a report, by any address, stem or year any
        download of its bytes was read with."""
        addresses = {a for found in pool
                     for a in found.addresses | {found.download.url,
                                                 found.download.final_url or found.download.url}}
        stems = {s for found in pool for s in found.stems | {found.stem}} - {""}
        for found in pool:
            walled = self._wall_for(found.site.key, urls=addresses, stems=stems,
                                    years=found.years, sha256=found.sha256)
            if walled is not None:
                return walled
        return None

    def _barrier_check(self, found: _Confirmed) -> None:
        """The receipt's `no_barrier`, as the checks found it: passed where
        the page in front of the report named it, or its landing check was
        made and met nothing; could not tell (pass None, S1) where the check
        could not be made; failed where a barrier was met on the way to it."""
        if found.named:
            return
        download = found.download
        if found.landing is not None:
            download.checks = {**download.checks, "no_barrier": E._check(True, found.landing)}
            return
        code, reason = found.unchecked or ("unchecked_paywall", self._unchecked_words(found))
        download.checks = {**download.checks, "no_barrier": E._check(
            None if code == "unchecked_paywall" else False, reason)}

    def _unchecked_words(self, found: _Confirmed) -> str:
        return (f"{UNCHECKED}: '{found.title}' was not named by a page in front of it, and its "
                "own page was not searched for")

    def _held_reason(self, pool: list[_Confirmed]) -> tuple[str, str] | None:
        """Why a report no wall covers is HELD, the strongest reason when
        several are met (`HELD_REASONS`'s order); None when nothing doubts it
        and E1 or E2 shows it released free. `pool`: every download of its
        bytes this lookup decided on."""
        reasons = self._selling_pages_doubt(
            {f.site.key for f in pool}, {a for found in pool for a in found.addresses},
            {s for found in pool for s in found.stems | {found.stem}} - {""})
        reasons += [doubt for found in pool for doubt in found.doubts]
        if not any(found.named for found in pool):
            # a landing check not made or not finished — the vendor, the cap,
            # no phrase, a page unread, a barrier on the way — is a doubt
            unchecked = next((found for found in pool if found.landing is None), None)
            if unchecked is not None:
                reasons.append(("unchecked_paywall", (unchecked.unchecked or (
                    "", self._unchecked_words(unchecked)))[1]))
        if not reasons and not any(found.e1 or found.open_line for found in pool):
            first = pool[0]
            searched = f"; {first.landing}" if first.landing else ""
            reasons.append(("no_free_release", f"'{first.title}'{searched}"))
        if not reasons:
            return None
        return min(reasons, key=lambda reason: HELD_REASONS.index(reason[0]))

    def _selling_pages_doubt(self, keys: set[str], addresses: set[str],
                             stems: set[str]) -> list[tuple[str, str]]:
        """The doubts the selling pages this lookup met hold a report's bytes
        for, by the addresses and the stems they were read by: rule (c), a
        selling page that links one of the addresses among two report files
        or more; and N-L1, one that prints a title stem and covers nothing."""
        reasons: list[tuple[str, str]] = []
        for wall in (w for key in keys for w in self._walls_for(key)):
            if wall.links_among_others(addresses):
                reasons.append(("selling_page_links_it",
                                f"{wall.url} sells ('{wall.quote}') and links this file among "
                                f"{len(wall.files)} report files"))
                break
        # N-L1 (round 5): EVERY selling page this lookup read — the walk's
        # landing pages, the roots in front of direct links, the landing
        # check's pages — that prints the report's title and covers nothing
        # holds it (F3). Read on the landing check's pages alone, a bundle's
        # selling page the walk read, printing the title, held nothing, and a
        # clean page's E1 filed the report beside its sale.
        for wall in self.walls:
            printed = prints_stem_text(wall.printed, stems) if wall.what == "page" else None
            if printed:
                reasons.append(("selling_page_names_it",
                                f"{wall.url} sells ('{wall.quote}') and prints '{printed}'"))
                break
        return reasons

    def _evidence(self, pool: list[_Confirmed]) -> str:
        """The free_release check's detail on a filed report: E1's page, else
        E2's line."""
        vouched = next((found for found in pool if found.e1), None)
        if vouched is not None:
            return (f"{vouched.e1}, a page of {vouched.site.key}'s own that sells nothing and "
                    "carries no doubt, links this exact file (E1)")
        line = next(found.open_line for found in pool if found.open_line)
        return f"the report's own first pages state its open release: '{line}' (E2)"

    def _hold(self, found: _Confirmed, code: str, detail: str, *, met: bool = True) -> None:
        """HELD (round 4): the report's bytes kept in the library as a "held"
        entry, so a reviewer can be shown what was held, and filed into no
        case; its receipt "held", its row `held_for_review`. The same bytes
        already held in this industry are not held again: the row points at
        that entry. The same bytes ACTIVE, met with this doubt, move to held
        in EVERY industry (round 5, N-M4); the copies already filed in cases
        stay where they are; an entry a reviewer approved stays active
        (round 6, P-O2). `met`: the doubt was met by this lookup, not only
        inherited from the entry another industry holds."""
        download, site, stem = found.download, found.site, found.stem
        words = held_words(code, detail)
        download.kinds = [INDUSTRY_KIND]
        held_now: list[str] = []
        if met and code in _DOUBTS and self._stale_here(found.sha256):
            # This industry's STALE entry of these bytes is held by the doubt
            # BEFORE the library is asked (ADR-0041, V-1): asked first, it
            # answered "stale", the doubt was applied to nothing, and a
            # longer validity rule revived the entry over it.
            held_now = self._hold_bytes(found.sha256, code, words)
        try:
            same = self._library_says(found)
        except _Skip:
            # The library's own answer ends the row — a later edition here,
            # these bytes withdrawn or rejected — but not the doubt: it still
            # holds every active or stale entry of these bytes in the other
            # industries. Raised first, the doubt died with the row, and
            # another industry's entry of the same bytes went on being filed
            # (V2-1).
            if met and code in _DOUBTS:
                self._hold_bytes(found.sha256, code, words)
            raise
        if met and code in _DOUBTS:
            self._hold_bytes(found.sha256, code, words)
        if same is not None and same["status"] == "active" and \
                (code not in _DOUBTS or same["approved_by"]):
            # Nothing met now ties these bytes to a sale; only no evidence was
            # found for them at this address, or no check could be made. The
            # library's entry rests on the evidence an earlier lookup found,
            # and stands: the case is filed it from the library, as every
            # case of the industry is. So does an entry a reviewer approved,
            # whatever doubt is met (round 6, P-O2).
            rests = ("a reviewer's approval, which a doubt met since does not undo"
                     if code in _DOUBTS else "the evidence an earlier lookup found")
            download.checks = {**download.checks, "free_release": E._check(True, (
                f"the library holds these same bytes as an active report ('{same['title']}'), "
                f"filed on {rests}"))}
            if code in _DOUBTS:
                self.note(f"'{same['title']}' stays in the library on a reviewer's approval: "
                          f"{words}")
            self._into_library(found)
            return
        download.checks = {**download.checks, "free_release": E._check(None, words)}
        if same is not None:
            receipt = self._receipt_for(download, "held", found.notes, site)
            if same["status"] == "active" or same["id"] in held_now:
                # moved to held above, with every active entry of its bytes
                self._held_row(found.url, same["id"], code, words, receipt)
            else:
                self._held_row(found.url, same["id"], same["held_reason"] or code,
                               held_words(same["held_reason"] or code,
                                          "the library already holds these same bytes for "
                                          "review"), receipt)
            return
        rendering = found.rendering
        self._unstored(found, held=(code, detail))
        store_report(self.s, found.sha256, rendering.filename, rendering.content)
        with self.e.sessions() as db:
            receipt = self._receipt(db, download, None, "held")
            receipt.publisher_host = site.host
            receipt.licence_notes = list(found.notes)
            row = LibraryEntry(
                industry_code=self.industry_code,
                country=found.countries[0] if found.countries else "",
                countries=list(found.countries), title=found.title[:300], title_stem=stem,
                stems=sorted(found.stems | ({stem} - {""})), publisher_host=site.host,
                source_url=download.url, final_url=download.final_url or download.url,
                page_url=download.page_url, sha256=found.sha256,
                size_bytes=len(rendering.content), filename=rendering.filename,
                content_type=rendering.content_type, period_year=found.year,
                published_on=found.published_on, pages=rendering.page_count,
                licence_notes=list(found.notes), receipt_id=receipt.id,
                lookup_id=self.lookup_id, status="held", held_reason=code, held_detail=words,
                held_case_id=self.case_id, held_lookup_id=self.lookup_id,
                fetched_at=download.fetched_at, updated_at=utcnow())
            db.add(row)
            db.commit()
            entry_id, receipt_id = row.id, receipt.id
        self._held_row(found.url, entry_id, code, words, receipt_id)

    def _held_row(self, url: str, entry_id: str, code: str, words: str,
                  receipt_id: str | None, held_here: bool = True) -> None:
        """The lookup's row for a held report: `held_for_review`, the entry,
        and the held reason in plain words. `held_here`: the entry is one this
        lookup's industry holds, which it counts as held; another industry's,
        pointed at for its review, it does not."""
        self.skipped.append({"url": url, "reason_code": "held_for_review", "reason": words,
                             "receipt_id": receipt_id, "library_entry_id": entry_id,
                             "held_reason": code})
        if held_here and entry_id not in self.held_ids:
            self.held_ids.append(entry_id)

    def _hold_entry(self, entry_id: str, code: str, words: str, *, why: str = "") -> bool:
        """An ACTIVE library entry moved to "held" by a doubt this lookup met,
        or another industry holds its bytes on: filed into no new case until a
        reviewer approves it again. The cases that hold a copy keep theirs,
        each under its own retention. Never an entry a reviewer approved. A
        STALE one too (ADR-0041): its age is no answer to the doubt, and a
        reviewer approving it is told the rule's word on its age then."""
        today = self.now.date().isoformat()
        with self.e.sessions() as db:
            row = db.get(LibraryEntry, entry_id)
            # A reviewer's APPROVAL stands against a doubt (round 6, P-O2):
            # the reviewer saw the bytes, and a doubt is weaker than that
            # judgment. Moved back to held, an approved report went out of
            # every case on a page that offered a sample. A wall still
            # withdraws it (`_withdraw_walled`).
            if row is None or row.status not in _DOUBTED or row.approved_by:
                return False
            said = f"held on {today} by industry lookup {self.lookup_id}: {words}"
            row.status, row.note = "held", f"{row.note} | then {said}" if row.note else said
            row.held_reason, row.held_detail = code, words
            row.held_case_id, row.held_lookup_id = self.case_id, self.lookup_id
            row.updated_at = utcnow()
            cases = len(set(db.scalars(select(LibraryLink.case_id).where(
                LibraryLink.entry_id == row.id)).all()))
            title, host, industry = row.title, row.publisher_host, row.industry_code
            db.commit()
        kept = (f"; the {cases} case(s) that already hold a copy keep it" if cases else "")
        self.library_held.append({"id": entry_id, "reason": code})
        # another industry's entry of the same bytes (N-M4) says whose it is
        under = f" (filed for the {industry} industry)" if industry != self.industry_code else ""
        self.note(f"'{title}' ({host}){under} is held for an analyst's review{why}: {words}. No "
                  f"new case is filed it until a reviewer approves it{kept}")
        return True

    def _check_landings(self) -> None:
        """J-N1, the landing check: every report found that no page read in
        front of it names — linked directly, or reached from a page that is
        not its own — is searched for by its own page before it is filed, at
        most `retrieval_industry_max_candidates` REPORTS per lookup, however
        many searches each takes. Never raises: a check not made leaves its
        report out."""
        cap = int(self.s.retrieval_industry_max_candidates)
        made = 0
        for found in self.found:
            if found.named or found.landing is not None or found.unchecked is not None:
                continue
            if made >= cap:
                found.unchecked = (
                    "unchecked_paywall", f"{UNCHECKED}: '{found.title}' was linked directly, and "
                    f"this lookup had made the {cap} landing checks it may make "
                    "(retrieval_industry_max_candidates); it is not filed (R1 check 4)")
                continue
            made += 1
            try:
                self._check_landing(found)
            except E._Halt:
                # the master switch, read off before a request the check would
                # send (ADR-0042): said as itself, never as an internal error
                found.unchecked = (
                    "unchecked_paywall", f"{UNCHECKED}: the search for the page selling "
                    f"'{found.title}' stopped, as {self.switched_off or 'no request may be sent'}"
                    "; it is not filed (R1 check 4)")
            except Exception:
                log.exception("industry lookup %s: the landing check of %s failed",
                              self.lookup_id, found.url)
                found.unchecked = (
                    "unchecked_paywall", f"{UNCHECKED}: the search for the page selling "
                    f"'{found.title}' stopped on an internal error; it is not filed (R1 check 4)")

    def _landing_phrases(self, found: _Confirmed) -> list[str]:
        """What a landing check searches for (K-H4): one quoted phrase per
        distinct title stem, at most `_LANDING_QUERIES`, ranked by where the
        stem was read — the title line, the cover's other title lines and
        banners (round 4, F5: asked only for a dated header taken as the title,
        "Global Steel Outlook" under it was never searched, and the page the
        index returned for it was never read), the file's own /Title, the
        address.
        Each the longest run of words AS PRINTED there with no year or
        number in it (`quoted_phrase`): taken out from anywhere in the
        title, "Global Steel Outlook 2026: Navigating Overcapacity" was
        searched for as a phrase its own selling page does not contain."""
        download = found.download
        sources = [found.title_line, *found.cover_lines, found.meta_title,
                   _address_words(download.url), _address_words(download.final_url or "")]
        phrases: list[str] = []
        for text in sources:
            phrase = quoted_phrase(text)
            if phrase and phrase not in phrases:
                phrases.append(phrase)
        return phrases[:_LANDING_QUERIES]

    def _check_landing(self, found: _Confirmed) -> None:
        """One report's landing check. A site-restricted search for its own
        page per distinct title stem, `site:<registrable domain> "<phrase>"`,
        country-free, through the industry search (`_landing_phrases`),
        stopping at the first search that meets a wall covering it; of each
        search's results only PAGES on the report's own registrable domain —
        never a file with a report file's extension, never another domain,
        never a re-upload host — ranked by the words of the report's stems
        their address and title share (L2), and at most `_LANDING_PAGES` of
        them, each read through the same polite fetcher, robots.txt reading
        and barrier rules as any page (`_page`). A download-shaped address
        with no file extension is read as the page it may be (K-M2): the
        fetcher withholds a file that answers a page request. A wall met
        there is kept, and refuses the report in `_file_found` if it covers
        it — by the covers rule, or because the page sells and names no
        DIFFERENT report (L1, `_landing_covers`); a barrier halts the
        publisher as on any page. Fails closed: the vendor refused or could
        not answer, a page found could not be read, the publisher put up a
        barrier — the report is not filed, and its receipt's no_barrier says
        why."""
        site, key, download = found.site, found.site.key, found.download
        how = (f"reached through {download.page_url}, which does not name it"
               if download.page_url else "linked directly")
        phrases = self._landing_phrases(found)
        if not phrases:
            found.unchecked = (
                "unchecked_paywall", f"{UNCHECKED}: '{found.title}' was {how} and has no title "
                f"of two words or more to search for its own page by, so whether {key} sells it "
                "is not known; it is not filed (R1 check 4)")
            return
        addresses = found.addresses | {download.url, download.final_url or download.url}
        stems = found.stems | ({found.stem} - {""})
        read: set[str] = set()
        clean = selling_other = parents = 0
        queries: list[str] = []
        for phrase in phrases:
            query = f'site:{key} "{phrase}"'
            results, why = self._landing_search(query)
            if results is None:
                found.unchecked = (
                    "unchecked_paywall", f"{UNCHECKED}: '{found.title}' was {how}, and the "
                    f"search for its own page ({query}) could not be made: {why}. Whether {key} "
                    "sells it is not known, so it is not filed (R1 check 4)")
                self.note(f"the landing check of '{found.title}' could not be made ({why}); it "
                          "is not filed")
                return
            queries.append(query)
            for result in self._landing_pages(results, key, stems):
                if result.url in read:
                    continue
                read.add(result.url)
                read_as = self._landing_read(found, result.url, addresses, stems)
                if read_as is None:
                    return
                clean += read_as == "clean"
                selling_other += read_as == "selling"
        # PARENT PAGES (round 5, N-H7): no search gave E1, so the listing
        # pages the file's own address sits under are read — "/reports/2026/",
        # then "/reports/" — as pages, through the same fetcher, robots.txt
        # and barrier rules, on the same wall and doubt rules, within the
        # report's page cap, and never a file. A publisher's report index is
        # where a file's free release is shown when no page names its title
        # as the search phrases it; given up before them, the free report was
        # held for no reason a reviewer could act on.
        if found.e1 is None:
            for url in parent_pages(download.url, download.final_url or ""):
                if url in read or len(read) >= _REPORT_PAGES:
                    continue
                read.add(url)
                read_as = self._landing_read(found, url, addresses, stems, parent=True)
                if read_as is None:
                    return
                parents += read_as in ("clean", "selling")
                if found.e1 is not None:
                    break
        if clean or selling_other:
            said = (f"no paywall on {clean} page(s) of {key} the search found for this title"
                    + (f", and {selling_other} more sell(s) without being shown to sell this "
                       "report" if selling_other else ""))
        else:
            said = f"the search found no page of {key} for this title"
        if parents:
            said += f"; {parents} page(s) its address sits under were read for it"
        searched = "; ".join(queries)
        found.landing = (f"no login, human check or block was met, and no paywall on a page "
                         f"answering for its file or on its own first pages; {how}, its own "
                         f"page was searched for ({searched}): {said}")
        self.note(f"'{found.title}' was {how}, so its own page was searched for ({searched}): "
                  f"{said}")

    def _landing_read(self, found: _Confirmed, url: str, addresses: set[str], stems: set[str],
                      *, parent: bool = False) -> str | None:
        """One page a landing check reads for a report, the search's or a
        parent page of its address: "clean" (no wall; E1 when it links the
        file, a doubt when it carries one), "selling" (a wall that covers
        nothing here), "gone" (not there, or a file at a page's address);
        None when the check ends on it — a wall that covers the report, or a
        barrier, or (a search's page only) a page that could not be read,
        which keeps the report out. A parent page that cannot be read is no
        evidence and no finding: the report is still held for want of E1."""
        site, key = found.site, found.site.key
        try:
            page = self.read_pages.get(url) or self._page(site, url)
        except _PublisherStop as stop:
            found.unchecked = (stop.code, f"{stop.reason}. It was met checking {url} for a page "
                                          f"selling '{found.title}', so {UNCHECKED}, and it is "
                                          "not filed (R1 check 4)")
            return None
        except _Skip as skip:
            if skip.code == "paywalled":
                # an HTTP 402 on a page read for this report: it asks to be
                # paid and names nothing, so it covers the report (L1)
                self._landing_wall(skip.wall, found, addresses)
                return None
            if skip.status in (404, 410) or parent:
                # gone: the index is older than the site, and no page there
                # sells anything; or a listing that is not there to read
                return "gone"
            found.unchecked = (
                "unchecked_paywall", f"{UNCHECKED}: {url}, a page of {key} the search found for "
                f"'{found.title}', could not be read ({skip.reason}), so whether it sells the "
                "report is not known; it is not filed (R1 check 4)")
            return None
        if page.withheld or not is_page(page):
            return "gone"             # a file at a page's address: not read, and no page
        at = page.final_url or url
        # the wall first (round 7, Q-O3): a page that sells stands as a wall,
        # whatever else it looks like
        wall = self._page_wall(page, site, at)
        listing = directory_listing(page.text) if wall is None else None
        if listing:
            # a server's directory listing (round 6, P-O1), the search's or
            # a parent page: evidence of nothing, read as a page that is gone
            self.note(f"{at} is a server's directory listing ({listing}), no page of {key}'s; "
                      f"it is no evidence for '{found.title}'")
            return "gone"
        if wall is None:
            # Round 4: a page that sells nothing is looked at FOR the report
            # too. A doubt on it holds the report; clean, and linking its
            # exact address, it is E1 — kept looking past, since a wall or a
            # doubt on any other page still counts. The page may stand on
            # any host of the publisher's domain; the address it links is the
            # downloaded file's own host and path, or the address it answered
            # at (round 6, P-O3). Compared host-collapsed, a public page
            # linking the free summary at "/files/x.pdf" vouched for the
            # members' host's full report at the same path.
            doubt = doubt_on(page.text, at)
            if doubt:
                found.doubts.append(("doubt_on_page", f"{at}: {doubt}"))
            elif found.e1 is None and _strict(addresses) & _strict(_offered(page.text, at)):
                found.e1 = at
            return "clean"
        if self._landing_covers(wall, page, found, addresses, stems):
            self._landing_wall(wall, found, addresses)
            return None
        # F3: read for this report, it sells and prints the title, and is not
        # shown to sell this report: held, never filed past it
        printed = prints_stem(page.text, stems)
        if printed:
            found.doubts.append(("selling_page_names_it",
                                 f"{at} sells ('{wall.quote}') and prints '{printed}'"))
        return "selling"

    def _landing_search(self, query: str):
        """One landing-check search: (results, None), or (None, why) when the
        vendor cannot be asked — refused, unavailable, or already down on this
        lookup, when it is sent nothing more."""
        if self.vendor_down is not None:
            return None, self.vendor_down
        search = self.c.industry_search or default_industry_search(self.s)
        try:
            return search(self.fetcher, query=query, country=""), None
        except E._Halt:
            return None, self.switched_off or "no request may be sent"
        except LookupUnavailable as exc:
            self.vendor_down = exc.reason
        except Barrier as barrier:
            if isinstance(barrier, E._RememberedBarrier):
                self.vendor_down = self._remembered_halt(barrier.record).reason
            else:
                self.vendor_barrier, self.vendor_barrier_at = barrier, E._aware(self.c.now())
                self.vendor_down = f"the search vendor refused the request: {barrier}"
        return None, self.vendor_down

    def _landing_pages(self, results, key: str, stems: set[str]) -> list[Candidate]:
        """The results a landing check reads: pages on the report's own
        registrable domain, never a re-upload host, never a file with a
        report file's extension; ranked by how many of the report's stem
        words their address and title share (L2) — ranked as the search
        listed them, a selling page fourth behind three news pages was never
        read — and the first `_LANDING_PAGES` of them."""
        words = {w for stem in stems for w in stem.split()}
        pages: list[tuple[int, int, Candidate]] = []
        seen: set[str] = set()
        for index, result in enumerate(results):
            host = E._host(result.url)
            if C.not_own_site_host(host) or C.registrable_domain(host) != key or \
                    _is_file(result) or result.url in seen:
                continue
            seen.add(result.url)
            shared = words & set(f"{_url_stem(result.url)} {title_stem(result.title or '')}"
                                 .split())
            pages.append((-len(shared), index, result))
        return [result for _n, _i, result in sorted(pages, key=lambda p: p[:2])][:_LANDING_PAGES]

    def _landing_covers(self, wall: _Wall, page, found: _Confirmed, addresses: set[str],
                        stems: set[str]) -> bool:
        """Does a wall on a page the landing search found for this report's
        title cover it? By the covers rule, or (L1) when the page names no
        DIFFERENT report and links at most one report file: a page that sells
        and names nothing — "Shop", a 402 — found by a search for this
        report's title, is that report's sale until it says otherwise (fails
        closed). A catalogue linking two files or more is not one report's
        sale; it holds the report it links by rule (c) instead (round 4).

        A page names a different report only by a stem of three words or more
        in its own title or heading once the publisher's own words and a
        shop's (`SHOP_WORDS`, F3) are dropped from it, that is not
        `same_report` with any of the report's stems, whole or so reduced.
        "Choose your licence" and "Buy Industry Reports Online" name nothing:
        read as another report, the page that sold this one by name in its
        text covered nothing, and the report was filed."""
        if wall.covers(found.site.key, urls=addresses, stems=stems, years=found.years,
                       sha256=found.sha256):
            return True
        if len(wall.files) > 1:
            return False
        dropped = publisher_words(found.site.key) | found.publisher_vocabulary | SHOP_WORDS
        for stem in page_title_stems(page.text, found.site.key)[0]:
            left = " ".join(w for w in stem.split() if w not in dropped)
            if len(left.split()) < _TITLE_PART_WORDS:
                continue          # a shop's or the publisher's own heading: names nothing
            if not any(same_report(stem, mine) or same_report(left, mine) for mine in stems):
                return False      # names another report
        return True

    def _landing_wall(self, wall: _Wall | None, found: _Confirmed, addresses: set[str]) -> None:
        """A wall the landing check found covering this report: the report's
        own addresses are walled by it from now on — this lookup refuses it in
        `_file_found`, a later lookup sends its address nothing, and a library
        entry at it is withdrawn."""
        if wall is None:
            # a 402 with no wall to show for it: not a sale ruled out
            found.unchecked = ("unchecked_paywall", f"{UNCHECKED}: a page the search found for "
                               f"'{found.title}' asked to be paid; it is not filed (R1 check 4)")
            return
        self._met_wall(found.site, wall.url, wall.quote, urls=wall.urls | addresses,
                       stems=wall.stems, sold=wall.sold, years=wall.years, sha256=wall.sha256,
                       what=wall.what, period=wall.period, files=wall.files)

    def _into_library(self, found: _Confirmed) -> None:
        """A confirmed report: the library's word on it first (R3) — the same
        bytes already held, or a newer edition or a later reissue that
        supersedes it — then the case, then the library entry for what the
        case took."""
        download, site, stem = found.download, found.site, found.stem
        same = self._library_says(found)
        # confirmed as the kind it was fetched as, so the receipt of a filing,
        # or of a filing the document service refused, says what it was
        download.kinds = [INDUSTRY_KIND]
        # Held for another industry ON A DOUBT (round 5, N-M4; round 6,
        # P-O4): this lookup's own evidence does not file the bytes past that
        # review. It holds them for its own industry, for the other entry's
        # reason — a new entry, or its own active one; filed here, the review
        # the other industry is waiting on was bypassed by a lookup next door.
        if same is None:
            elsewhere = self._held_elsewhere(found.sha256)
            if elsewhere is not None:
                entry, industry = elsewhere
                self._hold(found, entry["held_reason"], f"held for {industry} on a doubt",
                           met=False)
                return
        elif same["status"] == "active":
            elsewhere = self._doubted_elsewhere(same)
            if elsewhere is not None:
                entry_id, code, words, held_here = elsewhere
                download.checks = {**download.checks, "free_release": E._check(None, words)}
                receipt = self._receipt_for(download, "held", found.notes, site)
                self._held_row(found.url, entry_id, code, words, receipt, held_here)
                return
        if same is not None and same["status"] == "held":
            # held already, and only a reviewer releases it: the evidence this
            # lookup found does not file it past that review. Held by THIS
            # lookup (a doubt it met, or one another industry holds the bytes
            # on), the row says why, not only that it was held
            code = same["held_reason"] or "no_free_release"
            words = (same["held_detail"] if same["held_lookup_id"] == self.lookup_id
                     and same["held_detail"] else
                     held_words(code, "the library already holds these same bytes for review"))
            download.checks = {**download.checks, "free_release": E._check(None, words)}
            receipt = self._receipt_for(download, "held", found.notes, site)
            self._held_row(found.url, same["id"], code, words, receipt)
            return
        if same is not None:
            # The same report, found again: the library's entry speaks for it,
            # scoped as its bytes read now.
            same = self._scoped_as(same, found.countries)
            existing = self._held_copy(same["sha256"])
            filed_at = None if existing else self._filed_before(same["id"])
            if filed_at is not None:
                why = (f"the library holds this report ('{same['title']}'), filed into this "
                       f"case on {filed_at.date().isoformat()} and removed from it since; a "
                       "library report is filed into a case once")
                receipt = self._unfiled_receipt(download, found.notes, site,
                                                library_open=E._check(False, why))
                raise _Skip("already_in_library", why, receipt)
            document_id = existing or self._file_or_receipt(download, same, found)
            receipt = self._receipt_for(download, "filed", found.notes, site, document_id)
            if existing:
                self.in_case += 1
                self.note(f"'{same['title']}' is already on the case; not filed again")
            else:
                self._link(same, document_id, from_library=False, receipt_id=receipt)
            return
        # New to the library. Its bytes are kept before the filing, so a filing
        # that succeeds always has them to be filed from again. One refused,
        # for the switch the document service reads too (ADR-0042) or not,
        # leaves them named by no entry: kept, since a lookup filing the same
        # bytes beside this one may be about to name them.
        rendering = found.rendering
        self._unstored(found)
        store_report(self.s, found.sha256, rendering.filename, rendering.content)
        scope = found.countries[0] if found.countries else ""
        entry = {"id": new_id(), "title": found.title, "title_stem": stem,
                 "publisher_host": site.host, "source_url": download.url,
                 "final_url": download.final_url or download.url, "sha256": found.sha256,
                 "filename": rendering.filename, "content_type": rendering.content_type,
                 "period": str(found.year), "licence_notes": list(found.notes),
                 "receipt_id": "", "status": "active"}
        existing = self._held_copy(found.sha256)
        document_id = existing or self._file_or_receipt(download, entry, found)
        with self.e.sessions() as db:
            receipt = self._receipt(db, download, document_id, "filed")
            receipt.publisher_host = site.host
            receipt.licence_notes = list(found.notes)
            row = LibraryEntry(
                id=entry["id"], industry_code=self.industry_code, country=scope,
                countries=list(found.countries), title=found.title[:300], title_stem=stem,
                stems=sorted(found.stems | ({stem} - {""})), publisher_host=site.host,
                source_url=download.url,
                final_url=download.final_url or download.url, page_url=download.page_url,
                sha256=found.sha256, size_bytes=len(rendering.content),
                filename=rendering.filename, content_type=rendering.content_type,
                period_year=found.year, published_on=found.published_on,
                pages=rendering.page_count, licence_notes=list(found.notes),
                receipt_id=receipt.id, lookup_id=self.lookup_id, status="active",
                fetched_at=download.fetched_at, updated_at=utcnow())
            db.add(row)
            superseded = []
            if stem:
                for older in db.scalars(select(LibraryEntry).where(
                        LibraryEntry.industry_code == self.industry_code,
                        LibraryEntry.status == "active", LibraryEntry.title_stem == stem,
                        LibraryEntry.id != row.id)).all():
                    # A later edition supersedes the earlier, and so does a
                    # reissue of the same year: kept side by side, a corrected
                    # outlook and the one it corrects were both filed into
                    # every new case.
                    if C.registrable_domain(older.publisher_host) == site.key and \
                            older.sha256 != found.sha256 and \
                            not _newer(older.period_year or 0, older.published_on or "",
                                       found.year, found.published_on):
                        older.status, older.superseded_by = "superseded", row.id
                        same_year = (older.period_year or 0) == found.year
                        older.note = (f"superseded by '{row.title}' "
                                      f"({found.published_on or found.year}"
                                      f"{', a reissue of the same year' if same_year else ''})")
                        older.updated_at = utcnow()
                        superseded.append(older.title)
                        self.library_superseded.append(older.id)
            db.commit()
            entry["receipt_id"] = receipt.id
        for title in superseded:
            self.note(f"'{title}' is superseded by its later edition '{found.title}'")
        if existing:
            self.in_case += 1
            self.note(f"'{found.title}' is already on the case; not filed again")
        else:
            self._link(entry, document_id, from_library=False, receipt_id=entry["receipt_id"])

    def _library_says(self, found: _Confirmed) -> dict | None:
        """The library's word on a decided report (R3): this industry's entry
        of these same bytes when it is "active" or "held", else None; a skip,
        with the receipt its download is owed, when the same bytes are there
        under any other status, or a later edition from the same publisher is
        active.

        A REPORT IS ITS BYTES ACROSS THE LIBRARY (round 5, N-M4): bytes
        withdrawn for ANY industry are walled everywhere, so refused; and with
        no entry of its own, this industry does not file bytes a reviewer
        rejected or retired for another (nor, `_held_elsewhere`, bytes held
        there). Read in one industry only, the report a reviewer rejected was
        filed by the next industry's lookup on its own page's evidence. What
        to FILE is still this industry's: a later edition is its own."""
        download, site, stem = found.download, found.site, found.stem
        with self.e.sessions() as db:
            rows = db.scalars(select(LibraryEntry).where(LibraryEntry.sha256 == found.sha256)
                              .order_by(LibraryEntry.fetched_at.desc())).all()
            entries = [_entry_snapshot(r) for r in rows]
            same = next((e for e in entries if e["industry_code"] == self.industry_code), None)
            walled = next((e for e in entries if e["status"] == "withdrawn"), None)
            if same is None:
                # rejected, then retired, for another industry
                same = next((e for e in sorted(entries, key=lambda e: not e["rejected"])
                             if e["status"] == "retired"), None)
            elif _overruled(same, entries):
                # a reviewer's rejection beats a lookup's evidence
                same = _rejection(same, entries)
            if walled is not None:
                same = walled
            newer = None
            passed_over: list[tuple[str, NotFiled]] = []
            if same is None and stem:
                later = [e for e in db.scalars(select(LibraryEntry).where(
                    LibraryEntry.industry_code == self.industry_code,
                    LibraryEntry.status == "active", LibraryEntry.title_stem == stem)).all()
                    if C.registrable_domain(e.publisher_host) == site.key
                    and _newer(e.period_year or 0, e.published_on or "", found.year,
                               found.published_on)]
                # An active edition the library will not file (`will_not_file`:
                # bytes a stored wall records whatever its time, withdrawn
                # under another entry, or rejected for another industry with
                # no approval of this one) is filed into no case
                # (`_file_plan`): taken as the later edition, it skipped the
                # free older one found here, and the case got neither.
                recorded = walls_recording_bytes(db, now=self.now) if later else {}
                judged = [(e, will_not_file(db, _entry_snapshot(e), recorded=recorded))
                          for e in later]
                passed_over = [(e.title, why) for e, why in judged if why is not None]
                newer = next((e for e, why in judged if why is None), None)
                newer = _entry_snapshot(newer) if newer is not None else None
        if newer is None:
            for title, why in passed_over:
                self._refused_entry_note(title, why)
        if same is not None and same["status"] not in ("active", "held"):
            elsewhere = self._industry_of(same)
            code = _known(same)[0]
            under = f" for the {elsewhere} industry" if elsewhere else ""
            why = (f"the library holds these same bytes as '{same['title']}', which "
                   + ("a reviewer rejected when it was held for review" if same["rejected"]
                      else f"is {same['status']}") + under)
            failed = {_HELD_CHECK[code]: E._check(False, why)}
            if code == "withdrawn":
                # a wall's refusal, as the lattice records one (REFUSED)
                failed["free_release"] = E._check(False, why)
                self.refused_bytes.add(found.sha256)
            receipt = self._unfiled_receipt(download, found.notes, site, **failed)
            raise _Skip(code, why, receipt)
        if newer is not None:
            why = (f"the library holds a later edition from {site.key}: '{newer['title']}' "
                   f"({_edition(newer)})")
            receipt = self._unfiled_receipt(download, found.notes, site,
                                            newest=E._check(False, why))
            raise _Skip("superseded", why, receipt)
        return same

    def _held_elsewhere(self, sha256: str) -> tuple[dict, str] | None:
        """Another industry's entry of these bytes HELD ON A DOUBT, the
        strongest held reason first, and the industry it is held for. Held
        there for want of evidence (`no_free_release`, `unchecked_paywall`),
        the bytes are no answer here (round 6, P-O4): absence of evidence
        elsewhere is not a doubt, and held over this industry's own E1 or E2
        a free report was held for what another industry's lookup did not
        find."""
        with self.e.sessions() as db:
            rows = db.scalars(select(LibraryEntry).where(
                LibraryEntry.sha256 == sha256, LibraryEntry.status == "held",
                LibraryEntry.held_reason.in_(sorted(_DOUBTS)),
                LibraryEntry.industry_code != self.industry_code)).all()
            entries = [_entry_snapshot(r) for r in rows]
        if not entries:
            return None
        entry = min(entries, key=lambda e: HELD_REASONS.index(e["held_reason"])
                    if e["held_reason"] in HELD_REASONS else len(HELD_REASONS))
        return entry, self._industry_of(entry)

    def _doubted_elsewhere(self, entry: dict) -> tuple[str, str, str, bool] | None:
        """This industry's ACTIVE entry whose bytes another industry holds on
        a doubt (round 6, P-O4): (the held entry's id, its reason, the words,
        whether this lookup held it), or None. The entry is moved to held, with the other entry's reason —
        unless a reviewer approved it, since a doubt never moves an approved
        entry back to held (P-O2). Approved or not, it is filed into no case
        from this library while the bytes are held there; the held entry the
        row points at is the one held, and the review it waits on is there."""
        found = self._held_elsewhere(entry["sha256"])
        if found is None:
            return None
        other, industry = found
        code = other["held_reason"]
        if entry["approved_by"]:
            words = held_words(code, (
                f"held for {industry} on a doubt; the approval of this industry's entry "
                f"('{entry['title']}') stands, and it is filed into no case while those bytes "
                "are held there"))
            self.note(f"'{entry['title']}' is filed into no case: {words}")
            return other["id"], code, words, False
        words = held_words(code, f"held for {industry} on a doubt")
        self._hold_entry(entry["id"], code, words, why=" from the library")
        return entry["id"], code, words, True

    def _scoped_as(self, entry: dict, countries: list[str]) -> dict:
        """The library entry with the scope its bytes read now: an entry scoped
        by the earlier reading (the first case's country, or global) is
        brought up to it when the same report is found again."""
        if entry["countries"] == countries and \
                entry["country"] == (countries[0] if countries else ""):
            return entry
        if not self.internet_documents_on():
            # the switch (ADR-0042): the library is not written, and the entry
            # keeps the scope it has; a filing after this is refused for it
            # (`_file_copy`)
            return entry
        with self.e.sessions() as db:
            row = db.get(LibraryEntry, entry["id"])
            row.country, row.countries = (countries[0] if countries else ""), list(countries)
            row.updated_at = utcnow()
            db.commit()
            return _entry_snapshot(row)

    def _file_or_receipt(self, download: E._Download, entry: dict, found: _Confirmed) -> str:
        """File the report into the case; a filing the document service did
        not take still owes its download a receipt, and adds nothing to the
        library (only what a case took is kept for the next case)."""
        try:
            return self._file_copy(entry, found.rendering.content)
        except _Skip as skip:
            outcome = "quarantined" if skip.code == "quarantined" else "refused"
            if skip.code == E.INTERNET_DOCUMENTS_OFF:
                download.checks = {**download.checks, "internet_documents": self._switch_check()}
            receipt = self._receipt_for(download, outcome, found.notes, found.site)
            raise _Skip(skip.code, skip.reason, receipt) from None

    def _unstored(self, found: _Confirmed, *, held: tuple[str, str] | None = None) -> None:
        """The master switch, asked before a report's bytes are kept
        (ADR-0042): off, nothing is written to the library's file store and no
        entry is made, and the caller's row skips the report with the switch's
        reason. The download was a request made, so it still has its receipt,
        "refused", its `internet_documents` check naming the switch.

        `held`: the reason and detail of a report that was to be held. Kept out
        of the library, it is held nowhere, and its free-release check says
        so: it said "Held for an analyst's review" on a receipt whose report
        was neither held nor filed."""
        if self.internet_documents_on():
            return
        download = found.download
        download.checks = {**download.checks, "internet_documents": self._switch_check()}
        if held is not None:
            download.checks["free_release"] = E._check(None, unheld_words(*held))
        receipt = self._receipt_for(download, "refused", found.notes, found.site)
        raise _Skip(E.INTERNET_DOCUMENTS_OFF, self.switched_off, receipt)

    # ---------------------------------------------------------- finish

    def _status(self) -> str:
        if self.stopped_at_gate:
            return "blocked"
        if self.failed:
            return "failed"
        if self.in_case >= self.want:
            return "complete"
        if self.in_case:
            return "partial"
        if self.unsearchable or self.unsent_no_contact or self.switched_off is not None:
            # nothing could be asked: no contact, the vendor refused or is in
            # its cool-down, search is switched off, or the master switch for
            # documents from the internet stopped the lookup (ADR-0042)
            return "blocked"
        return "none_found"

    def _barrier_rows(self) -> list[tuple[dict, str | None]]:
        """Every barrier this lookup met, kept beyond it (§5). A publisher
        opens no review item, so each is kept for its cool-down, as GLEIF's
        and a feed's are; the vendor's too. Paywalls are not among them."""
        rows: list[tuple[dict, str | None]] = []
        met_list = list(self.publisher_barriers)
        if self.vendor_barrier is not None:
            met_list.append((self.vendor_barrier, self.vendor_barrier_at or self.now, ""))
        for barrier, met, site_host in met_list:
            try:
                until, basis = E.cool_down(barrier, met)
                host = E._wire_host(barrier.url) or E._wire_host(site_host or "")
                row = E._fitted(BarrierRecord, dict(
                    host=host, site_host=E._wire_host(site_host or ""), kind=barrier.kind,
                    reason_code=barrier.reason_code, url=barrier.url or "",
                    status=barrier.status, detail=barrier.detail or str(barrier),
                    lookup_id=self.lookup_id, case_id=self.case_id or "",
                    entity_key=f"industry:{self.industry_code}"[:160], review_item_id=None,
                    met_at=met, cool_until=until, cool_basis=basis))
            except Exception:
                log.exception("industry lookup %s: the %s barrier could not be worked out for "
                              "keeping", self.lookup_id, barrier.kind)
                self.note(self._unkept(barrier.kind, E._wire_host(barrier.url)))
                continue
            note = f"{host or 'the host'} is sent nothing until {E._minute(until)} ({basis})"
            self.note(note)
            rows.append((row, note))
        return rows

    def _finish(self) -> None:
        # a library match left undecided by an internal error is no row
        self.skipped = [row for row in self.skipped if not isinstance(row, _Slot)]
        status = self._status()
        barriers = self._barrier_rows()
        if self.held_ids:
            n = len(self.held_ids)
            self.note(f"{n} report(s) were held for an analyst's review: nothing this lookup read "
                      "showed the publisher releasing them free, or something tied them to a "
                      "sale short of a clear wall. They are filed into no case until a reviewer "
                      "approves each in the library; retiring one rejects it")
        with self.e.sessions() as db:
            row = db.get(IndustryLookup, self.lookup_id)
            row.status = status
            row.clearance = self.gate.clearance if self.gate and self.gate.ok else None
            row.from_library, row.fetched = self.from_library, self.fetched
            row.filed, row.skipped = list(self.filed), list(self.skipped)
            row.held = list(self.held_ids)
            row.notes = list(self.notes)
            row.finished_at = utcnow()
            db.commit()
            result = row.to_dict()
        self._keep_barriers(barriers)
        self.c.audit(action="retrieval.industry_lookup", entity_type="retrieval_industry_lookup",
                     entity_id=self.lookup_id, principal=self.principal, case_id=self.case_id,
                     entity_label=f"{self.industry_name} industry reports",
                     detail={"phase": "completed", "status": status,
                             "industry_code": self.industry_code,
                             "country": result["country"], "gate_country": self.iso,
                             "clearance": result["clearance"],
                             "refresh": self.refresh, "from_library": self.from_library,
                             "fetched": self.fetched,
                             "filed": [f["library_entry_id"] for f in self.filed],
                             "documents": [f["document_id"] for f in self.filed],
                             "skipped": len(self.skipped),
                             "held": list(self.held_ids),
                             "withdrawn": list(self.withdrawals),
                             # every entry it moved that no other event names
                             "library_held": list(self.library_held),
                             "library_superseded": list(self.library_superseded),
                             "library_stale": list(self.library_stale),
                             "receipts": sorted({s["receipt_id"] for s in self.skipped
                                                 if s["receipt_id"]}
                                                | {f["receipt_id"] for f in self.filed
                                                   if f["receipt_id"]})})


# ------------------------------------------------------------ records

# The pages of each of a landing check's searches read for a report, at most
# (L2), and the searches it makes for one report, one per distinct title stem
# (K-H4).
_LANDING_PAGES = 5
_LANDING_QUERIES = 3
# The pages one report's landing check reads in all, its parent pages among
# them (round 5, N-H7): no more than its searches could have had read.
_REPORT_PAGES = _LANDING_PAGES * _LANDING_QUERIES
# The parent pages of a report's address read for E1 when no search gave it
# (N-H7): its directory, then the one above, never the host's root — read in
# front of every report linked directly already, and a shop root is K-M1's.
_PARENT_PAGES = 2
# How every receipt of a report whose sale could not be checked begins (S1):
# the words the SPA shows, read from `no_barrier` passing None.
UNCHECKED = "whether the report is sold could not be checked"

# The failed check a receipt carries when the library already holds the same
# bytes under a status that is not "active" (J-N7): withdrawn because it is
# sold, superseded by a newer copy, stale by its period, retired by a reviewer.
_HELD_CHECK = {"withdrawn": "no_barrier", "superseded": "newest", "stale": "year",
               "retired": "library_open", "rejected_by_reviewer": "library_open"}

# The held reasons that are DOUBTS about a sale, as against no evidence found or
# no check made: met for bytes the library holds ACTIVE, they move that entry to
# "held", unless a reviewer approved it; and bytes held for one industry on a
# doubt are held in every industry (round 6, P-O4). The others leave an entry
# on the evidence it was filed on, and held for one industry they override no
# other industry's own E1 or E2.
_DOUBTS = frozenset({"selling_page_links_it", "selling_page_names_it", "doubt_on_page",
                     "licence_conflict", "sample_of_paid"})
# The statuses a doubt met by a lookup holds: an active entry, and a STALE one
# (ADR-0041). Staleness is the calendar's mark alone; left stale, an entry met
# with a doubt was revived over it by a longer validity rule, since a doubt is
# kept on no record but the entry it holds.
_DOUBTED = ("active", "stale")
# Each held reason in plain words (round 4), for the lookup's row, the receipt's
# free_release check and the entry's `held_detail`: never a code on its own.
_HELD_WORDS = {
    "selling_page_links_it": "a page of the publisher's that sells links this file among other "
                             "report files",
    "selling_page_names_it": "a page that sells, read by this lookup, prints this report's "
                             "title",
    "doubt_on_page": "a page in front of the report points to a sale, a request or a restricted "
                     "access without selling it in words",
    "licence_conflict": "the report's own first pages mark it as someone's licensed copy and "
                        "also say it is released free or openly",
    "sample_of_paid": "the file says it is a sample, a preview or an excerpt of a report sold "
                      "in full",
    "unchecked_paywall": UNCHECKED,
    "no_free_release": "no page of the publisher's that links this file and sells nothing was "
                       "found, and the file states no open release of its own",
}
assert set(_HELD_WORDS) == set(HELD_REASONS)


def held_words(code: str, detail: str = "") -> str:
    """A held report's reason as its row, its receipt and its entry say it."""
    return f"Held for an analyst's review: {_held_said(code, detail)}"


def unheld_words(code: str, detail: str = "") -> str:
    """The free-release check of a report that was to be held, when the master
    switch (ADR-0042) kept it out of the library before it was: nothing was
    held, and nothing filed."""
    return ("Not held for an analyst's review, and not filed: the switch for documents from "
            "the internet stopped the lookup before the report was kept. It would have been "
            f"held because {_held_said(code, detail)}")


def _held_said(code: str, detail: str) -> str:
    """A held reason in plain words, with its detail."""
    plain = _HELD_WORDS[code]
    detail = detail.strip()
    if detail.lower().startswith(plain.lower()):
        # an unchecked report's reason opens with these very words: not twice
        detail = detail[len(plain):].lstrip(" :")
    return f"{plain} ({detail[:600]})" if detail else plain


def _stored_walls(db, key: str | None, *, now: datetime, not_lookup: str = "",
                  lapsed: bool = False) -> list[_Wall]:
    """The paywalls lookups met on `key` (every domain's when None) and kept,
    whose time has not run out, newest first; never those of lookup
    `not_lookup`. A wall no lookup met — the startup sweep's for a licensed
    copy (round 6, P-O6), lookup "" — is read by every caller. `lapsed`:
    whatever their time, for the bytes they record alone
    (`walls_recording_bytes`)."""
    q = select(PaywallRecord)
    if not_lookup:
        q = q.where(PaywallRecord.lookup_id != not_lookup)
    if key is not None:
        q = q.where(PaywallRecord.site_key == key)
    rows = db.scalars(q.order_by(PaywallRecord.met_at.desc())).all()
    return [_Wall(key=r.site_key, url=r.url, quote=r.quote, urls=set(r.urls or []),
                  stems=set(r.stems or []), sold=set(r.sold or []),
                  years={int(y) for y in (r.years or [])}, sha256=r.sha256 or "",
                  what="copy" if r.sha256 else "page", lookup_id=r.lookup_id,
                  met_at=E._aware(r.met_at),
                  # a row written before the period column covers every
                  # period, which fails closed until it runs out
                  period=r.period, files=set(r.files or []),
                  # one written before round 5 refused no bytes it kept
                  refused=set(r.refused_sha256 or []), record_id=r.id)
            for r in rows if lapsed or r.until is None or E._aware(r.until) > now]


def walls_recording_bytes(db, *, now: datetime, not_lookup: str = "") -> dict[str, _Wall]:
    """Every sha256 a stored wall records — a copy wall's own bytes, and the
    bytes any wall refused — by the newest wall that records it, WHATEVER
    ITS TIME, as `walled_bytes` reads them (round 10, X1). Bytes refused as
    sold are refused for good: read only while the record's time had not
    run out, the bytes the file route refused as a paid report's were filed
    by the next lookup, and a reviewer approved them straight to active. A
    lapsed record's ADDRESSES, titles and years cover nothing: only its
    bytes are read here."""
    out: dict[str, _Wall] = {}
    for wall in _stored_walls(db, None, now=now, not_lookup=not_lookup, lapsed=True):
        for sha256 in wall.refused | ({wall.sha256} if wall.what == "copy" else set()):
            if sha256:
                out.setdefault(sha256, wall)
    return out


@dataclass(frozen=True)
class NotFiled:
    """Why the library files an ACTIVE entry into no case (`will_not_file`):
    each reason that holds is set. `wall`, the newest stored wall recording
    its bytes; `withdrawn`, another entry of its bytes a wall withdrew;
    `rejected`, another industry's entry of its bytes a reviewer rejected,
    while no reviewer approved this one (`_overruled`)."""
    wall: "_Wall | None" = None
    withdrawn: dict | None = None
    rejected: dict | None = None


def will_not_file(db, entry: dict, *, recorded: dict[str, _Wall]) -> NotFiled | None:
    """The library will not file this ACTIVE entry (a snapshot) into any
    case, or None when nothing stands against it: bytes a stored wall
    records whatever its time (`recorded`, `walls_recording_bytes`, read
    once by the caller), bytes withdrawn under another entry, or bytes a
    reviewer rejected for another industry while no reviewer approved this
    entry. THE one predicate for it (round 12, M1): `_file_plan` refuses by
    it; the plan counts no such entry toward the industry's minimum
    (`_plan_from_library`); and none is the later edition a find
    (`_library_says`), an approval or a revival (`supersede_on_approval`)
    gives way to. Each read a part of it, the plan counted an entry the
    file plan then refused, so the lookup searched for nothing, and a free
    edition was skipped or kept "superseded" for an edition no case is ever
    filed: the industry got neither. Reads only; no status changes here."""
    withdrawn = _withdrawn_twin(db, entry["sha256"], not_id=entry["id"])
    rejected = _rejected_elsewhere(db, entry)
    wall = recorded.get(entry["sha256"])
    if wall is None and withdrawn is None and rejected is None:
        return None
    return NotFiled(wall=wall, withdrawn=withdrawn, rejected=rejected)


def _withdrawn_twin(db, sha256: str, *, not_id: str = "") -> dict | None:
    """The library's entry of these bytes a wall withdrew, in any industry,
    the latest first: a wall met for them takes them out of the library
    everywhere."""
    q = select(LibraryEntry).where(LibraryEntry.sha256 == sha256,
                                   LibraryEntry.status == "withdrawn")
    if not_id:
        q = q.where(LibraryEntry.id != not_id)
    row = db.scalars(q.order_by(LibraryEntry.updated_at.desc())).first()
    return _entry_snapshot(row) if row is not None else None


def _rejected_elsewhere(db, entry: dict) -> dict | None:
    """Another industry's REJECTED entry of a library entry's bytes, when no
    reviewer approved the entry itself (`_overruled`), read as it stands
    now."""
    entries = [_entry_snapshot(r) for r in db.scalars(select(LibraryEntry).where(
        LibraryEntry.sha256 == entry["sha256"])).all()]
    own = next((e for e in entries if e["id"] == entry["id"]), entry)
    return _rejection(own, entries) if _overruled(own, entries) else None


# How a withdrawal begins when the bytes were refused on this lookup under a
# wall ANOTHER lookup met (round 10, X1): that wall sells another title or
# another address, so named alone it reads as a wall over a report it does
# not sell.
_REFUSED_HERE = "its bytes were downloaded on this lookup and refused as sold under "


def _refused_here(wall: _Wall) -> str:
    who = (f"a wall industry lookup {wall.lookup_id} met" if wall.lookup_id
           else "a wall the library recorded itself")
    return f"{_REFUSED_HERE}{who}: "


def _covers_entry(wall: _Wall, row: LibraryEntry) -> bool:
    """Does `wall` cover a library entry? The covers rule a filing is refused
    by, against the entry's stems, addresses and bytes: a licensed copy by
    its bytes alone."""
    addresses = {row.source_url, row.final_url}
    # its cover's printed year, never its publication year (F7); a title the
    # entry took from its file's name is no cover's
    printed = "" if (row.title or "") == (row.filename or "") else row.title
    return wall.covers(C.registrable_domain(row.publisher_host),
                       urls=() if wall.what == "copy" else addresses, stems=_entry_stems(row),
                       years=report_years(printed or ""), sha256=row.sha256)


def paywall_covering(db, entry: LibraryEntry, *, now: datetime) -> _Wall | None:
    """A stored paywall that covers a library entry now, by the covers rule;
    None when none does. What a reviewer's approval of a held report is
    refused by: approved over a wall met since it was held, a sold report
    went into every later case. Read against every domain's walls for the
    entry's bytes (N-M6): a wall that refused these very bytes covers them
    wherever the library holds them, whatever kind of wall it is — and
    whatever its record's time (round 10, X1): read only while it had not
    run out, the held entry of bytes a wall had refused was approved
    straight to active while the file route refused them as a paid
    report's, and revival kept a stale entry of them stale."""
    now = E._aware(now)
    covering = live_wall_covering(db, entry, now=now)
    if covering is not None:
        return covering
    return walls_recording_bytes(db, now=now).get(entry.sha256)


def live_wall_covering(db, entry: LibraryEntry, *, now: datetime) -> _Wall | None:
    """`paywall_covering` among the walls whose record's time has not run
    out alone: the publisher's by the covers rule, and any domain's that
    refused these very bytes or is a licensed copy of them. None where only
    a lapsed record holds the bytes — which approve says as a refusal under
    that wall on the day it was met, not as a paywall that "now" covers a
    report its record no longer covers by address."""
    now = E._aware(now)
    key = C.registrable_domain(entry.publisher_host)
    walls = _stored_walls(db, key, now=now)
    walls += [w for w in _stored_walls(db, None, now=now)
              if w.key != key and (entry.sha256 in w.refused
                                   or (w.what == "copy" and w.sha256 == entry.sha256))]
    return next((wall for wall in walls if _covers_entry(wall, entry)), None)


def refused_as_sold(wall: _Wall) -> str:
    """How approve says bytes a stored wall recorded and no live wall
    covers were refused: under which wall, on which day, on which words."""
    met = wall.met_at.date().isoformat() if wall.met_at is not None else "a day not recorded"
    return (f"these bytes were refused as a paid report under {wall.url} on {met}: "
            f"'{wall.quote}', and bytes refused as sold are refused for good")


def delete_held_report(db, settings, entry: LibraryEntry) -> bool:
    """A rejected HELD report's bytes, deleted from the library: kept only for
    a reviewer to read, and filed into no case. Kept when another entry that
    is active or held rests on the same bytes, which are stored once by
    sha256. Returns whether the bytes are gone."""
    others = db.scalars(select(LibraryEntry.id).where(
        LibraryEntry.sha256 == entry.sha256, LibraryEntry.id != entry.id,
        LibraryEntry.status.in_(("active", "held")))).first()
    if others is not None:
        return False
    try:
        _blob_path(settings, entry.sha256, entry.filename).unlink(missing_ok=True)
    except (OSError, ValueError):
        log.warning("the held report %s could not be deleted from the library", entry.id)
        return False
    return True


def _front_doubt(front: _Front) -> str | None:
    """The doubt a page in front of a report holds it for, as the held
    detail says it; None when it holds it for none. The walk's landing page
    and the host's root in front of a direct link alike (round 5, N-L2): the
    root stood in front of the report and could vouch for it (E1), but its
    doubt was read as nothing, and the report was filed over the root's
    "Request access" on another page's word. The one place every doubt read
    in front of a report is counted, for the report downloaded
    (`_take_front`) and for a library entry at its address (`doubted_at`)."""
    if front.doubt:
        return f"{front.url}: {front.doubt}"
    return None


def parent_pages(*urls: str) -> list[str]:
    """The directory pages a report's address sits under, nearest first, at
    most `_PARENT_PAGES` across `urls` (the address asked for, then the one
    it answered at): ".../reports/2026/gso.pdf" gives ".../reports/2026/" and
    ".../reports/". Never the host's root, a query or a fragment."""
    out: list[str] = []
    for url in urls:
        try:
            parts = urlsplit((url or "").strip())
        except ValueError:
            continue
        if parts.scheme not in ("http", "https") or not parts.netloc:
            continue
        segments = [s for s in parts.path.split("/") if s][:-1]
        while segments and len(out) < _PARENT_PAGES:
            page = f"{parts.scheme}://{parts.netloc}/{'/'.join(segments)}/"
            if page not in out:
                out.append(page)
            segments.pop()
    return out[:_PARENT_PAGES]


def _is_file(candidate: Candidate) -> bool:
    """A search result that links a report file, rather than a page."""
    return bool(candidate.is_pdf or E._has_document_extension(candidate.url))


def _newer(year_a: int, date_a: str, year_b: int, date_b: str) -> bool:
    """Is edition A later than edition B? By year; in one year, by the dates
    both say they were published. When either says only its year, neither is
    later: the one met later is then taken as the reissue."""
    if year_a != year_b:
        return year_a > year_b
    if date_a and date_b:
        return date_a > date_b
    return False


def _edition(entry: dict) -> str:
    return entry.get("published_on") or entry.get("period") or "undated"


def _scope_text(countries: list[str]) -> str:
    return ", ".join(countries) if countries else "global"


def _out_of_scope(title: str, countries: list[str], run: "_IndustryRun") -> str:
    if run.global_only:
        return (f"'{title}' covers {_scope_text(countries)}, not the world, and this lookup "
                "asked for global reports only")
    return (f"'{title}' covers {_scope_text(countries)}, not {run.country_name or run.iso}, "
            "and is not a global report")


def _refused_code(refused: E._HopRefused) -> str:
    """A hop the site screen refused, as the skip it is: the check it failed
    (not_own_site, robots_*), or, for a link that leads back to a page this
    lookup has read, no report at that link."""
    if isinstance(refused, E._NotTheDocument):
        return "no_report_link"
    return refused.code if refused.code in SKIP_CODES else "fetch_failed"


def _overruled(own: dict, entries: list[dict]) -> bool:
    """Is this industry's own ACTIVE entry of some bytes overruled by a
    reviewer's rejection of the same bytes for another industry (round 5,
    N-M4)? Yes unless a reviewer approved the entry itself: a person's
    rejection beats a lookup's evidence, and only a person's approval for
    this industry — approving one industry's entry approves only that one —
    stands against it. Read on this industry's entry alone, the bytes a
    reviewer rejected went on being filed into every new case of the
    industry that had filed them first."""
    return own["status"] == "active" and not own["approved_by"] and \
        _rejection(own, entries) is not None


def _rejection(own: dict, entries: list[dict]) -> dict | None:
    """Another industry's rejected entry among `entries`, the bytes or the
    address `own` shares with it."""
    return next((e for e in entries
                 if e["rejected"] and e["industry_code"] != own["industry_code"]), None)


def _known(entry: dict, *, elsewhere: str = "") -> tuple[str, str]:
    """The skip for a report the library already speaks for; `elsewhere`, the
    other industry its entry was filed under, when it is not this lookup's."""
    under = f" for the {elsewhere} industry" if elsewhere else ""
    if entry["rejected"]:
        return "rejected_by_reviewer", (
            f"a reviewer rejected this report ('{entry['title']}') when it was held for "
            f"review{under}, so it is neither filed nor held again")
    code = "already_in_library" if entry["status"] == "active" else entry["status"]
    return code, (f"the library already holds this report ('{entry['title']}', "
                  f"{entry['status']}{under})")


def _entry_stems(entry: LibraryEntry) -> set[str]:
    """Every title stem a library entry is known by (K-H4); for an entry an
    earlier build wrote, its title stem and the stems its addresses spell."""
    stems = set(entry.stems or []) | {entry.title_stem or title_stem(entry.title or "")}
    if entry.stems is None:
        stems |= {_url_stem(entry.source_url), _url_stem(entry.final_url)}
    return stems - {""}


def _entry_snapshot(entry: LibraryEntry) -> dict:
    """A library row as a plain dict, safe to keep after its session closes."""
    return {"id": entry.id, "industry_code": entry.industry_code, "title": entry.title,
            "title_stem": entry.title_stem or "", "publisher_host": entry.publisher_host,
            "source_url": entry.source_url, "final_url": entry.final_url,
            "page_url": entry.page_url or "", "sha256": entry.sha256, "filename": entry.filename,
            "content_type": entry.content_type, "period": entry.period,
            "published_on": entry.published_on or "",
            "country": entry.country or "", "countries": entry.scope_countries,
            "licence_notes": list(entry.licence_notes or []),
            "receipt_id": entry.receipt_id or "", "status": entry.status,
            "held_reason": entry.held_reason or "", "held_detail": entry.held_detail or "",
            "rejected": entry.rejected,
            "approved_by": entry.approved_by or "",
            "lookup_id": entry.lookup_id or "", "held_lookup_id": entry.held_lookup_id or ""}


def mark_stale(db, *, now: datetime, max_age: int, rule: "V.Rule | None" = None) -> list[str]:
    """R3: an active entry past its validity becomes "stale" and is filed into
    no new case. The published `industry_report` document validity rule
    decides (ADR-0041); `max_age` years from the period is the fallback where
    none is published, with exactly the arithmetic and the note it always
    had. A fact of the calendar, so applied wherever the library is read; the
    cases that already hold the report keep their copies. Returns the ids it
    marked; the caller commits."""
    if rule is not None:
        return _mark_stale_by_rule(db, now=now, rule=rule)
    cutoff = now.year - int(max_age)
    marked = []
    for entry in db.scalars(select(LibraryEntry).where(
            LibraryEntry.status == "active", LibraryEntry.period_year.is_not(None),
            LibraryEntry.period_year < cutoff)).all():
        entry.status = "stale"
        entry.note = expired_by_setting(entry, now=now, max_age=max_age)
        entry.updated_at = utcnow()
        marked.append(entry.id)
    return marked


def expired_by_setting(entry: LibraryEntry, *, now: datetime, max_age: int) -> str | None:
    """The stale note `mark_stale` writes where no rule is published, when
    `max_age` years (`retrieval_industry_max_age_years`) from the period
    have passed; None while they have not, or the entry has no period. What
    an approval is held to with no rule (V2-3): approved straight to active,
    a report the setting had expired was promised to the case, and the next
    list staled it."""
    if entry.period_year is None or entry.period_year >= now.year - int(max_age):
        return None
    return (f"its period ({entry.period_year}) is older than {max_age} years "
            f"(retrieval_industry_max_age_years), as of {now.date().isoformat()}")


class UnreadableRule(Exception):
    """A published `industry_report` validity row the pure module cannot
    parse (`V.Rule.from_payload` answers None for it): read exactly as a
    master that could not be read, never as "no rule" (V2-5)."""


def read_validity_rule(fetch) -> "V.Rule | None":
    """The published `industry_report` rule, read through `fetch` (the
    resolver, or a lookup's collaborator): None when none is published.
    RAISES when the master cannot be read, and when it answers with a row
    that cannot be parsed — an unknown unit or basis, a length out of range
    — which `V.Rule.from_payload` reads as no rule. Read so, the setting
    staled, filed and approved by its own arithmetic over what the bank
    published, which is the guess an outage is kept from acting on. The
    row's code and version are logged once per read."""
    row = fetch(V.INDUSTRY_REPORT)
    rule = V.Rule.from_payload(row)
    if rule is None and row is not None:
        code = row.get("doctype_code") if isinstance(row, dict) else None
        version = row.get("version") if isinstance(row, dict) else None
        log.warning("the published document validity rule %s v%s cannot be parsed, so it is "
                    "read as a master that could not be read", code or V.INDUSTRY_REPORT,
                    version if version is not None else "?")
        raise UnreadableRule(f"the published {V.INDUSTRY_REPORT} rule cannot be parsed")
    return rule


def _mark_stale_by_rule(db, *, now: datetime, rule: "V.Rule") -> list[str]:
    """`mark_stale` under a published rule: an ACTIVE entry whose validity
    (`V.library_valid_until`, from its period year's 31 December, or from
    when the library fetched it where it has no period year or the rule is
    measured from receipt) ended before today. Its note names the rule and
    its version, so the mark can be explained after the rule changes again."""
    marked = []
    for entry in db.scalars(select(LibraryEntry).where(LibraryEntry.status == "active")).all():
        note = expired_by_rule(rule, entry, now=now)
        if note is None:
            continue
        entry.status = "stale"
        entry.note = note
        entry.updated_at = utcnow()
        marked.append(entry.id)
    return marked


def expired_by_rule(rule: "V.Rule", entry: LibraryEntry, *, now: datetime) -> str | None:
    """The stale note when the published rule finds an entry's validity
    ended before today (`V.library_valid_until`); None while it is valid, or
    has no anchor to be dated from. What `mark_stale` marks by, and what a
    reviewer's approval is held to: approved straight to active, a report
    the rule had expired was filed by any lookup whose master read then
    failed."""
    today = E._aware(now).date()
    until = V.library_valid_until(rule, period_year=entry.period_year,
                                  fetched_at=entry.fetched_at)
    if until is None or today <= until:
        return None
    return V.stale_note(rule, until=until, period_year=entry.period_year,
                        fetched_at=entry.fetched_at, today=today)


def validity_changes(db, marked: list[str], changed: list[str],
                     superseded: list[str] = ()) -> dict[str, list[str]]:
    """What the published rule changed in one pass, by where each entry
    ended: marked "stale" (`mark_stale`), and, of what `revive_valid`
    changed, "revived" (active again, or superseded on the way by a newer
    edition), "held" and "withdrawn"; and "superseded", the ACTIVE editions
    a revived entry superseded (`revive_valid`'s `superseded`). Left out, a
    revival that took a report out of every new case was in no event and no
    log line (V2-2). An entry the pass revived and then superseded is said
    once, as revived."""
    out: dict[str, list[str]] = {"stale": list(marked), "revived": [], "held": [],
                                 "withdrawn": [], "superseded": []}
    for entry_id in changed:
        status = db.get(LibraryEntry, entry_id).status
        out[status if status in ("held", "withdrawn") else "revived"].append(entry_id)
    out["superseded"] = [i for i in dict.fromkeys(superseded) if i not in changed]
    return out


def validity_audit_detail(rule: "V.Rule | None", changes: dict[str, list[str]], *, via: str,
                          lookup_id: str = "") -> dict:
    """The detail of `settings.retrieval_library_validity_applied`: the rule,
    and the count and the entry ids of each change. One event per pass,
    however many entries it changed, so a library GET that withdrew a report
    and wrote a wall is on the trail (V-4), as every other withdrawal is.
    `settings.`, not `retrieval.`: the event carries no case, and filed as
    case-family it was on no screen but an auditor's "Everything" (V2-4)."""
    detail = {"via": via, "rule": rule.as_dict() if rule is not None else None,
              "counts": {kind: len(ids) for kind, ids in changes.items()},
              "entry_ids": {kind: list(ids) for kind, ids in changes.items()}}
    if lookup_id:
        detail["lookup_id"] = lookup_id
    return detail


def log_validity_applied(where: str, rule: "V.Rule | None", changes: dict[str, list[str]]) -> None:
    """One log line per pass that changed anything: the startup sweep logs
    its withdrawals, and a library GET's were silent."""
    log.info("%s: the industry library under the document validity master (v%s): %d marked "
             "stale, %d valid again, %d held, %d withdrawn, %d superseded", where,
             rule.version if rule is not None else "?", len(changes.get("stale", [])),
             len(changes.get("revived", [])), len(changes.get("held", [])),
             len(changes.get("withdrawn", [])), len(changes.get("superseded", [])))


def revive_valid(db, *, now: datetime, rule: "V.Rule", settings,
                 superseded: list[str] | None = None) -> list[str]:
    """A "stale" entry the published rule finds valid today is no longer
    stale (ADR-0041, amending ADR-0040's "it does not revive a stale
    entry"): the bank lengthened the rule, or replaced a shipped default, and
    staleness follows the rule both ways, as a case document's validity does.
    Only on the rule path: with no rule published nothing is revived, as
    before. Only a STALE entry: a withdrawal, a retirement or rejection, a
    hold and a newer edition are not about age.

    Revival is no way round anything else the library holds against a
    report, and leaves nothing the startup sweep (`hold_unevidenced`) would
    change. The sweep reads a stale entry for a licensed copy alone, so
    revived on the rule's word, a report filed before free-release evidence
    was required went back into every new case past the sweep's hold. So,
    for each, as the sweep and the approve route read it:

    - its own bytes read today as a LICENSED COPY: withdrawn, and its bytes
      walled, as the sweep withdraws a stale one;
    - bytes a wall records (`walled_bytes`) or withdrawn for any industry, or
      a stored paywall covering it (`paywall_covering`): left stale, a paid
      report's, as approval is refused for it;
    - bytes a reviewer REJECTED for any industry (round 5,
      `rejected_by_reviewer`): left stale, whatever approval the entry
      itself has, since no lookup files them either;
    - bytes another industry holds ON A DOUBT (round 6, P-O4), or its own
      first pages' licence conflict: HELD for the strongest of those reasons
      — unless a reviewer approved it, when it is left stale, since a doubt
      never moves an approved entry to held (P-O2) and an entry held
      elsewhere is filed into no case anyway;
    - otherwise ACTIVE only on evidence of a free release: a reviewer's
      approval, or a receipt whose `free_release` passed — on E2 alone, only
      while its bytes still state a named open licence (N-M2). With none it
      is HELD for a reviewer (`no_free_release`, `REVIVAL_UNEVIDENCED`).

    One pass sees its own changes: each is flushed as it is made, the
    entries no reviewer approved are read before the approved ones, so an
    approved entry sees every doubt this pass holds beside it, and one copy
    wall is written per licensed copy's bytes, as the sweep writes one.

    Revived active, the lookup's supersession rule decides between it and any
    other edition (`supersede_on_approval`), so a revived entry with a newer
    active edition the library files ends "superseded" — never by one the
    library will not file (`will_not_file`) — and an older active edition is
    superseded by it: those older editions' ids are appended to `superseded`,
    for the pass's audit (V2-2). Returns the ids it changed; the caller
    commits."""
    now = E._aware(now)
    today = now.date()
    stale = db.scalars(select(LibraryEntry).where(LibraryEntry.status == "stale")
                       .order_by(LibraryEntry.period_year.asc(),
                                 LibraryEntry.fetched_at.asc())).all()
    candidates = []
    for entry in stale:
        until = V.library_valid_until(rule, period_year=entry.period_year,
                                      fetched_at=entry.fetched_at)
        if until is not None and today <= until:
            candidates.append((entry, until))
    if not candidates:
        return []
    # Approved entries last (V-5): read first, an approved entry was revived
    # before this pass held its bytes elsewhere on a doubt, which D2 says
    # leaves it stale. Stable, so each group keeps its period order.
    candidates.sort(key=lambda pair: bool(pair[0].approved_by))
    refused = walled_bytes(db) | {
        row.sha256 for row in db.scalars(select(LibraryEntry).where(
            LibraryEntry.status.in_(("withdrawn", "retired")))).all() if withdrawn_copy(row)}
    # Bytes a reviewer rejected, in ANY industry (`rejected_by_reviewer`):
    # no lookup files them, and revived they were listed active beside the
    # rejection.
    rejected = {row.sha256 for row in db.scalars(select(LibraryEntry).where(
        LibraryEntry.status == "retired")).all() if row.rejected}
    ids = [entry.receipt_id for entry, _ in candidates if entry.receipt_id]
    receipts = ({r.id: r for r in db.scalars(select(Receipt).where(Receipt.id.in_(ids))).all()}
                if ids else {})
    walled: set[str] = set()
    changed = []
    moved: list[str] = []
    for entry, until in candidates:
        revived = V.revived_note(rule, until=until, today=today)
        kind, said = _read_licence(settings, entry) or (None, "")
        if kind == "copy":
            # a paid report's bytes: withdrawn and walled, as the sweep would
            # — one wall for the bytes, however many industries hold them
            # (V-6): the existence check cannot see this pass's own record
            if entry.sha256 not in walled:
                _wall_licensed_copy(db, entry, said, now=now, settings=settings)
                walled.add(entry.sha256)
            refused.add(entry.sha256)
            told = (f"withdrawn on {today.isoformat()} as the document validity master made it "
                    f"valid again: its own first pages say it is a licensed copy ('{said}'), so "
                    "it is a paid report and not a free release (R1 check 4); the cases that "
                    "already hold a copy keep it")
            _revival_note(entry, told)
            entry.status = "withdrawn"
            db.flush()
            changed.append(entry.id)
            continue
        if entry.sha256 in refused or entry.sha256 in rejected or \
                paywall_covering(db, entry, now=now) is not None:
            continue
        doubts = []
        elsewhere = _held_on_a_doubt_elsewhere(db, entry)
        if elsewhere is not None:
            code, industry = elsewhere
            doubts.append((code, f"held for {industry} on a doubt"))
        if entry.approved_by:
            if doubts:
                continue
            moved += _revive_active(db, entry, revived)
            changed.append(entry.id)
            continue
        if kind == "conflict":
            doubts.append(("licence_conflict", f"its first pages say '{said}'"))
        if doubts:
            code, why = min(doubts, key=lambda d: HELD_REASONS.index(d[0]))
            _revival_hold(db, entry, code, why, revived=revived)
            changed.append(entry.id)
            continue
        receipt = receipts.get(entry.receipt_id or "")
        check = (receipt.checks or {}).get("free_release") if receipt is not None else None
        if isinstance(check, dict) and check.get("pass") is True:
            if not _on_e2_alone(check) or kind == "open":
                moved += _revive_active(db, entry, revived)
                changed.append(entry.id)
                continue
            _revival_hold(db, entry, "no_free_release", NO_LONGER_E2, revived=revived)
        else:
            _revival_hold(db, entry, "no_free_release", UNEVIDENCED, revived=revived)
        changed.append(entry.id)
    if superseded is not None:
        superseded += moved
    return changed


def _revival_note(entry: LibraryEntry, said: str) -> None:
    # kept, as the sweep and a retirement keep it: why it went stale is the
    # record this answers
    entry.note = f"{entry.note} | then {said}" if entry.note else said
    entry.updated_at = utcnow()


def _revive_active(db, entry: LibraryEntry, revived: str) -> list[str]:
    """Revived active, then put through supersession; the ids of the older
    active editions it superseded."""
    entry.status = "active"
    _revival_note(entry, revived)
    db.flush()
    _newer, older = supersede_on_approval(db, entry)
    db.flush()
    return list(older)


# A revival hold for want of evidence, in its own words (V-7): with the
# sweep's, the library tab told the reviewer the service had held the report
# when it started and searched for nothing then, where a library list or a
# lookup under the validity master had held it. Why it has no evidence stays
# in its note.
REVIVAL_UNEVIDENCED = ("Held when a longer document validity rule made it valid again: it has "
                       "no approval and no evidence of a free release.")


def _revival_hold(db, entry: LibraryEntry, code: str, why: str, *, revived: str) -> None:
    """A stale entry the rule finds valid, held for a reviewer instead of put
    back: held by no lookup and for no case, as the sweep holds one. Flushed,
    so the rest of the pass sees it (V-5)."""
    entry.status = "held"
    _revival_note(entry, f"{revived}; then held: {why}")
    entry.held_reason = code
    entry.held_detail = (REVIVAL_UNEVIDENCED if code == "no_free_release"
                         else held_words(code, why))
    entry.held_case_id = entry.held_lookup_id = None
    db.flush()


def _held_on_a_doubt_elsewhere(db, entry: LibraryEntry) -> tuple[str, str] | None:
    """Another industry's entry of these bytes HELD ON A DOUBT, its reason,
    the strongest first, and the industry it is held for — as a lookup reads
    it (`_IndustryRun._held_elsewhere`, round 6, P-O4); None when there is
    none."""
    rows = db.scalars(select(LibraryEntry).where(
        LibraryEntry.sha256 == entry.sha256, LibraryEntry.status == "held",
        LibraryEntry.held_reason.in_(sorted(_DOUBTS)),
        LibraryEntry.industry_code != entry.industry_code)).all()
    if not rows:
        return None
    other = min(rows, key=lambda r: HELD_REASONS.index(r.held_reason))
    lookup_id = other.held_lookup_id or other.lookup_id
    lookup_row = db.get(IndustryLookup, lookup_id) if lookup_id else None
    name = lookup_row.industry_name if lookup_row is not None else ""
    return other.held_reason, name or other.industry_code


def cases_filed(db, entry_ids: list[str]) -> dict[str, int]:
    """How many distinct cases hold a copy of each entry, WHATEVER its status
    (round 5, N-L3): an entry moved to held, or withdrawn, after it was filed
    still has copies on those cases. Read as 0 for a held entry, the reviewer
    deciding it was not told that cases already hold it. A held entry is
    still filed into no NEW case (`_plan_from_library` reads active only)."""
    if not entry_ids:
        return {}
    rows = db.execute(select(LibraryLink.entry_id, func.count(func.distinct(LibraryLink.case_id)))
                      .where(LibraryLink.entry_id.in_(entry_ids))
                      .group_by(LibraryLink.entry_id)).all()
    return {entry_id: int(count) for entry_id, count in rows}


# The types the library files (R2: a full report, a PDF or a Word file), and
# so the only ones its file route serves as themselves (N-L3). Bytes a
# publisher answered with under a page's type, served as that type from the
# platform's own origin, would be rendered as a page there.
DOCX_TYPE = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
LIBRARY_CONTENT_TYPES = frozenset({"application/pdf", DOCX_TYPE})


def served_type(content_type: str) -> str:
    """The type the library's file route serves an entry's bytes as: its own
    when the library files that type, else `application/octet-stream`."""
    bare = (content_type or "").split(";")[0].strip().lower()
    return bare if bare in LIBRARY_CONTENT_TYPES else "application/octet-stream"


# A withdrawal's own words at the head of the note it leaves (`_withdraw_walled`,
# the sweep): what an entry retired before `retired_from` was kept says of it.
_WITHDRAWN_NOTE = re.compile(r"\bwithdrawn on \d{4}-\d{2}-\d{2}\b")


def withdrawn_copy(entry: LibraryEntry) -> bool:
    """Is an entry's copy one a wall took out of the library — withdrawn, or
    retired since it was withdrawn? A paid report's bytes, kept for the cases
    that already hold a copy and served to no one (round 6, P-O7). Retired
    before `retired_from` was kept (the column is added empty), its note says
    it was withdrawn (round 7, Q-O6): read by the column alone, the legacy
    entry's paid copy was served."""
    if entry.status == "withdrawn":
        return True
    if entry.status != "retired":
        return False
    if entry.retired_from is not None:
        return entry.retired_from == "withdrawn"
    return bool(_WITHDRAWN_NOTE.search(entry.note or ""))


def walled_bytes(db) -> set[str]:
    """Every sha256 a paywall records — a copy wall's own bytes, and the
    bytes any wall refused (`refused_sha256`) — whatever its time (round 7,
    Q-O6): bytes a wall refused are a paid report's, and the library serves
    them under no entry, retired, stale or superseded."""
    walled: set[str] = set()
    for sha256, refused in db.execute(select(PaywallRecord.sha256,
                                             PaywallRecord.refused_sha256)).all():
        if sha256:
            walled.add(sha256)
        walled.update(refused or [])
    return walled


def served_to_no_one(entry: LibraryEntry, walled: set[str]) -> bool:
    """Bytes the library never serves: a withdrawn copy's (`withdrawn_copy`),
    or bytes a wall records (`walled_bytes`), whatever the entry's status."""
    return withdrawn_copy(entry) or entry.sha256 in walled


def has_file(settings, entry: LibraryEntry, walled: set[str]) -> bool:
    """Whether the library keeps an entry's bytes to serve: a rejected held
    entry's are deleted, unless another entry rests on the same bytes, and a
    paid report's — a withdrawn entry's, or bytes a wall records — the
    library never serves (`served_to_no_one`)."""
    if served_to_no_one(entry, walled):
        return False
    try:
        return _blob_path(settings, entry.sha256, entry.filename).is_file()
    except (OSError, ValueError):
        return False


# Why the startup sweep held an entry (N-L3), as its held detail says it.
UNEVIDENCED = "filed before free-release evidence was required; held for a reviewer"
# ... and an entry filed on its own line that is no E2 any more (round 5).
NO_LONGER_E2 = ("filed on a line of its own first pages that is no longer evidence of a "
                "free release (E2 is now a named open licence); held for a reviewer")


def hold_unevidenced(db, *, now: datetime, settings=None) -> list[str]:
    """The startup sweep (round 5, N-L3; round 6, P-O6): every ACTIVE and
    every HELD entry, read again by today's rules — and every STALE and
    SUPERSEDED one for a licensed copy alone (round 7, Q-O6): read only
    while active or held, a purchaser's copy since superseded was neither
    withdrawn nor walled, and the file route served it.

    With `settings`, the library's own bytes of each are read by today's
    licence reading (`licence_reading`): a LICENSED COPY is WITHDRAWN, as a
    wall withdraws one, its approval or not, and its bytes are recorded on a
    copy wall (`PaywallRecord`, `refused_sha256`), so every lookup and every
    approval refuses them; a LICENCE CONFLICT is held as one, unless a
    reviewer approved the entry (a doubt never undoes that judgment). Held
    for want of E2, a purchaser's copy filed in round 4 on "Licensed to:
    You" stored no wall, and a reviewer's approval filed it into every later
    case.

    Then every ACTIVE entry with no evidence of a free release — no
    reviewer's approval, and no `free_release` check passing on the receipt
    it rests on — is held for a reviewer (`no_free_release`), as the lattice
    holds any report with no E1 or E2; and with `settings`, one whose receipt
    passed on E2 alone is held unless its first pages still state a named
    open licence (N-M2), its copy unreadable included. An E1 cannot be read
    again without asking the publisher, and stands.

    Idempotent: what it withdraws or holds is not read the same way again.
    Returns the ids it withdrew or held; the caller commits."""
    rows = db.scalars(select(LibraryEntry).where(
        LibraryEntry.status.in_(("active", "held", "stale", "superseded")))).all()
    ids = [e.receipt_id for e in rows if e.receipt_id]
    receipts = ({r.id: r for r in db.scalars(select(Receipt).where(Receipt.id.in_(ids))).all()}
                if ids else {})
    readings: dict[str, tuple[str | None, str] | None] = {}
    walled: set[str] = set()
    today = now.date().isoformat()
    changed = []
    for entry in rows:
        reading = None
        if settings is not None:
            if entry.sha256 not in readings:
                readings[entry.sha256] = _read_licence(settings, entry)
            reading = readings[entry.sha256]
        kind, said = reading or (None, "")
        if kind == "copy":
            if entry.sha256 not in walled:
                _wall_licensed_copy(db, entry, said, now=now, settings=settings)
                walled.add(entry.sha256)
            told = (f"withdrawn on {today} at service startup: its own first pages say it is a "
                    f"licensed copy ('{said}'), so it is a paid report and not a free release "
                    "(R1 check 4); the cases that already hold a copy keep it")
            entry.status = "withdrawn"
            entry.note = f"{entry.note} | then {told}" if entry.note else told
            entry.updated_at = utcnow()
            changed.append(entry.id)
            continue
        # a stale or superseded entry files into no case: read for a
        # licensed copy alone
        if entry.status not in ("active", "held") or entry.approved_by:
            continue
        if kind == "conflict" and _stronger("licence_conflict", entry):
            _sweep_hold(entry, "licence_conflict", f"read again at service startup, its first "
                                                   f"pages say '{said}'", now=now)
            changed.append(entry.id)
            continue
        if entry.status != "active":
            continue
        receipt = receipts.get(entry.receipt_id or "")
        check = (receipt.checks or {}).get("free_release") if receipt is not None else None
        why = UNEVIDENCED
        if isinstance(check, dict) and check.get("pass") is True:
            if settings is None or not _on_e2_alone(check) or kind == "open":
                continue
            why = NO_LONGER_E2
        _sweep_hold(entry, "no_free_release", why, now=now)
        changed.append(entry.id)
    return changed


def _stronger(code: str, entry: LibraryEntry) -> bool:
    """Is `code` a stronger held reason than the one `entry` is held for —
    or is the entry active, and held for nothing yet?"""
    if entry.status == "active":
        return True
    have = entry.held_reason if entry.held_reason in HELD_REASONS else HELD_REASONS[-1]
    return HELD_REASONS.index(code) < HELD_REASONS.index(have)


def _sweep_hold(entry: LibraryEntry, code: str, why: str, *, now: datetime) -> None:
    words = held_words(code, why)
    said = f"held on {now.date().isoformat()} at service startup: {why}"
    entry.status = "held"
    entry.note = f"{entry.note} | then {said}" if entry.note else said
    entry.held_reason, entry.held_detail = code, words
    # held by no lookup and for no case: no case's lookup met it
    entry.held_case_id = entry.held_lookup_id = None
    entry.updated_at = utcnow()


def _wall_licensed_copy(db, entry: LibraryEntry, said: str, *, now: datetime, settings) -> None:
    """The copy wall the sweep keeps for a licensed copy's bytes (P-O6), as a
    lookup keeps the one its download met: its own bytes, at any address and
    on any domain, for one terms re-read window."""
    if db.scalars(select(PaywallRecord).where(PaywallRecord.sha256 == entry.sha256)).first():
        return
    url = (entry.final_url or entry.source_url or "")[:2048]
    days = int(getattr(settings, "retrieval_terms_reread_days", 0) or 365)
    db.add(PaywallRecord(site_key=C.registrable_domain(entry.publisher_host) or
                         entry.publisher_host, url=url, quote=said[:200],
                         urls=sorted({u for u in (entry.source_url, entry.final_url) if u}),
                         stems=[], sold=[], files=[], sha256=entry.sha256,
                         refused_sha256=[entry.sha256], lookup_id="", met_at=utcnow(),
                         until=E._aware(now) + timedelta(days=days)))


def _read_licence(settings, entry: LibraryEntry) -> tuple[str | None, str] | None:
    """Today's licence reading of the library's own bytes of an entry
    (`licence_reading`); None when they cannot be read."""
    content = read_report(settings, entry.sha256, entry.filename)
    if content is None:
        return None
    try:
        text = E.render(content, entry.content_type, entry.filename).text
    except Exception:  # an unreadable copy says nothing of its licence
        return None
    return licence_reading(text)


def licensed_copy_now(settings, entry: LibraryEntry) -> str | None:
    """The marker that makes the library's own bytes of an entry a licensed
    copy by today's reading, quoted; None when they are none, or cannot be
    read. What the approve route refuses by (round 6, P-O6): approved on the
    rule its lookup read it under, a purchaser's copy held for want of E2
    went into every later case."""
    kind, said = _read_licence(settings, entry) or (None, "")
    return said if kind == "copy" else None


def _on_e2_alone(check: dict) -> bool:
    """Did a filing's `free_release` pass on the file's own line (E2), and on
    no page (E1)? As `_IndustryRun._evidence` writes the detail."""
    detail = str(check.get("detail") or "")
    return detail.rstrip().endswith("(E2)") and "(E1)" not in detail


def supersede_on_approval(db, entry: LibraryEntry) -> tuple[LibraryEntry | None, list[str]]:
    """Supersession re-run for an entry a reviewer approves (round 5, N-L3),
    by the lookup's own rule: the same industry, the same publisher's
    registrable domain, the same title stem, other bytes. A held entry
    supersedes nothing and is superseded by nothing, so approved as plain
    "active" beside the newer edition already in the library, the older one
    was filed into every new case next to it. Returns the active entry that
    supersedes the approved one — a later edition, or the later printing of
    its year, the one met later taken as the reissue when their dates say no
    more, as a lookup takes it — or (None, the ids of the older active
    entries the approved one now supersedes). Changes the rows; the caller
    commits.

    An edition the library will not file (`will_not_file`) is never the
    later one, as a lookup's find never gives way to it (`_library_says`):
    taken as the later edition, a free report approved or revived beside it
    ended "superseded" by an edition no case is ever filed, and the industry
    got neither. It is left as it is, superseding nothing and superseded by
    nothing here; an older edition of refused bytes is superseded as
    before."""
    if not entry.title_stem:
        return None, []
    key = C.registrable_domain(entry.publisher_host)
    others = [o for o in db.scalars(select(LibraryEntry).where(
        LibraryEntry.industry_code == entry.industry_code, LibraryEntry.status == "active",
        LibraryEntry.title_stem == entry.title_stem, LibraryEntry.id != entry.id)).all()
        if C.registrable_domain(o.publisher_host) == key and o.sha256 != entry.sha256]

    def edition(row: LibraryEntry) -> tuple[int, str]:
        return row.period_year or 0, row.published_on or ""

    def later(a: LibraryEntry, b: LibraryEntry) -> bool:
        if _newer(*edition(a), *edition(b)):
            return True
        if _newer(*edition(b), *edition(a)):
            return False
        return E._aware(a.fetched_at) > E._aware(b.fetched_at)

    def said(by: LibraryEntry, older: LibraryEntry) -> str:
        same_year = (older.period_year or 0) == (by.period_year or 0)
        return (f"superseded by '{by.title}' ({by.published_on or by.period_year}"
                f"{', a reissue of the same year' if same_year else ''})")

    later_ones = [o for o in others if later(o, entry)]
    recorded = walls_recording_bytes(db, now=utcnow()) if later_ones else {}
    newer = [o for o in later_ones
             if will_not_file(db, _entry_snapshot(o), recorded=recorded) is None]
    now = utcnow()
    if newer:
        by = max(newer, key=lambda o: (*edition(o), E._aware(o.fetched_at)))
        entry.status, entry.superseded_by = "superseded", by.id
        entry.note = f"{entry.note} | {said(by, entry)}, already in the library"
        entry.updated_at = now
        return by, []
    older_ones = [o for o in others if o not in later_ones]
    for older in older_ones:
        older.status, older.superseded_by = "superseded", entry.id
        older.note = (f"{older.note} | then {said(entry, older)}" if older.note
                      else said(entry, older))
        older.updated_at = now
    return None, [o.id for o in older_ones]
