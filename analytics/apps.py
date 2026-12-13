from django.apps import AppConfig
from django.core.checks import register


class AnalyticsConfig(AppConfig):
    name = "analytics"

    def ready(self) -> None:
        from analytics.checks import (
            check_meta_pixel,
            check_pinterest_tag,
            check_posthog_token,
            check_tiktok_pixel,
        )

        register(check_posthog_token)
        register(check_meta_pixel)
        register(check_tiktok_pixel)
        register(check_pinterest_tag)
