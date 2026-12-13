from django import forms

from catalog.models import ProductVariant

MAX_QUANTITY = 999
CONTACT_SUBJECTS = (
    ("order", "An order I placed"),
    ("piece", "A piece I'm considering"),
    ("delivery", "A delivery or a return"),
    ("other", "Something else"),
)


class AddToCartForm(forms.Form):
    """Posted variant id and optional quantity of an add-to-cart request.

    The variant arrives with its product and product type loaded, as add_to_cart
    needs them.
    """

    variant = forms.ModelChoiceField(
        queryset=ProductVariant.objects.select_related("product__product_type")
    )
    quantity = forms.IntegerField(min_value=1, max_value=MAX_QUANTITY, required=False)

    def clean_quantity(self) -> int:
        """Default a missing quantity to 1."""
        return self.cleaned_data["quantity"] or 1


class CartLineQuantityForm(forms.Form):
    """Posted absolute quantity of a cart line; 0 removes the line."""

    quantity = forms.IntegerField(min_value=0, max_value=MAX_QUANTITY)


class NewsletterForm(forms.Form):
    """Address posted from a newsletter sign-up form."""

    email = forms.EmailField(max_length=254)


class StockAlertForm(forms.Form):
    """Address and sold-out variant posted from a product page's alert form."""

    email = forms.EmailField(max_length=254)
    variant = forms.IntegerField(min_value=1)


class ReviewForm(forms.Form):
    """One piece's review posted from the review page."""

    line = forms.IntegerField(min_value=1)
    rating = forms.TypedChoiceField(
        choices=[(value, value) for value in range(1, 6)],
        coerce=int,
        error_messages={"required": "Choose a rating from 1 to 5 stars."},
    )
    title = forms.CharField(max_length=120, required=False)
    body = forms.CharField(max_length=2000, required=False)
    author_name = forms.CharField(
        max_length=60, error_messages={"required": "Enter the name to show."}
    )


class ContactForm(forms.Form):
    """Message posted from the contact page."""

    name = forms.CharField(max_length=255)
    email = forms.EmailField(max_length=254)
    subject = forms.ChoiceField(choices=CONTACT_SUBJECTS)
    order_number = forms.CharField(max_length=32, required=False)
    message = forms.CharField(max_length=5000)
