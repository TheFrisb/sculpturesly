from __future__ import annotations

from typing import Any

from django.contrib.postgres.indexes import GinIndex
from django.contrib.postgres.search import SearchVectorField
from django.db import models
from django.db.models import F, Q
from imagekit.models import ImageSpecField
from imagekit.processors import ResizeToFit

from common.images import Renditions, TrimBackground
from common.models import (
    ImageModel,
    SortableModel,
    TimestampedModel,
    image_field,
    image_upload_to,
)


class ListingPage(models.Model):
    """A page of pieces, which the menus name while enough of them are in stock."""

    menu_line = models.CharField(
        max_length=100,
        blank=True,
        db_default="",
        help_text="What it holds, under its name in the menus, such as "
        '"Lamps, candle holders, lanterns".',
    )
    short_line = models.CharField(
        "line on a phone",
        max_length=100,
        blank=True,
        db_default="",
        help_text="For a page that leaves pieces out on purpose, in a few words, such "
        'as "Everything here is 80 cm or more." A phone shows it under the headline, '
        "where the description gives way to the pieces.",
    )
    long_text = models.TextField(
        blank=True,
        db_default="",
        help_text="Stands under the pieces, on the first page of the list while no "
        "filter is set: 80 to 200 words. Leave an empty line between paragraphs. "
        "[a link](/collection/…) leads to a related page. Empty shows nothing.",
    )
    all_label = models.CharField(
        "label for all of it",
        max_length=100,
        blank=True,
        db_default="",
        help_text='The link to the whole page, such as "Everything for the garden". '
        'Empty reads "All" before the name. One that starts with "All" also gives the '
        'heading over more of its pieces: "All horses", "More horses".',
    )
    link_attribute = models.ForeignKey(
        "Attribute",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
        help_text="The filter that the pictures over the pieces set, such as Style on "
        "Dancers. Empty leaves the choice to the shop.",
    )
    stock_count = models.PositiveIntegerField(
        "pieces in stock",
        default=0,
        db_default=0,
        editable=False,
        help_text="Counted every night.",
    )
    is_open = models.BooleanField(
        "in the menus",
        default=False,
        db_default=False,
        editable=False,
        help_text="The page joins the menus, the index pages and the search "
        "suggestions with ten pieces in stock and leaves them below six. Its address "
        "works either way.",
    )
    cover = models.ForeignKey(
        "ProductImage",
        null=True,
        blank=True,
        editable=False,
        on_delete=models.SET_NULL,
        related_name="+",
    )

    class Meta:
        abstract = True


class Category(ListingPage, TimestampedModel, SortableModel):
    parent = models.ForeignKey(
        "self",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="children",
    )
    children: models.Manager[Any]
    name = models.CharField(max_length=255)
    slug = models.SlugField(max_length=255, unique=True)
    is_active = models.BooleanField(default=True)
    is_open = models.BooleanField(
        "in the menus",
        default=False,
        db_default=True,
        editable=False,
        help_text="The page joins the menus and the search suggestions with ten "
        "pieces in stock and leaves them below six. Its address works either way.",
    )
    heading = models.CharField(
        max_length=255,
        blank=True,
        help_text="Headline of the category page; wrap the accented words in "
        "*asterisks*. Empty uses the name.",
    )
    description = models.TextField(blank=True)
    seo_title = models.CharField(
        max_length=70,
        blank=True,
        db_default="",
        help_text="Title of the page in the browser tab and in search results, "
        'such as "Bronze garden fountains". Empty uses the name.',
    )
    noun = models.CharField(
        max_length=50,
        blank=True,
        db_default="",
        help_text='What one of its pieces is, singular, such as "statue" or '
        '"fountain". Product titles add it after the material; subcategories '
        "without one use their parent's.",
    )
    rule = models.TextField(
        blank=True,
        db_default="",
        help_text="What belongs here and what goes elsewhere, for the AI that files "
        "the pieces. On a category with subcategories: how to choose among them. "
        "Never shown in the shop.",
    )
    image = image_field(blank=True)
    alt = models.CharField(max_length=255, blank=True)
    picture = Renditions(source="image", widths=(320, 600, 1000, 1400))
    banner_image = image_field(blank=True, db_default="")
    banner_mobile_image = image_field(blank=True, db_default="")
    banner_alt = models.CharField(max_length=255, blank=True, db_default="")
    banner_picture = Renditions(source="banner_image", widths=(800, 1200, 1600, 2000))
    banner_mobile_picture = Renditions(
        source="banner_mobile_image", widths=(480, 800, 1200)
    )
    lead_product = models.ForeignKey(
        "Product",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )
    lead_image = image_field(blank=True)
    lead_alt = models.CharField(max_length=255, blank=True)
    lead_picture = Renditions(source="lead_image", widths=(600, 1000, 1600))
    note_title = models.CharField(
        max_length=255,
        blank=True,
        help_text="Wrap the accented words in *asterisks*.",
    )
    note_text = models.TextField(blank=True)

    class Meta:
        ordering = ["sortable_order", "name"]
        verbose_name_plural = "categories"
        constraints = [
            models.UniqueConstraint(
                fields=["parent", "name"],
                nulls_distinct=False,
                name="catalog_category_unique_name_per_parent",
            )
        ]

    def __str__(self) -> str:
        return self.name


