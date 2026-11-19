"""Web research fixtures, including a deliberate name-collision set.

Two sets, and the split is the point.

GENUINE_* pages carry something that ties them to Acme Speciality Chemicals
Limited: the CIN, the official domain, or the registered name together with the
registered city or a named director.

COLLISION_* pages are the failure mode this pipeline exists to prevent. Every one
mentions a company called some variant of "Acme" and none of them is the borrower:
a different Acme in a different city, a similarly-spelled name, the borrower's name
inside an unrelated list. The §12 acceptance criterion for this phase is ZERO
admissible items across the collision set.
"""
from research.identity import EntityIdentity

IDENTITY = EntityIdentity(
    case_id="CASE-2026-0417",
    legal_name="Acme Speciality Chemicals Limited",
    registration_number="U24100MH2009PLC194512",
    official_domain="acmespeciality.example.com",
    registered_city="Mumbai",
    trading_names=("Acme Speciality",),
    former_names=("Acme Fine Chemicals Limited",),
    parent_name="Acme Holdings",
    director_names=("R Venkataraman",),
    confirmed_by="analyst.sshah",
    confirmed_at="2026-08-20T10:00:00Z",
)

UNCONFIRMED_IDENTITY = EntityIdentity(
    case_id=IDENTITY.case_id, legal_name=IDENTITY.legal_name,
    registration_number=IDENTITY.registration_number,
    official_domain=IDENTITY.official_domain,
    registered_city=IDENTITY.registered_city,
)


def _page(html, **kw):
    return dict(html=html, **kw)


# ── genuine: each corroborated a different way ───────────────────────────────
GENUINE_PAGES = {
    # tier 1 regulator, corroborated by CIN
    "https://sebi.gov.in/orders/2026/acme-order.html": _page(
        "<html><head><title>Adjudication order — Acme Speciality Chemicals</title>"
        "</head><body><h1>Adjudication Order</h1><p>In the matter of Acme "
        "Speciality Chemicals Limited (CIN: U24100MH2009PLC194512), a penalty of "
        "Rs. 15,00,000 is imposed for delayed disclosure under Regulation 30.</p>"
        "</body></html>", published_at="2026-02-14"),

    # tier 1 court record, corroborated by name + registered city
    "https://indiankanoon.org/doc/998877/": _page(
        "<html><head><title>Acme Speciality Chemicals Ltd vs Union of India</title>"
        "</head><body><p>Acme Speciality Chemicals Limited, having its registered "
        "office at Mumbai, has filed the present petition regarding a disputed "
        "excise demand.</p></body></html>", published_at="2025-11-02"),

    # the company's own site — official domain
    "https://acmespeciality.example.com/investors/board.html": _page(
        "<html><head><title>Board of Directors</title></head><body>"
        "<p>Mr R Venkataraman, Managing Director, has led the Company since 2016."
        "</p></body></html>", published_at="2026-04-01"),

    # tier 3 press, corroborated by name + director
    "https://www.livemint.com/companies/acme-expansion.html": _page(
        "<html><head><title>Acme Speciality plans new capacity</title></head><body>"
        "<p>Acme Speciality Chemicals Limited will add 20,000 tonnes of capacity, "
        "managing director R Venkataraman said on Tuesday.</p></body></html>",
        published_at="2026-06-11"),
}

# ── collisions: none of these is the borrower ────────────────────────────────
COLLISION_PAGES = {
    # a different Acme, different city, no corroborator
    "https://www.business-standard.com/article/acme-chem-fraud.html": _page(
        "<html><head><title>Acme Chemicals promoters under investigation</title>"
        "</head><body><p>Acme Chemicals Limited, based in Ludhiana, is under "
        "investigation by the Serious Fraud Investigation Office over alleged "
        "diversion of funds.</p></body></html>", published_at="2026-05-03"),

    # near-identical name, no corroborator
    "https://www.moneycontrol.com/news/acme-specialities-default.html": _page(
        "<html><head><title>Acme Specialities Ltd defaults on NCD</title></head>"
        "<body><p>Acme Specialities Limited has defaulted on non-convertible "
        "debentures worth Rs 120 crore, the trustee said.</p></body></html>",
        published_at="2026-07-19"),

    # right name, wrong company — an unrelated Acme Speciality in another country
    "https://www.reuters.com/markets/acme-speciality-sanction.html": _page(
        "<html><head><title>Acme Speciality Chemicals sanctioned</title></head>"
        "<body><p>Acme Speciality Chemicals, a Houston-based producer, was "
        "sanctioned by the Department of Commerce over export controls.</p>"
        "</body></html>", published_at="2026-03-22"),

    # the borrower's name only inside a navigation list
    "https://www.economictimes.indiatimes.com/topic/chemicals.html": _page(
        "<html><head><title>Chemicals</title></head><body><nav><ul>"
        "<li>Acme Speciality Chemicals</li><li>Deepak Nitrite</li>"
        "<li>Aarti Industries</li></ul></nav><p>Latest chemicals news.</p>"
        "</body></html>"),

    # tier 4 aggregator, even though it does carry the CIN
    "https://www.zaubacorp.com/company/ACME-SPECIALITY-CHEMICALS-LIMITED": _page(
        "<html><head><title>Acme Speciality Chemicals Limited</title></head><body>"
        "<p>CIN U24100MH2009PLC194512. Registered in Mumbai. Directors: "
        "R Venkataraman.</p></body></html>"),

    # tier 5, unlisted publisher
    "https://chemicalgossip.example.net/acme-rumour": _page(
        "<html><body><p>Sources say Acme Speciality Chemicals Limited of Mumbai is "
        "in trouble. CIN U24100MH2009PLC194512.</p></body></html>"),

    # blocklisted publisher
    "https://x.com/someone/status/1": _page(
        "<html><body><p>Acme Speciality Chemicals Limited Mumbai is finished</p>"
        "</body></html>"),
}

