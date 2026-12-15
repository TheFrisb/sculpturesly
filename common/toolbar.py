from debug_toolbar.middleware import show_toolbar as is_toolbar_allowed
from django.conf import settings
from django.http import HttpRequest


def show_toolbar(request: HttpRequest) -> bool:
    """Return whether to show the debug toolbar: local requests, except for media.

    Media is excluded because the profiling panel fails on overlapping requests.
    """
    if request.path.startswith(settings.MEDIA_URL):
        return False
    return is_toolbar_allowed(request)
