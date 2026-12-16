# ADR-0039 — A public document is fetched only where its source permits it, and a barrier is a stop

**Status:** accepted · **Date:** 2026-10-27
**Amends:** ADR-0026 (a document the platform fetched from the entity's own
publication, under a permission receipt, is evidence and not external material)
**Extended by:** ADR-0040 (industry reports from open search, under this
boundary unchanged, kept once in a shared library and filed into each case as
its own copy)

**Amended by ADR-0042:** nothing is sent unless a business admin's switch,
`internet_documents_enabled` under Masters > Settings, is on and `CAM_RETRIEVAL_CONTACT`
is set. The switch ships off, on a new installation and an upgrade alike. Both lookup
routes refuse while it is off (`409 internet_documents_off`) or cannot be read (`503`),
before anything is written; a lookup already running asks it before every request it
sends, GLEIF included, and before anything is filed, and stops with the reason
`internet_documents_off`, which opens no fallback and counts as `blocked` in the
per-country counts, as a missing contact does. So a deployment that "sends nothing at
all until `CAM_RETRIEVAL_CONTACT` names its operator" (*Consequences*) now also sends
nothing until the switch is on.

## Context

The bank asked for one tool with one entry screen: an analyst types in an
entity and gets back its published annual report and audited financial
statements, the same way in every one of the top fifty economies. Its build
specification (*Global Document Retrieval Tool*, 27 October 2026) is mostly a
list of things the tool must never do, and says why in one sentence:

> Getting past such controls can constitute unauthorised access under the law
> of several target markets, and a document obtained that way cannot be relied
> on or defended in a credit file.

Two further decisions were the user's own, taken during the build: every country
is cleared for the demonstration, and a lookup asks for **every document kind an
entity publishes** — interim reports, results, presentations, call transcripts,
ESG and governance reports, ratings and prospectuses as well as the two the
specification names.

Three things made this harder than writing a downloader.

**A prohibition implemented as a rule each caller follows holds until the first
caller that does not.** The package has nine callers of the outside world — five
official feeds, GLEIF, the search vendor, the robots reader and the engine's own
page, terms and document fetches — written by different hands at the same time. Each way of breaking the boundary is one line
that reads as a convenience: an `httpx.Client()` built inside a feed module, whose
default redirect handling follows a 302 to a sign-in page and keeps the session
cookie it was handed; a retry on 429 copied from an API client, where it is good
manners; a `Mozilla/5.0` User-Agent added because one site answered 403 to anything
else. None of them fails a test that was not written to catch it, and each is the
access the sentence above is about.

**Two pairs of sentences in the specification pull against each other.** §4 says
*unclear means no*; §6 layer 1 says *make unclear rare*. AC5 says a register hit
*performs no new finding or checking*; §8 says the robots instruction *is re-read
on every visit*. Each pair has a reading under which both hold, and an
implementation that picked the other reading would satisfy one sentence by
breaking its partner.

**ADR-0026 drew a line this feature lands on.** Material from outside the file is
withheld from the fact extractor, so no figure can rest on it. A fetched annual
report is web content by origin and audited accounts by content. Filed on the
wrong side of the line, either the most authoritative document in the file cannot
support a figure, or a search result can.

## Decision

**Every outbound request goes through one fetcher that can only ask and can only
stop. Permission is read from the source on every visit. Whatever the tool cannot
clear goes to a person, along with the reason. What it does fetch is filed as a
case document, beside a receipt that records why the fetch was allowed.**

### 1 — The boundary belongs to the fetcher, not to each caller

`cam.services.retrieval.fetcher.PoliteFetcher` is the only object in the package
that sends anything outside the platform, and each of its refusals is enforced in
code rather than left to whoever calls it:

| It will not | Enforced by |
|---|---|
| send anything but GET | no method parameter; a request hook refuses any other method, or a body, at the last moment before the wire — so code that reaches past `get` for the underlying client still cannot submit a form |
| keep or send a cookie | a jar policy that stores nothing, and the same hook refusing any request that carries one |
| look like a browser or a search engine's crawler | a User-Agent carrying a browser's token (`Mozilla/`, `Chrome/`, `Safari/`, `AppleWebKit/`, `Edg/`, `like Gecko`, …) or a crawler's name (`Googlebot`, `bingbot`, …) is refused when the fetcher is built. Sites allow-list those, and wearing one to get in is getting past a control |
| send a request that does not name its operator | the User-Agent carries the operator's contact, `CAM_RETRIEVAL_CONTACT`. With none configured the engine never builds a fetcher and nothing is sent at all, GLEIF included; the default fetcher factory refuses as well (below) |
| add a header of its own choosing | only `Accept` and `Authorization`; `Authorization` is dropped on a redirect to another host and stays dropped |
| ask twice | a barrier is raised the first time it is met, and its host is remembered for the life of the fetcher, so a later request to that host raises the same barrier without being sent. Beyond the lookup the engine keeps a record of it, and every hop of every later request is checked against that record (*A barrier outlives the lookup that met it*, below) |
| reach inside the platform | non-http(s) schemes, credentials in a URL, a port other than the scheme's own, `localhost`, single-label names, suffixes that are never public (`.internal`, `.local`, `.svc`, …) and non-public IP literals are refused before sending, on the first request and on every redirect hop. On the real network a name is also resolved just before it is sent to, and refused when any address it resolves to is not public (*What this does not do* says how far that goes) |
| follow a redirect somewhere it would not have been sent | `get(..., screen=)` asks the caller about every hop, the URL itself and each redirect target, before anything is sent to it; a hop the screen refuses is a `refused_url` and nothing goes to it. The engine screens every fetch from a site (below) |

`tests/test_retrieval_fetcher.py::test_no_module_in_the_retrieval_package_goes_around_the_fetcher`
walks the package's syntax trees and fails the build if any other module
constructs an HTTP client. The one exception is `resolver.py`, and it may only use
the platform's own `gateway_client`. The guard is tested against each way around
it (`test_the_guard_catches_each_way_around_the_fetcher`). A guard that walked the
wrong directory would pass on every tree, so it is also proven to be walking the
real package.

The reason this is structural, rather than a rule written into each caller, is
ADR-0017's and ADR-0026's: a guarantee at the boundary binds every caller, and a
rule each caller remembers binds only the callers that remembered. When the cost
of forgetting is a defect, a convention is enough. Here the cost is an access the
law may call unauthorised, done in the bank's name, so it is not.

`get` raises a barrier or a fetch error and nothing else, whatever a site sends.
A redirect to a malformed international name (`xn--a-.example`) used to escape as
an `IDNAError` and fail the whole lookup, taking every kind not yet tried with it
(`test_only_a_barrier_or_a_fetch_error_ever_leaves_get`).

**No request leaves without the operator's name on it.** A User-Agent that names
only the product is honest about what is asking and silent about who, so a site
has nobody to tell to stop. Every request carries the operator's contact, and
when `CAM_RETRIEVAL_CONTACT` is blank the service sends nothing: not to GLEIF, a
feed or a site. The check sits where the lookup's fetcher would first be built,
so a lookup that sends nothing anyway (a typed country the gate refuses, a
reviewer's `manual`) ends as it always did, and every other kind falls back `fetch_failed` with the reason
*"retrieval_contact is not set; the tool sends no request that does not name its
operator"*. No default contact ships anywhere (code, compose, the env templates,
these docs), because a contact copied from an example names somebody else. The
service logs a warning at startup and `run_stack` prints one when it is unset.

> **Corrected after review.** The first version shipped `retrieval_contact`
> empty and, empty, sent the bare product token `CAM-Retrieval/1.0`. Only the SEC
> EDGAR feed refused to send without a contact, because SEC's policy names that
> case; every company site got an anonymous request, and in the review's probe the
> report was downloaded on one. Pinned by
> `test_no_request_leaves_without_the_operator_named_in_the_user_agent` and
> `test_the_start_script_and_the_service_tell_the_operator_to_name_a_contact`.

The engine adds four structural properties of its own:

- **The fetcher is built on first use, one per lookup.** A lookup whose stated
  country the gate refuses never builds one, so AC8's "no live fetching" is true
  by construction rather than by every early return remembering to send nothing.
  The AC8 test counts the fetchers built, not only the requests sent. One fetcher
  per lookup, and never a shared one, because the fetcher's memory of barred
  hosts would otherwise carry one entity's barrier into another entity's search
  with no record of it and nothing that ends it. What does outlive a lookup is a
  stored barrier record about one site, which a reviewer's decision or a
  cool-down ends (below).
- **A barrier is raised, not returned.** `_Halt` unwinds every loop at once, so
  no code path can forget to check a flag and send one more request to a site
  that has just said no. Documents already downloaded and confirmed before the
  barrier are still filed, because filing goes to the platform's own document
  service and asks nothing more of the outside world.
- **Every hop is judged as if it had been linked directly.** Each fetch from a
  site passes the fetcher a screen (`_site_screen`), which sees every hop in the
  form httpx will send it. A hop must be on no exchange, regulator, registry,
  feed or aggregator host; on the verified site's registrable domain or a host a
  reviewer allowed for it; and positively allowed by robots.txt. For a hop onto
  an allowed host that robots.txt is the target host's own, read then, through
  the same fetcher. A refused hop is the check it failed: `not_own_site` (check 3)
  or `robots_disallowed` / `robots_unavailable` (check 2), for the kind and as a
  review item. A barrier met on the target's robots.txt stops the entity like any
  other. The receipt's `own_site` and `investor_section_open` details name the
  URL the file was served from.
- **The host judged is the host contacted.** `countries._host` folds the three
  IDNA full stops (U+3002, U+FF0E, U+FF61) to ".", lower-cases and IDNA-encodes,
  and robots.txt is matched to its origin as httpx reads it. The host check 3
  looks at is therefore the one the fetcher will contact.

> **Corrected after review.** The first version checked the exchange list, the
> allowed hosts and robots.txt on the URL it asked for, and never on where the
> answer came from. The fetcher followed any public redirect. So a company's PDF
> link that answered 302 to HKEXnews sent a GET to an exchange §7 says is never
> fetched from, and the file was filed under a receipt saying `own_site` passed,
> because the *requested* host was the company's. A same-host redirect into a
> path robots.txt disallows was filed under a receipt saying robots allowed the
> path asked for. A redirect onto a third party's host was filed without that
> host's robots.txt being read, while the same file linked directly was refused
> as `not_own_site`. Separately, `www1.hkexnews。hk`, spelled with an
> ideographic full stop, matched no listed host and passed check 3, and the fetcher then sent robots.txt and page requests to
> `www1.hkexnews.hk`. Pinned by
> `test_a_redirect_from_the_companys_link_into_an_exchange_is_never_sent`,
> `test_a_redirect_into_a_path_robots_disallows_is_never_sent`,
> `test_a_redirect_to_another_partys_host_is_refused_as_a_direct_link_to_it_is`,
> `test_a_redirect_to_a_host_a_reviewer_allowed_is_sent_only_where_its_own_robots_allow`,
> `test_the_receipt_describes_the_url_the_document_was_served_from`, and at the
> fetcher `test_a_hop_the_screen_refuses_is_never_sent` and
> `test_the_screen_sees_the_host_httpx_will_contact`; the host reading by
> `test_the_host_judged_is_the_host_the_fetcher_contacts`. Every earlier test
> linked the file directly, which is why the hole survived. One consequence is
> deliberate: a redirect to a sister domain (`.de` to `.com`) is now refused and
> flagged, and a reviewer who knows it is the company's adds it to `allowed_hosts`.

**The path judged is the path the server will serve.** robots.txt is matched
against three readings of a URL's path, and any reading the rules put off limits
is off limits. The first is the path as written, which is RFC 9309's own reading.
The second is the path as resolved: escapes of unreserved characters decoded
(`%2e` is `.`) and dot segments removed (RFC 3986 §5.2.4). The third is the path
as a lenient server reads it: `%2F` and `%5C` taken as `/`, runs of slashes
merged, `;parameters` dropped, then dot segments removed. nginx, IIS and servlet
containers each do part of that before they serve anything. Only the check
normalises. The URL sent is the one the site published, because a request for
some other address is a request nobody vouched for.