class Attribute(TimestampedModel, SortableModel):
    class InputType(models.TextChoices):
        DROPDOWN = "dropdown"
        MULTISELECT = "multiselect"

    name = models.CharField(max_length=255)
    slug = models.SlugField(max_length=255, unique=True)
    input_type = models.CharField(
        max_length=20, choices=InputType.choices, default=InputType.DROPDOWN
    )
    is_filterable = models.BooleanField(default=True)
    rule = models.TextField(
        blank=True,
        db_default="",
        help_text="What the attribute says about a piece and how many values it "
        "takes, for the AI that files the pieces. Never shown in the shop.",
    )

    class Meta:
        ordering = ["sortable_order", "name"]

    def __str__(self) -> str:
        return self.name


class AttributeValue(TimestampedModel, SortableModel):
    attribute = models.ForeignKey(
        Attribute, on_delete=models.CASCADE, related_name="values"
    )
    name = models.CharField(max_length=255)
    slug = models.SlugField(max_length=255)
    group = models.CharField(
        max_length=100,
        blank=True,
        db_default="",
        help_text='Heading over values that belong together, such as "Birds" over '
        "the kinds of bird among the subjects. Keep the values of a group side by "
        "side in the order.",
    )
    rule = models.TextField(
        blank=True,
        db_default="",
        help_text="When a piece gets this value, for the AI that files the pieces. "
        "Never shown in the shop.",
    )

    class Meta:
        ordering = ["sortable_order", "name"]
        constraints = [
            models.UniqueConstraint(
                fields=["attribute", "slug"],
                name="catalog_attributevalue_unique_slug_per_attribute",
            )
        ]

    def __str__(self) -> str:
        return f"{self.attribute.name}: {self.name}"


class ProductType(TimestampedModel):
    name = models.CharField(max_length=255)
    slug = models.SlugField(max_length=255, unique=True)
    is_shipping_required = models.BooleanField(default=True)
    attributes = models.ManyToManyField(
        Attribute, through="ProductTypeAttribute", related_name="product_types"
    )

    class Meta:
        ordering = ["name"]

    def __str__(self) -> str:
        return self.name


