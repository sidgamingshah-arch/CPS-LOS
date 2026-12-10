"""The retrieval gate: country routing, the terms reading, the proof test and the
document confirmation (spec §3, §4, §7).

Pure functions throughout, so every case is a literal: no network, no database.
One exception, marked where it sits: the shared-hosting key (fix list B3) is
also driven through a lookup, because the key only matters where check 3 uses
it. The corpus of terms-of-use excerpts is the heart of it. Each excerpt is written
the way real corporate and exchange terms are written, in the phrasings the
reader has to survive — and the commercial-use case is there to prove the
check §4 removed stays removed.
"""
from __future__ import annotations

import itertools
import math

import httpx
import pytest

from cam.services.retrieval import confirm, countries, proof, terms
from cam.services.retrieval.terms import TermsReading

# ===================================================================== §7

# The spec's table, transcribed by name. The module's rows must match it
# exactly — same fifty countries, same six groups, nothing added or moved.
SPEC_TABLE = {
    countries.GROUP_FEED: ["United States", "United Kingdom", "Japan", "South Korea",
                           "Brazil"],
    countries.GROUP_EU: ["Germany", "France", "Italy", "Spain", "Netherlands", "Poland",
                         "Ireland", "Belgium", "Sweden", "Austria", "Denmark", "Romania",
                         "Czech Republic", "Portugal", "Finland"],
    countries.GROUP_BOT_BANNED: ["India", "Hong Kong", "Canada", "Australia"],
    countries.GROUP_NO_FEED: ["China", "Saudi Arabia", "United Arab Emirates"],
    countries.GROUP_ON_HOLD: ["Russia"],
    countries.GROUP_UNCLASSIFIED: [
        "Mexico", "Turkey", "Indonesia", "Switzerland", "Taiwan", "Israel", "Argentina",
        "Singapore", "Norway", "Thailand", "Colombia", "Vietnam", "Malaysia", "Philippines",
        "Bangladesh", "South Africa", "Egypt", "Chile", "Pakistan", "Peru", "Nigeria",
        "Kazakhstan"],
}

ISO2 = {"United States": "US", "United Kingdom": "GB", "Japan": "JP", "South Korea": "KR",
        "Brazil": "BR", "Germany": "DE", "France": "FR", "Italy": "IT", "Spain": "ES",
        "Netherlands": "NL", "Poland": "PL", "Ireland": "IE", "Belgium": "BE",
        "Sweden": "SE", "Austria": "AT", "Denmark": "DK", "Romania": "RO",
        "Czech Republic": "CZ", "Portugal": "PT", "Finland": "FI", "India": "IN",
        "Hong Kong": "HK", "Canada": "CA", "Australia": "AU", "China": "CN",
        "Saudi Arabia": "SA", "United Arab Emirates": "AE", "Russia": "RU", "Mexico": "MX",
        "Turkey": "TR", "Indonesia": "ID", "Switzerland": "CH", "Taiwan": "TW",
        "Israel": "IL", "Argentina": "AR", "Singapore": "SG", "Norway": "NO",
        "Thailand": "TH", "Colombia": "CO", "Vietnam": "VN", "Malaysia": "MY",
        "Philippines": "PH", "Bangladesh": "BD", "South Africa": "ZA", "Egypt": "EG",
        "Chile": "CL", "Pakistan": "PK", "Peru": "PE", "Nigeria": "NG", "Kazakhstan": "KZ"}


def test_the_table_is_the_spec_table_exactly():
    assert len(countries.COUNTRIES) == 50
    assert len({c["iso2"] for c in countries.COUNTRIES}) == 50
    by_group: dict[str, list[str]] = {}
    for row in countries.COUNTRIES:
        assert set(row) == {"iso2", "name", "group", "feed"}
        assert row["group"] in countries.GROUPS
        by_group.setdefault(row["group"], []).append(row["name"])
        assert ISO2[row["name"]] == row["iso2"]
    assert by_group == SPEC_TABLE
    assert [len(by_group[g]) for g in countries.GROUPS] == [5, 15, 4, 3, 1, 22]


def test_the_edition_is_named_once_and_exactly():
    """§10: the country list is fixed to a single named edition."""
    assert countries.COUNTRY_LIST_EDITION == (
        "IMF World Economic Outlook, 2026 \u2014 nominal GDP, top 50 "
        "(Hong Kong and Taiwan counted separately)")


def test_hong_kong_and_taiwan_are_counted_separately():
    """§11: "Top 50" counts Hong Kong and Taiwan separately — and they are not
    in the same group: Hong Kong's exchange bans bots, Taiwan is unclassified."""
    assert countries.country("HK")["group"] == countries.GROUP_BOT_BANNED
    assert countries.country("TW")["group"] == countries.GROUP_UNCLASSIFIED
    assert countries.country("CN")["group"] == countries.GROUP_NO_FEED
    assert "Hong Kong and Taiwan counted separately" in countries.COUNTRY_LIST_EDITION


def test_only_the_five_feed_countries_name_a_feed():
    feeds = {c["iso2"]: c["feed"] for c in countries.COUNTRIES if c["feed"]}
    assert feeds == {"US": "sec_edgar", "GB": "companies_house", "JP": "edinet",
                     "KR": "dart", "BR": "cvm"}
    assert all(c["group"] == countries.GROUP_FEED for c in countries.COUNTRIES if c["feed"])


def test_group_constants_and_the_company_site_groups():
    assert countries.GROUPS == ("official_feed", "eu_pending_esap", "exchange_bans_bots",
                                "no_free_feed", "on_hold_sanctions", "unclassified")
    assert countries.COMPANY_SITE_GROUPS == {"eu_pending_esap", "exchange_bans_bots",
                                             "no_free_feed"}
    # the feed group never takes the company-site route (§3 step 3)
    assert countries.GROUP_FEED not in countries.COMPANY_SITE_GROUPS
    assert countries.country("RU")["group"] == countries.GROUP_ON_HOLD


def test_country_lookup_is_forgiving_of_case_and_the_uk_alias_and_returns_a_copy():
    assert countries.country(" gb ")["name"] == "United Kingdom"
    assert countries.country("UK")["iso2"] == "GB"
    assert countries.country("XX") is None and countries.country("") is None
    row = countries.country("IN")
    row["group"] = countries.GROUP_FEED
    assert countries.country("IN")["group"] == countries.GROUP_BOT_BANNED, (
        "editing a returned row must not edit the seed")


NOT_OWN = [
    # exchange-bans-bots group: exchanges, regulators, registries
    "nseindia.com", "www.nseindia.com", "archives.nseindia.com", "www.bseindia.com",
    "www.sebi.gov.in", "www.mca.gov.in", "www.hkex.com.hk", "www1.hkexnews.hk",
    "www.sfc.hk", "www.sedarplus.ca", "www.tsx.com", "money.tmx.com", "www.osc.ca",
    "www.asx.com.au", "download.asic.gov.au",
    # the feeds
    "www.sec.gov", "efts.sec.gov", "find-and-update.company-information.service.gov.uk",
    "disclosure2.edinet-fsa.go.jp", "dart.fss.or.kr", "opendart.fss.or.kr",
    "dados.cvm.gov.br", "www.b3.com.br",
    # EU, China and Gulf exchanges and regulators
    "live.euronext.com", "www.boerse-frankfurt.de", "www.bafin.de", "www.amf-france.org",
    "www.borsaitaliana.it", "www.cnmv.es", "www.afm.nl", "www.gpw.pl",
    "www.nasdaqomxnordic.com", "www.sse.com.cn", "www.szse.cn", "www.cninfo.com.cn",
    "www.saudiexchange.sa", "www.cma.org.sa", "www.adx.ae", "www.dfm.ae",
    # aggregators and document hosts
    "www.annualreports.com", "www.marketscreener.com", "uk.marketscreener.com",
    "www.morningstar.com", "www.morningstar.co.uk", "www.morningstar.com.au",
    "www.scribd.com", "issuu.com", "www.slideshare.net", "finance.yahoo.com",
    "uk.finance.yahoo.com", "www.reuters.com", "www.bloomberg.com", "www.ft.com",
    "seekingalpha.com", "drive.google.com", "web.archive.org", "www.prnewswire.com",
    # government namespaces
    "esma.europa.eu", "www.gov.uk",
]


