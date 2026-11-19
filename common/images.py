from dataclasses import dataclass
from typing import Any

from django.db import models
from imagekit.models import ImageSpecField
from imagekit.processors import ResizeToFit
from PIL import Image, ImageChops

FORMATS = (
    ("avif", "AVIF", {"quality": 60}),
    ("webp", "WEBP", {"quality": 80}),
    ("jpeg", "JPEG", {"quality": 82}),
)
BACKGROUND_TOLERANCE = 16


@dataclass(frozen=True, slots=True)
class Picture:
    """One image as srcset strings per format, plus the JPEG URL to fall back on."""

    avif: str
    webp: str
    jpeg: str
    src: str


class TrimBackground:
    """Imagekit processor that crops a photo to the piece on its plain background.

    Use in a spec for supplier cut-outs. A pixel belongs to the piece when it differs
    from the top-left pixel by more than BACKGROUND_TOLERANCE out of 255; a photo
    without such a pixel is left whole. Keep the class importable from here and
    free of settings: imagekit names its files after the pickled processor.
    """

    def process(self, image: Image.Image) -> Image.Image:
        """Return image cropped to the box around the piece."""
        plain = image.convert("RGB")
        background = Image.new("RGB", plain.size, plain.getpixel((0, 0)))
        difference = ImageChops.difference(plain, background).convert("L")
        box = difference.point(
            lambda value: 255 if value > BACKGROUND_TOLERANCE else 0
        ).getbbox()
        return image.crop(box) if box else image


class Renditions:
    """Model attribute that keeps AVIF, WebP and JPEG copies of an image field.

    Use as picture = Renditions(source="image", widths=(400, 800)) and render
    instance.picture with common/partials/picture.html. Every format is written at
    every width when the source is saved; a source smaller than a width is never
    enlarged. The attribute reads as None while the source field is empty.
    """

    def __init__(self, *, source: str, widths: tuple[int, ...]) -> None:
        self.source = source
        self.widths = widths
        self.name = ""

    def contribute_to_class(self, cls: type[models.Model], name: str) -> None:
        """Register one imagekit spec per format and width on cls."""
        self.name = name
        for width in self.widths:
            for key, image_format, options in FORMATS:
                ImageSpecField(
                    source=self.source,
                    processors=[ResizeToFit(width=width, upscale=False)],
                    format=image_format,
                    options=options,
                ).contribute_to_class(cls, f"{name}_{key}_{width}")
        setattr(cls, name, self)

    def __get__(self, instance: Any, owner: type | None = None) -> Any:
        if instance is None:
            return self
        if not getattr(instance, self.source):
            return None
        picture = Picture(
            avif=self._srcset(instance, "avif"),
            webp=self._srcset(instance, "webp"),
            jpeg=self._srcset(instance, "jpeg"),
            src=self._url(instance, "jpeg", self.widths[len(self.widths) // 2]),
        )
        instance.__dict__[self.name] = picture
        return picture

    def _srcset(self, instance: Any, key: str) -> str:
        """Return the srcset of every width in one format."""
        return ", ".join(
            f"{self._url(instance, key, width)} {width}w" for width in self.widths
        )

    def _url(self, instance: Any, key: str, width: int) -> str:
        """Return the URL of one rendition."""
        return getattr(instance, f"{self.name}_{key}_{width}").url
