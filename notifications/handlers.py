import logging
import time
import traceback
from pathlib import Path
from typing import Any

from django.conf import settings
from redis import RedisError

from notifications.discord import RED, build_embed

THROTTLE_SECONDS = 600


class DiscordHandler(logging.Handler):
    """Send logged errors to the Discord channel, each kind once per throttle window.

    The message names the logger, the exception class and where it was raised. The
    log line's arguments and the traceback stay out, as they can hold customer
    data. A record logged with extra={"discord": False} is skipped, as is anything
    this app logs itself.
    """

    def __init__(self, level: int | str = logging.NOTSET) -> None:
        super().__init__(level)
        self.last_sent: dict[tuple[str, str, str], float] = {}

    def emit(self, record: logging.LogRecord) -> None:
        """Queue the record's message unless it is skipped or throttled.

        An unreachable task queue is reported the way logging reports its own
        failures, so logging an error never raises.
        """
        try:
            if self._is_wanted(record):
                self._enqueue(record)
        except (OSError, RedisError):
            self.handleError(record)

    def _is_wanted(self, record: logging.LogRecord) -> bool:
        """Return whether the record should be sent, and note the time when so."""
        if (
            not settings.DISCORD_WEBHOOK_URL
            or record.name.startswith("notifications")
            or not getattr(record, "discord", True)
        ):
            return False
        key = (record.name, _kind(record), _template(record))
        now = time.monotonic()
        if now - self.last_sent.get(key, -THROTTLE_SECONDS) < THROTTLE_SECONDS:
            return False
        self.last_sent[key] = now
        return True

    def _enqueue(self, record: logging.LogRecord) -> None:
        """Queue the record as an embed, without waiting for a commit."""
        from notifications.tasks import send_discord_message_task

        fields: dict[str, Any] = {"Logger": record.name, "Where": _location(record)}
        template = _template(record)
        if any(map(str.isalpha, template)):
            fields["Message"] = template
        kind = _kind(record)
        title = f"Error: {kind}" if kind else "Error logged"
        embed = build_embed(title=title, color=RED, fields=fields)
        send_discord_message_task.enqueue(payload={"embeds": [embed]})


def _kind(record: logging.LogRecord) -> str:
    """Return the logged exception's class name, or "" without one."""
    if record.exc_info and record.exc_info[0]:
        return record.exc_info[0].__name__
    return ""


def _template(record: logging.LogRecord) -> str:
    """Return the log line before its arguments are filled in."""
    return record.msg if isinstance(record.msg, str) else ""


def _location(record: logging.LogRecord) -> str:
    """Return file:line and function of the raise, or of the log call without one."""
    path, line, function = record.pathname, record.lineno, record.funcName
    if record.exc_info and record.exc_info[2]:
        frame = traceback.extract_tb(record.exc_info[2])[-1]
        path, line, function = frame.filename, frame.lineno, frame.name
    if Path(path).is_relative_to(settings.BASE_DIR):
        path = str(Path(path).relative_to(settings.BASE_DIR))
    return f"{path}:{line} in {function}"
