from typing import Any

from django.contrib.postgres.indexes import GinIndex
from django.contrib.postgres.search import SearchVector, SearchVectorField
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.db.models import F, Q, Value

from common.images import Renditions
from common.models import (
    ImageModel,
    SortableModel,
    TimestampedModel,
    image_field,
    image_upload_to,
)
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
        help_text="Not used: the photo belongs to its collection.",
    )
    collection = models.ForeignKey(
        "catalog.Collection",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
        help_text="The room of the home page that shows the photo, such as Living "
        "room. Without one the photo is not shown.",
    )
    picture = Renditions(source="image", widths=(320, 600, 1000, 1600))

    class Meta:
        ordering = ["sortable_order", "pk"]

    def __str__(self) -> str:
        return self.title


class PiecePair(TimestampedModel, SortableModel):
    """Two pieces the home page asks visitors to choose between."""

    question = models.CharField(
        max_length=255, help_text="Such as “Up at dawn, or up all night?”"
    )
    left = models.ForeignKey(
        "catalog.Product", on_delete=models.CASCADE, related_name="+"
    )
    right = models.ForeignKey(
        "catalog.Product", on_delete=models.CASCADE, related_name="+"
    )
    left_image = image_field(blank=True, db_default="")
    right_image = image_field(blank=True, db_default="")
    is_active = models.BooleanField(default=True)
    left_picture = Renditions(source="left_image", widths=(800, 1200, 1600))
    right_picture = Renditions(source="right_image", widths=(800, 1200, 1600))

    class Meta:
        ordering = ["sortable_order", "pk"]
        constraints = [
            models.CheckConstraint(
                condition=~Q(left=F("right")),
                name="content_piecepair_two_pieces",
                violation_error_message="Choose two different pieces.",
            ),
            models.UniqueConstraint(
                fields=["question"],
                condition=Q(is_active=True),
                name="content_piecepair_unique_question",
                violation_error_message="Another active pair asks this question.",
            ),
        ]

    def __str__(self) -> str:
        return self.question


class PairVote(TimestampedModel):
    """What one visitor chose of a pair, without anything about the visitor."""

    class Choice(models.TextChoices):
        LEFT = "left", "Left"
        RIGHT = "right", "Right"
        NEITHER = "neither", "Neither"

    pair = models.ForeignKey(PiecePair, on_delete=models.CASCADE, related_name="votes")
    choice = models.CharField(max_length=10, choices=Choice.choices)
    round = models.UUIDField(
        help_text="A random number for one visit to the home page, nothing else."
    )

    class Meta:
        ordering = ["-pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["round", "pair"], name="content_pairvote_unique"
            )
        ]

    def __str__(self) -> str:
        return f"{self.pair}: {self.get_choice_display()}"


