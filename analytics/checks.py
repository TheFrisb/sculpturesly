from typing import Any

from django.conf import settings
from django.core.checks import CheckMessage, Error


def check_posthog_token(**kwargs: Any) -> list[CheckMessage]:
    """Refuse to start with PostHog switched on and no project token to send to."""
    if settings.POSTHOG_ENABLED and not settings.POSTHOG_PROJECT_TOKEN:
        return [
            Error(
                "POSTHOG_ENABLED is on but POSTHOG_PROJECT_TOKEN is empty.",
                hint="Set POSTHOG_PROJECT_TOKEN, or turn POSTHOG_ENABLED off.",
                id="analytics.E001",
            )
        ]
    return []


def check_meta_pixel(**kwargs: Any) -> list[CheckMessage]:
    """Refuse to start with the Meta pixel switched on and its id or token missing."""
    if settings.META_PIXEL_ENABLED and not (
        settings.META_PIXEL_ID and settings.META_ACCESS_TOKEN
    ):
        return [
            Error(
                "META_PIXEL_ENABLED is on but META_PIXEL_ID or META_ACCESS_TOKEN "
                "is empty.",
                hint="Set both, or turn META_PIXEL_ENABLED off.",
                id="analytics.E002",
            )
        ]
    return []


def check_tiktok_pixel(**kwargs: Any) -> list[CheckMessage]:
    """Refuse to start with the TikTok pixel switched on and its id or token missing."""
    if settings.TIKTOK_PIXEL_ENABLED and not (
        settings.TIKTOK_PIXEL_ID and settings.TIKTOK_ACCESS_TOKEN
    ):
        return [
            Error(
                "TIKTOK_PIXEL_ENABLED is on but TIKTOK_PIXEL_ID or "
                "TIKTOK_ACCESS_TOKEN is empty.",
                hint="Set both, or turn TIKTOK_PIXEL_ENABLED off.",
                id="analytics.E003",
            )
        ]
    return []


def check_pinterest_tag(**kwargs: Any) -> list[CheckMessage]:
    """Refuse to start with the Pinterest tag switched on and a setting missing."""
    if settings.PINTEREST_TAG_ENABLED and not (
        settings.PINTEREST_TAG_ID
        and settings.PINTEREST_AD_ACCOUNT_ID
        and settings.PINTEREST_ACCESS_TOKEN
    ):
        return [
            Error(
                "PINTEREST_TAG_ENABLED is on but PINTEREST_TAG_ID, "
                "PINTEREST_AD_ACCOUNT_ID or PINTEREST_ACCESS_TOKEN is empty.",
                hint="Set all three, or turn PINTEREST_TAG_ENABLED off.",
                id="analytics.E004",
            )
        ]
    return []
