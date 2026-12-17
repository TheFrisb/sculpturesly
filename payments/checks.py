from typing import Any

from django.conf import settings
from django.core.checks import CheckMessage, Error

STRIPE_PROVIDERS = (
    "payments.providers.stripe.StripeProvider",
    "payments.providers.stripe_elements.StripeElementsProvider",
)
ELEMENTS_PROVIDER = "payments.providers.stripe_elements.StripeElementsProvider"
DEV_PROVIDERS = ("payments.providers.dummy.DummyProvider",)
PUBLISHABLE_KEY_PREFIX = "pk_"


def check_payment_provider(**kwargs: Any) -> list[CheckMessage]:
    """Return an error for a development payment provider outside DEBUG."""
    if not settings.DEBUG and settings.PAYMENT_PROVIDER in DEV_PROVIDERS:
        return [
            Error(
                "PAYMENT_PROVIDER is a development provider that takes no money.",
                hint="Set PAYMENT_PROVIDER to one of the Stripe providers.",
                id="payments.E001",
            )
        ]
    return []


def check_stripe_keys(**kwargs: Any) -> list[CheckMessage]:
    """Return an error for each key the configured Stripe provider lacks.

    Both providers need the secret key and the webhook's signing secret, without
    which no payment can be opened and every webhook is refused. The card form
    also needs a publishable key, which starts with pk_.
    """
    if settings.PAYMENT_PROVIDER not in STRIPE_PROVIDERS:
        return []
    errors: list[CheckMessage] = []
    if not settings.STRIPE_SECRET_KEY:
        errors.append(
            Error(
                "PAYMENT_PROVIDER is Stripe but STRIPE_SECRET_KEY is empty.",
                hint="Set STRIPE_SECRET_KEY to the restricted live key.",
                id="payments.E002",
            )
        )
    if not settings.STRIPE_WEBHOOK_SECRET:
        errors.append(
            Error(
                "PAYMENT_PROVIDER is Stripe but STRIPE_WEBHOOK_SECRET is empty, so "
                "every webhook would be refused and no order marked paid.",
                hint="Set STRIPE_WEBHOOK_SECRET to the endpoint's signing secret.",
                id="payments.E003",
            )
        )
    if settings.PAYMENT_PROVIDER == ELEMENTS_PROVIDER and not (
        settings.STRIPE_PUBLISHABLE_KEY.startswith(PUBLISHABLE_KEY_PREFIX)
    ):
        errors.append(
            Error(
                "The card form needs STRIPE_PUBLISHABLE_KEY, a key that starts with "
                "pk_.",
                hint="Set STRIPE_PUBLISHABLE_KEY to the publishable key, never a "
                "secret or restricted one: it is sent to every browser.",
                id="payments.E004",
            )
        )
    return errors
