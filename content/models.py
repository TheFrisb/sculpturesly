from django.contrib.postgres.indexes import GinIndex
from django.contrib.postgres.search import SearchVector, SearchVectorField
from django.core.validators import MaxValueValidator
from django.db import models

from common.images import Renditions
from common.models import ImageModel, SortableModel, TimestampedModel, image_field
from common.search import SEARCH_CONFIG

ACCENT_HELP = "Wrap the accented words in *asterisks*."
PARAGRAPH_HELP = "Leave an empty line between paragraphs."
PROSE_HELP = (
    f"{PARAGRAPH_HELP} **bold**, *italic*, [a link](/product/…) and lists "
    "with a dash at the start of each line."
)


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
    sortable_order = models.PositiveIntegerField(
        default=0,
        db_default=0,
        help_text="The active heroes are the slides of the home page, lowest first.",
    )
    picture = Renditions(source="image", widths=(1600, 2560))
    mobile_picture = Renditions(source="mobile_image", widths=(720, 1080))

    class Meta:
        ordering = ["sortable_order", "pk"]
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
    wide_image = image_field(blank=True, db_default="")
    alt = models.CharField(max_length=255, blank=True)
    detail_image = image_field(blank=True)
    detail_alt = models.CharField(max_length=255, blank=True)
    is_active = models.BooleanField(default=True)
    picture = Renditions(source="image", widths=(600, 1000, 1400))
    wide_picture = Renditions(source="wide_image", widths=(800, 1200, 1600))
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
        help_text="Where the room's card leads without a collection; empty leads to "
        "the piece.",
    )
    collection = models.ForeignKey(
        "catalog.Collection",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
        help_text="The pieces for this room, which the room's card opens, such as "
        "Living room.",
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
    """No longer shown; the next release drops the table."""

    term = models.CharField(
        max_length=60, help_text="Shown in the search panel; one click searches it."
    )

    class Meta:
        ordering = ["sortable_order", "pk"]
        verbose_name_plural = "popular searches"

    def __str__(self) -> str:
        return self.term


class Topic(TimestampedModel, SortableModel):
    name = models.CharField(max_length=60)
    slug = models.SlugField(max_length=60, unique=True)
    text = models.CharField(
        max_length=255,
        blank=True,
        help_text="One line shown with the topic at the foot of the journal page.",
    )

    class Meta:
        ordering = ["sortable_order", "pk"]

    def __str__(self) -> str:
        return self.name


class Post(TimestampedModel):
    title = models.CharField(max_length=255, help_text=ACCENT_HELP)
    slug = models.SlugField(max_length=255, unique=True)
    topic = models.ForeignKey(Topic, on_delete=models.PROTECT, related_name="posts")
    standfirst = models.TextField(
        max_length=300,
        help_text="One or two sentences. Shown under the title, on the journal page "
        "and in search results.",
    )
    image = image_field(size=2560)
    alt = models.CharField(max_length=255, blank=True)
    published_at = models.DateTimeField(
        "publish on",
        null=True,
        blank=True,
        help_text="Leave empty to keep the story a draft. A date in the future "
        "publishes it then.",
    )
    products = models.ManyToManyField(
        "catalog.Product",
        blank=True,
        related_name="posts",
        verbose_name="pieces",
        help_text="Shown as product cards at the end of the story, and the story "
        "on their pages.",
    )
    body_text = models.TextField(blank=True, editable=False)
    reading_minutes = models.PositiveSmallIntegerField(default=1, editable=False)
    search_vector = models.GeneratedField(
        expression=SearchVector("title", weight="A", config=SEARCH_CONFIG)
        + SearchVector("standfirst", weight="B", config=SEARCH_CONFIG)
        + SearchVector("body_text", weight="C", config=SEARCH_CONFIG),
        output_field=SearchVectorField(),
        db_persist=True,
    )
    picture = Renditions(source="image", widths=(600, 1000, 1600, 2400))

    class Meta:
        ordering = ["-published_at", "-pk"]
        indexes = [GinIndex(fields=["search_vector"])]

    def __str__(self) -> str:
        return self.title


class PostSection(SortableModel):
    class Layout(models.TextChoices):
        WIDE = "wide", "Full width"
        BESIDE = "beside", "Beside its caption"

    post = models.ForeignKey(Post, on_delete=models.CASCADE, related_name="sections")
    heading = models.CharField(
        max_length=255,
        blank=True,
        help_text="Optional. Sections with a heading are numbered.",
    )
    text = models.TextField(blank=True, help_text=PROSE_HELP)
    quote = models.CharField(
        max_length=255,
        blank=True,
        help_text=f"A line set large after the text. {ACCENT_HELP}",
    )
    image = image_field(size=2560, blank=True)
    alt = models.CharField(max_length=255, blank=True)
    caption = models.CharField(max_length=255, blank=True, help_text=ACCENT_HELP)
    image_layout = models.CharField(
        "photo layout",
        max_length=10,
        choices=Layout.choices,
        default=Layout.WIDE,
        help_text="Beside its caption suits an upright photo; the caption is then "
        "set large.",
    )
    picture = Renditions(source="image", widths=(600, 1000, 1600, 2400))

    class Meta:
        ordering = ["sortable_order", "pk"]
        verbose_name = "section"

    def __str__(self) -> str:
        return self.heading or "Section"