> **Corrected after review.** The first version decoded `%2e` and never removed
> dot segments, so `/investors/%2e%2e/private/annual-report-2025.pdf` was matched
> as written, passed `Disallow: /private/`, and was fetched and filed. A
> normalising server serves `/private/annual-report-2025.pdf` for it. Pinned by
> `test_dot_segments_are_resolved_before_matching`,
> `test_what_a_more_lenient_server_would_serve_is_judged_too`,
> `test_a_dotted_path_out_of_a_whitelisted_section_is_not_in_it` and, end to end,
> `test_a_dotted_link_into_a_shut_section_is_never_sent_and_an_open_one_is_sent_as_written`.
> `test_normalising_the_path_closes_nothing_it_should_not_and_opens_nothing` is
> the control.

**On shared hosting the site is the tenant, not the platform.** Check 3 keys a
site on its registrable domain, and so does the barrier memory (below). On a
platform that gives each customer a name of its own, such as
`acme-ir.azurewebsites.net`, an issuer's `q4web.com` site or `<org>.my.site.com`,
the registrable domain is the tenant's name under the platform's suffix
(`countries.registrable_domain`). Another tenant is therefore never "the entity's
own site", and one tenant's barrier keeps no other company away. Two kinds of host
are refused outright by `not_own_site_host`, before any reviewer's `allowed_hosts`
is read:

- **a platform's bare name**, with no tenant in it (`azurewebsites.net`,
  `s3.amazonaws.com`), which is nobody's investor site;
- **a multi-tenant file host**, where many customers' files sit under one host
  name and the customer is named only in the path (`s2.q4cdn.com/<issuer>/`,
  `sites.google.com/view/<site>`, `cdn.shopify.com`, `www.dropbox.com`,
  `firebasestorage.googleapis.com`, …). Nothing in such a host can say whose file
  it is, so a reviewer who allowed it for one issuer would allow every issuer on
  it. An entity whose reports sit there goes to an analyst. An allowance of host
  *and* tenant path, which would let a reviewer vouch for one issuer's files, is
  not built (*What this does not do*).

**Both lists are curated from memory and unverified.** They name the platforms a
company's investor pages and report files are commonly found on, written from
recollection of how those platforms name their customers, not from captures of
real investor sites. They are meant to be extended, and corrected, from real
captures. Each gap fails in a known direction. A shared-hosting platform missing
from the list is keyed by its own domain, so its tenants share one key: check 3
would take another tenant's host as the entity's own, and one tenant's barrier
keeps every company on the platform away until a reviewer decides. A file host
missing from its list can be allowed by a reviewer for all of its tenants at once.

> **Corrected after review.** The first version had no list of shared-hosting
> suffixes, so every app on `azurewebsites.net` had the key `azurewebsites.net`.
> A company's report link that redirected to `somebody-else.azurewebsites.net` was
> fetched and filed with `own_site` passed, as "the entity's own site
> (azurewebsites.net)". The same held for `github.io`, `cloudfront.net`,
> `amazonaws.com` and `windows.net`. Pinned by
> `test_on_shared_hosting_the_tenant_is_the_site_not_the_platform`,
> `test_a_shared_host_with_no_tenant_in_its_name_is_never_the_own_site` and
> `test_a_redirect_to_another_tenant_on_the_same_platform_is_never_sent`;
> `test_the_platform_companies_own_sites_are_ordinary_sites` is the control.

> **Corrected after review.** The list was incomplete, and then the gap
> got wider. The next review found tenants still sharing one key on `azurefd.net`,
> `a.run.app`, `ondigitalocean.app`, `jimdofree.com`, `hs-sites.com`,
> `godaddysites.com`, `notion.site` and `execute-api.<region>.amazonaws.com`, which
> keyed as `amazonaws.com`. Those were added. Keying the barrier memory on the same
> key then made every remaining gap cross-entity: a 429 on `acme-eins.q4web.com`
> kept another company's `zwei-ir.q4web.com` away while acme's review item was
> open. The IR platforms (`q4web.com`, `investorroom.com`, `mediaroom.com`,
> `gcs-web.com`), two CDNs (`akamaized.net`, `b-cdn.net`), app hosts
> (`wpengine.com`, `pantheonsite.io`, `cloudfunctions.net`, `azure-api.net`,
> `hs-sites-eu1.com`) and Salesforce sites (`my.site.com`, every one of which had
> keyed as `site.com`) were added. Pinned by the `test_retrieval_gate.py`
> parametrisations of `test_on_shared_hosting_the_tenant_is_the_site_not_the_platform`
> and `test_a_shared_host_with_no_tenant_in_its_name_is_never_the_own_site`, and by
> `test_a_barrier_on_one_tenant_of_an_ir_platform_leaves_another_company_alone`
> (an IR platform, an app host, Salesforce sites). None of these names was checked
> against a real capture.

> **Corrected after review.** At first no file host was refused, so a
> reviewer who allowed `s2.q4cdn.com` for one issuer allowed every Q4 client's
> reports. The first list (`q4cdn.com`, Google Sites, Shopify's CDN,
> Squarespace's, Wix's, Webflow's, HubSpot's, Contentful, Sanity, Cloudinary,
> `raw.githubusercontent.com`) left out the path-style file hosts. `www.dropbox.com`,
> `app.box.com`, `firebasestorage.googleapis.com`, GoDaddy's `img1.wsimg.com` and
> Duda's `irp.cdn-website.com` were then added. Pinned by
> `test_a_file_host_that_puts_every_tenant_under_one_name_is_never_the_own_site` and
> `test_a_reviewer_cannot_allow_a_multi_tenant_file_host`;
> `test_a_tenant_named_in_the_host_on_those_platforms_is_still_a_site` is the
> control.

A barrier is a login (401/407, a sign-in path, a password form), a human check
(a bot vendor's interstitial, or a captcha widget where the answer is the
challenge: see *A captcha widget is judged by what the tool asked for*), a block
(403/451, or a firewall's block page) or a rate limit (429, or 503 with a
challenge or `Retry-After`). Where the status table names a barrier, the status
decides which one it is and the body only adds detail: a 403 carrying a DataDome
page is still `blocked`. Where the status names only an error, or a success, the **body**
decides. A bot vendor's challenge under any such status of 400 or more (a 405, a
404, a 500) is a human check. A firewall's block page under any such status, 200
included, is a block, recognised by the vendor's own sentence rather than by
words an ordinary page uses (F5 BIG-IP ASM, Cloudflare, Sucuri, Imperva
Incapsula). That covers robots.txt too, which is read through the same `get`.
Meeting any barrier ends the entity: every kind still open is `blocked`, and the
site goes to the review queue.

> **Corrected after review.** This said the status decides and the body only
> adds detail, and the first version read a body only on a 2xx page, only for a
> login or a human check. AWS WAF answers its CAPTCHA with 405, which became an
> ordinary `server_error`. The engine took that as "no document at this URL",
> asked the same host for its next one, and filed what it found. F5's ASM serves
> its block page with 200, which was read as a document, and at /robots.txt as a
> robots file with no rules, which allows everything. Each was the second
> attempt this decision exists to forbid. Pinned by
> `test_a_challenge_page_under_any_error_status_is_a_human_check`,
> `test_a_firewall_block_page_is_blocked_whatever_status_it_comes_under` and
> `test_a_firewall_block_page_served_200_at_robots_txt_is_refused_not_read_as_rules`.
> The 405 and the 200 come from the vendors' documentation; neither was observed
> live.

> **Corrected after review.** Reading every error page's body made an older false
> positive worse. Cloudflare puts its JavaScript-detection sensor into ordinary
> pages, and the pattern let through only the sensor's older path
> (`/cdn-cgi/challenge-platform/scripts/jsd/`), not the one pages load today
> (`/cdn-cgi/challenge-platform/h/<letter>/scripts/jsd/…`). Every page on such a
> site read as a challenge. A missing robots.txt answered with the site's own 404
> page read as a human check rather than as "no robots.txt", and the entity
> stopped at a barrier nobody had put up. Both sensor paths are now ordinary, and
> Cloudflare's real interstitial markers still match however long the page is.
> Pinned by `test_cloudflares_detection_sensor_on_an_ordinary_page_is_not_a_challenge`,
> `test_cloudflares_interstitial_scripts_are_still_a_challenge` and
> `test_a_missing_robots_txt_on_a_cloudflare_site_is_absent_not_a_challenge`. The
> current path was taken from public scans of site scripts, not from a capture of
> our own. A third sensor path, `/h/<x>/scripts/invisible.js`, is remembered but
> unverified and has not been exempted, so a page that loads it would read as a
> challenge, which is the closed direction.

**A captcha widget is judged by what the tool asked for.** An interstitial's own
marker (`cf-chl`, "checking your browser", DataDome's, PerimeterX's, Akamai's,
Incapsula's, AWS WAF's, "verify you are human") is a human check wherever it
appears. A captcha **widget** (`g-recaptcha`, `h-captcha`, `cf-turnstile`) is
different, because it guards a form: an investor page's e-mail-alert signup, or a
contact form. The fetcher never submits a form, so a page that carries one is as
readable as it was. Read as a barrier, it sends a readable investor page to an
analyst for nothing, which is the opposite of what §6 layer 1 asks. But a widget
on the answer to a request for a *file* is the gate in front of that file. So
`get(..., expect=)` says what the caller asked for, and the answer decides only
how a widget on a 2xx HTML page is read:

| asked for | a captcha widget on a 2xx HTML answer is |
|---|---|
| `"page"`: the investor page, a listing page, the site's root, a terms page | a barrier only when the page carries no more visible text than a challenge does: 2,000 characters (`INTERSTITIAL_TEXT_CHARS`), counted once scripts, styles, comments and tags are removed. Every vendor page the tests pin is under 200. An investor page with its navigation, report list and footer runs to thousands. A lean investor page under the threshold costs an analyst's look |
| `"listing"`: any of those at a download-shaped address (below) | as for `"page"`, but only when the page links at least one document file: an anchor a reader could follow whose path ends in `.pdf`, `.docx`, `.xlsx`, `.txt` or `.csv`. A file named only in a script, a comment, the text, a query string or a form's action does not count. Otherwise a barrier, however long the page |
| `"document"`: every download, every feed API call, GLEIF, SerpApi, and **the default** | a barrier, however long the page |
| `"robots"`: robots.txt, which `read_robots` asks for | a barrier, however long the page |

Under an error status a widget is a barrier whatever was asked for. The default is
the strict reading, so a call that does not say what it asked for fails closed,
and a value the fetcher does not know is refused before anything is sent. The
engine says `"page"` only for HTML it requests in order to read it, and two further
rules settle the cases in between:

- **A download-shaped address is a listing request, and an address with a
  document extension a document request.** A path segment, or a word inside one,
  or a query key that may hand out a file, in the languages in scope, makes the
  address download-shaped: `download(s)`, `herunterladen`, `telecharger`,
  `descargar`, `scarica`, `baixar`, `pobierz`, `getfile`, `viewfile`, `file(s)`,
  `attachment(s)`, `dl`, and query keys such as `file=`, `download=` and
  `attachment=` (`_download_shaped`). Without a document extension, such an
  address is asked for as a `"listing"` wherever it appears: as the page the proof
  is read on, as a listing, among the documents the search found, and on a
  register visit. A listing names its documents and a download gate does not, so
  the gate stops the entity and the investor page at `/investors/downloads/` is
  read as the page it is. A listing that answers with the file itself is that
  document. When the only candidate on a site that is not a document file hands
  out a file, the proof is read on the site's root instead. This is **a heuristic,
  not a finding**, and its lists err long. It picks no new link off a page:
  `document_links` still takes document files only, because taking links on a
  guess would err in the other direction.
