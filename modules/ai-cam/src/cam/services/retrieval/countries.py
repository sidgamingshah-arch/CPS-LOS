"""Which countries the retrieval tool may act in, and which hosts are never a
company's own site.

THE TABLE IS THE SPEC'S, NOT A JUDGEMENT MADE HERE. Section 7 of the build
specification places each of the top fifty economies in one of six groups, and
the group decides what the tool may do. A country moves between groups only
after compliance clears it, so this module is the STARTING classification: the
service seeds its countries table from `COUNTRIES` once, inserting rows that are
missing and never overwriting one, because a row that has been changed is a
recorded human decision and a code release must not quietly undo it.

Nothing here clears a country. Clearance is a separate, recorded act (§9 AC8),
and the default is that no country is cleared — so importing this module, or
seeding from it, can never by itself start live fetching anywhere.

`not_own_site_host` answers check 3 of the permission gate (§4): the document
must sit on the entity's own website. It names the hosts that are never that —
exchanges, regulators, registries, official feeds, aggregators and file hosts —
so a market-lookup result that points at an exchange's copy of an annual report
is recognised as the exchange's copy, whatever the search engine called it.
`registrable_domain` is the other half of check 3, the key a host must share
with the verified site; on shared hosting (azurewebsites.net, github.io, an S3
bucket) that key is the tenant, never the platform.

Pure throughout: no database, no network.
"""
from __future__ import annotations

import re
from urllib.parse import urlsplit

# The library httpx encodes hosts with (a dependency of httpx), so a host is
# compared in exactly the form the fetcher sends.
import idna

# A single named edition, because rankings move between editions and the scope
# must not move with them (§10, "fix the country list").
COUNTRY_LIST_EDITION = ("IMF World Economic Outlook, 2026 — nominal GDP, top 50 "
                        "(Hong Kong and Taiwan counted separately)")

GROUP_FEED, GROUP_EU, GROUP_BOT_BANNED, GROUP_NO_FEED, GROUP_ON_HOLD, GROUP_UNCLASSIFIED = (
    "official_feed", "eu_pending_esap", "exchange_bans_bots", "no_free_feed",
    "on_hold_sanctions", "unclassified")

GROUPS: tuple[str, ...] = (GROUP_FEED, GROUP_EU, GROUP_BOT_BANNED, GROUP_NO_FEED,
                           GROUP_ON_HOLD, GROUP_UNCLASSIFIED)

# The groups whose route is the company's own site through the four checks.
# The official-feed group is deliberately absent: there the feed is the route
# and market lookup is never called (§3 step 3, §9 AC1).
COMPANY_SITE_GROUPS = frozenset({GROUP_EU, GROUP_BOT_BANNED, GROUP_NO_FEED})


def _rows(group: str, *pairs: tuple[str, str]) -> list[dict]:
    return [{"iso2": iso2, "name": name, "group": group, "feed": None}
            for iso2, name in pairs]


# §7, row for row. Names follow the spec's own wording, with its three
# abbreviations (US, UK, UAE) written out because a name is what an analyst reads.
COUNTRIES: tuple[dict, ...] = tuple(
    [{"iso2": "US", "name": "United States", "group": GROUP_FEED, "feed": "sec_edgar"},
     # GB, not UK: ISO 3166 reserves UK but assigns GB, and GLEIF reports GB.
     {"iso2": "GB", "name": "United Kingdom", "group": GROUP_FEED, "feed": "companies_house"},
     {"iso2": "JP", "name": "Japan", "group": GROUP_FEED, "feed": "edinet"},
     {"iso2": "KR", "name": "South Korea", "group": GROUP_FEED, "feed": "dart"},
     # Named a feed by the spec and still unconfirmed (§10: Brazil's coverage
     # and licence terms). The feed module refuses to run until it is confirmed.
     {"iso2": "BR", "name": "Brazil", "group": GROUP_FEED, "feed": "cvm"}]
    + _rows(GROUP_EU,
            ("DE", "Germany"), ("FR", "France"), ("IT", "Italy"), ("ES", "Spain"),
            ("NL", "Netherlands"), ("PL", "Poland"), ("IE", "Ireland"), ("BE", "Belgium"),
            ("SE", "Sweden"), ("AT", "Austria"), ("DK", "Denmark"), ("RO", "Romania"),
            ("CZ", "Czech Republic"), ("PT", "Portugal"), ("FI", "Finland"))
    + _rows(GROUP_BOT_BANNED,
            ("IN", "India"), ("HK", "Hong Kong"), ("CA", "Canada"), ("AU", "Australia"))
    + _rows(GROUP_NO_FEED,
            ("CN", "China"), ("SA", "Saudi Arabia"), ("AE", "United Arab Emirates"))
    + _rows(GROUP_ON_HOLD, ("RU", "Russia"))
    + _rows(GROUP_UNCLASSIFIED,
            ("MX", "Mexico"), ("TR", "Turkey"), ("ID", "Indonesia"), ("CH", "Switzerland"),
            ("TW", "Taiwan"), ("IL", "Israel"), ("AR", "Argentina"), ("SG", "Singapore"),
            ("NO", "Norway"), ("TH", "Thailand"), ("CO", "Colombia"), ("VN", "Vietnam"),
            ("MY", "Malaysia"), ("PH", "Philippines"), ("BD", "Bangladesh"),
            ("ZA", "South Africa"), ("EG", "Egypt"), ("CL", "Chile"), ("PK", "Pakistan"),
            ("PE", "Peru"), ("NG", "Nigeria"), ("KZ", "Kazakhstan")))

_BY_ISO2 = {row["iso2"]: row for row in COUNTRIES}

# The one code an analyst types that is not the ISO one. Accepted here so "UK"
# finds the United Kingdom instead of reading as a country outside scope, which
# would stop the lookup as `country_unknown` with no visible reason why.
_ALIASES = {"UK": "GB"}


def country(iso2: str) -> dict | None:
    """The country's row, or None when it is outside the fifty.

    A COPY, because the rows are the seed for a table of human decisions: a
    caller that edited the returned dict in place would otherwise change what
    every later caller — and the next seed — believes the spec said.
    """
    code = str(iso2 or "").strip().upper()
    row = _BY_ISO2.get(_ALIASES.get(code, code))
    return dict(row) if row else None


# ------------------------------------------------------------------ domains

