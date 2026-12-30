import json
from unittest.mock import patch

from django.contrib.auth.models import AnonymousUser
from django.contrib.sessions.backends.signed_cookies import SessionStore
from django.core.files.base import ContentFile
from django.http import HttpRequest, HttpResponse
from django.test import RequestFactory, SimpleTestCase, TestCase, override_settings
from django.urls import reverse

from analytics.campaigns import SESSION_KEY, remember_campaign
from analytics.conversions import Conversion, ConversionEvent, Person
from analytics.feeds import EXTRA_FIELDS, FEED_FIELDS, build_feed, list_feed_rows
from analytics.pixels import (
    ads_purpose,
    has_ads_consent,
    has_consent,
    track_conversion,
)
from analytics.tiktok import send_event
from catalog.models import ProductImage
from catalog.testing import make_piece
from common.http import OutboundError
from common.testing import page_settings, png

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
                **{field: "" for fields in EXTRA_FIELDS.values() for field in fields},
                "availability": "in stock",
                "shipping": {},
                "main_color": "",
                "is_ai_written": True,
                "is_nude": False,
                "adult": is_adult,
            }
            for sku, is_adult in (("HERON", False), ("NUDE", True))
        ]
        for platform, adult in (
            ("meta", None),
            ("tiktok", None),
            ("google", "yes"),
            ("pinterest", "true"),
            ("bing", None),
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


@page_settings
class FeedRowTests(TestCase):
    def test_a_piece_left_out_of_collections_is_in_no_feed(self) -> None:
        for name, is_out in (("Heron", False), ("Caricature", True)):
            piece = make_piece(name, is_out_of_collections=is_out)
            ProductImage.objects.create(
                product=piece, image=ContentFile(png(), name="photo.png")
            )
        self.assertEqual([row["id"] for row in list_feed_rows()], ["heron"])


CAMPAIGN = {"utm_source": "news", "utm_medium": "email", "referrer": "example.com"}
only_meta = override_settings(
    META_PIXEL_ENABLED=True,
    META_PIXEL_ID="1",
    TIKTOK_PIXEL_ENABLED=False,
    PINTEREST_TAG_ENABLED=False,
)


def visit(cookie: str | None) -> HttpRequest:
    """Return a request carrying cookie as the banner's answer, or none."""
    request = RequestFactory().get("/")
    if cookie is not None:
        request.COOKIES["consent"] = cookie
    request.session = SessionStore()
    return request


@only_meta
class ConsentTests(SimpleTestCase):
    def test_only_a_yes_in_the_cookie_allows_a_purpose(self) -> None:
        self.assertEqual(ads_purpose(), "ads-meta")
        for cookie, statistics, ads in (
            (None, False, False),
            ("", False, False),
            ("statistics.ads-meta", True, True),
            ("statistics.no-ads-meta", True, False),
            ("no-statistics.ads-meta", False, True),
            ("no-statistics.no-ads-meta", False, False),
        ):
            with self.subTest(cookie=cookie):
                request = visit(cookie)
                self.assertEqual(has_consent(request, "statistics"), statistics)
                self.assertEqual(has_ads_consent(request), ads)

    def test_a_yes_to_other_platforms_does_not_cover_those_on_now(self) -> None:
        self.assertFalse(has_ads_consent(visit("statistics.ads-meta-pinterest")))
        self.assertFalse(has_ads_consent(visit("ads")))


@only_meta
class CampaignTests(TestCase):
    landing = "https://testserver/?utm_source=news&utm_medium=email"

    def test_no_campaign_is_kept_without_a_yes(self) -> None:
        for cookie in (None, "no-statistics.no-ads-meta"):
            with self.subTest(cookie=cookie):
                request = visit(cookie)
                remember_campaign(
                    request, url=self.landing, referrer="https://example.com/"
                )
                self.assertEqual(dict(request.session), {})

    def test_a_yes_to_either_purpose_keeps_the_campaign(self) -> None:
        for cookie in ("statistics.no-ads-meta", "no-statistics.ads-meta"):
            with self.subTest(cookie=cookie):
                request = visit(cookie)
                remember_campaign(
                    request, url=self.landing, referrer="https://example.com/"
                )
                self.assertEqual(dict(request.session), {SESSION_KEY: CAMPAIGN})

    def test_a_malformed_referrer_or_page_address_is_no_error(self) -> None:
        self.client.cookies["consent"] = "statistics.ads-meta"
        broken = "https://[broken"
        response = self.client.get(
            reverse("analytics:landing"), headers={"Referer": broken}
        )
        self.assertEqual(response.status_code, 405)
        self.assertNotIn(SESSION_KEY, self.client.session)
        request = visit("statistics.ads-meta")
        request.user = AnonymousUser()
        request.META["HTTP_HX_CURRENT_URL"] = broken
        response = HttpResponse()
        track_conversion(request, response, Conversion.CONTACT)
        self.assertNotIn("HX-Trigger", response)

    def test_the_banner_posts_the_landing_after_a_yes(self) -> None:
        answer = {"url": self.landing, "referrer": "https://example.com/"}
        response = self.client.post(reverse("analytics:landing"), answer)
        self.assertEqual(response.status_code, 204)
        self.assertNotIn(SESSION_KEY, self.client.session)
        self.client.cookies["consent"] = "statistics.ads-meta"
        response = self.client.post(reverse("analytics:landing"), answer)
        self.assertEqual(response.status_code, 204)
        self.assertEqual(self.client.session[SESSION_KEY], CAMPAIGN)
