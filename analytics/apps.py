from django.apps import AppConfig
from django.core.checks import register


class AnalyticsConfig(AppConfig):
    name = "analytics"

    def ready(self) -> None:
        from analytics.checks import check_posthog_token

        register(check_posthog_token)
