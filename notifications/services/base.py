from collections.abc import Callable
from datetime import datetime
from functools import wraps
from typing import Any

from django.conf import settings
from django.urls import reverse
from django.utils import timezone

from common.tasks import enqueue_on_commit
from notifications import tasks
from notifications.discord import build_embed


def when_on(notify: Callable[..., None]) -> Callable[..., None]:
    """Make a notify_* function do nothing, queries included, while the URL is unset."""

    @wraps(notify)
    def wrapped(**kwargs: Any) -> None:
        if settings.DISCORD_WEBHOOK_URL:
            notify(**kwargs)

    return wrapped


def send_embed(**embed: Any) -> None:
    """Queue one embed for the channel on commit."""
    enqueue_on_commit(
        tasks.send_discord_message_task, payload={"embeds": [build_embed(**embed)]}
    )


def format_growth(*, new: int, total: int) -> str:
    """Return a day's new rows beside the total, such as "+3, 214 in all"."""
    return f"+{new}, {total} in all"


def format_age(moment: datetime) -> str:
    """Return how long ago moment was, in whole days, such as "4 days ago"."""
    days = (timezone.now() - moment).days
    return "today" if days < 1 else f"{days} day{'' if days == 1 else 's'} ago"


def admin_url(name: str, pk: int) -> str:
    """Return the absolute address of an object's admin change page."""
    return settings.SITE_URL + reverse(name, args=[pk])


def order_url(pk: int) -> str:
    """Return the absolute address of an order's page in the admin."""
    return admin_url("admin:orders_order_change", pk)


def list_url(name: str, query: str) -> str:
    """Return the absolute address of an admin list, filtered by query."""
    return f"{settings.SITE_URL}{reverse(name)}?{query}"
