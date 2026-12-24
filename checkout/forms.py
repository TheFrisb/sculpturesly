from typing import Any

from django import forms

from accounts.models import Address, User
from cart.models import Cart
from catalog.models import ProductVariant
from common.countries import COUNTRIES, EU_COUNTRIES
from common.vat import clean_vat_number

ADDRESS_FIELDS = {
    "first_name": "first_name",
    "last_name": "last_name",
    "address": "street_address_1",
    "postcode": "postal_code",
    "city": "city",
    "country": "country",
}
OPTIONAL_ADDRESS_FIELDS = {"address_2": "street_address_2"}
COMPANY_FIELDS = ("company", "vat_number")
COUNTRY_CHOICES = list(COUNTRIES.items())
UNTOKENED_ERROR = (
    "We couldn't read your payment details. Nothing has been charged. "
    "Reload the page and try again."
)


class CheckoutForm(forms.Form):
    """Contact details, addresses and optional note of a checkout.

    The billing fields are required only when billing_same is not ticked, and the
    company's name only when for_company is; the company belongs to the billing
    address, which is the delivery address when they are the same. When the
    payment form is on the page, confirmation_token is the token it gave the browser
    and payment_amount the total shown beside the pay button, in minor units.

    Args:
        takes_payment: The payment form is on the page, so the amount is required,
            and the token too unless there is nothing to pay.
    """

    email = forms.EmailField(max_length=254)
    shipping_country = forms.ChoiceField(choices=COUNTRY_CHOICES)
    shipping_first_name = forms.CharField(max_length=255)
    shipping_last_name = forms.CharField(max_length=255)
    shipping_address = forms.CharField(max_length=255)
    shipping_address_2 = forms.CharField(max_length=255, required=False)
    shipping_postcode = forms.CharField(max_length=20)
    shipping_city = forms.CharField(max_length=255)
    phone = forms.CharField(max_length=32)
    billing_same = forms.BooleanField(required=False)
    billing_country = forms.ChoiceField(choices=COUNTRY_CHOICES, required=False)
    billing_first_name = forms.CharField(max_length=255, required=False)
    billing_last_name = forms.CharField(max_length=255, required=False)
    billing_address = forms.CharField(max_length=255, required=False)
    billing_address_2 = forms.CharField(max_length=255, required=False)
    billing_postcode = forms.CharField(max_length=20, required=False)
    billing_city = forms.CharField(max_length=255, required=False)
    for_company = forms.BooleanField(required=False)
    company = forms.CharField(max_length=255, required=False)
    vat_number = forms.CharField(max_length=20, required=False)
    customer_note = forms.CharField(max_length=500, required=False)
    wants_news = forms.BooleanField(required=False)
    confirmation_token = forms.CharField(max_length=255, required=False)
    payment_amount = forms.IntegerField(min_value=0, required=False)

    def __init__(self, *args: Any, takes_payment: bool = False, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.takes_payment = takes_payment

    def clean(self) -> dict[str, Any]:
        """Require the billing fields, the company and the payment details when due.

        Missing or unreadable payment details are reported on confirmation_token.
        """
        data = super().clean() or {}
        amount = data.get("payment_amount")
        if self.takes_payment and (
            amount is None or (amount and not data.get("confirmation_token"))
        ):
            self.add_error(
                "confirmation_token",
                forms.ValidationError(UNTOKENED_ERROR, code="untokened"),
            )
        if not data.get("billing_same"):
            for name in ADDRESS_FIELDS:
                field = f"billing_{name}"
                if field not in self.errors and not data.get(field):
                    self.add_error(field, self.fields[field].error_messages["required"])
        return _clean_company(self, data)

    def clean_vat_number(self) -> str:
        """Return the VAT number as it is stored, if the order is for a company."""
        return _company_vat_number(self)

    def delivery_address(self) -> Address:
        """Return the posted delivery address, unsaved, with the phone number."""
        return self._address(
            section="shipping", is_billing=self.cleaned_data["billing_same"]
        )

    def invoice_address(self) -> Address | None:
        """Return the posted billing address, unsaved; None when same as delivery."""
        if self.cleaned_data["billing_same"]:
            return None
        return self._address(section="billing", is_billing=True)

    def _address(self, *, section: str, is_billing: bool) -> Address:
        """Build an unsaved Address from one section's cleaned fields.

        Args:
            is_billing: The order is billed to this address, so it names the company.
        """
        names = COMPANY_FIELDS if is_billing else ()
        return Address(
            phone=self.cleaned_data["phone"],
            **{name: self.cleaned_data[name] for name in names},
            **{
                attribute: self.cleaned_data[f"{section}_{name}"]
                for name, attribute in (
                    ADDRESS_FIELDS | OPTIONAL_ADDRESS_FIELDS
                ).items()
            },
        )


class DiscountForm(forms.Form):
    """Discount code for the cart; an empty one removes the current code."""

    discount_code = forms.CharField(required=False)


class OrderAccountForm(forms.Form):
    """Password for creating an account from a guest order."""

    password = forms.CharField(strip=False, max_length=4096)


def initial_details(*, cart: Cart | None, user: User | None) -> dict[str, Any]:
    """Return the checkout form's initial data.

    The cart's stored email, addresses and note take precedence over the signed-in
    user's email and default delivery address.
    """
    shipping = cart.shipping_address if cart else None
    billing = cart.billing_address if cart else None
    email = cart.email if cart else ""
    if user is not None:
        email = email or user.email
        shipping = (
            shipping
            or Address.objects.filter(user=user, is_default_shipping=True).first()
        )
    initial: dict[str, Any] = {
        "email": email,
        "billing_same": billing is None,
        "customer_note": cart.customer_note if cart else "",
    }
    for section, address in (("shipping", shipping), ("billing", billing)):
        if address is not None:
            initial.update(
                {
                    f"{section}_{name}": getattr(address, attribute)
                    for name, attribute in (
                        ADDRESS_FIELDS | OPTIONAL_ADDRESS_FIELDS
                    ).items()
                }
            )
    if shipping is not None:
        initial["phone"] = shipping.phone
    billed = billing or shipping
    if billed is not None and billed.company:
        initial["for_company"] = True
        initial |= {name: getattr(billed, name) for name in COMPANY_FIELDS}
    return initial


class QuoteRequestForm(forms.Form):
    """What a delivery price depends on, and the address the price is sent to."""

    country = forms.ChoiceField(
        choices=list(EU_COUNTRIES.items()),
        error_messages={
            "required": "Choose your country",
            "invalid_choice": "We deliver within the European Union only",
        },
    )
    postal_code = forms.CharField(max_length=20)
    email = forms.EmailField(max_length=254)
    for_company = forms.BooleanField(required=False)
    company = forms.CharField(max_length=255, required=False)
    vat_number = forms.CharField(max_length=20, required=False)
    note = forms.CharField(max_length=500, required=False)

    def clean_vat_number(self) -> str:
        """Return the VAT number as it is stored, if the request is for a company."""
        return _company_vat_number(self)

    def clean(self) -> dict[str, Any]:
        """Require the company's name when the request is for one."""
        return _clean_company(self, super().clean() or {})


class QuoteEmailForm(forms.Form):
    """The right address for an open quote."""

    email = forms.EmailField(max_length=254)


class QuotePieceForm(forms.Form):
    """The variant to ask a delivery price for."""

    variant = forms.ModelChoiceField(
        queryset=ProductVariant.objects.select_related("product__product_type")
    )


def _company_vat_number(form: forms.Form) -> str:
    if not form.cleaned_data.get("for_company"):
        return ""
    return clean_vat_number(form.cleaned_data["vat_number"])


def _clean_company(form: forms.Form, data: dict[str, Any]) -> dict[str, Any]:
    """Require the company's name when its box is ticked, else empty its fields."""
    if not data.get("for_company"):
        return data | dict.fromkeys(COMPANY_FIELDS, "")
    if not data.get("company") and "company" not in form.errors:
        form.add_error("company", "Enter the company's name")
    return data
