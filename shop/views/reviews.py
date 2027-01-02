from dataclasses import replace

from django.http import HttpRequest, HttpResponse
from django.shortcuts import render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods

from common.exceptions import BusinessError
from common.htmx import redirect_page, render_page
from reviews.exceptions import ReviewLinkInvalidError
from reviews.models import MAX_RATING
from reviews.selectors import InviteDetail, get_invite, get_invite_detail
from reviews.services import opt_out_of_review_invites, submit_review
from shop.forms import ReviewForm

PAGE_TEMPLATE = "shop/pages/review.html"
RATINGS = range(MAX_RATING, 0, -1)


@require_http_methods(["GET", "POST"])
@never_cache
def review(request: HttpRequest, token: str) -> HttpResponse:
    """Render the review forms of an invited order, or submit one review on POST.

    htmx receives the posted line's card, with status 200 even when the review is
    refused; a plain post receives the whole page. A post is sent back to the page when
    the link or the posted line is no longer valid. A GET for an order that no longer
    takes reviews renders the closed state.
    """
    try:
        detail = get_invite_detail(token=token)
    except ReviewLinkInvalidError:
        if request.method == "POST":
            return redirect_page(request, "shop:review", token)
        return render(request, PAGE_TEMPLATE, {"state": "invalid"})
    if request.method == "GET":
        if not detail.is_open:
            return render(request, PAGE_TEMPLATE, {"state": "closed"})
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
            lines = tuple(
                replace(item, review=submitted)
                if item.line.pk == submitted.order_line_id
                else item
                for item in detail.lines
            )
            detail = replace(detail, lines=lines)
            return _render(request, detail=detail, line_id=submitted.order_line_id)
    return _render(request, detail=detail, line_id=line_id, form=form)


@require_http_methods(["GET", "POST"])
@never_cache
def review_stop(request: HttpRequest, token: str) -> HttpResponse:
    """Render the opt-out page, or stop review invites to the order's email on POST.

    A GET changes nothing because mail scanners open links.
    """
    try:
        invite = get_invite(token=token)
    except ReviewLinkInvalidError:
        return render(request, PAGE_TEMPLATE, {"state": "invalid"})
    if request.method == "GET":
        return render(request, PAGE_TEMPLATE, {"state": "stop", "invite": invite})
    opt_out_of_review_invites(email=invite.order.email)
    return render(request, PAGE_TEMPLATE, {"state": "stopped"})


def _render(
    request: HttpRequest,
    *,
    detail: InviteDetail,
    line_id: int | str = "",
    form: ReviewForm | None = None,
) -> HttpResponse:
    """Render the review page, or the posted line's card for htmx."""
    posted = next(
        (item for item in detail.lines if str(item.line.pk) == str(line_id)), None
    )
    if request.method == "POST" and posted is None:
        return redirect_page(request, "shop:review", detail.invite.token)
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
