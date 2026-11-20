from django.db import models

from common.models import TimestampedModel


class Subscriber(TimestampedModel):
    email = models.EmailField(unique=True)
    token = models.CharField(max_length=64, unique=True)
    confirmed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at", "-pk"]

    def __str__(self) -> str:
        return self.email
