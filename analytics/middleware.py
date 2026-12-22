from collections.abc import Callable

from django.http import HttpRequest, HttpResponse

from analytics.campaigns import UTM_TAGS, remember_campaign


class CampaignMiddleware:
    """Store the UTM tags and referring site of a consenting visitor's landing.

    Reads GET requests with a UTM tag or a Referer header, except htmx requests. Must
    follow the session middleware.
    """

    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        if (
            request.method == "GET"
            and "HX-Request" not in request.headers
            and (
                any(tag in request.GET for tag in UTM_TAGS)
                or request.headers.get("Referer")
            )
        ):
            remember_campaign(
                request,
                url=request.get_full_path(),
                referrer=request.headers.get("Referer", ""),
            )
        return self.get_response(request)