class CompanyPiece(TimestampedModel, SortableModel):
    """A piece with character, for the row Good company of the home page."""

    product = models.OneToOneField(
        "catalog.Product", on_delete=models.CASCADE, related_name="+"
    )
    line = models.CharField(
        max_length=255, help_text="What is said of it, such as “Still thinking.”"
    )
    height = models.PositiveSmallIntegerField(
        default=85,
        validators=[MinValueValidator(40), MaxValueValidator(100)],
        help_text="How tall it stands in the row, in percent of the tallest.",
    )

    class Meta:
        ordering = ["sortable_order", "pk"]

    def __str__(self) -> str:
        return str(self.product)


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
    class Colour(models.TextChoices):
        GREEN = "green", "Green"
        BLUE = "blue", "Blue"
        YELLOW = "yellow", "Yellow"
        RED = "red", "Red"
        PINK = "pink", "Pink"
        VIOLET = "violet", "Violet"

    name = models.CharField(max_length=60)
    slug = models.SlugField(max_length=60, unique=True)
    text = models.CharField(
        max_length=255,
        blank=True,
        help_text="One line under the name, on the pages of the other topics.",
    )
    heading = models.CharField(
        max_length=60,
        blank=True,
        db_default="",
        help_text="The title of its page, such as Buying a sculpture. Empty uses the "
        "name.",
    )
    introduction = models.TextField(
        blank=True,
        db_default="",
        help_text="Two or three sentences under that title. [a link](/collection/…) "
        "to two or three pages in the shop helps readers and search engines.",
    )
    colour = models.CharField(
        max_length=10,
        choices=Colour.choices,
        default=Colour.GREEN,
        db_default=Colour.GREEN,
        help_text="Of its wall, its name in the row of topics and the shadows of its "
        "stories.",
    )
    search_title = models.CharField(
        max_length=70,
        blank=True,
        db_default="",
        help_text="The title in search results, without the name of the shop. Empty "
        "uses the title of the page.",
    )
    search_description = models.CharField(
        max_length=200,
        blank=True,
        db_default="",
        help_text="The text under the title in search results.",
    )
    is_listed = models.BooleanField(
        default=False,
        db_default=False,
        editable=False,
        help_text="Whether search engines may list its page. It opens with five "
        "public stories and closes below three.",
    )

    class Meta:
        ordering = ["sortable_order", "pk"]

    def __str__(self) -> str:
        return self.name


class PostPhoto(TimestampedModel):
    """A photo that was uploaded for the stories."""

    class Origin(models.TextChoices):
        OWN = "own", "Our own photo"
        SUPPLIER = "supplier", "The supplier's photo of a piece"
        MUSEUM = "museum", "A museum, a library or Wikimedia Commons"
        GENERATED = "generated", "Made with AI"
        SCENE = "scene", "A real photo of a piece in a room made with AI"

    class Licence(models.TextChoices):
        FREE = "free", "Free of rights (CC0 or public domain)"
        BY_4 = "by-4.0", "CC BY 4.0"
        BY_3 = "by-3.0", "CC BY 3.0"
        BY_25 = "by-2.5", "CC BY 2.5"
        BY_2 = "by-2.0", "CC BY 2.0"
        BY_SA_4 = "by-sa-4.0", "CC BY-SA 4.0"
        BY_SA_3 = "by-sa-3.0", "CC BY-SA 3.0"
        BY_SA_25 = "by-sa-2.5", "CC BY-SA 2.5"
        BY_SA_2 = "by-sa-2.0", "CC BY-SA 2.0"
        UNRESTRICTED = "unrestricted", "No known restrictions"

    image = models.ImageField(
        upload_to=image_upload_to, width_field="width", height_field="height"
    )
    width = models.PositiveIntegerField(default=0, editable=False)
    height = models.PositiveIntegerField(default=0, editable=False)
    name = models.CharField(
        max_length=255, blank=True, help_text="The name of the file that was sent."
    )
    digest = models.CharField(max_length=64, db_index=True, editable=False)
    alt = models.CharField(
        max_length=300, blank=True, help_text="What the photo shows, as last written."
    )
    origin = models.CharField(max_length=10, choices=Origin.choices, blank=True)
    product = models.ForeignKey(
        "catalog.Product",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
        help_text="The piece in the photo, if it shows one.",
    )
    maker = models.CharField(max_length=200, blank=True)
    title = models.CharField("title of the work", max_length=200, blank=True)
    year = models.CharField(max_length=60, blank=True)
    holder = models.CharField("museum or library", max_length=200, blank=True)
    address = models.URLField("address of its page", max_length=500, blank=True)
    licence = models.CharField(max_length=12, choices=Licence.choices, blank=True)
    licence_read_on = models.DateField(null=True, blank=True)
    is_changed = models.BooleanField("we cut or changed it", default=False)
    focus_x = models.PositiveSmallIntegerField(
        default=50,
        validators=[MaxValueValidator(100)],
        help_text="What must stay in view, in percent from the left.",
    )
    focus_y = models.PositiveSmallIntegerField(
        default=50,
        validators=[MaxValueValidator(100)],
        help_text="What must stay in view, in percent from the top.",
    )
    is_on_white = models.BooleanField(
        default=False,
        editable=False,
        help_text="Whether the ground of the photo is white up to its edges.",
    )
    is_ready = models.BooleanField(default=False, editable=False)
    picture = Renditions(
        source="image", widths=(600, 1000, 1600, 2400), ready="is_ready"
    )

    class Meta:
        ordering = ["-pk"]

    def __str__(self) -> str:
        return self.name or self.image.name or ""


