import json
from typing import Any
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from django.conf import settings

from common.http import TOO_MANY_REQUESTS

TIMEOUT_SECONDS = 10
USER_AGENT = "shop-notifications/1.0"
TITLE_LIMIT = 256
DESCRIPTION_LIMIT = 4096
FIELD_LIMIT = 1024
MAX_FIELDS = 25
DEFAULT_RETRY_SECONDS = 5.0

GREEN = 0x2E7D32
BLUE = 0x1565C0
GREY = 0x607D8B
ORANGE = 0xEF6C00
RED = 0xC62828


class DiscordRateLimitedError(Exception):
    """Discord refused the message for now; retry_after holds the wait in seconds."""

    def __init__(self, *, retry_after: float) -> None:
        super().__init__(f"Discord rate limit, retry in {retry_after}s")
        self.retry_after = retry_after


def build_embed(
    *,
    title: str,
    color: int,
    fields: dict[str, Any] | None = None,
    description: str = "",
    url: str = "",
) -> dict[str, Any]:
    """Return a Discord embed, cut to Discord's length limits.

    Args:
        title: Headline of the message.
        color: Colour of the bar beside it, as an RGB integer.
        fields: Label and value pairs shown as a grid; empty values are left out.
        description: Text under the headline.
        url: Address the headline links to.
    """
    embed: dict[str, Any] = {"title": title[:TITLE_LIMIT], "color": color}
    if description:
        embed["description"] = description[:DESCRIPTION_LIMIT]
    if url:
        embed["url"] = url
    shown = [
        {"name": name, "value": str(value)[:FIELD_LIMIT], "inline": True}
        for name, value in (fields or {}).items()
        if str(value)
    ]
    if shown:
        embed["fields"] = shown[:MAX_FIELDS]
    return embed


def link(*, label: str, url: str) -> str:
    """Return label as a Markdown link to url, or "" without a url."""
    return f"[{label}]({url})" if url else ""


def send_message(*, payload: dict[str, Any]) -> float:
    """Post one message to the Discord webhook; nothing while its URL is unset.

    Names in the message never ping anyone.

    Args:
        payload: Body of Discord's execute-webhook call, such as its embeds.

    Returns:
        Seconds to wait before the next message: Discord's reset time when this
        message used up the webhook's allowance, else 0.

    Raises:
        DiscordRateLimitedError: when Discord answers 429; the message was not
            posted, and retry_after says when to send it again.
        OSError: when Discord cannot be reached or refuses the message.
    """
    if not settings.DISCORD_WEBHOOK_URL:
        return 0
    request = Request(
        settings.DISCORD_WEBHOOK_URL,
        data=json.dumps({**payload, "allowed_mentions": {"parse": []}}).encode(),
        headers={"Content-Type": "application/json", "User-Agent": USER_AGENT},
    )
    try:
        with urlopen(request, timeout=TIMEOUT_SECONDS) as response:
            if response.headers.get("X-RateLimit-Remaining") != "0":
                return 0
            return _seconds(response.headers.get("X-RateLimit-Reset-After"))
    except HTTPError as exc:
        if exc.code != TOO_MANY_REQUESTS:
            raise
        raise DiscordRateLimitedError(
            retry_after=_seconds(exc.headers.get("Retry-After"))
        ) from exc


def _seconds(value: str | None) -> float:
    """Return a header's seconds as a number, or the default when unreadable."""
    try:
        return float(value or "")
    except ValueError:
        return DEFAULT_RETRY_SECONDS