@pytest.mark.parametrize("host", NOT_OWN)
def test_exchange_regulator_feed_and_aggregator_hosts_are_never_the_own_site(host):
    reason = countries.not_own_site_host(host)
    assert reason and "not the company's own site" in reason


def test_the_bot_banned_exchanges_say_so_in_the_reason():
    for host in ("www.nseindia.com", "www.hkexnews.hk", "www.sedarplus.ca", "www2.asx.com.au"):
        assert "forbid automated access" in countries.not_own_site_host(host)


def test_a_url_a_port_a_trailing_dot_and_capitals_are_still_the_host():
    """A caller that passes a URL where a host was meant must not be told the
    exchange is the company's own site."""
    for value in ("https://www.nseindia.com/companies-listing/corporate-filings-annual-reports",
                  "WWW.ASX.COM.AU:443", "www.sec.gov.", "http://user@efts.sec.gov/LATEST"):
        assert countries.not_own_site_host(value), value
    # no host at all is never vouched for as the company's own
    for value in ("", None, "https://[broken"):
        assert countries.not_own_site_host(value) == "no host to judge"


@pytest.mark.parametrize("value", [
    "www1.hkexnews\u3002hk",
    "https://www1.hkexnews\u3002hk/listedco/listconews/sehk/2026/0425/2026042500999.pdf",
    "https://www1.hkexnews\uff0ehk/x.pdf", "www.nseindia\uff61com", "WWW.SEC\u3002GOV\u3002",
    "https://www.ASX\u3002com\uff0eau/asxpdf/2026/ar.pdf",
])
def test_an_ideographic_or_fullwidth_dot_is_the_dot_the_fetcher_sends(value):
    """Fix list F4. httpx folds U+3002, U+FF0E and U+FF61 into "." when it
    encodes a host, so www1.hkexnews<U+3002>hk is HKEXnews on the wire. Read
    with the dot unfolded it passed check 3, and the fetcher went to HKEXnews
    for its robots.txt and its home page."""
    reason = countries.not_own_site_host(value)
    assert reason and "not the company's own site" in reason, value


@pytest.mark.parametrize("value, expected", [
    ("www1.hkexnews\u3002hk", "hkexnews.hk"),
    ("https://ir.halvorsen\uff0eco\uff61uk./reports", "halvorsen.co.uk"),
    ("https://WWW.M\u00fcnchener-R\u00fcck.DE/ir", "xn--mnchener-rck-dlbj.de"),
])
def test_registrable_domain_reads_the_host_the_fetcher_sends(value, expected):
    assert countries.registrable_domain(value) == expected


@pytest.mark.parametrize("url", [
    "https://www1.hkexnews\u3002hk/x.pdf", "https://WWW.M\u00fcnchener-R\u00fcck.DE/ir",
    "https://b\u00fccher.example\uff0ede./ar.pdf", "https://xn--mnchen-3ya.de/",
    "https://IR.Halvorsen.co.uk./reports", "https://www.sec\uff61gov/cgi-bin/browse-edgar",
])
def test_the_host_judged_is_the_host_the_fetcher_contacts(url):
    # Cross-checked against httpx itself, the client the fetcher sends with: a
    # host compared in any other spelling is a host nobody contacts.
    wire = httpx.URL(url).raw_host.decode("ascii").rstrip(".")
    assert countries.registrable_domain(url) == countries.registrable_domain(wire)
    assert countries.not_own_site_host(url) == countries.not_own_site_host(wire)


@pytest.mark.parametrize("value", ["https://\uff48\uff4b\uff45\uff58\uff4e\uff45\uff57\uff53.hk/x.pdf",
                                   "www.hkex\u00ad\u0301news.hk"])
def test_a_host_the_fetcher_could_not_contact_is_never_vouched_for(value):
    # httpx refuses a host IDNA cannot encode (full-width letters, a lone
    # combining mark), so the fetcher would never reach it; nor is it the
    # company's own site.
    assert countries.not_own_site_host(value) == "no host to judge"


@pytest.mark.parametrize("host", [
    "nseindia.com.evil.io", "mynseindia.com", "asx.com.au.example.net", "sec.gov.phish.io",
    "morningstar.com.evil.io", "scribd.com-docs.net", "microsoft.com",
])
def test_a_lookalike_is_not_mistaken_for_the_host_it_imitates(host):
    """Matched on a dot boundary. Whether a lookalike is the company's site is
    the proof test's question; it is certainly not NSE's site."""
    assert countries.not_own_site_host(host) is None


@pytest.mark.parametrize("host", [
    "www.ril.com", "www.hsbc.com", "investors.bhp.com", "www.tcs.com", "www.aramco.com",
    "www.adnoc.ae", "www.siemens.com", "www.dnb.no", "www.hkexgroup.com", "ir.tencent.com",
])
def test_company_sites_are_not_flagged(host):
    assert countries.not_own_site_host(host) is None


@pytest.mark.parametrize("host,expected", [
    ("investors.hsbc.co.uk", "hsbc.co.uk"), ("www.asx.com.au", "asx.com.au"),
    ("www.toyota.co.jp", "toyota.co.jp"), ("www.samsung.co.kr", "samsung.co.kr"),
    ("ri.petrobras.com.br", "petrobras.com.br"), ("www.sail.co.in", "sail.co.in"),
    ("www.hkexnews.hk", "hkexnews.hk"), ("www.boc.com.hk", "boc.com.hk"),
    ("www.sinopec.com.cn", "sinopec.com.cn"), ("www.sabic.com.sa", "sabic.com.sa"),
    ("www.adnoc.ae", "adnoc.ae"), ("www.sasol.co.za", "sasol.co.za"),
    ("www.dbs.com.sg", "dbs.com.sg"), ("www.maybank.com.my", "maybank.com.my"),
    ("www.ptt.co.th", "ptt.co.th"), ("www.koc.com.tr", "koc.com.tr"),
    ("www.cemex.com.mx", "cemex.com.mx"), ("efts.sec.gov", "sec.gov"),
    ("api.company-information.service.gov.uk", "company-information.service.gov.uk"),
    ("co.uk", "co.uk"), ("localhost", "localhost"), ("10.0.0.1", "10.0.0.1"),
    ("https://IR.Example.COM:8443/reports", "example.com"), ("global.toyota", "global.toyota"),
])
def test_registrable_domain(host, expected):
    assert countries.registrable_domain(host) == expected