class Post(TimestampedModel):
    pages: models.Manager[Any]
    versions: models.Manager[Any]
    issues: models.Manager[Any]
    old_slugs: models.Manager[Any]
    share_pictures: models.Manager[Any]
    sections: models.Manager[Any]

    class Opening(models.TextChoices):
        PIECE = "piece", "A piece"
        PHOTO = "photo", "A photo"
        WORDS = "words", "The title alone"

    class Cut(models.TextChoices):
        USUAL = "usual", "Cut out"
        OPEN = "open", "Cut out, with its gaps open"
        PALE = "pale", "Cut out as a pale piece"
        PHOTO = "photo", "The photo as it is"

    class Fact(models.TextChoices):
        MATERIAL = "material", "Material"
        OUTDOORS = "outdoors", "Outdoors"
        CARE = "care", "Care"
        SIZE = "size", "Size"
        WEIGHT = "weight", "Weight"
        ABOUT = "about", "About the piece"

    title = models.CharField(max_length=255)
    slug = models.SlugField(max_length=255, unique=True)
    topic = models.ForeignKey(
        Topic, null=True, on_delete=models.PROTECT, related_name="posts"
    )
    standfirst = models.TextField(
        "answer",
        max_length=300,
        blank=True,
        help_text="Two or three sentences under the title. The first one answers.",
    )
    body = models.JSONField(null=True, editable=False)
    sources = models.JSONField(
        default=list, db_default=Value([], models.JSONField()), editable=False
    )
    opening = models.CharField(
        max_length=10,
        choices=Opening.choices,
        default=Opening.WORDS,
        db_default=Opening.PHOTO,
        help_text="What stands beside the title.",
    )
    piece = models.ForeignKey(
        "catalog.Product",
        null=True,
        on_delete=models.SET_NULL,
        related_name="+",
        help_text="The piece beside the title.",
    )
    cut = models.CharField(
        max_length=10, choices=Cut.choices, default=Cut.USUAL, db_default=Cut.USUAL
    )
    photo = models.ForeignKey(
        PostPhoto,
        null=True,
        on_delete=models.PROTECT,
        related_name="+",
        help_text="The photo beside the title.",
    )
    photo_alt = models.CharField(max_length=300, blank=True, db_default="")
    photo_line = models.CharField(max_length=300, blank=True, db_default="")
    image = image_field(size=2560, blank=True)
    alt = models.CharField(max_length=255, blank=True)
    published_at = models.DateTimeField(
        "publish on",
        null=True,
        blank=True,
        help_text="Empty for a draft. A story with a date in the future goes public "
        "then.",
    )
    updated_at = models.DateTimeField(
        null=True, help_text="When something that a reader should know changed."
    )
    update_note = models.CharField(max_length=200, blank=True, db_default="")
    changed_at = models.DateTimeField(
        null=True, help_text="When anything on the public page last changed."
    )
    offline_at = models.DateTimeField(null=True)
    replaced_by = models.ForeignKey(
        "self",
        null=True,
        on_delete=models.SET_NULL,
        related_name="+",
        help_text="The story that the address of this one leads to while it is "
        "offline.",
    )
    deleted_at = models.DateTimeField(null=True)
    search_title = models.CharField(max_length=70, blank=True, db_default="")
    search_description = models.CharField(max_length=200, blank=True, db_default="")
    short_name = models.CharField(
        max_length=60,
        blank=True,
        db_default="",
        help_text='For "Look it up", such as "how it is made".',
    )
    fact = models.CharField(
        max_length=10,
        choices=Fact.choices,
        blank=True,
        db_default="",
        help_text="The fact on the page of a piece that the story stands beside.",
    )
    question = models.CharField(
        max_length=120,
        blank=True,
        db_default="",
        help_text="The words of the link there, as a buyer asks it.",
    )
    checked_on = models.DateField(null=True, help_text="When its facts were checked.")
    products = models.ManyToManyField(
        "catalog.Product",
        blank=True,
        related_name="posts",
        verbose_name="pieces",
        help_text="The pieces that the story names, taken from its text.",
    )
    version = models.PositiveIntegerField(default=0, db_default=0, editable=False)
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
        verbose_name = "story"
        verbose_name_plural = "Journal stories"
        indexes = [GinIndex(fields=["search_vector"])]
        constraints = [
            models.CheckConstraint(
                condition=Q(published_at__isnull=True) | Q(topic__isnull=False),
                name="content_post_public_has_topic",
            )
        ]

    def __str__(self) -> str:
        return self.title


