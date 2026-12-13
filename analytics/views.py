import csv

from django.http import Http404, HttpRequest, HttpResponse
from django.views.decorators.http import require_GET, require_POST

from analytics.campaigns import remember_campaign
from analytics.feeds import FEED_FIELDS, ID_FIELDS, list_feed_rows


@require_GET
def catalog_feed(request: HttpRequest, platform: str) -> HttpResponse:
    """Serve the catalog as the CSV data feed an ad platform fetches on a schedule.

    The rows are the same for every platform; only the name of the id column
    differs. Search engines are told not to index the file.

    Raises:
        Http404: when platform is not a key of ID_FIELDS.
    """
    if platform not in ID_FIELDS:
        raise Http404
    response = HttpResponse(content_type="text/csv; charset=utf-8")
    response["X-Robots-Tag"] = "noindex"
    writer = csv.writer(response)
    writer.writerow([ID_FIELDS[platform], *FEED_FIELDS[1:]])
    for row in list_feed_rows():
        writer.writerow([row[field] for field in FEED_FIELDS])
    return response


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
