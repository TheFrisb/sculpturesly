from collections.abc import Sequence

from django.http import HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404
from django.urls import reverse
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from accounts.forms import AddressForm
from accounts.models import Address
from accounts.services import delete_address, save_address
from accounts.views.base import account_context, account_required, list_saved_addresses
from common.countries import COUNTRIES
from common.htmx import redirect_page, render_page


@require_GET
@account_required
def addresses(request: HttpRequest) -> HttpResponse:
    """Render the address book, opened on the default address or an empty form."""
    saved = list(list_saved_addresses(user=request.user))
    address = saved[0] if saved else Address(user=request.user)
    return _address_form(request, address=address, listed=saved)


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
def address_remove(request: HttpRequest, pk: int) -> HttpResponse:
    """Delete one of the visitor's addresses; another takes over its defaults.

    An address that is gone already changes nothing, so a repeated request is
    harmless.
    """
    address = Address.objects.filter(pk=pk, user=request.user).first()
    if address is not None:
        delete_address(address=address)
    return redirect_page(request, "accounts:addresses")


def _address_form(
    request: HttpRequest, *, address: Address, listed: Sequence[Address] | None = None
) -> HttpResponse:
    """Render the address form, or save the posted address and show it as saved.

    Args:
        listed: The visitor's saved addresses; None to read them here.
    """
    is_new = address.pk is None
    form = AddressForm(request.POST or None, instance=address)
    if form.is_valid():
        saved = save_address(address=form.save(commit=False))
        return redirect_page(
            request, f"{reverse('accounts:address-edit', args=[saved.pk])}?saved=1"
        )
    context = {
        **account_context(request, section="addresses"),
        "form": form,
        "address": address,
        "addresses": (
            list_saved_addresses(user=request.user) if listed is None else listed
        ),
        "is_new": is_new,
        "saved": "saved" in request.GET,
        "action": reverse("accounts:address-add")
        if is_new
        else reverse("accounts:address-edit", args=[address.pk]),
        "countries": COUNTRIES.items(),
    }
    return render_page(
        request, "accounts/pages/addresses.html", context, partial="form"
    )