- **A document request that lands on a page this lookup has already read is "not
  the document".** When a link, after redirects, arrives at a URL this lookup has
  already read as a page with no barrier (typically a stale report link sent back
  to the investor page), the hop is refused before it is sent, and the kind goes
  on to its next candidate. It is neither a barrier nor a failed check, so nothing
  is flagged and nothing is remembered. A document request that lands on a page
  this lookup has **not** read is still read strictly.

> **Corrected after review.** The first version read a widget marker as a human
> check on any page. An investor page whose e-mail-alert signup carried a
> reCAPTCHA stopped the entity, and the site went to a reviewer, on a page the
> tool could read in full. Pinned by
> `test_a_captcha_guarding_a_form_on_a_readable_page_is_not_a_barrier`,
> `test_a_widget_page_is_a_human_check_up_to_the_interstitial_size_and_not_beyond`
> (both sides of the threshold),
> `test_an_interstitial_marker_is_a_human_check_however_long_the_page` and
> `test_a_captcha_widget_on_an_error_page_is_still_a_human_check`.

> **Corrected after review.** The correction above was too blunt. It weighed
> every page by its length, whatever had been asked for. A captcha download gate
> in the site's own theme carries the site's navigation, footer and cookie notice.
> The German one in the review's probe measured 2,228 visible characters, and a
> four-language hCaptcha gate 3,517. So the gate in front of a report read as "not
> the document", and the engine asked the same site for its next URL and filed the
> report: the gate, engineered around. At robots.txt a site-wide themed captcha
> wall read as a file with no rules, which allows everything, and the tool went on
> to the investor page and took the entity's proof from the wall's footer. Before
> the correction both cases ended `blocked` after one request; the correction
> itself opened them. `expect` closed them. Pinned by
> `test_a_captcha_page_answering_a_request_for_a_file_is_a_human_check_however_long`,
> `test_a_captcha_gate_on_a_report_link_stops_the_entity_and_its_next_url_is_never_asked`,
> `test_a_captcha_wall_in_the_sites_theme_at_robots_txt_is_refused_not_read_as_rules`,
> `test_a_sitewide_captcha_wall_answering_robots_txt_stops_the_entity_after_one_request`,
> `test_only_html_the_tool_reads_as_a_page_is_asked_for_as_a_page`,
> `test_the_same_captcha_in_answer_to_a_document_link_stops_the_entity` and
> `test_an_expectation_the_fetcher_does_not_know_is_refused_before_anything_is_sent`;
> `test_a_readable_page_with_a_signup_captcha_on_it_is_read_as_the_page_it_is` is
> the control.

> **Corrected after review.** `expect` was decided by the URL's extension alone,
> so a gated download link with none was asked for as a page. In the probe, the
> search returned the themed gate at `/investors/download/geschaeftsbericht-2025`.
> It was read as a listing page, its widget was taken for a signup form, and the
> engine fetched and filed the same site's report (`complete`). Download-shaped
> addresses were made document requests, and are now listing requests (two notes
> below). Pinned by
> `test_a_download_shaped_address_is_a_document_extension_or_not` and
> `test_an_extensionless_download_link_answered_by_a_captcha_gate_stops_the_entity`.

> **Corrected after review.** The strict reading of a document request had a
> fail-closed cost of its own. A stale report link that answered 301 to the very
> investor page the lookup had just read, as a page, reached that page as a
> "document", and the newsletter captcha on it was a human check. The lookup ended
> `blocked`, the real report was never asked for, and the barrier memory kept the
> site away until a reviewer decided. Pinned by
> `test_a_stale_report_link_redirecting_to_the_page_just_read_is_not_the_document`;
> `test_a_stale_report_link_redirecting_to_a_page_not_read_is_still_strict` is the
> control. One path still flagged it: a register entry saved before the
> download-shaped rule can hold a listing page at `/investors/downloads/`, which is
> now asked for as a document. When it redirected to the page just read, the
> refusal opened a `document_unconfirmed` review item, naming a check `""` that no
> reviewer could answer, on a site with nothing wrong with it. Pinned by
> `test_a_saved_download_shaped_listing_that_leads_back_to_the_page_flags_nothing`.

> **Corrected after review.** Asking for a download-shaped address as a document
> closed the gate and shut out investor pages named like download sections. The
> page at `/investors/files-and-reports/` carried the e-mail-alert reCAPTCHA that
> pages are allowed, and fetched as a "document" it was a human check: the entity
> stopped, a review item opened, and the barrier memory kept the site off. The
> same happened on the register visit of an entity verified on
> `/investors/downloads/` before the rule. Without a widget, the page was filed as
> a document, refused by confirm and given a receipt `unconfirmed`. The fourth
> expectation, `"listing"`, separates the two, because a gate links no document.
> Pinned by `test_a_listing_that_links_its_documents_keeps_its_signup_captcha_a_form`,
> `test_a_listing_that_links_no_document_is_the_gate_its_captcha_says_it_is`,
> `test_only_a_link_a_reader_could_follow_to_a_document_makes_a_listing` and
> `test_a_listing_short_enough_to_be_the_challenge_is_one_whatever_it_links`;
> `test_an_extensionless_download_link_answered_by_a_captcha_gate_stops_the_entity`
> still holds.

> **Corrected after review.** The engine also dropped download-shaped addresses
> as candidates for the page the proof is read on, and as the kind's listing. When
> the search returned only the investor page at `/investors/downloads/` and the
> report, the proof was read on the site's root, a 404 there, and the kind fell
> back `fetch_failed`. A download-named listing beside the investor page was the
> first "document" tried, fetched strictly. They are candidates again, asked for as
> listings. Pinned by
> `test_an_investor_page_named_like_a_download_section_is_read_as_the_page` (four
> languages), `test_a_download_named_investor_page_with_a_signup_captcha_stops_nothing`,
> `test_a_register_entry_verified_on_a_download_named_page_is_still_read`,
> `test_a_download_named_investor_page_gets_no_receipt_as_a_document` and
> `test_a_download_named_listing_among_the_reports_is_read_as_a_listing`;
> `test_an_extensionless_download_address_that_hands_out_the_file_is_still_filed`
> and `test_a_download_address_that_is_the_only_page_and_hands_out_a_file_proves_on_the_root`
> are the controls.

> **Corrected after review.** The listing rule counted any anchor outside a
> script, style or comment, and read no further than the anchor's own markup. A
> captcha gate carrying `<a href='…/geschaeftsbericht-2025.pdf' hidden>` after its
> form was a "listing", its widget a signup form's, and the file behind the
> captcha was fetched through a link the site hides from the people it makes solve
> it. Hiding is inherited, so a regular expression could not see a link inside a
> `display:none` wrapper either. The document links are now found by a parse that
> tracks the ancestry, and a link counts only if no ancestor hides it (`hidden`,
> `aria-hidden="true"`, `display:none`, `visibility:hidden`, `<noscript>`,
> `<template>`) and it is not the page's own address with an extension, which is
> the gate naming the file it guards. Pinned by
> `test_a_link_a_visitor_is_not_offered_does_not_make_a_gate_a_listing` (ten
> variants × three widgets, every one seen passing the gate before);
> `test_a_visible_link_to_another_document_after_a_hidden_section_still_makes_a_listing`
> is the control.

> **Corrected after review.** The proof page was fetched before the site's four
> checks are answered, as §3 orders it, and when the search's only on-site link
> was an address such as `/static-files/0a1b2c3d`, which hands out the report
> itself, the report's bytes arrived then and were kept and filed. From a site
> whose terms forbid robots the report was downloaded and only then refused;
> from a site whose terms permit it, the receipt's "what was read before the
> download" was read after it. §4 says the checks pass "before any automated
> download". The proof fetch now asks the fetcher to WITHHOLD a file
> (`withhold_files`): when a file answers a page request, its headers and at most
> its first kilobyte arrive — enough to tell a file from a page mislabelled as
> one, since challenge pages are served as `application/pdf` — and its body is
> not read. Nothing of it is kept; the document step requests it again once the
> four checks have passed, and that answer is the one filed and receipted. Pinned
> by `test_a_file_reached_before_the_checks_is_not_downloaded_from_a_site_that_forbids`,
> `test_a_file_answering_a_withholding_page_request_is_not_read` and
> `test_a_download_address_that_is_the_only_page_and_hands_out_a_file_proves_on_the_root`,
> which now asserts the second request.
>
> By ruling, a withheld answer is not a download: the request is sent, and the
> report is not obtained. The alternative read the proof on the site's root
> whenever the search offered only a download-shaped address, and a group's
> homepage proves the subsidiary far less often than its investor page does.

**A retry after a rate limit is not politeness here.** In an API client a
back-off and retry is good manners. Here a 429 is the site declining automated
access at that moment, and asking again is persisting past it. Politeness is the
one-second spacing between requests to one host *before* anything goes wrong
(`retrieval_min_host_interval_seconds`), never a second attempt afterwards. Nor
is asking again after an error: a URL is asked once per lookup. A listing page
read for one kind answers every kind, and a URL that failed for one kind is not
asked again for the next.

> **Corrected after review.** The first version had no memory within a lookup,
> so a listing page answering 503 without `Retry-After` was requested five times
> for five kinds. Pinned by
> `test_a_url_that_fails_is_asked_once_per_lookup_not_once_per_kind` and
> `test_a_listing_page_read_for_one_kind_is_not_fetched_again_for_the_next`.

> **Corrected after review.** That fix brought in a regression. Its dict of
> document URLs that had failed was named `failed`, the name the lookup's
> internal-error flag already had, and the status check reads that flag first.
> So any failed document URL marked the whole lookup `failed`: a stale 404 link
> followed by the real report, filed; a 500 on one kind of two; a stale link
> followed by a captcha. Layer 3 then counted each of them as a fallback. The dict
> is now `failed_urls`. Pinned by
> `test_a_document_url_that_fails_never_marks_the_lookup_failed`.

**A barrier outlives the lookup that met it.** Within a lookup the fetcher
remembers a barred host. Beyond it, the engine records every barrier that stopped
an entity in `barrier_records`: where it was met, the site the visit was to, its
kind, URL and status, when, in which lookup, and the review item it opened. Every
hop of every later request, whoever makes it (the engine, a feed, GLEIF, the
market lookup), is checked against those records before it is sent. A host is
matched on its own name and on its registrable domain, so `www.<domain>` and
`<domain>` are one site, and a redirect onto a remembered host is refused before
it is sent. What ends the memory depends on whether a person can answer it:

- **A barrier on a site opens a review item, and is remembered while that item
  is open.** No later lookup contacts the site for any entity. The kind falls back
  with the barrier's reason code and a reason naming the host, the date and the
  lookup that met it: "awaiting a reviewer". Once a reviewer decides the item, a
  lookup may ask again. A barrier met again stops it again and opens review again.
  That is not a reviewer standing in for the barrier (Decision 3): the decision
  lets the tool ask the site once more, and the site's answer decides.
- **A barrier with no site (an official feed, GLEIF, the search vendor) opens no
  item**, so nothing a reviewer decides could ever lift it. It is kept for a
  **cool-down** instead. The length is the host's own `Retry-After` when it sent
  one, capped at 24 hours. Without one it is an hour for a rate limit, which is the
  host asking us to slow down, and a day for a block, a human check or a login,
  which are the host saying no. Until the cool-down ends nothing is sent to that
  host's domain for any entity. The kind falls back with a reason naming the
  barrier, when it was met, when the cool-down ends and what set its length
  (`cool_basis`). The record is in the database, so a restart does not forget it.

The entity that met the barrier still goes to an analyst at once, exactly as
before. The record is for the next entity. This is §5's "hand the single entity
to a person, never engineer around it", carried to its conclusion. Asking again a
site that has just refused us, merely because the analyst pressed the button
again, is a retry by another name. The cap exists because a feed answering "come
back next month" would otherwise end automation for every entity in its country on
one header.

**GLEIF is identification, not a gate.** A GLEIF barrier, or its cool-down, makes
the lookup go on without GLEIF, on the analyst's own name and identifiers, exactly
as a GLEIF 500 always has, and the lookup's notes say so. The cool-down still
holds: nothing is sent to GLEIF until it ends. The entity's own site is another
host and is judged on its own. With no country typed, a lookup that cannot ask
GLEIF has no country and stops as `country_unknown`, sending nothing more.

