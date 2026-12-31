import uuid
from collections.abc import Sequence
from functools import reduce
from operator import or_
from pathlib import Path

from django.db import models
from django.db.models import Q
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


class SlugRedirectModel(TimestampedModel):
    """Former slugs of the pages of an app, each redirected to its page.

    A subclass has one nullable foreign key per kind of page, with
    related_name="old_slugs", and the constraints of slug_redirect_constraints.
    common.slugs reads and writes the rows.
    """

    old_slug = models.SlugField(max_length=255)

    class Meta:
        abstract = True

    def __str__(self) -> str:
        return self.old_slug


def slug_redirect_constraints(
    *, prefix: str, targets: Sequence[str]
) -> list[models.BaseConstraint]:
    """Return the constraints of a SlugRedirectModel.

    A row points at exactly one page, and a slug leads to one page of each kind.

    Args:
        prefix: Start of the constraints' names: the app and the model.
        targets: Names of the foreign keys to the pages.
    """
    only_one = [
        Q(**{f"{name}__isnull": name != target for name in targets})
        for target in targets
    ]
    return [
        models.CheckConstraint(
            condition=reduce(or_, only_one), name=f"{prefix}_one_target"
        ),
        *(
            models.UniqueConstraint(
                fields=["old_slug"],
                condition=Q(**{f"{target}__isnull": False}),
                name=f"{prefix}_unique_{target}_slug",
            )
            for target in targets
        ),
    ]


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
