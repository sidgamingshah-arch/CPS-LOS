"""The screen (spec §4): names, identifiers and amounts out of model-written
text, before any of it is stored. Pure: no database, no network.

D-13 says the knowledge base never holds a borrower's name. The notes prompt
tells the model so; this is what holds when the model writes one anyway. Each
match becomes a placeholder, and the placeholders match no pattern, so
screening screened text finds nothing.

Precision matters as much as recall: the guides go into every memo call, so a
removed ordinary phrase degrades every memo. So the name rules work in two
tiers (ADR-0048 §3):

- a legal suffix that is an unambiguous legal form ("Ltd", "PJSC", "HUF",
  "A/S", "Sdn. Bhd.", "S.A. de C.V.") makes any capitalised words before it a
  name, unless they name a kind of company: only articles, role or opening
  words, or only places (one word or several, "Jebel Ali"), institutions and
  free zones ("ADGM"), legal-structure descriptors ("Mainland", "Free Zone",
  "Single-Owner"), "<X>-listed" and the words of a legal form ("a UAE LLC",
  "a Mainland LLC", "an Indian Pvt Ltd company"). A suffix that is also an
  everyday word ("Group", "Company", "Trust", "Est.", and the firm endings
  "Exports", "Steels", "Logistics", "Associates") does so only when a word
  before it is distinctive: no everyday, business, sector or place word
  (`common_words.py`). "Housing Finance Company" stays, "National Fabrikam
  Company" goes; a place and words of the vocabulary are no name either
  ("the Mumbai Port Trust", "Sohar Example Steel Company"), while "Sohar
  Fabrikam Company" is one. "&" or "and" before an everyday suffix and then
  a capitalised word make a heading ("Borrower Profile & Group Structure",
  "## Telcos & Partners Towers"), so "Northwind & Co. Chartered
  Accountants" stays too.
  "and" joins two distinctive words into one name ("Contoso and Northwind
  Pvt Ltd"), unless the first is a name the screen already knows. A name
  may wrap onto the next line of a paragraph, but it never runs on out of a
  heading ("## Pharma & Healthcare" then "UK plc borrowers ..."), and the
  end of a sentence ends it: a full stop after an acronym or a place before
  a capitalised word, the suffix's own included ("European OEMs. Technical
  Textiles need ...", "in India. Tertiary Healthcare ...", "the KHDA. Trust
  deeds ..."), and at the end of a line one after any word but a legal
  form, an honorific, an initial or an abbreviation that names carry
  ("Engg.", "St.");
- an unambiguous honorific ("Mr", "Smt", "Sheikh", "Dato'", "S/o", "Bapak",
  "Ir.") takes the capitalised words after it; an ambiguous one ("Capt",
  "Prof", "CA", "Lord", "Major", "MR" or "S/O" in capitals) only two or more
  of them that are no business word, and where the evidence is weak (a
  capitals line, an honorific that is itself an everyday word such as
  "General" or "Late") two that are no word of the vocabulary at all, so "##
  MR FIELD FORCE" and "General Body Meeting" stay (FIX3 principle 4).

A name the screen finds in a field teaches it that name for the rest of the
text, and `screen_content` for every field of a guide: "Northwind Logistics
LLC" goes, and so does a later "Northwind Logistics" or "Northwind"; "Mr Test
Fabrikam" goes, and so does a later "Fabrikam"; "Contoso Steels Limited (CSL)"
and "Contoso Steels Limited, CSL for short" go, and so does every later "CSL".
A name led by a place teaches its first distinctive word ("Sohar Fabrikam
LLC" teaches "Fabrikam"), and nothing when it has none ("Gulf Example Steel
LLC" goes where it stands), never the place. It learns only from what it
removed; a surname that is a word of the vocabulary ("Mr Test Person",
"Ms Example Price") goes where it stands but is not learnt, and a short name
that is a period such as "FY25", a finance acronym or an everyday word is
learnt in its own field only.

What it cannot recognise (spec §4.7) is left to the admin's review, which D-13
requires anyway: a name with no legal suffix and no honorific that is on no
list and was not learnt, a date, and a figure with no currency.
"""
from __future__ import annotations

import bisect
import functools
import re
from collections.abc import Iterable

from cam.common.logredact import REDACTION_PATTERNS
from cam.services.document.knowledge.common_words import (ACRONYMS, BUSINESS, DESCRIPTORS,
                                                          GENERAL, INSTITUTIONS,
                                                          NAME_ABBREVIATIONS, PLACE_PHRASES,
                                                          PLACES)

PLACEHOLDERS = {"name": "[name removed]", "identifier": "[identifier removed]",
                "figure": "[figure removed]"}
KINDS = ("name", "identifier", "figure")
OVERVIEW = "_overview"

_PLACEHOLDER = re.compile(r"\[(name|identifier|figure) removed\]")

# Legal forms. Those in _WEAK_SUFFIXES are also everyday words, or short
# abbreviations with an everyday meaning ("SE" for south-east, "KG" for a
# kilogram): they make a name only after a distinctive word.
LEGAL_SUFFIXES = (
    "LLC", "L.L.C.", "L.L.C", "Ltd", "Ltd.", "Limited", "PLC", "PJSC", "P.J.S.C.", "PSC",
    "P.S.C.", "Inc", "Inc.", "Corp", "Corp.", "Corporation", "Co.", "Co", "Company", "GmbH",
    "AG", "SA", "S.A.", "SpA", "S.p.A.", "SRL", "S.r.l.", "SARL", "S.A.R.L.", "SAL", "S.A.L.",
    "BV", "B.V.", "NV", "N.V.", "FZE", "FZCO", "FZC", "FZ-LLC", "FZ LLC", "LLC-FZ", "DMCC",
    "WLL", "W.L.L.", "W.L.L", "SPC", "SAOG", "S.A.O.G.", "SAOC", "S.A.O.C.", "KSC", "K.S.C.",
    "KSCC", "K.S.C.C.", "KSCP", "K.S.C.P.", "KPSC", "K.P.S.C.", "BSC", "B.S.C.", "B.S.C. (c)",
    "B.S.C.(c)", "BSC (c)", "QSC", "Q.S.C.", "QPSC", "Q.P.S.C.", "LLP", "LP", "OPC", "Pte",
    "Pte.", "Pty", "Pty.", "Pvt", "Pvt.", "Pvt Ltd", "Pvt. Ltd.", "Private Limited",
    "(Pvt) Ltd", "(Pvt.) Ltd.", "(P) Ltd", "(P) Ltd.", "(Private) Limited", "Sdn Bhd",
    "Sdn. Bhd.", "Bhd", "Bhd.", "Est.", "Establishment", "Group", "Holding", "Holdings",
    "Sons", "Bros", "Bros.", "Brothers",
    # the second verification's forms (VS-5)
    "HUF", "(HUF)", "(L.L.C.)", "(L.L.C)", "(LLC)", "S.A.E.", "JSC", "OJSC", "CJSC", "A.Ş.",
    "A.S.", "Ltd. Şti.", "Ltd. Sti.", "Şti.", "Berhad", "Sendirian Berhad", "Tbk", "Tbk.",
    "K.K.", "Kabushiki Kaisha", "G.K.", "SAS", "S.A.S.", "S.L.", "S.L.U.", "A/S", "ApS",
    "Oy", "Oyj", "ASA", "KGaA", "Sp. z o.o.", "sp. z o.o.", "s.r.o.", "Kft.", "S.à r.l.",
    "S.à.r.l.", "Sàrl", "Ltda", "Ltda.", "PLLC", "AB", "KG", "SE", "CIC", "Companies",
    "Industries", "Enterprises", "Trust", "Society", "Foundation", "Partners", "Associates",
    "REIT", "InvIT", "Traders", "Mills",
    # the third verification's spellings (V3-6), and the legal forms of the bank's
    # markets: South and South-East Asia, the Gulf and the Levant, Africa, Europe,
    # the Americas, China, Japan and Korea
    "Incorporated", "L.L.P.", "P.L.C.", "Sdn.Bhd.", "Sdn.Bhd", "Pvt.Ltd.", "Pvt.Ltd",
    "Pvt.Limited", "Pte.Ltd.", "Limited Liability Partnership", "Limited Liability Company",
    "(Pty) Ltd", "(Pty.) Ltd.", "(Proprietary) Limited", "Public Company Limited",
    "(SMC-Pvt) Ltd", "(SMC-Pvt.) Ltd.", "(SMC-Private) Limited", "K.S.C. (Closed)",
    "K.S.C.(Closed)", "K.S.C. (Public)", "B.S.C. (Closed)", "B.S.C.(Closed)", "Q.S.C.C.", "S.P.C.",
    "SJSC", "S.A.E", "(Persero)", "(Persero) Tbk", "S.A. de C.V.",
    "SA de CV", "S. de R.L.", "OOO", "ZAO", "OAO", "Zrt.", "Nyrt.", "d.o.o.", "S.A.U.", "SARLU",
    "SUARL", "SASU", "Godo Kaisha", "Yugen Kaisha", "Y.K.", "Anonim Şirketi", "Limited Şirketi",
    "Ltd. Şti", "A.Ş", "LLLP", "L.L.L.P.",
    # ...and the ones that are also an everyday word or a short abbreviation
    "SAE", "PCL", "PLT", "L.P.", "Bancorp", "Bancorporation", "Bancshares",
    # the common firm endings (V3-19 c), weak: "Northwind Exports", not "Steel Exports"
    "Exports", "Exporters", "Imports", "Impex", "Overseas", "International", "Global",
    "Ventures", "Textiles", "Fabrics", "Garments", "Apparels", "Steels", "Metals", "Alloys",
    "Castings", "Forgings", "Polymers", "Plastics", "Chemicals", "Pharma", "Pharmaceuticals",
    "Healthcare", "Logistics", "Motors", "Automobiles", "Builders", "Developers",
    "Constructions", "Infra", "Infrastructure", "Projects", "Engineers", "Agencies", "Foods",
    "Agro", "Jewellers", "Electricals", "Electronics", "Technologies", "Solutions", "Systems")
_FIRM_ENDINGS = LEGAL_SUFFIXES[LEGAL_SUFFIXES.index("Exports"):]
_WEAK_SUFFIXES = (
    "Group", "Holding", "Holdings", "Company", "Companies", "Co", "Co.", "Corporation",
    "Industries", "Enterprises", "Trust", "Society", "Foundation", "Est.", "Establishment",
    "Partners", "Associates", "Sons", "Bros", "Bros.", "Brothers", "REIT", "InvIT", "Traders",
    "Mills", "AG", "SA", "S.A.", "SE", "AB", "KG", "BV", "NV", "LP", "CIC",
    "OPC",  # also Ordinary Portland Cement: "53 Grade OPC"
    "SAE", "PCL", "PLT", "L.P.", "Bancorp", "Bancorporation", "Bancshares", *_FIRM_ENDINGS)
# the words before a suffix must not all be these, so "The Group" stays
ARTICLES = frozenset({"The", "A", "An", "This", "That", "Each", "Our", "Its", "Their",
                      "Such"})
# Nor all words for a role or a kind of company: "the Promoter Group", "a Holding
# Company", "Listed Company peers", "a Private Limited company" are no names.
ROLE_WORDS = frozenset(w.casefold() for w in (
    "Borrower", "Borrowers", "Sponsor", "Sponsors", "Promoter", "Promoters", "Parent",
    "Guarantor", "Guarantors", "Obligor", "Obligors", "Customer", "Customers", "Client",
    "Clients", "Counterparty", "Counterparties", "Buyer", "Buyers", "Supplier", "Suppliers",
    "Vendor", "Vendors", "Lender", "Lenders", "Bank", "Banks", "Business", "Businesses",
    "Corporate", "Family", "Operating", "Listed", "Unlisted", "Private", "Public", "Joint",
    "Venture", "Related", "Associate", "Associated", "Subsidiary", "Subsidiaries",
    "Affiliate", "Affiliates", "Affiliated", "Sister", "Concern", "Concerns", "Peer", "Peers",
    "Large", "Mid", "Small", "Medium", "Holding", "Holdings", "Group", "Groups", "Company",
    "Companies", "Corporation", "Limited", "Liability", "Entity", "Entities", "Flagship",
    "Ultimate", "Intermediate", "Special", "Purpose", "Vehicle", "Investee", "Target",
    "Issuer", "Applicant", "Party", "Parties", "Partnership", "Proprietorship", "Sole",
    "Proprietary", "Government", "State", "Sovereign", "Captive", "Holdco", "Opco", "Topco",
    "Bidco", "Propco", "Shareholder", "Shareholders", "Owner", "Owners", "Investor",
    "Investors", "Tenant", "Tenants", "Offtaker", "Offtakers", "Distributor", "Distributors",
    "Dealer", "Dealers", "Partners", "Board", "Management", "Pvt", "Ltd", "Co", "Inc", "Corp",
    "Plc", "LLC", "Est", "Establishment", "Sons", "Brothers", "Bros",
    # the words of a legal form's own description ("a Hindu Undivided Family (HUF)")
    "Hindu", "Undivided", "Cooperative", "Co-operative", "Mutual", "Registered", "Stock",
    "Charitable", "Trust", "Society", "Foundation", "Associates", "Industries", "Enterprises"))
# A word a bullet may open with, ahead of a name: "Ask Northwind Logistics LLC ..."
LEAD_WORDS = frozenset(w.casefold() for w in (
    "Ask", "Check", "Review", "Compare", "Confirm", "Verify", "Obtain", "Request", "Seek",
    "Consider", "Note", "Read", "Watch", "Track", "Monitor", "Assess", "Look", "Expect",
    "Treat", "Use", "Apply", "Avoid", "Get", "Take", "Keep", "Call", "Contact", "See",
    "Unlike", "Like", "With", "For", "From", "About", "Both", "Also", "However", "When",
    "While", "If", "As", "At", "By", "In", "On", "Of", "To", "Under", "Over", "After",
    "Before", "Since", "Where", "And", "Or", "But", "Only", "Even", "Many", "Most", "Some",
    "Several", "All", "Any", "Other", "Another", "Every", "No"))
# A title after a person's name is no part of it: "Mr Test Person Chief Executive"
TITLE_WORDS = frozenset(w.casefold() for w in (
    "Chief", "Executive", "Officer", "Director", "Directors", "Managing", "Chairman",
    "Chairperson", "Chairwoman", "Chair", "President", "Vice", "Manager", "Partner",
    "Founder", "Promoter", "Proprietor", "Secretary", "Treasurer", "Head", "Senior",
    "Junior", "Deputy", "General", "Finance", "Financial", "Operating", "Technical",
    "Independent", "Nominee", "Board", "Member", "Trustee", "Group", "Company", "CEO", "CFO",
    "COO", "CTO", "MD", "ED", "Signatory", "Authorised", "Authorized", "Guarantor",
    "Shareholder", "Owner", "Sponsor", "Borrower", "Advisor", "Adviser", "Consultant",
    "Auditor", "Accountant", "Engineer", "Summary", "Karta", "Retd", "Retired", "Late",
    "Settlor", "Beneficiary", "Designated",
    # offices held, written after the name
    "Advocate", "Commissioner", "Minister", "Registrar", "Judge", "Magistrate", "Governor",
    "Collector", "Inspector", "Superintendent", "Ambassador", "Consul", "Mayor", "Senator",
    "Controller", "Comptroller", "Administrator", "Liquidator", "Receiver", "Attorney",
    "Representative", "Agent", "Employee", "Staff"))
# A word for a place named after a person: it ends the name ("Sheikh Zayed Road",
# "Rashid Hospital"), as a title does
PLACE_NOUNS = frozenset(w.casefold() for w in (
    "Road", "Roads", "Street", "Avenue", "Lane", "Highway", "Expressway", "Bridge", "Causeway",
    "City", "Town", "Nagar", "Colony", "Park", "Tower", "Towers", "Plaza", "Centre", "Center",
    "Mall", "Square", "Circle", "Mosque", "Masjid", "Temple", "Church", "Hospital", "Clinic",
    "School", "College", "University", "Institute", "Academy", "Stadium", "Airport", "Port",
    "Station", "Terminal", "Market", "Souk", "Bazaar", "District", "Zone", "Area", "Island",
    "Islands", "Canal", "Dam", "Lake", "Gate", "Garden", "Gardens", "Hall", "Palace", "Fort",
    "Village", "Building", "Complex", "Foundation", "Museum", "Library", "Award", "Prize",
    "Scholarship", "Chair", "Memorial", "Trophy", "Cup"))
# A word too common to be learnt as a name on its own (it is still removed where
# it stands inside a name), and too common to make a phrase a name.
COMMON_WORDS = ROLE_WORDS | LEAD_WORDS | TITLE_WORDS | GENERAL | BUSINESS | frozenset(
    w.casefold() for w in (
        *ARTICLES, "Trading", "General", "Contracting", "Logistics", "Industries",
        "Industrial", "Steel", "Steels", "Cement", "Metals", "Metal", "Textiles", "Textile",
        "Energy", "Power", "Services", "Service", "Solutions", "Systems", "Technologies",
        "Technology", "Engineering", "Construction", "Developers", "Development",
        "Properties", "Property", "Realty", "Infrastructure", "Investments", "Investment",
        "Capital", "Finance", "Financial", "International", "Global", "National", "United",
        "Gulf", "Middle", "East", "West", "North", "South", "Central", "India", "Indian",
        "Arabia", "Arabian", "Emirates", "Retail", "Foods", "Food", "Agro", "Exports",
        "Imports", "Impex", "Enterprises", "Traders", "Associates", "Insurance", "Real",
        "Estate", "Health", "Healthcare", "Pharma", "Chemicals", "Plastics", "Polymers",
        "Motors", "Auto", "Automotive", "Components", "Electricals", "Electronics", "Shipping",
        "Marine", "Transport", "Media", "Telecom", "Hospitality", "Hotels", "Mining",
        "Minerals", "Oil", "Gas", "Petroleum", "Paper", "Packaging", "Glass", "Ceramics",
        "Sugar", "Dairy", "Garments", "Jewellery", "Gold", "Aluminium", "Copper", "Alloy",
        "Alloys", "Castings", "Forgings", "Rolling", "Mills", "Works", "Manufacturing",
        "Products", "Machinery", "Equipment", "Commercial", "Overview", "Analysis", "Risk",
        "Risks", "Recommendation", "Section", "Annex", "Table", "Note"))
# all-caps words that cannot end a name, so "PROFILE OF THE GROUP" is no name
_FUNCTION_UPPER = frozenset({
    "THE", "OF", "FOR", "AND", "TO", "IN", "ON", "AT", "BY", "WITH", "FROM", "OR", "AS", "IS",
    "ARE", "BE", "WE", "OUR", "ITS", "THEIR", "A", "AN", "THIS", "THAT", "EACH", "SUCH",
    "ABOUT", "OVER", "UNDER", "INTO", "KEY", "SHOULD", "MUST", "WILL", "SHALL", "MAY", "CAN",
    "WOULD", "COULD", "NOT", "NO", "WAS", "WERE", "BEEN", "HAS", "HAVE", "HAD", "DO", "DOES",
    "IT", "THESE", "THOSE", "WHO", "WHICH", "WHEN", "WHERE", "IF", "BUT", "SO", "ALSO",
    "ALL", "ANY", "EVERY", "BOTH", "SOME", "THAN", "THEN", "THERE", "PER", "VIA", "UPON"})
# the lowercase words that may stand between the words of a company's name
_JOINERS = frozenset({"&", "+", "and", "of", "for", "al", "el", "de", "du", "da", "di",
                      "del", "ve", "et", "und"})


def _case_variants(suffixes) -> tuple[str, ...]:
    """Each suffix, in capitals, an abbreviation also with one capital ("Plc")
    and the common ones in lower case ("plc"). The capitals spelling of a
    mixed-case form is left out when it is an acronym of the vocabulary:
    "SPA" is a sale and purchase agreement, not "SpA", "BHD" a currency, not
    "Bhd", "APS" a prudential standard, not "ApS"."""
    first = frozenset(LEGAL_SUFFIXES[:LEGAL_SUFFIXES.index("HUF")])
    out: list[str] = []
    for s in suffixes:
        out.append(s)
        if s == s.upper() or s.upper().rstrip(".") not in ACRONYMS:
            out.append(s.upper())
        if s in first and s.isupper() and s.isalpha() and len(s) >= 3 and s != "SAL":
            out.append(s.capitalize())
    out += ["plc", "llc", "ltd", "ltd.", "pvt", "pvt.", "inc", "inc.", "corp", "corp.",
            "pjsc", "wll", "fze", "bhd", "pte", "pty", "gmbh"]
    return tuple(dict.fromkeys(out))


