from django.contrib import admin
from django.db.models import QuerySet
from django.utils import timezone

from common.admin import ReadOnlyMixin
from common.tasks import enqueue_on_commit
from mailer.models import OutboundEmail
from mailer.services import ERASED_BODY
from mailer.tasks import deliver_email_task


@admin.register(OutboundEmail)
class OutboundEmailAdmin(ReadOnlyMixin, admin.ModelAdmin):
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

    @admin.action(description="Send again (failed emails only)", permissions=["view"])
    def send_again(self, request, queryset: QuerySet[OutboundEmail]) -> None:
        failed = queryset.filter(status=OutboundEmail.Status.FAILED)
        erased = failed.filter(body_text=ERASED_BODY).count()
        waiting = failed.exclude(body_text=ERASED_BODY)
        ids = list(waiting.values_list("pk", flat=True))
        now = timezone.now()
        waiting.update(retry_at=now, last_updated_at=now)
        for email_id in ids:
            enqueue_on_commit(deliver_email_task, email_id=email_id)
        message = f"Queued {len(ids)} failed email(s)."
        if erased:
            message += f" The text of {erased} was erased, so they can't be sent."
        self.message_user(request, message)
