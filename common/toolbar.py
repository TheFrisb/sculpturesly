from debug_toolbar.middleware import show_toolbar as is_toolbar_allowed
from django.conf import settings
from django.http import HttpRequest


def show_toolbar(request: HttpRequest) -> bool:
    """Show the debug toolbar on local requests, except those for media files.

    The profiling panel fails on requests that overlap, as a page's images do.
    """
    if request.path.startswith(settings.MEDIA_URL):
        return False
    return is_toolbar_allowed(request)