_ALL_SUFFIXES = _case_variants(LEGAL_SUFFIXES)
_WEAK_KEYS = frozenset(" ".join(s.split()).casefold() for s in _WEAK_SUFFIXES)
# A comma may stand before these, as in "Example Trading, Inc.". Not before a
# suffix that is also an everyday word or a short abbreviation, so a list such
# as "the Borrower, Group and Sponsor" or "DSCR, LP and GP" stays as it is.
_NO_COMMA = frozenset(s.casefold() for s in (
    "Group", "Holding", "Holdings", "Company", "Corporation", "Limited", "Co.", "Co", "AG",
    "SA", "BV", "NV", "LP", "PSC", "KSC", "BSC", "QSC", "SAL", "SPC", "OPC", "SRL", "Sons",
    "Bros", "Bros.", "Brothers", "Est.", "Establishment", "Pvt", "Pvt.", "Pte", "Pte.", "Pty",
    "Pty.", "Private Limited", *_WEAK_SUFFIXES, "HUF", "(HUF)", "(LLC)", "(L.L.C.)",
    "(L.L.C)", "Oy", "SAS", "S.L.", "A.S.", "K.K.", "G.K.", "Tbk", "Tbk.", "ASA", "Şti."))
COMMA_SUFFIXES = tuple(s for s in _ALL_SUFFIXES if s.casefold() not in _NO_COMMA)

# Between two words of a name: spaces, with at most one line break among them,
# so a name the text wraps onto the next line is still one name; a blank line
# or a new bullet ends it. Listed and known names allow any whitespace (§4.2).
_BREAK = r"(?:\r\n|[\r\n])"
_GAP = rf"(?:[^\S\r\n]+(?:{_BREAK}[^\S\r\n]*)?|{_BREAK}[^\S\r\n]*)"
_SP = r"[^\S\r\n]*"
# ...or an "&" standing in that gap: "Fabrikam & Example LLC", "Fabrikam & Co."
_JOIN = rf"(?:{_GAP}&)?{_GAP}"
# Capital letters: ASCII, Latin-1, and the Latin Extended, Greek and Cyrillic
# blocks, so "Łukawind" and "Şahinwind" are capitalised words too.
_UPPER = "A-Z" + "".join(ch for ch in map(chr, range(0xC0, 0x0530)) if ch.isupper())
_CAP = rf"[{_UPPER}][\w'’&-]*"       # a capitalised word
_INITIALS = rf"(?:[{_UPPER}]\.)+"     # "A." or "A.B.", each with its full stop
_CAP_WORD = rf"[{_UPPER}][{_UPPER}\d'’&-]*(?!\w)"   # a word all in capitals


def _trie(items) -> str:
    """One regex for many literals, as a trie: each character is tried once,
    not once per literal, and a longer literal is preferred to its prefix.
    A space stands for any gap between words."""
    root: dict = {}
    for item in items:
        node = root
        for ch in item:
            node = node.setdefault(ch, {})
        node[""] = {}

    def build(node: dict) -> str:
        branches = [(_GAP if ch == " " else re.escape(ch)) + build(child)
                    for ch, child in sorted(node.items()) if ch]
        if not branches:
            return ""
        body = branches[0] if len(branches) == 1 else "(?:" + "|".join(branches) + ")"
        return f"(?:{body})?" if "" in node else body

    return build(root)


_SUFFIX = _trie(_ALL_SUFFIXES)
_COMMA_SUFFIX = _trie(COMMA_SUFFIXES)
# "S/o", "D/o", "W/o" and "C/o" (son, daughter, wife or care of) end a name
_NOT_OF = r"(?!/[A-Za-z](?!\w))"
# a capitalised word in a name: "eContoso", "Contoso.com" too, not the "S" of "S/o"
_NAME_CAP = rf"[{_UPPER}][\w'’&-]*+{_NOT_OF}"
# capitalised function words, which end a name ("Mr Test Person The ...")
_FUNC = ("The", "A", "An", "And", "Or", "Of", "In", "On", "At", "To", "For", "By", "With",
         "From", "As", "Is", "Are", "Was", "Were", "Be", "Been", "Has", "Have", "Had", "Will",
         "Shall", "Should", "Must", "Can", "May", "Would", "Could", "Do", "Does", "Did", "Not",
         "No", "This", "That", "These", "Those", "It", "Its", "He", "She", "They", "We", "Our",
         "Their", "His", "Her", "Who", "Which", "What", "When", "Where", "If", "But", "So",
         "Also", "All", "Any", "Each", "Every", "Both", "Some", "Such", "Than", "Then", "There",
         "Here", "Into", "Over", "Under", "Per", "Via")
_FUNC_TC = rf"(?:{'|'.join(_FUNC)})(?=\s|$|[,;:!?)\]|])"
# after an honorific a single capital is an initial ("Mr T A Person"), not "A"
_FUNC_NAME = rf"(?:{'|'.join(w for w in _FUNC if len(w) > 1)})(?=\s|$|[,;:!?)\]|])"
_FUNC_UC = rf"(?:{'|'.join(w.upper() for w in _FUNC)})(?=\s|$|[,;:!?)\]|])"
_FUNCTION_WORD = re.compile(rf"{_FUNC_TC}|{_FUNC_UC}")
# A word of a company's name may carry one full stop when another word of the
# name follows: "Contoso Inds. Ltd.", "Contoso Engg. Works", "St. Louis".
_DOT_NEXT = (rf"(?={_GAP}(?!{_FUNC_TC})(?:[{_UPPER}\d(&+]"
             r"|(?:ve|and|of|for|de|du|da|di|del|al|el|et|und)[^\S\r\n]))")
_DOT_WORD = rf"[{_UPPER}][\w'’&-]{{0,5}}\.{_DOT_NEXT}"
_HEAD_WORD = (rf"(?:[a-z](?=[{_UPPER}]))?[{_UPPER}][\w'’&-]*+"
              rf"(?:\.(?:com|net|org|co|in|ae|io|ai|biz)(?!\w))?{_NOT_OF}")

# 2. one to seven capitalised words, numbers or a place in brackets, then one
# or two legal suffixes that are words of their own ("Pte. Ltd.", "Co. W.L.L.")
# "and" joins a name only before "Sons", "Partners" and the like, so a list
# such as "Mr Test Person and Northwind Example LLC" is two names
_AND_JOINS = r"(?:Sons|Brothers|Bros|Partners|Associates|Company|Co)(?![\w])"
_AND_JOIN_WORD = re.compile(_AND_JOINS)
# ...and between two words that are both distinctive, before any suffix ("Contoso
# and Northwind Pvt Ltd"): the head may hold "and", and _legal_span checks it
_JOIN_LEGAL = (rf"(?:{_GAP}(?:&|\+|and|of|for|al|el|de|du|da|di|del"
               rf"|ve|et|und)(?=[^\S\r\n]|{_BREAK}))?{_GAP}")
# a place in brackets, round, square or curly: "Contoso (India)", "Contoso [Gulf]"
_PART = (rf"(?:{_DOT_WORD}|{_HEAD_WORD}|\d+(?![\w.,%])"
         rf"|\({_SP}{_CAP}(?:{_GAP}{_CAP}){{0,2}}{_SP}\)"
         rf"|\[{_SP}{_CAP}(?:{_GAP}{_CAP}){{0,2}}{_SP}\]"
         rf"|\{{{_SP}{_CAP}(?:{_GAP}{_CAP}){{0,2}}{_SP}\}})")
# a hyphen and a lower-case word may follow a suffix: "Contoso Group-owned"
_SFX_END = r"(?![\w&]|-[^a-z])"
_JOIN_SFX = rf"(?:{_GAP}(?:&|\+|and(?={_GAP}{_AND_JOINS})))?{_GAP}"
_LEGAL = re.compile(
    rf"(?<![\w'’&-])(?<!\w\.)(?P<head>(?:{_DOT_WORD}|{_HEAD_WORD})(?:{_JOIN_LEGAL}{_PART}){{0,6}})"
    rf"(?:(?P<j1>{_JOIN_SFX})(?P<s1>{_SUFFIX})"
    rf"(?:{_JOIN}(?P<s2>{_SUFFIX})|,{_GAP}(?P<s3>{_COMMA_SUFFIX}))?"
    rf"|,{_GAP}(?P<c1>{_COMMA_SUFFIX})){_SFX_END}")
# a name that ends in a legal suffix, for its stem (spec §4.2)
_ENDS_IN_SUFFIX = re.compile(rf"(?:^|\s|,)(?:{_SUFFIX})\s*$", re.IGNORECASE)
_TOKEN = re.compile(r"\([^()]*\)|\[[^\[\]]*\]|\{[^{}]*\}|[^\s(\[{]+")

# 3. an honorific, with or without a full stop, then up to six capitalised
# words or initials, the connectors allowed between them. The honorific goes
# too. In capitals, the name must be in capitals as well ("SHRI TEST PERSON").
# An unambiguous honorific takes the words after it. An ambiguous one is also
# an abbreviation or a word ("Capt." for captive, "Prof." for professional,
# "MS" for mild steel in a capitals line): it takes them only when two or
# more follow and the first two are no business, sector or place word; in a
# capitals line, or after an honorific that is itself an everyday word
# ("Major", "Late"), no word of the vocabulary at all (`_person_span`).
_HONORIFICS = ("His Excellency", "Her Excellency", "His Highness", "Her Highness",
               "His Royal Highness", "Her Royal Highness", "H.E", "H.H", "H.R.H", "HRH",
               "Sheikha", "Sheikh", "Shaikha", "Shaikh", "Sayyida", "Sayyid", "Sayyed", "Sayed",
               "Syed", "Seyyed", "Seyed", "Mrs", "Miss", "Mr", "Ms", "Mx", "Dr", "Engr", "Sir",
               "Dame", "Shri", "Shree", "Smt", "Srimati", "Shrimati", "Sushri", "Kumari", "Sh",
               "Thiru", "Tmt", "Thirumathi", "Selvi", "Haji", "Hajjah", "Haj", "Al-Haj", "Alhaj",
               "Al Haj", "Dato'", "Dato’", "Datuk", "Datin", "Dato", "Tan Sri", "Puan Sri",
               "Toh Puan", "Tun", "Tengku", "Tunku", "Encik", "Puan", "Cik", "Agha", "Mohandes",
               "Sayın", "Sayin", "Khun", "Atty", "Mme", "Mlle", "Frau",
               # son, daughter or wife of: a person's name follows
               "S/o", "D/o", "W/o",
               # the third verification's and the markets' sweep (V3-5): South Asia,
               # Malaysia and Indonesia, Vietnam, West Africa, Europe and the Gulf
               "Janab", "Begum", "Khanum", "Sardar", "Sardarni", "Advocate", "Justice", "Bapak",
               "Ibu", "Tuan", "Mdm", "Madam", "Sharifah", "Syarifah", "Ông", "Bà", "Alhaji",
               "Alhaja", "Alhajji", "Mallam", "Malam", "Hajji", "Herr", "Datuk Seri", "Dato' Seri",
               "Dato’ Seri", "Datin Seri", "Datin Paduka")
# only with their full stop ("Kum." for Kumari, "Ir." for an engineer, "Drs." in Indonesia)
_HONORIFICS_DOTTED = ("Km", "Hj", "Hjh", "En", "Pn", "Kum", "Ku", "Ir", "Sdr", "Sdri", "Drs",
                      "Dra", "Sra", "Srta")
# An ambiguous honorific is also a word or an abbreviation: "Major Risks", "Chief
# Risk Officer", "Late Fees", "Pak Rupee", "BU" for a business unit
_AMBIGUOUS = ("Capt", "Prof", "Eng", "Er", "Adv", "Col", "Gen", "Maj", "Lt", "Brig", "Cdr",
              "Cmdr", "Rev", "Hon", "Hon'ble", "Hon’ble", "CA", "CS", "CMA", "Lord", "Lady",
              "Prince", "Princess", "Colonel", "Major", "Captain", "Brigadier", "General",
              "Commander", "Lieutenant", "Admiral", "Mirza", "Pak", "Bu", "Chief", "Late", "Ir",
              "Pandit", "Swami", "Ustad", "Mian", "Raja")
_AMBIGUOUS_DOTTED = ("Ar", "Sr", "Barr", "Arc", "Av")    # only with their full stop
_AMBIGUOUS_UPPER = ("MR", "MS", "DR", "MISS", "SIR", "MX", "SH", "EN", "KM", "TUN", "CIK",
                    "HAJ", "S/O", "D/O", "W/O")   # also a standing or delivery order
# ...unless written with their full stop in a capitals line ("MR. TEST PERSON")
_UPPER_DOTTED = frozenset({"MR", "MS", "MX", "DR", "SH", "EN", "KM"})
# the ambiguous honorifics that are themselves among the commonest words of
# English: "Major", "General", "Chief", "Late", "Captain", "Commander", "Lady"
_EVERYDAY_HONORIFICS = frozenset(h.casefold() for h in _AMBIGUOUS if h.casefold() in GENERAL)
_NOT_LANKA = rf"(?!{_GAP}(?:Lanka|LANKA)\w*)"          # "Sri Lanka" is a country
# honorifics that are also a surname or a first name ("Ms Test Begum", "Raja Contoso")
_NAME_HONORIFICS = frozenset({"begum", "sardar", "sardarni", "mirza", "raja", "pandit", "mian",
                              "swami", "khanum"})
_HONORIFIC_WORDS = frozenset({h.split()[0].casefold().rstrip(".'’") for h in
                              _HONORIFICS + _HONORIFICS_DOTTED + _AMBIGUOUS + _AMBIGUOUS_DOTTED}
                             - {"al", "el"} - _NAME_HONORIFICS
                             | {"sri", "m/s", "messrs", "m", "pt", "cv", "ud"})
_STRONG_KEYS = frozenset(h.replace(".", "").casefold() for h in _HONORIFICS if " " not in h)
_DOTTED_KEYS = frozenset(h.casefold() for h in _HONORIFICS_DOTTED)
_STRONG_PHRASES = frozenset(h.casefold() for h in _HONORIFICS if " " in h)
_HON = (rf"(?:{_trie(_HONORIFICS + _AMBIGUOUS)}"
        rf"|(?:{_trie(_HONORIFICS_DOTTED + _AMBIGUOUS_DOTTED)})(?=\.)|M(?=\.[^\S\r\n])"
        rf"|Sri{_NOT_LANKA})")
_HON_UPPER = (rf"(?:{_trie({h.upper() for h in _HONORIFICS + _AMBIGUOUS + _HONORIFICS_DOTTED})}"
              rf"|(?:{_trie({h.upper() for h in _AMBIGUOUS_DOTTED})})(?=\.)|SRI{_NOT_LANKA})")
# The words that stand between the parts of a name: Arabic and Malay "bin",
# "binti", "bte", "bt.", Malaysian Indian "a/l" and "a/p", Iban "anak", "s/o" in
# lower case, and the European particles ("van der", "de la", "dos")
_CONN = (r"(?:binti|binte|bint|bin|bte|bt\.|ibni|ibn|ben|a/l|a/p|anak|s/o|d/o|w/o|al|el|ad|ar"
         r"|as|at|az|de|da|di|du|del|della|der|den|la|le|van|von|dos|das|ter|zu|&)")
_CONN_UPPER = (r"(?:BINTI|BINTE|BINT|BIN|BTE|BT\.|IBNI|IBN|BEN|A/L|A/P|ANAK|AL|EL|DE|DA|DI|DU"
               r"|DEL|DER|DEN|LA|LE|VAN|VON|DOS|DAS|&)")
_PARTICLE = r"(?:(?:al|el|ad|ar|as|at|az)-|[dD]['’])"
_CONNECTOR = re.compile(rf"{_CONN}|{_CONN_UPPER}")
_NONSPACE = re.compile(r"\S+")
_NAME_WORD = rf"(?:{_INITIALS}(?:{_NAME_CAP})?|{_NAME_CAP})"
_NAME_WORD_UPPER = rf"(?:{_INITIALS}(?:{_CAP_WORD}{_NOT_OF})?|{_CAP_WORD}{_NOT_OF})"
_AFTER_HON = rf"(?:\.{_GAP}?|{_GAP})"
_HONORIFIC = re.compile(
    rf"(?<![\w.'’])(?P<hon>(?:{_HON}){_AFTER_HON}(?:(?:{_HON}){_AFTER_HON}){{0,2}})"
    rf"(?P<name>(?!{_FUNC_NAME}){_NAME_WORD}"
    rf"(?:{_GAP}(?:{_CONN}{_GAP}){{0,2}}{_PARTICLE}?(?!{_FUNC_NAME}){_NAME_WORD}){{0,5}})")
_HONORIFIC_UPPER = re.compile(
    rf"(?<![\w.'’])(?P<hon>(?:{_HON_UPPER}){_AFTER_HON}(?:(?:{_HON_UPPER}){_AFTER_HON}){{0,2}})"
    rf"(?P<name>(?!{_FUNC_UC}){_NAME_WORD_UPPER}"
    rf"(?:{_GAP}(?:{_CONN_UPPER}{_GAP}){{0,2}}(?!{_FUNC_UC}){_NAME_WORD_UPPER}){{0,5}})")
# a Turkish honorific written after the name: "Example Placeholder Bey"
_AFTER_NAME = ("Bey", "Hanım", "Hanim", "Efendi")
_POST_HONORIFIC = re.compile(
    rf"(?<![\w'’&.-])(?P<name>{_NAME_WORD}(?:{_GAP}{_NAME_WORD}){{1,3}})"
    rf"{_GAP}(?:{'|'.join(_AFTER_NAME)})(?!\w)")
# 3b. a firm named by "M/s" or "Messrs", up to nine words and its suffixes, and
# an Indonesian company named by "PT", "CV" or "UD" before two words that are no
# everyday word ("CV Fabrikam Jaya", not "CV Joints")
_JOIN_FIRM = rf"(?:{_GAP}(?:&|\+|and|of|for|AND|OF|FOR)(?=[^\S\r\n]|{_BREAK}))?{_GAP}"
_FIRM_WORD = rf"(?:(?:{_SUFFIX}){_SFX_END}|{_DOT_WORD}|{_NAME_WORD}|\d+(?![\w.,%]))"
_FIRM = re.compile(
    rf"(?<![\w/])(?:M/[sS]|Messrs|MESSRS)(?:\.{_GAP}?|{_GAP})(?!{_FUNC_TC})"
    rf"(?P<name>{_FIRM_WORD}(?:{_JOIN_FIRM}(?!{_FUNC_TC}){_FIRM_WORD}){{0,8}})")
_FIRM_PREFIXES = ("PT", "CV", "UD")
_PT = re.compile(
    rf"(?<![\w/])(?:PT|CV|UD)\.?{_GAP}"
    rf"(?P<name>{_HEAD_WORD}(?:{_GAP}(?!{_FUNC_TC}){_HEAD_WORD}){{1,4}})")
_PREFIX = re.compile(rf"^(?:(?:{_HON}|{_HON_UPPER})(?:\.\s*|\s+)){{1,3}}"
                     rf"|^(?:M/[sS]|Messrs|MESSRS)(?:\.\s*|\s+)|^(?:PT|CV|UD)\.?\s+")
# 3c. a short name defined in brackets straight after a name, round or square:
# Northwind Logistics LLC ("Northwind"), ... (CSL), ... (hereinafter "TTL"),
# ... ("CPL" or "the Company"); not (the "Company") or (Dubai)
_DEFINED = re.compile(rf"{_SP}(?:\({_SP}(?P<body>[^()\r\n]{{1,120}}?){_SP}\)"
                      rf"|\[(?!(?:name|identifier|figure) removed\]){_SP}"
                      rf"(?P<sbody>[^\[\]\r\n]{{1,120}}?){_SP}\])")
# ...or without brackets (V3-14): ", referred to as NPF", ", hereinafter NPF", ",
# NPF for short", " - NPF - ", the short name a token of two to six capitals
def _caps(group: str) -> str:
    return rf"[\"“”'‘’]?(?P<{group}>[A-Z]{{2,6}})(?![\w&-])[\"“”'‘’]?"