# Shared hosting (fix list B3): a tenant's host, and the key it must have.
SHARED_HOSTING = [
    ("mandant-eins-ir.azurewebsites.net", "mandant-eins-ir.azurewebsites.net"),
    ("acme-ir.scm.azurewebsites.net", "acme-ir.scm.azurewebsites.net"),
    ("acme-ir.cloudapp.net", "acme-ir.cloudapp.net"),
    ("acme-ir.westeurope.cloudapp.azure.com", "acme-ir.westeurope.cloudapp.azure.com"),
    ("acmeir.blob.core.windows.net", "acmeir.blob.core.windows.net"),
    ("acmeir.web.core.windows.net", "acmeir.web.core.windows.net"),
    ("acmeir.z6.web.core.windows.net", "acmeir.z6.web.core.windows.net"),
    ("ir.acme.azureedge.net", "acme.azureedge.net"),
    ("d1a2b3c4d5e6f7.cloudfront.net", "d1a2b3c4d5e6f7.cloudfront.net"),
    ("acme-ir.s3.amazonaws.com", "acme-ir.s3.amazonaws.com"),
    ("acme-ir.s3.eu-west-1.amazonaws.com", "acme-ir.s3.eu-west-1.amazonaws.com"),
    ("acme-ir.s3-eu-west-1.amazonaws.com", "acme-ir.s3-eu-west-1.amazonaws.com"),
    ("acme-ir.s3-website-us-east-1.amazonaws.com", "acme-ir.s3-website-us-east-1.amazonaws.com"),
    ("acme-ir.s3-website.eu-central-1.amazonaws.com",
     "acme-ir.s3-website.eu-central-1.amazonaws.com"),
    ("acme-ir.s3.dualstack.ap-southeast-1.amazonaws.com",
     "acme-ir.s3.dualstack.ap-southeast-1.amazonaws.com"),
    # a bucket named after the company's domain: the bucket is the tenant, dots and all
    ("ir.acme.com.s3.amazonaws.com", "ir.acme.com.s3.amazonaws.com"),
    ("www.acme.com.s3-website-us-east-1.amazonaws.com",
     "www.acme.com.s3-website-us-east-1.amazonaws.com"),
    ("acme-ir.eu-west-1.elasticbeanstalk.com", "acme-ir.eu-west-1.elasticbeanstalk.com"),
    ("acme-ir.elasticbeanstalk.com", "acme-ir.elasticbeanstalk.com"),
    ("acme-ir.herokuapp.com", "acme-ir.herokuapp.com"),
    ("acme-ir.github.io", "acme-ir.github.io"),
    ("acme-ir.gitlab.io", "acme-ir.gitlab.io"),
    ("acme-ir.netlify.app", "acme-ir.netlify.app"),
    ("acme-ir.vercel.app", "acme-ir.vercel.app"),
    ("preview.acme-ir.pages.dev", "acme-ir.pages.dev"),
    ("reports.acme-ir.workers.dev", "acme-ir.workers.dev"),
    ("acme-ir.web.app", "acme-ir.web.app"),
    ("acme-ir.firebaseapp.com", "acme-ir.firebaseapp.com"),
    ("acme-ir.appspot.com", "acme-ir.appspot.com"),
    ("acmeir.wixsite.com", "acmeir.wixsite.com"),
    ("acme-ir.squarespace.com", "acme-ir.squarespace.com"),
    ("acmeir.wordpress.com", "acmeir.wordpress.com"),
    ("acmeir.files.wordpress.com", "acmeir.files.wordpress.com"),
    ("acmeir.blogspot.com", "acmeir.blogspot.com"),
    ("acmeir.blogspot.co.uk", "acmeir.blogspot.co.uk"),
    ("acme.sharepoint.com", "acme.sharepoint.com"),
    ("acme-ir.myshopify.com", "acme-ir.myshopify.com"),
    ("acme-ir.fly.dev", "acme-ir.fly.dev"),
    ("acme-ir.onrender.com", "acme-ir.onrender.com"),
    # fix list D5: the platforms the round-three review found still keyed
    # together (q4). Each was seen failing first, e.g. "z01.azurefd.net" and
    # "amazonaws.com" as the key of every tenant.
    ("acme-ir-x1.z01.azurefd.net", "acme-ir-x1.z01.azurefd.net"),   # Azure Front Door
    ("acme-ir.azurefd.net", "acme-ir.azurefd.net"),                 # Front Door (classic)
    ("acme-ir-abc123-ew.a.run.app", "acme-ir-abc123-ew.a.run.app"), # Google Cloud Run
    ("acme-ir-123456789.europe-west1.run.app", "acme-ir-123456789.europe-west1.run.app"),
    ("acme-ir-7xk2q.ondigitalocean.app", "acme-ir-7xk2q.ondigitalocean.app"),
    ("acme-ag.jimdofree.com", "acme-ag.jimdofree.com"),             # Jimdo
    ("acme-ag.jimdosite.com", "acme-ag.jimdosite.com"),
    ("acme-ir.hs-sites.com", "acme-ir.hs-sites.com"),               # HubSpot CMS
    ("acme-ir.godaddysites.com", "acme-ir.godaddysites.com"),
    ("acme-ir.notion.site", "acme-ir.notion.site"),
    ("abc123defg.execute-api.eu-west-1.amazonaws.com",              # API Gateway, by region
     "abc123defg.execute-api.eu-west-1.amazonaws.com"),
    ("abc123defg.execute-api.us-gov-west-1.amazonaws.com",
     "abc123defg.execute-api.us-gov-west-1.amazonaws.com"),
    # fix list R5-4: the round-four review's IR platforms, CDNs, app hosts and
    # Salesforce sites, each seen failing first keyed as its platform (s4:
    # "q4web.com" for every issuer on it). From memory, unverified.
    ("acme-eins.q4web.com", "acme-eins.q4web.com"),                 # Q4's IR sites
    ("acme.investorroom.com", "acme.investorroom.com"),             # Cision IR pages
    ("acme.mediaroom.com", "acme.mediaroom.com"),
    ("ir.acme.gcs-web.com", "acme.gcs-web.com"),
    ("acme-ir.akamaized.net", "acme-ir.akamaized.net"),             # Akamai
    ("acme-ir.b-cdn.net", "acme-ir.b-cdn.net"),                     # Bunny CDN
    ("acmeir.wpengine.com", "acmeir.wpengine.com"),                 # WP Engine
    ("live-acme-ir.pantheonsite.io", "live-acme-ir.pantheonsite.io"),
    ("us-central1-acme-ir.cloudfunctions.net", "us-central1-acme-ir.cloudfunctions.net"),
    ("acme-ir.azure-api.net", "acme-ir.azure-api.net"),             # Azure API Management
    ("acme-ir.hs-sites-eu1.com", "acme-ir.hs-sites-eu1.com"),       # HubSpot CMS, EU
    ("acme.my.site.com", "acme.my.site.com"),                       # Salesforce sites
]


def _another_tenant(key: str) -> str:
    """The same platform, somebody else's name on it."""
    return "somebody-else." + key.split(".", 1)[1]


@pytest.mark.parametrize("host, expected", SHARED_HOSTING, ids=[h for h, _ in SHARED_HOSTING])
def test_on_shared_hosting_the_tenant_is_the_site_not_the_platform(host, expected):
    """B3. With no private suffixes, every tenant of azurewebsites.net, github.io
    or cloudfront.net had the key of the platform, so check 3 accepted a
    redirect from the entity's own app to any other tenant's as "the entity's
    own site". The key is now the tenant, and the next tenant is another site."""
    assert countries.registrable_domain(host) == expected
    other = _another_tenant(expected)
    assert countries.registrable_domain(other) == other
    assert countries.registrable_domain(other) != countries.registrable_domain(host)


@pytest.mark.parametrize("host", [
    "s3.amazonaws.com", "s3.eu-west-1.amazonaws.com", "s3-website-us-east-1.amazonaws.com",
    "storage.googleapis.com", "azurewebsites.net", "blob.core.windows.net", "github.io",
    "cloudfront.net", "pages.dev", "files.wordpress.com",
    # fix list D5
    "azurefd.net", "z01.azurefd.net", "run.app", "a.run.app", "europe-west1.run.app",
    "ondigitalocean.app", "jimdofree.com", "hs-sites.com", "godaddysites.com", "notion.site",
    "execute-api.eu-west-1.amazonaws.com",
    # fix list R5-4
    "q4web.com", "investorroom.com", "mediaroom.com", "gcs-web.com", "akamaized.net",
    "b-cdn.net", "wpengine.com", "pantheonsite.io", "cloudfunctions.net", "azure-api.net",
    "hs-sites-eu1.com", "my.site.com",
])
def test_a_shared_host_with_no_tenant_in_its_name_is_never_the_own_site(host):
    """B3. A path-style bucket URL (https://s3.amazonaws.com/<bucket>/...) puts
    every tenant on ONE host, so no reading of the host can tell whose file it
    is; nor is a platform's own bare name anybody's investor site. Refused at
    check 3, where a reviewer's allowed host cannot widen it to every tenant."""
    assert countries.registrable_domain(host) == host
    reason = countries.not_own_site_host(host)
    assert reason and "not the company's own site" in reason, reason