# Second-level suffixes under which an organisation registers its name, for the
# countries in scope. Without them "asx.com.au" would reduce to "com.au", and
# every Australian company would share one registrable domain with the
# exchange — so an exchange host would look like the company's own site.
_MULTI_PART_SUFFIXES = frozenset({
    # United Kingdom (and the GOV.UK service namespace, which is itself a suffix)
    "co.uk", "org.uk", "gov.uk", "ac.uk", "plc.uk", "ltd.uk", "me.uk", "net.uk",
    "nhs.uk", "sch.uk", "service.gov.uk",
    # Japan, South Korea, Brazil
    "co.jp", "ne.jp", "or.jp", "go.jp", "ac.jp", "ad.jp", "ed.jp", "gr.jp", "lg.jp",
    "co.kr", "or.kr", "go.kr", "ac.kr", "ne.kr", "re.kr", "pe.kr",
    "com.br", "net.br", "org.br", "gov.br", "edu.br", "ind.br", "inf.br",
    # EU group
    "gouv.fr", "asso.fr", "com.fr", "gov.it", "com.es", "org.es", "gob.es", "nom.es",
    "com.pl", "net.pl", "org.pl", "gov.pl", "biz.pl", "info.pl", "com.ro", "org.ro",
    "com.pt", "gov.pt", "org.pt", "co.at", "or.at", "gv.at", "ac.at", "gov.ie",
    "fgov.be", "gov.cz",
    # exchange-bans-bots group
    "co.in", "net.in", "org.in", "gov.in", "ac.in", "firm.in", "gen.in", "ind.in",
    "nic.in", "edu.in", "res.in",
    "com.hk", "org.hk", "gov.hk", "edu.hk", "net.hk", "idv.hk",
    "gc.ca", "ab.ca", "bc.ca", "mb.ca", "nb.ca", "nl.ca", "ns.ca", "on.ca", "pe.ca",
    "qc.ca", "sk.ca",
    "com.au", "net.au", "org.au", "gov.au", "edu.au", "asn.au", "id.au",
    # no-free-feed group
    "com.cn", "net.cn", "org.cn", "gov.cn", "edu.cn", "ac.cn",
    "com.sa", "net.sa", "org.sa", "gov.sa", "edu.sa", "med.sa", "pub.sa",
    "co.ae", "net.ae", "org.ae", "gov.ae", "ac.ae",
    # on hold
    "com.ru", "net.ru", "org.ru", "gov.ru",
    # not yet classified
    "com.mx", "net.mx", "org.mx", "gob.mx", "edu.mx",
    "com.tr", "net.tr", "org.tr", "gov.tr", "edu.tr", "gen.tr", "biz.tr", "info.tr",
    "web.tr", "av.tr", "bel.tr",
    "co.id", "or.id", "go.id", "ac.id", "web.id", "net.id", "biz.id", "my.id",
    "com.tw", "net.tw", "org.tw", "gov.tw", "edu.tw", "idv.tw",
    "co.il", "org.il", "gov.il", "ac.il", "net.il", "muni.il",
    "com.ar", "net.ar", "org.ar", "gob.ar", "gov.ar", "edu.ar", "int.ar",
    "com.sg", "net.sg", "org.sg", "gov.sg", "edu.sg", "per.sg",
    "co.th", "or.th", "go.th", "ac.th", "in.th", "net.th",
    "com.co", "net.co", "org.co", "gov.co", "edu.co",
    "com.vn", "net.vn", "org.vn", "gov.vn", "edu.vn", "biz.vn", "info.vn",
    "com.my", "net.my", "org.my", "gov.my", "edu.my", "biz.my",
    "com.ph", "net.ph", "org.ph", "gov.ph", "edu.ph",
    "com.bd", "net.bd", "org.bd", "gov.bd", "edu.bd", "ac.bd",
    "co.za", "org.za", "gov.za", "net.za", "ac.za", "web.za",
    "com.eg", "net.eg", "org.eg", "gov.eg", "edu.eg",
    "gob.cl", "gov.cl",
    "com.pk", "net.pk", "org.pk", "gov.pk", "edu.pk", "biz.pk", "web.pk",
    "com.pe", "net.pe", "org.pe", "gob.pe", "edu.pe", "nom.pe",
    "com.ng", "net.ng", "org.ng", "gov.ng", "edu.ng",
    "com.kz", "net.kz", "org.kz", "gov.kz", "edu.kz",
})

