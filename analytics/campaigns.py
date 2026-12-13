import re
from urllib.parse import parse_qs, urlsplit

from django.http import HttpRequest

from analytics.pixels import has_ads_consent, has_consent

SESSION_KEY = "analytics_campaign"
TAGS = ("utm_source", "utm_medium", "utm_campaign")
TAG_LENGTH = 100
REFERRER_LENGTH = 255
IGNORED_REFERRERS = ("stripe.com",)
STATISTICS_PURPOSE = "statistics"
UNSAFE = re.compile(r"[^\w.\- ]")


def remember_campaign(request: HttpRequest, *, url: str, referrer: str) -> None:
    """Keep where a consenting visitor's visit came from, for the order it leads to.

    A landing with UTM tags or from another site replaces what was kept before.
    Nothing is kept for a visitor who allowed neither statistics nor ads.

    Args:
        request: Request with session middleware applied.
        url: Address of the page the visitor landed on.
        referrer: Address of the page that sent them; empty when unknown.
    """
    if not (has_consent(request, STATISTICS_PURPOSE) or has_ads_consent(request)):
        return
    campaign = read_campaign(url=url, referrer=referrer, host=request.get_host())
    if campaign:
        request.session[SESSION_KEY] = campaign


def read_campaign(*, url: str, referrer: str, host: str) -> dict[str, str]:
    """Return the UTM tags of url and the site referrer is on, when it is another.

    Tags keep letters, digits, spaces, dots, dashes and underscores only. The
    payment provider's pages and the shop's own are not counted as referrers.

    Args:
        url: Address of the page landed on.
        referrer: Address of the page that linked to it.
        host: The shop's own host, with or without a port.

    Returns:
        utm_source, utm_medium, utm_campaign and referrer, each only when found.
    """
    query = parse_qs(urlsplit(url).query)
    campaign = {}
    for tag in TAGS:
        value = UNSAFE.sub("", (query.get(tag) or [""])[0]).strip()[:TAG_LENGTH]
        if value:
            campaign[tag] = value
    site = (urlsplit(referrer).hostname or "").removeprefix("www.")
    own = host.partition(":")[0].removeprefix("www.")
    if site and site != own and not site.endswith(IGNORED_REFERRERS):
        campaign["referrer"] = site[:REFERRER_LENGTH]
    return campaign


def get_campaign(request: HttpRequest) -> dict[str, str]:
    """Return what remember_campaign kept for the visitor; empty when nothing."""
    return dict(request.session.get(SESSION_KEY, {}))