_DEFINED_AFTER = re.compile(
    rf",{_SP}(?:(?i:(?:herein|here)after(?:{_SP}(?:referred{_SP}to|called|known|named){_SP}as)?"
    rf"|(?:referred{_SP}to|known|named){_SP}as|called)){_SP}(?:(?i:the){_SP})?{_caps('t1')}"
    rf"|,{_SP}{_caps('t2')}{_SP}(?i:for{_SP}short)(?!\w)"
    rf"|{_SP}[-–—]{_SP}{_caps('t3')}{_SP}[-–—]")

# 4. email: the log redactor's own pattern
_EMAIL = next(p for marker, p in REDACTION_PATTERNS if marker == "[REDACTED_EMAIL]")


class _Span:
    """One removal, read the way a match is read: .start(), .end(), .span()
    and .group()."""
    __slots__ = ("_text", "_start", "_end")

    def __init__(self, text: str, start: int, end: int):
        self._text, self._start, self._end = text, start, end

    def start(self) -> int:
        return self._start

    def end(self) -> int:
        return self._end

    def span(self) -> tuple[int, int]:
        return self._start, self._end

    def group(self) -> str:
        return self._text[self._start:self._end]


class _Ruled:
    """A pattern and the rule that turns each of its matches into the spans
    removed: none when the shape also fits ordinary text, the match itself,
    or the pieces of it that hold a value. It has finditer(), as a compiled
    pattern has. A rule reads its match and a few characters before it, no
    more, so the pattern stays as linear as it was. When the last span a rule
    keeps ends inside its match, the scan reads again from there (V4-1): the
    groups the pattern read past the kept head may start the next number."""

    def __init__(self, pattern: re.Pattern, rule):
        self.pattern = pattern
        self._rule = rule

    def finditer(self, text: str, pos: int = 0, endpos: int | None = None):
        end = len(text) if endpos is None else endpos
        while True:
            for match in self.pattern.finditer(text, pos, end):
                kept = 0
                for start, stop in self._rule(text, match):
                    yield _Span(text, start, stop)
                    if stop > kept:
                        kept = stop
                if match.start() < kept < match.end():
                    pos = kept
                    break
            else:
                return


def _whole(_text: str, match: re.Match) -> list[tuple[int, int]]:
    return [(match.start(), match.end())]


class _Needs:
    """A pattern that cannot match without a literal ("@" in an email, "=" in
    a key in a URL): a text without it is not scanned. The pattern is the
    same, so are its matches; ordinary guidance holds few of these."""

    def __init__(self, pattern, literal: str):
        self.pattern = pattern
        self._literal = literal

    def finditer(self, text: str, pos: int = 0, endpos: int | None = None):
        end = len(text) if endpos is None else endpos
        if text.find(self._literal, pos, end) < 0:
            return iter(())
        return self.pattern.finditer(text, pos, end)


# What the identifier and phone rules share (ADR-0048 §3, FIX3 principle 1).
# A cue word and its value stand on one line: only spaces and tabs between.
_SPC = r"[^\S\r\n]"
_YEAR = re.compile(r"(?:19|20)\d\d")
# A year, a year range or a period ("FY2024-25", "2023/24"), a date
# ("31.03.2025", "2025-03-31") or the number and year of a notification or
# regulation ("12/2017", "305/2011", "2017/1129"): ordinary codes, never an
# identifier or a phone number, whatever word stands before them.
_ORDINARY_CODE = re.compile(
    r"(?i:fy|ay|cy|q[1-4]|h[12])?['’-]?(?:19|20)\d\d(?:[-/–](?:19|20)?\d\d)?"
    r"|(?:[0-2]?\d|3[01])[-/.](?:[0-2]?\d|3[01])[-/.](?:19|20)?\d\d"
    r"|(?:19|20)\d\d[-/.](?:[0-2]?\d|3[01])[-/.](?:[0-2]?\d|3[01])"
    r"|\d{1,4}/(?:19|20)\d\d(?:-\d\d)?|(?:19|20)\d\d/\d{1,4}")
# a customs or service code is read after its word: "HSN 0901 11 10 00",
# "HS code 72081000", "Tariff heading 3004 90 99"
_TARIFF_BEFORE = re.compile(
    r"(?i:(?<!\w)(?:hsn?|hts|itc[- ]?hs|cth|sac|tariff|heading|sub-?heading|chapter)"
    r"(?:[^\S\r\n]*(?:code|no\.?|number|item|line|heading|[:#-]))*[^\S\r\n]*)$")
# a rate after a figure: "2024 5%" is no identifier
_RATE_AFTER = re.compile(r"[^\S\r\n]*(?:%|(?i:per[^\S\r\n]*cent|percent)(?!\w))")
_DIGIT_RUN = re.compile(r"\d+")


def _years_only(value: str) -> bool:
    groups = _DIGIT_RUN.findall(value)
    return bool(groups) and all(_YEAR.fullmatch(group) for group in groups)


def _round_only(value: str) -> bool:
    """Every group of digits a round hundred: "1000 2000 3000 4000 TPD",
    "65000 70000 tonnes" are capacities, not a number to call or quote."""
    groups = _DIGIT_RUN.findall(value)
    return len(groups) > 1 and all(group.endswith("00") for group in groups)


def _after_tariff(text: str, start: int) -> bool:
    return bool(_TARIFF_BEFORE.search(text, max(0, start - 32), start))


def _cut(value: str, low: int, high: int) -> int:
    """The length of the longest head of `value` that ends with a group of
    digits and holds `low` to `high` digits; 0 when none does. A phone
    number stops before the year or the count written after it, and before
    the next number of a run (V4-1): once the head holds `low` digits, the
    groups after it start another number when they repeat the head's own
    grouping ("98765 43210 98765 43211"), or, after a head that starts with
    a trunk 0 and holds nine digits, when the next group starts with 0 and
    is as long as the head's first group, an area code ("04 123 4567 04 765
    4321")."""
    groups = list(_DIGIT_RUN.finditer(value))
    sizes = [len(group.group()) for group in groups]
    trunk = bool(groups) and value[groups[0].start()] == "0"
    best, digits = 0, 0
    for k, group in enumerate(groups):
        digits += sizes[k]
        if digits > high:
            break
        if digits >= low:
            best = group.end()
            if k + 1 < len(groups) and (
                    sizes[k + 1:2 * k + 2] == sizes[:k + 1]
                    or trunk and digits >= 9 and value[groups[k + 1].start()] == "0"
                    and sizes[k + 1] == sizes[0]):
                break
    return best


def _variants(words) -> tuple[str, ...]:
    """Each cue as written, and in capitals, lower case and title case unless
    it is an abbreviation in capitals ("PAN", "UEN", "C.R."), which matches
    only as written: "pan India", "tan leather" and "din" stay words."""
    out: list[str] = []
    for word in words:
        out.append(word)
        if not (word.upper() == word and len(word.replace(".", "")) <= 6):
            out += [word.upper(), word.lower(), word.title()]
    return tuple(dict.fromkeys(out))


# 5. phone numbers (V3-10). Without a cue word, only the shapes no ordinary
# figure takes: an international number, a bracketed area code too ("+1
# (212) 555-0147", "+44 (0)20 7946 0958"); a national number with its trunk
# 0, bracketed or in groups ("(022) 2345-6789", "022-2345 6789", "03-2345
# 6789", "0300-1234567"), 9 to 12 digits and not after an HS or SAC word; an
# Indian mobile with a space after five digits ("98765 43210", "094471
# 23456"); a North American number ("(212) 555-0147", "212-555-0147"); and the
# UAE forms. After a phone cue word (5b), any phone-shaped run.
_INTL_PHONE = re.compile(
    r"(?<![\w+])(?:\+|00)\d{1,3}(?:[ .-]?\(\d{1,4}\))?(?:[ .-]?\d){6,14}(?!\d)")
_LOCAL_PHONE = re.compile(
    r"(?=[(0-9+])(?<![\w+.,/(-])(?:"
    r"(?P<bracket>\(0\d{1,4}\)[ .-]?\d{2,8}(?:[ .-]\d{2,8}){0,3})"
    r"|(?P<trunk>0\d{1,4}(?:[ -]\d{1,8}){1,4})"           # "011 2 345678"
    r"|(?P<mobile>(?:\+91[ -]?|0)?[6-9]\d{4} \d{5})"
    r"|(?P<nanp>(?:1[ .-])?(?:\([2-9]\d{2}\)[ .-]?|[2-9]\d{2}-)[2-9]\d{2}-\d{4})"
    r")(?![\w-]|[.,]\d)")


def _local_phone(text: str, match: re.Match) -> list[tuple[int, int]]:
    kind, value, start = match.lastgroup, match.group(), match.start()
    if kind == "nanp":
        return [(start, match.end())]
    if kind == "mobile":
        return [] if _round_only(value[-11:]) else [(start, match.end())]
    if _after_tariff(text, start):
        return []
    cut = _cut(value, 9, 12)
    groups = _DIGIT_RUN.findall(value[:cut])
    if not cut or all(_YEAR.fullmatch(group) for group in groups[1:]):
        return []                       # "05 2023 2024": a number and two years
    return [(start, start + cut)]


# 5b. a phone cue word, then a phone-shaped run of 7 to 15 digits: "Tel 6123
# 4567", "Mobile 138 1234 5678", "phone 212.555.0147", "Fax: 04 1234567". A
# run that holds more than one number ("Mobile 98765 43210 98765 43211") loses
# each of them (V4-1). A word that names where to call ("office", "desk",
# "line", "number") is a cue only with "is", "on", "at" or ":" after it: "the
# Singapore desk is 6123 4567". A date, a run of years or round figures, and a
# number grouped in thousands ("12 345 678") stay. The cue words are read with
# the identifier cues of 7b, in one pass.
_PHONE_CUES = (
    "Tel", "Tel.", "Tele", "Telephone", "Phone", "Ph", "Ph.", "Mobile", "Mob", "Mob.", "Cell",
    "Cellphone", "Cell phone", "Fax", "Telefax", "WhatsApp", "Contact", "Landline", "Land line",
    "Helpline", "Hotline", "Call", "Tel/Fax", "Tel./Fax", "Phone/Fax", "Mobile/WhatsApp", "SMS")
_PHONE_WEAK = ("office", "desk", "line", "number", "branch", "extension", "ext", "ext.")
_PHONE_FILLER = (rf"(?:(?i:no|nos|number)(?![^\W\d_])\.?|[:#=]|[-–](?={_SPC})"
                 rf"|(?i:is|was|on|at|via)(?![^\W\d_])"
                 rf"|\((?i:o|off|r|res|m|mob|w|work|h|home)\.?\))")
_PHONE_SAID = re.compile(r"(?i:\b(?:no|nos|number|is|was|on|at|via)\b)|[:#=–-]")
_PHONE_VALUE = r"(?:\+\d{1,3}[ .-]?)?(?:\(\d{1,5}\)[ .-]?)?\d{1,8}(?:[ .-]\d{1,8}){0,6}"
_GROUPED = re.compile(r"[1-9]\d{0,2}(?: \d{3})+")


def _phone_after_cue(match: re.Match, weak: bool) -> list[tuple[int, int]]:
    value, start = match.group("phone"), match.start("phone")
    if value is None or weak and not _PHONE_SAID.search(match.group("pgap")):
        return []
    out = []
    while value:                        # one number of the run at a time
        cut = _cut(value, 7, 15)
        head = value[:cut]
        if (not cut or _ORDINARY_CODE.fullmatch(head) or _years_only(head) or _round_only(head)
                or _GROUPED.fullmatch(head)):
            break
        out.append((start, start + cut))
        start, value = start + cut + 1, value[cut + 1:]     # past the separator after it
    return out


_PHONES = (_INTL_PHONE,
           re.compile(r"\b05\d[\s-]?\d{3}[\s-]?\d{4}\b"),            # a UAE mobile
           re.compile(r"\b0[2-9][\s-]?\d{3}[\s-]?\d{4}\b"),          # a UAE landline
           _Ruled(_LOCAL_PHONE, _local_phone))


# 6. an IBAN (ISO 13616): the shape, from a country of the IBAN registry and
# as long as that country's IBANs are, so "FY23 FY24 FY25" (no country) and
# "CY22 CY23 CY24" (Cyprus has 28 characters) stay. After the word "IBAN",
# any country and any length is taken.
_IBAN_LENGTHS = {
    "AD": 24, "AE": 23, "AL": 28, "AT": 20, "AZ": 28, "BA": 20, "BE": 16, "BG": 22, "BH": 22,
    "BI": 27, "BR": 29, "BY": 28, "CH": 21, "CR": 22, "CY": 28, "CZ": 24, "DE": 22, "DJ": 27,
    "DK": 18, "DO": 28, "EE": 20, "EG": 29, "ES": 24, "FI": 18, "FK": 18, "FO": 18, "FR": 27,
    "GB": 22, "GE": 22, "GI": 23, "GL": 18, "GR": 27, "GT": 28, "HR": 21, "HU": 28, "IE": 22,
    "IL": 23, "IQ": 23, "IS": 26, "IT": 27, "JO": 30, "KW": 30, "KZ": 20, "LB": 28, "LC": 32,
    "LI": 21, "LT": 20, "LU": 20, "LV": 21, "LY": 25, "MC": 27, "MD": 24, "ME": 22, "MK": 19,
    "MN": 20, "MR": 27, "MT": 31, "MU": 30, "NI": 28, "NL": 18, "NO": 15, "OM": 23, "PK": 24,
    "PL": 28, "PS": 29, "PT": 25, "QA": 29, "RO": 24, "RS": 22, "RU": 33, "SA": 24, "SC": 31,
    "SD": 18, "SE": 24, "SI": 19, "SK": 24, "SM": 27, "SO": 23, "ST": 25, "SV": 28, "TL": 23,
    "TN": 24, "TR": 26, "UA": 29, "VA": 22, "VG": 24, "XK": 20, "YE": 30,
    # national IBANs outside the registry, used by banks in the bank's markets
    "DZ": 26, "IR": 26, "MA": 28, "AO": 25, "CM": 27, "CI": 28, "SN": 28, "MZ": 25, "MG": 27}
_IBAN_SHAPE = re.compile(r"\b[A-Z]{2}\d{2}(?: ?[A-Z0-9]{4}){2,7}(?: ?[A-Z0-9]{1,4})?\b")
_IBAN_NAMED = re.compile(r"(?i)\bIBAN\b[^\w\r\n]*(?:(?:no|number)\b[^\w\r\n]*)?$")


def _iban(text: str, match: re.Match) -> list[tuple[int, int]]:
    value, start = match.group(), match.start()
    length, taken = _IBAN_LENGTHS.get(value[:2], 0), 0
    for k, ch in enumerate(value):
        if ch == " ":
            continue
        taken += 1
        if taken == length:   # the IBAN ends here, at the end of a group
            if k + 1 == len(value) or value[k + 1] == " ":
                return [(start, start + k + 1)]
            break
    if _IBAN_NAMED.search(text, max(0, start - 24), start):
        return [(start, match.end())]
    return []


_IBAN = _Ruled(_IBAN_SHAPE, _iban)
# 7. a UAE Emirates ID
_EMIRATES_ID = re.compile(r"\b784[- ]?\d{4}[- ]?\d{7}[- ]?\d\b")

# 7a. the identifier shapes that are distinctive wherever they stand (V3-4,
# V3-11, V3-12): no ordinary code has them. India: GSTIN, CIN, Udyam, Aadhaar
# with any of "- " between its groups (no run of years); Malaysia: MyKad (its
# first six digits a date), a company number ("1234567-X"); Singapore: NRIC
# and FIN, UEN (which a Sri Lankan NIC, "851234567V", shares); Pakistan: CNIC;
# Indonesia: NPWP; Thailand: the national ID; Korea: the resident (a date
# first) and business numbers; the US: SSN; the UK: NINO; Hong Kong: HKID;
# Kenya: the KRA PIN; Ghana: the card; and LEI and ISIN when their check
# digits hold. The rest are taken only after their cue word (7b).
_ID_SHAPE = re.compile(
    rf"\b(?=\d|[A-Z](?:[A-Z]{{0,2}}\d|[A-Z] \d)|(?i:udyam)-|GHA-)(?<![/.-])(?:"
    rf"(?P<gstin>\d{{2}}[A-Z]{{5}}\d{{4}}[A-Z][1-9A-Z]Z[0-9A-Z])"
    rf"|(?P<cin>[LU]\d{{5}}[A-Z]{{2}}\d{{4}}[A-Z]{{3}}\d{{6}})"
    rf"|(?P<udyam>(?i:udyam)-[A-Za-z]{{2}}-\d{{2}}-\d{{7}})"
    rf"|(?P<aadhaar>\d{{4}}[ -]\d{{4}}[ -]\d{{4}})"
    rf"|(?P<mykad>\d{{6}}-\d{{2}}-\d{{4}})"
    rf"|(?P<rrn>\d{{6}}-[1-8]\d{{6}})"
    rf"|(?P<cnic>\d{{5}}-\d{{7}}-\d)"
    rf"|(?P<thai>\d-\d{{4}}-\d{{5}}-\d{{2}}-\d)"
    rf"|(?P<npwp>\d{{2}}\.\d{{3}}\.\d{{3}}\.\d[.-]\d{{3}}\.\d{{3}})"
    rf"|(?P<brn>\d{{3}}-\d{{2}}-\d{{5}})"
    rf"|(?P<ssn>\d{{3}}-\d{{2}}-\d{{4}})"
    rf"|(?P<company>\d{{5,7}}-[A-Z])"
    rf"|(?P<uen>\d{{8,9}}[A-Z]|[RST]\d{{2}}[A-Z]{{2}}\d{{4}}[A-Z])"
    rf"|(?P<nric>[STFGM]\d{{7}}[A-Z])"
    rf"|(?P<nino>[A-Z]{{2}}(?:{_SPC}?\d{{2}}){{3}}{_SPC}?[A-D])"
    rf"|(?P<hkid>[A-Z]{{1,2}}\d{{6}}\([0-9A]\))"
    rf"|(?P<kra>[AP]\d{{9}}[A-Z])"
    rf"|(?P<ghana>GHA-\d{{9}}-\d)"
    rf"|(?P<lei>[0-9A-Z]{{18}}\d{{2}})"
    rf"|(?P<isin>[A-Z]{{2}}[0-9A-Z]{{9}}\d)"
    rf")(?![\w-]|[.,/]\w)")
# ISO 3166 country codes, for the country inside a BIC and the start of an ISIN
_COUNTRIES = frozenset((
    "AD AE AF AG AI AL AM AO AQ AR AS AT AU AW AX AZ BA BB BD BE BF BG BH BI BJ BL BM BN BO BQ "
    "BR BS BT BV BW BY BZ CA CC CD CF CG CH CI CK CL CM CN CO CR CU CV CW CX CY CZ DE DJ DK DM "
    "DO DZ EC EE EG EH ER ES ET FI FJ FK FM FO FR GA GB GD GE GF GG GH GI GL GM GN GP GQ GR GS "
    "GT GU GW GY HK HM HN HR HT HU ID IE IL IM IN IO IQ IR IS IT JE JM JO JP KE KG KH KI KM KN "
    "KP KR KW KY KZ LA LB LC LI LK LR LS LT LU LV LY MA MC MD ME MF MG MH MK ML MM MN MO MP MQ "
    "MR MS MT MU MV MW MX MY MZ NA NC NE NF NG NI NL NO NP NR NU NZ OM PA PE PF PG PH PK PL PM "
    "PN PR PS PT PW PY QA RE RO RS RU RW SA SB SC SD SE SG SH SI SJ SK SL SM SN SO SR SS ST SV "
    "SX SY SZ TC TD TF TG TH TJ TK TL TM TN TO TR TT TV TW TZ UA UG UM US UY UZ VA VC VE VG VI "
    "VN VU WF WS YE YT ZA ZM ZW XK XS EU").split())


def _base36(value: str) -> str:
    return "".join(str(int(ch, 36)) for ch in value)


def _luhn(digits: str) -> bool:
    total = 0
    for k, ch in enumerate(reversed(digits)):
        n = int(ch) * (2 if k % 2 else 1)
        total += n - 9 if n > 9 else n
    return total % 10 == 0


def _date6(value: str) -> bool:
    """YYMMDD: a month and a day that exist."""
    return 1 <= int(value[2:4]) <= 12 and 1 <= int(value[4:6]) <= 31


