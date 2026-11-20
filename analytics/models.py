from __future__ import annotations

from django.db import models

from common.models import TimestampedModel


class OrderVisitor(TimestampedModel):
    order = models.OneToOneField(
        "orders.Order", on_delete=models.CASCADE, related_name="visitor"
    )
    distinct_id = models.CharField(max_length=200)
    session_id = models.CharField(max_length=64, blank=True)

    def __str__(self) -> str:
        return f"{self.order_id} {self.distinct_id}"