# SHARED HOSTING: suffixes under which a platform gives each customer a name of
# its own, so that two names under one of them belong to two unrelated tenants.
# Without them every app on azurewebsites.net had the key "azurewebsites.net":
# check 3 then took a redirect from the entity's own app to ANY other tenant's
# as "the entity's own site", and filed what came back with own_site passed.
#
# A CURATED list, not the Public Suffix List's private section: the platforms a
# company's investor pages or report files are commonly found on. A platform
# missing from it is keyed by its own domain, as before this list existed, so
# its tenants share a key until it is added here — and since the barrier memory
# is keyed on that key, one tenant's barrier then keeps every other company on
# the platform off (round-four s4: a 429 on one issuer's q4web.com site held
# another issuer's). Each entry is a suffix; the key is <tenant>.<suffix>.
#
# CURATED FROM MEMORY, UNVERIFIED — this list and the families, bucket and
# multi-tenant file-host lists below were written from recollection of how
# these platforms name their customers, not from captures of real investor
# sites. Extend (and correct) them from real captures.
_REGION = r"[a-z]{2}(?:-gov)?-[a-z]+-[0-9]+"      # an AWS region: eu-west-1, us-gov-east-1
_GCP_REGION = r"[a-z]+-[a-z]+[0-9]+"              # a Google Cloud region: europe-west1
_SHARED_HOSTING = frozenset({
    # Microsoft. scm.azurewebsites.net holds every app's deployment console.
    "azurewebsites.net", "scm.azurewebsites.net", "cloudapp.net", "blob.core.windows.net",
    "web.core.windows.net", "azureedge.net", "azurestaticapps.net", "trafficmanager.net",
    "sharepoint.com", "azurefd.net",
    # Amazon
    "cloudfront.net", "elasticbeanstalk.com", "amplifyapp.com", "compute-1.amazonaws.com",
    # Google. Cloud Run names a service under a.run.app, or under its region.
    "appspot.com", "web.app", "firebaseapp.com", "blogspot.com", "run.app", "a.run.app",
    # static sites and app platforms
    "github.io", "gitlab.io", "netlify.app", "netlify.com", "vercel.app", "now.sh", "pages.dev",
    "workers.dev", "r2.dev", "herokuapp.com", "fly.dev", "onrender.com", "webflow.io",
    "ondigitalocean.app",
    # site builders and blogs. files.wordpress.com holds every blog's uploads.
    # Jimdo's free and paid sites are common among German small firms.
    "wixsite.com", "squarespace.com", "wordpress.com", "files.wordpress.com", "myshopify.com",
    "weebly.com", "jimdofree.com", "jimdosite.com", "hs-sites.com", "godaddysites.com",
    "notion.site", "hs-sites-eu1.com",
    # investor-relations platforms: one issuer's IR site per name (fix list R5-4)
    "q4web.com", "investorroom.com", "mediaroom.com", "gcs-web.com",
    # CDNs that give each customer a name of its own
    "akamaized.net", "b-cdn.net",
    # app hosting: WP Engine, Pantheon, Cloud Functions, Azure API Management
    "wpengine.com", "pantheonsite.io", "cloudfunctions.net", "azure-api.net",
    # Salesforce sites (Experience Cloud): every org's site is <org>.my.site.com,
    # so keyed on the registrable domain every one of them was "site.com"
    "my.site.com",
})
# The same, for families whose suffix carries a region or a zone.
_SHARED_HOSTING_FAMILIES = tuple(re.compile(pattern) for pattern in (
    rf"{_REGION}\.elasticbeanstalk\.com",           # <env>.eu-west-1.elasticbeanstalk.com
    rf"{_REGION}\.(?:compute|elb)\.amazonaws\.com",  # EC2 and load-balancer names
    rf"execute-api\.{_REGION}\.amazonaws\.com",      # <api id>.execute-api.eu-west-1...
    rf"{_GCP_REGION}\.run\.app",                    # <service>-<n>.europe-west1.run.app
    # Front Door's zones (z01, ...). Any letter, not only z: a zone read as a
    # tenant would key every endpoint in it together, and a classic endpoint
    # that happens to be named like a zone is refused as a bare host instead,
    # which errs closed.
    r"[a-z][0-9]+\.azurefd\.net",
    r"[a-z0-9]+\.cloudapp\.azure\.com",              # <vm>.westeurope.cloudapp.azure.com
    r"z[0-9]+\.web\.core\.windows\.net",             # <account>.z6.web.core.windows.net
    r"[0-9]+\.azurestaticapps\.net",                 # <app>.2.azurestaticapps.net
    r"blogspot\.(?:[a-z]{2}|com?\.[a-z]{2})",        # blogspot.de, blogspot.co.uk
))
# Storage services whose tenant is a BUCKET, and a bucket name may itself
# contain dots: "ir.acme.com.s3.amazonaws.com" is the bucket "ir.acme.com". For
# these the tenant is everything to the left of the suffix, or every bucket
# ending ".com" would share the key "com.s3.amazonaws.com".
_BUCKET_HOSTING = tuple(re.compile(pattern) for pattern in (
    r"s3\.amazonaws\.com", r"s3-external-1\.amazonaws\.com",
    rf"s3[.-]{_REGION}\.amazonaws\.com",              # s3.eu-west-1, s3-eu-west-1 (legacy)
    rf"s3-website[.-]{_REGION}\.amazonaws\.com",      # static website endpoints
    rf"s3\.dualstack\.{_REGION}\.amazonaws\.com",
    r"storage\.googleapis\.com",
    r"[a-z]{3}[0-9]\.(?:cdn\.)?digitaloceanspaces\.com",
))


# The three full stops IDNA treats as ".": ideographic, full-width and
# half-width ideographic. httpx folds them when it encodes a host, so
# "www1.hkexnews\u3002hk" is HKEXnews on the wire.
_IDNA_DOTS = re.compile("[\u3002\uff0e\uff61]")


def _host(value: str) -> str:
    """The bare host of a host OR a URL, in the form the fetcher contacts:
    lower-case, the IDNA full stops folded to ".", no trailing dot, and an
    international name IDNA-encoded ("xn--..."). "" when there is no host, or
    one that httpx could not encode and the fetcher therefore never reaches.

    Accepting a URL is deliberate. A caller that passed
    "https://www.nseindia.com/annual-reports" where a host was meant would
    otherwise be comparing a string that ends in a path against host suffixes,
    find nothing, and be told the exchange is the company's own site.

    Read any other way, the host judged is not the host contacted. With the
    ideographic full stop left in, "www1.hkexnews\u3002hk" matched no listed
    host, passed check 3 as possibly the company's own site, and the fetcher
    then sent robots.txt and page requests to www1.hkexnews.hk.
    """
    raw = str(value or "").strip()
    if "://" in raw:
        try:
            raw = urlsplit(raw).hostname or ""
        except ValueError:    # "https://[broken" — no host anybody could vouch for
            return ""
    else:
        raw = raw.split("/", 1)[0]
        raw = raw.rsplit("@", 1)[-1]          # userinfo is never part of a host
        if raw.startswith("["):               # an IPv6 literal keeps its colons
            raw = raw[1:].split("]", 1)[0]
        elif raw.count(":") == 1:
            raw = raw.split(":", 1)[0]        # a port
    host = _IDNA_DOTS.sub(".", raw.strip()).lower().rstrip(".")
    if host.isascii():
        return host       # httpx sends an ASCII host as it is, lower-cased
    try:
        return idna.encode(host).decode("ascii")
    except (idna.IDNAError, UnicodeError):
        # httpx refuses the URL outright (full-width letters, a stray
        # combining mark), so nobody contacts this host, and it is certainly
        # not vouched for as the company's own.
        return ""


def registrable_domain(host: str) -> str:
    """The name an organisation registered: eTLD+1, or on shared hosting the
    tenant's name under the platform.

    "investors.hsbc.co.uk" -> "hsbc.co.uk", "www.asx.com.au" -> "asx.com.au",
    "efts.sec.gov" -> "sec.gov", "acme-ir.azurewebsites.net" -> itself,
    "ir.acme.com.s3.amazonaws.com" -> itself. A host that IS a suffix, a single
    label or an IP literal comes back unchanged — there is no registered name
    above it.
    """
    h = _host(host)
    labels = [p for p in h.split(".") if p]
    if len(labels) < 2 or all(p.isdigit() for p in labels) or ":" in h:
        return h
    # Longest suffix first: "service.gov.uk" must win over "gov.uk", and
    # "scm.azurewebsites.net" over "azurewebsites.net".
    for size in range(len(labels), 1, -1):
        tail = ".".join(labels[-size:])
        if any(pattern.fullmatch(tail) for pattern in _BUCKET_HOSTING):
            return h
        if tail in _MULTI_PART_SUFFIXES or _is_shared_hosting(tail):
            return h if size == len(labels) else ".".join(labels[-(size + 1):])
    return ".".join(labels[-2:])


def _is_shared_hosting(suffix: str) -> bool:
    return suffix in _SHARED_HOSTING or any(p.fullmatch(suffix) for p in _SHARED_HOSTING_FAMILIES)