def _id_shape(_text: str, match: re.Match) -> list[tuple[int, int]]:
    kind, value = match.lastgroup, match.group()
    if kind == "aadhaar" and (_years_only(value) or _round_only(value)):
        return []
    if kind in ("mykad", "rrn") and not _date6(value):
        return []
    if kind == "ssn" and (value[:3] in ("000", "666") or value[0] == "9"
                          or value[4:6] == "00" or value[7:] == "0000"):
        return []
    if kind == "lei" and (value.isdigit() or int(_base36(value)) % 97 != 1):
        return []
    if kind == "isin" and (value[:2] not in _COUNTRIES or not _luhn(_base36(value))):
        return []
    return [(match.start(), match.end())]


# 7b. an identifier after its cue word (FIX3 principle 1): "Passport No.
# K1234567", "Trade Licence No. 123456", "UEN 201912345K", "LLPIN AAB-1234",
# "TIN 123-456-789", "Current Account No.: 1234-5678-9012". A cue generalises
# to formats nobody listed: the value is the next token or group of tokens of
# letters and digits, joined by "-", "/" or "." or, between digits, by a
# space, with at least four digits in it (eight after an account or card
# word). A year, a period, a date or a notification's number after a cue
# ("Licence 2024-25", "CPR 305/2011") is no identifier. Only the value goes;
# the cue stays. The words of the cues, by market:
_ID_CUES = (
    # India
    "PAN", "PAN Card", "Permanent Account Number", "GSTIN", "GSTN", "GSTIN/UIN", "CIN", "LLPIN",
    "FCRN", "FLLPIN", "Corporate Identity Number", "Corporate Identification Number",
    "LLP Identification Number", "Director Identification Number", "DPIN", "TAN",
    "Tax Deduction Account Number", "Udyam", "Udyam Registration", "UAM", "Udyog Aadhaar",
    "Importer Exporter Code", "Importer-Exporter Code", "IEC Code", "IE Code", "Aadhaar",
    "Aadhar", "UID", "VID", "EPIC", "Voter ID", "Voter's ID", "Voters ID", "Election Card",
    "Ration Card", "Passport", "Driving Licence", "Driving License", "MICR", "Folio", "Demat",
    "UTR", "CKYC", "DP ID", "BO ID", "BOID", "Client Code", "Customer Code", "CIF ID",
    # the Gulf
    "Emirates ID", "EID", "Iqama", "QID", "Qatar ID", "Civil ID", "Resident ID", "Residence ID",
    "Unified Number", "TRN", "Trade Licence", "Trade License", "Commercial Licence",
    "Commercial License", "Industrial Licence", "Industrial License", "Business Licence",
    "Business License", "Commercial Registration", "Commercial Register", "C.R.",
    "Establishment Card", "Immigration Card", "Labour Card", "Labor Card",
    "National ID", "National Identity", "National Identification", "Identity Card", "ID Card",
    "Personal ID",
    # Malaysia and Singapore
    "MyKad", "MyKAD", "Kad Pengenalan", "NRIC", "UEN", "BRN", "ACRA",
    # Indonesia, Turkey, Pakistan, Bangladesh, Sri Lanka and Nepal
    "NIK", "KTP", "NPWP", "NIB", "TCKN", "T.C. Kimlik", "TC Kimlik", "VKN", "Vergi Kimlik",
    "MERSIS", "Ticaret Sicil", "CNIC", "NICOP", "SNIC", "NTN", "STRN", "NID", "Smart NID", "TIN",
    "e-TIN", "BIN",
    # Hong Kong and China, Africa, Europe, the UK and the US
    "HKID", "USCC", "Unified Social Credit Code", "NIN", "BVN", "KRA PIN", "Ghana Card", "HRB",
    "HRA", "KvK", "SIREN", "SIRET", "VATIN", "CRN", "NINO", "National Insurance", "SSN",
    "Social Security", "EIN", "FEIN", "ITIN", "Employer Identification Number",
    "Taxpayer Identification Number", "Tax Identification Number", "Companies House",
    "Sort Code",
    # securities and banks
    "LEI", "LEI Code", "ISIN", "CUSIP", "SEDOL", "FIGI", "BSB")
# words that are a cue only with "No.", "Number", "#" or "ID" after them:
# "Licence No.", "Company No.", "Tax ID", "Policy No.", "DIN No." ("DIN 912" is
# a standard, "IEC 61215" another, "NIC code 24101" an industry code)
_ID_CUES_NUMBERED = (
    "Licence", "License", "Permit", "Registration", "Regn", "Regn.", "Reg", "Reg.", "Regd",
    "Regd.", "Registered", "Incorporation", "Company", "Co.", "Co", "Certificate", "Policy",
    "Customer", "Client", "Member", "Membership", "Cheque", "Chq", "DD", "LC", "L/C", "BG",
    "Guarantee", "Loan", "Facility", "Survey", "Khasra", "Khata", "CTS", "Plot", "Gat",
    "Chassis", "Engine", "Vehicle", "Visa", "TL", "CR", "BR", "ROC", "SSM", "IC", "I/C", "ID",
    "Identity", "NIC", "DIN", "IEC", "Tax", "VAT", "GST", "Kimlik", "Vergi", "Sicil",
    "Citizenship", "CPR", "CIF", "DL", "FIN", "Bond", "Consumer", "Meter")
# an account or card word: the value holds eight digits or more
_ACCOUNT_CUES = ("Account", "Accounts", "A/c", "A/C", "Acct", "Acct.", "Credit Card",
                 "Debit Card")
# 7c. the cues whose value has a shape of its own, which may hold few digits
# or none: a PAN after "PAN" in any case ("pan abcpe1234f", V3-18), a BIC
# after "SWIFT" or "BIC" (its country a real one and no English word: "SWIFT
# MESSAGES" stays), an IFSC, a UPI handle, a SEDOL, CUSIP, ISIN or LEI
_SHAPES_AFTER = {
    "pan": re.compile(r"[A-Za-z]{5}\d{4}[A-Za-z]"),
    "bic": re.compile(r"[A-Z]{6}[A-Z0-9]{2}(?:[A-Z0-9]{3})?"),
    "ifsc": re.compile(r"[A-Za-z]{4}0[A-Za-z0-9]{6}"),
    "upi": re.compile(r"[A-Za-z0-9._-]{2,64}@[A-Za-z][A-Za-z0-9]{1,30}"),
    "sedol": re.compile(r"[0-9B-DF-HJ-NP-TV-Z]{6}\d"),
    "cusip": re.compile(r"[0-9A-Z]{8}\d"),
    "isin": re.compile(r"[A-Z]{2}[0-9A-Z]{9}\d"),
    "lei": re.compile(r"[0-9A-Z]{18}\d{2}")}
_SHAPE_CUES = {"pan": ("PAN", "Pan", "pan"), "bic": ("SWIFT", "Swift", "swift", "BIC"),
               "ifsc": ("IFSC", "Ifsc", "ifsc"), "upi": ("UPI", "upi", "VPA", "vpa"),
               "sedol": ("SEDOL",), "cusip": ("CUSIP",), "isin": ("ISIN",), "lei": ("LEI",)}
# Every cue word of 5b, 7b and 7c, as written, with what it may name; one
# pass of one trie reads them all.
_CUE_CLASSES: dict[str, list[str]] = {}
for _words, _class in ((_ID_CUES, "id"), (_ID_CUES_NUMBERED, "id numbered"),
                       (_ACCOUNT_CUES, "account"), (("Card",), "account numbered"),
                       (_PHONE_CUES, "phone"), (_PHONE_WEAK, "phone weak")):
    for _variant in _variants(_words):
        _CUE_CLASSES.setdefault(" ".join(_variant.split()), []).append(_class)
_SHAPE_WORDS = tuple(word for words in _SHAPE_CUES.values() for word in words)
for _class, _words in _SHAPE_CUES.items():
    for _variant in _words:
        _CUE_CLASSES.setdefault(_variant, []).append(_class)
del _words, _class, _variant
# between a cue and its value: "No.", "Number", "#", ":", "Card", "Code",
# "Registration", "is" ("PAN Card No.", "GST Registration No.:", "the PAN is")
_ID_FILLER = (rf"(?:(?i:no|nos|number|num|nr|id)(?![^\W\d_])\.?|[:#=]|[-–](?={_SPC})"
              rf"|(?i:is|was|code|card|registration|regn|reg|certificate|cert)(?![^\W\d_])\.?"
              rf"|/(?i:bic|swift|code)(?![^\W\d_]))")
_NUMBER_SAID = re.compile(r"(?i:\b(?:no|nos|number|num|nr|id)\b)|#")
# a value has a digit in one of its first three groups ("K1234567", "AAB-1234",
# "UDYAM-MH-12-0012345"), so "the account for 2024" costs no rule
_ID_VALUE = (rf"(?=(?:[A-Z]{{2}}{_SPC})?(?:[A-Za-z]{{0,30}}+[-/.]){{0,2}}[A-Za-z]{{0,30}}+\d)"
             rf"(?:[A-Z]{{2}}{_SPC}(?=\d))?[A-Za-z0-9]{{1,30}}+"
             rf"(?:(?:[-/.](?=[A-Za-z0-9])|(?<=\d){_SPC}(?=\d))[A-Za-z0-9]{{1,30}}+){{0,7}}")
_SHAPE_VALUE = r"[A-Za-z0-9._-]{2,64}@[A-Za-z][A-Za-z0-9]{1,30}(?![@.-])|[A-Za-z0-9]{7,20}"
# The cue, then, each read ahead so that a value the rule turns down takes no
# text from the cue after it: an identifier value, a phone-shaped run, and
# after a cue of 7c its shaped value. With none of them, no match at all.
_AFTER_SHAPE_CUE = "|".join(f"(?<={re.escape(word)})" for word in _SHAPE_WORDS)
_CUED = re.compile(
    rf"\b(?=[A-Za-z])(?<![/.])(?P<cue>{_trie(_CUE_CLASSES)})(?![\w])"
    rf"(?:(?=(?P<gap>(?:{_SPC}*+{_ID_FILLER}){{0,4}}){_SPC}*+(?P<value>{_ID_VALUE})(?![\w])))?"
    rf"(?:(?=(?P<pgap>(?:{_SPC}*+{_PHONE_FILLER}){{0,3}}){_SPC}*+(?P<phone>{_PHONE_VALUE})))?"
    rf"(?:(?:{_AFTER_SHAPE_CUE})(?=(?P<sgap>(?:{_SPC}*+{_ID_FILLER}){{0,4}}){_SPC}*+"
    rf"(?P<shape>{_SHAPE_VALUE})(?![\w])))?"
    rf"(?(value)|(?(phone)|(?(shape)|(?!))))")
_VOCABULARY = GENERAL | BUSINESS


def _id_after_cue(text: str, match: re.Match, numbered: bool, least: int):
    value = match.group("value")
    if value is None or numbered and not _NUMBER_SAID.search(match.group("gap")):
        return []
    end = match.end("value")
    if (sum(ch.isdigit() for ch in value) < least or _ORDINARY_CODE.fullmatch(value)
            or _years_only(value) or _RATE_AFTER.match(text, end)):
        return []
    return [(match.start("value"), end)]


def _shape_after_cue(match: re.Match, name: str) -> list[tuple[int, int]]:
    value = match.group("shape")
    if value is None or not _SHAPES_AFTER[name].fullmatch(value):
        return []
    if name == "bic":
        word = value.casefold()
        if value[4:6] not in _COUNTRIES or {word, word[:-1], word[:-2]} & _VOCABULARY:
            return []                   # "SWIFT MESSAGES", "SWIFT TRANSFER"
    return [match.span("shape")]


def _cued(text: str, match: re.Match) -> list[tuple[int, int]]:
    for name in _CUE_CLASSES.get(" ".join(match.group("cue").split()), ()):
        if name in _SHAPES_AFTER:
            found = _shape_after_cue(match, name)
        elif name.startswith("phone"):
            found = _phone_after_cue(match, name == "phone weak")
        else:
            found = _id_after_cue(text, match, name.endswith("numbered"),
                                  8 if name.startswith("account") else 4)
        if found:
            return found
    return []


# 7d. a UPI handle without its cue: a name, "@" and a payment app's handle,
# read from the "@" back, so text with no "@" costs nothing
_UPI_HANDLES = (
    "okaxis", "okhdfcbank", "okicici", "oksbi", "ybl", "ibl", "axl", "apl", "yapl", "paytm",
    "ptyes", "ptaxis", "pthdfc", "ptsbi", "upi", "icici", "sbi", "hdfcbank", "axisbank",
    "axisb", "kotak", "kbl", "pnb", "boi", "barodampay", "unionbank", "uboi", "idfcbank",
    "idfcfirst", "yesbank", "yesbankltd", "indus", "federal", "fbl", "aubank", "rbl", "hsbc",
    "citi", "dbs", "freecharge", "airtel", "jio", "waaxis", "wahdfcbank", "waicici", "wasbi",
    "ikwik", "mbk", "jupiteraxis", "abfspay", "timecosmos", "oneyes", "naviaxis", "superyes",
    "cnrb", "csbpay", "dlb", "equitas", "fino", "idbi", "indianbank", "iob", "jsbp", "karb",
    "kvb", "mahb", "nsdl", "psb", "sib", "tjsb", "uco", "ujjivan", "allbank", "andb", "cmsidfc")
_UPI_AT = re.compile(rf"@(?i:{_trie(_UPI_HANDLES)})(?![\w.@-])")
_UPI_NAME = frozenset("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._-")


def _upi(text: str, match: re.Match) -> list[tuple[int, int]]:
    start = match.start()
    low = start
    while low > max(0, start - 65) and text[low - 1] in _UPI_NAME:
        low -= 1
    if start - low < 2 or start - low > 64 or low and (text[low - 1].isalnum()
                                                       or text[low - 1] in "_.@-"):
        return []
    return [(low, match.end())]


_IDENTIFIERS = (_Ruled(_ID_SHAPE, _id_shape), _Ruled(_CUED, _cued), _Ruled(_UPI_AT, _upi))
# 8. the log redactor's patterns, read there. Two of its shapes also fit
# ordinary guidance, so the screen asks more of them than the logs do: a
# bearer token is no English word ("Bearer instruments", "bearer securities/
# debentures"), and a card or Aadhaar number is no run of years ("2022 2023
# 2024"). redact() keeps its own broader rules for log lines.
_WORD_PIECE = re.compile(r"[A-Z]?[a-z]+|[A-Z]+")
_AUTHORIZATION = re.compile(r"(?i)\bauthori[sz]ation\W*$")


def _bearer(text: str, match: re.Match) -> list[tuple[int, int]]:
    """A token has a digit or a sign no word has, capitals inside it, or
    twenty letters or more; after "Authorization" any token is taken. The
    full stop of the sentence stays."""
    token = match.group().split(None, 1)[1]
    end = match.end() - (len(token) - len(token.rstrip(".")))
    token = token.rstrip(".")
    if not _AUTHORIZATION.search(text, max(0, match.start() - 24), match.start()):
        pieces = [p for p in re.split(r"[/-]", token) if p]
        if all(len(p) < 20 and _WORD_PIECE.fullmatch(p) for p in pieces):
            return []
    return [(match.start(), end)]


def _not_years(_text: str, match: re.Match) -> list[tuple[int, int]]:
    """No run of years ("2022 2023 2024") and no run of round figures ("1000
    2000 3000 4000 TPD")."""
    if _years_only(match.group()) or _round_only(match.group()):
        return []
    return [(match.start(), match.end())]


_LOG_RULES = {"Bearer [REDACTED]": _bearer, "[REDACTED_CARD]": _not_years,
              "[REDACTED_AADHAAR]": _not_years}
# the literal each of them needs, so most texts skip them unread
_LOG_NEEDS = {"Bearer [REDACTED]": "earer", "[REDACTED_JWT]": "eyJ", "[REDACTED_EMAIL]": "@",
              r"\1=[REDACTED_KEY]": "="}
_LOG_PATTERNS = [_Ruled(p, _LOG_RULES[marker]) if marker in _LOG_RULES else p
                 for marker, p in REDACTION_PATTERNS]
_LOG_PATTERNS = [_Needs(p, _LOG_NEEDS[marker]) if marker in _LOG_NEEDS else p
                 for (marker, _p), p in zip(REDACTION_PATTERNS, _LOG_PATTERNS)]


# 9. a run of eight digits or more, unless an HS, HSN or SAC word stands
# before it ("HSN 72081000" is a tariff line)
def _not_tariff(text: str, match: re.Match) -> list[tuple[int, int]]:
    return [] if _after_tariff(text, match.start()) else [(match.start(), match.end())]


_DIGITS = _Ruled(re.compile(r"\b\d{8,}\b"), _not_tariff)


# 10. an amount: a currency code, sign or word next to a number, either way
# round, with an optional scale word; a negative, bracketed or ranged amount;
# an amount in words with its currency; a table header that names the
# currency and the figures after it. Percentages and multiples ("1.25x") are
# kept: they carry the sector benchmarks the guides exist for, and a number
# with "%" or "per cent" after it stays whatever stands before it. A number is
# grouped the way the bank's currencies write it: 1,250,000.50; Indian
# 5,00,000 and 2,50,00,000; 1.234.567,89, 1 234 567 and 1'234'567, never taking
# a digit past a group. A full stop, space or apostrophe grouping has at most
# six groups, so a long run of spaced numbers is not tried as one amount from
# every digit in it.
import unicodedata  # noqa: E402  (here, beside the currency signs it reads)

_GROUPS = (r"\d{1,3}(?:,\d{3})+(?:\.\d+)?"
           r"|\d{1,3}(?:,\d{2})*,\d{3}(?:\.\d+)?"
           r"|\d{1,3}(?:[ .  ]\d{3}){1,6}(?:,\d+)?(?!\d)"
           r"|\d{1,3}(?:['’]\d{3}){1,6}(?:\.\d+)?(?!\d)")
_NUMBER = rf"(?:{_GROUPS}|\d+(?:[.,]\d+)?)"
# the same number less its first digit, for a pattern that reads that digit
# first: the regex engine then skips to the next digit at C speed
_NUMBER_REST = (_NUMBER.replace(r"\d{1,3}", r"\d{0,2}")
                .replace(r"|\d+(?:[.,]\d+)?)", r"|\d*(?:[.,]\d+)?)"))
# The scale words of the markets' languages (V3-17): Turkish, Malay and
# Indonesian, Vietnamese, Filipino, the South Asian ones written in Latin
# letters, the European ones, and in their own scripts the Arabic, Persian,
# Urdu, Hindi, Bengali, Tamil and Russian ones. "TL 47 milyon", "Rp 1,2
# triliun", "VND 1.200 tỷ", "EUR 3,4 Mrd.", "AED 5 مليون" are amounts.
# Not "mld" (million litres a day: "a 50 MLD RO plant").
_SCALE_WORDS = (
    "milyon", "milyar", "trilyon", "juta", "jutaan", "ribu", "ribuan", "miliar", "triliun",
    "trilyun", "bilion", "trilion", "triệu", "tỷ", "tỉ", "nghìn", "ngàn", "libo", "bilyon",
    "arab", "kharab", "hazar", "hazaar", "hajar", "koti", "karod", "karor", "karore",
    "milliard", "milliards", "milliarde", "milliarden", "millionen", "miljoen", "miljard",
    "miljarden", "millón", "millones", "milhão", "milhões", "bilhão", "bilhões", "milione",
    "milioni", "miliardo", "miliardi", "bilioni",
    "ألف", "آلاف", "مليون", "ملايين", "مليار", "مليارات", "هزار", "میلیون", "میلیارد", "ہزار",
    "لاکھ", "کروڑ", "ارب", "हज़ार", "हजार", "लाख", "करोड़", "करोड", "अरब", "হাজার", "লাখ",
    "লক্ষ", "কোটি", "ஆயிரம்", "லட்சம்", "கோடி", "тыс", "млн", "млрд", "трлн")
