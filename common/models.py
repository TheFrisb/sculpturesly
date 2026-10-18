import uuid
from pathlib import Path

from django.db import models
from imagekit.models import ImageSpecField, ProcessedImageField
from imagekit.processors import ResizeToFill, ResizeToFit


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


class ImageModel(TimestampedModel, SortableModel):
    image = ProcessedImageField(
        upload_to=image_upload_to,
        processors=[ResizeToFit(2048, 2048, upscale=False)],
        options={"quality": 90},
    )
    alt = models.CharField(max_length=255, blank=True)
    thumbnail = ImageSpecField(
        source="image",
        processors=[ResizeToFill(320, 320)],
        format="WEBP",
        options={"quality": 80},
    )
    medium = ImageSpecField(
        source="image",
        processors=[ResizeToFit(800, 800, upscale=False)],
        format="WEBP",
        options={"quality": 85},
    )
    large = ImageSpecField(
        source="image",
        processors=[ResizeToFit(1600, 1600, upscale=False)],
        format="WEBP",
        options={"quality": 85},
    )

    class Meta:
        abstract = True
        ordering = ["sortable_order", "pk"]
