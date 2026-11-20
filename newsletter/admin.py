import csv

from django.contrib import admin
from django.db.models import QuerySet
from django.http import HttpRequest, HttpResponse

from newsletter.models import Subscriber


@admin.register(Subscriber)
class SubscriberAdmin(admin.ModelAdmin):
    list_display = ["email", "confirmed_at", "created_at"]
    list_filter = [("confirmed_at", admin.EmptyFieldListFilter)]
    search_fields = ["email"]
    date_hierarchy = "created_at"
    actions = ["export_confirmed"]

    def has_add_permission(self, request: HttpRequest) -> bool:
        return False

    def has_change_permission(
        self, request: HttpRequest, obj: Subscriber | None = None
    ) -> bool:
        return False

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
        for email, confirmed_at in (
            queryset.exclude(confirmed_at=None)
            .order_by("confirmed_at")
            .values_list("email", "confirmed_at")
        ):
            writer.writerow([email, confirmed_at.isoformat()])
        return response