@pytest.mark.parametrize("host", [
    "www.amazon.com", "www.github.com", "aws.amazon.com", "www.wordpress.org",
    "www.acme-pages.dev", "investors.vercel.com",
    # D5 and D6 name these platforms' tenant suffixes and file hosts, not them
    "www.godaddy.com", "investors.godaddy.com", "www.digitalocean.com", "www.notion.so",
    "cloud.google.com", "investors.shopify.com", "www.shopify.com", "ir.hubspot.com",
    "www.q4inc.com", "investors.wix.com", "www.contentful.com",
    # R5-4 names Salesforce's tenant suffix and these hosts' file hosts, not them
    "www.salesforce.com", "investor.salesforce.com", "investors.dropbox.com", "www.box.com",
    "firebase.google.com",
])
def test_the_platform_companies_own_sites_are_ordinary_sites(host):
    """MUST KEEP HOLDING (B3). The list names the tenant suffixes, not the
    platforms: Amazon's or GitHub's own site is keyed like any other."""
    assert countries.not_own_site_host(host) is None
    labels = host.split(".")
    assert countries.registrable_domain(host) == ".".join(labels[-2:])


# Fix list D6: file hosts that serve MANY tenants' files under ONE host name,
# the tenant named only in the path (s2.q4cdn.com/<issuer id>/files/...,
# sites.google.com/view/<site>, cdn.shopify.com/s/files/1/<shop>/...). No reading
# of the host can say whose file it is.
MULTI_TENANT_FILE_HOSTS = [
    "s1.q4cdn.com", "s2.q4cdn.com", "s3.q4cdn.com", "s4.q4cdn.com", "q4cdn.com",
    "sites.google.com", "cdn.shopify.com", "static1.squarespace.com", "static.squarespace.com",
    "images.squarespace-cdn.com", "static.wixstatic.com", "docs.wixstatic.com",
    "uploads-ssl.webflow.com", "assets.website-files.com", "cdn.prod.website-files.com",
    "cdn2.hubspot.net", "f.hubspotusercontent00.net", "f.hubspotusercontent40.net",
    "assets.ctfassets.net", "downloads.ctfassets.net", "cdn.sanity.io", "res.cloudinary.com",
    "raw.githubusercontent.com", "S2.Q4CDN.COM.",
    # fix list R5-4: path-style file hosts (from memory, unverified)
    "www.dropbox.com", "dropbox.com", "app.box.com", "firebasestorage.googleapis.com",
    "img1.wsimg.com", "irp.cdn-website.com",
    "https://www.dropbox.com/scl/fi/abc123/annual-report-2025.pdf?dl=1",
    "https://s2.q4cdn.com/123456789/files/doc_financials/2025/ar/annual-report.pdf",
]


@pytest.mark.parametrize("host", MULTI_TENANT_FILE_HOSTS)
def test_a_file_host_that_puts_every_tenant_under_one_name_is_never_the_own_site(host):
    """D6. Like a path-style bucket (B3 deviation 3), these hosts put every
    tenant's files under one name. They were not refused, so a reviewer who
    allowed s2.q4cdn.com for one issuer allowed every issuer on it (q5)."""
    reason = countries.not_own_site_host(host)
    assert reason and "not the company's own site" in reason, reason


@pytest.mark.parametrize("host", ["s2.q4cdn.com", "sites.google.com", "cdn.shopify.com",
                                  "static1.squarespace.com"])
def test_a_reviewer_cannot_allow_a_multi_tenant_file_host(host):
    """D6, where it bites: the decide route's own validation refuses the host,
    so no reviewer verdict can open every tenant on it at once."""
    from pydantic import ValidationError
    from cam.services.retrieval.main import Decision

    with pytest.raises(ValidationError) as caught:
        Decision(id="item-1", verdict="allowed", allowed_hosts=[host])
    assert "cannot be allowed as the entity's own site" in str(caught.value)


@pytest.mark.parametrize("host, key", [
    ("acme-ir.myshopify.com", "acme-ir.myshopify.com"),
    ("acme-ir.squarespace.com", "acme-ir.squarespace.com"),
    ("acmeir.files.wordpress.com", "acmeir.files.wordpress.com"),
    ("acme.sharepoint.com", "acme.sharepoint.com"),
])
def test_a_tenant_named_in_the_host_on_those_platforms_is_still_a_site(host, key):
    """MUST KEEP HOLDING (D6). Only the hosts that name no tenant are refused;
    a tenant's own name under the same platform is keyed by the tenant."""
    assert countries.not_own_site_host(host) is None
    assert countries.registrable_domain(host) == key


def test_a_redirect_to_another_tenant_on_the_same_platform_is_never_sent(tmp_path, monkeypatch):
    """B3 through the whole engine, the reviewer's repro, and the one test in
    this file that runs a lookup: the key only matters where check 3 uses it.
    The company's report link on its own azurewebsites.net app redirects to
    another tenant's app. Before, both had the key "azurewebsites.net", so the
    file was fetched and filed with own_site passed as "the entity's own site
    (azurewebsites.net)". Now the hop is refused before anything is sent to it,
    and the same site's own report is still retrieved."""
    from tests.retrieval_harness import Harness, annual_report_pdf, outcome

    name, regno, host = "Mandant Eins Technik AG", "HRB 535353", "mandant-eins-ir.azurewebsites.net"
    other = "https://somebody-else.azurewebsites.net/files/annual-report-2025.pdf"

    (tmp_path / "redirect").mkdir()
    h = Harness(tmp_path / "redirect", monkeypatch)
    h.clear("DE")
    site = h.site(host, name, regno).publish()
    h.web.serve("https://somebody-else.azurewebsites.net/robots.txt", "User-agent: *\nAllow: /\n",
                content_type="text/plain")
    h.web.serve(site.report, "", status=302, headers={"location": other})
    h.web.serve(other, annual_report_pdf(name, regno), content_type="application/pdf")
    h.searches["annual_report"] = [site.page, site.report]
    lookup = h.lookup(legal_name=name, country="DE", registration_number=regno,
                      kinds=["annual_report"])
    assert h.web.to_host("somebody-else.azurewebsites.net") == 0
    assert outcome(lookup, "annual_report")["reason_code"] == "not_own_site"
    assert not any(r["checks"]["own_site"]["pass"] for r in h.receipts(lookup["id"]))

    (tmp_path / "own").mkdir()
    h = Harness(tmp_path / "own", monkeypatch)
    h.clear("DE")
    site = h.site(host, name, regno).publish()
    h.searches["annual_report"] = [site.page, site.report]
    lookup = h.lookup(legal_name=name, country="DE", registration_number=regno,
                      kinds=["annual_report"])
    assert outcome(lookup, "annual_report")["status"] == "retrieved"
    [receipt] = h.receipts(lookup["id"])
    assert receipt["checks"]["own_site"]["pass"] is True
    assert f"the entity's own site ({host})" in receipt["checks"]["own_site"]["detail"]


# ================================================================ §4 terms

BOILERPLATE = (
    "These terms of use govern your access to and use of this website. By accessing or "
    "using the website you agree to be bound by them. All content on this website, including "
    "text, graphics and logos, is protected by copyright and other intellectual property "
    "rights owned by the Company or its licensors. The information on this website is "
    "provided for general information only and does not constitute investment advice. We "
    "make no warranties or representations as to its accuracy or completeness and, to the "
    "extent permitted by law, accept no liability for any loss arising from its use. These "
    "terms are governed by the laws of England and Wales and the courts of England have "
    "exclusive jurisdiction.")

P, F, U = terms.PERMITTED, terms.FORBIDDEN, terms.UNCLEAR
HARD, SOFT = True, False