class ProductTypeAttribute(SortableModel):
    class Scope(models.TextChoices):
        PRODUCT = "product"
        VARIANT = "variant"

    product_type = models.ForeignKey(ProductType, on_delete=models.CASCADE)
    attribute = models.ForeignKey(Attribute, on_delete=models.CASCADE)
    scope = models.CharField(
        max_length=10, choices=Scope.choices, default=Scope.PRODUCT
    )
    is_variant_selection = models.BooleanField(default=False)
    is_required = models.BooleanField(default=False)

    class Meta:
        ordering = ["sortable_order"]
        constraints = [
            models.UniqueConstraint(
                fields=["product_type", "attribute"],
                name="catalog_producttypeattribute_unique",
            ),
            models.CheckConstraint(
                condition=Q(is_variant_selection=False) | Q(scope="variant"),
                name="catalog_producttypeattribute_selection_requires_variant_scope",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.product_type} / {self.attribute} ({self.scope})"


class Product(TimestampedModel):
    class Tier(models.IntegerChoices):
        FIRST = 1, "Tier 1, shown first"
        STANDARD = 2, "Tier 2"
        LAST = 3, "Tier 3, shown last"

    product_type = models.ForeignKey(
        ProductType, on_delete=models.PROTECT, related_name="products"
    )
    category = models.ForeignKey(
        Category,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="products",
    )
    name = models.CharField(max_length=255)
    slug = models.SlugField(max_length=255, unique=True)
    description = models.CharField(
        max_length=255,
        blank=True,
        help_text="One line shown under the name on the product page.",
    )
    long_description = models.TextField(
        blank=True,
        help_text='Shown as "The piece" on the product page when the product has '
        "no story. Leave an empty line between paragraphs.",
    )
    original_name = models.CharField(
        max_length=255,
        blank=True,
        editable=False,
        help_text="The supplier's name for the product, kept once another replaced it.",
    )
    writer = models.CharField(
        max_length=50,
        blank=True,
        editable=False,
        help_text="What wrote the product's copy; empty for a product as it came.",
    )
    is_published = models.BooleanField(default=False)
    published_at = models.DateTimeField(null=True, blank=True)
    has_free_shipping = models.BooleanField(default=False)
    is_adult = models.BooleanField(
        default=False,
        db_default=False,
        help_text="Sexually suggestive, such as an erotic nude. The shop then leaves "
        "it out of listings, search, the sitemap and the Meta and TikTok feeds, while "
        "its page still opens by link. Google Shopping shows it only to adults, and "
        "Pinterest does not show it; a piece they find suggestive and unmarked is "
        "taken down.",
    )
    tier = models.PositiveSmallIntegerField(
        choices=Tier.choices,
        default=Tier.STANDARD,
        db_default=Tier.STANDARD,
        help_text="Where the piece comes in the Featured order of every category, "
        "collection and suggestion: tier 1 before tier 2 before tier 3. Pieces of "
        "one tier are mixed, in an order that stays the same.",
    )
    is_out_of_collections = models.BooleanField(
        "leave out of collections",
        default=False,
        db_default=False,
        help_text="The piece stays in its category and in search, and no collection "
        "shows it, not even one it is pinned to.",
    )
    attribute_values = models.ManyToManyField(
        AttributeValue,
        through="ProductAttributeValue",
        related_name="products",
        blank=True,
    )
    search_vector = SearchVectorField(null=True, editable=False)
    search_words = models.TextField(
        blank=True,
        db_default="",
        editable=False,
        help_text="No longer filled or read; the next release drops it.",
    )

    class Meta:
        ordering = ["-published_at", "-pk"]
        indexes = [
            models.Index(fields=["is_published", "published_at"]),
            models.Index(fields=["category", "is_published"]),
            GinIndex(fields=["search_vector"]),
            GinIndex(
                fields=["name"],
                opclasses=["gin_trgm_ops"],
                name="catalog_product_name_trgm",
            ),
            GinIndex(
                fields=["search_words"],
                opclasses=["gin_trgm_ops"],
                name="catalog_product_words_trgm",
            ),
        ]

    def __str__(self) -> str:
        return self.name


class ProductAttributeValue(models.Model):
    product = models.ForeignKey(Product, on_delete=models.CASCADE)
    value = models.ForeignKey(AttributeValue, on_delete=models.PROTECT)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["product", "value"],
                name="catalog_productattributevalue_unique",
            )
        ]

    def __str__(self) -> str:
        return f"{self.product_id} -> {self.value_id}"


