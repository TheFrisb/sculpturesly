from typing import Any, NamedTuple

from django import forms

from catalog.models import ProductVariant
from common.countries import COUNTRIES
from content.models import PairVote, PiecePair
from reviews.models import MAX_RATING

MAX_QUANTITY = 999


class ContactTopic(NamedTuple):
    """What a contact message is about, as its card on the contact page shows it."""

    key: str
    label: str
    hint: str
    icon: str


OTHER_TOPIC = "other"
STORY_TOPIC = "story"
CONTACT_TOPICS = (
    ContactTopic(
        "order", "An order I placed", "Status, a change, an invoice", "receipt"
    ),
    ContactTopic(
        "piece", "A piece I'm considering", "Size, material, availability", "search"
    ),
    ContactTopic(
        "delivery", "A delivery or a return", "Tracking, damage, sending back", "truck"
    ),
    ContactTopic(
        STORY_TOPIC,
        "A story in the Journal",
        "A mistake, a source, a question",
        "menu",
    ),
    ContactTopic(
        OTHER_TOPIC, "Something else", "Anything that fits none of these", "mail"
    ),
)
CONTACT_SUBJECTS = tuple((topic.key, topic.label) for topic in CONTACT_TOPICS)


class PairVoteForm(forms.Form):
    """What a visitor chose of a pair on the home page."""

    pair = forms.ModelChoiceField(queryset=PiecePair.objects.all())
    choice = forms.ChoiceField(choices=PairVote.Choice.choices)
    round = forms.UUIDField()


class AddToCartForm(forms.Form):
    """Variant id and optional quantity to add to the cart.

    The variant is loaded with its product and product type, as add_to_cart expects.
    """

    variant = forms.ModelChoiceField(
        queryset=ProductVariant.objects.select_related("product__product_type")
    )
    quantity = forms.IntegerField(min_value=1, max_value=MAX_QUANTITY, required=False)

    def clean_quantity(self) -> int:
        """Default a missing quantity to 1."""
        return self.cleaned_data["quantity"] or 1


class RestoreLineForm(AddToCartForm):
    """A removed line to put back, and when it was first added."""

    added_at = forms.DateTimeField()


class CartLineQuantityForm(forms.Form):
    """Absolute quantity of a cart line; 0 removes the line."""

    quantity = forms.IntegerField(min_value=0, max_value=MAX_QUANTITY)


class CartCountryForm(forms.Form):
    """Country picked in the cart."""

    country = forms.ChoiceField(choices=list(COUNTRIES.items()))


class DeliveryCountryForm(CartCountryForm):
    """Country picked on a product page, and the variant whose delivery it prices."""

    variant = forms.IntegerField(min_value=1)


class NewsletterForm(forms.Form):
    email = forms.EmailField(max_length=254)


class StockAlertForm(forms.Form):
    email = forms.EmailField(max_length=254)
    variant = forms.IntegerField(min_value=1)


class ReviewForm(forms.Form):
    """Review of one order line."""

    line = forms.IntegerField(min_value=1)
    rating = forms.TypedChoiceField(
        choices=[(value, value) for value in range(1, MAX_RATING + 1)],
        coerce=int,
        error_messages={"required": f"Choose a rating from 1 to {MAX_RATING} stars."},
    )
    title = forms.CharField(max_length=120, required=False)
    body = forms.CharField(max_length=2000, required=False)
    author_name = forms.CharField(
        max_length=60, error_messages={"required": "Enter the name to show."}
    )


class WithdrawalForm(forms.Form):
    """A buyer's withdrawal from a contract, from the returns page.

    pieces says what goes back, and is empty for the whole order.
    """

    order_number = forms.CharField(max_length=32)
    name = forms.CharField(max_length=100)
    email = forms.EmailField(max_length=254)
    pieces = forms.CharField(max_length=300, required=False)

    def clean_name(self) -> str:
        """Keep the name on one line."""
        return " ".join(self.cleaned_data["name"].split())

    def clean_pieces(self) -> str:
        """Keep the pieces on one line."""
        return " ".join(self.cleaned_data["pieces"].split())


class ContactForm(forms.Form):
    """Message to the store from the contact page.

    subject is the key of a topic. piece is the variant a product page asked about, and
    story the Journal story that a reader wrote from; one that is unknown is ignored.
    other_subject is the customer's own subject line,
    asked for only when the topic is "Something else" and empty for every other one.
    """

    name = forms.CharField(max_length=255)
    email = forms.EmailField(max_length=254)
    subject = forms.ChoiceField(
        choices=CONTACT_SUBJECTS,
        error_messages={
            "required": "Choose a subject",
            "invalid_choice": "Choose a subject",
        },
    )
    other_subject = forms.CharField(max_length=120, required=False)
    order_number = forms.CharField(max_length=32, required=False)
    piece = forms.IntegerField(min_value=1, required=False)
    story = forms.IntegerField(min_value=1, required=False)
    message = forms.CharField(max_length=5000)

    def clean(self) -> dict[str, Any]:
        """Keep other_subject as one line, and require it for "Something else"."""
        cleaned = super().clean() or self.cleaned_data
        if "other_subject" not in cleaned:
            return cleaned
        typed = " ".join(cleaned["other_subject"].split())
        is_other = cleaned.get("subject") == OTHER_TOPIC
        cleaned["other_subject"] = typed if is_other else ""
        if is_other and not typed:
            self.add_error("other_subject", "Tell us what it is about")
        return cleaned
