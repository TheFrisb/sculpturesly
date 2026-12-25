import uuid
from pathlib import Path

from django.db import models
from imagekit.models import ImageSpecField, ProcessedImageField
from imagekit.processors import ResizeToFill, ResizeToFit, Transpose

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
    """Return a unique upload path under the model's folder, keeping the file suffix."""
    meta = instance._meta
    suffix = Path(filename).suffix.lower()
    return f"{meta.app_label}/{meta.model_name}/{uuid.uuid4().hex}{suffix}"


def image_field(
    *, size: int = 2048, blank: bool = False, db_default: str | None = None
) -> ProcessedImageField:
    """Return an image field that shrinks uploads to fit a square of size pixels.

    A photo that a phone stored lying on its side is turned upright.

    Args:
        size: Maximum width and height in pixels; smaller images are not enlarged.
        db_default: Database default, needed when adding the field to a table that
            the previous release still writes to.
    """
    extra = {} if db_default is None else {"db_default": db_default}
    return ProcessedImageField(
        upload_to=image_upload_to,
        processors=[Transpose(), ResizeToFit(size, size, upscale=False)],
        options={"quality": 90},
        blank=blank,
        **extra,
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
