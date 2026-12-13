from django.contrib import admin
from django.db.models import QuerySet
from django.http import HttpRequest

from mailer.models import OutboundEmail
from mailer.services import deliver_email


@admin.register(OutboundEmail)
class OutboundEmailAdmin(admin.ModelAdmin):
    list_display = [
        "to",
        "template",
        "subject",
        "status",
        "attempts",
        "created_at",
        "sent_at",
    ]
    list_filter = ["status", "template"]
    search_fields = ["to", "subject", "provider_message_id"]
    date_hierarchy = "created_at"
    actions = ["send_again"]

    def has_add_permission(self, request: HttpRequest) -> bool:
        return False

    def has_change_permission(
        self, request: HttpRequest, obj: OutboundEmail | None = None
    ) -> bool:
        return False

    @admin.action(description="Send again (failed emails only)", permissions=["view"])
    def send_again(self, request, queryset: QuerySet[OutboundEmail]) -> None:
        failed = queryset.filter(status=OutboundEmail.Status.FAILED)
        sent = sum(
            deliver_email(email=email).status == OutboundEmail.Status.SENT
            for email in failed
        )
        self.message_user(request, f"Sent {sent} of {len(failed)} failed emails.")
