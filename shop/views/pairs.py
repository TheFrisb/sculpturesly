from django.http import HttpRequest, HttpResponse, HttpResponseBadRequest
from django.shortcuts import render
from django.views.decorators.http import require_POST

from content.exceptions import PairClosedError
from content.selectors import get_home_pair, get_pair_result
from content.services import record_vote
from shop.forms import PairVoteForm


@require_POST
def choose(request: HttpRequest) -> HttpResponse:
    """Store what a visitor chose of a pair and return the pair with its result.

    The answer is 400 for a pair that left the home page; the page then goes on without
    a result.
    """
    form = PairVoteForm(request.POST)
    if not form.is_valid():
        return HttpResponseBadRequest()
    pair, choice = form.cleaned_data["pair"], form.cleaned_data["choice"]
    shown = get_home_pair(pair=pair)
    if shown is None:
        return HttpResponseBadRequest()
    try:
        record_vote(pair=pair, choice=choice, round_id=form.cleaned_data["round"])
    except PairClosedError:
        return HttpResponseBadRequest()
    context = {"shown": shown, "kept": choice, "result": get_pair_result(pair=pair)}
    return render(request, "shop/partials/pair.html", context)
