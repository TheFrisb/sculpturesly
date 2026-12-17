from django.apps import AppConfig
from django.core.checks import Tags, register


class PaymentsConfig(AppConfig):
    name = "payments"

    def ready(self) -> None:
        from payments.checks import check_payment_provider, check_stripe_keys

        register(check_payment_provider, Tags.security, deploy=True)
        register(check_stripe_keys, Tags.security, deploy=True)
