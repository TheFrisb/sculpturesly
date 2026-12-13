from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models

from common.models import TimestampedModel

MAX_RATING = 5


class ReviewInvite(TimestampedModel):
    order = models.OneToOneField(
        "orders.Order", on_delete=models.CASCADE, related_name="review_invite"
    )
    token = models.CharField(max_length=64, unique=True)

    def __str__(self) -> str:
        return f"Invite for order {self.order_id}"


class Review(TimestampedModel):
    class Status(models.TextChoices):
        PENDING = "pending"
        PUBLISHED = "published"
        REJECTED = "rejected"

    product = models.ForeignKey(
        "catalog.Product", on_delete=models.CASCADE, related_name="reviews"
    )
    order_line = models.OneToOneField(
        "orders.OrderLine", on_delete=models.CASCADE, related_name="review"
    )
    rating = models.PositiveSmallIntegerField(
        validators=[MinValueValidator(1), MaxValueValidator(MAX_RATING)]
    )
    title = models.CharField(max_length=120, blank=True)
    body = models.TextField(max_length=2000, blank=True)
    author_name = models.CharField(max_length=60)
    status = models.CharField(
        max_length=16, choices=Status.choices, default=Status.PENDING
    )
    published_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-published_at", "-pk"]
        indexes = [models.Index(fields=["product", "status"])]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(rating__gte=1, rating__lte=MAX_RATING),
                name="reviews_review_rating_range",
            ),
            models.CheckConstraint(
                condition=~models.Q(status="published")
                | models.Q(published_at__isnull=False),
                name="reviews_review_published_has_date",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.rating}/{MAX_RATING} for product {self.product_id}"


class ReviewOptOut(TimestampedModel):
    email = models.EmailField(unique=True)

    def __str__(self) -> str:
        return self.email
