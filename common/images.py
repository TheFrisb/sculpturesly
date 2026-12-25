from dataclasses import dataclass
from functools import lru_cache
from typing import Any

from django.core.files.storage import default_storage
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
SHADOW_TOLERANCE = 50
SHADOW_SHARE = 0.04
PICTURE_CACHE_SIZE = 4096


@dataclass(frozen=True, slots=True)
class Picture:
    """One image as srcset strings per format, plus the JPEG URL to fall back on.

    While the copies are still to be made the strings are empty and src is the file
    itself.
    """

    avif: str
    webp: str
    jpeg: str
    src: str
    smallest: str

    @property
    def thumbnail(self) -> str:
        """Return the URL of the smallest copy, for a photo beside a name."""
        return self.webp.partition(" ")[0] or self.src


class TrimBackground:
    """Imagekit processor that crops a photo to the piece on its plain background.

    A pixel belongs to the piece when it differs from the top-left pixel by more than
    BACKGROUND_TOLERANCE out of 255; a photo without such a pixel is left whole. Keep
    the class importable from here and free of settings: imagekit names its files after
    the pickled processor.
    """

    def process(self, image: Image.Image) -> Image.Image:
        """Return image cropped to the box around the piece."""
        box = _find_piece(image)
        return image.crop(box) if box else image


@dataclass(frozen=True, slots=True)
class Outline:
    """Where a piece stands in its photo, as shares of the photo's width and height.

    aspect is the width of the piece divided by its height, as the photo shows it.
    """

    left: float
    top: float
    width: float
    height: float
    aspect: float


def get_outline(*, name: str) -> Outline | None:
    """Return the box around the piece in a stored cut-out photo.

    A faint shadow under or beside the piece is left out of it.

    The answer is kept per process by file name, up to PICTURE_CACHE_SIZE of them.

    Args:
        name: Name of the file in storage; a small rendition is enough.

    Returns:
        The outline, or None when the file is missing or shows no piece.
    """
    try:
        return _read_outline(name)
    except OSError:
        return None


def get_aspect(*, name: str) -> float | None:
    """Return the width of a stored photo divided by its height, None if unreadable."""
    size = get_size(name=name)
    return round(size[0] / size[1], 4) if size else None


def get_size(*, name: str) -> tuple[int, int] | None:
    """Return the width and height of a stored photo in pixels.

    The answer is kept per process by file name; None when the file cannot be read.
    """
    try:
        return _read_size(name)
    except OSError:
        return None


@lru_cache(maxsize=PICTURE_CACHE_SIZE)
def _read_size(name: str) -> tuple[int, int]:
    with default_storage.open(name) as file, Image.open(file) as image:
        return image.size


@lru_cache(maxsize=PICTURE_CACHE_SIZE)
def _read_outline(name: str) -> Outline | None:
    with default_storage.open(name) as file, Image.open(file) as image:
        box = _without_shadow(image, _find_piece(image))
        photo_width, photo_height = image.size
    if box is None:
        return None
    left, top, right, bottom = box
    return Outline(
        left=left / photo_width,
        top=top / photo_height,
        width=(right - left) / photo_width,
        height=(bottom - top) / photo_height,
        aspect=(right - left) / (bottom - top),
    )


def _without_shadow(
    image: Image.Image, box: tuple[int, int, int, int] | None
) -> tuple[int, int, int, int] | None:
    """Return box drawn in to the solid piece, at most SHADOW_SHARE on each side.

    A side that would move further belongs to a pale piece and stays where it is.
    """
    solid = _find_piece(image, tolerance=SHADOW_TOLERANCE)
    if box is None or solid is None:
        return box
    limits = (image.width, image.height, image.width, image.height)
    left, top, right, bottom = (
        inner if abs(inner - outer) <= limit * SHADOW_SHARE else outer
        for outer, inner, limit in zip(box, solid, limits, strict=True)
    )
    return left, top, right, bottom


def _find_piece(
    image: Image.Image, *, tolerance: int = BACKGROUND_TOLERANCE
) -> tuple[int, int, int, int] | None:
    """Return the box around what differs from the top-left pixel, or None."""
    plain = image.convert("RGB")
    background = Image.new("RGB", plain.size, plain.getpixel((0, 0)))
    difference = ImageChops.difference(plain, background).convert("L")
    return difference.point(lambda value: 255 if value > tolerance else 0).getbbox()


def generate_renditions(*, instance: models.Model, source: str | None = None) -> None:
    """Generate the renditions of a row's photos that are missing from storage.

    Args:
        instance: Row whose image fields name stored files; it need not be saved.
        source: Name of the one image field to cover; None covers every filled one.

    Raises:
        OSError: when a stored file is missing or is not an image.
    """
    model = type(instance)
    for name in dir(model):
        spec = getattr(model, name, None)
        if (
            isinstance(spec, ImageSpecField)
            and source in (None, spec.source)
            and getattr(instance, spec.source)
        ):
            getattr(instance, name).generate()


class Renditions:
    """Model attribute that keeps AVIF, WebP and JPEG copies of an image field.

    Every format is written at every width when the source is saved; a source smaller
    than a width is never enlarged. The attribute reads as None while the source field
    is empty.

    The URLs depend on the source file's name alone, and imagekit hashes a pickled spec
    for each one, so up to PICTURE_CACHE_SIZE pictures are kept per process by name.

    Args:
        ready: Name of a boolean field that is False while a task still makes the
            copies. Pages show the source file until it is True. Empty for a model
            whose copies are made as it is saved.
    """

    def __init__(
        self, *, source: str, widths: tuple[int, ...], ready: str = ""
    ) -> None:
        self.source = source
        self.widths = widths
        self.ready = ready
        self.name = ""
        self.pictures: dict[str, Picture] = {}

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
        source = getattr(instance, self.source)
        if not source:
            return None
        if self.ready and not getattr(instance, self.ready):
            return Picture(
                avif="", webp="", jpeg="", src=source.url, smallest=source.name
            )
        picture = self.pictures.get(source.name)
        if picture is None:
            picture = Picture(
                avif=self._srcset(instance, "avif"),
                webp=self._srcset(instance, "webp"),
                jpeg=self._srcset(instance, "jpeg"),
                src=self._url(instance, "jpeg", self.widths[len(self.widths) // 2]),
                smallest=self._copy(instance, "webp", min(self.widths)).name,
            )
            if len(self.pictures) >= PICTURE_CACHE_SIZE:
                self.pictures.clear()
            self.pictures[source.name] = picture
        instance.__dict__[self.name] = picture
        return picture

    def _srcset(self, instance: Any, key: str) -> str:
        return ", ".join(
            f"{self._url(instance, key, width)} {width}w" for width in self.widths
        )

    def _url(self, instance: Any, key: str, width: int) -> str:
        return self._copy(instance, key, width).url

    def _copy(self, instance: Any, key: str, width: int) -> Any:
        return getattr(instance, f"{self.name}_{key}_{width}")