class ProductVariant(TimestampedModel, SortableModel):
    product = models.ForeignKey(
        Product, on_delete=models.CASCADE, related_name="variants"
    )
    sku = models.CharField(max_length=64, unique=True)
    name = models.CharField(max_length=255, blank=True)
    is_default = models.BooleanField(default=False)
    price = models.DecimalField(max_digits=12, decimal_places=2)
    compare_at_price = models.DecimalField(
        max_digits=12, decimal_places=2, null=True, blank=True
    )
    track_inventory = models.BooleanField(default=True)
    is_freight_only = models.BooleanField(default=False)
    weight_grams = models.PositiveIntegerField(null=True, blank=True)
    height_mm = models.PositiveIntegerField(null=True, blank=True)
    width_mm = models.PositiveIntegerField(null=True, blank=True)
    depth_mm = models.PositiveIntegerField(null=True, blank=True)
    attribute_values = models.ManyToManyField(
        AttributeValue,
        through="VariantAttributeValue",
        related_name="variants",
        blank=True,
    )

    class Meta:
        ordering = ["sortable_order", "pk"]
        indexes = [models.Index(fields=["product", "price"])]
        constraints = [
            models.UniqueConstraint(
                fields=["product"],
                condition=Q(is_default=True),
                name="catalog_productvariant_one_default_per_product",
            ),
            models.CheckConstraint(
                condition=Q(price__gte=0),
                name="catalog_productvariant_price_gte_0",
            ),
            models.CheckConstraint(
                condition=Q(compare_at_price__isnull=True)
                | Q(compare_at_price__gte=F("price")),
                name="catalog_productvariant_compare_at_price_gte_price",
            ),
            models.CheckConstraint(
                condition=Q(weight_grams__isnull=False) | Q(is_freight_only=True),
                name="catalog_productvariant_weight_required_unless_freight",
            ),
        ]

    def __str__(self) -> str:
        return self.name or self.sku


class VariantAttributeValue(models.Model):
    variant = models.ForeignKey(ProductVariant, on_delete=models.CASCADE)
    value = models.ForeignKey(AttributeValue, on_delete=models.PROTECT)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["variant", "value"],
                name="catalog_variantattributevalue_unique",
            )
        ]

    def __str__(self) -> str:
        return f"{self.variant_id} -> {self.value_id}"


class CollectionGroup(TimestampedModel, SortableModel):
    """An index page of collections, such as By subject."""

    name = models.CharField(max_length=255, unique=True)
    slug = models.SlugField(max_length=255, unique=True)
    attribute = models.OneToOneField(
        Attribute,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="collection_group",
        help_text="Every value of this filter has a collection in the group; a new "
        "value brings its own.",
    )
    menu_line = models.CharField(
        max_length=100,
        blank=True,
        help_text="A few of its pages, under its name in the menu, such as "
        '"Horses, owls, sport, music, nautical".',
    )
    all_label = models.CharField(
        "label for all of it",
        max_length=100,
        blank=True,
        help_text="The link to the index page where only some of its pages stand, such "
        'as "All subjects". Empty reads "All" before the name.',
    )
    heading = models.CharField(
        max_length=255,
        blank=True,
        help_text="Headline of the index page; wrap the accented words in "
        "*asterisks*. Empty uses the name.",
    )
    description = models.TextField(
        blank=True,
        help_text="A sentence under the headline, also used in search results.",
    )
    seo_title = models.CharField(
        max_length=70,
        blank=True,
        help_text="Title of the page in the browser tab and in search results. Empty "
        "uses the name.",
    )
    listed_collection = models.ForeignKey(
        "Collection",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
        help_text="The collection whose pieces stand on the index page, under pictures "
        "of the others. Its own address then leads to the index page.",
    )

    class Meta:
        ordering = ["sortable_order", "name"]

    def __str__(self) -> str:
        return self.name


