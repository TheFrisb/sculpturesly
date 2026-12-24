from email.message import Message
from http.client import IncompleteRead
from io import BytesIO
from unittest.mock import patch
from urllib.error import HTTPError

from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.test import SimpleTestCase
from PIL import Image

from common.http import OutboundError, post_json
from common.images import Outline, get_aspect, get_outline
from common.templatetags.formats import name_list
from common.testing import page_settings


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


@page_settings
class OutlineTests(SimpleTestCase):
    def store(self, name: str, *, box: tuple[int, int, int, int] | None) -> str:
        """Store a white photo of 200 × 100 with a dark box on it."""
        image = Image.new("RGB", (200, 100), "white")
        if box is not None:
            image.paste((40, 30, 20), box)
        content = BytesIO()
        image.save(content, "PNG")
        return default_storage.save(name, ContentFile(content.getvalue()))

    def test_it_finds_the_piece_in_its_photo(self) -> None:
        outline = get_outline(name=self.store("heron.png", box=(50, 20, 90, 100)))
        self.assertEqual(
            outline, Outline(left=0.25, top=0.2, width=0.2, height=0.8, aspect=0.5)
        )

    def test_a_faint_shadow_is_not_part_of_the_piece(self) -> None:
        name = self.store("shadow.png", box=(50, 20, 90, 95))
        with default_storage.open(name) as file:
            image = Image.open(file).convert("RGB")
        image.paste((225, 225, 225), (50, 95, 90, 98))
        content = BytesIO()
        image.save(content, "PNG")
        outline = get_outline(
            name=default_storage.save("shadow.png", ContentFile(content.getvalue()))
        )
        assert outline is not None
        self.assertEqual(outline.height, 0.75)

    def test_a_pale_piece_keeps_its_faint_edges(self) -> None:
        name = self.store("pale.png", box=(50, 20, 90, 60))
        with default_storage.open(name) as file:
            image = Image.open(file).convert("RGB")
        image.paste((225, 225, 225), (50, 60, 90, 98))
        content = BytesIO()
        image.save(content, "PNG")
        outline = get_outline(
            name=default_storage.save("pale.png", ContentFile(content.getvalue()))
        )
        assert outline is not None
        self.assertEqual(outline.height, 0.78)

    def test_a_missing_or_empty_photo_has_none(self) -> None:
        self.assertIsNone(get_outline(name="nothing.png"))
        self.assertIsNone(get_outline(name=self.store("white.png", box=None)))

    def test_it_reads_the_shape_of_a_photo(self) -> None:
        self.assertEqual(get_aspect(name=self.store("white.png", box=None)), 2)
        self.assertIsNone(get_aspect(name="nothing.png"))