# (id, text, verdict, hard)
CORPUS = [
    # ---- permissive
    ("silent_uk_corporate", BOILERPLATE + "\nAnnual reports, results announcements and "
     "investor presentations may be downloaded from the Investors section.", P, SOFT),
    ("commercial_use_only_restriction", BOILERPLATE + "\nYou may not use the content of this "
     "website for commercial purposes without our prior written consent.", P, SOFT),
    ("explicit_automated_retrieval_allowed", BOILERPLATE + "\nAutomated retrieval of the "
     "documents published in our Investors section is permitted, provided that it respects "
     "our robots.txt file and does not place an unreasonable load on our servers.", P, SOFT),
    ("negated_ban_on_crawlers", BOILERPLATE + "\nWe do not prohibit search engines and other "
     "crawlers that comply with the robots exclusion standard from indexing this website.",
     P, SOFT),
    ("robots_may_index_but_no_republishing", BOILERPLATE + "\nSearch engine robots may index "
     "the pages of this website, but you must not republish its content without "
     "attribution.", P, SOFT),
    ("privacy_promise_is_not_a_ban", BOILERPLATE + "\nWe do not engage in data mining of the "
     "personal information of visitors to this website, and we will never sell it.", P, SOFT),
    ("email_harvesting_is_not_a_bot_ban", BOILERPLATE + "\nYou must not harvest or collect "
     "email addresses or other contact information of other users of this website.", P, SOFT),
    ("access_by_robots_txt", BOILERPLATE + "\nRobots and other automated agents may access "
     "this website only in accordance with the instructions in our robots.txt file.", P, SOFT),
    ("may_be_crawled", BOILERPLATE + "\nThe public pages of this website may be crawled by "
     "search engine robots.", P, SOFT),
    # ---- forbidden, in the phrasings real terms use
    ("retail_licence_excludes_robots", BOILERPLATE + "\nThis licence does not include any "
     "use of data mining, robots, or similar data gathering and extraction tools.", F, HARD),
    ("subject_to_approval", BOILERPLATE + "\nAny use of this website by automated means is "
     "subject to our prior written approval.", F, HARD),
    ("classic_deep_link_page_scrape", BOILERPLATE + "\nYou may not use any 'deep-link', "
     "'page-scrape', 'robot', 'spider' or other automatic device, program, algorithm or "
     "methodology, or any similar or equivalent manual process, to access, acquire, copy or "
     "monitor any portion of the Site.", F, HARD),
    ("lead_in_list", BOILERPLATE + "\nYou agree that you will not:\n- reproduce or "
     "redistribute the content for commercial gain;\n- use any robot, spider, scraper or "
     "other automated means to access the website for any purpose;\n- attempt to gain "
     "unauthorised access to the website.", F, HARD),
    ("passive_screen_scraping", BOILERPLATE + "\nThe use of automated systems or software to "
     "extract data from this website for commercial purposes ('screen scraping') is "
     "prohibited.", F, HARD),
    ("no_robots_determiner", BOILERPLATE + "\nNo robots, spiders or other automated tools may "
     "be used to access any part of this site.", F, HARD),
    ("uk_template_systematic_or_automated", BOILERPLATE + "\nYou must not conduct any "
     "systematic or automated data collection activities (including without limitation "
     "scraping, data mining, data extraction and data harvesting) on or in relation to our "
     "website without our express written consent.", F, HARD),
    ("imperative_do_not", BOILERPLATE + "\nDo not use bots, crawlers or scripts to download "
     "documents from this site.", F, HARD),
    ("consent_gated", BOILERPLATE + "\nCrawling or scraping this website by any automated "
     "means requires our prior written consent.", F, HARD),
    ("we_do_not_permit", BOILERPLATE + "\nWe do not permit the use of crawlers, scrapers or "
     "similar automated tools on this website.", F, HARD),
    ("the_information_provided", BOILERPLATE + "\nUse of robots to access the information "
     "provided on this website is prohibited.", F, HARD),
    ("german_ban", "Nutzungsbedingungen. Die Nutzung von Robotern, Spidern, Crawlern oder "
     "sonstigen automatisierten Verfahren zum Abruf von Inhalten dieser Website ist "
     "untersagt.", F, HARD),
    ("french_ban", "Conditions d'utilisation. Il est interdit d'utiliser des robots, des "
     "aspirateurs de sites ou tout autre moyen automatisé pour extraire le contenu du présent "
     "site.", F, HARD),
    ("spanish_ban", "Aviso legal. Queda prohibido el uso de robots, arañas o cualquier otro "
     "medio automatizado para acceder a este sitio web.", F, HARD),
    ("japanese_ban", "ご利用にあたって\n本サイトに対して、ロボット、クローラー等の自動化された手段を"
     "用いてアクセスすることを禁止します。", F, HARD),
    ("chinese_ban", "网站使用条款\n未经本公司书面许可，任何人不得使用爬虫、机器人或其他自动化程序抓取本网站内容。",
     F, HARD),
    ("korean_ban", "이용약관\n회사의 사전 승낙 없이 로봇, 크롤러 등 자동화된 수단을 이용하여 본 사이트의 정보를 "
     "수집하는 행위를 금지합니다.", F, HARD),
    ("arabic_ban", "الشروط والأحكام\nيحظر استخدام الروبوتات أو برامج الزحف أو أي وسائل آلية أخرى "
     "للوصول إلى محتوى هذا الموقع.", F, HARD),
    # ---- hard unclear: the spec's "personal use only", and its kin
    ("personal_non_commercial_only", BOILERPLATE + "\nYou may view, download and print "
     "material from this website for your personal, non-commercial use only.", U, HARD),
    ("uk_template_personal_use", BOILERPLATE + "\nYou may print off one copy, and may "
     "download extracts, of any page(s) from our site for your personal use and you may draw "
     "the attention of others within your organisation to content posted on our site.",
     U, HARD),
    ("german_personal_use", "Rechtliche Hinweise. Die Inhalte dieser Website dürfen "
     "ausschließlich für den persönlichen Gebrauch heruntergeladen werden.", U, HARD),
    ("japanese_personal_use", "サイトのご利用について\n本サイトのコンテンツは、個人的な利用の範囲内でのみ"
     "ご利用いただけます。", U, HARD),
    ("retail_licence_personal_use", BOILERPLATE + "\nWe grant you a limited licence to "
     "access and make personal use of this website and not to modify any part of it.",
     U, HARD),
    ("interface_only", BOILERPLATE + "\nYou agree not to access the Site by any means other "
     "than through the interface that is provided by the Company for use in accessing the "
     "Site.", U, HARD),
    ("systematic_extraction", BOILERPLATE + "\nYou may not systematically extract or "
     "re-utilise substantial parts of the content of this website without our prior written "
     "consent.", U, HARD),
    # ---- soft unclear: the reader cannot tell, and a model may help (§6 layer 1)
    ("vague_throttling", BOILERPLATE + "\nWe reserve the right to block or throttle automated "
     "requests that we consider excessive.", U, SOFT),
    ("incorporated_aup", BOILERPLATE + "\nYour use of this website is also subject to our "
     "Acceptable Use Policy, which forms part of these terms.", U, SOFT),
    ("italian_silent", "Condizioni d'uso. Le presenti condizioni disciplinano l'accesso al sito "
     "e il suo utilizzo. Tutti i contenuti del sito sono protetti dal diritto d'autore. Le "
     "informazioni pubblicate hanno carattere puramente informativo e non costituiscono "
     "consulenza in materia di investimenti. La società non si assume alcuna responsabilità "
     "per eventuali danni derivanti dall'uso del sito. Le presenti condizioni sono regolate "
     "dalla legge italiana e per ogni controversia è competente in via esclusiva il foro di "
     "Milano. Le relazioni finanziarie annuali sono disponibili nella sezione Investitori.",
     U, SOFT),
    ("korean_silent", "이용약관\n본 웹사이트의 모든 콘텐츠는 저작권법에 의해 보호됩니다. 본 웹사이트의 정보는 일반적인 "
     "정보 제공을 목적으로 하며 투자 권유가 아닙니다.", U, SOFT),
    ("empty", "", U, SOFT),
    ("too_short", "Terms of use. Copyright 2026 Acme plc. All rights reserved.", U, SOFT),
    ("not_terms_at_all", "Welcome to Acme Holdings. We design, build and operate bridges, "
     "tunnels and roads across three continents, and our people are proud of every one of "
     "them. Read our latest annual report and investor presentation to find out how we "
     "performed this year, meet our leadership team, explore our projects in Europe, Asia "
     "and the Americas, and discover the careers we offer to engineers, planners and "
     "graduates who want to shape the places where people live and work.", U, SOFT),
]


def test_the_corpus_is_big_enough_to_mean_something():
    assert len(CORPUS) >= 20
    assert {v for _i, _t, v, _h in CORPUS} == {P, F, U}


