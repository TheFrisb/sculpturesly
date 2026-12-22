from typing import Any

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.core.management.base import BaseCommand, CommandError

from payments.providers.base import PaymentProviderError
from payments.selectors import get_payment_method_check

SETTINGS_URL = "https://dashboard.stripe.com/settings/payment_methods"


class Command(BaseCommand):
    help = (
        "Check that the payment page offers card, Apple Pay and Google Pay, and no "
        "method whose money arrives days later."
    )

    def handle(self, *args: Any, **options: Any) -> None:
        try:
            check = get_payment_method_check()
        except (ImportError, ImproperlyConfigured) as exc:
            raise CommandError(
                f"Cannot load {settings.PAYMENT_PROVIDER}: {exc}"
            ) from exc
        except PaymentProviderError as exc:
            raise CommandError(f"The payment provider refused: {exc}") from exc
        self.stdout.write(f"Offered: {', '.join(check.offered) or 'nothing'}")
        problems = []
        if check.missing:
            problems.append(
                f"Switch on {', '.join(check.missing)}: the checkout, help and legal "
                "pages promise card, Apple Pay and Google Pay."
            )
        if check.delayed:
            problems.append(
                f"Switch off {', '.join(check.delayed)}: the money arrives days later, "
                "and until then the order holds its stock unpaid."
            )
        if problems:
            raise CommandError(" ".join([*problems, f"Settings: {SETTINGS_URL}"]))
        self.stdout.write(self.style.SUCCESS("The payment methods are ready."))
