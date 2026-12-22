from django.contrib import admin, messages
from django.db.models import QuerySet
from django.http import HttpRequest

from common.admin import NoAddMixin, ReadOnlyMixin
from reviews.models import Review, ReviewOptOut
from reviews.services import publish_review, reject_review


@admin.register(Review)
class ReviewAdmin(NoAddMixin, admin.ModelAdmin):
    list_display = ["product", "rating", "title", "author_name", "status", "created_at"]
    list_filter = ["status", "rating"]
    list_select_related = ["product"]
    search_fields = ["product__name", "title", "body", "author_name"]
    date_hierarchy = "created_at"
    readonly_fields = [
        "product",
        "order_line",
        "rating",
        "title",
        "body",
        "author_name",
        "status",
        "published_at",
        "created_at",
    ]
    actions = ["publish", "reject"]

    @admin.action(description="Publish the selected reviews", permissions=["change"])
    def publish(self, request: HttpRequest, queryset: QuerySet[Review]) -> None:
        reviews = list(queryset)
        for review in reviews:
            publish_review(review=review)
        self.message_user(
            request, f"Published {len(reviews)} review(s).", messages.SUCCESS
        )

    @admin.action(description="Reject the selected reviews", permissions=["change"])
    def reject(self, request: HttpRequest, queryset: QuerySet[Review]) -> None:
        reviews = list(queryset)
        for review in reviews:
            reject_review(review=review)
        self.message_user(
            request, f"Rejected {len(reviews)} review(s).", messages.SUCCESS
        )


@admin.register(ReviewOptOut)
class ReviewOptOutAdmin(ReadOnlyMixin, admin.ModelAdmin):
    list_display = ["email", "created_at"]
    search_fields = ["email"]
    readonly_fields = ["email", "created_at"]
