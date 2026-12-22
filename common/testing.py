from io import BytesIO

from django.test import override_settings
from PIL import Image

FRAGMENT = {"HX-Request-Type": "partial"}

page_settings = override_settings(
    STORAGES={
        "default": {"BACKEND": "django.core.files.storage.InMemoryStorage"},
        "staticfiles": {
            "BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"
        },
    },
    TURNSTILE_SITE_KEY="",
)


def png(*, size: tuple[int, int] = (8, 10)) -> bytes:
    """Return a plain PNG image."""
    content = BytesIO()
    Image.new("RGB", size, "gray").save(content, "PNG")
    return content.getvalue()