_SCALE_LOCAL = _trie(_SCALE_WORDS)
_SCALE_ABBR = r"mio|mln|mrd|mlrd|tsd|tys|jt|rb"          # with or without a full stop
# written against the figure, with no space or boundary: "RMB 500万", "THB 50ล้าน"
_SCALE_GLUED = r"千|万|萬|亿|億|兆|천|만|억|조|พันล้าน|ล้าน|แสน|หมื่น|พัน"
# the first letter of every scale word, read before the words are tried, so a
# digit or a space after a number costs one test, not one per word
_SCALE_FIRST = "".join(sorted({ch for word in (
    *_SCALE_WORDS, *_SCALE_ABBR.split("|"), *_SCALE_GLUED.split("|"), "thousand", "million",
    "billion", "trillion", "crore", "lakh", "lac", "mn", "bn", "tn", "mm", "cr", "k", "m", "b",
    "bin") for ch in (word[0], word[0].upper())}))
_SCALE = (rf"(?=[{re.escape(_SCALE_FIRST)}])"
          rf"(?:(?i:(?:thousand|million|billion|trillion|crore|lakh|lac)s?(?!\w)"
          rf"|(?:{_SCALE_LOCAL})(?!\w)|(?:{_SCALE_ABBR})(?!\w)\.?|(?:mn|bn|tn|mm|crs?|k|m|b)(?!\w))"
          rf"|bin(?!\w)|(?:{_SCALE_GLUED}))")             # "TL 750 bin", Turkish, lower case
_SCALES = rf"{_SCALE}(?:{_SP}{_SCALE})?"                 # "1.2 lakh crore", "5 nghìn tỷ"
_CHAIN = rf"(?:{_SP}{_SCALES}(?:{_SP}(?:and{_SP})?{_NUMBER}{_SP}{_SCALES}){{0,3}})?"
_AMOUNT = rf"{_NUMBER}{_CHAIN}"                          # "2 crore 50 lakh"
_AMOUNT_REST = rf"{_NUMBER_REST}{_CHAIN}"
# a scale written against the code that follows it: "5mAED"
_SCALE_LOOSE = (rf"(?=[{re.escape(_SCALE_FIRST)}])"
                rf"(?:(?i:(?:thousand|million|billion|trillion|crore|lakh|lac)s?"
                rf"|{_SCALE_LOCAL}|{_SCALE_ABBR}|mn|bn|tn|crs?|k|m|b)|{_SCALE_GLUED})")
_RANGE = (rf"(?:{_SP}[-–—]{_SP}{_NUMBER}(?:{_SP}{_SCALES})?"
          rf"|{_SP}(?:to|and){_SP}{_NUMBER}{_SP}{_SCALES})")


def _signed(amount: str) -> str:
    """An amount, negative or in brackets: a closing bracket only with its
    opening one, so "(₹12.3 crore)" keeps both of its brackets."""
    return rf"(?:\({_SP}{amount}{_SP}\)(?:{_SP}{_SCALES})?|(?:[-−–]{_SP})?{amount}{_RANGE}?)"


_TAIL = r"(?:/-)?"                                       # "Rs. 5,00,000/-"
# Every currency sign Unicode has ($ € £ ¥ ₹ ₨ ৳ ₩ ฿ ₺ ₱ ₫ ₦ ₪ ...), and a
# dollar or pound with its country's letters, whole: US$, S$, HK$, A$, NT$, C$,
# NZ$, R$, E£.
_SIGNS = "".join(ch for ch in map(chr, range(0x10000)) if unicodedata.category(ch) == "Sc")
_SYMBOL = rf"(?:(?<![^\W\d_])[A-Z]{{1,3}}[$£]|[{re.escape(_SIGNS)}])"
# ISO codes and the local ones: an amount with any number after or before it
_STRONG_CODES = (
    "AED", "USD", "EUR", "GBP", "SAR", "QAR", "KWD", "BHD", "OMR", "INR", "JPY", "CNY", "CHF",
    "EGP", "PKR", "SGD", "AUD", "CAD", "HKD", "NZD", "ZAR", "LKR", "BDT", "NPR", "MYR", "IDR",
    "THB", "KRW", "TRY", "RUB", "BRL", "MXN", "NGN", "KES", "JOD", "IQD", "MAD", "SEK", "NOK",
    "DKK", "PLN", "VND", "TWD", "ILS", "UAH", "KZT", "UZS", "AZN", "LBP", "SYP", "YER", "LYD",
    "TND", "DZD", "ETB", "TZS", "UGX", "MMK", "KHR", "AFN", "MVR", "BND", "CZK", "BGN", "XOF",
    "XAF", "ARS", "CLP", "RMB", "CNH", "Dhs", "DHS", "Dh", "Rs", "Rp", "Tk", "KSh", "Ksh", "NRs",
    "SLRs")
# Short codes that are also ordinary abbreviations ("2 RO plants", "2 QR codes",
# "2 BD flats", "RM" for raw material, "TL" for a team lead, "RS 485" for a
# serial port): an amount only with a grouped number, a decimal or a scale
# word ("QR 1,250,000", "RO 2.5", "RM 12.5 million").
_SHORT_CODES = ("SR", "KD", "BD", "QR", "RO", "RM", "TL", "LE", "Re", "RS", "S.R", "K.D",
                "B.D", "Q.R", "R.O")
# Codes that are also a language and a rate of return ("PHP 8.2", "IRR 14.5"):
# an amount only with a grouped number or a scale word.
_RARE_CODES = ("PHP", "IRR")
_CODES = rf"(?:{_trie(_STRONG_CODES + _SHORT_CODES + _RARE_CODES)})"
_CODES_STRONG = rf"(?:{_trie(_STRONG_CODES)})"
# currency words, with the sub-units dividends and prices are quoted in...
_CUR_WORDS = (
    "dirham", "dirhams", "dollar", "dollars", "rupee", "rupees", "riyal", "riyals", "rial",
    "rials", "dinar", "dinars", "euros", "pound", "pounds", "pound sterling", "pounds sterling",
    "yen", "yuan", "renminbi", "franc", "francs", "ringgit", "ringgits", "baht", "lira", "liras",
    "lire", "rupiah", "rupiahs", "taka", "takas", "toman", "tomans", "rouble", "roubles", "ruble",
    "rubles", "naira", "nairas", "shilling", "shillings", "peso", "pesos", "reais", "kyat",
    "kyats", "fils", "paise", "paisa", "halala", "halalas", "baisa", "baisas", "baiza", "baizas",
    "pence", "cent", "cents", "piastre", "piastres", "piaster", "piasters", "kopeck", "kopecks",
    "kopek", "kopeks", "centavo", "centavos", "satang")
# ...and the ones that are also an ordinary word or a standard ("Euro 6
# norms", "won 3 tenders"), which ask what a short code asks
_SHORT_WORDS = ("euro", "won", "dong", "rand", "rands")
_WORDS = rf"(?i:{_trie(_CUR_WORDS + _SHORT_WORDS)})"
# the country before a currency word: "US Dollars", "Saudi Riyals"
_NATIONS = (
    "US", "U.S.", "UAE", "U.A.E.", "Saudi", "Qatari", "Omani", "Kuwaiti", "Bahraini", "Emirati",
    "Indian", "Pakistani", "Sri Lankan", "Nepalese", "Nepali", "Bangladeshi", "Egyptian",
    "Jordanian", "Iraqi", "Lebanese", "Moroccan", "Tunisian", "Algerian", "Libyan", "Iranian",
    "Turkish", "Malaysian", "Indonesian", "Singapore", "Hong Kong", "Australian", "Canadian",
    "New Zealand", "Swiss", "Japanese", "Chinese", "Korean", "South African", "Nigerian",
    "Kenyan", "Brunei", "New Taiwan", "Taiwan", "Philippine", "Vietnamese", "Thai", "Russian",
    "Brazilian", "Mexican")
_NATION = rf"(?i:{_trie(n.casefold() for n in _NATIONS)})[^\S\r\n]+"
_NATION_BEFORE = re.compile(rf"(?<!\w){_NATION}$")
_TIER = {**dict.fromkeys(_SHORT_CODES, "short"), **dict.fromkeys(_SHORT_WORDS, "short"),
         **dict.fromkeys(_RARE_CODES, "rare")}
# what a short code or word asks of its amount, and a rare one
_SHORT_OK = re.compile(rf"{_GROUPS}|\d+[.,]\d+|{_SCALE}")
_RARE_OK = re.compile(rf"{_GROUPS}|{_SCALE}")
_UNIT_WORD = (r"(?:['’]?000s?(?!\d)|(?i:mn|mln|mio|mrd|tsd|m|bn|b|k|millions?|billions?"
              r"|thousands?|crores?|crs?|lakhs?|lacs?|juta(?:an)?|ribu(?:an)?|miliar(?:an)?"
              r"|milyar|milyon|triệu|tỷ)(?!\w))")
_IN = rf"(?:(?i:in){_SP})"
_NUMWORD = _trie((
    "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven",
    "twelve", "thirteen", "fourteen", "fifteen", "sixteen", "seventeen", "eighteen", "nineteen",
    "twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety", "hundred", "a",
    "half", "quarter"))
_WORD_SCALE = r"(?:thousand|million|billion|trillion|crore|lakh|lac)s?(?:[^\S\r\n]+(?:crore|lakh)s?)?"
_WORD_GROUP = (rf"(?:{_NUMWORD})(?:(?:[^\S\r\n]+|[^\S\r\n]*-[^\S\r\n]*)(?:{_NUMWORD}|and|point|of)"
               rf"(?!\w)){{0,6}}{_SP}")
# words for a number and its scale, the scales chained ("two crore fifty
# lakh", "twelve point five million", "a quarter of a billion"), or ending in
# "hundred" ("Rupees Five Hundred Only"), which only a strong currency takes
_IN_WORDS = (rf"(?i:{_WORD_GROUP}(?:{_WORD_SCALE}(?:(?:[^\S\r\n]+|,[^\S\r\n]*)(?:and[^\S\r\n]+)?"
             rf"{_WORD_GROUP}{_WORD_SCALE}){{0,3}}|hundreds?))(?!\w)")
_SCALED_WORDS = re.compile(r"(?i:thousand|million|billion|trillion|crore|lakh|lac)")
_ONLY = r"(?:[^\S\r\n]+(?i:only)(?!\w))?"


def _accepts(tier: str | None, amount: str | None, words: str | None, unit: str | None) -> bool:
    """A strong currency takes any amount; a short or rare one only the
    forms that show it is money."""
    if tier is None:
        return True
    if words is not None:
        return bool(_SCALED_WORDS.search(words))
    if unit:
        return True
    return bool((_SHORT_OK if tier == "short" else _RARE_OK).search(amount or ""))


def _tier(match: re.Match) -> str | None:
    found = match.group("code") or match.group("word")
    return _TIER.get(found.casefold() if match.group("word") else found) if found else None


# 10a. a code or sign, then the amount in figures or words: "AED 12.5
# million", "INR Cr 1,234", "-₹12.3 crore", "QR 1,250,000", "USD two million"
_CODE_LED = re.compile(
    rf"(?=[-−–A-Z{re.escape(_SIGNS)}])(?:(?<![\w-])[-−–](?={_SYMBOL}))?"
    rf"(?:{_SYMBOL}|(?<![\w$])(?P<code>{_CODES})(?![^\W\d_])\.?){_SP}"
    rf"(?:(?P<amount>{_signed(_AMOUNT)}){_TAIL}"
    rf"|(?=[iImMbBkKtTcClL'’0])(?P<unit>{_IN}?{_UNIT_WORD}\.?{_SP})(?P<after_unit>{_signed(_AMOUNT)})"
    rf"{_TAIL}|(?=[aefhnoqstAEFHNOQST])(?P<words>{_IN_WORDS}){_ONLY})")


def _code_led(_text: str, match: re.Match) -> list[tuple[int, int]]:
    tier = _TIER.get(match.group("code") or "")
    amount = match.group("amount") or match.group("after_unit")
    if not _accepts(tier, amount, match.group("words"), match.group("unit")):
        return []
    return [(match.start(), match.end())]


# 10b. the amount, then the code, sign or currency word: "1.2 bn AED",
# "(12.3) AED mn", "12.5 million TL", "50 lakh rupees", "5 million US dollars".
# It reads the first character first, a digit or a bracket, and asks after.
_NUMBER_LED = re.compile(
    rf"[(\d](?<![\w.,][(\d])"
    rf"(?:(?<=\(){_SP}(?P<bracketed>(?>{_AMOUNT})){_SP}\)"
    rf"|(?<=\d)(?:(?P<rest>(?>{_AMOUNT_REST}))"
    rf"|{_NUMBER_REST}{_SP}{_SCALE_LOOSE}(?={_CODES_STRONG}(?!\w))))"
    rf"{_SP}(?=[^\W\d_]|[{re.escape(_SIGNS)}])"              # a letter or a sign, read once
    rf"(?:(?:{_SYMBOL}|(?P<code>{_CODES})(?!\w)\.?)(?:{_SP}{_SCALES})?"
    rf"|(?:{_NATION})?(?P<word>{_WORDS})(?!\w))")


def _number_led(_text: str, match: re.Match) -> list[tuple[int, int]]:
    amount = match.group("bracketed")
    if amount is None and match.group("rest") is not None:
        amount = _text[match.start():match.end("rest")]
    if not _accepts(_tier(match), amount, None, None):
        return []
    return [(match.start(), match.end())]


# 10c. a currency word, then the amount in figures or words: "Rupees
# 5,00,000", "Rupees Five Crore Only", "US Dollars Two Million"; the country
# before the word goes with it
_WORD_LED = re.compile(
    rf"(?<!\w)(?=[A-Za-z])(?P<word>{_WORDS})(?!\w){_SP}"
    rf"(?:(?P<amount>{_signed(_AMOUNT)}){_TAIL}|(?=[aefhnoqstAEFHNOQST])(?P<words>{_IN_WORDS}){_ONLY})")


def _word_led(text: str, match: re.Match) -> list[tuple[int, int]]:
    tier = _TIER.get(match.group("word").casefold())
    if not _accepts(tier, match.group("amount"), match.group("words"), None):
        return []
    start = match.start()
    nation = _NATION_BEFORE.search(text, max(0, start - 24), start)
    return [(nation.start() if nation else start, match.end())]


# 10d. an amount in words, then its currency word or code: "five crore
# rupees", "two million US dollars", "five million AED"
_WORDS_LED = re.compile(
    rf"(?<!\w)(?=[aefhnoqstAEFHNOQST])(?P<words>{_IN_WORDS}){_SP}"
    rf"(?:(?:{_NATION})?(?P<word>{_WORDS})|(?P<code>{_CODES}))(?!\w)")


def _words_led(_text: str, match: re.Match) -> list[tuple[int, int]]:
    if not _accepts(_tier(match), None, match.group("words"), None):
        return []
    return [(match.start(), match.end())]


# 10e. a header that names the currency, in brackets or as a code and a unit,
# then the figures after it: on its line, one figure with the header; in the
# cells of a table row, one figure per cell, the header and the bars kept
_HEAD_LEAD = r"(?i:(?:all[^\S\r\n]+)?(?:amounts?|amt|figures|values?)\.?[^\S\r\n]+)"
_CELL_VALUE = (rf"(?:\({_SP}[-−–]?{_SP}{_NUMBER}{_SP}\)|[-−–]?{_SP}{_NUMBER})"
               rf"(?:{_SP}{_SCALES})?")
_HEADER = re.compile(
    rf"(?:\({_SP}{_HEAD_LEAD}?{_IN}?(?:{_SYMBOL}|(?P<code>{_CODES}))(?![^\W\d_])\.?{_SP}{_IN}?"
    rf"(?:(?P<unit>{_UNIT_WORD})\.?{_SP})?\)"
    rf"|(?<![\w$])(?P<bare>{_CODES})(?![^\W\d_])\.?{_SP}{_IN}?{_UNIT_WORD}\.?(?=[^\S\r\n]*\|))"
    rf"(?P<inline>{_SP}[:=]?{_SP}{_CELL_VALUE}(?:{_SP}[,;/]{_SP}{_CELL_VALUE}){{0,20}})?"
    rf"(?P<cells>(?:{_SP}\|[^|\r\n]{{0,80}}){{1,40}})?")
_BAR_CELL = re.compile(r"\|([^|\r\n]*)")
_CELL = re.compile(rf"{_CELL_VALUE}{_SP}{_TAIL}")


def _header(_text: str, match: re.Match) -> list[tuple[int, int]]:
    if match.group("code") and _TIER.get(match.group("code")) and not match.group("unit"):
        return []                  # "(RO) 2" names a plant, not an amount
    out = []
    if match.group("inline"):
        out.append((match.start(), match.end("inline")))
    if match.group("cells"):
        base = match.start("cells")
        for cell in _BAR_CELL.finditer(match.group("cells")):
            body = cell.group(1)
            value = body.strip()
            if value and _CELL.fullmatch(value):
                start = base + cell.start(1) + len(body) - len(body.lstrip())
                out.append((start, start + len(value)))
    return out


# a number with "%" or "per cent" after it is a rate, not an amount
_RATE = re.compile(r"[^\S\r\n]*(?:%|(?i:per[^\S\r\n]*cent|percent|pc)(?!\w))")


class _Amount(_Ruled):
    """An amount's pattern: a span with a rate after it is dropped."""

    def finditer(self, text: str, pos: int = 0, endpos: int | None = None):
        for span in super().finditer(text, pos, endpos):
            if not _RATE.match(text, span.end()):
                yield span


_AMOUNTS = (_Amount(_CODE_LED, _code_led), _Amount(_NUMBER_LED, _number_led),
            _Amount(_WORD_LED, _word_led), _Amount(_WORDS_LED, _words_led),
            _Amount(_HEADER, _header))

# patterns 4 to 10, by priority, after the kinds of name handled apart: each a
# compiled pattern or a _Ruled one, with finditer() yielding .start() and .end()
_PATTERNS: list[tuple[int, str, object]] = [
    (4, "identifier", _Needs(_EMAIL, "@")),
    *[(5, "identifier", p) for p in _PHONES],
    (6, "identifier", _IBAN),
    (7, "identifier", _EMIRATES_ID),
    *[(7, "identifier", p) for p in _IDENTIFIERS],
    *[(8, "identifier", p) for p in _LOG_PATTERNS],
    (9, "identifier", _DIGITS),
    *[(10, "figure", p) for p in _AMOUNTS],
]

# The first pass runs every pattern over the whole text. A later pass runs the
# names learnt so far over the whole text, and every pattern only around a new
# placeholder that touches a word, since that is the only place where taking a
# span out lets another match in. Passes repeat until nothing more is found,
# bounded; that is what makes screening screened text find nothing.
_MAX_PASSES = 16
_WINDOW = 300

_WORD = re.compile(r"\w+")
# an index of up to this many first words is found by one regex over them
_SPARSE = 256


# ============================================================ the vocabulary
# A word is ordinary when it is an everyday, business, sector, role, title or
# place word, a period ("FY25", "Q3", "2024-25"), a finance acronym, a number
# or a single letter. A company's name needs a word that is not; a person's
# name is measured against the business words only, since surnames are often
# everyday English words.
_PARTICLES = frozenset({"al", "el", "dar", "bin", "bint", "ibn", "abu", "umm", "om", "ul",
                        "ud", "de", "da", "di", "du", "del", "della", "der", "den", "la", "le",
                        "van", "von", "sai", "jai", "st", "non", "pre", "post", "sub", "multi",
                        "inter", "intra", "semi", "anti", "cross", "micro", "macro", "mini",
                        "mega", "ultra", "self", "re", "un", "co", "ex", "e"})
# institutions, legal-structure descriptors and the words of a legal form
# ("Sendirian", "Kabushiki", "LLLP") are never a name's distinctive word
_SUFFIX_VOCAB = frozenset(w.strip("()[]'’\".,;:").casefold()
                          for sfx in _ALL_SUFFIXES for w in sfx.split())
_ORDINARY_WORDS = (COMMON_WORDS | _PARTICLES | _HONORIFIC_WORDS | PLACE_NOUNS | INSTITUTIONS
                   | DESCRIPTORS | _SUFFIX_VOCAB)
_PERSON_WORDS = (BUSINESS | ROLE_WORDS | TITLE_WORDS | LEAD_WORDS | _HONORIFIC_WORDS
                 | frozenset(w.casefold() for w in (*ARTICLES, *_FUNC))
                 | (COMMON_WORDS - GENERAL))
_PERIOD = re.compile(r"(?i)^(?:(?:FY|CY|Q[1-4]|H[12]|[1-4]Q|[12]H|[1-9]M)(?:FY)?['’]?\d{0,4}"
                     r"(?:[-/–]\d{2,4})?|YTD|MTD|TTM|LTM|\d{4}(?:[-/–]\d{2,4})?)$")
