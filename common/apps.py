from django.apps import AppConfig
from django.core.checks import register


class CommonConfig(AppConfig):
    name = "common"

    def ready(self) -> None:
        from common.checks import check_turnstile_keys

        register(check_turnstile_keys)
