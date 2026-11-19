from collections.abc import Callable
from functools import wraps
from typing import Any
from urllib.parse import urlencode, urlsplit

from django.conf import settings
from django.db.models import QuerySet
from django.http import HttpRequest, HttpResponse
from django.shortcuts import resolve_url
from django.utils.cache import add_never_cache_headers
from django.utils.functional import SimpleLazyObject

from accounts.models import Address, User
from common.htmx import redirect_page, wants_fragment
from orders.selectors import list_account_orders


def account_required(view: Callable[..., HttpResponse]) -> Callable[..., HttpResponse]:
    """Serve a view to signed-in visitors only, and never from a cache.

    Use on every account page and action. Anyone else is sent to sign in, which
    brings them back afterwards: to the page asked for, or for an htmx request to
    the page it was made from.
    """

    @wraps(view)
    def wrapper(request: HttpRequest, *args: Any, **kwargs: Any) -> HttpResponse:
        if not request.user.is_authenticated:
            return redirect_page(request, _sign_in_url(request))
        response = view(request, *args, **kwargs)
        add_never_cache_headers(response)
        return response

    return wrapper


def account_context(request: HttpRequest, *, section: str) -> dict[str, Any]:
    """Return what the account layout reads: the current tab and the order count.

    Use in the context of every page that extends accounts/layouts/account.html;
    the count is queried only when the navigation is drawn.
    """
    return {
        "section": section,
        "order_count": SimpleLazyObject(
            lambda: list_account_orders(user=request.user).count()
        ),
    }


def list_saved_addresses(*, user: User) -> QuerySet[Address]:
    """Return the user's address book: the defaults first, then the newest."""
    return Address.objects.filter(user=user).order_by(
        "-is_default_shipping", "-is_default_billing", "-created_at", "-pk"
    )


def _sign_in_url(request: HttpRequest) -> str:
    """Return the sign-in address that leads back to the page being visited."""
    if wants_fragment(request):
        next_url = urlsplit(request.headers.get("HX-Current-URL", "")).path
    elif request.method == "GET":
        next_url = request.get_full_path()
    else:
        next_url = ""
    url = resolve_url(settings.LOGIN_URL)
    return f"{url}?{urlencode({'next': next_url})}" if next_url else url