_ENDINGS = (("ies", "y"), ("es", ""), ("s", ""), ("ed", ""), ("ed", "e"), ("ing", ""),
            ("ing", "e"), ("ers", ""), ("ers", "e"), ("er", ""), ("er", "e"), ("ly", ""),
            ("al", ""), ("ally", ""), ("ment", ""), ("ion", "e"), ("ion", ""), ("ive", "e"))
_SPLIT = re.compile(r"[-–’'./&]")
_INITIALS_ONLY = re.compile(rf"^(?:[{_UPPER}]\.)+$")


_PREFIXES = ("re", "un", "non", "pre", "post", "sub", "co", "over", "under", "inter", "multi",
             "semi", "mis", "dis", "out", "self", "cross", "counter", "mid", "anti", "de")


# the endings by their last letter and the prefixes by their first, so a word
# is tried only against those it can carry
_ENDINGS_BY_LAST: dict[str, tuple] = {}
for _end, _rep in _ENDINGS:
    _ENDINGS_BY_LAST[_end[-1]] = _ENDINGS_BY_LAST.get(_end[-1], ()) + ((_end, _rep),)
_PREFIXES_BY_FIRST: dict[str, tuple] = {}
for _pre in _PREFIXES:
    _PREFIXES_BY_FIRST[_pre[0]] = _PREFIXES_BY_FIRST.get(_pre[0], ()) + (_pre,)
del _end, _rep, _pre


@functools.lru_cache(maxsize=1 << 16)
def _known_word(word: str, person: bool, prefixed: bool = True) -> bool:
    vocab = _PERSON_WORDS if person else _ORDINARY_WORDS
    if word in vocab or any(word.endswith(end) and len(word) - len(end) >= 3
                            and word[:-len(end)] + rep in vocab
                            for end, rep in _ENDINGS_BY_LAST.get(word[-1:], ())):
        return True
    # "Reconstruction", "Unsold", "Overleveraged": a prefix before an ordinary word
    return prefixed and any(word.startswith(pre) and len(word) - len(pre) >= 4
                            and _known_word(word[len(pre):], person, False)
                            for pre in _PREFIXES_BY_FIRST.get(word[:1], ()))


def _plain(token: str) -> str:
    word = token.strip("()[]{}'’\"“”.,;:!?*|")
    for tail in ("'s", "’s"):
        if word.endswith(tail):
            word = word[:-2]
    return word


@functools.lru_cache(maxsize=1 << 16)
def _ordinary(token: str, person: bool = False) -> bool:
    """True for a word that by itself cannot make a phrase a name."""
    word = _plain(token)
    bare = token.strip("()[]{}\"“”,;:!?*|")
    if person and (_INITIALS_ONLY.match(bare) or len(bare) == 1 and bare.isupper()):
        return False   # initials are part of a person's name
    if len(word) < 2 or any(ch.isdigit() for ch in word) or _PERIOD.match(word):
        return True
    if word.isupper() and word in ACRONYMS:
        return True
    if _known_word(word.casefold(), person):
        return True
    parts = [p for p in _SPLIT.split(word) if p]
    return len(parts) > 1 and all(_ordinary(p, person) for p in parts)


def _distinctive(token: str) -> bool:
    """A word that makes the phrase it stands in a name: "Contoso", "eContoso"."""
    word = _plain(token)
    if len(word) > 2 and word[0].islower() and word[1].isupper():
        return not _ordinary(word[1:])
    return bool(word) and word[0].isupper() and not _ordinary(word)


def _person_word(token: str) -> bool:
    """A word that can be part of a person's name after an honorific."""
    return not _ordinary(token, person=True)


def _ordinary_phrase(words) -> bool:
    return all(_ordinary(w) for w in words)


# ============================================================ listed and known
def _gap_key(gap: str) -> str:
    """What lies between two words, any run of whitespace or a hyphen being
    alike, and a curly apostrophe the same as a straight one."""
    return "".join(gap.split()).replace("-", "").replace("’", "'").replace("‘", "'")


def _words(name: str) -> tuple[tuple[str, ...], tuple[str, ...]]:
    found = list(_WORD.finditer(name))
    words = tuple(m.group() for m in found)
    gaps = tuple(_gap_key(name[a.end():b.start()]) for a, b in zip(found, found[1:]))
    return words, gaps


def _tokens(text: str) -> list[tuple[int, int, str]]:
    return [(m.start(), m.end(), m.group()) for m in _WORD.finditer(text)]


class NameIndex:
    """The names one job screens for (spec §4.2), built once per job.

    `listed` are the names given for this upload and, for a memo, every party
    of its case: they match ignoring case. `known` are every party and every
    borrower on the platform: a name of two or more words matches ignoring
    case, a name of one word only in its own capitalisation or in capitals.
    `learnt` are the names the screen found in the text itself: each matches
    in its own capitalisation or in capitals. Names shorter than four
    characters are skipped, because they would match ordinary words, except a
    listed or learnt one of two or three capital letters ("CSL"), which matches
    exactly, as a whole word. A hyphen in a name may be a space or nothing in
    the text, and an apostrophe either kind.

    A word trie, not one alternation regex over every name: from each word
    of the text, the names are followed word by word, so many names that share
    a first word ("The ...", "Al ...") cost one dictionary step each, and the
    text's words are scanned once.
    """

    def __init__(self, listed: Iterable[str], known: Iterable[str],
                 learnt: Iterable[str] = ()):
        self._root: dict = {}
        self._seen: set = set()
        self._regex: tuple | None = None
        self._firsts: set = set()
        for name in listed or ():
            self._add(name, listed=True)
        for name in known or ():
            self._add(name, listed=False)
        self.add(learnt or ())

    def add(self, learnt: Iterable[str]) -> None:
        """Add names the screen learnt."""
        for name in learnt:
            self._add(name, listed=False, learnt=True)

    def _add(self, name: object, *, listed: bool, learnt: bool = False) -> None:
        name = " ".join(str(name or "").split())
        short = name.isalpha() and name.isupper() and 2 <= len(name) <= 3
        if len(name) < 4 and not (short and (listed or learnt)):
            return
        forms = [name] + ([name.replace("-", "")] if "-" in name else [])
        for form in forms:
            words, gaps = _words(form)
            if not words:
                continue
            self._put(words, gaps, exact=learnt or short or (not listed and len(words) == 1))
        if learnt or short:
            return
        # a name ending in a legal suffix lists its stem when that has two words
        # or more; a known name's stem only in the name's own capitalisation
        found = _ENDS_IN_SUFFIX.search(name)
        stem = name[:found.start()].strip(" ,") if found else ""
        if len(stem.split()) >= 2 and len(stem) >= 4:
            stem_words, stem_gaps = _words(stem)
            if stem_words:
                self._put(stem_words, stem_gaps, exact=not listed)

    def _put(self, words, gaps, exact: bool) -> None:
        key = (words if exact else tuple(w.casefold() for w in words), gaps, exact)
        if key in self._seen:
            return
        self._seen.add(key)
        self._firsts.update((words[0], words[0].casefold()))
        node = self._root.setdefault(words[0].casefold(), {})
        for word, gap in zip(words[1:], gaps):
            node = node.setdefault((gap, word.casefold()), {})
        node.setdefault("", []).append((words, exact))

    def __bool__(self) -> bool:
        return bool(self._root)

    def find(self, text: str, tokens=None) -> list[tuple[int, int]]:
        """(start, end) of each name, the longest at each word it starts on."""
        if not self._root:
            return []
        if tokens is None and len(self._root) <= _SPARSE:
            return self._find_sparse(text)
        return self._walk(text, _tokens(text) if tokens is None else tokens)

    def _find_sparse(self, text: str) -> list[tuple[int, int]]:
        # one regex over the first words, then from each hit the next word
        # for as long as a name goes on
        if self._regex is None or self._regex[0] != len(self._root):
            self._regex = (len(self._root), re.compile(
                rf"(?<!\w)(?:{_trie(self._firsts)})(?!\w)", re.IGNORECASE))
        out: list[tuple[int, int]] = []
        for hit in self._regex[1].finditer(text):
            node = self._root.get(hit.group().casefold())
            if node is None:
                continue
            tokens = [(hit.start(), hit.end(), hit.group())]
            path = [node]
            while len(node) > ("" in node):
                after = _WORD.search(text, tokens[-1][1])
                if after is None:
                    break
                node = node.get((_gap_key(text[tokens[-1][1]:after.start()]),
                                 after.group().casefold()))
                if node is None:
                    break
                tokens.append((after.start(), after.end(), after.group()))
                path.append(node)
            for k in range(len(path) - 1, -1, -1):
                if any(not exact or _exact(tokens, 0, words)
                       for words, exact in path[k].get("", ())):
                    out.append((tokens[0][0], tokens[k][1]))
                    break
        return out

    def _walk(self, text: str, tokens) -> list[tuple[int, int]]:
        out: list[tuple[int, int]] = []
        count = len(tokens)
        for i, (start, _end, token) in enumerate(tokens):
            node = self._root.get(token.casefold())
            if node is None:
                continue
            path, k = [(node, i)], i
            while k + 1 < count:
                child = node.get((_gap_key(text[tokens[k][1]:tokens[k + 1][0]]),
                                  tokens[k + 1][2].casefold()))
                if child is None:
                    break
                node, k = child, k + 1
                path.append((node, k))
            for node, k in reversed(path):
                if any(not exact or _exact(tokens, i, words) for words, exact in node.get("", ())):
                    out.append((start, tokens[k][1]))
                    break
        return out


def _exact(tokens, i, words) -> bool:
    return all(tokens[i + k][2] in (word, word.upper()) for k, word in enumerate(words))


# =================================================================== rules
def _bare(token: str) -> str:
    return token.strip("()[]{}'’\".,;:")


@functools.lru_cache(maxsize=1 << 12)
def _weak(suffix: str | None) -> bool:
    return " ".join((suffix or "").split()).casefold() in _WEAK_KEYS


# the words of the unambiguous legal forms: "Pvt", "Sdn", "Pte", "FZ", "Private"
_FORM_WORDS = frozenset(_bare(w).casefold() for sfx in _ALL_SUFFIXES if not _weak(sfx)
                        for w in sfx.split())
# ...and the abbreviations of a legal form among the everyday suffixes: "German
# GmbH & Co. KG structures" name a kind of company too
_KIND_FORMS = _FORM_WORDS | frozenset(_bare(w).casefold() for w in (
    "Co.", "AG", "SA", "S.A.", "SE", "AB", "KG", "BV", "NV", "LP", "L.P.", "SAE", "PCL", "PLT"))
# an exchange, a regulator or a place before a hyphen: "NSE-listed", "DIFC-registered"
_LISTED = re.compile(r"(?i)^[\w.&'’]+-(?:listed|registered|incorporated|based|licensed"
                     r"|licenced|regulated|domiciled|headquartered)$")
_PHRASE_WORDS = max((len(p.split()) for p in PLACE_PHRASES), default=1)
_PHRASE_FIRSTS = frozenset(p.split()[0] for p in PLACE_PHRASES)


def _place_at(words, k: int) -> int:
    """How many words from `k` name one place: a place phrase ("Jebel Ali",
    "Ras Al Khaimah"), longest first, or a one-word place; 0 when none does.
    A place of several words counts as one place."""
    first = _bare(words[k]).casefold()
    if first in _PHRASE_FIRSTS:
        for n in range(min(_PHRASE_WORDS, len(words) - k), 1, -1):
            if " ".join(_bare(w).casefold() for w in words[k:k + n]) in PLACE_PHRASES:
                return n
    return 1 if first in PLACES else 0


def _place_run(words) -> int:
    """How many of the leading words are places, with an "Al" or "El" that
    joins two of them ("Ras Al Khaimah" when that is no phrase on the list)."""
    k = 0
    while k < len(words):
        n = _place_at(words, k)
        if n:
            k += n
        elif k and _bare(words[k]).casefold() in {"al", "el"} and k + 1 < len(words) \
                and _place_at(words, k + 1):
            k += 1
        else:
            break
    return k


def _in_places(words) -> set[int]:
    """The positions of the words that stand inside a place of several words:
    the "Ali" of "Jebel Ali" is no name word there."""
    out: set[int] = set()
    k = 0
    while PLACE_PHRASES and k < len(words):
        n = _place_at(words, k)
        if n > 1:
            out.update(range(k, k + n))
        k += max(n, 1)
    return out


def _kind_word(names, k: int) -> int:
    """How many words from `k` say where or what kind a company is, not
    which: a place, an institution (a regulator, an exchange, a free zone), a
    legal-structure descriptor ("Mainland", "Free Zone", "Single-Owner") or
    "<X>-listed"."""
    n = _place_at(names, k)
    if n:
        return n
    key = names[k].casefold()
    return int(key in INSTITUTIONS or key in DESCRIPTORS or bool(_LISTED.match(names[k])))


def _kind_of_company(names: list[str]) -> bool:
    """Up to four places, institutions or descriptors, then only the words of
    a legal form: "a UAE LLC", "an Indian Pvt Ltd company", "a Mainland LLC",
    "a Jebel Ali FZE", "an ADGM Ltd company", "German GmbH & Co. KG" name a
    kind of company, not one company. "Dubai Holding LLC" and "Contoso
    Mainland LLC" are names."""
    k = units = 0
    while k < len(names):
        n = _kind_word(names, k)
        if n:
            k, units = k + n, units + 1
        elif names[k].casefold() in {"al", "el"}:
            k += 1
        else:
            break
    return units <= 4 and all(n.casefold() in _KIND_FORMS for n in names[k:])


_WORD_AFTER = re.compile(rf"[^\S\r\n]+(?P<w>[{_UPPER}][\w'’-]*|\[)")
_AMP = re.compile(r"&|\band\b")


def _heading_after(text: str, end: int) -> bool:
    """A capitalised word that is no suffix follows: "& Group Structure". A
    placeholder counts as one, so the answer is the same before and after the
    words that follow are taken out."""
    rest = _WORD_AFTER.match(text, end, end + 80)
    return bool(rest) and not _ENDS_IN_SUFFIX.search(" " + rest.group("w"))


_KIND, _HEADING, _HEADED = "kind", 1, "heading"


@functools.lru_cache(maxsize=1 << 15)
def _head_rule(tokens: tuple, suffixes: tuple, amp_before_suffix: bool):
    """What a suffix match holds, read from its words alone, so a run of the
    same words is decided once: None when it is no name, _KIND when it names
    a kind of company, or the index of the name's first token and the check
    the text around it must still pass."""
    words = [(k, tok) for k, tok in enumerate(tokens) if tok not in _JOINERS]
    # "and" joins the words of one name only before "Sons", "Associates" and
    # the like, or between two distinctive words ("Contoso and Northwind Pvt
    # Ltd"); otherwise the name starts after it ("Sales and Marketing Ltd")
    cut = None
    for k, tok in enumerate(tokens):
        if tok == "and" and not (k + 1 < len(tokens) and _AND_JOIN_WORD.match(tokens[k + 1])) \
                and not (k and k + 1 < len(tokens) and _distinctive(tokens[k - 1])
                         and _distinctive(tokens[k + 1])):
            cut = k
    if cut is not None:
        words = [(k, tok) for k, tok in words if k > cut]
    # after a person's honorific, the company starts after the joining word:
    # "Mr Test Person of Northwind Example LLC"
    if words and _bare(words[0][1]).casefold() in _HONORIFIC_WORDS:
        cut = max((k for k, tok in enumerate(tokens) if tok in _JOINERS), default=None)
        if cut is not None:
            words = [(k, tok) for k, tok in words if k > cut]
    # a sentence ends inside the words, or just before the suffix: "European
    # OEMs. Technical Textiles need ...", "licensed by the KHDA. Trust deeds"
    first_suffix = suffixes[0].split()[0] if suffixes and suffixes[0].split() else ""
    for i in range(len(words) - 1, -1, -1):
        after = words[i + 1][1] if i + 1 < len(words) else first_suffix
        if _ends_sentence(words[i][1], after):
            words = words[i + 1:]
            break
    if not words:
        return None
    # in capitals, a name starts after the last word that cannot be in one
    alpha = [tok for _k, tok in words if any(c.isalpha() for c in tok)]
    if len(alpha) > 1 and all(tok.isupper() for tok in alpha):
        last = max((i for i, (_k, tok) in enumerate(words) if _bare(tok) in _FUNCTION_UPPER),
                   default=-1)
        words = words[last + 1:]
    # a leading article, role or opening word stays, outside the placeholder
    lead = 0
    while lead < len(words) - 1 and (_bare(words[lead][1]) in ARTICLES
                                      or _bare(words[lead][1]).casefold() in ROLE_WORDS
                                      or _bare(words[lead][1]).casefold() in LEAD_WORDS
                                      or _bare(words[lead][1]).upper() in _FUNCTION_UPPER
                                      and _bare(words[lead][1]).isupper()):
        lead += 1
    words = words[lead:]
    names = [_bare(tok) for _k, tok in words]
    if not names or all(n in ARTICLES or n.casefold() in ROLE_WORDS
                        or n.casefold() in LEAD_WORDS
                        or n.casefold() in {a.casefold() for a in ARTICLES}
                        for n in names):
        return None  # "The Group", "the Promoter Group", "a Holding Company"
    if _kind_of_company(names):
        return _KIND  # "a UAE LLC", "a Mainland LLC", "an Indian Pvt Ltd company"
    check = 0
    if all(_weak(s) for s in suffixes):
        # an everyday suffix word needs a distinctive word before it, outside
        # a place's own words ("Jebel Ali Trust"); a place and words of the
        # vocabulary are no name ("the Mumbai Port Trust", FIX4 item 1)
        places = _in_places(names)
        if not any(_distinctive(n) for i, n in enumerate(names) if i not in places):
            return None  # "The Working Group", "A Housing Finance Company", "FY25 Est."
        if amp_before_suffix:
            check = _HEADING  # "&" or "and" before it: a heading if a capital follows
    return words[0][0], check


def _legal_span(text: str, match, lines: _Lines | None = None):
    """The name a suffix match holds as (start, end); None when it is no name;
    _KIND when it names a kind of company, so no word of it is one; _HEADED
    when it is no name because a capital follows its "& Group" (a heading).
    `lines` reads the lines of the whole text when `text` is a window of it."""
    base, head = match.start("head"), match.group("head")
    suffixes = tuple(match.group(g) for g in ("s1", "s2", "s3", "c1") if match.group(g))
    amp = bool(match.group("s1") and not (match.group("s2") or match.group("s3"))
               and _AMP.search(match.group("j1") or ""))
    suffix_at = match.start("s1") if match.group("s1") is not None else match.start("c1")
    found = None   # (position, token) of each head token, read only when needed
    if _LINE_BREAK.search(text, match.start(), suffix_at):
        found = [(base + m.start(), m.group()) for m in _TOKEN.finditer(head)]
        found = _line_cut(text, found, suffix_at, lines)
        if not found:
            return None   # "licensed by the KHDA." then "Trust deeds ..."
        tokens = tuple(tok for _p, tok in found)
    else:
        tokens = tuple(_TOKEN.findall(head))
    rule = _head_rule(tokens, suffixes, amp)
    if rule is None or rule == _KIND:
        return rule
    first, check = rule
    if check == _HEADING and _heading_after(text, match.end()):
        return _HEADED  # "Borrower Profile & Group Structure"
    if found is None:
        found = [(base + m.start(), m.group()) for m in _TOKEN.finditer(head)]
    return found[first][0], match.end()


_SFX_END_RE = re.compile(_SFX_END)
_NEXT_WORD = re.compile(r"\S+\s*")
# where a legal name may end: a suffix standing as a word of its own
_SUFFIX_AT = re.compile(rf"(?<![\w'’&-])(?:{_SUFFIX}){_SFX_END}")
# A name the suffix rule takes has at most 42 words before its last suffix
# (seven parts of up to five words, the words that join them, a first
# suffix of up to three words): it is looked for this many words back, and
# no further back than a word that can be no part of one (a lower-case
# word that joins nothing, a quote, a dash). A name may start inside that
# word ("“Contoso") only when it holds a capital.
_BACK = 48
_IN_NAME = re.compile(rf"[a-z]?[{_UPPER}]|\(|\[|\{{|\d+$|\)$|\]$|\}}$"
                      r"|(?:&|\+|and|of|for|al|el|de|du|da|di|del|ve|et|und)$")