**The record serves the next lookup, so it can cost this one nothing.** It is
worked out record by record and written in a transaction of its own, after the
lookup's outcomes, receipts, fallbacks and review items are committed. If it
cannot be written, the error is logged, and the lookup's notes stop promising a
cool-down and say instead that the host may be asked again. Each string is cut to
its column's length first, so a barrier met at a URL longer than 2,048 characters
is still kept on PostgreSQL, which refuses the row where SQLite never checks
(`test_a_barrier_met_at_a_url_longer_than_its_column_is_still_kept`). `Retry-After`
is read as RFC 9110 writes it, ASCII delay-seconds or an HTTP-date. Anything else
is no value and takes the default for the kind.

> **Corrected after review.** The first version remembered a barrier for the life
> of one fetcher, which is one lookup. Running the same entity again sent GETs to
> the site that had just put up the barrier, including the URL that had served the
> challenge. Pinned by
> `test_a_barrier_keeps_later_lookups_off_its_host_until_a_reviewer_decides`,
> `test_a_remembered_barrier_keeps_every_lookup_off_that_host`,
> `test_a_hop_to_a_host_that_put_up_a_barrier_is_never_sent`,
> `test_a_barrier_met_while_the_site_is_already_queued_is_remembered_on_that_item`
> and, through the service end to end,
> `test_a_429_is_remembered_until_a_reviewer_decides_and_met_again_reopens_review`.

> **Corrected after review.** The memory matched the exact host only. A 429 on
> `www.apexfeld-ag.example` left its review item open, and the next lookup fetched
> robots.txt, the page, the terms and the report from `apexfeld-ag.example` and
> filed it. Pinned by
> `test_a_barrier_on_one_host_of_a_site_keeps_the_sites_other_hosts_off_too`;
> `test_a_barrier_on_one_tenant_of_shared_hosting_leaves_the_other_tenants_alone`
> is the control.

> **Corrected after review.** A barrier that opened no review item was not
> remembered at all, because the mechanism was the open item. After a 429 from
> `data.sec.gov`, the next lookup asked `www.sec.gov` and `data.sec.gov` again
> straight away. Pinned by
> `test_a_feed_that_put_up_a_barrier_is_sent_nothing_until_its_cool_down_ends`,
> `test_a_feeds_cool_down_survives_a_restart`,
> `test_gleif_that_rate_limited_us_is_sent_nothing_until_its_cool_down_ends`,
> `test_the_search_vendor_that_refused_us_is_sent_nothing_until_its_cool_down_ends`
> and, for a `barrier_records` table an earlier build made without the cool-down
> columns, `test_a_barrier_records_table_from_an_earlier_build_takes_a_cool_down`.

> **Corrected after review.** A GLEIF barrier first stopped the lookup that met
> it, as a feed's barrier does. Once cool-downs were kept, one GLEIF 403 and its
> day-long cool-down stopped every lookup that missed the register, in every
> country, for 24 hours, while a GLEIF 500 stopped none. Pinned by
> `test_a_gleif_refusal_does_not_stop_the_lookup_which_goes_on_without_gleif` (429
> and 403) and `test_gleif_that_rate_limited_us_is_sent_nothing_until_its_cool_down_ends`.

> **Corrected after review.** The cool-down was worked out inside the lookup's own
> transaction, and `Retry-After` was tested with `str.isdigit()`, which is true of
> `²`. `int()` then raised in the step that records the lookup, after a feed's
> 10-K had been handed to the document service. Everything rolled back. The
> lookup was `failed`, with no outcomes and no fallback items, so nothing reached
> an analyst. No barrier record was kept, so the next lookup asked sec.gov again.
> The 10-K was on the case with no receipt, against AC6, and each press of the
> button filed it again: three copies after three presses. `str.isdecimal()` would
> not have been enough either, since it reads `٣٠` as thirty seconds. Pinned by
> `test_retry_after_is_ascii_seconds_or_an_http_date_and_nothing_else`,
> `test_a_retry_after_in_other_digits_takes_the_default_cool_down_and_keeps_the_lookup`,
> `test_a_feed_barrier_after_a_filed_10k_keeps_its_receipt_and_files_it_once` and
> `test_a_barrier_record_that_cannot_be_kept_loses_nothing_else` (the cool-down
> failing to compute, and the write failing).

The market lookup goes through the same fetcher. SerpApi is subject to every rule
above, and a refusal from the vendor stops the entity and is kept for a cool-down,
during which no lookup asks the vendor anything. That refusal is recorded as
`lookup_unavailable`, because the vendor declined, not the company's site. The
lookup returns links and titles and visits none of them
(`test_market_lookup_returns_candidate_links_and_visits_none_of_them`), and the
engine reaches it only after the country gate, so it runs only where the group
permits fetching and the country is cleared (AC4).

### 2 — Unclear means no, and only a reader's own blindness can be lifted

Every check answers pass, fail or unknown, and unknown is a fail. For check 1,
the terms of use, the deterministic reader in `terms.py` decides first, and it
classifies every reading as hard or soft:

| reading | what produces it | the model may |
|---|---|---|
| forbidden | an explicit prohibition on robots, spiders, crawlers, scrapers, automated means, bots or data mining | nothing; it is not asked |
| unclear, **hard** | "personal use only", which §4 names as a fail; access restricted to the site's own interface; systematic retrieval forbidden without permission | nothing; it is not asked |
| unclear, **soft** | no text; not confidently English; too short to be terms; does not read as terms; mentions automated access without saying whether it is allowed; incorporates an acceptable-use policy that was not read | lift it to permitted, at or above `retrieval_terms_model_floor` (0.8), and only then |
| permitted | confidently English terms that forbid none of the above | make it stricter |

**§4 and §6 agree only if "make unclear rare" means reading better, never
reinterpreting.** Layer 1 says the fallback pile shrinks "by improving reading
quality, not by relaxing the rule". A soft unclear is a reading the reader could
not make: the terms are in Portuguese, or phrased in a way the patterns cannot
place. A better reader is exactly the remedy for that. A hard unclear is text the
specification has already ruled on: "personal use only" is not ambiguous to a
better reader, it is a fail by name. A model that could lift it would be relaxing
the rule, and its confidence would not change what the words say.

That asymmetry is enforced three times, because each place fails differently:

- **`combine`** has a single cell where the model raises the answer: a soft
  unclear met by a permitted at or above the floor. The floor is never below 0.5
  (`MIN_FLOOR`). A model that thinks permission less likely than not would
  otherwise be granting it, and §4 says the tool never proceeds on a guess.
- **The engine does not ask** about a hard reading or a prohibition. Nothing the
  model could say would change either, and asking would send a third party's
  terms to a model provider for nothing.
- **`/api/genai/read-terms` enforces the closed set.** Any other verdict, or a
  reply that cannot be parsed, becomes unclear at confidence 0.0. "allowed" is
  not translated into permitted, because a gate that guessed so would be granting
  permission on a word it never offered. A quote the terms do not contain is
  dropped, and a permitted that rests on such a quote is treated as no reading:
  the receipt shows compliance the sentence that decided, so that sentence must
  be one the site actually wrote.

**A model that did not read is not a model that disagreed.** Unclear at 0.0 is
how the endpoint reports every failure: offline, unparseable, outside the set.
`combine` treats it as no reading at all, so the deterministic answer stands.
Read as a downgrade instead, a model outage would turn every permitted site into
a fallback. The offline provider always answers unclear at 0.0, so offline the
model rung lifts nothing.

**The terms a download rests on are the terms the visited page itself links.**
The page's best-ranked terms link is read first. When it cannot be read (an
error, or robots.txt shuts it) the reading is unclear, which is a fail, and
nothing is read in its place: not the next link down, and not an address
remembered from an earlier visit. A lower-ranked link is read only when the better
one was fetched and turned out empty. The address this host's terms were last read
at is read as the terms only when the page links none. When the page links other
terms, the remembered address is read as well and the stricter reading stands
(forbidden, then unclear, then permitted); a remembered address that no longer
answers is stale and does not count. Another host's remembered terms never stand
in for a host's own, even on the same registrable domain: a group's `ir.` and
`www.` hosts keep terms of their own. A terms page the page itself links on
another host of the site is that page's terms. A stored reading is reused only
when it is this host's and of the terms the page links. A reading that read no
text is never stored and never reused, so one bad afternoon on the site is not
carried forward as a year of "unclear".

> **Corrected after review.** The first version skipped a link it could not read
> and read the next one. On a site whose real terms forbid robots and answered
> 500 that day, the "Legal disclaimer" page was read as the terms, found
> permissive, and the report downloaded under a receipt whose `terms_url` was the
> disclaimer. Pinned by
> `test_terms_that_cannot_be_read_are_unclear_and_no_lower_ranked_page_stands_in`
> (a server error, and robots.txt) and
> `test_terms_that_could_not_be_read_on_a_visit_are_asked_again_on_the_next`;
> `test_a_terms_page_that_was_read_and_is_empty_lets_the_next_link_be_read` and
> `test_a_remembered_terms_page_that_is_gone_gives_way_to_the_pages_own_terms_link`
> are the controls.

> **Corrected after review.** The register's remembered terms URL was read ahead
> of the link the page itself carries, and the first that answered was kept. A
> site that moved its terms to a new page that forbids robots, leaving the old one
> up, was read through the old one and its report filed. On a group site, `ir.`
> was read through `www.`'s remembered terms, or, with the two robots.txt alike,
> had `www.`'s reading reused for it. Its report was filed under a receipt citing
> `www.`'s terms, and its own forbidding terms were never asked for. This was a
> fail-open on check 1. Pinned by
> `test_a_hosts_own_terms_are_read_never_another_hosts_remembered_ones`,
> `test_terms_the_page_now_links_are_read_ahead_of_the_ones_remembered` (robots.txt
> changed, and unchanged), `test_the_pages_own_terms_link_failing_is_unclear_whatever_is_remembered`
> and `test_a_remembered_terms_page_still_answering_is_read_too_and_the_stricter_stands`;
> `test_a_remembered_terms_page_stands_in_only_when_the_page_links_none` is the
> control.

> **Corrected after review.** That fix counted a remembered terms page as stale
> whenever it failed, in any way. One that answered 500 or 503, or that robots.txt
> now shuts, may still be in force and stricter than the page's new terms, and
> was skipped unread. Only a 404 / 410, or an empty page, is stale now; any other
> failure leaves the terms unclear. Pinned by
> `test_terms_last_read_that_fail_without_being_gone_leave_the_terms_unclear`
> (500, 503, robots shut); `test_terms_last_read_that_are_gone_are_stale_and_the_new_terms_stand`
> is the control.

> **Corrected after review.** "Remembered" meant the register's terms URL only.
> A site whose terms forbade robots on its FIRST visit is never verified and has
> no register entry, so the forbidding page was held only by its review item and
> never read again. A site that then linked new, permitting terms while leaving
> the forbidding page up had its report filed through the new page alone — a
> fail-open on check 1 that no reviewer had found. The terms addresses this
> host's open "terms forbid" items rest on are now read beside the page's own
> link, as the register's is, and the stricter reading stands. Pinned by
> `test_an_old_forbidding_terms_page_still_answering_beside_new_terms_stops_the_entity`.

> **Corrected after review.** Hosts were compared exactly, so `www.<site>` and
> `<site>` had no terms in common: an entity found on `www.`, whose page links
> no terms, was unclear where the bare domain's were read, although the barrier
> memory treats the two as one site (D2). They are one host here too; `ir.<site>`
> stays its own. Pinned by `test_www_and_the_bare_domain_share_the_terms_last_read`.

A restriction on **commercial use** is not a check (§4's note records that it was
removed by decision). It is named in the reason, so the receipt shows compliance
what the terms said, and it neither passes nor fails a site.

### 3 — A reviewer can stand in for a reading, never for the site's live instruction