class Collection(ListingPage, TimestampedModel):
    name = models.CharField(max_length=255)
    short_name = models.CharField(
        max_length=100,
        blank=True,
        db_default="",
        help_text='Its name where the group says the rest, such as "Under €50" for '
        "Gifts under €50. Empty uses the name.",
    )
    slug = models.SlugField(max_length=255, unique=True)
    is_published = models.BooleanField(default=False)
    group = models.ForeignKey(
        CollectionGroup,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="collections",
        help_text="The index page that lists it.",
    )
    section = models.CharField(
        max_length=100,
        blank=True,
        db_default="",
        help_text='Heading over collections that stand together there, such as "Birds" '
        "over the kinds of bird. Keep those of a section side by side in the order.",
    )
    sortable_order = models.PositiveIntegerField(default=0, db_default=0)
    is_in_menu = models.BooleanField(
        "entry of the menu",
        default=False,
        db_default=False,
        help_text="Stands in the menu by itself, as Bronze does, beside the index "
        "pages.",
    )
    home_order = models.PositiveSmallIntegerField(
        "place on the home page",
        null=True,
        blank=True,
        help_text="Its place among the subjects of the home page, which shows the "
        "first eight. Empty leaves it out.",
    )
    theme = models.ForeignKey(
        Category,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="collections",
        help_text="The theme whose subcategories it stands among, as Garden statues "
        "does under Garden. It also comes last among those of the themes that its "
        "lines name.",
    )
    parent = models.ForeignKey(
        "self",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="children",
        help_text="The wider collection it belongs to, as Bronze under €200 belongs "
        "to Bronze.",
    )
    listed_in = models.ManyToManyField(
        Category,
        blank=True,
        related_name="listed_collections",
        help_text="The categories that name it: a theme in the menu of a wide screen, "
        "beside its subcategories, and a subcategory at the end of its page.",
    )
    opens_category = models.ForeignKey(
        Category,
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name="+",
        help_text="The page it leads to in place of one of its own, as the subject "
        "Dancers leads to the category Dancers. The highest price of its first line is "
        "set there as a filter.",
    )
    opens_collection = models.ForeignKey(
        "self",
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name="+",
        help_text="As above, for a page that is a collection.",
    )
    heading = models.CharField(
        max_length=255,
        blank=True,
        db_default="",
        help_text="Headline of the collection page; wrap the accented words in "
        "*asterisks*. Empty uses the name.",
    )
    description = models.TextField(
        blank=True,
        db_default="",
        help_text="A few sentences under the headline, also used in search results.",
    )
    seo_title = models.CharField(
        max_length=70,
        blank=True,
        db_default="",
        help_text="Title of the page in the browser tab and in search results, "
        'such as "Bronze animals for the garden". Empty uses the name.',
    )
    image = image_field(blank=True, db_default="")
    alt = models.CharField(max_length=255, blank=True, db_default="")
    picture = Renditions(source="image", widths=(320, 600, 1000, 1400))
    lines: models.Manager[Any]
    products = models.ManyToManyField(
        Product, through="CollectionProduct", related_name="collections", blank=True
    )

    class Meta:
        ordering = ["group__sortable_order", "sortable_order", "name"]
        constraints = [
            models.CheckConstraint(
                condition=Q(opens_category=None) | Q(opens_collection=None),
                name="catalog_collection_opens_one_page",
                violation_error_message="Choose a category or a collection to lead "
                "to, not both.",
            ),
            models.CheckConstraint(
                condition=~Q(opens_collection=F("pk")) & ~Q(parent=F("pk")),
                name="catalog_collection_not_its_own_target",
                violation_error_message="A collection cannot lead to itself or "
                "belong to itself.",
            ),
        ]

    def __str__(self) -> str:
        return self.name


class CollectionProduct(SortableModel):
    collection = models.ForeignKey(Collection, on_delete=models.CASCADE)
    product = models.ForeignKey(Product, on_delete=models.CASCADE)

    class Meta:
        ordering = ["sortable_order"]
        constraints = [
            models.UniqueConstraint(
                fields=["collection", "product"],
                name="catalog_collectionproduct_unique",
            )
        ]

    def __str__(self) -> str:
        return f"{self.collection_id} -> {self.product_id}"


