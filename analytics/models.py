from __future__ import annotations

from django.contrib.postgres.fields import ArrayField
from django.db import models

from common.models import TimestampedModel


class OrderVisitor(TimestampedModel):
    order = models.OneToOneField(
        "orders.Order", on_delete=models.CASCADE, related_name="visitor"
    )
    distinct_id = models.CharField(max_length=200, blank=True)
    session_id = models.CharField(max_length=64, blank=True)
    has_ads_consent = models.BooleanField(
        default=False,
        help_text="The visitor allowed ad measurement and the purchase is still to "
        "be reported to the ad platforms.",
    )
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    user_agent = models.CharField(max_length=500, blank=True)
    fbp = models.CharField(max_length=200, blank=True)
    fbc = models.CharField(max_length=500, blank=True)
    ttp = models.CharField(max_length=200, blank=True)
    ttclid = models.CharField(max_length=500, blank=True)
    epik = models.CharField(
        max_length=500, blank=True, db_default="", help_text="Pinterest's click id."
    )
    utm_source = models.CharField(max_length=100, blank=True, db_default="")
    utm_medium = models.CharField(max_length=100, blank=True, db_default="")
    utm_campaign = models.CharField(max_length=100, blank=True, db_default="")
    referrer = models.CharField(
        max_length=255, blank=True, db_default="", help_text="Site the visit came from."
    )
    reported_platforms = ArrayField(
        models.CharField(max_length=20),
        default=list,
        db_default=[],
        blank=True,
        help_text="Ad platforms that have the purchase.",
    )
    ads_platforms = ArrayField(
        models.CharField(max_length=20),
        default=list,
        db_default=[],
        blank=True,
        help_text="Ad platforms the visitor allowed to measure the purchase.",
    )
    report_retried_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="When the purchase was queued again for the platforms lacking it.",
    )

    def __str__(self) -> str:
        return f"{self.order_id} {self.distinct_id}"
