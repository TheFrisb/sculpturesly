import json
from unittest.mock import patch

from django.test import SimpleTestCase, override_settings

from analytics.conversions import Conversion, ConversionEvent, Person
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
