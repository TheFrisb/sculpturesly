from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from PIL import Image, ImageOps


class ResizeProvider:
    """Stand-in for development without a GPU: a plain resize that adds no detail.

    It refuses to load unless DEBUG is on.
    """

    name = "resize"

    def __init__(self) -> None:
        if not settings.DEBUG:
            raise ImproperlyConfigured(
                "ResizeProvider only stretches photos; it only runs with DEBUG on."
            )

    def upscale(self, *, image: Image.Image, long_edge: int) -> Image.Image:
        """Return the photo resized to long_edge with a Lanczos filter."""
        return ImageOps.contain(image, (long_edge, long_edge), Image.Resampling.LANCZOS)