@pytest.mark.parametrize("case_id,text,verdict,hard", CORPUS, ids=[c[0] for c in CORPUS])
def test_the_deterministic_reader_on_real_world_wording(case_id, text, verdict, hard):
    reading = terms.read_terms_deterministic(text)
    assert (reading.verdict, reading.hard) == (verdict, hard), reading
    assert reading.method == "deterministic"
    if verdict == F:
        assert reading.quote, "a prohibition is quoted, so the receipt shows what decided"


def test_a_commercial_use_restriction_is_named_but_decides_nothing():
    """§4 note: the commercial-use check was removed by decision. It must not
    fail a site on its own — and the receipt should still say it was there."""
    text = dict((c[0], c[1]) for c in CORPUS)["commercial_use_only_restriction"]
    reading = terms.read_terms_deterministic(text)
    assert reading.verdict == P
    assert "commercial" in reading.reason and "not an automated check" in reading.reason


def test_a_prohibition_beats_a_permission_elsewhere_in_the_terms():
    text = (BOILERPLATE + "\nAnnual reports may be downloaded freely.\nAny use of robots, "
            "spiders or scrapers on this website is strictly prohibited.")
    assert terms.read_terms_deterministic(text).verdict == F


def test_typography_does_not_hide_a_prohibition():
    text = BOILERPLATE + "\nYou can\u2019t use bots\u00a0or crawlers on\u2011this site."
    assert terms.read_terms_deterministic(text).verdict == F


def test_a_list_does_not_lend_its_not_to_the_next_paragraph():
    """The lead-in carries onto its items only. A permission after the list is
    read on its own."""
    text = (BOILERPLATE + "\nYou must not:\n- copy our logos;\n- frame this website.\n\n"
            "Search engine robots may index the public pages of this website.")
    assert terms.read_terms_deterministic(text).verdict == P


# ------------------------------------------------------------- combine

def _r(verdict, confidence=0.9, hard=False, method="deterministic", reason="r", quote=""):
    return TermsReading(verdict=verdict, reason=reason, quote=quote, method=method,
                        confidence=confidence, hard=hard)


DETS = {
    "permitted": _r(P, 0.85),
    "unclear_soft": _r(U, 0.0, hard=False),
    "unclear_hard": _r(U, 0.9, hard=True),
    "forbidden": _r(F, 0.95, hard=True),
    "forbidden_marked_soft": _r(F, 0.95, hard=False),
    "garbage_verdict": _r("maybe", 0.9, hard=False),
}
MODELS = {
    "none": None,
    "permitted_confident": _r(P, 0.92, method="model"),
    "permitted_at_floor": _r(P, 0.80, method="model"),
    "permitted_weak": _r(P, 0.79, method="model"),
    "unclear_some": _r(U, 0.6, method="model"),
    "unclear_zero": _r(U, 0.0, method="model"),
    "forbidden": _r(F, 0.7, method="model"),
    "forbidden_unsure": _r(F, 0.05, method="model"),
    "out_of_set": _r("allowed", 0.99, method="model"),
}

# Every cell of the table in `combine`'s docstring. (verdict, hard)
EXPECTED = {
    "permitted": {"none": (P, False), "permitted_confident": (P, False),
                  "permitted_at_floor": (P, False), "permitted_weak": (P, False),
                  "unclear_some": (U, False), "unclear_zero": (P, False),
                  "forbidden": (F, True), "forbidden_unsure": (F, True),
                  "out_of_set": (P, False)},
    "unclear_soft": {"none": (U, False), "permitted_confident": (P, False),
                     "permitted_at_floor": (P, False), "permitted_weak": (U, False),
                     "unclear_some": (U, False), "unclear_zero": (U, False),
                     "forbidden": (F, True), "forbidden_unsure": (F, True),
                     "out_of_set": (U, False)},
    "unclear_hard": {m: (U, True) for m in MODELS} | {"forbidden": (F, True),
                                                     "forbidden_unsure": (F, True)},
    "forbidden": {m: (F, True) for m in MODELS},
    "forbidden_marked_soft": {m: (F, True) for m in MODELS},
    "garbage_verdict": {m: (U, True) for m in MODELS} | {"forbidden": (F, True),
                                                        "forbidden_unsure": (F, True)},
}


@pytest.mark.parametrize("det_key,model_key",
                         list(itertools.product(DETS, MODELS)),
                         ids=[f"{d}+{m}" for d, m in itertools.product(DETS, MODELS)])
def test_combine_every_cell(det_key, model_key):
    out = terms.combine(DETS[det_key], MODELS[model_key], floor=0.8)
    assert (out.verdict, out.hard) == EXPECTED[det_key][model_key], out
    if MODELS[model_key] is None or model_key in ("unclear_zero", "out_of_set"):
        # no reading: the deterministic reading stands, untouched
        if det_key in ("permitted", "unclear_soft", "unclear_hard", "forbidden"):
            assert out == DETS[det_key]
    else:
        assert out.method == "combined"


_SEVERITY = {P: 0, U: 1, F: 2}


def test_the_model_can_never_upgrade_a_hard_reading_or_anything_forbidden():
    """Exhaustive over verdicts, confidences — including values no well-behaved
    caller sends — and floors. A hard or forbidden reading only ever comes back
    as strict or stricter, and a soft unclear only ever becomes permitted on a
    confident permitted."""
    confidences = [-5.0, 0.0, 0.01, 0.49, 0.5, 0.79, 0.8, 0.81, 1.0, 7.0, math.nan,
                   math.inf, "0.99", "high", None]
    floors = [None, -1.0, 0.0, 0.3, 0.5, 0.8, 0.95, 1.0, 3.0, math.nan, "x"]
    verdicts = [P, U, F, "allowed", "", "PERMITTED"]
    for det in (_r(U, 0.9, hard=True), _r(F, 0.95, hard=True), _r(F, 0.95, hard=False)):
        for verdict, conf, floor in itertools.product(verdicts, confidences, floors):
            out = terms.combine(det, _r(verdict, conf, method="model"), floor=floor)
            assert _SEVERITY[out.verdict] >= _SEVERITY[det.verdict], (det, verdict, conf)
            assert out.hard
    for verdict, conf, floor in itertools.product(verdicts, confidences, floors):
        out = terms.combine(_r(U, 0.0), _r(verdict, conf, method="model"), floor=floor)
        if out.verdict == P:
            assert verdict == P
            assert terms._clamp(conf) >= max(terms._floor(floor), terms.MIN_FLOOR)


def test_a_floor_below_one_half_is_not_honoured():
    """A configured floor of 0.1 would let a model that thinks permission less
    likely than not grant it."""
    soft = _r(U, 0.0)
    assert terms.combine(soft, _r(P, 0.4, method="model"), floor=0.1).verdict == U
    assert terms.combine(soft, _r(P, 0.55, method="model"), floor=0.1).verdict == P
    assert terms.combine(soft, _r(P, 0.7, method="model"), floor=math.nan).verdict == U
    # not a probability, so not a permission
    for odd in (math.inf, True, "certain"):
        assert terms.combine(soft, _r(P, odd, method="model")).verdict == U, odd


def test_an_upgrade_carries_the_model_quote_and_says_it_came_from_the_model():
    out = terms.combine(_r(U, 0.0, reason="not English"),
                        _r(P, 0.9, method="model", quote="Les robots sont autorisés.",
                           reason="the terms allow robots"))
    assert (out.verdict, out.method) == (P, "combined")
    assert out.quote == "Les robots sont autorisés."
    assert "model" in out.reason and "0.90" in out.reason


def test_model_reading_repeats_the_closed_set():
    assert terms.model_reading(None) is None
    assert terms.model_reading({"verdict": "allowed", "confidence": 1}).verdict == U
    assert terms.model_reading({"verdict": "allowed", "confidence": 1}).confidence == 0.0
    good = terms.model_reading({"verdict": "Permitted", "confidence": 3, "quote": "q"})
    assert (good.verdict, good.confidence, good.method, good.hard) == (P, 1.0, "model", False)


def test_offline_the_model_rung_changes_nothing():
    """The offline provider answers unclear at 0.0. Read through model_reading
    and combine, that is no reading: every deterministic verdict stands."""
    offline = terms.model_reading({"verdict": "unclear", "confidence": 0.0, "quote": "",
                                   "reason": "offline", "language": ""})
    for _i, text, verdict, hard in CORPUS:
        det = terms.read_terms_deterministic(text)
        assert terms.combine(det, offline) == det


