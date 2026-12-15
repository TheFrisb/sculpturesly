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
    """Serve the catalog as the CSV data feed a platform fetches on a schedule.

    The rows are the same for every platform; the id column's name and a few
    columns differ, as build_feed describes. Search engines are told not to index
    the file. Each process keeps one built feed per platform for
    FEED_CACHE_SECONDS, whatever query string the address carries.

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
    """Build a platform's feed and return it as CSV text."""
    header, rows = build_feed(platform=platform)
    text = StringIO()
    writer = csv.writer(text)
    writer.writerow(header)
    writer.writerows(rows)
    return text.getvalue()


@require_POST
def landing(request: HttpRequest) -> HttpResponse:
    """Keep where the visit came from, once the visitor says yes in the banner.

    The banner posts the page's address as url and the page that linked to it as
    referrer, because the visitor answers on the page they landed on, after its
    request was already served.
    """
    remember_campaign(
        request,
        url=request.POST.get("url", "")[:2000],
        referrer=request.POST.get("referrer", "")[:2000],
    )
    return HttpResponse(status=204)
