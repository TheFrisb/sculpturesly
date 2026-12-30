import csv
from io import StringIO

from django.core.cache import cache
from django.http import Http404, HttpRequest, HttpResponse
from django.views.decorators.cache import cache_control
from django.views.decorators.http import require_GET, require_POST

from analytics.campaigns import remember_campaign
from analytics.feeds import PLATFORMS, build_feed

FEED_CACHE_SECONDS = 15 * 60


@require_GET
@cache_control(max_age=FEED_CACHE_SECONDS)
def catalog_feed(
    request: HttpRequest, platform: str, *, is_tabbed: bool = False
) -> HttpResponse:
    """Serve a platform's catalog feed as CSV, or as tab-delimited plain text.

    The feed is cached per platform and format for FEED_CACHE_SECONDS, regardless of
    the query string.

    Raises:
        Http404: when platform is not one of PLATFORMS.
    """
    if platform not in PLATFORMS:
        raise Http404
    write = _feed_text if is_tabbed else _feed_csv
    body = cache.get_or_set(
        f"{write.__name__}:{platform}", lambda: write(platform), FEED_CACHE_SECONDS
    )
    kind = "plain" if is_tabbed else "csv"
    response = HttpResponse(body, content_type=f"text/{kind}; charset=utf-8")
    response["X-Robots-Tag"] = "noindex"
    return response


def _feed_csv(platform: str) -> str:
    header, rows = build_feed(platform=platform)
    text = StringIO()
    writer = csv.writer(text)
    writer.writerow(header)
    writer.writerows(rows)
    return text.getvalue()


def _feed_text(platform: str) -> str:
    """Return the feed with a tab between cells and no quotes around them."""
    header, rows = build_feed(platform=platform)
    return "".join(
        "\t".join(" ".join(cell.split()) for cell in row) + "\r\n"
        for row in [header, *rows]
    )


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