# ---------------------------------------------------------- terms links

def test_find_terms_links_ranks_terms_over_legal_over_a_bare_footer_link():
    html = """<html><head><base href="https://www.acme.example/en/"></head><body>
      <a href="/privacy">Privacy policy</a>
      <a href="legal/notice">Legal notice</a>
      <a href="https://www.acme.example/terms#top">Terms</a>
      <a href="/en/terms-of-use">Terms of Use</a>
      <a href="javascript:void(0)">Terms of use</a>
      <a href="mailto:ir@acme.example">Contact</a>
      <a href="/cookies">Cookie settings</a>
      <a href="/nutzungsbedingungen">Nutzungsbedingungen</a>
      <a href="/en/terms-of-use">Terms of Use</a>
    </body></html>"""
    links = terms.find_terms_links(html, "https://www.acme.example/en/investors")
    assert links[:2] == ["https://www.acme.example/en/terms-of-use",
                         "https://www.acme.example/nutzungsbedingungen"]
    assert "https://www.acme.example/en/legal/notice" in links   # resolved against <base>
    assert "https://www.acme.example/terms" in links             # fragment dropped
    assert not any("privacy" in u or "cookies" in u for u in links)
    assert links.index("https://www.acme.example/en/legal/notice") < links.index(
        "https://www.acme.example/terms")


def test_find_terms_links_survives_broken_markup():
    assert terms.find_terms_links("<a href='/terms'>Terms of use", "https://x.example/") == [
        "https://x.example/terms"]
    assert terms.find_terms_links("", "https://x.example/") == []


# ================================================================ §3 proof

def test_normalise_identifier():
    assert proof.normalise_identifier("CHE-123.456.789") == "CHE123456789"
    assert proof.normalise_identifier(" l17110mh1973plc019786 ") == "L17110MH1973PLC019786"
    assert proof.normalise_identifier("４９ ００４") == "49004"


def test_the_site_must_show_name_and_identifier():
    page = ("Reliance Industries Ltd. | Investor Relations | Annual Reports\n"
            "CIN: L17110MH1973PLC019786 | NSE: RELIANCE | BSE: 500325")
    ok = proof.page_proves_entity(page, legal_name="Reliance Industries Limited",
                                  identifiers=["L17110MH1973PLC019786"])
    assert ok.ok and ok.name_found and ok.identifier_found == "L17110MH1973PLC019786"
    name_only = proof.page_proves_entity("Reliance Industries Limited annual report",
                                         legal_name="Reliance Industries Limited",
                                         identifiers=["L17110MH1973PLC019786"])
    assert not name_only.ok and name_only.name_found and name_only.identifier_found is None
    number_only = proof.page_proves_entity("CIN L17110MH1973PLC019786",
                                           legal_name="Reliance Industries Limited",
                                           identifiers=["L17110MH1973PLC019786"])
    assert not number_only.ok and "exact legal name" in number_only.reason


def test_a_lookalike_with_the_name_and_another_number_fails():
    page = "Acme Holdings plc — registered in England and Wales, company number 09876543"
    result = proof.page_proves_entity(page, legal_name="Acme Holdings plc",
                                      identifiers=["01234567"])
    assert not result.ok and result.name_found


def test_a_near_name_is_not_the_exact_name():
    page = "Acme Holding plc. Company number 01234567"
    assert not proof.page_proves_entity(page, legal_name="Acme Holdings plc",
                                        identifiers=["01234567"]).ok


@pytest.mark.parametrize("legal_name,page_name", [
    ("Marks and Spencer Group plc", "MARKS & SPENCER GROUP P.L.C."),
    ("Banco Santander, S.A.", "Banco Santander SA"),
    ("HSBC Holdings plc", "HSBC Holdings Public Limited Company"),
    ("Novo Nordisk A/S", "Novo Nordisk AS"),
    ("PTT Public Company Limited", "PTT PCL"),
    ("Tesco PLC", "Tesco\u00a0plc"),
])
def test_exact_through_typography_and_legal_form_abbreviations(legal_name, page_name):
    page = f"{page_name} — company number 00445790"
    assert proof.page_proves_entity(page, legal_name=legal_name,
                                    identifiers=["00445790"]).ok


def test_identifier_separators_and_leading_zeros():
    page = "Registered in England, Number 445790. ABN 49 004 028 077."
    assert proof._find_identifier(page, ["00445790"])[0] == "00445790"
    assert proof._find_identifier(page, ["49004028077"])[0] == "49004028077"
    # not inside a longer number
    assert proof._find_identifier("ref 14457901", ["445790"])[0] is None
    # a short stock code matches only as written: "5" is on every page
    assert proof._find_identifier("Stock code: 0005", ["0005"])[0] == "0005"
    assert proof._find_identifier("5 reasons to invest", ["0005"])[0] is None


def test_an_identifier_too_short_to_prove_anything_is_not_usable():
    result = proof.page_proves_entity("AB Foods AB", legal_name="AB Foods",
                                      identifiers=["AB", "", None])
    assert not result.ok and "long enough" in result.reason


def test_non_latin_name_or_page_is_proved_by_the_identifier_alone():
    """§3: names may be in a non-Latin script; match on the number."""
    jp_page = "トヨタ自動車株式会社 投資家情報 証券コード：７２０３ 有価証券報告書"
    assert proof.page_proves_entity(jp_page, legal_name="TOYOTA MOTOR CORPORATION",
                                    identifiers=["7203"]).ok
    en_page = "Toyota Motor Corporation — Investor Relations — securities code 7203"
    assert proof.page_proves_entity(en_page, legal_name="トヨタ自動車株式会社",
                                    identifiers=["7203"]).ok
    assert not proof.page_proves_entity(jp_page, legal_name="トヨタ自動車株式会社",
                                        identifiers=["9999"]).ok


def test_the_document_must_name_the_entity():
    assert proof.document_names_entity("Annual Report 2025 of Acme Holdings plc",
                                       legal_name="Acme Holdings plc", identifiers=[]).ok
    assert proof.document_names_entity("Company number 01234567 — annual report",
                                       legal_name="Acme Holdings plc",
                                       identifiers=["01234567"]).ok
    wrong = proof.document_names_entity("Annual Report 2025 of Other Group plc",
                                        legal_name="Acme Holdings plc",
                                        identifiers=["01234567"])
    assert not wrong.ok


# ============================================================ §3 confirm

def test_html_to_text_drops_script_and_style_and_keeps_cells_apart():
    html = """<html><head><title>Annual Report 2025</title>
      <style>.x{color:red}</style><script>var revenue = 999999;</script></head>
      <body><h1>Consolidated income statement</h1>
      <table><tr><th></th><th>2025</th><th>2024</th></tr>
      <tr><td>Revenue</td><td>1,234.5</td><td>1,100.2</td></tr>
      <tr><td><p>Operating</p><p>profit</p></td><td>210</td><td>(15)</td></tr></table>
      <p>Revenue&nbsp;grew &amp; margins held.<br/>Second line</p>
      <ul><li>One</li><li>Two</li></ul>
      <noscript>Enable JavaScript to see the chart.</noscript>
      </body></html>"""
    text = confirm.html_to_text(html)
    assert "999999" not in text and "color:red" not in text
    assert "Revenue | 1,234.5 | 1,100.2" in text
    assert "| 2025 | 2024" in text
    assert "Operating profit | 210 | (15)" in text
    assert "Revenue grew & margins held.\nSecond line" in text
    assert "- One\n- Two" in text
    assert text.startswith("Annual Report 2025")
    assert "Enable JavaScript" in text   # the fetcher runs no JavaScript: this IS the page


def test_a_row_without_its_table_still_separates_its_cells():
    assert confirm.html_to_text("<tr><td>EBITDA</td><td>412</td></tr>") == "EBITDA | 412"


