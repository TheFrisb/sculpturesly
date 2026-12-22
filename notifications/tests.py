from datetime import timedelta
from email.message import Message
from unittest.mock import patch
from urllib.error import HTTPError, URLError

from django.core.cache import cache
from django.test import SimpleTestCase
from django.utils import timezone

from notifications.discord import DiscordRateLimitedError
from notifications.tasks import MAX_ATTEMPTS, PAUSE_KEY, send_discord_message_task

PAYLOAD = {"embeds": [{"title": "Order 1 paid"}]}


class SendDiscordMessageTests(SimpleTestCase):
    def setUp(self) -> None:
        cache.delete(PAUSE_KEY)
        self.addCleanup(cache.delete, PAUSE_KEY)

    def send(self, error: Exception, *, attempt: int = 1) -> list[tuple]:
        """Return when, and with which arguments, a failed message is queued again."""
        with (
            patch("notifications.tasks.send_message", side_effect=error),
            patch.object(type(send_discord_message_task), "using") as using,
        ):
            send_discord_message_task.call(payload=PAYLOAD, attempt=attempt)
        return [
            (using.call_args.kwargs["run_after"] - timezone.now(), queued.kwargs)
            for queued in using.return_value.enqueue.call_args_list
        ]

    def test_an_outage_is_retried_with_a_doubling_wait(self) -> None:
        for attempt, minutes in ((1, 1), (2, 2), (3, 4), (4, 8)):
            with self.subTest(attempt=attempt):
                ((wait, arguments),) = self.send(URLError("down"), attempt=attempt)
                self.assertAlmostEqual(
                    wait, timedelta(minutes=minutes), delta=timedelta(seconds=5)
                )
                self.assertEqual(
                    arguments, {"payload": PAYLOAD, "attempt": attempt + 1}
                )

    def test_a_refused_message_and_the_last_attempt_are_dropped(self) -> None:
        refused = HTTPError("https://discord.example", 400, "Bad", Message(), None)
        self.addCleanup(refused.close)
        for error, attempt in ((refused, 1), (URLError("down"), MAX_ATTEMPTS)):
            with (
                self.subTest(error=error),
                self.assertLogs("notifications.tasks", "WARNING") as logs,
            ):
                self.assertEqual(self.send(error, attempt=attempt), [])
                self.assertIn(f"dropped on attempt {attempt}", logs.output[0])

    def test_a_rate_limit_holds_every_message_and_costs_no_attempt(self) -> None:
        limited = DiscordRateLimitedError(retry_after=30)
        for error in (limited, AssertionError("sent during the pause")):
            with self.subTest(error=error):
                ((wait, arguments),) = self.send(error, attempt=2)
                self.assertAlmostEqual(
                    wait, timedelta(seconds=30), delta=timedelta(seconds=5)
                )
                self.assertEqual(arguments, {"payload": PAYLOAD, "attempt": 2})
