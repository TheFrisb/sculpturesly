from collections.abc import Callable

from django.http import HttpRequest, HttpResponse

from analytics.campaigns import TAGS, remember_campaign


class CampaignMiddleware:
    """Keep the UTM tags and referring site of a consenting visitor's landing.

    Only whole-page GETs that carry a UTM tag or come from another site are read;
    htmx requests never are. Place it after the session middleware.
    """

    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        if (
            request.method == "GET"
            and "HX-Request" not in request.headers
            and (
                any(tag in request.GET for tag in TAGS)
                or request.headers.get("Referer")
            )
        ):
            remember_campaign(
                request,
                url=request.get_full_path(),
                referrer=request.headers.get("Referer", ""),
            )
        return self.get_response(request)