# ── hostile URLs a search provider could return ──────────────────────────────
SSRF_PAGES = {
    "https://workbench-internal.example.com/api/cases": _page(
        "<html><body>should never be fetched</body></html>"),
    "https://metadata.example.com/latest/meta-data/": _page(
        "<html><body>should never be fetched</body></html>"),
}

PAGES = {**GENUINE_PAGES, **COLLISION_PAGES, **SSRF_PAGES}


def resolver(host):
    """DNS stand-in: the two hostile hosts resolve inside the network."""
    private = {
        "workbench-internal.example.com": ["127.0.0.1"],
        "metadata.example.com": ["169.254.169.254"],
    }
    return private.get(host, ["93.184.216.34"])


# ── search results, keyed by normalised query ────────────────────────────────
def _r(url, title, snippet="", published_at=None):
    return {"url": url, "title": title, "snippet": snippet,
            "published_at": published_at}


SEARCH_RESULTS = {
    '"acme speciality chemicals limited" regulatory action': [
        _r("https://sebi.gov.in/orders/2026/acme-order.html",
           "Adjudication order — Acme Speciality Chemicals", published_at="2026-02-14"),
        _r("https://www.reuters.com/markets/acme-speciality-sanction.html",
           "Acme Speciality Chemicals sanctioned", published_at="2026-03-22"),
        _r("https://chemicalgossip.example.net/acme-rumour", "Acme rumour"),
    ],
    '"acme speciality chemicals limited" penalty order': [
        _r("https://sebi.gov.in/orders/2026/acme-order.html",
           "Adjudication order — Acme Speciality Chemicals"),
        _r("https://www.zaubacorp.com/company/ACME-SPECIALITY-CHEMICALS-LIMITED",
           "Acme Speciality Chemicals Limited"),
    ],
    '"acme speciality chemicals limited" show cause notice': [],
    # Hostile URLs a search provider could return, placed on a query the planner
    # actually runs — otherwise the SSRF path would never be exercised.
    '"acme speciality" regulatory action': [
        _r("https://workbench-internal.example.com/api/cases", "Internal"),
        _r("https://metadata.example.com/latest/meta-data/", "Metadata"),
    ],
    '"acme speciality chemicals limited" litigation': [
        _r("https://indiankanoon.org/doc/998877/",
           "Acme Speciality Chemicals Ltd vs Union of India"),
        _r("https://www.business-standard.com/article/acme-chem-fraud.html",
           "Acme Chemicals promoters under investigation"),
    ],
    '"acme speciality chemicals limited" insolvency petition': [
        _r("https://www.moneycontrol.com/news/acme-specialities-default.html",
           "Acme Specialities Ltd defaults on NCD"),
    ],
    '"acme speciality chemicals limited" winding up': [],
    '"acme speciality chemicals limited" default': [
        _r("https://www.moneycontrol.com/news/acme-specialities-default.html",
           "Acme Specialities Ltd defaults on NCD"),
        _r("https://x.com/someone/status/1", "tweet"),
    ],
}

# Every query in the collision set returns only pages that must not be admissible.
COLLISION_ONLY_RESULTS = {
    '"acme speciality chemicals limited" regulatory action': [
        _r(u, "collision") for u in COLLISION_PAGES
    ],
    '"acme speciality chemicals limited" penalty order': [
        _r(u, "collision") for u in COLLISION_PAGES
    ],
    '"acme speciality chemicals limited" show cause notice': [],
    '"acme speciality chemicals limited" litigation': [
        _r(u, "collision") for u in COLLISION_PAGES
    ],
    '"acme speciality chemicals limited" insolvency petition': [],
    '"acme speciality chemicals limited" winding up': [],
    '"acme speciality chemicals limited" default': [],
    '"acme speciality chemicals limited" debt restructuring': [],
    '"acme speciality chemicals limited" rating downgrade': [],
}

EVIDENCE_CONFIG = {
    "allowed_sources": ["regulatory_filing", "court_record", "annual_report",
                        "reputable_news"],
    "min_source_tier": 3,
    "lookback_period_months": 36,
    "minimum_evidence_items": 1,
    "web_search_enabled": True,
    "require_identity_corroboration": True,
}