Every site the gate cannot clear goes to the review queue (§6 layer 2), and so
does a site the tool **cannot tell** about (§4: "or the tool cannot tell"). A
candidate page that answers a server error or fails on the network is flagged
`fetch_failed`, because its four checks went unanswered. A page that is not
there (404) says nothing about the site, and is not flagged. A reviewer's verdict
(`allowed`, `manual` or `not_entity`) is written to the link register, and every
later lookup of any entity on that site reuses it without asking anyone again.
The proof test still runs for each entity, because a verdict about a site says
nothing about whether a new entity is the one on it.

> **Corrected after review.** The first version flagged nothing for a page it
> could not read: the kind fell back `fetch_failed` and the review queue never
> heard of the site. Pinned by
> `test_a_candidate_page_the_tool_cannot_read_is_flagged_for_review`, with
> `test_a_candidate_page_that_is_not_there_is_not_flagged` as the control.

**What `allowed` stands in for:**

- **Check 1, where the reading is unclear, and only for the terms the reviewer
  saw.** The verdict is stored with the hash of the terms the reviewer saw
  (`reviewer_terms_sha256`), and it covers a later reading only on an exact
  match. When the terms change, the verdict no longer covers them and check 1 is
  asked again. A reviewer cleared the text they read, not whatever the site
  writes next. When the reviewer saw **no** terms (the proof failed first, or
  nothing could be fetched), the stored hash is null and the verdict covers no
  terms at all, so check 1 is asked of the site on the next visit.
- **Never a reading that forbids robots.** A reviewer may settle what the tool
  could not read with confidence. Over an explicit prohibition, "allowed" would
  lower the permission bar, which §6 says none of the layers does. A forbidden
  reading falls back as `terms_forbidden` and opens a review item, whatever the
  register says. `POST /review-queue/decide` refuses `allowed` on such an item
  with a 422 that names the site and says why, and the SPA does not offer it.
  `manual` and `not_entity` stay open to it.

- **Check 3, the own site, widened by `allowed_hosts`.** A reviewer may vouch that
  a CDN host serves the company's own files. A reviewer may not make an exchange,
  a regulator, a registry, a feed or an aggregator the company's own site:
  `POST /review-queue/decide` refuses such a host with a 422. §7 says the
  exchange's own rules decide whether the exchange is used, and a bank's
  reviewer does not get to overrule them.

> **Corrected after review.** The first version had two holes in check 1. A
> reviewer's `allowed` passed it whatever the reading, so a receipt could show
> `terms_verdict: "forbidden"` beside `bots_permitted: pass`. And terms nobody
> read were stored as the hash `""`, which matched the `""` of every later
> reading that also read nothing. In the probe, a reviewer allowed a site whose
> proof had failed (so its terms were never read); robots.txt then put the terms
> off-limits, and the next lookup downloaded the report under a receipt whose
> `bots_permitted` passed, on a detail saying the terms could not be read. Pinned by
> `test_a_reviewer_cannot_override_terms_that_forbid_robots` and
> `test_a_reviewer_verdict_given_when_no_terms_were_read_covers_no_terms`. Rows an
> earlier build stored with `""` cover nothing either.

> **Corrected after review.** The fix above stopped the engine honouring
> `allowed` over a prohibition, and the route still accepted it with a 200. This
> ADR listed that under *What this does not do*. The register then showed
> `allowed` (reviewer) beside terms `forbidden`, the next lookup ended
> `terms_forbidden`, and the item came back, so a queue the reviewer had cleared
> never stayed clear. Pinned by
> `test_allowed_is_refused_on_an_item_whose_terms_forbid_robots`;
> `test_manual_and_not_entity_remain_open_to_an_item_whose_terms_forbid_robots` is
> the control.

**A prohibition the site withdraws closes its own review items.** When a lookup
reads terms afresh, rather than reusing a stored reading, and they permit robots,
the engine closes every open item, for any entity, that is still asking the
"terms forbid" question **about that very URL**: the item's evidence names the
terms URL it was read from, and only a fresh reading of exactly that URL closes
it, never a reading of a sibling host's terms. Each closes with status
`decided`, verdict null, `decided_by: "automated"` and the note "the site's terms
now permit automated access (re-read <date>)". A `retrieval.site_reviewed` event
records it with no principal, so the trail names the service as the actor. Left
open, such an item had no right verdict: `allowed` is refused over a prohibition,
and `manual` would have turned a site that now permits robots into fetch-by-hand
for good. Only a fresh reading closes anything. An item that has since had a
barrier put on it is asking about the barrier, which only a reviewer answers, so
it stays open.

> **Corrected after review.** Once the route refused `allowed`, a "terms forbid"
> item on a site whose terms later changed to permit robots could not be cleared
> by any verdict. It stayed in the queue for good. Pinned by
> `test_terms_forbid_items_are_closed_by_the_engine_once_a_reading_permits`.

> **Corrected after review.** The closure matched on the registrable domain. A
> lookup for another company read `www.`'s terms, which permit, and closed the
> item on `ir.` of the same group, whose own terms still forbade robots and were
> never read again. The closure lifted that item's short-circuit, and the next
> visit to `ir.` went on to the terms check that read `www.`'s terms in its place.
> Pinned by `test_a_permitting_reading_closes_only_the_items_resting_on_the_terms_it_reread`.

> **Corrected after review.** Every terms page read afresh was recorded for the
> closure, including one the stricter reading overruled. An item on an old terms
> page that permitted again was closed "the site's terms now permit automated
> access" on the very lookup whose standing reading — the page's new terms — was
> unclear. Only the reading that STOOD is recorded now. Pinned by
> `test_an_item_stays_open_while_the_standing_reading_is_unclear`.

> **Corrected after review.** An item whose site took its forbidding terms page
> down (404) and linked permitting terms at a new address was never closed: its
> own URL was never re-read, and no verdict could clear it. That URL is now read
> beside the page's own link (Decision 2); found gone, it is stale, and when the
> host's standing reading permits, the item closes. Pinned by
> `test_an_item_closes_when_its_site_took_the_forbidding_terms_down`.

**What it never stands in for: check 2 (robots) and check 4 (a barrier).** The
terms are prose that a person can read and judge, and a reviewer's judgement of
ambiguous prose is exactly what "unclear" is asking for. A `Disallow` line or a
captcha is not ambiguous and is not a question for the bank. It is the site's own
current instruction to machines, read fresh on this visit, and only the site can
change it. Overriding it is getting past a control, which §5 forbids whoever
decides to do it. And a register verdict is reused silently for every later
lookup on that host, so an override would not be one decision. It would be a
standing instruction to ignore what the site says now, for ever.

There is no code path that could do it. `_saved_site` reads robots.txt before
the reviewer's verdict is even consulted, and a `Decision` has no field that
could carry such a verdict. Both are pinned by tests:
`test_robots_is_read_on_every_visit_and_a_reviewer_cannot_override_it` and
`test_a_reviewer_cannot_override_a_barrier`.

A decision on a barrier's review item ends the barrier *memory* (Decision 1),
and that is all it ends. It lets the next lookup ask the site again. It does not
let that request past anything: if the barrier is still up, the entity stops on
it as before and the site goes back to the queue. A reviewer decides whether the
tool may ask again. The site still decides the answer.

A reviewer's `manual` hands the entity to an analyst without sending a request.
`not_entity` keeps that host out of the entity's later lookups. It is kept in its
own list (`not_entity_hosts`), so that verifying another site later does not
forget it.

**An automated verdict is the tool's own last reading, and says so.** When a
register visit reads the terms as forbidding robots, the site's automated
verdict becomes `manual` (source `automated`), and so does the entity's verdict
unless a feed serves the entity. An automated `manual` is not a person's
decision. The site is still visited as §8 says (robots.txt, then the page), it
fails on the stored reading while that reading is inside the window, and the
next reading that permits robots turns it back to `allowed`. The tool never
rewrites a reviewer's verdict.

> **Corrected after review.** The first version changed only `terms_verdict`
> on such a visit and left `verdict: allowed`, so the register tab said "allowed"
> for a site the tool had just refused. Pinned by
> `test_a_revisit_that_reads_terms_forbidding_robots_no_longer_says_allowed`.

### 4 — AC5 and §8 agree only if reading robots.txt is part of visiting

> **AC5** A second lookup of an entity already in the register uses the saved
> verdict and performs no new finding or checking.
>
> **§8** The robots instruction is re-read on every visit, because it is quick.
> The terms of use are re-read once a year, or whenever the site changes.

Read literally, the two conflict, because re-reading robots.txt is a check. **The
build reads robots.txt as part of VISITING a site, not of checking it.** It is the
site's standing instruction to every automated visitor. It is cheap. And it is
the only way to know that a download allowed last month is still allowed today.
So a register hit:

- is **found whatever the analyst types**: the register is searched under every
  identifier the lookup gives (LEI, registration number, stock code) and, when it
  gives none, under the country and the normalised legal name;
- calls no GLEIF, runs no market lookup and repeats no proof test;
- **searches for nothing new.** A kind not linked from the pages saved for the
  entity becomes a `no_candidate` fallback, never a fresh search;
- **re-reads robots.txt every time.** If it now disallows the page, the hit fails
  and the site is flagged;
- re-reads the terms only when the stored reading is older than
  `retrieval_terms_reread_days` (365), or when robots.txt has changed since the
  last reading. **That is the whole of §8's "whenever the site changes" in this
  build: a change to robots.txt, or 365 days.** A terms page that changes while
  robots.txt does not goes unnoticed until the window ends (see *What this does
  not do*). Two rules keep that trigger honest. Only a reading of actual text is
  reused. And the robots hash is stored only together with a new reading, so a
  visit that fails before it reaches the terms leaves the trigger armed;
- fetches the saved page itself, because the download links are on it, unless
  the stored reading already fails check 1 (below).

There is one exception, and it is named in the code: an entity served by an
official feed, for the kinds that feed does not carry (Decision 5), with no site
saved yet. It takes the company-site route exactly as on a first lookup, because
there is nothing saved to reuse.

The interpretation is written in `_saved_site`'s docstring, so the next reader of
AC5 finds the reason where the code is.

**Matching on the name alone is a trade-off, named in `_find_register`.** A legal
name is unique within its registry in the jurisdictions in scope, but not always
within a country: a German name is unique per court register. Two entities of one
name in one country would share one entry. So a name that matches more than one
entry is no match at all, and the lookup runs as a first lookup would.

> **Corrected after review.** This decision first claimed AC5 held whatever the
> analyst typed, and it held only when the second lookup gave an identifier.
> `name_key` was written on every entry and never searched. A second lookup
> giving only the legal name and the country identified the entity again, ran a
> new market lookup, queued the already-verified site for review again, and
> failed. Pinned by
> `test_a_second_lookup_by_legal_name_and_country_alone_is_a_register_hit` and
> `test_two_register_entries_under_one_name_are_not_guessed_between`.

> **Corrected after review.** Two defects let the trigger to re-read the terms go
> quiet. A reading that read no text ("could not be fetched") was stored over the
> real one and reused for the whole window. And the robots hash was stored even on
> a visit that failed before the terms, so after robots.txt changed, the next
> visit saw it "unchanged" and reused terms read before the change. Pinned by
> `test_terms_that_could_not_be_read_on_a_visit_are_asked_again_on_the_next` and
> `test_a_visit_that_fails_before_the_terms_leaves_the_cue_to_read_them_armed`.

**A "no" that still stands is not asked for again.** When a stored reading of a
site's terms is inside §8's window, and robots.txt (read on this visit) is
unchanged, that reading *is* this visit's reading, and nothing on the page could
change it. So when it fails check 1, the kinds fall back on robots.txt alone,
with no request for the page, the terms or any link. robots.txt is still read,
because that is how a changed site is noticed and reading it is what it is for.
The rule reaches every place such a reading is held:

- **a register visit** (`_saved_site`): the entry's reading forbids robots, or is
  unclear and covered by no reviewer;
