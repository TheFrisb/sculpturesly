from django.contrib import admin
from django.http import HttpRequest

from mailer.models import OutboundEmail


@admin.register(OutboundEmail)
class OutboundEmailAdmin(admin.ModelAdmin):
    list_display = ["to", "template", "subject", "status", "created_at", "sent_at"]
    list_filter = ["status", "template"]
    search_fields = ["to", "subject", "provider_message_id"]
    date_hierarchy = "created_at"

    def has_add_permission(self, request: HttpRequest) -> bool:
        return False

    def has_change_permission(
        self, request: HttpRequest, obj: OutboundEmail | None = None
    ) -> bool:
        return False