class CollectionLine(SortableModel):
    """One rule of a collection, which holds the pieces that fit any of its lines."""

    collection = models.ForeignKey(
        Collection, on_delete=models.CASCADE, related_name="lines"
    )
    categories = models.ManyToManyField(
        Category, through="CollectionLineCategory", related_name="+", blank=True
    )
    values = models.ManyToManyField(
        AttributeValue, through="CollectionLineValue", related_name="+", blank=True
    )
    price_from = models.DecimalField(
        max_digits=12, decimal_places=2, null=True, blank=True
    )
    price_below = models.DecimalField(
        max_digits=12, decimal_places=2, null=True, blank=True
    )
    size_from_cm = models.PositiveIntegerField(null=True, blank=True)
    size_below_cm = models.PositiveIntegerField(null=True, blank=True)
    is_in_stock = models.BooleanField("in stock", default=False)
    is_parcel = models.BooleanField("sent as a parcel", default=False)

    class Meta:
        ordering = ["sortable_order", "pk"]
        constraints = [
            models.CheckConstraint(
                condition=Q(price_from=None)
                | Q(price_below=None)
                | Q(price_from__lt=F("price_below")),
                name="catalog_collectionline_price_range_valid",
                violation_error_message="The price it starts from must be under the "
                "price it stays below.",
            ),
            models.CheckConstraint(
                condition=Q(size_from_cm=None)
                | Q(size_below_cm=None)
                | Q(size_from_cm__lt=F("size_below_cm")),
                name="catalog_collectionline_size_range_valid",
                violation_error_message="The size it starts from must be under the "
                "size it stays below.",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.collection_id}: line {self.pk}"


class CollectionLineCategory(models.Model):
    line = models.ForeignKey(CollectionLine, on_delete=models.CASCADE)
    category = models.ForeignKey(Category, on_delete=models.PROTECT)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["line", "category"],
                name="catalog_collectionlinecategory_unique",
            )
        ]

    def __str__(self) -> str:
        return f"{self.line_id} -> {self.category_id}"


class CollectionLineValue(models.Model):
    line = models.ForeignKey(CollectionLine, on_delete=models.CASCADE)
    value = models.ForeignKey(AttributeValue, on_delete=models.PROTECT)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["line", "value"],
                name="catalog_collectionlinevalue_unique",
            )
        ]

    def __str__(self) -> str:
        return f"{self.line_id} -> {self.value_id}"


class SearchEntry(TimestampedModel):
    """What a visitor means by a group of words: a page, filters, or both.

    An entry with neither names something the shop does not have.
    """

    words: models.Manager[Any]
    name = models.CharField(
        max_length=255,
        unique=True,
        help_text="What the words stand for. A visitor sees it where the entry sets "
        'filters, such as "Farm animals" among the pages that a search suggests.',
    )
    category = models.ForeignKey(
        Category,
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name="search_entries",
    )
    collection = models.ForeignKey(
        Collection,
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name="search_entries",
        help_text="With a category as well, the page that opens when other words "
        "stand beside these: garden opens Garden, and garden heron opens Garden & "
        "terrace with the herons. A subject, a material or a style is a value below, "
        "not a collection: its page follows from the value.",
    )
    group = models.ForeignKey(
        CollectionGroup,
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name="search_entries",
        help_text="The index page of the group, such as Gifts.",
    )
    values = models.ManyToManyField(
        AttributeValue,
        blank=True,
        related_name="search_entries",
        help_text="Set as filters on the category. Without a category, a value opens "
        "the page of its own, such as Horses, a kind of piece the category that holds "
        "most of it, and any other value all pieces with the filter set.",
    )
    size_from_cm = models.PositiveIntegerField(
        "size from",
        null=True,
        blank=True,
        help_text="In cm. Sets the filter Size to this and larger, such as 150 for "
        "a floor mirror.",
    )
    size_below_cm = models.PositiveIntegerField(
        "size below",
        null=True,
        blank=True,
        help_text="In cm. Sets the filter Size to what stays below this, such as 30 "
        "for a small piece.",
    )
    nearest = models.ManyToManyField(
        "self",
        symmetrical=False,
        blank=True,
        related_name="+",
        help_text="Other entries that the words can mean. For something the shop does "
        "not have: what comes closest.",
    )

    class Meta:
        ordering = ["name"]
        verbose_name_plural = "search entries"
        constraints = [
            models.CheckConstraint(
                condition=Q(group=None) | Q(category=None, collection=None),
                name="catalog_searchentry_group_alone",
                violation_error_message="Choose a group, or a category and a "
                "collection, not both.",
            ),
            models.CheckConstraint(
                condition=Q(size_from_cm=None)
                | Q(size_below_cm=None)
                | Q(size_from_cm__lt=F("size_below_cm")),
                name="catalog_searchentry_size_range_valid",
                violation_error_message="The size it starts from must be under the "
                "size it stays below.",
            ),
        ]

    def __str__(self) -> str:
        return self.name