def _shared_platform_host(host: str) -> bool:
    """Whether `host` is a shared-hosting suffix itself, with no tenant in it."""
    return _is_shared_hosting(host) or any(p.fullmatch(host) for p in _BUCKET_HOSTING)


# MULTI-TENANT FILE HOSTS: one host name serving many customers' files, the
# customer named only in the PATH (s2.q4cdn.com/<issuer id>/files/...,
# sites.google.com/view/<site>, cdn.shopify.com/s/files/1/<shop>/...). Nothing
# in the host can say whose file it is, so not_own_site_host refuses each one,
# before any reviewer's allowed hosts are read. Q4's CDN is a common file host
# for North American issuers' investor sites.
#
# Curated like _SHARED_HOSTING — from memory, unverified; extend from real
# captures: the file hosts investor pages commonly link to. One missing from it
# is keyed by its own domain, so its tenants share a key and a reviewer's
# allowance of it reaches all of them until it is added here.
#
# FOLLOW-UP, NOT DONE: an allowance of host AND tenant path (s2.q4cdn.com/123456/)
# would let a reviewer vouch for one issuer's files there. Until then this
# errs closed: such an entity's reports go to an analyst.
_MULTI_TENANT_FILE_HOSTS = tuple(re.compile(pattern) for pattern in (
    r"(?:[a-z0-9-]+\.)*q4cdn\.com",                  # Q4 investor sites: s1..sN.q4cdn.com
    r"sites\.google\.com",                            # Google Sites: /view/<site>
    r"cdn\.shopify\.com",                             # /s/files/1/<shop id>/
    r"static[0-9]*\.squarespace\.com",                # /static/<site id>/
    r"(?:[a-z0-9-]+\.)*squarespace-cdn\.com",         # images.squarespace-cdn.com/content/
    r"(?:[a-z0-9-]+\.)*wixstatic\.com",               # static. and docs.wixstatic.com/ugd/
    r"uploads(?:-ssl)?\.webflow\.com",                # /<site id>/
    r"(?:[a-z0-9-]+\.)*website-files\.com",           # Webflow's asset CDN: /<site id>/
    r"cdn[0-9]*\.hubspot\.net",                       # /hubfs/<portal id>/
    r"f\.hubspotusercontent[0-9]*\.net",              # /hubfs/<portal id>/
    r"(?:[a-z0-9-]+\.)*ctfassets\.net",               # Contentful: /<space id>/
    r"cdn\.sanity\.io",                               # /files/<project>/<dataset>/
    r"res\.cloudinary\.com",                          # /<cloud name>/
    r"raw\.githubusercontent\.com",                   # /<owner>/<repo>/
    # fix list R5-4: path-style file hosts
    r"(?:www\.)?dropbox\.com",                        # /scl/fi/<id>/<name>, /s/<id>/
    r"app\.box\.com",                                 # /s/<shared link id>
    r"firebasestorage\.googleapis\.com",              # /v0/b/<bucket>/o/<object>
    r"img[0-9]*\.wsimg\.com",                         # GoDaddy's file host: /blobby/go/<id>/
    r"irp\.cdn-website\.com",                         # Duda sites' files: /<site id>/
))


def _multi_tenant_file_host(host: str) -> bool:
    """Whether `host` serves many tenants' files with the tenant in the path."""
    return any(p.fullmatch(host) for p in _MULTI_TENANT_FILE_HOSTS)


# ------------------------------------------------------- never the own site

_EXCHANGE, _REGULATOR, _REGISTRY, _FEED, _AGGREGATOR, _FILE_HOST, _NEWSWIRE = (
    "exchange", "regulator", "registry", "official feed", "aggregator",
    "file-sharing host", "news wire")

# Where the spec says the exchange or regulator itself bans bots (§7). Named in
# the reason, because "the exchange forbids automated access" is what a reviewer
# needs to know to stop asking why a perfectly good PDF was not fetched.
_BANS_BOTS = "its terms forbid automated access (spec §7)"