class PostPage(SortableModel):
    """A page in the shop that a story is about."""

    post = models.ForeignKey(Post, on_delete=models.CASCADE, related_name="pages")
    category = models.ForeignKey(
        "catalog.Category",
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name="+",
    )
    collection = models.ForeignKey(
        "catalog.Collection",
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name="+",
    )
    is_on_pieces = models.BooleanField(
        default=False,
        help_text="Whether the pages of its pieces link to the story as well.",
    )

    class Meta:
        ordering = ["sortable_order", "pk"]
        constraints = [
            models.CheckConstraint(
                condition=Q(category__isnull=False, collection__isnull=True)
                | Q(category__isnull=True, collection__isnull=False),
                name="content_postpage_one_page",
            ),
            models.UniqueConstraint(
                fields=["post", "category"], name="content_postpage_unique_category"
            ),
            models.UniqueConstraint(
                fields=["post", "collection"],
                name="content_postpage_unique_collection",
            ),
        ]

    def __str__(self) -> str:
        return str(self.category or self.collection)


class PostDraft(models.Model):
    """The working copy of a story, which readers never see."""

    post = models.OneToOneField(Post, on_delete=models.CASCADE, related_name="draft")
    data = models.JSONField()
    window = models.CharField(max_length=40, blank=True)
    saved_at = models.DateTimeField(auto_now=True)

    def __str__(self) -> str:
        return f"Working copy of {self.post}"


class PostVersion(models.Model):
    """The text of a story as it once was: public, or set aside."""

    post = models.ForeignKey(Post, on_delete=models.CASCADE, related_name="versions")
    data = models.JSONField()
    created_at = models.DateTimeField(auto_now_add=True)
    published_at = models.DateTimeField(
        null=True, help_text="When readers first saw it. Empty when they never did."
    )
    updated_at = models.DateTimeField(null=True)
    update_note = models.CharField(max_length=200, blank=True)
    was_offline_at = models.DateTimeField(
        null=True,
        help_text="Since when the story was offline before this text went public.",
    )

    class Meta:
        ordering = ["-pk"]

    def __str__(self) -> str:
        return f"{self.post}, {self.created_at:%d %B %Y %H:%M}"


