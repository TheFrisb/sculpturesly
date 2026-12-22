import json
from typing import Any

from django.http import HttpRequest, HttpResponse
from django.shortcuts import redirect, render, resolve_url
from django.utils.cache import patch_vary_headers


def wants_fragment(request: HttpRequest) -> bool:
    """Tell whether htmx asked for part of a page rather than the whole page."""
    return request.headers.get("HX-Request-Type") == "partial"


def fragment_target(request: HttpRequest) -> str:
    """Return the element htmx will swap the response into, as tag#id."""
    return request.headers.get("HX-Target", "") if wants_fragment(request) else ""


def render_page(
    request: HttpRequest,
    template_name: str,
    context: dict[str, Any] | None = None,
    *,
    partial: str,
) -> HttpResponse:
    """Render template_name, or only its partial when htmx asks for a fragment.

    Args:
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

    Args:
        to: A URL, or a route name resolved with args.
    """
    if not wants_fragment(request):
        return redirect(to, *args)
    response = HttpResponse()
    response["HX-Redirect"] = resolve_url(to, *args)
    return response


def add_trigger(
    response: HttpResponse, name: str, detail: dict[str, Any] | None = None
) -> None:
    """Have htmx fire the event name on the page's body when it gets response.

    Events already on the response are kept.

    Args:
        detail: The event's detail; must be JSON-serializable.
    """
    triggers = _triggers(response)
    triggers[name] = {**(detail or {}), "target": "body"}
    response["HX-Trigger"] = json.dumps(triggers)


def append_trigger(response: HttpResponse, name: str, event: dict[str, Any]) -> None:
    """Add event to the list that the htmx trigger name carries as detail.events."""
    events = _triggers(response).get(name, {}).get("events", [])
    add_trigger(response, name, {"events": [*events, event]})


def _triggers(response: HttpResponse) -> dict[str, Any]:
    return json.loads(response.get("HX-Trigger", "{}"))