# host -> (who it belongs to, what it is, an optional extra clause)
#
# Matched on a dot boundary: a listed host and every subdomain of it, never a
# longer name that merely starts with it. "nseindia.com.evil.io" is not the
# National Stock Exchange of India, and is not reported as it — whether it is
# the company's own site is for the proof test to decide.
#
# AN EXCHANGE OPERATOR THAT IS ITSELF THE ENTITY goes to the analyst. ASX Ltd,
# Deutsche Börse AG and Euronext N.V. publish their own annual reports on the
# same host as their market, and a URL cannot tell an issuer's filing from the
# operator's own report. Missing one entity per market is the cheaper error;
# fetching an issuer's report from an exchange that forbids it is not cheap.
_NOT_OWN_SITE: dict[str, tuple[str, str, str]] = {
    # ---- India (exchange or regulator bans bots)
    "nseindia.com": ("National Stock Exchange of India", _EXCHANGE, _BANS_BOTS),
    "nse-india.com": ("National Stock Exchange of India", _EXCHANGE, _BANS_BOTS),
    "bseindia.com": ("BSE (Bombay Stock Exchange)", _EXCHANGE, _BANS_BOTS),
    "msei.in": ("Metropolitan Stock Exchange of India", _EXCHANGE, _BANS_BOTS),
    "sebi.gov.in": ("Securities and Exchange Board of India", _REGULATOR, _BANS_BOTS),
    "mca.gov.in": ("Ministry of Corporate Affairs (India)", _REGISTRY, ""),
    # ---- Hong Kong
    "hkex.com.hk": ("Hong Kong Exchanges and Clearing", _EXCHANGE, _BANS_BOTS),
    "hkexnews.hk": ("HKEXnews", _EXCHANGE, _BANS_BOTS),
    "sfc.hk": ("Securities and Futures Commission (Hong Kong)", _REGULATOR, _BANS_BOTS),
    "cr.gov.hk": ("Companies Registry (Hong Kong)", _REGISTRY, ""),
    # ---- Canada
    "sedarplus.ca": ("SEDAR+", _REGULATOR, _BANS_BOTS),
    "sedarplus.com": ("SEDAR+", _REGULATOR, _BANS_BOTS),
    "sedar.com": ("SEDAR (legacy)", _REGULATOR, _BANS_BOTS),
    "tsx.com": ("Toronto Stock Exchange", _EXCHANGE, _BANS_BOTS),
    "tmx.com": ("TMX Group", _EXCHANGE, _BANS_BOTS),
    "tsxv.com": ("TSX Venture Exchange", _EXCHANGE, _BANS_BOTS),
    "thecse.com": ("Canadian Securities Exchange", _EXCHANGE, _BANS_BOTS),
    "osc.ca": ("Ontario Securities Commission", _REGULATOR, _BANS_BOTS),
    "osc.gov.on.ca": ("Ontario Securities Commission", _REGULATOR, _BANS_BOTS),
    "securities-administrators.ca": ("Canadian Securities Administrators", _REGULATOR,
                                     _BANS_BOTS),
    "bcsc.bc.ca": ("British Columbia Securities Commission", _REGULATOR, _BANS_BOTS),
    "albertasecurities.com": ("Alberta Securities Commission", _REGULATOR, _BANS_BOTS),
    "lautorite.qc.ca": ("Autorité des marchés financiers (Québec)", _REGULATOR, _BANS_BOTS),
    "ciro.ca": ("Canadian Investment Regulatory Organization", _REGULATOR, _BANS_BOTS),
    # ---- Australia
    "asx.com.au": ("Australian Securities Exchange", _EXCHANGE, _BANS_BOTS),
    "asic.gov.au": ("Australian Securities and Investments Commission", _REGULATOR,
                    _BANS_BOTS),
    "cboe.com.au": ("Cboe Australia", _EXCHANGE, _BANS_BOTS),
    "nsx.com.au": ("National Stock Exchange of Australia", _EXCHANGE, _BANS_BOTS),
    "abr.business.gov.au": ("Australian Business Register", _REGISTRY, ""),
    # ---- the official feeds: reached through the feed route or not at all
    "sec.gov": ("SEC EDGAR", _FEED, "used only through the feed route"),
    "company-information.service.gov.uk": ("Companies House", _FEED,
                                           "used only through the feed route"),
    "companieshouse.gov.uk": ("Companies House", _FEED, "used only through the feed route"),
    "edinet-fsa.go.jp": ("EDINET", _FEED, "used only through the feed route"),
    "fss.or.kr": ("DART (Financial Supervisory Service)", _FEED,
                  "used only through the feed route"),
    "cvm.gov.br": ("CVM (Comissão de Valores Mobiliários)", _FEED,
                   "used only through the feed route"),
    "b3.com.br": ("B3", _EXCHANGE, ""),
    "bmfbovespa.com.br": ("B3 (legacy BM&FBOVESPA)", _EXCHANGE, ""),
    # ---- the official-feed countries' other market hosts
    "nyse.com": ("New York Stock Exchange", _EXCHANGE, ""),
    "nasdaq.com": ("Nasdaq", _EXCHANGE, ""),
    "otcmarkets.com": ("OTC Markets", _EXCHANGE, ""),
    "finra.org": ("FINRA", _REGULATOR, ""),
    "londonstockexchange.com": ("London Stock Exchange", _EXCHANGE, ""),
    "fca.org.uk": ("Financial Conduct Authority (incl. the National Storage Mechanism)",
                   _REGULATOR, ""),
    "jpx.co.jp": ("Japan Exchange Group", _EXCHANGE, ""),
    "tdnet.info": ("TDnet", _EXCHANGE, ""),
    "fsa.go.jp": ("Financial Services Agency (Japan)", _REGULATOR, ""),
    "krx.co.kr": ("Korea Exchange", _EXCHANGE, ""),
    # ---- EU group: exchanges, regulators, officially appointed storage, registries
    "euronext.com": ("Euronext", _EXCHANGE, ""),
    "deutsche-boerse.com": ("Deutsche Börse", _EXCHANGE, ""),
    "deutsche-boerse-cash-market.com": ("Deutsche Börse cash market", _EXCHANGE, ""),
    "boerse-frankfurt.de": ("Frankfurt Stock Exchange", _EXCHANGE, ""),
    "xetra.com": ("Xetra", _EXCHANGE, ""),
    "boerse-stuttgart.de": ("Börse Stuttgart", _EXCHANGE, ""),
    "boerse-muenchen.de": ("Börse München", _EXCHANGE, ""),
    "bafin.de": ("BaFin", _REGULATOR, ""),
    "unternehmensregister.de": ("Unternehmensregister", _REGISTRY, ""),
    "bundesanzeiger.de": ("Bundesanzeiger", _REGISTRY, ""),
    "handelsregister.de": ("Handelsregister", _REGISTRY, ""),
    "amf-france.org": ("Autorité des marchés financiers", _REGULATOR, ""),
    "info-financiere.fr": ("info-financiere.fr (officially appointed storage)", _REGISTRY,
                           ""),
    "infogreffe.fr": ("Infogreffe", _REGISTRY, ""),
    "inpi.fr": ("INPI (Registre national des entreprises)", _REGISTRY, ""),
    "borsaitaliana.it": ("Borsa Italiana", _EXCHANGE, ""),
    "consob.it": ("CONSOB", _REGULATOR, ""),
    "emarketstorage.com": ("eMarket Storage (authorised storage)", _REGISTRY, ""),
    "emarketstorage.it": ("eMarket Storage (authorised storage)", _REGISTRY, ""),
    "1info.it": ("1Info (authorised storage)", _REGISTRY, ""),
    "registroimprese.it": ("Registro Imprese", _REGISTRY, ""),
    "bolsasymercados.es": ("BME (Bolsas y Mercados Españoles)", _EXCHANGE, ""),
    "bolsamadrid.es": ("Bolsa de Madrid", _EXCHANGE, ""),
    "cnmv.es": ("CNMV", _REGULATOR, ""),
    "rmc.es": ("Registro Mercantil Central", _REGISTRY, ""),
    "registradores.org": ("Colegio de Registradores", _REGISTRY, ""),
    "afm.nl": ("Autoriteit Financiële Markten", _REGULATOR, ""),
    "kvk.nl": ("Kamer van Koophandel", _REGISTRY, ""),
    "gpw.pl": ("Warsaw Stock Exchange", _EXCHANGE, ""),
    "newconnect.pl": ("NewConnect (Warsaw Stock Exchange)", _EXCHANGE, ""),
    "knf.gov.pl": ("Komisja Nadzoru Finansowego", _REGULATOR, ""),
    "centralbank.ie": ("Central Bank of Ireland", _REGULATOR, ""),
    "cro.ie": ("Companies Registration Office (Ireland)", _REGISTRY, ""),
    "fsma.be": ("FSMA", _REGULATOR, ""),
    "nbb.be": ("National Bank of Belgium (Central Balance Sheet Office)", _REGISTRY, ""),
    "nasdaqomxnordic.com": ("Nasdaq Nordic", _EXCHANGE, ""),
    "ngm.se": ("Nordic Growth Market", _EXCHANGE, ""),
    "spotlightstockmarket.com": ("Spotlight Stock Market", _EXCHANGE, ""),
    "fi.se": ("Finansinspektionen", _REGULATOR, ""),
    "bolagsverket.se": ("Bolagsverket", _REGISTRY, ""),
    "wienerborse.at": ("Wiener Börse", _EXCHANGE, ""),
    "finanstilsynet.dk": ("Finanstilsynet", _REGULATOR, ""),
    "virk.dk": ("Danish Business Authority (CVR)", _REGISTRY, ""),
    "erhvervsstyrelsen.dk": ("Danish Business Authority", _REGISTRY, ""),
    "bvb.ro": ("Bucharest Stock Exchange", _EXCHANGE, ""),
    "asfromania.ro": ("Autoritatea de Supraveghere Financiară", _REGULATOR, ""),
    "onrc.ro": ("Oficiul Național al Registrului Comerțului", _REGISTRY, ""),
    "pse.cz": ("Prague Stock Exchange", _EXCHANGE, ""),
    "cnb.cz": ("Czech National Bank", _REGULATOR, ""),
    "justice.cz": ("Czech Commercial Register", _REGISTRY, ""),
    "cmvm.pt": ("CMVM", _REGULATOR, ""),
    "mj.pt": ("Portuguese Ministry of Justice (company publications)", _REGISTRY, ""),
    "finanssivalvonta.fi": ("Finanssivalvonta", _REGULATOR, ""),
    "prh.fi": ("Finnish Patent and Registration Office", _REGISTRY, ""),
    # ---- China, Saudi Arabia, UAE (no free feed) and Gulf markets
    "sse.com.cn": ("Shanghai Stock Exchange", _EXCHANGE, ""),
    "szse.cn": ("Shenzhen Stock Exchange", _EXCHANGE, ""),
    "bse.cn": ("Beijing Stock Exchange", _EXCHANGE, ""),
    "cninfo.com.cn": ("CNINFO (CSRC-designated disclosure platform)", _REGULATOR, ""),
    "saudiexchange.sa": ("Saudi Exchange (Tadawul)", _EXCHANGE, ""),
    "tadawul.com.sa": ("Saudi Exchange (Tadawul, legacy)", _EXCHANGE, ""),
    "cma.org.sa": ("Capital Market Authority (Saudi Arabia)", _REGULATOR, ""),
    "adx.ae": ("Abu Dhabi Securities Exchange", _EXCHANGE, ""),
    "dfm.ae": ("Dubai Financial Market", _EXCHANGE, ""),
    "nasdaqdubai.com": ("Nasdaq Dubai", _EXCHANGE, ""),
    "dfsa.ae": ("Dubai Financial Services Authority", _REGULATOR, ""),
    "adgm.com": ("Abu Dhabi Global Market (FSRA and registrar)", _REGULATOR, ""),
    "difc.ae": ("DIFC (registrar)", _REGISTRY, ""),
    # ---- other markets in scope, so a later reclassification inherits them
    "six-group.com": ("SIX Swiss Exchange", _EXCHANGE, ""),
    "finma.ch": ("FINMA", _REGULATOR, ""),
    "zefix.ch": ("Zefix (Swiss commercial register)", _REGISTRY, ""),
    "sgx.com": ("Singapore Exchange", _EXCHANGE, ""),
    "bursamalaysia.com": ("Bursa Malaysia", _EXCHANGE, ""),
    "set.or.th": ("Stock Exchange of Thailand", _EXCHANGE, ""),
    "idx.co.id": ("Indonesia Stock Exchange", _EXCHANGE, ""),
    "twse.com.tw": ("Taiwan Stock Exchange", _EXCHANGE, ""),
    "mops.twse.com.tw": ("Market Observation Post System", _EXCHANGE, ""),
    "tase.co.il": ("Tel Aviv Stock Exchange", _EXCHANGE, ""),
    "bmv.com.mx": ("Bolsa Mexicana de Valores", _EXCHANGE, ""),
    "borsaistanbul.com": ("Borsa Istanbul", _EXCHANGE, ""),
    "kap.org.tr": ("Public Disclosure Platform (KAP)", _REGULATOR, ""),
    "jse.co.za": ("Johannesburg Stock Exchange", _EXCHANGE, ""),
    "moex.com": ("Moscow Exchange", _EXCHANGE, ""),
    "e-disclosure.ru": ("Interfax e-disclosure", _REGULATOR, ""),
    "oslobors.no": ("Oslo Børs", _EXCHANGE, ""),
    "brreg.no": ("Brønnøysund Register Centre", _REGISTRY, ""),
    # ---- aggregators and portals: never the company's own site
    "annualreports.com": ("AnnualReports.com", _AGGREGATOR, ""),
    "annualreports.co.uk": ("AnnualReports.co.uk", _AGGREGATOR, ""),
    "responsibilityreports.com": ("ResponsibilityReports.com", _AGGREGATOR, ""),
    "marketscreener.com": ("MarketScreener", _AGGREGATOR, ""),
    "4-traders.com": ("MarketScreener (legacy 4-traders)", _AGGREGATOR, ""),
    "zonebourse.com": ("Zonebourse (MarketScreener)", _AGGREGATOR, ""),
    "morningstar.com": ("Morningstar", _AGGREGATOR, ""),
    "finance.yahoo.com": ("Yahoo Finance", _AGGREGATOR, ""),
    "finance.yahoo.co.jp": ("Yahoo! Finance Japan", _AGGREGATOR, ""),
    "reuters.com": ("Reuters", _AGGREGATOR, ""),
    "bloomberg.com": ("Bloomberg", _AGGREGATOR, ""),
    "bloomberg.co.jp": ("Bloomberg Japan", _AGGREGATOR, ""),
    "ft.com": ("Financial Times", _AGGREGATOR, ""),
    "wsj.com": ("The Wall Street Journal", _AGGREGATOR, ""),
    "marketwatch.com": ("MarketWatch", _AGGREGATOR, ""),
    "barrons.com": ("Barron's", _AGGREGATOR, ""),
    "cnbc.com": ("CNBC", _AGGREGATOR, ""),
    "seekingalpha.com": ("Seeking Alpha", _AGGREGATOR, ""),
    "investing.com": ("Investing.com", _AGGREGATOR, ""),
    "tradingview.com": ("TradingView", _AGGREGATOR, ""),
    "simplywall.st": ("Simply Wall St", _AGGREGATOR, ""),
    "macrotrends.net": ("Macrotrends", _AGGREGATOR, ""),
    "stockanalysis.com": ("Stock Analysis", _AGGREGATOR, ""),
    "companiesmarketcap.com": ("CompaniesMarketCap", _AGGREGATOR, ""),
    "last10k.com": ("Last10K", _AGGREGATOR, ""),
    "sec.report": ("SEC.report (EDGAR mirror)", _AGGREGATOR, ""),
    "investegate.co.uk": ("Investegate", _AGGREGATOR, ""),
    "opencorporates.com": ("OpenCorporates", _AGGREGATOR, ""),
    "northdata.com": ("North Data", _AGGREGATOR, ""),
    "dnb.com": ("Dun & Bradstreet", _AGGREGATOR, ""),
    "zoominfo.com": ("ZoomInfo", _AGGREGATOR, ""),
    "crunchbase.com": ("Crunchbase", _AGGREGATOR, ""),
    "pitchbook.com": ("PitchBook", _AGGREGATOR, ""),
    "wikipedia.org": ("Wikipedia", _AGGREGATOR, ""),
    "wikimedia.org": ("Wikimedia", _AGGREGATOR, ""),
    "archive.org": ("Internet Archive", _AGGREGATOR, ""),
    "moneycontrol.com": ("Moneycontrol", _AGGREGATOR, ""),
    "indiatimes.com": ("The Economic Times", _AGGREGATOR, ""),
    "screener.in": ("Screener.in", _AGGREGATOR, ""),
    "trendlyne.com": ("Trendlyne", _AGGREGATOR, ""),
    "tickertape.in": ("Tickertape", _AGGREGATOR, ""),
    "marketindex.com.au": ("Market Index", _AGGREGATOR, ""),
    "hotcopper.com.au": ("HotCopper", _AGGREGATOR, ""),
    "aastocks.com": ("AASTOCKS", _AGGREGATOR, ""),
    "etnet.com.hk": ("ETNet", _AGGREGATOR, ""),
    "stockhouse.com": ("Stockhouse", _AGGREGATOR, ""),
    "eastmoney.com": ("East Money", _AGGREGATOR, ""),
    "10jqka.com.cn": ("Tonghuashun (10jqka)", _AGGREGATOR, ""),
    "finance.sina.com.cn": ("Sina Finance", _AGGREGATOR, ""),
    "argaam.com": ("Argaam", _AGGREGATOR, ""),
    "mubasher.info": ("Mubasher", _AGGREGATOR, ""),
    "zawya.com": ("Zawya", _AGGREGATOR, ""),
    "boursorama.com": ("Boursorama", _AGGREGATOR, ""),
    "finanzen.net": ("finanzen.net", _AGGREGATOR, ""),
    "onvista.de": ("onvista", _AGGREGATOR, ""),
    "ariva.de": ("ariva.de", _AGGREGATOR, ""),
    "bankier.pl": ("Bankier.pl", _AGGREGATOR, ""),
    "stooq.pl": ("Stooq", _AGGREGATOR, ""),
    "irbank.net": ("IR BANK (EDINET mirror)", _AGGREGATOR, ""),
    "kabutan.jp": ("Kabutan", _AGGREGATOR, ""),
    "finance.naver.com": ("Naver Finance", _AGGREGATOR, ""),
    "fnguide.com": ("FnGuide", _AGGREGATOR, ""),
    "statusinvest.com.br": ("Status Invest", _AGGREGATOR, ""),
    "fundamentus.com.br": ("Fundamentus", _AGGREGATOR, ""),
    # ---- document-sharing hosts: anyone can upload a "copy" there
    "scribd.com": ("Scribd", _FILE_HOST, ""),
    "issuu.com": ("Issuu", _FILE_HOST, ""),
    "slideshare.net": ("SlideShare", _FILE_HOST, ""),
    "yumpu.com": ("Yumpu", _FILE_HOST, ""),
    "fliphtml5.com": ("FlipHTML5", _FILE_HOST, ""),
    "docplayer.net": ("DocPlayer", _FILE_HOST, ""),
    "studocu.com": ("Studocu", _FILE_HOST, ""),
    "docs.google.com": ("Google Docs", _FILE_HOST, ""),
    "drive.google.com": ("Google Drive", _FILE_HOST, ""),
    "googleusercontent.com": ("Google user content", _FILE_HOST, ""),
    "dropboxusercontent.com": ("Dropbox", _FILE_HOST, ""),
    "onedrive.live.com": ("OneDrive", _FILE_HOST, ""),
    "1drv.ms": ("OneDrive", _FILE_HOST, ""),
    # ---- re-upload, document-sharing and library-mirror hosts (ruling R1,
    # industry reports). Curated from memory, unverified, like every list in
    # this module; extend from real captures. An industry report found by
    # open search is as often somebody's re-upload as the publisher's own copy,
    # and a copy on someone else's site is not the report released freely:
    # a paid study uploaded to one of these is still a paid study. The brand
    # families with many country editions are in _REUPLOAD_BRANDS below.
    # archive.org copies are refused above, as the Internet Archive.
    "dokumen.pub": ("dokumen.pub", _FILE_HOST, ""),
    "dokumen.tips": ("dokumen.tips", _FILE_HOST, ""),
    "pdfcoffee.com": ("PDFCOFFEE", _FILE_HOST, ""),
    "documents.pub": ("documents.pub", _FILE_HOST, ""),
    "kupdf.net": ("KUPDF", _FILE_HOST, ""),
    "kupdf.com": ("KUPDF", _FILE_HOST, ""),
    "idoc.pub": ("idoc.pub", _FILE_HOST, ""),
    "pdfdrive.com": ("PDF Drive", _FILE_HOST, ""),
    "calameo.com": ("Calaméo", _FILE_HOST, ""),
    "coursehero.com": ("Course Hero", _FILE_HOST, ""),
    "researchgate.net": ("ResearchGate", _FILE_HOST, ""),
    "academia.edu": ("Academia.edu", _FILE_HOST, ""),
    "pdfslide.net": ("PDFSLIDE", _FILE_HOST, ""),
    "silo.tips": ("silo.tips", _FILE_HOST, ""),
    "epdf.pub": ("epdf.pub", _FILE_HOST, ""),
    "library.lol": ("Library Genesis mirror", _FILE_HOST, ""),
    # The review's further names for the same families, curated from memory
    # and unverified like the rest: Library Genesis's own domain, the
    # Z-Library login and old-mirror names, the sibling names of dokumen.pub
    # and silo.tips, and the re-upload aggregators that rank for "<topic>
    # report filetype:pdf". Missing, an ebin.pub copy of a paid outlook was
    # filed with its receipt saying it came from "the publisher's own site".
    # Multi-TLD brands of these are in _REUPLOAD_BRANDS.
    "lib.rus.ec": ("Library Genesis", _FILE_HOST, ""),
    "ebin.pub": ("ebin.pub", _FILE_HOST, ""),
    "vdoc.pub": ("vdoc.pub", _FILE_HOST, ""),
    "doku.pub": ("doku.pub", _FILE_HOST, ""),
    "silo.pub": ("silo.pub", _FILE_HOST, ""),
    "documents.tips": ("documents.tips", _FILE_HOST, ""),
    # ---- press-release wires: a reprint, not the company's own copy
    "prnewswire.com": ("PR Newswire", _NEWSWIRE, ""),
    "businesswire.com": ("Business Wire", _NEWSWIRE, ""),
    "globenewswire.com": ("GlobeNewswire", _NEWSWIRE, ""),
    "accesswire.com": ("ACCESSWIRE", _NEWSWIRE, ""),
    "newsfilecorp.com": ("Newsfile", _NEWSWIRE, ""),
    "publicnow.com": ("PUBLICNOW", _NEWSWIRE, ""),
}

