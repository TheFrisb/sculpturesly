from django.db import models

from common.models import TimestampedModel


class OutboundEmail(TimestampedModel):
    class Status(models.TextChoices):
        QUEUED = "queued"
        SENT = "sent"
        FAILED = "failed"
        BOUNCED = "bounced"
        COMPLAINED = "complained"

    to = models.EmailField()
    template = models.CharField(max_length=100)
    subject = models.CharField(max_length=255)
    body_text = models.TextField()
    body_html = models.TextField(blank=True)
    status = models.CharField(
        max_length=10, choices=Status.choices, default=Status.QUEUED
    )
    provider_message_id = models.CharField(max_length=255, blank=True)
    error = models.TextField(blank=True)
    sent_at = models.DateTimeField(null=True, blank=True)
    is_sensitive = models.BooleanField(
        default=False,
        db_default=False,
        help_text="Holds a one-time link; its body is erased once it is sent.",
    )
    attempts = models.PositiveSmallIntegerField(default=0, db_default=0)
    retry_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="When a delivery that failed for a passing reason is tried again.",
    )
    failure_alerted_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="When Discord was told that this email was given up on.",
    )

    class Meta:
        ordering = ["-created_at", "-pk"]
        indexes = [
            models.Index(fields=["status", "created_at"]),
            models.Index(fields=["status", "retry_at"]),
            models.Index(fields=["provider_message_id"]),
            models.Index(fields=["to", "template", "created_at"]),
        ]

    def __str__(self) -> str:
        return f"{self.template} -> {self.to}"
