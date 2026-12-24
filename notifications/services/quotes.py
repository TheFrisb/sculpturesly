from common.countries import country_name
from notifications.discord import ORANGE
from notifications.services.base import admin_url, send_embed, when_on
from quotes.models import Quote


@when_on
def notify_quote_requested(*, quote: Quote) -> None:
    """Notify Discord that a buyer waits for a delivery price.

    Never includes the buyer's email, postcode, company or note.
    """
    lines = quote.lines.select_related("variant__product")
    send_embed(
        title=f"Delivery price wanted: {quote}",
        color=ORANGE,
        description="\n".join(
            f"{line.quantity} × {line.variant.product.name} ({line.variant.sku})"
            for line in lines
        ),
        fields={
            "Country": country_name(quote.country),
            "Promised for": f"{quote.due_on:%A} {quote.due_on.day} {quote.due_on:%B}",
        },
        url=admin_url("admin:quotes_quote_change", quote.pk),
    )