# Aggregator brands that run one site per country under many TLDs
# (morningstar.co.uk, morningstar.com.au, morningstar.de, ...). Matched on the
# registered name's first label so a new country edition is caught without a
# release. Only distinctive brands: a short one such as "dnb" would also match
# DNB Bank ASA's own site, so those stay exact entries above.
_AGGREGATOR_BRANDS = {
    "annualreports": "AnnualReports", "marketscreener": "MarketScreener",
    "morningstar": "Morningstar", "scribd": "Scribd", "issuu": "Issuu",
    "slideshare": "SlideShare", "yumpu": "Yumpu", "fliphtml5": "FlipHTML5",
    "zonebourse": "Zonebourse",
}

# Re-upload families that run one site per TLD (vdocuments.net, .mx, .site;
# docplayer.net, .es, .com.br; the Z-Library and Library Genesis mirrors, which
# move domain whenever one is seized). Matched on the registered name's first
# label, as _AGGREGATOR_BRANDS is, and only distinctive names: "documents"
# alone would take documents.<anything>, so documents.pub is an exact entry
# above. Curated from memory, unverified (ruling R1).
_REUPLOAD_BRANDS = {
    "vdocuments": "vdocuments", "fdocuments": "fdocuments", "docplayer": "DocPlayer",
    "dokumen": "dokumen", "pdfcoffee": "PDFCOFFEE", "pdfdrive": "PDF Drive",
    "z-lib": "Z-Library", "z-library": "Z-Library", "zlibrary": "Z-Library",
    "1lib": "Z-Library", "libgen": "Library Genesis", "studocu": "Studocu",
    "calameo": "Calaméo", "coursehero": "Course Hero",
    # The review's additions. Short or ordinary words stay exact entries above
    # ("doku", "silo", "ebin" could be somebody's own name); these could not.
    "annas-archive": "Anna's Archive (Library Genesis / Z-Library mirror)",
    "b-ok": "Z-Library", "singlelogin": "Z-Library", "epdf": "epdf",
    "pdfslide": "PDFSLIDE", "docslib": "Docslib", "studylib": "Studylib",
    "1library": "1Library", "123dok": "123dok", "readkong": "ReadKong",
    "pdf4pro": "PDF4PRO", "doczz": "doczz", "anyflip": "AnyFlip", "pubhtml5": "PubHTML5",
}

