import re
from urllib.parse import parse_qs

from django.http import HttpRequest

from analytics.pixels import has_ads_consent, has_consent, split_url

SESSION_KEY = "analytics_campaign"
UTM_TAGS = ("utm_source", "utm_medium", "utm_campaign")
TAG_LENGTH = 100
REFERRER_LENGTH = 255
IGNORED_REFERRERS = ("stripe.com",)
STATISTICS_PURPOSE = "statistics"
UNSAFE = re.compile(r"[^\w.\- ]")


def remember_campaign(request: HttpRequest, *, url: str, referrer: str) -> None:
    """Store the campaign of a consenting visitor's landing in the session.

    Replaces the stored campaign when the landing has UTM tags or an external
    referrer. Requires consent to statistics or ads; otherwise stores nothing.

    Args:
        request: Request with session middleware applied.
        url: Address of the landing page.
        referrer: Address of the referring page; empty when unknown.
    """
    if not (has_consent(request, STATISTICS_PURPOSE) or has_ads_consent(request)):
        return
    campaign = read_campaign(url=url, referrer=referrer, host=request.get_host())
    if campaign:
        request.session[SESSION_KEY] = campaign


def read_campaign(*, url: str, referrer: str, host: str) -> dict[str, str]:
    """Return the UTM tags of url and the external site of referrer.

    Tags keep only letters, digits, spaces, dots, dashes and underscores. The payment
    provider's pages and the shop's own do not count as referrers.

    Args:
        url: Address of the landing page.
        referrer: Address of the referring page.
        host: The shop's own host, with or without a port.

    Returns:
        utm_source, utm_medium, utm_campaign and referrer, each only when found.
    """
    query = parse_qs(split_url(url).query)
    campaign = {}
    for tag in UTM_TAGS:
        value = UNSAFE.sub("", (query.get(tag) or [""])[0]).strip()[:TAG_LENGTH]
        if value:
            campaign[tag] = value
    site = (split_url(referrer).hostname or "").removeprefix("www.")
    own = host.partition(":")[0].removeprefix("www.")
    if site and site != own and not site.endswith(IGNORED_REFERRERS):
        campaign["referrer"] = site[:REFERRER_LENGTH]
    return campaign


def get_campaign(request: HttpRequest) -> dict[str, str]:
    """Return the campaign stored by remember_campaign, or an empty dict."""
    return dict(request.session.get(SESSION_KEY, {}))