_SUFFIX_WORDS = frozenset(w for sfx in _ALL_SUFFIXES for w in sfx.split())
# an acronym with its full stop ("OEMs.", "KHDA."), which may end a sentence,
# unless it is a legal form, a firm's prefix or an honorific ("LTD.", "PT.", "DR.").
# An acronym of the vocabulary in capitals may end one though an honorific is
# spelt the same in another case: "invoked SDR." ("Sdr."), "made of MS." ("Ms").
# "CA." is an honorific as written ("CA Test Person"), so it ends none.
_SENTENCE_END = re.compile(rf"[{_UPPER}]{{2,}}s?\.")
_FORM_WORDS = frozenset(w.casefold().rstrip(".") for w in _SUFFIX_WORDS) | {"pt", "cv", "ud"}
_NOT_SENTENCE_END = _FORM_WORDS | _HONORIFIC_WORDS
_WRITTEN_HONORIFICS = frozenset(h.rstrip(".") for h in _HONORIFICS + _HONORIFICS_DOTTED
                                + _AMBIGUOUS + _AMBIGUOUS_DOTTED)


def _no_sentence_end(word: str) -> bool:
    """Whether a full stop after `word` (without it) ends no sentence."""
    key = word.casefold()
    return key in _FORM_WORDS or key in _HONORIFIC_WORDS and not (
        word.isupper() and word in ACRONYMS and word not in _WRITTEN_HONORIFICS)
# a word in title case with its full stop ("India."), which may end one too
_TITLE_STOP = re.compile(rf"[{_UPPER}][a-z]+\.")
# a markdown heading, a line of its own; a line break
_HEADING_LINE = re.compile(r"[ \t]{0,3}#{1,6}(?=[ \t\r\n]|$)")
_LINE_BREAK = re.compile(r"[\r\n]")


def _ends_sentence(token: str, after: str) -> bool:
    """Whether a full stop on a line ends a sentence before `after`, a word
    in title case: after an acronym (a finance or sector one, or one that is
    no word of the vocabulary) or a place ("European OEMs. Technical
    Textiles", "approved by SEBI. Contoso", "in India. Tertiary Healthcare").
    It is no abbreviation inside a name, as "Inds.", "ENGG." or "Ltd." is."""
    if not token.endswith(".") or not (after[:1].isupper() and after[1:2].islower()) \
            or _no_sentence_end(token[:-1]):
        return False
    if _SENTENCE_END.fullmatch(token):
        return token[:-1].rstrip("s") in ACRONYMS or not _ordinary(token)
    return bool(_TITLE_STOP.fullmatch(token)) and token[:-1].casefold() in PLACES


def _ends_line(token: str, after: str) -> bool:
    """Whether a word with a full stop that ends a line ends its sentence
    before `after`, the capital that opens the next line: any word does but
    a legal form, a firm's prefix, an honorific, an initial or an
    abbreviation that names carry ("Pvt.", "PT.", "Dr.", "R.K.", "Engg.")."""
    word = token[:-1].strip("()[]{}\"'“”‘’")
    return (token.endswith(".") and after[:1].isupper() and len(word) > 1 and "." not in word
            and not _no_sentence_end(word)
            and word.casefold() not in NAME_ABBREVIATIONS)


def _line_cut(text: str, found: list, suffix_at: int, lines: _Lines | None) -> list:
    """The head tokens a name keeps once its lines are read. A name may wrap
    onto the next line of a paragraph, but it runs on out of no heading, a
    line of its own ("## Pharma & Healthcare" then "UK plc borrowers ..."),
    and past no full stop that ends a line and its sentence ("licensed by
    the KHDA." then "Trust deeds ..."): it starts after the last such break."""
    lines = _Lines(text) if lines is None else lines
    cut = 0
    for k, (position, token) in enumerate(found):
        last = k + 1 == len(found)
        upto = suffix_at if last else found[k + 1][0]
        if not _LINE_BREAK.search(text, position + len(token), upto):
            continue
        after = _NEXT_WORD.match(text, upto).group().strip() if last else found[k + 1][1]
        if lines.heading(position) or lines.heading(upto) or _ends_line(token, after):
            cut = k + 1
    return found[cut:]


_CAPITAL = re.compile(rf"[{_UPPER}]")
_SPACE = re.compile(r"\s")


def _legal(text: str, low: int = 0, high: int | None = None,
           lines: _Lines | None = None) -> list[tuple[int, int]]:
    """Each name a legal suffix ends, looked for only in the stretch of text
    before each suffix, so text with few suffixes costs little."""
    high = len(text) if high is None else high
    windows: list[list[int]] = []
    ends: list[int] = []
    starts: list[int] | None = None
    for hit in _SUFFIX_AT.finditer(text, low, high):
        if starts is None:
            words = list(_NONSPACE.finditer(text, low, high))
            starts = [m.start() for m in words]
        # where each word of the suffix ends: a shorter name may end there
        if _SPACE.search(hit.group()):
            ends += [hit.start() + m.end() for m in _NONSPACE.finditer(hit.group())]
        else:
            ends.append(hit.end())
        here = bisect.bisect_right(starts, hit.start()) - 1
        at, first = here, max(here - _BACK, 0)
        # no further back than the window before, which this one then joins:
        # a run of suffix words costs one step per word, not _BACK
        before = windows[-1][1] if windows else -1
        while at > first and starts[at] > before:
            word = words[at - 1].group()
            if _IN_NAME.match(word) or word.rstrip(",") in _SUFFIX_WORDS:
                at -= 1
                continue
            if _CAPITAL.search(word):
                at -= 1
            break
        if at >= here and not _SPACE.search(hit.group()):
            continue   # no word before the suffix can be part of a name
        start, strong = starts[at], not _weak(hit.group())
        if windows and start <= windows[-1][1]:
            windows[-1][1] = hit.end()
            windows[-1][2] = windows[-1][2] or strong
        else:
            windows.append([start, hit.end(), strong])
    out: list[tuple[int, int]] = []
    for start, end, strong in windows:
        heads = _NONSPACE.findall(text, start, end)[:-1]
        if all(_no_name_word(word) or _form_word(word) for word in heads):
            continue   # "the Holding Company", "Other Group Companies", "Sdn Bhd Pte Ltd"
        if not strong and not any(_maybe_distinctive(word) for word in heads):
            continue   # only everyday suffixes after only everyday words
        out += _legal_scan(text, start, end, ends, lines)
    return out


_NO_NAME = frozenset(a.casefold() for a in ARTICLES) | ROLE_WORDS | LEAD_WORDS


# where in a word a name may start: "Contoso", "eContoso", the "Contoso" of "‘Contoso"
_HEAD_START = re.compile(rf"(?<![\w'’&-])(?<!\w\.)(?:[a-z](?=[{_UPPER}]))?[{_UPPER}]")


def _bracketed(word: str) -> bool:
    return any(bracket in word for bracket in "()[]{}")


def _maybe_distinctive(word: str) -> bool:
    """Whether a name that starts anywhere in this word may start with a
    distinctive word."""
    return _bracketed(word) or any(
        _distinctive(word[m.start():]) for m in _HEAD_START.finditer(word))


def _no_name_word(word: str) -> bool:
    """A word the suffix rule never counts as part of a name by itself."""
    return word in _JOINERS or not _bracketed(word) and _bare(word).casefold() in _NO_NAME


def _form_word(word: str) -> bool:
    """A word of a legal form ("Sdn", "Pte", "W.L.L.", "(Pvt)", "Co."), which no
    name starts with."""
    return "[" not in word and _bare(word).casefold() in _KIND_FORMS


def _legal_scan(text: str, low: int, high: int, ends: list[int],
                lines: _Lines | None = None) -> list[tuple[int, int]]:
    """Each name a legal suffix ends between `low` and `high`. When the
    longest match at a word is no name, a shorter one there may be ("Col.
    Pvt." before "... Working Group"): it is tried only where a word of a
    suffix ends (`ends`, ascending). When words before a name are cut off,
    they may hold one. A match a capital made a heading ("& Group
    Structure") is remembered by where it ends: a shorter match from a later
    word that ends there is not tried, since the same capital follows it
    (V5-2), so a chain of headings costs one try per word."""
    out = []
    position = low
    headings: set[int] = set()
    while match := _LEGAL.search(text, position, high):
        if high < len(text) and not _SFX_END_RE.match(text, match.end()):
            position = _NEXT_WORD.match(text, match.start()).end()
            continue
        start, span = match.start(), None
        if not _form_word(_NEXT_WORD.match(text, start).group().strip()):
            span, decided = _legal_span(text, match, lines), match
            if span is _HEADED:
                headings.add(match.end())
                span = None
            if span is None:
                top = bisect.bisect_left(ends, match.end())
                for end in reversed(ends[bisect.bisect_right(ends, start):top]):
                    if end in headings:
                        continue
                    shorter = _LEGAL.match(text, start, end)
                    if shorter is None or shorter.end() != end \
                            or not _SFX_END_RE.match(text, end):
                        continue
                    span, decided = _legal_span(text, shorter, lines), shorter
                    if span is _HEADED:
                        headings.add(end)
                        span = None
                    elif span is not None:
                        break
            if span == _KIND:
                # a kind of company: none of its words starts a name ("A Jebel Ali FZE")
                position = decided.end()
                continue
        if span is None:
            position = _NEXT_WORD.match(text, start).end()
            continue
        if span[0] > start:
            out += _legal(text, start, span[0], lines)
        out.append(span)
        position = span[1]
    return out


@functools.lru_cache(maxsize=1 << 12)
def _strong_honorific(prefix: str) -> bool:
    """Whether any honorific in "Lt. Col.", "HRH Prince", "Dato' Sri" is
    unambiguous. One that is also an abbreviation is so only with its full
    stop: "Ir." but not "Ir", "MR." but not "MR" in a capitals line. In
    capitals, one that is an acronym of the vocabulary is ambiguous ("TMT"
    for the bars, "Tmt" for Thirumathi): "## TMT STEEL REBARS" stays."""
    words = prefix.split()
    joined = " ".join(w.replace(".", "") for w in words).casefold()
    if any(phrase in joined for phrase in _STRONG_PHRASES):
        return True
    for raw in words:
        word, dot = raw.replace(".", ""), raw.endswith(".")
        key = word.casefold()
        if key in _DOTTED_KEYS:
            if dot:
                return True
        elif word.isupper() and (word in _AMBIGUOUS_UPPER or word in ACRONYMS):
            if dot and word in _UPPER_DOTTED:
                return True
        elif key in _STRONG_KEYS:
            return True
    return False


def _strict_name_word(token: str) -> bool:
    """A word of a person's name where the evidence is weak (FIX3 principle
    4): an initial, or a word that is no word of the whole vocabulary, so
    "## MR FIELD FORCE" and "General Body Meeting" stay."""
    bare = token.strip("()[]{}\"“”,;:!?*|")
    if _INITIALS_ONLY.match(bare) or len(bare) == 1 and bare.isupper():
        return True
    return not _ordinary(token)


@functools.lru_cache(maxsize=1 << 12)
def _everyday_honorific(prefix: str) -> bool:
    """Whether every honorific in the prefix is an everyday word ("Major",
    "Major General", "Late"): the phrase after it may be ordinary English."""
    return all(w.rstrip(".").casefold() in _EVERYDAY_HONORIFICS for w in prefix.split())


class _Lines:
    """What the line of a text at a position is. In capitals: it holds no
    lower-case letter outside the placeholders ("## MR FIELD FORCE"), so the
    case of a word there says nothing of whether it is a name. A heading
    ("## ..."): a line of its own, which no name runs on out of. A window of
    a longer text (`window`) reads the whole text's line. The last line read
    is kept, so a run of matches on one long line reads it once."""

    __slots__ = ("text", "low", "last")

    def __init__(self, text: str, low: int = 0) -> None:
        self.text, self.low, self.last = text, low, (0, 0, False)

    def window(self, low: int) -> _Lines:
        """These lines, for the window of the text that starts at `low`."""
        return _Lines(self.text, self.low + low)

    def heading(self, position: int) -> bool:
        start = self.text.rfind("\n", 0, position + self.low) + 1
        return bool(_HEADING_LINE.match(self.text, start))

    def caps(self, position: int) -> bool:
        position += self.low
        low, high, caps = self.last
        if not low <= position < high:
            low = self.text.rfind("\n", 0, position) + 1
            high = self.text.find("\n", position)
            high = len(self.text) if high < 0 else high
            caps = _PLACEHOLDER.sub("", self.text[low:high]).isupper()
            self.last = (low, high, caps)
        return caps


def _surname_last(tokens) -> bool:
    """Whether the last word of a name after an unambiguous honorific is its
    surname although it is a business word ("Mr Test Price", "Dr. Contoso
    Long"): no title, no word for a place named after a person ("Sheikh Zayed
    Road"), no function word, and a word of the person's name before it."""
    last = _bare(tokens[-1][2])
    key = last.casefold()
    return (last[:1].isupper() and key not in TITLE_WORDS and key not in PLACE_NOUNS
            and not _FUNCTION_WORD.fullmatch(last) and not _CONNECTOR.fullmatch(tokens[-1][2])
            and any(_person_word(tok) for _s, _e, tok in tokens[:-1]
                    if not _CONNECTOR.fullmatch(tok)))


def _person_span(tokens, strong: bool, more: bool = False, weak: bool = False) -> int:
    """How many of an honorific name's tokens are the name, or 0: titles and
    business words after it are no part of it ("Mr Test Person Chief
    Executive", "Sheikh Zayed Road"), except a business word that ends the
    name after an unambiguous honorific with no capitalised word after it
    (`more`): "Mr Test Price" goes whole. An ambiguous honorific needs two
    words of a person's name, no business, sector or place word ("Er. Test
    Person"); where the evidence is `weak` (a capitals line, an honorific
    that is an everyday word), two that are no word of the whole vocabulary."""
    keep = len(tokens)
    if not (strong and keep >= 2 and not more and not _person_word(tokens[-1][2])
            and _surname_last(tokens)):
        while keep and (tokens[keep - 1][2] == "&" or _bare(tokens[keep - 1][2]).casefold()
                        in TITLE_WORDS or not _person_word(tokens[keep - 1][2])):
            keep -= 1
    words = [tok for _s, _e, tok in tokens[:keep] if not _CONNECTOR.fullmatch(tok)]
    if not words:
        return 0
    if not strong:
        # the first two words of the name itself, past "Al", "Bin" and the like
        named = [w for w in words if _plain(w).casefold() not in _PARTICLES]
        name_word = _strict_name_word if weak else _person_word
        if len(named) < 2 or not all(name_word(w) for w in named[:2]):
            return 0
    return keep


# after "Dr" and "Haj" these words are no name: "Dr Balance", "the Dr Side", "Haj Quota"
_DR_ENDS = frozenset(w.casefold() for w in (
    "Balance", "Balances", "Bal", "Side", "Entry", "Entries", "Total", "Totals", "Column",
    "Columns", "Amount", "Amounts", "Account", "Accounts", "Note", "Notes", "Cr", "Cr."))
_HAJ_ENDS = frozenset(w.casefold() for w in (
    "Pilgrim", "Pilgrims", "Pilgrimage", "Quota", "Quotas", "Season", "Seasons", "Tour", "Tours",
    "Operator", "Operators", "Flight", "Flights", "Terminal", "Committee", "Travel", "Travels",
    "Visa", "Visas", "Package", "Packages", "Umrah"))
_NAME_ENDS = {"dr": _DR_ENDS, "haj": _HAJ_ENDS, "hajj": _HAJ_ENDS}
# a capitalised word after a name, beyond what its pattern took
_MORE_CAP = re.compile(rf"{_GAP}(?!{_FUNC_TC})[{_UPPER}]")


def _honorifics(text: str, lines: _Lines | None = None) -> list[tuple[int, int]]:
    """An honorific and the name after it, less any title that follows the
    name ("Mr Test Person Chief Executive" keeps "Chief Executive").
    `lines` says whether the line at a position is in capitals; a window of
    a longer text passes the whole text's."""
    out = []
    caps_at = (_Lines(text) if lines is None else lines).caps
    for pattern in (_HONORIFIC, _HONORIFIC_UPPER):
        position = 0
        while match := pattern.search(text, position):
            base = match.start("name")
            tokens = [(base + m.start(), base + m.end(), m.group())
                      for m in _NONSPACE.finditer(match.group("name"))]
            cut = len(tokens)
            ends = _NAME_ENDS.get(match.group("hon").split()[-1].rstrip(".").casefold())
            if ends:
                cut = next((k for k, tok in enumerate(tokens) if _bare(tok[2]).casefold() in ends),
                           cut)
            more = cut < len(tokens) or bool(_MORE_CAP.match(text, match.end()))
            hon = match.group("hon")
            if _place_at(hon.split() + [tok for _s, _e, tok in tokens], 0) > len(hon.split()):
                position = base   # a place of several words: "Sheikh Zayed Road"
                continue
            strong = _strong_honorific(hon)
            weak = not strong and (_everyday_honorific(hon) or caps_at(match.start()))
            keep = _person_span(tokens[:cut], strong, more, weak) if cut else 0
            if keep:
                out.append((match.start(), tokens[keep - 1][1]))
            # what was trimmed off, or the words of a name refused, may hold
            # a name of their own: "Dr Capital ... Mr.Test"
            position = tokens[keep - 1][1] if keep else base
    if any(word in text for word in _AFTER_NAME):
        for match in _POST_HONORIFIC.finditer(text):
            words = match.group("name").split()
            if all(_person_word(w) for w in words[:2]) and words[0] not in ARTICLES:
                out.append((match.start(), match.end()))
    return out


def _firms(text: str) -> list[tuple[int, int]]:
    out = [(m.start(), m.end()) for m in _FIRM.finditer(text)]
    position = 0
    if not any(prefix in text for prefix in _FIRM_PREFIXES):
        return out
    while match := _PT.search(text, position):
        base = match.start("name")
        words = [(base + m.start(), base + m.end(), m.group())
                 for m in _NONSPACE.finditer(match.group("name"))]
        while len(words) > 2 and _ordinary(words[-1][2]):
            words.pop()
        # a place of the markets may be the second word after a distinctive
        # one: "PT Contoso Sumatra Plantations", "PT Contoso Indonesia"
        if len(words) >= 2 and _distinctive(words[0][2]) and (
                _distinctive(words[1][2]) or _place_at([tok for _s, _e, tok in words], 1)):
            out.append((match.start(), words[-1][1]))
            position = words[-1][1]
        else:
            position = base
    return out


_QUOTED = re.compile(r"[\"“”'‘’]([^\"“”'‘’()]{1,60})[\"“”'‘’]")
_INTRO = re.compile(r"^(?:(?:hereinafter|hereafter|herein)(?:\s+(?:referred\s+to|called|known|"
                    r"named)\s+as)?|(?:referred\s+to|known|called|named)\s+as|collectively|"
                    r"together|jointly)\s*,?\s*", re.IGNORECASE)
_LIST_GLUE = re.compile(r"(?:\s|,|;|/|\bor\b|\band\b|\bthe\b|\ba\b|\ban\b)*", re.IGNORECASE)
_BARE_TERM = re.compile(rf"(?:(?:the|a|an)\s+)?([{_UPPER}][\w'’&.-]*(?:\s+[{_UPPER}][\w'’&.-]*)"
                        rf"{{0,3}})")


def _defined_terms(body: str) -> list[str]:
    """The short names a bracket after a name defines: '"CSL"', 'CSL',
    'hereinafter referred to as "TTL"', '"CPL" or "the Company"'."""
    rest = _INTRO.sub("", " ".join(body.split()), count=1)
    quoted = _QUOTED.findall(rest)
    if quoted:
        if _LIST_GLUE.fullmatch(_QUOTED.sub(" ", rest)):
            return [q.strip() for q in quoted if q.strip()]
        return []
    bare = _BARE_TERM.fullmatch(rest)
    return [bare.group(1)] if bare else []


def _common_term(term: str) -> bool:
    return _ordinary_phrase(term.split())


