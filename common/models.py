import uuid
from pathlib import Path

from django.db import models
from imagekit.models import ImageSpecField, ProcessedImageField
from imagekit.processors import ResizeToFill, ResizeToFit

from common.images import Renditions


class TimestampedModel(models.Model):
    created_at = models.DateTimeField(auto_now_add=True)
    last_updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True


class SortableModel(models.Model):
    sortable_order = models.PositiveIntegerField(default=0)

    class Meta:
        abstract = True


def image_upload_to(instance: models.Model, filename: str) -> str:
    meta = instance._meta
    suffix = Path(filename).suffix.lower()
    return f"{meta.app_label}/{meta.model_name}/{uuid.uuid4().hex}{suffix}"


def image_field(*, size: int = 2048, blank: bool = False) -> ProcessedImageField:
    """Return an image field that shrinks an upload to fit size pixels.

    Use for every uploaded photo and pair it with a Renditions attribute, which
    writes the copies the pages serve.

    Args:
        size: Longest side kept, in pixels; smaller uploads are left as they are.
        blank: Whether the image is optional.
    """
    return ProcessedImageField(
        upload_to=image_upload_to,
        processors=[ResizeToFit(size, size, upscale=False)],
        options={"quality": 90},
        blank=blank,
    )


class ImageModel(TimestampedModel, SortableModel):
    image = image_field()
    alt = models.CharField(max_length=255, blank=True)
    thumbnail = ImageSpecField(
        source="image",
        processors=[ResizeToFill(320, 320)],
        format="WEBP",
        options={"quality": 80},
    )
    picture = Renditions(source="image", widths=(400, 800))

    class Meta:
        abstract = True
        ordering = ["sortable_order", "pk"]
