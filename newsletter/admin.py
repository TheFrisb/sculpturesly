import csv
import logging

from django.contrib import admin
from django.db.models import QuerySet
from django.http import HttpResponse

from common.admin import ReadOnlyMixin
from newsletter.models import StockAlert, Subscriber

logger = logging.getLogger(__name__)


@admin.register(Subscriber)
class SubscriberAdmin(ReadOnlyMixin, admin.ModelAdmin):
    list_display = ["email", "confirmed_at", "created_at"]
    list_filter = [("confirmed_at", admin.EmptyFieldListFilter)]
    search_fields = ["email"]
    date_hierarchy = "created_at"
    actions = ["export_confirmed"]

    @admin.action(
        description="Export the confirmed addresses as CSV", permissions=["view"]
    )
    def export_confirmed(self, request, queryset: QuerySet[Subscriber]) -> HttpResponse:
        response = HttpResponse(
            content_type="text/csv",
            headers={"Content-Disposition": 'attachment; filename="subscribers.csv"'},
        )
        writer = csv.writer(response)
        writer.writerow(["email", "confirmed_at"])
        confirmed = list(
            queryset.exclude(confirmed_at=None)
            .order_by("confirmed_at")
            .values_list("email", "confirmed_at")
        )
        for email, confirmed_at in confirmed:
            writer.writerow([email, confirmed_at.isoformat()])
        logger.info(
            "User %s exported %s newsletter address(es)",
            request.user.pk,
            len(confirmed),
        )
        return response


@admin.register(StockAlert)
class StockAlertAdmin(ReadOnlyMixin, admin.ModelAdmin):
    list_display = ["email", "variant", "confirmed_at", "created_at"]
    list_filter = [("confirmed_at", admin.EmptyFieldListFilter)]
    list_select_related = ["variant__product"]
    search_fields = ["email", "variant__sku", "variant__product__name"]
    date_hierarchy = "created_at"
    readonly_fields = ["email", "variant", "confirmed_at", "created_at"]
