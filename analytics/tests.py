import json
from unittest.mock import patch

from django.test import SimpleTestCase, override_settings

from analytics.conversions import Conversion, ConversionEvent, Person
from analytics.feeds import FEED_FIELDS, build_feed
from analytics.tiktok import send_event
from common.http import OutboundError

EVENT = ConversionEvent(
    name=Conversion.CONTACT, id="1", time=0, url="https://example.com", person=Person()
)


@override_settings(TIKTOK_PIXEL_ENABLED=True, TIKTOK_PIXEL_ID="1")
class TikTokTests(SimpleTestCase):
    def test_only_a_known_refusal_is_permanent(self) -> None:
        for code, is_transient in ((40002, False), (40105, False), (40100, True)):
            with self.subTest(code=code):
                answer = json.dumps({"code": code, "message": "No"}).encode()
                with (
                    patch("analytics.tiktok.post_json", return_value=answer),
                    self.assertRaises(OutboundError) as caught,
                ):
                    send_event(event=EVENT)
                self.assertEqual(caught.exception.is_transient, is_transient)


class FeedTests(SimpleTestCase):
    def test_adult_products_are_only_in_the_feeds_that_flag_them(self) -> None:
        rows = [
            {
                **dict.fromkeys(FEED_FIELDS, ""),
                "id": sku,
                "availability": "in stock",
                "identifier_exists": "no",
                "shipping_weight": "1 kg",
                "shipping": {},
                "adult": is_adult,
            }
            for sku, is_adult in (("HERON", False), ("NUDE", True))
        ]
        for platform, adult in (
            ("meta", None),
            ("tiktok", None),
            ("google", "yes"),
            ("pinterest", "true"),
        ):
            with (
                self.subTest(platform=platform),
                patch("analytics.feeds.list_feed_rows", return_value=rows),
            ):
                header, table = build_feed(platform=platform)
                cells = {row[0]: dict(zip(header, row, strict=True)) for row in table}
                self.assertIn("HERON", cells)
                self.assertEqual("NUDE" in cells, adult is not None)
                if adult is not None:
                    self.assertEqual(cells["NUDE"]["adult"], adult)
