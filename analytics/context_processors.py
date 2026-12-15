from typing import Any

from django.conf import settings
from django.http import HttpRequest

from analytics.conversions import platform_names
from analytics.pixels import get_pixel_settings


def analytics(request: HttpRequest) -> dict[str, Any]:
    """Return the template context for PostHog and the ad pixels.

    posthog and pixels are None when disabled, for staff, for a request without a
    user, and on a private page, whose address carries a secret token. PostHog's user
    is the signed-in customer's id, or "" for a guest.
    """
    match = request.resolver_match
    is_private_page = match is not None and "token" in match.kwargs
    user = getattr(request, "user", None)
    is_counted = user is not None and not user.is_staff
    posthog = None
    if settings.POSTHOG_ENABLED and not is_private_page and is_counted:
        posthog = {
            "token": settings.POSTHOG_PROJECT_TOKEN,
            "api_host": settings.POSTHOG_HOST,
            "ui_host": settings.POSTHOG_UI_HOST,
            "user": str(user.pk) if user.is_authenticated else "",
        }
    pixels = None if is_private_page else get_pixel_settings(request)
    return {
        "is_private_page": is_private_page,
        "posthog": posthog,
        "pixels": pixels,
        "ad_platforms": platform_names() if pixels else "",
    }
