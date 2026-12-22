from email.message import Message
from http.client import IncompleteRead
from io import BytesIO
from unittest.mock import patch
from urllib.error import HTTPError

from django.test import SimpleTestCase

from common.http import OutboundError, post_json
from common.templatetags.formats import name_list


class CutShort(BytesIO):
    def __init__(self, error: Exception) -> None:
        super().__init__()
        self.error = error

    def read(self, *args: object) -> bytes:
        raise self.error


class PostJsonTests(SimpleTestCase):
    def test_status_decides_when_the_error_body_is_cut_short(self) -> None:
        for error in (IncompleteRead(b"abc"), TimeoutError()):
            for status, is_transient in ((502, True), (429, True), (400, False)):
                with self.subTest(error=error, status=status):
                    answer = HTTPError("", status, "", Message(), CutShort(error))
                    with (
                        patch("common.http.urlopen", side_effect=answer),
                        self.assertRaises(OutboundError) as caught,
                    ):
                        post_json("https://example.com", payload={}, service="Test")
                    self.assertEqual(caught.exception.is_transient, is_transient)


class NameListTests(SimpleTestCase):
    def test_names_read_as_a_sentence_without_their_articles(self) -> None:
        for names, text in (
            ([], ""),
            (["A Heron"], "Heron"),
            (["A Heron", "An Owl"], "Heron and Owl"),
            (["A Heron", "an owl", "Fox"], "Heron, Owl and Fox"),
        ):
            with self.subTest(names=names):
                self.assertEqual(name_list(names), text)
