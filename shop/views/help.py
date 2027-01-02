from datetime import datetime
from html import unescape
from typing import Any

from django.http import HttpRequest, HttpResponse
from django.shortcuts import render
from django.utils.html import strip_tags
from django.views.decorators.http import require_http_methods

from common.htmx import render_page
from common.turnstile import human_required
from orders.services import receive_withdrawal
from shipping.selectors import read_rate_table
from shipping.session import get_visitor_country
from shop import markup
from shop.copy.help import HELP_PAGES, QUESTIONS
from shop.delivery_guide import get_delivery_guide, get_rates_sentence
from shop.forms import WithdrawalForm
from shop.journal import get_named_story
from shop.templatetags.shop import help_text

FORM = "form"
REVIEW = "review"
DONE = "done"
CONFIRM = "confirm"
EDIT = "edit"


def render_help(
    request: HttpRequest, page: str, *, partial: str = "", **context: Any
) -> HttpResponse:
    """Render one of HELP_PAGES, with links to the others at its end.

    A page with a search_title has that as its title for search engines, and its title
    as headline and link text.

    Args:
        partial: The partialdef that htmx gets, on a page that has one.
    """
    details = next(item for item in HELP_PAGES if item["page"] == page)
    template = f"shop/pages/{page}.html"
    values = {**details, "help_pages": HELP_PAGES, **context}
    if not partial:
        return render(request, template, values)
    return render_page(request, template, values, partial=partial)


def delivery(request: HttpRequest) -> HttpResponse:
    """Render the delivery page: price and dates for a country and a weight.

    ?country= and ?weight= carry the choice; without them it is the visitor's country
    and the lightest parcel. htmx receives the "guide" fragment, which is everything
    that depends on the choice.
    """
    rates = read_rate_table()
    guide = get_delivery_guide(
        country=request.GET.get("country") or get_visitor_country(request),
        weight=request.GET.get("weight", ""),
        rates=rates,
    )
    half = (len(guide.rows) + 1) // 2
    return render_help(
        request,
        "delivery",
        partial="guide",
        guide=guide,
        halves=[guide.rows[:half], guide.rows[half:]],
        rates_sentence=get_rates_sentence(rates=rates),
    )


@require_http_methods(["GET", "POST"])
@human_required
def returns(request: HttpRequest) -> HttpResponse:
    """Render the returns page, or take a step of the withdrawal form on it.

    A valid form is shown back first, and only its confirmation withdraws. ?order=
    fills in the order number, and a signed-in customer's email address is filled in
    too. htmx receives the "withdrawal" fragment.
    """
    step = FORM
    received_at: datetime | None = None
    action = request.POST.get("step", "")
    if request.method == "POST":
        form = WithdrawalForm(request.POST)
        if form.is_valid() and action != EDIT:
            step = REVIEW
            if action == CONFIRM:
                received_at = receive_withdrawal(**form.cleaned_data)
                step = DONE
    else:
        form = WithdrawalForm(
            initial={
                "order_number": request.GET.get("order", "")[:32],
                "email": getattr(request.user, "email", ""),
            }
        )
    return render_help(
        request,
        "returns",
        partial="withdrawal",
        form=form,
        step=step,
        is_editing=action == EDIT,
        received_at=received_at,
    )


def questions(request: HttpRequest) -> HttpResponse:
    """Render the questions and answers page.

    {rates} in an answer stands for what a parcel costs, and an answer loses its link
    to a Journal story that is not public.
    """
    rates = get_rates_sentence(rates=read_rate_table())
    groups = [
        {
            **group,
            "questions": [
                _find_post(item)
                | {"answer": item["answer"].replace("{rates}", rates).strip()}
                for item in group["questions"]
            ],
        }
        for group in QUESTIONS
    ]
    data = markup.questions_data(
        questions=[
            (item["question"], unescape(strip_tags(help_text(item["answer"]))))
            for group in groups
            for item in group["questions"]
        ]
    )
    return render_help(request, "questions", groups=groups, structured_data=data)


def _find_post(item: dict[str, Any]) -> dict[str, Any]:
    """Return an item of QUESTIONS with the public story that it names by address."""
    if "post" not in item:
        return item
    return {**item, "post": get_named_story(slug=item["post"])}
