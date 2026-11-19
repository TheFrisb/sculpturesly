from typing import Any

from django.http import HttpRequest, HttpResponse
from django.shortcuts import redirect, render, resolve_url
from django.utils.cache import patch_vary_headers


def wants_fragment(request: HttpRequest) -> bool:
    """Tell whether htmx asked for part of a page rather than the whole page.

    Use before choosing a partial or setting htmx response headers; a plain request
    and a history restore both want the whole page.
    """
    return request.headers.get("HX-Request-Type") == "partial"


def fragment_target(request: HttpRequest) -> str:
    """Return the element htmx will swap the response into, as tag#id.

    Use in a page view that serves more than one fragment; empty when the request
    wants the whole page.
    """
    return request.headers.get("HX-Target", "") if wants_fragment(request) else ""


def render_page(
    request: HttpRequest,
    template_name: str,
    context: dict[str, Any] | None = None,
    *,
    partial: str,
) -> HttpResponse:
    """Render template_name, or only its partial when htmx asks for a fragment.

    Use in page views whose content htmx also swaps in place, such as sorting,
    filtering and pagination; plain and history-restore requests get the full page.

    Args:
        request: The current request.
        template_name: The page template.
        context: Template context shared by the page and the partial.
        partial: Name of a partialdef inside template_name.

    Returns:
        The response, varying on HX-Request-Type and HX-Target so caches keep the
        page and its fragments apart.
    """
    if wants_fragment(request):
        template_name = f"{template_name}#{partial}"

    response = render(request, template_name, context)
    patch_vary_headers(response, ["HX-Request-Type", "HX-Target"])

    return response


def redirect_page(request: HttpRequest, to: str, *args: Any) -> HttpResponse:
    """Send the browser to another page, also when htmx made the request.

    Use where a view would return redirect(): htmx follows a 302 inside fetch and
    would swap the next page into the target, so it gets HX-Redirect instead.

    Args:
        request: The current request.
        to: A URL, or a route name resolved with args.
        *args: Arguments of the route.
    """
    if not wants_fragment(request):
        return redirect(to, *args)
    response = HttpResponse()
    response["HX-Redirect"] = resolve_url(to, *args)
    return response