def test_html_to_text_keeps_hidden_clauses_and_drops_the_ixbrl_header():
    html = """<div style="display:none"><ix:header><ix:hidden>ctx-123 usd</ix:hidden>
      </ix:header></div>
      <div class="accordion"><div style="display: none">You may not use robots or
      spiders on this website.</div></div><pre>Revenue      1,234
Cost           987</pre>"""
    text = confirm.html_to_text(html)
    assert "ctx-123" not in text
    assert "You may not use robots or spiders on this website." in text
    assert "Revenue      1,234\nCost           987" in text


def _full_report(title="Acme Holdings plc\nAnnual Report and Accounts 2025", pad=70_000):
    body = ("Strategic report\nFinancial highlights\nChair's statement\n"
            "Directors' remuneration report\nSustainability report\n"
            "Consolidated income statement for the year ended 31 December 2025\n"
            "Independent auditor's report to the members of Acme Holdings plc\n"
            "For the full report of the auditors, see page 120.\n"
            "Comparative figures for the year ended 31 December 2024 are restated.\n")
    filler = "The Group continued to invest in its network during the year. " * (pad // 60)
    return f"{title}\n{body}{filler}\nAcme Holdings plc, company number 01234567."


def _confirm(text, kind="annual_report", page_count=None, min_year=2025, **kw):
    return confirm.confirm_document(text, kind=kind, legal_name="Acme Holdings plc",
                                    identifiers=["01234567"], min_year=min_year,
                                    page_count=page_count, **kw)


def test_a_full_annual_report_confirms():
    """Highlights and remuneration headings inside the report are chapters, not
    its title, and a cross-reference to "the full report of the auditors" is not
    a summary confessing — none of them may reject it."""
    result = _confirm(_full_report())
    assert result.ok, result.reasons
    assert result.year == 2025
    assert set(result.checks) == {"year", "full", "entity"}
    assert all(c["pass"] is True for c in result.checks.values())


@pytest.mark.parametrize("title", [
    "Acme Holdings plc\nSummary Annual Report 2025",
    "Acme Holdings plc\nAnnual Review 2025",
    "Acme Holdings plc\nAnnual Report 2025 Highlights",
    "Acme Holdings plc\nAnnual Report 2025 — at a glance",
    "Acme Holdings plc\nAbridged financial statements 2025",
    "Acme Holdings plc\n2025 Year in Review",
    "Acme Holdings plc\nInterim Report 2025",
    "Acme Holdings plc\nPreliminary results for the year ended 31 December 2025",
    "Acme Holdings plc\n2025年年度报告摘要",
    "Acme Holdings plc\n2025年3月期 決算短信〔日本基準〕（連結）",
])
def test_a_summary_highlights_or_abridged_document_is_not_the_full_report(title):
    result = _confirm(_full_report(title=title))
    assert not result.ok and result.checks["full"]["pass"] is False


@pytest.mark.parametrize("sentence", [
    "This summary financial statement does not contain sufficient information to allow as "
    "full an understanding of the results of the Group as would be provided by the full "
    "annual report.",
    "These abridged accounts have been prepared under section 444 of the Companies Act.",
    "The full annual report is available to download from our website.",
    "本年度报告摘要来自年度报告全文，为全面了解本公司的经营成果，投资者应当仔细阅读全文。",
])
def test_a_summary_that_says_so_in_its_body_is_not_the_full_report(sentence):
    text = _full_report().replace("Strategic report", sentence + "\nStrategic report", 1)
    assert _confirm(text).checks["full"]["pass"] is False


def test_the_size_floor_catches_a_summary_that_does_not_call_itself_one():
    short = _full_report(pad=5_000)
    assert _confirm(short).checks["full"]["pass"] is False
    assert _confirm(short, page_count=12).checks["full"]["pass"] is False
    assert _confirm(short, page_count=180).checks["full"]["pass"] is True


def test_the_year_must_be_recent_and_must_be_stated():
    old = _confirm(_full_report().replace("2025", "2023"))
    assert not old.ok and old.year == 2023 and old.checks["year"]["pass"] is False
    silent = _full_report(title="Acme Holdings plc\nAnnual Report").replace(
        "for the year ended 31 December 2025", "").replace(
        "for the year ended 31 December 2024", "")
    unknown = _confirm(silent)
    assert unknown.year is None and unknown.checks["year"]["pass"] is None and not unknown.ok


@pytest.mark.parametrize("text,year", [
    ("Annual Report 2024/25", 2025), ("Annual Report 2024-2025", 2025),
    ("Annual Report 2025-03-31", 2025), ("FY2024-25 annual report", 2025),
    ("for the fiscal year ended December 31, 2025", 2025),
    ("Vision 2030 Annual Report 2025", 2025),
    ("Geschäftsbericht 2025", 2025), ("Rapport annuel 2025", 2025),
    ("2025年度报告", 2025), ("截至2025年12月31日止年度", 2025),
    ("제 56 기 (2025.01.01 부터 2025.12.31 까지)", 2025),
    ("no year here", None),
])
def test_report_year(text, year):
    assert confirm.report_year(text, "annual_report") == year


def test_audited_financials_need_an_auditors_report():
    text = _full_report()
    assert _confirm(text, kind="audited_financials").ok
    without = text.replace("Independent auditor's report", "Statement").replace(
        "For the full report of the auditors, see page 120.\n", "")
    result = _confirm(without, kind="audited_financials")
    assert not result.ok and "auditor" in result.checks["full"]["detail"]


def test_an_investor_presentation_may_call_itself_highlights():
    deck = ("Acme Holdings plc\nFY2025 Results Highlights\nInvestor presentation\n"
            "26 February 2026\n" + "Group revenue up 8% on a constant-currency basis. " * 80)
    result = _confirm(deck, kind="investor_presentation", page_count=24)
    assert result.ok, result.reasons
    assert result.year == 2025


def test_the_wrong_entity_fails():
    text = _full_report().replace("Acme Holdings plc", "Other Group plc").replace(
        "01234567", "07654321")
    result = _confirm(text)
    assert not result.ok and result.checks["entity"]["pass"] is False


def test_an_unknown_kind_is_a_programming_error():
    with pytest.raises(ValueError):
        _confirm(_full_report(), kind="annual_reprot")


def test_the_floors_cover_exactly_the_contract_kinds():
    # Amendment B: ten kinds, each with a floor of its own. A kind without one
    # raises at confirmation, so the engine would hand every document of it to
    # an analyst with a traceback for a reason. Ruling R2 adds the industry
    # library's kind, which is not an entity kind: an entity lookup never asks
    # for it, so it is not in KINDS.
    assert set(confirm.FULL_FLOORS) == {
        "annual_report", "audited_financials", "interim_report", "results_announcement",
        "investor_presentation", "earnings_call", "esg_report", "governance_report",
        "credit_rating", "prospectus", "industry_report"}
    base = pytest.importorskip("cam.services.retrieval.feeds.base")
    assert set(confirm.FULL_FLOORS) == set(base.KINDS) | {confirm.INDUSTRY_KIND}
    assert confirm.INDUSTRY_KIND not in base.KINDS


def test_a_short_kind_is_not_held_to_the_annual_reports_floor():
    """A rating action or a results announcement is legitimately a page or two;
    the annual report's floor would send every one of them to an analyst."""
    release = ("Acme Holdings plc (company number 01234567). Rating action, 3 March 2026: "
               "the agency affirms Acme Holdings plc's long-term rating at A-; the outlook "
               "is stable. " * 20)
    assert _confirm(release, kind="credit_rating", page_count=2).ok


def test_a_highlights_leaflet_is_not_the_esg_report():
    leaflet = ("Acme Holdings plc\nSustainability Report 2025 Highlights\n"
               + "Acme Holdings plc 01234567 year ended 31 December 2025. " * 600)
    result = _confirm(leaflet, kind="esg_report", page_count=30)
    assert not result.ok and result.checks["full"]["pass"] is False


def test_a_slide_deck_is_not_a_call_transcript():
    deck = ("Acme Holdings plc 01234567\nQ3 2026 results\n"
            + "Revenue grew in every segment this quarter. " * 400)
    result = _confirm(deck, kind="earnings_call", page_count=20)
    assert not result.ok and "transcript" in result.checks["full"]["detail"]
