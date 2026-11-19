from django.core.validators import MaxValueValidator
from django.db import models

from common.images import Renditions
from common.models import ImageModel, SortableModel, TimestampedModel, image_field

ACCENT_HELP = "Wrap the accented words in *asterisks*."
PARAGRAPH_HELP = "Leave an empty line between paragraphs."


class Hero(TimestampedModel):
    title = models.CharField(max_length=255, help_text=ACCENT_HELP)
    text = models.CharField(max_length=255, blank=True)
    button_label = models.CharField(max_length=60)
    button_url = models.CharField(max_length=255)
    product = models.ForeignKey(
        "catalog.Product",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
        help_text="The piece in the photo; its name and price are shown as a caption.",
    )
    image = image_field(size=2560)
    mobile_image = image_field()
    alt = models.CharField(max_length=255, blank=True)
    is_active = models.BooleanField(default=True)
    picture = Renditions(source="image", widths=(1600, 2560))
    mobile_picture = Renditions(source="mobile_image", widths=(720, 1080))

    class Meta:
        ordering = ["-pk"]
        verbose_name_plural = "heroes"

    def __str__(self) -> str:
        return self.title


class Spotlight(TimestampedModel):
    product = models.ForeignKey(
        "catalog.Product", on_delete=models.PROTECT, related_name="+"
    )
    title = models.CharField(max_length=255, help_text=ACCENT_HELP)
    text = models.TextField(blank=True)
    button_label = models.CharField(max_length=60)
    image = image_field()
    alt = models.CharField(max_length=255, blank=True)
    detail_image = image_field(blank=True)
    detail_alt = models.CharField(max_length=255, blank=True)
    is_active = models.BooleanField(default=True)
    picture = Renditions(source="image", widths=(600, 1000, 1400))
    detail_picture = Renditions(source="detail_image", widths=(400, 800))

    class Meta:
        ordering = ["-pk"]

    def __str__(self) -> str:
        return self.title


class SelectedPiece(ImageModel):
    product = models.OneToOneField(
        "catalog.Product", on_delete=models.CASCADE, related_name="+"
    )

    def __str__(self) -> str:
        return str(self.product)


class Room(TimestampedModel, SortableModel):
    title = models.CharField(max_length=255)
    text = models.CharField(max_length=255, blank=True)
    image = image_field()
    alt = models.CharField(max_length=255, blank=True)
    product = models.ForeignKey(
        "catalog.Product", on_delete=models.PROTECT, related_name="+"
    )
    pin_left = models.PositiveSmallIntegerField(
        validators=[MaxValueValidator(100)],
        help_text="Where the piece sits in the photo, in percent from the left.",
    )
    pin_top = models.PositiveSmallIntegerField(
        validators=[MaxValueValidator(100)],
        help_text="Where the piece sits in the photo, in percent from the top.",
    )
    category = models.ForeignKey(
        "catalog.Category",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
        help_text="Where the room's card leads; empty leads to the piece.",
    )
    picture = Renditions(source="image", widths=(600, 1000, 1600))

    class Meta:
        ordering = ["sortable_order", "pk"]

    def __str__(self) -> str:
        return self.title


class Story(TimestampedModel):
    product = models.OneToOneField(
        "catalog.Product", on_delete=models.CASCADE, related_name="+"
    )
    title = models.CharField(max_length=255, help_text=ACCENT_HELP)
    text = models.TextField(help_text=PARAGRAPH_HELP)
    aside_title = models.CharField(max_length=255, blank=True)
    aside_lead = models.CharField(max_length=255, blank=True)
    aside_text = models.TextField(blank=True)
    image = image_field()
    alt = models.CharField(max_length=255, blank=True)
    size_text = models.TextField(
        blank=True,
        help_text=f'Shown under "How big is it?". {PARAGRAPH_HELP}',
    )
    picture = Renditions(source="image", widths=(600, 1000, 1400))

    class Meta:
        ordering = ["-pk"]
        verbose_name_plural = "stories"

    def __str__(self) -> str:
        return self.title


class Craft(TimestampedModel):
    material = models.OneToOneField(
        "catalog.AttributeValue",
        on_delete=models.CASCADE,
        related_name="+",
        limit_choices_to={"attribute__slug": "material"},
        help_text="Shown on every product of this material.",
    )
    title = models.CharField(max_length=255, help_text=ACCENT_HELP)
    text = models.TextField(blank=True)
    image = image_field()
    alt = models.CharField(max_length=255, blank=True)
    care_text = models.TextField(
        blank=True,
        help_text=f"Shown under Care on the product page. {PARAGRAPH_HELP}",
    )
    picture = Renditions(source="image", widths=(600, 1000, 1400))

    class Meta:
        ordering = ["-pk"]

    def __str__(self) -> str:
        return self.title


class CraftStep(SortableModel):
    craft = models.ForeignKey(Craft, on_delete=models.CASCADE, related_name="steps")
    title = models.CharField(max_length=255)
    text = models.TextField()

    class Meta:
        ordering = ["sortable_order", "pk"]

    def __str__(self) -> str:
        return self.title


class PopularSearch(TimestampedModel, SortableModel):
    term = models.CharField(
        max_length=60, help_text="Shown in the search panel; one click searches it."
    )

    class Meta:
        ordering = ["sortable_order", "pk"]
        verbose_name_plural = "popular searches"

    def __str__(self) -> str:
        return self.term
