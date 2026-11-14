from typing import Any

from django.http import HttpRequest, HttpResponse
from django.shortcuts import render
from django.utils.cache import patch_vary_headers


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
        The response, varying on HX-Request-Type so caches keep both forms apart.
    """
    if request.headers.get("HX-Request-Type") == "partial":
        template_name = f"{template_name}#{partial}"

    response = render(request, template_name, context)
    patch_vary_headers(response, ["HX-Request-Type"])

    return response