- **a site whose terms said no on its first visit.** Such a site is never
  verified, so it has no register entry, and its open review item is the only
  record of the reading. That entity's own reading, forbidding or unclear,
  answers for it, because it was made after the page proved the entity;
- **another entity on the same site, when the reading forbids robots.** A group's
  companies share one site, and a prohibition belongs to the site, whichever
  entity's item holds it. Because this entity's page was not read, nothing shows
  the site is this entity's own, so the site is **skipped**. It is sent nothing
  beyond robots.txt, no item is opened for this entity about it, and the kind goes
  on to its next candidate site, which is judged on its own proof. Only if no
  candidate is usable does the kind fall back, as `no_candidate`, with a reason
  that says the site was not asked and why. It never says this entity's terms
  forbid robots, and the fallback names no site as this entity's. An "unclear"
  reading is not shared this way. A reviewer settles it item by item, and the
  other entity's own first visit reads the page and the proof as before.

The newest reading of all comes first. One that permits robots means an older
"no", anybody's, is past.

> **Corrected after review.** A register visit inside the window reused the
> stored reading and still fetched the saved page before failing on it, so a
> site whose terms forbid robots was asked for its page on every visit to be told
> no again. Pinned by
> `test_a_register_visit_on_a_stored_reading_that_forbids_robots_asks_only_for_robots_txt`
> and `test_a_stored_unclear_reading_no_reviewer_covers_is_not_asked_again_and_a_reviewer_reopens_it`.

> **Corrected after review.** That rule sat on the register visit alone, and the
> review's own example was a site whose terms forbade robots on the *first* visit.
> Such a site has no register entry, so every later lookup sent robots.txt, the
> page and the terms page again, while the open review item held that very
> reading. Pinned by
> `test_terms_a_first_visit_read_as_no_are_not_asked_again_while_their_item_is_open`;
> `test_a_reviewer_who_allows_unclear_terms_a_first_visit_read_lets_the_visit_go_on`
> is the control.

> **Corrected after review.** It then consulted only the same entity's readings.
> A subsidiary on a group site, whose prohibition was held on the parent's open
> item, was sent robots.txt, the page and the terms page again. Pinned by
> `test_another_entity_on_a_group_site_whose_terms_forbid_is_asked_only_for_robots_txt`,
> whose "unclear" case is the control.

> **Corrected after review.** Another entity's "no" then ended the kind. A
> different company whose search listed another company's forbidding site before
> its own never had its own site asked, and its analyst was told that site's terms
> forbid robots as if the site were its own. The site is skipped instead. Pinned by
> `test_another_companys_forbidding_site_is_skipped_and_the_next_candidate_tried`
> and `test_with_no_other_candidate_the_fallback_names_this_entitys_outcome`.

> **Corrected after review.** Whose reading it was went by the exact register
> key. An entity looked up once with its LEI and again without it — routine while
> GLEIF is in a cool-down — had its OWN site's "no" taken for another company's:
> the site was skipped and a second site's copy of its report filed. A reading is
> this entity's when it shares an identifier with the lookup and none they both
> carry disagrees; a name alone never makes two records one entity. Pinned by
> `test_the_same_entity_under_other_keys_still_ends_on_its_own_sites_no`.

### 5 — In a feed country, the feed's kinds never search and the others may

The specification's rule for the official-feed group ("No market-lookup, no
company-site") was written for the two documents a feed always carries. With ten
kinds, applied literally, it would send every US ESG report and every Japanese
investor presentation to an analyst. So:

- **A kind the feed carries** comes from the feed, **whatever the register
  holds**. If the feed holds the entity but has no filing of that kind, the kind
  goes to an analyst (`feed_missing_document`). It is never searched for, and
  never fetched from the company's site.
- **A kind the feed does not carry** takes the company-site route, through the
  market lookup and the four checks, for that kind alone. Only these kinds may
  use a register site verdict.

> **Corrected after review.** The first version chose the feed by the register's
> verdict rather than by the country's group. A first lookup for an investor
> presentation (a kind the feed does not carry) wrote the entity's entry with
> verdict `allowed`, and so does a reviewer's `allowed` on the entity's site. The
> next lookup's annual report and audited financials then came from the company
> site: the feed was asked nothing, and the receipts said `company_site`, against
> §7's "no company-site" for the feed group. Pinned by
> `test_in_a_feed_country_a_register_hit_takes_the_feeds_kinds_from_the_feed_alone`.

AC1 is tested as written, for what it covers: a lookup in a feed country, for
the kinds the feed carries, makes no market-lookup call and sends nothing to the
vendor (`test_ac1_official_feed_country_returns_documents_with_no_market_lookup`).

