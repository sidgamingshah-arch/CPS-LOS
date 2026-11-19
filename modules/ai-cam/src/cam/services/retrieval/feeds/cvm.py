"""CVM: Brazil's securities regulator, the Comissão de Valores Mobiliários.

A CANDIDATE feed, not a confirmed one. The spec puts Brazil in the official-
feed group and in the same breath lists, as unverified, "whether Brazil's open
data includes full report PDFs, and its licence conditions" (§11), and makes
confirming them a decision for people (§10). Until they are confirmed this
module sends nothing anywhere: `fetch` raises FeedUnavailable before any
request, and the engine routes the kinds to an analyst.

`carries` names what the feed is a candidate for, not what it has been shown to
serve: the standardised annual statements and the quarterly information that
CVM's open data publishes as datasets. It is set rather than left empty because
an empty set would tell the engine the feed carries nothing, and the routing
change in amendment B would then send Brazil's annual reports to the
company-site route. An unconfirmed feed is a reason to ask a person, not a
reason to move a country out of the group the spec put it in.

Confirming the feed is a code change here as well as a recorded human decision
on the countries table: what CVM serves, under which licence, and which of its
endpoints carry a full report rather than a dataset of figures, all have to be
known before there is anything to implement against.
"""
from __future__ import annotations

from ..fetcher import PoliteFetcher
from .base import ANNUAL_KINDS, FeedDocument, FeedUnavailable

POLICY = (
    "CVM (Comissão de Valores Mobiliários, Brazil) open-data portal, "
    "https://dados.cvm.gov.br/. UNCONFIRMED: whether it carries full report PDFs, "
    "and under what licence, has not been verified (spec §10, §11). No automated "
    "retrieval is performed from this feed until both are confirmed.")

CARRIES = frozenset((*ANNUAL_KINDS, "interim_report"))


class CvmFeed:
    name = "cvm"
    policy = POLICY
    confirmed = False
    carries = CARRIES

    def fetch(self, fetcher: PoliteFetcher, entity: dict, kinds: list[str]) -> list[FeedDocument]:
        raise FeedUnavailable(
            "the CVM feed is a candidate, not a confirmed feed: Brazil's coverage of full "
            "reports and its licence terms are unverified (spec §10, §11)")