class PostIssue(models.Model):
    """A reason to look at a public story again, found by the nightly check."""

    class Kind(models.TextChoices):
        REPORT = "report", "A reader reported a mistake"
        SOLD_OUT = "sold_out", "A piece is sold out"
        LINK = "link", "A link leads nowhere"
        PAGE = "page", "A page in the shop was closed"
        ROW = "row", "No piece in stock fits a row"
        PICTURE = "picture", "A picture lacks something"
        FACTS = "facts", "Facts to check"

    post = models.ForeignKey(Post, on_delete=models.CASCADE, related_name="issues")
    kind = models.CharField(max_length=10, choices=Kind.choices)
    target = models.CharField(
        max_length=100,
        blank=True,
        help_text="What it is about, such as piece:12, so that it is listed once.",
    )
    text = models.CharField(max_length=300)
    block = models.PositiveIntegerField(
        null=True, help_text="The part of the text it stands in, counted from 0."
    )
    created_at = models.DateTimeField(auto_now_add=True)
    settled_at = models.DateTimeField(
        null=True, help_text="When somebody said that the story is still right."
    )

    class Meta:
        ordering = ["created_at", "pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["post", "kind", "target"], name="content_postissue_unique"
            )
        ]

    def __str__(self) -> str:
        return self.text


class JournalRedirect(TimestampedModel):
    """Former address of a story or a topic, redirected to its current one."""

    old_slug = models.SlugField(max_length=255)
    post = models.ForeignKey(
        Post, null=True, on_delete=models.CASCADE, related_name="old_slugs"
    )
    topic = models.ForeignKey(
        Topic, null=True, on_delete=models.CASCADE, related_name="old_slugs"
    )

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=Q(post__isnull=False, topic__isnull=True)
                | Q(post__isnull=True, topic__isnull=False),
                name="content_journalredirect_one_target",
            ),
            models.UniqueConstraint(
                fields=["old_slug"],
                condition=Q(post__isnull=False),
                name="content_journalredirect_unique_post_slug",
            ),
            models.UniqueConstraint(
                fields=["old_slug"],
                condition=Q(topic__isnull=False),
                name="content_journalredirect_unique_topic_slug",
            ),
        ]

    def __str__(self) -> str:
        return self.old_slug


class PieceCutout(TimestampedModel):
    """A piece without the white ground of its photo, so that it can stand on a wall."""

    product = models.ForeignKey(
        "catalog.Product", on_delete=models.CASCADE, related_name="+"
    )
    cut = models.CharField(
        max_length=10, choices=Post.Cut.choices, default=Post.Cut.USUAL
    )
    source = models.CharField(
        max_length=255, help_text="The name of the photo it was cut from."
    )
    image = models.ImageField(
        upload_to=image_upload_to, width_field="width", height_field="height"
    )
    small = models.ImageField(upload_to=image_upload_to)
    outline = models.ImageField(
        upload_to=image_upload_to, help_text="Its outline, for the shadow it throws."
    )
    width = models.PositiveIntegerField(default=0, editable=False)
    height = models.PositiveIntegerField(default=0, editable=False)
    top_share = models.FloatField(
        default=0,
        help_text="How much of the upper part of its box the piece fills, from 0 to 1.",
    )
    is_rough = models.BooleanField(
        default=False,
        help_text=(
            "Whether it did not come out clean. It looks right on white then, and on "
            "no other colour."
        ),
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["product", "cut"], name="content_piececutout_unique"
            )
        ]

    def __str__(self) -> str:
        return f"{self.product}, {self.get_cut_display()}"


class SharePicture(TimestampedModel):
    """The picture of a story in one of the shapes that other sites ask for."""

    class Shape(models.TextChoices):
        WIDE = "wide", "16:9"
        STANDARD = "standard", "4:3"
        SQUARE = "square", "1:1"
        UPRIGHT = "upright", "2:3"

    post = models.ForeignKey(
        Post, on_delete=models.CASCADE, related_name="share_pictures"
    )
    shape = models.CharField(max_length=10, choices=Shape.choices)
    image = models.ImageField(
        upload_to=image_upload_to, width_field="width", height_field="height"
    )
    width = models.PositiveIntegerField(default=0, editable=False)
    height = models.PositiveIntegerField(default=0, editable=False)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["post", "shape"], name="content_sharepicture_unique"
            )
        ]

    def __str__(self) -> str:
        return f"{self.post}, {self.get_shape_display()}"


class PostSection(SortableModel):
    """A part of a story from before Post.body; the next release drops the table."""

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