# A short name of two to six capitals ("NPF", "CSL"), taken where a name defines
# it. A place, an institution, a currency or a rating grade in brackets after a
# name says where it is or how it is rated, not what it is called: "(UAE)",
# "(NSE)", "(USD)", "(AAA)".
_SHORT_NAME = re.compile(r"[A-Z]{2,6}")
_NOT_SHORT_NAMES = frozenset((
    "AED USD EUR GBP SAR QAR KWD BHD OMR INR JPY CNY CHF EGP PKR SGD AUD CAD HKD NZD ZAR LKR "
    "BDT NPR MYR IDR THB KRW TRY RUB BRL MXN NGN KES JOD IQD MAD SEK NOK DKK PLN VND TWD ILS LBP "
    "IRR PHP RMB AAA AA BBB BB CCC").split())


def _never_a_name(term: str) -> bool:
    key = term.casefold()
    return term in _NOT_SHORT_NAMES or key in PLACES or key in INSTITUTIONS


def _short_name(term: str) -> bool:
    return bool(_SHORT_NAME.fullmatch(term)) and not _never_a_name(term)


_MORE_WORDS = re.compile(rf"(?:{_GAP}(?!{_FUNC_TC})[{_UPPER}][\w'’&-]*){{1,3}}")


def _stops(text: str, end: int):
    """Where a definition may start after a name: straight after it, or after
    up to three more capitalised words of it ("Northwind Cement ("NCPL")" once
    "Northwind" is learnt)."""
    more = _MORE_WORDS.match(text, end)
    return (end, more.end()) if more else (end,)


def _with_defined_term(text: str, start: int, end: int) -> tuple[int, int]:
    """A name's span, taking a short name defined in brackets straight after
    it. A short name in capitals goes even when it is a finance acronym
    ("Northwind Power Ltd ("NPL")", V3-16)."""
    for stop in _stops(text, end):
        found = _DEFINED.match(text, stop)
        if found and any(not _common_term(t) or _short_name(t)
                         for t in _defined_terms(found.group("body") or found.group("sbody"))):
            return start, found.end()
    return start, end


def _defined_after(text: str, end: int) -> tuple[int, int] | None:
    """The span of a short name defined without brackets straight after a
    name (V3-14): ", referred to as NPF", ", hereinafter NPF", ", NPF for
    short", " - NPF - "."""
    for stop in _stops(text, end):
        found = _DEFINED_AFTER.match(text, stop)
        if found:
            group = next(g for g in ("t1", "t2", "t3") if found.group(g))
            if not _never_a_name(found.group(group)):
                return found.start(group), found.end(group)
    return None


# ================================================================ learning
def _title(name: str) -> str:
    """A name met in capitals, as prose writes it: "AL CONTOSO" -> "Al Contoso"."""
    out = []
    for word in name.split(" "):
        if word.isupper() and _CONNECTOR.fullmatch(word) and word not in {"AL", "EL"}:
            out.append(word.lower())
        elif word.isupper():
            out.append(word.title())
        else:
            out.append(word)
    return " ".join(out)


def _learn_company(name: str) -> list[str]:
    """A company's name without its suffix, its first distinctive word, and the
    words from the start to that word and from it to the end: "Al Contoso
    General Trading" teaches "Al Contoso" and "Contoso". A place before it is
    skipped and never learnt alone (FIX3 principle 3): "Sohar Fabrikam"
    teaches "Fabrikam" and "Sohar Fabrikam", not "Sohar". A head made only of
    a place and words of the vocabulary teaches nothing ("Gulf Example
    Steel", FIX4 item 1), so the place and its words stay elsewhere."""
    words = [m for m in _NONSPACE.finditer(name) if m.group() not in _JOINERS]
    if not words:
        return []
    plain = [_plain(m.group()) for m in words]
    lead = _place_run(plain)
    inside = _in_places(plain)
    out = []
    if len(words) >= 2 and lead < len(words) and not _ordinary_phrase(
            m.group() for k, m in enumerate(words) if k not in inside):
        out.append(name)
    pick = next((k for k in range(lead, len(words)) if k not in inside
                 and _distinctive(words[k].group()) and len(plain[k]) >= 4), None)
    if pick is not None:
        out.append(plain[pick])
        if pick:
            out.append(name[:words[pick].end()].rstrip(".,"))
        if pick and pick < len(words) - 1:
            out.append(name[words[pick].start():])
    return list(dict.fromkeys(out))


def _learn_person(name: str, strong: bool) -> list[str]:
    """A person's name after the honorific, and the surname when that is no
    word of the whole vocabulary (FIX3 principle 4): "Mr Example Green"
    teaches "Example Green", not "Green"."""
    tokens = [(m.start(), m.end(), m.group()) for m in _NONSPACE.finditer(name)]
    cut = next((k for k, (_s, _e, tok) in enumerate(tokens)
                if _FUNCTION_WORD.fullmatch(tok)), len(tokens))
    keep = _person_span(tokens[:cut], strong)
    if not keep:
        return []
    words = [tok for _s, _e, tok in tokens[:keep] if not _CONNECTOR.fullmatch(tok)]
    out = [name[:tokens[keep - 1][1]]] if len(words) >= 2 else []
    surname = _plain(words[-1])
    if len(surname) >= 4 and not _ordinary(surname) and _ONE_WORD.fullmatch(surname):
        out.append(surname)
    return out


_DEF_TAIL = re.compile(r"(?:\((?P<body>[^()]*)\)|\[(?P<sbody>[^\[\]]*)\])$")
_ONE_WORD = re.compile(r"[^\W\d_][\w'’-]*")
# a learnt name is a name, not a paragraph: at most eight words
_LONGEST = 8
_POST_TAIL = re.compile(rf"\s(?:{'|'.join(_AFTER_NAME)})$")
_FIRM_PREFIX = re.compile(r"(?:m/s|messrs|pt|cv|ud)\b", re.IGNORECASE)


def _learn(span: str) -> list[str]:
    """The names a removed span teaches the whole guide: a short name defined
    after it, the name without its honorific or suffix, a person's surname
    and a company's first distinctive word. Never an everyday word, a period
    or a finance acronym; nothing from a phrase made only of everyday words."""
    return list(_learnt_names(" ".join(span.split()))[0])


def _learn_local(span: str) -> list[str]:
    """The short names a removed span teaches its own field only: a defined
    short name that is a finance acronym, a period or an everyday word
    ("Northwind Power Ltd ("NPL")" teaches "NPL" to its section)."""
    return list(_learnt_names(" ".join(span.split()))[1])


def _words_of(span: str) -> list[str]:
    return [_plain(w) for w in span.split() if w not in _JOINERS]


@functools.lru_cache(maxsize=1 << 14)
def _learnt_names(span: str) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """(the names the span teaches the whole guide, those for its field only)"""
    if _SHORT_NAME.fullmatch(span):
        # a short name taken where a name defined it (V3-14)
        if _never_a_name(span):
            return (), ()
        return ((), (span,)) if _common_term(span) else ((span,), ())
    capitals = all(w.isupper() for w in re.findall(r"[^\W\d_]{2,}", span)) and \
        bool(re.search(r"[^\W\d_]{3,}", span))
    out: list[str] = []
    local: list[str] = []
    defined = _DEF_TAIL.search(span)
    if defined and not _ENDS_IN_SUFFIX.search(span):
        for term in _defined_terms(defined.group("body") or defined.group("sbody") or ""):
            if not _common_term(term):
                out.append(term)
            elif _short_name(term):
                local.append(term)
        span = span[:defined.start()].rstrip()
    person, strong = False, True
    prefix = _PREFIX.match(span)
    if prefix:
        firm = _FIRM_PREFIX.match(prefix.group())
        person, strong = not firm, bool(firm) or _strong_honorific(prefix.group())
        span = span[prefix.end():]
    elif _POST_TAIL.search(span):
        person, span = True, _POST_TAIL.sub("", span)
    suffixes = []
    for _ in range(2):
        found = _ENDS_IN_SUFFIX.search(span)
        if not found:
            break
        rest = span[:found.start()].rstrip(" ,")
        if suffixes and _place_run(_words_of(rest)) == len(_words_of(rest)):
            break   # "Gulf Logistics" stays the head of "Gulf Logistics LLC"
        suffixes.append(span[found.start():].strip(" ,"))
        span = rest
    if suffixes and all(_weak(s) for s in suffixes):
        plain = _words_of(span)
        inside = _in_places(plain)
        if not any(_distinctive(w) for k, w in enumerate(plain) if k not in inside):
            return tuple(out), tuple(local)
    names = _learn_person(span, strong) if person and not suffixes else _learn_company(span)
    if capitals:
        names = [_title(n) for n in names]
    return (tuple(n for n in out + names if len(_WORD.findall(n)) <= _LONGEST),
            tuple(n for n in local if n not in out))


def _learn_from(text: str, found, learnt: list[str], seen: set,
                local: list[str] | None = None, local_seen: set | None = None) -> None:
    """Learn from the names found: the whole guide's names into `learnt`, and a
    field's own short names into `local` when that is given."""
    for start, end, kind in found:
        if kind != "name":
            continue
        names, here = _learnt_names(" ".join(text[start:end].split()))
        for name in names:
            # a learnt name matches in capitals too: "OWFTE" adds nothing to "Owfte"
            if name not in seen and not (len(name) > 3 and name.isupper()
                                         and _title(name) in seen):
                seen.add(name)
                learnt.append(name)
        if local is not None:
            for name in here:
                if name not in seen and name not in local_seen:
                    local_seen.add(name)
                    local.append(name)


# ================================================================= passes
def _rule_spans(text: str, lines: _Lines | None = None) -> list[tuple[int, int, int]]:
    lines = _Lines(text) if lines is None else lines
    spans = [(s, e, 2) for s, e in _legal(text, lines=lines)]
    spans += [(s, e, 2) for s, e in _firms(text)]
    spans += [(s, e, 3) for s, e in _honorifics(text, lines)]
    return spans


_AND_GAP = re.compile(r"[^\S\r\n]+and[^\S\r\n]+")


def _after_known(text: str, span, known: dict):
    """A legal name that opens with a name the screen already knows, then
    "and", names two parties: "Fabrikam and Northwind Example LLC" is
    "Fabrikam" and "Northwind Example LLC" once "Fabrikam" is known."""
    start, end, priority = span
    if priority == 2 and start in known:
        joined = _AND_GAP.match(text, known[start])
        if joined and joined.end() < end:
            return joined.end(), end, priority
    return span


def _name_spans(text: str, names: NameIndex | None, learnt: NameIndex | None,
                rules=None, listed=None, local: NameIndex | None = None,
                lines: _Lines | None = None):
    """Every name candidate: listed and known names, learnt ones (`local`: the
    field's own), the rules' spans, each with the short name defined after it.
    `lines` reads the whole text's lines when `text` is a window of it."""
    spans = [(s, e, 1) for s, e in (listed if listed is not None
                                    else names.find(text) if names else [])]
    spans += [(s, e, 1) for s, e in (learnt.find(text) if learnt else [])]
    spans += [(s, e, 1) for s, e in (local.find(text) if local else [])]
    known = {}
    for s, e, _p in spans:
        known[s] = max(e, known.get(s, e))
    spans += _rule_spans(text, lines) if rules is None else rules
    if known:
        spans = [_after_known(text, span, known) for span in spans]
    out = []
    for s, e, p in spans:
        start, end = _with_defined_term(text, s, e)
        out.append((start, end, "name", p))
        term = _defined_after(text, end)
        if term is not None:
            out.append((*term, "name", p))
    return out


def _pattern_spans(text: str) -> list[tuple[int, int, str, int]]:
    return [(m.start(), m.end(), kind, priority)
            for priority, kind, pattern in _PATTERNS for m in pattern.finditer(text)]


def _candidates(text: str, names: NameIndex | None, learnt: NameIndex | None,
                local: NameIndex | None = None) -> list[tuple[int, int, str, int]]:
    return _name_spans(text, names, learnt, local=local) + _pattern_spans(text)


def _resolve(found, protected: list[tuple[int, int]]) -> list[tuple[int, int, str]]:
    """The earliest start wins; on the same start, the longest; on the same
    span, the higher-priority pattern. Nothing touches a placeholder."""
    return _resolve_cut(found, protected)[0]


def _resolve_cut(found, protected: list[tuple[int, int]]):
    """`_resolve`, and the places where a candidate that lost ran on past what
    beat it: what is left of it there may be a name of its own once the
    winner is a placeholder ("Northwind Steels Ltd" cut by "Dr Capital
    Northwind" leaves "Steels Ltd")."""
    starts = [s for s, _e in protected]
    out, cut, cursor = [], [], -1
    for start, end, kind, _priority in sorted(found, key=lambda f: (f[0], f[0] - f[1], f[3])):
        if end <= start:
            continue
        if start < cursor:
            if end > cursor:
                cut.append(cursor)
            continue
        at = bisect.bisect_left(starts, end)
        if at and protected[at - 1][1] > start:
            first = bisect.bisect_right(starts, start) - 1
            for low, high in protected[max(first, 0):at]:
                if high > start and low < end:
                    cut += [low, high]
            continue
        out.append((start, end, kind))
        cursor = end
    return out, cut


def _apply(text: str, found, removals: list[list]) -> tuple[str, list[list]]:
    return _apply_moved(text, found, removals)[:2]


def _apply_moved(text: str, found, removals: list[list]):
    pieces, cursor, delta = [], 0, 0
    shifts, new = [], []
    for start, end, kind in found:
        placeholder = PLACEHOLDERS[kind]
        pieces += [text[cursor:start], placeholder]
        new.append([kind, start + delta, start + delta + len(placeholder)])
        change = len(placeholder) - (end - start)
        shifts.append((end, change))
        delta += change
        cursor = end
    pieces.append(text[cursor:])
    ends = [end for end, _change in shifts]
    totals = [0]
    for _end, change in shifts:
        totals.append(totals[-1] + change)

    def moved(position: int) -> int:
        # a placeholder from an earlier pass sits wholly outside every new match
        return position + totals[bisect.bisect_right(ends, position)]

    return "".join(pieces), [[k, moved(s), moved(e)] for k, s, e in removals] + new, moved


def _placeholders(text: str) -> list[tuple[int, int]]:
    return [(m.start(), m.end()) for m in _PLACEHOLDER.finditer(text)]


def _around(text: str, spots, names: NameIndex | None, learnt: NameIndex,
            local: NameIndex | None = None) -> list:
    """Every pattern in a window at each spot where taking a span out may let
    another match in: either side of a new placeholder that touches a word
    ("Contoso+971 4 123 4567" once "Contoso" is out), and after a placeholder
    that cut a candidate short."""
    windows = []
    for position, before, after in spots:
        if before and position:
            low = max(0, position - _WINDOW)
            if low:
                low = next((k + 1 for k in range(low, position) if text[k].isspace()), position)
            windows.append((low, position))
        if after and position < len(text):
            high = min(len(text), position + _WINDOW)
            if high < len(text):
                high = next((k for k in range(high - 1, position, -1) if text[k].isspace()),
                            position)
            windows.append((position, high))
    merged: list[list[int]] = []
    for low, high in sorted(windows):
        if merged and low <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], high)
        else:
            merged.append([low, high])
    out = []
    lines = _Lines(text)       # a window's line is the whole text's line
    for low, high in merged:
        if high > low:
            piece = text[low:high]
            out += [(low + s, low + e, kind, p) for s, e, kind, p in
                    _name_spans(piece, names, learnt, local=local, lines=lines.window(low))
                    + _pattern_spans(piece)]
    return out


def _screen(text: str, names: NameIndex | None, learnt: list[str], index: NameIndex,
            removals: list[list], first=None,
            local: list[str] | None = None) -> tuple[str, list[list]]:
    """Screen `text`: the first pass with `first` (or every pattern), then the
    later passes. `learnt` and `index` grow with what the text teaches;
    `local`, with the short names it teaches itself only."""
    seen = set(learnt)
    local = [] if local is None else local
    local_seen = set(local)
    own = NameIndex((), (), local)
    found, cut = _resolve_cut(_candidates(text, names, index, own) if first is None else first,
                              _placeholders(text))
    for _ in range(_MAX_PASSES):
        if not found:
            break
        size, own_size = len(learnt), len(local)
        _learn_from(text, found, learnt, seen, local, local_seen)
        index.add(learnt[size:])
        own.add(local[own_size:])
        text, removals, moved = _apply_moved(text, found, removals)
        spots = [(moved(p), True, True) for p in cut]
        for _kind, start, end in removals[len(removals) - len(found):]:
            if start and not text[start - 1].isspace():
                spots.append((start, True, False))
            if end < len(text) and not text[end].isspace():
                spots.append((end, False, True))
        later = _around(text, spots, names, index, own)
        if len(learnt) > size or len(local) > own_size:
            later += _name_spans(text, names, index, rules=[], local=own)
        found, cut = _resolve_cut(later, _placeholders(text))
    return text, removals


def screen_text(text: str, field: str, names: NameIndex | None,
                learnt: list[str] | None = None) -> tuple[str, list[dict]]:
    """`text` with every match replaced by its placeholder, and one record per
    removal, `{kind, field, start, end}`, whose offsets point at the
    placeholder in the screened text. Placeholders already in `text` are
    left as they are and are not recorded again.

    `learnt`, when given, seeds the names learnt so far and receives the ones
    this text teaches, so a caller can share them across fields."""
    learnt = [] if learnt is None else learnt
    out, removals = _screen(str(text or ""), names, learnt, NameIndex((), (), learnt), [])
    return out, _records(removals, field)


def _records(removals: list[list], field: str) -> list[dict]:
    removals.sort(key=lambda r: r[1])
    return [{"kind": k, "field": field, "start": s, "end": e} for k, s, e in removals]


def _fields(content: dict | None) -> list[tuple[str, str]]:
    content = content or {}
    out = [(OVERVIEW, str(content.get("overview") or ""))]
    out += [(str(code), str(text or "")) for code, text in (content.get("sections") or {}).items()]
    return out


def screen_content(content: dict | None, names: NameIndex | None) -> tuple[dict, list[dict]]:
    """A guide's content screened field by field: the overview as
    "_overview", each section by its code. A name found in any field is
    removed from every field: a first round learns from every field, again
    until it learns nothing new, then each field is screened; a name learnt
    while screening one field is then taken out of the others too. A short
    name that is a finance acronym, a period or an everyday word ("NPL") is
    learnt in its own field only. The learnt names' index is built once, and
    each field's rules run once."""
    fields = _fields(content)
    learnt: list[str] = []
    seen: set = set()
    index = NameIndex((), ())
    cache: dict = {}
    own: dict = {}
    for field, text in fields:
        cache[field] = (_rule_spans(text), names.find(text) if names else [])
        own[field] = ([], set(), NameIndex((), ()))
    last: dict = {}
    for _ in range(_MAX_PASSES):
        size, grew = len(learnt), False
        for field, text in fields:
            rules, listed = cache[field]
            local, local_seen, local_index = own[field]
            last[field] = _name_spans(text, names, index, rules=rules, listed=listed,
                                      local=local_index)
            own_size = len(local)
            _learn_from(text, _resolve(last[field], _placeholders(text)), learnt, seen,
                        local, local_seen)
            if len(local) > own_size:
                local_index.add(local[own_size:])
                grew = True
        index.add(learnt[size:])
        if len(learnt) == size and not grew:
            break
    else:
        last = {}
    done = []
    for field, text in fields:
        rules, listed = cache[field]
        local, _local_seen, local_index = own[field]
        first = last.get(field) or _name_spans(text, names, index, rules=rules, listed=listed,
                                               local=local_index)
        first = first + _pattern_spans(text)
        screened, removals = _screen(text, names, learnt, index, [], first=first, local=local)
        done.append([field, screened, removals, len(learnt)])
    for _ in range(_MAX_PASSES):
        size = len(learnt)
        for entry in done:
            if entry[3] < size:
                screened = entry[1]
                local = own[entry[0]][0]
                first = _name_spans(screened, names, index, rules=[],
                                    local=NameIndex((), (), local))
                entry[1], entry[2] = _screen(screened, names, learnt, index, entry[2],
                                             first=first, local=local)
                entry[3] = size
        if len(learnt) == size:
            break
    out: dict = {"overview": "", "sections": {}}
    records: list[dict] = []
    for field, screened, removals, _size in done:
        if field == OVERVIEW:
            out["overview"] = screened
        else:
            out["sections"][field] = screened
        records += _records(removals, field)
    return out, records


def counts(removals: Iterable[dict]) -> dict[str, int]:
    out = dict.fromkeys(KINDS, 0)
    for removal in removals:
        if removal.get("kind") in out:
            out[removal["kind"]] += 1
    return out
