from django import forms

from catalog.models import ProductVariant

MAX_QUANTITY = 999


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
