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
    """Logging handler that posts errors to Discord, throttled per kind of error.

    Each process sends a kind at most once per THROTTLE_SECONDS, with a count of the
    records suppressed since. Log arguments and tracebacks are omitted because they can
    hold customer data. Skips records logged with extra={"discord": False} and records
    from the notifications app.
    """

    def __init__(self, level: int | str = logging.NOTSET) -> None:
        super().__init__(level)
        self.last_sent: dict[tuple[str, str, str], float] = {}
        self.held_back: dict[tuple[str, str, str], int] = {}

    def emit(self, record: logging.LogRecord) -> None:
        """Queue the record's message unless it is skipped or throttled.

        A queue connection failure goes to handleError instead of being raised.
        """
        try:
            if self._is_wanted(record):
                self._enqueue(record)
        except (OSError, RedisError):
            self.handleError(record)

    def _is_wanted(self, record: logging.LogRecord) -> bool:
        """Return whether to send the record, updating the throttle state."""
        if (
            not settings.DISCORD_WEBHOOK_URL
            or record.name.startswith("notifications")
            or not getattr(record, "discord", True)
        ):
            return False
        key = _key(record)
        now = time.monotonic()
        if now - self.last_sent.get(key, -THROTTLE_SECONDS) < THROTTLE_SECONDS:
            self.held_back[key] = self.held_back.get(key, 0) + 1
            return False
        self.last_sent[key] = now
        return True

    def _enqueue(self, record: logging.LogRecord) -> None:
        """Queue the record as an embed immediately, not on commit."""
        from notifications.tasks import send_discord_message_task

        fields: dict[str, Any] = {
            "Logger": record.name,
            "Where": _location(record),
            "Through": _entry(record),
        }
        template = _template(record)
        if any(map(str.isalpha, template)):
            fields["Message"] = template
        held_back = self.held_back.pop(_key(record), 0)
        if held_back:
            fields["Held back"] = f"{held_back} more since the last message"
        kind = _kind(record)
        title = f"Error: {kind}" if kind else "Error logged"
        embed = build_embed(title=title, color=RED, fields=fields)
        send_discord_message_task.enqueue(payload={"embeds": [embed]})


def _key(record: logging.LogRecord) -> tuple[str, str, str]:
    """Return the throttle key that identifies the record's kind of error."""
    return (record.name, _kind(record), _template(record))


def _entry(record: logging.LogRecord) -> str:
    """Return the view or task the error came through, or "" when unknown.

    A request's error gives the view name, such as "checkout:checkout"; any other gives
    the first project task function in its traceback.
    """
    match = getattr(getattr(record, "request", None), "resolver_match", None)
    if match is not None:
        return match.view_name
    if record.exc_info and record.exc_info[2]:
        for frame in traceback.extract_tb(record.exc_info[2]):
            path = Path(frame.filename)
            if path.name == "tasks.py" and path.is_relative_to(settings.BASE_DIR):
                relative = path.relative_to(settings.BASE_DIR)
                if not relative.parts[0].startswith("."):
                    return f"{relative.parts[0]}.tasks.{frame.name}"
    return ""


def _kind(record: logging.LogRecord) -> str:
    """Return the logged exception's class name, or "" without one."""
    if record.exc_info and record.exc_info[0]:
        return record.exc_info[0].__name__
    return ""


def _template(record: logging.LogRecord) -> str:
    """Return the log message before argument interpolation."""
    return record.msg if isinstance(record.msg, str) else ""


def _location(record: logging.LogRecord) -> str:
    """Return file:line and function of the raise, else of the log call."""
    path, line, function = record.pathname, record.lineno, record.funcName
    if record.exc_info and record.exc_info[2]:
        frame = traceback.extract_tb(record.exc_info[2])[-1]
        path, line, function = frame.filename, frame.lineno, frame.name
    if Path(path).is_relative_to(settings.BASE_DIR):
        path = str(Path(path).relative_to(settings.BASE_DIR))
    return f"{path}:{line} in {function}"
