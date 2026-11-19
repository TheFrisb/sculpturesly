from django.http import HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.views.decorators.http import require_http_methods, require_POST

from accounts.forms import AddressDefaultForm, AddressForm
from accounts.models import Address
from accounts.services import delete_address, save_address, set_default_address
from accounts.views.base import account_context, account_required
from accounts.views.details import render_details
from common.countries import COUNTRIES
from common.htmx import redirect_page, render_page, wants_fragment


@require_http_methods(["GET", "POST"])
@account_required
def address_add(request: HttpRequest) -> HttpResponse:
    """Render the address form empty, and save the address it posts."""
    return _address_form(request, address=Address(user=request.user))


@require_http_methods(["GET", "POST"])
@account_required
def address_edit(request: HttpRequest, pk: int) -> HttpResponse:
    """Render the address form for one of the visitor's addresses, and save it.

    Raises:
        Http404: when the visitor has no address with that id.
    """
    address = get_object_or_404(Address, pk=pk, user=request.user)
    return _address_form(request, address=address)


@require_POST
@account_required
def address_default(request: HttpRequest, pk: int) -> HttpResponse:
    """Make one of the visitor's addresses their default for delivery or billing.

    Raises:
        Http404: when the visitor has no address with that id.
    """
    address = get_object_or_404(Address, pk=pk, user=request.user)
    form = AddressDefaultForm(request.POST)
    if form.is_valid():
        use = form.cleaned_data["use"]
        set_default_address(
            address=address, shipping=use == "delivery", billing=use == "billing"
        )
    return _answer_list(request)


@require_POST
@account_required
def address_remove(request: HttpRequest, pk: int) -> HttpResponse:
    """Delete one of the visitor's addresses; another takes over its defaults.

    An address that is gone already changes nothing, so a repeated request is
    harmless.
    """
    address = Address.objects.filter(pk=pk, user=request.user).first()
    if address is not None:
        delete_address(address=address)
    return _answer_list(request)


def _address_form(request: HttpRequest, *, address: Address) -> HttpResponse:
    """Render the address form, or save the posted address and go back to the list."""
    form = AddressForm(request.POST or None, instance=address)
    if form.is_valid():
        save_address(address=form.save(commit=False))
        return redirect_page(request, f"{reverse('accounts:details')}#addresses")
    context = {
        **account_context(request, section="details"),
        "form": form,
        "is_new": address.pk is None,
        "countries": COUNTRIES.items(),
    }
    return render_page(
        request, "accounts/pages/address_form.html", context, partial="form"
    )


def _answer_list(request: HttpRequest) -> HttpResponse:
    """Answer an address card's action: the list again for htmx, else the page."""
    if not wants_fragment(request):
        return redirect(f"{reverse('accounts:details')}#addresses")
    return render_details(request, row="addresses")