# Government namespaces. A ministry, regulator or registry publishes there; a
# company does not. Treated as never the own site, so a state-owned enterprise
# whose report sits on a ministry's host goes to the analyst — the safe error.
_GOVERNMENT_SUFFIXES = (
    "gov", "mil", "gov.uk", "gov.in", "nic.in", "go.jp", "go.kr", "gov.br", "gov.cn",
    "gov.hk", "gov.au", "gc.ca", "canada.ca", "gouv.fr", "gob.mx", "gob.es", "gov.it",
    "gov.pl", "gv.at", "fgov.be", "gov.ie", "gov.pt", "gov.ro", "gov.cz", "bund.de",
    "europa.eu", "gov.sa", "gov.ae", "gov.sg", "gov.my", "go.th", "gov.tr", "go.id",
    "gov.tw", "gov.il", "gob.ar", "gov.ar", "gov.vn", "gov.ph", "gov.bd", "gov.eg",
    "gob.cl", "gov.cl", "gov.pk", "gob.pe", "gov.ng", "gov.kz", "gov.co", "gov.za",
    "gov.ru", "admin.ch")


# Longest listed suffix first, so "mops.twse.com.tw" is reported as itself
# rather than as the exchange it sits under.
_NOT_OWN_SITE_ORDER = tuple(sorted(_NOT_OWN_SITE, key=len, reverse=True))


