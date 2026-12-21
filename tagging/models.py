from django.db import models

from common.models import TimestampedModel

NAME_LENGTH = 80


class Tag(TimestampedModel):
    class Kind(models.TextChoices):
        MATERIAL = "material"
        SUBJECT = "subject"
        OBJECT = "object"
        STYLE = "style"
        THEME = "theme"
        COLOUR = "colour"
        USE = "use"
        NOTE = "note"

    kind = models.CharField(
        max_length=20,
        choices=Kind.choices,
        default=Kind.NOTE,
        help_text="What the tag says about a piece. Note is for your own labels; "
        "the model fills the other kinds.",
    )
    name = models.CharField(max_length=NAME_LENGTH)
    slug = models.SlugField(max_length=NAME_LENGTH)
    products = models.ManyToManyField(
        "catalog.Product", through="ProductTag", related_name="tags", blank=True
    )

    class Meta:
        ordering = ["kind", "name"]
        constraints = [
            models.UniqueConstraint(
                fields=["kind", "slug"], name="tagging_tag_unique_slug_per_kind"
            )
        ]

    def __str__(self) -> str:
        return f"{self.kind}: {self.name}"


class ProductTag(TimestampedModel):
    class Source(models.TextChoices):
        MODEL = "model"
        STAFF = "staff"

    product = models.ForeignKey(
        "catalog.Product", on_delete=models.CASCADE, related_name="product_tags"
    )
    tag = models.ForeignKey(Tag, on_delete=models.CASCADE, related_name="product_tags")
    source = models.CharField(
        max_length=10,
        choices=Source.choices,
        default=Source.STAFF,
        help_text="Who gave the product this tag. A new run of the model replaces "
        "only the tags the model gave.",
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["product", "tag"], name="tagging_producttag_unique"
            )
        ]
        indexes = [models.Index(fields=["tag", "product"])]

    def __str__(self) -> str:
        return f"{self.product_id} -> {self.tag_id}"
