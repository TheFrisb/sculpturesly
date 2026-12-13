from django.http import HttpRequest, HttpResponse

from catalog.models import Product
from catalog.selectors import list_products
from common.htmx import render_page, wants_fragment
from suppliers.selectors import annotate_sold_out

SAVED_LIMIT = 50
VIEWED_LIMIT = 12


def saved(request: HttpRequest) -> HttpResponse:
    """Render the pieces the visitor saved and those they looked at last.

    Both lists live in the visitor's browser, so the page arrives without them
    and asks for its cards with ?saved= and ?viewed=, product ids most recent
    first. A piece taken off sale is left out, and a saved one is not repeated
    under recently viewed.
    """
    context: dict[str, object] = {"is_loaded": wants_fragment(request)}
    if context["is_loaded"]:
        saved_ids = _ids(request.GET.get("saved", ""), limit=SAVED_LIMIT)
        viewed_ids = [
            pk
            for pk in _ids(request.GET.get("viewed", ""), limit=VIEWED_LIMIT)
            if pk not in saved_ids
        ]
        products = annotate_sold_out(
            products=list_products().filter(pk__in=[*saved_ids, *viewed_ids])
        ).in_bulk()
        context["saved"] = _in_order(products, ids=saved_ids)
        context["saved_missing"] = [pk for pk in saved_ids if pk not in products]
        context["viewed"] = _in_order(products, ids=viewed_ids)
    return render_page(request, "shop/pages/saved.html", context, partial="lists")


def _ids(value: str, *, limit: int) -> list[int]:
    """Read up to limit distinct product ids from a comma-separated list."""
    ids: list[int] = []
    for part in value.split(","):
        part = part.strip()
        if part.isdecimal() and int(part) not in ids:
            ids.append(int(part))
    return ids[:limit]


def _in_order(products: dict[int, Product], *, ids: list[int]) -> list[Product]:
    """Return the products of ids that were found, in the order of ids."""
    return [products[pk] for pk in ids if pk in products]
