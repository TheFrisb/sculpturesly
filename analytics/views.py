import csv
from io import StringIO

from django.core.cache import cache
from django.http import Http404, HttpRequest, HttpResponse
from django.views.decorators.cache import cache_control
from django.views.decorators.http import require_GET, require_POST

from analytics.campaigns import remember_campaign
from analytics.feeds import ID_FIELDS, build_feed

FEED_CACHE_SECONDS = 15 * 60


@require_GET
@cache_control(max_age=FEED_CACHE_SECONDS)
def catalog_feed(request: HttpRequest, platform: str) -> HttpResponse:
    """Serve a platform's catalog feed as CSV.

    The feed is cached per platform for FEED_CACHE_SECONDS, regardless of the query
    string.

    Raises:
        Http404: when platform is not a key of ID_FIELDS.
    """
    if platform not in ID_FIELDS:
        raise Http404
    body = cache.get_or_set(
        f"catalog-feed:{platform}", lambda: _feed_csv(platform), FEED_CACHE_SECONDS
    )
    response = HttpResponse(body, content_type="text/csv; charset=utf-8")
    response["X-Robots-Tag"] = "noindex"
    return response


def _feed_csv(platform: str) -> str:
    """Return a platform's feed as CSV text."""
    header, rows = build_feed(platform=platform)
    text = StringIO()
    writer = csv.writer(text)
    writer.writerow(header)
    writer.writerows(rows)
    return text.getvalue()


@require_POST
def landing(request: HttpRequest) -> HttpResponse:
    """Store the visit's campaign after the visitor accepts the consent banner.

    Reads the landing page's address from url and its referring page from referrer,
    because the landing request itself precedes consent.
    """
    remember_campaign(
        request,
        url=request.POST.get("url", "")[:2000],
        referrer=request.POST.get("referrer", "")[:2000],
    )
    return HttpResponse(status=204)