def _under(host: str, suffix: str) -> bool:
    return host == suffix or host.endswith("." + suffix)


def not_own_site_host(host: str) -> str | None:
    """Why this host is never the company's own site, or None when it may be.

    None is NOT a finding that the host is the company's site. It only means
    the host is not one this module knows to be somebody else's; proving it
    belongs to the entity is the proof test's job.
    """
    h = _host(host)
    if not h:
        return "no host to judge"
    for listed in _NOT_OWN_SITE_ORDER:
        if _under(h, listed):
            who, what, extra = _NOT_OWN_SITE[listed]
            reason = f"{h} belongs to {who} ({what}), not the company's own site"
            return f"{reason}; {extra}" if extra else reason
    if _shared_platform_host(h):
        # A path-style bucket URL (s3.amazonaws.com/<bucket>/...) puts every
        # tenant on this one host, so the host cannot say whose file it is,
        # and a platform's bare name is nobody's investor site. Refused here,
        # before any reviewer's allowed host is consulted: allowing this host
        # would allow every tenant on it.
        return (f"{h} is shared hosting, where every tenant's files sit under one name, "
                "not the company's own site")
    if _multi_tenant_file_host(h):
        # The same for a file host that is not a bucket: s2.q4cdn.com serves
        # every Q4 client's reports, the tenant named only in the path. While
        # it was not refused, a reviewer who allowed it for one issuer allowed
        # every issuer on it. Such an entity's reports go to an analyst for now.
        return (f"{h} serves many tenants' files under one name, so the host cannot say "
                "whose file it is; not the company's own site")
    brand = registrable_domain(h).split(".", 1)[0]
    if brand in _AGGREGATOR_BRANDS:
        return (f"{h} belongs to {_AGGREGATOR_BRANDS[brand]} ({_AGGREGATOR}), "
                "not the company's own site")
    if brand in _REUPLOAD_BRANDS:
        return (f"{h} belongs to {_REUPLOAD_BRANDS[brand]} ({_FILE_HOST}), "
                "not the company's own site")
    for suffix in _GOVERNMENT_SUFFIXES:
        if _under(h, suffix):
            return (f"{h} is a government host (regulator, registry or ministry), "
                    "not the company's own site")
    return None
