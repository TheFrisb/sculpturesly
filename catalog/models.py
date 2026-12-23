from __future__ import annotations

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


class Category(TimestampedModel, SortableModel):
    parent = models.ForeignKey(
        "self",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="children",
    )
    name = models.CharField(max_length=255)
    slug = models.SlugField(max_length=255, unique=True)
    is_active = models.BooleanField(default=True)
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
        help_text="The words of search_vector as text, for typo-tolerant matching.",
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


class Collection(TimestampedModel):
    name = models.CharField(max_length=255)
    slug = models.SlugField(max_length=255, unique=True)
    is_published = models.BooleanField(default=False)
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
    products = models.ManyToManyField(
        Product, through="CollectionProduct", related_name="collections", blank=True
    )

    class Meta:
        ordering = ["name"]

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
    """Former slug of a product or category, redirected to its current URL."""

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

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=Q(product__isnull=False, category__isnull=True)
                | Q(product__isnull=True, category__isnull=False),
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
        ]

    def __str__(self) -> str:
        return self.old_slug
