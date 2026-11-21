from django.apps import AppConfig
from django.core.checks import register


class TransferConfig(AppConfig):
    name = "transfer"

    def ready(self) -> None:
        from transfer.checks import check_transfer_settings

        register(check_transfer_settings)