| Feed | Carries |
|---|---|
| SEC EDGAR (US) | 10-K, 20-F, 40-F → annual report and audited financials in one download · 10-Q → interim · DEF 14A → governance. Amendments are never taken. |
| Companies House (UK) | full and group accounts only → annual report and audited financials. Micro, small, abridged, dormant and audit-exempt filings are not taken. |
| EDINET (JP) | docTypeCode 120 → annual report and audited financials · 160, 140 → interim. Found by walking daily lists back `retrieval_edinet_scan_days` (400). |
| OpenDART (KR) | A001 → annual report and audited financials · A002, A003 → interim |
| CVM (BR) | a candidate feed: it sends nothing until it is confirmed (see *Decisions that remain the bank's*) |

An official feed's receipt shows all four checks as passed, each with a detail
explaining why. The feed's documented access policy is stored verbatim as
`policy_text`, and that policy is the permission. The robots fields are null,
because an API built for software is governed by its policy and not by a
robots file.

One download may answer several kinds, and it is filed **once**. On a company
site only the two annual kinds share a download. A 300-page annual report also
clears the ESG report's size floor, and filing it as the ESG report as well
would be filing a mislabel.

### 6 — A retrieved document is a case document with a receipt, not external material

A confirmed download is filed through the document service's internal route,
`POST /api/cases/{case_id}/documents/retrieved`. Only a service identity may call
it: the gateway refuses a person on that path, the document service refuses one
again, and an ordinary upload that claims `origin: retrieved` is refused too. The
filing runs the full intake pipeline, with nothing waived: validation, an AV scan
(the engine scans the bytes before anything parses them, and the document service
scans them again), quarantine with a visible reason, and extraction. The document
carries `origin: retrieved`. It is tagged with the doctype for its kind, recorded
as confirmed, but only when the bank has published that doctype. It is attributed
to the party the analyst chose.

**Every download writes one receipt, whatever became of it**, and its `outcome`
says which:

| `outcome` | the download |
|---|---|
| `filed` | is on the case; `document_id` names it (an earlier copy of the same bytes, when the case already had them) |
| `unconfirmed` | was not the document: confirm refused it (a highlights leaflet, the wrong year, another entity), or it is no format the platform files |
| `quarantined` | the document service quarantined it at intake |
| `refused` | the filing failed: the document service refused it, or could not be reached |
| `infected` | the AV scan stopped it before anything parsed it |

Only a `filed` receipt names a document. For every other outcome `document_id`
is null, because a receipt never names a document that is not on the case. A
download is a request made of somebody's site under a reading of its permission,
and that permission is owed whether or not the bytes turned out to be the report.
AC6 ("every automated download produces a stored permission receipt") therefore
holds as written.

> **Corrected after review.** This said each download writes a receipt, and the
> first version wrote one only for a download it filed. A two-page "Highlights"
> leaflet was downloaded, refused by confirm and left no receipt, and so did a
> quarantined download and one the document service refused.
> `receipts.document_id` is now nullable, and receipts gain `outcome`. A database
> an earlier build made is migrated at startup: PostgreSQL drops the NOT NULL in
> place, SQLite rebuilds the table in one transaction. Only the SQLite path is
> tested. The check that skips re-filing bytes already on the case reads filed
> receipts only. Pinned by
> `test_a_download_that_is_not_the_document_still_has_its_receipt`,
> `test_a_receipt_records_what_became_of_its_download` (filed, quarantined,
> refused, infected), the AC6 acceptance test, which now downloads a leaflet, and
> `test_a_receipts_table_from_an_earlier_build_takes_a_receipt_that_filed_nothing`.

A receipt that names no document is reached through the lookup: the outcome of
each kind that was not retrieved carries the `receipt_id` of that kind's latest
download that filed nothing.

> **Corrected after review.** That fix wrote the receipt and left it out of
> reach. The kind's outcome carried `receipt_id: null`, the receipt's
> `document_id` was null too, and the SPA opens a receipt by one of those two ids.
> So the case card's "Receipt for the download — nothing was filed" could never be
> shown. Pinned by
> `test_the_outcome_of_a_kind_names_the_receipt_of_a_download_that_filed_nothing`
> and, through the route the SPA uses,
> `test_a_receipt_for_a_download_that_filed_nothing_opens_from_the_case_cards_lookup`.

Seven doctypes were added so that every kind has one to be filed as. They are
off the bank's document list and are never critical, so a run is never blocked
for lack of one. The shipped format maps them to the sections that read them:
an interim report and a results announcement reach Financials at a Glance and
Financial Analysis, an investor presentation reaches Background and Business
Assessment and Group Strategy, and a rating report reaches Risk Rating Analysis.
Filed under a type no section reads, a document would sit on the case and inform
nothing.

**Why this is not ADR-0026's external material.** ADR-0026's line was never "came
from the web". It was custody:

> A document the bank holds arrived through intake: received from a named party,
> virus-scanned, hashed, tagged to a doctype, attributed to an obligor, and
> retained. … A web snippet is prose a vendor selected, with no chain of custody,
> no counterparty, and nothing to re-read it against later.

An entity's own published audited accounts, fetched from its own site or from
its regulator's filing system, have each of the three things a snippet lacks:

- **a counterparty:** the entity itself, or the regulator that holds its
  statutory filing;
- **a chain of custody:** the receipt, holding the address asked for, the address
  that answered after redirects, the SHA-256 of the original bytes, the robots
  file as read that day, the terms as last read within §8's window together with
  the date of that reading (`terms_read_at`), the checks and the fetch time;
- **something to re-read against:** the address and the hash.

> **Corrected after review.** This said the receipt holds the terms "as read
> that day", and so did the model's docstring. A register visit inside the
> window reuses a reading made months earlier, and the receipt carried that
> reading with nothing to say when it was made. Receipts now carry
> `terms_read_at`. Pinned by `test_a_receipt_says_when_the_terms_it_carries_were_read`.

That makes it primary evidence. It is the same document the borrower would have
been asked to supply, in the form the market saw. Withholding it from the fact
extractor would mean the most authoritative document in the file could not
support a single figure.

**What this changes for ADR-0026:**

- **Its definition of evidence widens.** "Received from a named party" becomes
  *received from a named party, or fetched from the entity's own publication
  under a permission receipt*. Its guard needs no change: `is_external` keys on
  the `external_` doctype prefix, and no retrieval kind maps to an external
  doctype (`KIND_DOCTYPE`, pinned by
  `test_every_kind_has_a_doctype_and_every_reason_is_the_contracts`).
- **Its remedy now has a route.** ADR-0026 told a reviewer holding a useful web
  figure to "obtain it as a document, and it becomes evidence like anything else
  in the file". For documents the entity itself publishes, the product can now do
  that, with the receipt as the proof that it was done properly.
- **The search never crosses the line.** The market lookup returns links and
  titles. No snippet is stored, filed or shown to a model, so a search result is
  still not evidence. Only the document at the end of a permitted fetch is.
- **ADR-0038's locator applies unchanged.** A retrieved PDF has a page map and
  cites pages. A text rendering (Decision 7) has no pages and cites passages or the
  whole document.

**What does not change:** the doctype says what kind of evidence a document is.
An investor presentation or an ESG report is the entity's own unaudited account
of itself. It is cited as what the entity published, not as audited figures,
exactly as it would be if the borrower had handed it over.

### 7 — Markup is filed as its text, with the original's hash

VAF files `.pdf .docx .xlsx .csv .txt` and nothing else. A 10-K is HTML with
inline XBRL, and a DART filing is a ZIP of DART's XML. Both are rendered to text
(`html_to_text` drops script, style and the iXBRL header, keeps hidden clauses
and keeps table cells apart) and filed as `.txt`. The receipt records
`filed_as: "text_rendering"`, the SHA-256 of the rendering that was filed, and
`original_sha256` with `source_url` and `final_url` for the original.

Two alternatives were rejected:

- **Widen VAF to accept HTML.** The allowed list is an intake security boundary
  for every origin. HTML is active content, which the platform would then store
  and one day render. And the reason to keep an original, which is to prove what
  was published, is served by its hash and its address.
- **Print the markup to PDF.** That needs a rendering engine that runs script.
  The output would still be our rendering, not the filing. And it would claim page
  numbers the filing never had, which ADR-0038 refuses.

### 8 — No country is cleared by default, and the demo overlay is read, never written

A country's clearance is a recorded legal decision. §10 requires a per-country
legal sign-off, covering directors' names under data-protection law,
unauthorised-access law and sanctions, for every group. A country cleared by
default would be a legal decision taken by a code release and applied to every
bank that installed it. So:

- **The seed starts every country uncleared.** It inserts missing rows with
  `cleared` false and never overwrites an existing row, so a restart cannot undo
  a sign-off.
- **A change needs its sign-off.** `PATCH /countries/{iso2}` refuses any change
  without a `signoff_ref`. It records who made the change, when, under which
  reference and from what to what, both on the row's own `history` and in the
  audit trail (`settings.retrieval_country_updated`).
- **Three kinds of country never fetch:** on hold (Russia), unclassified (the
  22), and any country outside the fifty.
- **AC8 is tested with the overlay off.** For all fifty countries left uncleared,
  with the country given, the test asserts that no fetcher is built, no request is
  sent and no collaborator of any kind is called.
- **Exactly one request can come before the gate, and it is identification.**
  When the analyst gives no country, the lookup has to learn the country before it
  can refuse it, so GLEIF is asked first (§3: identify, then route): a free,
  official register built for software. It is asked **once**, for the strongest
  identifier given: the LEI, else the registration number, else the name. Nothing
  is then sought from any feed or any site until the country GLEIF names passes
  the gate. A lookup that cannot establish a country stops as `country_unknown`,
  and that includes a registration number GLEIF does not know: asking it the name
  as well would be a second request about an entity in a country nobody cleared.
  The AC8 test covers this path too.

> **Corrected after review.** This said one request and the first version could
> send two: given a registration number and a name with no country, GLEIF was
> asked the number and then the name. And the AC8 test always passed a country,
> while its docstring claimed "every identifier an analyst could give", so the
> no-country path was never run. Pinned by
> `test_ac8_no_country_outside_the_cleared_list_can_trigger_live_fetching`, which
> now runs four no-country lookups and requires exactly one request, to
> `api.gleif.org`, for each.

The user asked for every country to be cleared for the demonstration. That is
implemented as an **overlay** (`retrieval_demo_clear_all`), and unset it follows
`dev_mode`, ADR-0014's one switch. `effective_cleared = row.cleared OR overlay`
is computed when a row is read and is never written. A deployment that turns the
overlay off is back on its recorded sign-offs at once. Fifty fabricated sign-offs
left in a table would be indistinguishable from real ones on the day somebody
needed to tell them apart.

The overlay waives the legal sign-off and nothing else. Under it, on-hold and
unclassified countries take the company-site route through the four checks, and
robots.txt, the terms reading, the proof test and every barrier still apply. Its
use is recorded in four places:

- every lookup and every receipt carries `clearance: "signoff" | "demo_default"`;
- an explicit `true` outside dev mode logs a warning when the service starts;
- `GET /countries` reports `demo_clear_all`;
- the SPA shows a banner wherever clearance appears.

### 9 — The volume layers are counted, not acted on

Layer 3's evidence is per-country counters (`country_stats`), incremented as each
lookup finishes:

- **`fallback_share`** is the country's share of every fallback item across all
  countries: the "large share of the fallback pile" that §6 describes as the
  licence case;
- **`fallback_rate`** is the share of the country's own lookups that did not
  finish automatically.

They are counters rather than a query over the lookups table for two reasons. The
figures survive whatever retention the bank later applies to lookups. And
business_admin can read them without reading a table that names the companies
the bank is examining (ADR-0016). Nothing acts on them: a licence or an at-source
feed is a procurement decision, which the numbers inform.

**A lookup that asked nothing of anyone counts as `blocked`, and adds nothing to
the pile.** That is a lookup the country gate stopped, or one that sent nothing
because `CAM_RETRIEVAL_CONTACT` is unset. A missing sign-off is not something a
licence fixes, and nor is a missing line of configuration, so neither must read
as a licence case. `fallback_rate` still counts both, as it counts every lookup
that did not finish automatically. The lookup's own status still says what became
of its kinds.

> **Corrected after review.** The first version counted a gate stop as a
> `fallback` lookup and added one fallback item per kind asked for. One on-hold
> lookup in Mexico read as ten items of the pile layer 3 makes the licence case
> from, so a country awaiting its sign-off looked like a country that needed a
> licence. Pinned by
> `test_a_lookup_stopped_at_the_country_gate_is_blocked_and_adds_nothing_to_the_pile`;
> the walkthrough's AC-6 now expects Russia counted blocked with no fallback items.

> **Corrected after review.** A lookup that sent nothing for want of an operator
> contact still counted as a fallback, with every kind in the pile: in the probe,
> one German lookup read as ten fallback items, so the licence case was inflated
> by one line of configuration. This ADR listed it under *What this does not do*.
> Pinned by
> `test_a_lookup_that_sent_nothing_for_want_of_a_contact_adds_nothing_to_the_pile`.

## Consequences

**A deployment starts with nearly everything going to a person, by design.** It
sends nothing at all until `CAM_RETRIEVAL_CONTACT` names its operator. No
country is cleared, and on the company-site route most terms of use are vague.
The review queue is where the effort goes, and it shrinks as the register fills.
The 23 reason codes make the pile legible: every fallback names why the tool
stopped and the links the market lookup found, so the analyst starts where the
tool stopped instead of from a search box.

**A reviewer's "allowed" is a standing permission for a host.** That is why it is
a separate capability (`retrieval:review`, held by the reviewer until the bank
names an owner), why it covers the terms only by their hash and never over a
prohibition, and why no exchange can be named in it.

**One barrier keeps a site away from every entity until something ends it.**
That is the cost of not asking again, and it is paid in analyst time:

- the companies of a group that share one site all wait on one review item;
- a feed's rate limit sends every lookup in its country to an analyst for an hour,
  or for up to a day when the feed's `Retry-After` asks for longer;
- a refusal from the search vendor sends every lookup that needs a search to an
  analyst until its cool-down ends;
- a refusal from GLEIF costs identification and nothing else.

Each fallback names the barrier, when it was met and what ends it, so the analyst
reads why the tool did not ask, not merely that it did not.

**The strict reading of a widget costs analyst time too, and only that.** Some
pages carry a signup captcha and go to an analyst although they could be read: a
lean investor page under the threshold, a page at a download-shaped address that
links no document file, a stale link that lands on a page this lookup had not
read. Each mistake is in the closed direction, by design.

**The demonstration and a deployment differ on purpose, and say so.** The same
lookup clears in `make stack` and stops at the gate in a deployment. Every receipt
says which rule cleared it. In both, nothing is sent until `CAM_RETRIEVAL_CONTACT`
is set.

**Receipts are kept by default.** `retrieval_receipt_retention_days` ships at 0,
because a receipt is the evidence of the permission in force the day a document
reached a file (§8), and a default that deleted receipts would delete that
evidence. A non-zero value is swept only under the platform's retention switch,
and honours its dry run. It keeps every receipt for a case under legal hold, and
deletes nothing when the hold list cannot be read (ADR-0035). A sweep records a
summary and then one `retention.purged` event per receipt it destroys
(`entity_type: retrieval_receipt`, the receipt's own id and case), as ADR-0035
decision 4 asks; a dry run records the summary only, as `retention.scan`.

> **Corrected after review.** The first version recorded only the summary, with
> `entity_id "*"` and counts, and this ADR listed per-receipt events as open. So
> "when was this receipt destroyed, and under what policy" had no answer for the
> receipt a case pointed to. Pinned by
> `test_receipt_retention_records_each_receipt_it_destroys`.

**An id is one path segment, never a path.** Every id a route takes, in the body,
the query or the path (`case_id`, `party_id`, `document_id`, a decision's `id`,
each `{…_id}`), must match `^[A-Za-z0-9_-]{1,64}$`, or the route answers 422
before anything is asked of anyone. `resolver.py` refuses a non-id again and
quotes each segment, because it calls the platform under the service's own
token, not the analyst's. Quoting alone was not enough: `..` survives quoting as
a dot-segment the URL parser resolves.

> **Corrected after review.** The first version put `case_id` into the gateway
> path as typed. An analyst asking for `?case_id=../../api/genai/read-terms#` made
> the service send a GET to the GenAI plane under its own token, and a filing for
> `../../api/audit/events#` became a service-token POST to the audit trail. This
> is outside §5's boundary and was found by the same review. Pinned by
> `test_a_case_id_that_is_not_an_id_is_refused_before_the_gateway_is_asked` and
> `test_the_resolver_never_lets_an_id_out_of_its_path_segment`.

**Mutation-tested.** The build broke fifteen properties one at a time, each was
caught, and the files were restored byte for byte. Among them: robots not re-read
on a register hit, a reviewer overriding robots, a barrier swallowed, the seed
overwriting a decision, an exchange's copy fetched, an annual report filed twice.

**Reviewed adversarially, and every finding pinned.** After the build, one review
attacked the hard boundary and another the acceptance criteria. Three more rounds
followed. Each re-ran every probe from every earlier round against the latest
fixes, and looked for what those fixes had broken. Each finding was reproduced by
a probe that asserted the defect, fixed, and pinned by a regression test that was
run against the unfixed code and seen to fail. The notes above marked *Corrected
after review* are those findings. Several of them were brought in by an earlier
round's own fix, and their notes say so. Mutation testing could not have found
them: a mutation is caught only by a property some test already states, and these
were properties no test stated. Every earlier test linked a file directly, read
terms that answered, gave the country, and asked about each site once.

Round five (`Retry-After`, download-shaped addresses, "not the document", the
further hosting entries, the group-site prohibition, GLEIF, and closing withdrawn
prohibitions) was reviewed in its turn. That review found a fail-open on check 1
(the terms of a remembered or a sibling host's page read in place of the visited
page's own) and two fail-closed regressions (download-named investor pages, and
another company's "no" ending the kind). The last round of fixes (round six: the
terms the visited page links, closing an item only on its own terms URL, the
`"listing"` expectation, skipping another company's forbidding site, and the
barrier record cut to its columns) has had no review round of its own. Its
regression tests were each run against the round-five code and seen to fail, and
every probe from every earlier round was re-run against it with the outcomes the
round-five review recorded, except the round-five probes it was written to close.

**Verified only against fixtures.** The build environment has no outbound network.
SEC EDGAR, Companies House, EDINET, OpenDART, GLEIF and SerpApi are implemented
against their documented APIs and exercised only through `httpx.MockTransport`
fixtures. No live service has been contacted, and the first live run in each
market will be the first time these integrations meet the real service.

## What this does not do

**It does not refuse a gate that also offers its file in plain sight.** A captcha
gate whose page carries a VISIBLE link to a document is read as a listing, and the
linked document is fetched under the four checks like any other. A visitor can
follow that link without solving anything, so following it gets past nothing; a
link the page hides, or one back to the gate's own address, does not count.

**It sends a request before the checks to an address that may be a file.** The
proof page is fetched before the terms are read (§3's order), and an address the
search offered as a page can turn out to be the report. Its body is withheld
(Decision 1), so nothing of the report arrives before the checks; the request
itself is sent.

**It does not connect the EU single access point.** ESAP opens to the public in
July 2027. Until then the fifteen EU countries take the company-site route.

**It does not confirm Brazil's feed, or build Taiwan's.** CVM refuses before
sending anything, and Taiwan is among the 22 unclassified countries.

**It does not crawl.** It follows only document links on the verified page and on
one listing page the search returned, with at most three sites and three documents
per kind. A report linked two clicks deep becomes a fallback.

**It does not run JavaScript.** A site that builds its list of reports in script
shows the tool no links, and the lookup becomes a fallback. A headless browser
would see the links, and it would also be the tool dressing as a person.

**It does not close DNS rebinding.** On the real network the fetcher resolves
each name just before sending to it, and refuses it when any address it resolves
to is private, loopback, link-local, multicast, reserved or shared (100.64/10).
That stops the plain case a hostile page can set up with no rebinding at all: a
public name such as `10.0.0.7.nip.io` that always resolves to the private address
it spells. It **narrows** rebinding and does not close it. The connection resolves
the name again, and a name with a short TTL can answer differently the second
time. **The deployment's egress policy is the real control**, and the operator
must keep private and internal ranges closed to this service (DEPLOYMENT.md). A
name that does not resolve is not refused here: the request fails on its own.

> **Corrected after review.** This said the control belonged to the egress
> policy and left it there, and nothing in `docker-compose.yml` or `deploy/`
> provides one. The first version screened IP literals only, allowed any port,
> and let Kubernetes' short service names (`retrieval.cam.svc`) through. A
> candidate `http://10.0.0.7.nip.io:8000/api/cases/` was sent robots.txt and page
> requests. A URL naming a port other than the scheme's own is now refused, `.svc`
> joins the suffixes that are never public, and names are resolved and screened as
> above. Pinned by `test_a_url_naming_a_port_other_than_the_schemes_own_is_refused`,
> `test_a_name_that_resolves_to_any_non_public_address_is_refused_before_sending`
> and `test_on_the_real_network_every_name_is_resolved_and_screened_first`. With
> an injected transport (every test) nothing is resolved unless a resolver is
> injected as well, and the real-network path is tested with the system resolver
> patched, so the screen has been exercised against stand-in resolvers only, never
> against live DNS.

**It does not keep the original of a text rendering.** The receipt holds the
original's hash and address. Checking the filed text against the original means
fetching it again, which works only while the source still serves it.

**It does not deterministically permit terms in another language.** The
deterministic reader catches a prohibition in several languages, but it reads only
English as permitted. Other languages are a soft unclear for the model to read,
and offline every non-English site is a fallback.

**It does not notice a terms change inside the re-read window** unless robots.txt
changed too, or the page now links terms at another address. That is §8's annual
refresh taken at its word, with those two as the only signals of "the site
changes": the terms are re-read when robots.txt changes, when the page links
other terms, or after 365 days, and at no other time. A register visit whose
stored reading already fails check 1 falls back before the page is read, so there
only robots.txt can signal the change. The receipt's `terms_read_at` says which
reading a download rested on.

**It does not keep a lookup that sent nothing out of every count.** A gate stop
and a lookup stopped because `CAM_RETRIEVAL_CONTACT` is unset add nothing to the
fallback pile, and both still raise `fallback_rate`, which counts every lookup that
did not finish automatically.

**It does not tell a robots.txt redirected to a home page with a newsletter
captcha from a captcha wall.** This is a known cost, accepted by ruling and not
fixed. When robots.txt answers 301 to the site's home page and the footer's signup
form carries a captcha, the answer is a long HTML page in the site's theme with a
widget on it. Asked for robots.txt, that is a human check: the entity stops at a
barrier the site never put up, the site goes to a reviewer, and the barrier memory
keeps it away until one decides. A site-wide captcha wall reached by the same
redirect gives the same answer, and reading either one as "no rules" is the
fail-open that the strict reading exists to stop. So it fails closed. Pinned as
ruled by
`test_a_robots_txt_redirected_to_a_home_page_with_a_signup_captcha_is_refused_by_ruling`.

**It does not tell a widget on an error page from a gate.** A themed 404 whose
footer carries a newsletter reCAPTCHA is a human check, whether it answers
robots.txt or a stale link, and the entity stops on it. That is accepted, and the
direction is closed.

**Its download-shaped rule is a heuristic, and so is the listing rule.** It
narrows the extensionless gate and does not close it. A gate at an address with no
document extension and none of the listed words (`/investors/geschaeftsbericht-2025`)
is still asked for as a page, so a widget on it is read as a form when the page is
long. A gate at a download-shaped address whose own theme links a document file, a
PDF of its general terms in the footer, passes as a listing, and the kind goes on
to the site's next candidate. A listing that names its reports only in a script,
with a captcha on its signup form, goes to an analyst for nothing.

**A report link that redirects onto a captcha wall already read as the investor
page is passed over, by ruling.** That follows from reading such a wall as the
page (below) and from "not the document". The link is refused before it is sent
and the site's next report is tried. Only a wall the page reading has already
accepted can hide this way, and the same redirect with any other query is read
strictly.

**It reads a captcha wall in front of a *page* as the page, by ruling.** Pages
keep the widget rule, so a themed wall on the investor page that is longer than an
interstitial is read as the page itself. The tool solves nothing and submits
nothing. What it fetches afterwards is only what answers it without a gate, and a
terms page behind the same wall reads as unclear terms, so nothing is downloaded.

**Its hosting lists are curated from memory and unverified** (Decision 1). The
shared-hosting suffixes, the bucket families and the multi-tenant file hosts are
recollections of how those platforms name their customers, not captures. A missing
entry spreads one tenant's barrier to its neighbours and lets a reviewer allow a
whole file host. Extend them from real captures.

**It has no allowance of host and path on a multi-tenant file host.** A reviewer
cannot vouch for one issuer's files on `s2.q4cdn.com/<issuer>/`. Such an entity's
reports go to an analyst until a path-prefix allowance is built.

**It has no route to lift a cool-down, or to list barrier records.** A feed,
GLEIF or the search vendor stays cooled down until its time runs out, even when the
operator knows it has recovered. A site's barrier memory ends only when a reviewer
decides its item. Nothing in the SPA shows the records; the reasons on the
fallbacks and the lookup's notes are where they appear.

**It keeps a site's barrier a moment after its review item, by ruling.** The
record is written in its own transaction once the lookup, and the item it waits
on, are committed, so that failing to write it can lose nothing else. Between the
two commits a lookup running at the same moment is not kept off the site, and if
the record's write fails the next lookup asks the site again while the item is
still open. The lookup's notes say so when that happens.

**It has not run on PostgreSQL.** Every test runs on SQLite. That covers the
startup migrations (the relaxed `receipts.document_id`, and the columns added to
`register_entries`, `receipts` and `barrier_records`) and the barrier memory's
queries. The PostgreSQL branch of the receipts migration is written and has never
run.

**It has met no live service.** Every integration, and every barrier, has been
seen only through fixtures, the test harness and `httpx.MockTransport` (see
*Consequences*). That includes the vendor pages, the hosting names, the Cloudflare
sensor paths, the feeds' `Retry-After` behaviour and GLEIF's refusals.

**It decides nothing §10 leaves to people.** See below.

## Decisions that remain the bank's (spec §10)

| Decision | Until it is made, the build | Where it is recorded |
|---|---|---|
| **Fix the country list to one named IMF edition** | names "IMF World Economic Outlook, 2026 — nominal GDP, top 50 (Hong Kong and Taiwan counted separately)". It does not say whether that is the April or the October edition, and the bank must. | `COUNTRY_LIST_EDITION` and `COUNTRIES` in `retrieval/countries.py`, as code; seeded into the table once |
| **Per-country legal sign-off** (directors' names, unauthorised-access law, sanctions) | clears no country | `PATCH /api/retrieval/countries/{iso2}` with `signoff_ref`. The service records that a sign-off was given, and its reference, never its content |
| **Classify the 22** by §7's six questions | fetches nothing in them | the answers `q1`..`q6`, and the group change, on the same route, each under a sign-off |
| **Confirm the candidate feeds**: Brazil's coverage and licence terms, Taiwan's reported feeds | sends nothing to CVM, and seeds Brazil with `feed_confirmed` false | both a code change in `feeds/cvm.py`, because what to implement depends on what is confirmed, and `feed_confirmed` on the row |
| **Name the owner of the review queue** | gives `retrieval:review` to the reviewer role, as a default | `ROLE_CAPABILITIES` in `common/rbac.py` |
| **Set the receipt retention period**, recommended to match the credit file | keeps every receipt | `CAM_RETRIEVAL_RECEIPT_RETENTION_DAYS`, honoured only under `CAM_RETENTION_ENABLED` |
| **Phase order** | has no phases. A phase is the set of countries cleared. `GET /stats` answers §11's open question of which markets carry the lookups, which is what sets Phase 1. Phase 2 needs the EU feed built. | clearances on the countries table. The annual re-check of site terms is the 365-day re-read. The annual re-check of the country list is a human task that nothing schedules. |

§11's open questions are not answered by the build either: whether Russia is in
scope at all (it stays on hold), and what turnaround an analyst fallback needs.

## Alternatives rejected

**One shared client and a review rule.** Simpler, and the boundary would be a
convention: true of the code that was reviewed, and silent about the next feed
module. See Decision 1.

**Retry a rate limit after a back-off.** Normal in an API client, and here it is
asking again after the site said no. See Decision 1.

**Let the model read every set of terms, and trust a confident answer.** It makes
unclear rare by relaxing the rule. "Personal use only" read at 0.95 confidence as
permitted is a guess with a number attached.

**Let a reviewer override robots.txt for a site the bank has a licence with.** A
licence for automated access is the site's permission to give, and the site can
give it in its robots file or through an API. That is §6 layer 3's route, and it
leaves nothing for the tool to override.

**Let a reviewer's `allowed` stand over terms that forbid robots.** That would be
the bank lowering the permission bar for a site that has said no in words, which
§6 rules out for every layer. See Decision 3.

**Ship a default contact, so that retrieval works out of the box.** A contact
copied from an example puts somebody else's mailbox on every request: the
anonymous client again, under a false name. See Decision 1.

**Check only the URL asked for, and trust the redirect.** A redirect is the site
choosing where the answer comes from, and the four checks are about where it
comes from. See Decision 1.

**Re-check everything on a register hit.** It satisfies §8 trivially, and it
empties AC5 and layer 2 of meaning: a register that saves no work is a log.

**File retrieved documents as external material, to be safe.** Safe in the wrong
direction. The audited accounts could then support no figure, which is the
opposite of what ADR-0026 asked a reviewer to do with a useful web figure.

**Seed the countries cleared for the demo.** Fifty fabricated sign-offs in a
table that a deployment would inherit. See Decision 8.

**Widen intake to accept HTML.** It moves the intake security boundary for one
feature's convenience. See Decision 7.

**Read every captcha widget as a barrier.** It is simple and safe in the wrong
place. It sends a readable investor page to an analyst because its e-mail-alert
form has a captcha, and §6 layer 1 asks for better reading, not more fallbacks.
See Decision 1.

**Judge a widget by the page's length alone.** That was tried, and a themed
download gate is long. What the tool asked for is the only thing that tells a
signup form on a page from a gate in front of a file. See Decision 1.

**Forget a barrier when the lookup ends.** The next press of the button would
send the same requests to the site that had just refused them. See Decision 1.

**Keep a feed's barrier until a person lifts it.** No review item exists for a
feed, so nobody would ever lift it, and one 429 would end automation for every
entity in its country. The host's own `Retry-After`, capped at a day, is the
host's answer to how long. See Decision 1.

**Let a GLEIF refusal stop the lookup.** GLEIF supplies the exact legal name;
it does not grant or refuse access to anybody's site. A GLEIF that cannot be
asked has always meant carrying on with what the analyst typed. See Decision 1.

**Let a reviewer clear a "terms forbid" item with `allowed` once the terms
change.** The item holds the forbidding reading, and an `allowed` recorded against
it would be a standing permission over a prohibition. A fresh reading that permits
robots is the site's own word, and it closes the item. See Decision 3.