class SearchWord(TimestampedModel):
    """A word or phrase of a search entry; key is what a search is compared with."""

    MAX_LENGTH = 100

    class Language(models.TextChoices):
        ENGLISH = "en"
        GERMAN = "de"
        DUTCH = "nl"
        FRENCH = "fr"
        ITALIAN = "it"
        SPANISH = "es"
        POLISH = "pl"

    entry = models.ForeignKey(
        SearchEntry, on_delete=models.CASCADE, related_name="words"
    )
    language = models.CharField(
        max_length=2, choices=Language.choices, default=Language.ENGLISH
    )
    text = models.CharField(max_length=MAX_LENGTH)
    key = models.CharField(max_length=MAX_LENGTH, editable=False)

    class Meta:
        ordering = ["pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["language", "key"],
                name="catalog_searchword_unique_key_per_language",
            )
        ]

    def __str__(self) -> str:
        return self.text


class ProductImage(ImageModel):
    product = models.ForeignKey(
        Product, on_delete=models.CASCADE, related_name="images"
    )
    variants = models.ManyToManyField(ProductVariant, blank=True, related_name="images")
    source_url = models.URLField(max_length=500, blank=True)
    is_styled = models.BooleanField(
        default=False,
        help_text="A styled photo fills its tile. Leave off for a cut-out on a plain "
        "background, which sits padded and is drawn to scale.",
    )
    original = models.ImageField(
        upload_to=image_upload_to,
        blank=True,
        editable=False,
        help_text="The photo as it was stored before an enlarged copy replaced it.",
    )
    upscaler = models.CharField(
        max_length=50,
        blank=True,
        editable=False,
        help_text="What enlarged the photo shown; empty for a photo as it came.",
    )
    trimmed = ImageSpecField(
        source="image",
        processors=[TrimBackground(), ResizeToFit(600, 600, upscale=False)],
        format="WEBP",
        options={"quality": 82},
    )
    picture = Renditions(source="image", widths=(400, 800, 1200, 1600))

    def __str__(self) -> str:
        return self.alt or self.image.name or ""


class SlugRedirect(TimestampedModel):
    """Former slug of a product, category or collection, redirected to its page."""

    old_slug = models.SlugField(max_length=255)
    product = models.ForeignKey(
        Product,
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name="old_slugs",
    )
    category = models.ForeignKey(
        Category,
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name="old_slugs",
    )
    collection = models.ForeignKey(
        Collection,
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name="old_slugs",
    )

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=Q(
                    product__isnull=False,
                    category__isnull=True,
                    collection__isnull=True,
                )
                | Q(
                    product__isnull=True,
                    category__isnull=False,
                    collection__isnull=True,
                )
                | Q(
                    product__isnull=True,
                    category__isnull=True,
                    collection__isnull=False,
                ),
                name="catalog_slugredirect_one_target",
            ),
            models.UniqueConstraint(
                fields=["old_slug"],
                condition=Q(product__isnull=False),
                name="catalog_slugredirect_unique_product_slug",
            ),
            models.UniqueConstraint(
                fields=["old_slug"],
                condition=Q(category__isnull=False),
                name="catalog_slugredirect_unique_category_slug",
            ),
            models.UniqueConstraint(
                fields=["old_slug"],
                condition=Q(collection__isnull=False),
                name="catalog_slugredirect_unique_collection_slug",
            ),
        ]

    def __str__(self) -> str:
        return self.old_slug
