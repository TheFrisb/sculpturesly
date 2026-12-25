"""The days of the Journal, by the clock of the place where it is written."""

from datetime import date, datetime
from zoneinfo import ZoneInfo

from django.utils import timezone

ZONE = ZoneInfo("Europe/Sofia")


def read_clock(*, moment: datetime) -> datetime:
    """Return a moment as the clock shows it where the Journal is written."""
    return timezone.localtime(moment, ZONE)


def get_today() -> date:
    """Return the day it is where the Journal is written."""
    return timezone.localdate(timezone=ZONE)
