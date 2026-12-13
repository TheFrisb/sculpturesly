from django.http import HttpRequest, HttpResponse
from django.shortcuts import render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods

from analytics.events import Event, track
from common.exceptions import BusinessError
from common.htmx import render_page
from reviews.exceptions import ReviewLinkInvalidError
from reviews.selectors import InviteDetail, get_invite_detail
from reviews.services import opt_out_of_review_invites, submit_review
from shop.forms import ReviewForm

PAGE_TEMPLATE = "shop/pages/review.html"
RATINGS = (5, 4, 3, 2, 1)


@require_http_methods(["GET", "POST"])
@never_cache
def review(request: HttpRequest, token: str) -> HttpResponse:
    """Show the pieces of an invited order with a review form each, and take one.

    A posted review answers htmx with that piece's card, saying thank you or
    showing what to fix, in a 200; a plain post gets the whole page.
    """
    try:
        detail = get_invite_detail(token=token)
    except ReviewLinkInvalidError:
        return render(request, PAGE_TEMPLATE, {"state": "invalid"})
    if request.method == "GET":
        return _render(request, detail=detail)
    form = ReviewForm(request.POST)
    line_id = form.data.get("line", "")
    if form.is_valid():
        try:
            submitted = submit_review(
                invite=detail.invite,
                order_line_id=form.cleaned_data["line"],
                rating=form.cleaned_data["rating"],
                title=form.cleaned_data["title"],
                body=form.cleaned_data["body"],
                author_name=form.cleaned_data["author_name"],
            )
        except BusinessError as exc:
            form.add_error(None, exc)
        else:
            detail = get_invite_detail(token=token)
            response = _render(request, detail=detail, line_id=submitted.order_line_id)
            track(
                response,
                Event.REVIEW_SUBMITTED,
                rating=submitted.rating,
                sku=submitted.order_line.sku,
            )
            return response
    return _render(request, detail=detail, line_id=line_id, form=form)


@require_http_methods(["GET", "POST"])
@never_cache
def review_stop(request: HttpRequest, token: str) -> HttpResponse:
    """Ask, then stop inviting the order's address to write reviews.

    The question is a GET and the answer a POST, because mail scanners open the
    links in an email.
    """
    try:
        detail = get_invite_detail(token=token)
    except ReviewLinkInvalidError:
        return render(request, PAGE_TEMPLATE, {"state": "invalid"})
    if request.method == "GET":
        return render(request, PAGE_TEMPLATE, {"state": "stop", "detail": detail})
    opt_out_of_review_invites(email=detail.order.email)
    return render(request, PAGE_TEMPLATE, {"state": "stopped", "detail": detail})


def _render(
    request: HttpRequest,
    *,
    detail: InviteDetail,
    line_id: int | str = "",
    form: ReviewForm | None = None,
) -> HttpResponse:
    """Render the review page, or for htmx only the card of the posted piece."""
    posted = next(
        (item for item in detail.lines if str(item.line.pk) == str(line_id)), None
    )
    entries = [
        {"item": item, "form": form if item is posted else None}
        for item in detail.lines
    ]
    entry = {"item": posted, "form": form} if posted is not None else None
    return render_page(
        request,
        PAGE_TEMPLATE,
        {
            "state": "form",
            "detail": detail,
            "entries": entries,
            "entry": entry,
            "ratings": RATINGS,
        },
        partial="line",
    )
