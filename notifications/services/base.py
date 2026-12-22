from collections.abc import Callable
from datetime import datetime
from functools import wraps
from typing import Any

from django.conf import settings
from django.urls import reverse
from django.utils import timezone

from common.seo import absolute_url
from common.tasks import enqueue_on_commit
from notifications import tasks
from notifications.discord import build_embed


def when_on(notify: Callable[..., None]) -> Callable[..., None]:
    """Skip a notify_* function entirely while DISCORD_WEBHOOK_URL is unset."""

    @wraps(notify)
    def wrapped(**kwargs: Any) -> None:
        if settings.DISCORD_WEBHOOK_URL:
            notify(**kwargs)

    return wrapped


def send_embed(**embed: Any) -> None:
    """Queue one Discord embed on commit, built by build_embed."""
    enqueue_on_commit(
        tasks.send_discord_message_task, payload={"embeds": [build_embed(**embed)]}
    )


def format_growth(*, new: int, total: int) -> str:
    """Return a day's new rows and the total, such as "+3, 214 in all"."""
    return f"+{new}, {total} in all"


def format_age(moment: datetime) -> str:
    """Return the age of moment in whole days, such as "4 days ago"."""
    days = (timezone.now() - moment).days
    return "today" if days < 1 else f"{days} day{'' if days == 1 else 's'} ago"


def admin_url(name: str, pk: int) -> str:
    """Return the absolute URL of an object's admin change page."""
    return absolute_url(reverse(name, args=[pk]))


def order_url(pk: int) -> str:
    """Return the absolute URL of an order's admin change page."""
    return admin_url("admin:orders_order_change", pk)


def list_url(name: str, query: str) -> str:
    """Return the absolute URL of an admin list filtered by a query string."""
    return absolute_url(f"{reverse(name)}?{query}")
