import base64
import json
import re
from datetime import UTC, date, datetime, timedelta
from functools import lru_cache
from io import BytesIO, StringIO
from pathlib import Path
from typing import Any
from unittest import mock
from unittest.mock import patch

from django.apps import apps
from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.core.management import call_command
from django.test import SimpleTestCase, TestCase, override_settings
from django.utils import timezone
from django.utils.text import slugify
from PIL import Image, ImageChops, ImageCms, ImageDraw, ImageFilter

from catalog.models import (
    Attribute,
    Category,
    Collection,
    CollectionGroup,
    Product,
    ProductImage,
    ProductVariant,
    SlugRedirect,
)
from catalog.testing import (
    keep_in_stock,
    make_category,
    make_collection,
    make_filter,
    make_piece,
    make_pieces,
    sell_out,
)
from common.slugs import find_moved, remember_slug
from common.testing import page_settings
from content.colours import DUSK, WALL_IN_SHADOW, WALLS, get_wall_colours
from content.conversion import to_document, to_inline
from content.cutting import OPEN, PALE, USUAL, CutOut, cut_out
from content.days import get_today, read_clock
from content.documents import (
    MARKS,
    NODES,
    STORY,
    Node,
    check_document,
    check_story,
    empty_story,
    get_anchors,
    get_attrs,
    get_plain_text,
    list_links,
    walk,
)
from content.draft_file import LARGEST_FILE, read_draft_file
from content.exceptions import (
    BrokenStoryError,
    NotAPhotoError,
    NothingToUndoError,
    PhotoTooSmallError,
    PublishTimePassedError,
    StoryChangedElsewhereError,
    StoryHasItsDateError,
    StoryIsPublicError,
    StoryNotReadyError,
    UnreadableDraftError,
    UnreadablePhotoError,
)
from content.files import put_on_white, read_file
from content.management.commands import move_posts, seed_journal
from content.management.commands._topics import settle_topics
from content.management.commands.seed_journal import STORIES
from content.models import (
    Hero,
    JournalRedirect,
    PieceCutout,
    Post,
    PostDraft,
    PostPage,
    PostPhoto,
    PostSection,
    PostVersion,
    Room,
    SharePicture,
    Topic,
)
from content.prose import first_sentence, first_sentences
from content.selectors import (
    HERO_LIMIT,
    Problem,
    get_draft_file,
    get_home_page,
    get_public_copy,
    get_room_photos,
    get_working_copy,
    is_finished,
    is_public,
    list_advice,
    list_chosen_pages,
    list_cutouts,
    list_posts,
    list_problems,
    list_topic_cutouts,
    read_story_address,
    search_posts,
)
from content.selectors.exchange import read_address
from content.services import (
    bring_in_draft,
    confirm_story,
    cut_piece,
    delete_unwritten_stories,
    describe_photo,
    discard_changes,
    keep_photo,
    keep_stories_ready,
    make_share_pictures,
    prepare_photo,
    publish_story,
    purge_deleted_stories,
    put_back_version,
    refresh_topics,
    restore_story,
    save_draft,
    set_text_aside,
    start_story,
    turn_photo,
    undo_publishing,
)
from content.services.marks import list_copies, make_copies
from content.services.shares import MOST_BYTES, SIZES
from content.testing import (
    link,
    make_cutout,
    make_photo,
    make_story,
    make_topic,
    paragraph,
    put_away,
    put_offline,
    story_data,
    text,
)
from shop.copy.help import QUESTIONS

BOLD = {"type": "bold"}


ITALIC = {"type": "italic"}


def picture(*, size: tuple[int, int] = (800, 600), colour: str = "tan") -> bytes:
    """Return a plain JPEG image."""
    content = BytesIO()
    Image.new("RGB", size, colour).save(content, "JPEG")
    return content.getvalue()


def encoded(content: bytes) -> str:
    return base64.b64encode(content).decode()


def body(*parts: Node) -> Node:
    return {"type": "doc", "content": list(parts)}


def to_address(words: str, address: str) -> Node:
    """Return words that link to an address, as the file of a draft has them."""
    return text(words, {"type": "link", "attrs": {"address": address}})


def draft_file(
    *parts: Node, photos: dict[str, Any] | None = None, **fields: Any
) -> dict[str, Any]:
    """Return the file of a draft with one line of text unless parts are given."""
    story = {
        "title": "How to wax a statue",
        "standfirst": "Wash it, dry it and wax it.",
        "body": body(*(parts or [paragraph("Wash it first.")])),
    }
    return {
        "format": "sculpturesly-story",
        "version": 1,
        "story": story | fields,
        "photos": photos or {},
    }


def bring_in(given: dict[str, Any]) -> Any:
    """Bring a draft in as the admin does, and return the story."""
    return bring_in_draft(file=ContentFile(json.dumps(given).encode()))


def read_reason(content: bytes) -> str:
    """Return why a file cannot be read, or nothing when it can."""
    try:
        read_draft_file(content=content)
    except UnreadableDraftError as error:
        return (error.params or {})["reason"]
    return ""


def run(command: str, **options: Any) -> list[str]:
    """Run a command and return the lines that it wrote."""
    output = StringIO()
    call_command(command, stdout=output, no_color=True, **options)
    return output.getvalue().splitlines()


def read_parts(post: Post) -> list[Node]:
    """Return the parts of the text that readers see, read again."""
    post.refresh_from_db()
    return post.body["content"] if post.body else []


def list_gaps(post: Post) -> list[tuple[str, str]]:
    """Return the kind and the words of each gap in the working copy of a story."""
    parts = get_working_copy(post=post)["body"]["content"]
    gaps = [get_attrs(part) for part in parts if part["type"] == "gap"]
    return [(gap["kind"], gap["text"]) for gap in gaps]


SIZE = (240, 320)


BRONZE = (120, 82, 50)


AI = b"digitalsourcetype/trainedAlgorithmicMedia<"


SCENE = b"digitalsourcetype/compositeWithTrainedAlgorithmicMedia<"


def move(mask: Image.Image, right: int, down: int) -> Image.Image:
    page = Image.new("L", mask.size)
    page.paste(mask, (right, down))
    return page


@lru_cache
def draw_photo(
    *, right: int = 0, second: bool = False, pane: int = 0, room: bool = False
) -> Image.Image:
    """Return a photo as the supplier makes them: a ring on a stem, with a shadow.

    Args:
        right: How far the piece is moved to the right.
        second: Whether a second, smaller view of the ring hangs beside it.
        pane: The tone of a pane of glass that fills the ring, or 0 for none.
        room: Whether it stands before a grey wall and not on white.
    """
    outline = Image.new("L", (4 * SIZE[0], 4 * SIZE[1]))
    pen = ImageDraw.Draw(outline)
    pen.ellipse((300, 220, 660, 580), outline=255, width=60)
    pen.rectangle((440, 560, 520, 1080), fill=255)
    pen.rectangle((320, 1060, 640, 1160), fill=255)
    if second:
        pen.ellipse((760, 300, 900, 440), outline=255, width=40)
    outline = move(outline.reduce(4), right, 0)
    shadow = move(outline.filter(ImageFilter.GaussianBlur(5)), 3, 4)
    photo = Image.new("RGB", SIZE, (170, 160, 150) if room else "white")
    photo.paste("black", mask=shadow.point(lambda tone: tone * 0.3))
    photo.paste(BRONZE, mask=outline)
    grain = Image.effect_noise(SIZE, 30).convert("RGB")
    photo = Image.composite(ImageChops.overlay(photo, grain), photo, outline)
    if pane:
        ImageDraw.Draw(photo).ellipse((89, 69, 151, 131), fill=(pane,) * 3)
    return photo


def cut_quickly(photo: Image.Image, *, longest: int, **_: Any) -> CutOut:
    """Cut a drawn photo by its darkness alone, where the cutter is not the point.

    A photo that is not white in its upper right corner comes out rough.
    """
    outline = photo.convert("L").point(lambda tone: 255 * (tone < 170))
    piece = photo.convert("RGBA")
    piece.putalpha(outline)
    piece = piece.crop(outline.getbbox())
    piece.thumbnail((longest, longest))
    is_rough = look(photo, (photo.width - 1, 0)) != (255, 255, 255)
    return CutOut(piece, is_rough=is_rough)


quick_cuts = patch("content.services.cutouts.cut_out", cut_quickly)


small_shapes = patch.dict(
    "content.services.shares.SIZES",
    {shape: (width // 4, height // 4) for shape, (width, height) in SIZES.items()},
)


def as_file(photo: Image.Image, kind: str = "JPEG") -> ContentFile:
    buffer = BytesIO()
    photo.save(buffer, kind)
    return ContentFile(buffer.getvalue(), name=f"photo.{kind.lower()}")


def give_photo(product: Product, photo: Image.Image, **fields: Any) -> ProductImage:
    """Give a piece a photo, before the ones it has."""
    first = ProductImage.objects.filter(product=product).first()
    order = first.sortable_order - 1 if first else 9
    values = {"sortable_order": order, "image": as_file(photo), **fields}
    return ProductImage.objects.create(product=product, **values)


def make_photographed_piece(name: str = "Ring", **drawn: Any) -> Product:
    product = make_piece(name)
    give_photo(product, draw_photo(**drawn))
    return product


def read(name: str | None) -> Image.Image:
    with Image.open(BytesIO(read_file(name=name))) as image:
        image.load()
        return image


def is_stored(name: str | None) -> bool:
    return name is not None and default_storage.exists(name)


def look(picture: Image.Image, place: tuple[int, int]) -> tuple[int, ...]:
    """Return the colour of one pixel, as a tuple also where it is a single tone."""
    found: Any = picture.getpixel(place)
    return found if isinstance(found, tuple) else (found,)


def is_close(found: Any, wanted: tuple[int, ...], limit: int = 6) -> bool:
    return all(abs(a - b) <= limit for a, b in zip(found[:3], wanted, strict=True))


class HomePageHeroesTests(TestCase):
    """Rows are made with bulk_create, which skips imagekit, so no file is written."""

    def hero(self, title: str, **fields: Any) -> Hero:
        return Hero.objects.bulk_create(
            [
                Hero(
                    title=title,
                    button_label="Explore",
                    button_url="/category/",
                    image="content/hero/wide.webp",
                    mobile_image="content/hero/upright.webp",
                    **fields,
                )
            ]
        )[0]

    def titles(self) -> list[str]:
        return [hero.title for hero in get_home_page().heroes]

    def test_heroes_come_in_their_order_then_oldest_first(self) -> None:
        self.hero("Third", sortable_order=2)
        self.hero("First")
        self.hero("Second")
        self.assertEqual(self.titles(), ["First", "Second", "Third"])

    def test_inactive_heroes_are_left_out(self) -> None:
        self.hero("Shown")
        self.hero("Asleep", is_active=False)
        self.assertEqual(self.titles(), ["Shown"])

    def test_no_active_hero_gives_no_slide(self) -> None:
        self.hero("Asleep", is_active=False)
        self.assertEqual(self.titles(), [])

    def test_no_more_than_the_limit_are_shown(self) -> None:
        for order in range(HERO_LIMIT + 2):
            self.hero(f"Slide {order}", sortable_order=order)
        self.assertEqual(
            self.titles(), [f"Slide {order}" for order in range(HERO_LIMIT)]
        )

    def test_hero_shows_its_listed_piece(self) -> None:
        heron = make_piece("Heron")
        self.hero("With a piece", product=heron)
        hero = get_home_page().heroes[0]
        self.assertEqual(hero.product, heron)
        self.assertTrue(hasattr(hero.product, "is_sold_out"))

    def test_hero_keeps_showing_without_an_unlisted_piece(self) -> None:
        self.hero("Listed", product=make_piece("Heron"))
        self.hero("Unlisted", product=make_piece("Diana", is_published=False))
        self.hero("No piece")
        heroes = get_home_page().heroes
        self.assertEqual(
            [hero.title for hero in heroes], ["Listed", "Unlisted", "No piece"]
        )
        self.assertEqual([hero.product is None for hero in heroes], [False, True, True])


class RoomPhotosTests(TestCase):
    def test_the_first_photo_of_a_room_counts_with_its_piece_while_listed(self) -> None:
        terrace, study = make_collection("Terrace"), make_collection("Study")
        listed = make_piece("Heron")
        gone = make_piece("Diana", is_published=False)
        Room.objects.bulk_create(
            Room(
                title=title,
                product=product,
                collection=page,
                pin_left=50,
                pin_top=50,
                sortable_order=order,
            )
            for order, (title, product, page) in enumerate(
                (
                    ("First", listed, terrace),
                    ("Second", gone, terrace),
                    ("No collection", listed, None),
                    ("Unlisted piece", gone, study),
                )
            )
        )
        photos = get_room_photos()
        self.assertEqual(
            {pk: (photo.room.title, photo.product) for pk, photo in photos.items()},
            {terrace.pk: ("First", listed), study.pk: ("Unlisted piece", None)},
        )
        self.assertTrue(hasattr(photos[terrace.pk].product, "is_sold_out"))


class DocumentTests(SimpleTestCase):
    def refused(self, *blocks: Any) -> str:
        with self.assertRaises(BrokenStoryError) as caught:
            check_document(document={"type": "doc", "content": list(blocks)})
        return caught.exception.messages[0]

    def test_a_text_with_every_part_is_accepted(self) -> None:
        cell = {"type": "tableCell", "content": [paragraph("75 cm")]}
        head = {"type": "tableHeader", "content": [paragraph("Height")]}
        table = {
            "type": "table",
            "content": [
                {"type": "tableRow", "content": [head, head]},
                {"type": "tableRow", "content": [cell, cell]},
            ],
        }
        photo = {
            "type": "photo",
            "attrs": {"photo": 3, "alt": "A heron"},
            "content": [{"type": "photoTitle"}, {"type": "photoLine"}],
        }
        item = {"type": "listItem", "content": [paragraph("Wax")]}
        check_document(
            document={
                "type": "doc",
                "content": [
                    {"type": "heading", "content": [text("Herons")]},
                    paragraph("Buy ", link("a net", "piece", 4)),
                    {"type": "bulletList", "content": [item]},
                    {"type": "comparison", "content": [table]},
                    {"type": "pictures", "content": [photo]},
                    {"type": "pieceRow", "attrs": {"ids": [1, 2]}},
                    {"type": "smallPrint", "content": [text("Counted today.")]},
                    {"type": "gap", "attrs": {"kind": "photo", "text": "The pond"}},
                ],
            }
        )

    def test_what_is_not_in_the_form_is_refused(self) -> None:
        self.refused({"type": "script", "content": []})
        self.refused({"type": "paragraph", "content": [text("a")], "onclick": "x"})
        self.refused({"type": "heading", "attrs": {"level": 1}})
        self.refused({"type": "bulletList", "content": [paragraph("no item")]})
        self.refused({"type": "pieceRow", "attrs": {"ids": [1, True]}})
        self.refused({"type": "paragraph", "content": [text("half \ud83d")]})
        self.refused(text("bare words"))

    def test_an_address_that_runs_code_is_refused(self) -> None:
        for address in ("javascript:alert(1)", "//evil.example", "data:text/html,x"):
            mark = {
                "type": "link",
                "attrs": {"kind": "address", "id": None, "address": address},
            }
            words = {"type": "text", "text": "here", "marks": [mark]}
            self.refused({"type": "paragraph", "content": [words]})

    def test_a_working_copy_needs_every_field(self) -> None:
        check_story(data=empty_story())
        for data in ({}, empty_story(opening="film"), empty_story(topic="3")):
            with self.assertRaises(BrokenStoryError):
                check_story(data=data)
        with self.assertRaises(BrokenStoryError):
            check_story(data=empty_story() | {"published_at": "now"})

    def test_headings_get_addresses_of_their_own(self) -> None:
        heading = {"type": "heading", "content": [text("Which size?")]}
        kept = {**heading, "attrs": {"level": 2, "anchor": "size"}}
        document = {"type": "doc", "content": [heading, heading, kept]}
        self.assertEqual(
            get_anchors(document=document), ["which-size", "which-size-2", "size"]
        )

    def test_no_two_headings_of_a_page_share_an_address(self) -> None:
        def heading(words: str, anchor: str = "") -> dict[str, Any]:
            attrs = {"level": 2, "anchor": anchor}
            return {"type": "heading", "attrs": attrs, "content": [text(words)]}

        size = "Which size?"
        for headings, anchors in (
            ([heading("Sources"), heading("Next")], ["sources-2", "next-2"]),
            ([heading("Story", "story")], ["story-2"]),
            (
                [heading(size), heading(size, "which-size")],
                ["which-size-2", "which-size"],
            ),
            (
                [heading(size, "size"), heading("Weight", "size")],
                ["size", "size-2"],
            ),
            (
                [heading(size), heading(size), heading("Two", "which-size-2")],
                ["which-size", "which-size-3", "which-size-2"],
            ),
            ([heading("Бронза"), heading("Восък")], ["part", "part-2"]),
        ):
            with self.subTest(anchors=anchors):
                document = {"type": "doc", "content": headings}
                self.assertEqual(get_anchors(document=document), anchors)

    def test_a_row_with_half_a_page_is_refused(self) -> None:
        said = self.refused({"type": "pieceRow", "attrs": {"page_id": 5}})
        self.assertIn("a row of pieces names half a page", said)

    def test_links_come_in_reading_order_and_once(self) -> None:
        document = {
            "type": "doc",
            "content": [
                paragraph(link("bronze", "collection", 7), link("a heron", "piece", 4)),
                {"type": "pieceRow", "attrs": {"page": "category", "page_id": 2}},
                paragraph(link("bronze", "collection", 7), link("web", address="/a/")),
            ],
        }
        self.assertEqual(
            list_links(document=document),
            [("collection", 7), ("piece", 4), ("category", 2)],
        )

    def test_plain_text_closes_each_part_as_a_sentence(self) -> None:
        heading = {"type": "heading", "content": [text("Which size?")]}
        document = {"type": "doc", "content": [heading, paragraph("Large ones")]}
        self.assertEqual(get_plain_text(document=document), "Which size? Large ones.")

    def test_sentences_are_cut_whole(self) -> None:
        answer = "Not for long. Buy one to look at. A net keeps the fish."
        self.assertEqual(first_sentence(answer), "Not for long.")
        self.assertEqual(
            first_sentences(answer, limit=40), "Not for long. Buy one to look at."
        )
        self.assertEqual(first_sentence("About 9.18 kg of it"), "About 9.18 kg of it")

    def test_a_short_form_does_not_end_a_sentence(self) -> None:
        for answer in (
            "Use a soft cloth, e.g. cotton. Then dry it.",
            "St. George kills a dragon. It takes a while.",
            "It is approx. 30 cm tall. That fits a shelf.",
        ):
            with self.subTest(answer=answer):
                first = answer.rpartition(". ")[0] + "."
                self.assertEqual(first_sentence(answer), first)


class ConversionTests(TestCase):
    def test_old_sections_become_one_text(self) -> None:
        bronze = make_collection("Bronze")
        photo = "content/postsection/pour.webp"
        sections = [
            PostSection(text="Ask for [bronze](/collection/bronze/).\n\n- Heat\n- Wax"),
            PostSection(
                heading="The pour",
                text="It is **hot** and [here](https://example.com/a).",
                quote="No two are *alike.*",
                image=photo,
                alt="Bronze being poured",
                caption="A few *seconds*",
            ),
        ]
        document = to_document(sections=sections, photos={photo: 9})
        check_document(document=document)
        self.assertEqual(list_links(document=document), [("collection", bronze.pk)])
        self.assertEqual(
            get_plain_text(document=document),
            "Ask for bronze. Heat. Wax. The pour. It is hot and here. "
            "No two are alike. A few seconds.",
        )

    def test_a_link_that_can_lead_nowhere_stays_as_typed(self) -> None:
        for typed in (
            "See [the page](collection/bronze/) now.",
            "See [the page](javascript:alert) now.",
            "See [the page](https://[::1/) now.",
        ):
            with self.subTest(typed=typed):
                nodes = to_inline(text=typed)
                self.assertFalse([node for node in nodes if "marks" in node])
                self.assertEqual("".join(node["text"] for node in nodes), typed)
                check_document(
                    document={
                        "type": "doc",
                        "content": [{"type": "paragraph", "content": nodes}],
                    }
                )


class DraftTests(TestCase):
    def test_words_are_kept_and_the_version_goes_up(self) -> None:
        post = start_story()
        draft = save_draft(
            post=post, data=story_data("Herons"), version=0, window="here"
        )
        self.assertEqual(draft.post.version, 1)
        post.refresh_from_db()
        self.assertEqual((post.title, post.version), ("Herons", 1))
        self.assertEqual(get_working_copy(post=post)["title"], "Herons")

    def test_a_second_window_does_not_write_over_the_first(self) -> None:
        post = start_story()
        save_draft(post=post, data=story_data("First"), version=0, window="here")
        with self.assertRaises(StoryChangedElsewhereError):
            save_draft(post=post, data=story_data("Second"), version=0, window="there")
        save_draft(post=post, data=story_data("Third"), version=0, window="here")
        self.assertEqual(get_working_copy(post=post)["title"], "Third")

    def test_the_text_that_was_not_chosen_is_kept(self) -> None:
        post = start_story()
        save_draft(post=post, data=story_data("Theirs"), version=0, window="there")
        save_draft(
            post=post,
            data=story_data("Mine"),
            version=0,
            window="here",
            is_chosen=True,
        )
        self.assertEqual(get_working_copy(post=post)["title"], "Mine")
        self.assertEqual(post.versions.get().data["title"], "Theirs")
        set_text_aside(post=post, data=story_data("Theirs"))
        self.assertEqual(post.versions.count(), 1)

    def test_changes_can_be_undone_and_found_again(self) -> None:
        post = make_story("Herons")
        changed = {**get_working_copy(post=post), "title": "Storks"}
        save_draft(post=post, data=changed, version=post.version, window="here")
        post = discard_changes(post=post, version=post.version + 1)
        self.assertFalse(PostDraft.objects.filter(post=post).exists())
        self.assertEqual(get_working_copy(post=post)["title"], "Herons")
        aside = post.versions.filter(published_at=None).get()
        put_back_version(post=post, old=aside, version=post.version, window="here")
        self.assertEqual(get_working_copy(post=post)["title"], "Storks")

    def test_only_a_story_that_nothing_was_written_in_is_cleared_away(self) -> None:
        for title, days in (("", 31), ("", 5), ("Herons", 31)):
            post = start_story()
            if title:
                data = story_data(title)
                save_draft(post=post, data=data, version=0, window="here")
            created = timezone.now() - timedelta(days=days)
            Post.objects.filter(pk=post.pk).update(created_at=created)
        untitled = start_story()
        words = {**story_data(""), "standfirst": "They fly."}
        save_draft(post=untitled, data=words, version=0, window="here")
        Post.objects.filter(pk=untitled.pk).update(
            created_at=timezone.now() - timedelta(days=31)
        )
        self.assertEqual(delete_unwritten_stories(), 1)
        self.assertEqual(Post.objects.count(), 3)

    def test_a_page_is_about_the_story_until_the_writer_says_no(self) -> None:
        data = story_data("Herons", paragraph(link("Pond", "collection", 5)))
        page = list_chosen_pages(data=data)[0]
        self.assertEqual((page.pk, page.is_about, page.is_on_pieces), (5, True, False))
        row = {
            "kind": "collection",
            "id": 5,
            "is_about": False,
            "is_on_pieces": True,
        }
        pages = list_chosen_pages(data={**data, "pages": [row, {**row, "id": 6}]})
        self.assertEqual([(page.pk, page.is_about) for page in pages], [(5, False)])

    def test_the_two_texts_that_readers_had_last_are_always_kept(self) -> None:
        post = make_story("Herons")
        for number in range(25):
            set_text_aside(post=post, data=story_data(f"Aside {number}"))
        changed = {**get_working_copy(post=post), "title": "Storks"}
        save_draft(post=post, data=changed, version=post.version, window="here")
        post.refresh_from_db()
        post = publish_story(post=post, version=post.version)
        self.assertEqual(post.versions.count(), 21)
        post = undo_publishing(post=post, version=post.version, window="here")
        self.assertIn(post, list_posts())
        self.assertEqual(post.title, "Herons")


class PublishingTests(TestCase):
    def write(self, title: str = "Herons", *blocks: Any, **values: Any) -> Post:
        post = start_story()
        data = story_data(title, *blocks, topic=make_topic().pk, **values)
        save_draft(post=post, data=data, version=0, window="here")
        post.refresh_from_db()
        return post

    def publish(self, post: Post, **options: Any) -> Post:
        return publish_story(post=post, version=post.version, **options)

    def change(self, post: Post, **values: Any) -> Post:
        data = {**get_working_copy(post=post), **values}
        save_draft(post=post, data=data, version=post.version, window="here")
        post.refresh_from_db()
        return post

    def codes(self, post: Post) -> list[str]:
        return [
            problem.code
            for problem in list_problems(data=get_working_copy(post=post), post=post)
        ]

    def test_an_empty_story_names_everything_it_lacks(self) -> None:
        post = start_story()
        self.assertEqual(
            self.codes(post), ["no_title", "no_answer", "no_text", "no_topic"]
        )
        with self.assertRaises(StoryNotReadyError) as caught:
            self.publish(post)
        self.assertEqual(len(caught.exception.problems), 4)

    def test_a_story_goes_public_with_what_its_text_names(self) -> None:
        heron = make_piece("Heron")
        bronze = make_collection("Bronze")
        pond = make_category("Pond")
        post = self.publish(
            self.write(
                "Do herons fly?",
                paragraph(
                    link("A heron", "piece", heron.pk),
                    " in ",
                    link("bronze", "collection", bronze.pk),
                    " for ",
                    link("ponds", "category", pond.pk),
                ),
            )
        )
        self.assertEqual(post.slug, "do-herons-fly")
        self.assertEqual(list(post.products.all()), [heron])
        self.assertEqual([str(page) for page in post.pages.all()], ["Bronze", "Pond"])
        self.assertIn(post, list_posts())
        self.assertIn(post, search_posts(query="ponds"))
        self.assertFalse(PostDraft.objects.exists())

    def test_a_link_to_nowhere_and_an_open_place_stop_a_story(self) -> None:
        post = self.write(
            "Herons",
            paragraph(link("a heron", "piece", 999), link("there", address="#gone")),
            {"type": "gap", "attrs": {"kind": "page", "text": "The pond"}},
        )
        self.assertEqual(self.codes(post), ["dead_link", "dead_link", "gaps"])

    def test_a_place_for_a_photo_still_to_be_taken_stops_nothing(self) -> None:
        place = {"type": "gap", "attrs": {"kind": "photo", "text": "The pond"}}
        post = self.publish(self.write("Herons", paragraph("They fly."), place))
        self.assertIn(post, list_posts())

    def test_a_topic_that_is_gone_has_to_be_chosen_again(self) -> None:
        post = self.write()
        PostDraft.objects.update(data=story_data("Herons", topic=999))
        self.assertEqual(self.codes(post), ["no_topic"])
        with self.assertRaises(StoryNotReadyError):
            self.publish(post)

    def test_a_title_without_latin_letters_needs_an_address(self) -> None:
        post = self.write("Бронза")
        self.assertEqual(self.codes(post), ["no_address"])
        post = self.publish(self.change(post, slug="bronze"))
        self.assertEqual(post.slug, "bronze")

    def test_a_fact_stops_a_story_until_it_is_checked_as_it_stands(self) -> None:
        fact = {"text": "Herons fly.", "source": "", "checked_on": ""}
        post = self.write("Herons", paragraph("Herons fly."), facts=[fact])
        self.assertEqual(self.codes(post), ["open_facts"])
        checked = {**fact, "checked_on": "2026-12-24"}
        post = self.change(post, facts=[checked])
        self.assertEqual(self.codes(post), [])
        post = self.change(
            post,
            body={"type": "doc", "content": [paragraph("Herons walk.")]},
        )
        self.assertEqual(self.codes(post), ["open_facts"])

    def test_a_scheduled_story_waits_and_can_come_off(self) -> None:
        tomorrow = timezone.now() + timedelta(days=1)
        post = self.publish(self.write(), publish_at=tomorrow)
        self.assertNotIn(post, list_posts())
        self.assertFalse(read_story_address(slug=post.slug).post)
        post = undo_publishing(post=post, version=post.version, window="here")
        self.assertIsNone(post.published_at)
        self.assertEqual(get_working_copy(post=post)["title"], "Herons")
        with self.assertRaises(PublishTimePassedError):
            self.publish(post, publish_at=timezone.now() - timedelta(minutes=1))

    def test_a_story_with_a_new_day_comes_off_the_schedule_whole(self) -> None:
        day = timezone.now() + timedelta(days=1)
        post = self.publish(self.write(), publish_at=day)
        later = day + timedelta(days=1)
        post = self.publish(self.change(post, title="Storks"), publish_at=later)
        self.assertEqual((post.title, post.published_at), ("Storks", later))
        self.assertEqual(post.versions.exclude(published_at=None).count(), 1)
        post = undo_publishing(post=post, version=post.version, window="here")
        self.assertIsNone(post.published_at)
        self.assertEqual(get_working_copy(post=post)["title"], "Storks")
        with self.assertRaises(NothingToUndoError):
            undo_publishing(post=post, version=post.version, window="here")

    def test_changes_reach_readers_only_when_published(self) -> None:
        post = self.publish(self.write())
        first = post.published_at
        post = self.change(post, title="Storks")
        self.assertEqual(post.title, "Herons")
        post = self.publish(post, update_note="storks, not herons")
        self.assertEqual((post.title, post.published_at), ("Storks", first))
        self.assertEqual(post.update_note, "storks, not herons")
        self.assertIsNotNone(post.updated_at)
        post = undo_publishing(post=post, version=post.version, window="here")
        self.assertEqual((post.title, post.updated_at), ("Herons", None))
        self.assertEqual(get_working_copy(post=post)["title"], "Storks")

    def test_undo_loses_no_text(self) -> None:
        post = self.publish(self.write("Herons"))
        post = self.publish(self.change(post, title="Storks"))
        post = self.change(post, title="Cranes")
        for readers_see, aside in (
            ("Herons", {"Storks"}),
            (None, {"Storks", "Herons"}),
        ):
            with self.subTest(readers_see=readers_see):
                post = undo_publishing(post=post, version=post.version, window="here")
                shown = [row.title for row in list_posts()]
                self.assertEqual(shown, [readers_see] if readers_see else [])
                self.assertEqual(get_working_copy(post=post)["title"], "Cranes")
                kept = post.versions.filter(published_at=None)
                self.assertEqual({row.data["title"] for row in kept}, aside)

    def test_a_window_that_is_behind_publishes_nothing(self) -> None:
        post = self.publish(self.write())
        behind = self.change(post, title="Storks").version
        put_offline(post)
        for attempt in (publish_story, undo_publishing):
            more: dict[str, Any] = {}
            if attempt is undo_publishing:
                more["window"] = "here"
            with (
                self.subTest(attempt=attempt.__name__),
                self.assertRaises(StoryChangedElsewhereError),
            ):
                attempt(post=post, version=behind, **more)
        self.assertFalse(list_posts().exists())

    def test_only_the_window_that_changed_a_story_saves_on_in_it(self) -> None:
        for name, asks in (
            ("offline", lambda post: put_offline(post, window="there")),
            (
                "undo",
                lambda post: undo_publishing(
                    post=post, version=post.version, window="there"
                ),
            ),
        ):
            with self.subTest(name=name):
                post = self.publish(self.write(f"Herons {name}"))
                post = self.publish(self.change(post, title=f"Storks {name}"))
                post = self.change(post, title=f"Cranes {name}")
                data = {**get_working_copy(post=post), "title": "Later"}
                asks(post)
                with self.assertRaises(StoryChangedElsewhereError):
                    save_draft(
                        post=post, data=data, version=post.version, window="here"
                    )
                save_draft(post=post, data=data, version=post.version, window="there")
                self.assertEqual(get_working_copy(post=post)["title"], "Later")

    def test_a_story_that_readers_know_cannot_wait_for_a_day(self) -> None:
        later = timezone.now() + timedelta(days=3)
        post = self.change(self.publish(self.write()), title="Storks")
        with self.assertRaises(StoryHasItsDateError):
            self.publish(post, publish_at=later)
        post = put_offline(post)
        with self.assertRaises(StoryHasItsDateError):
            self.publish(post, publish_at=later)
        self.assertFalse(list_posts().exists())

    def test_undo_brings_the_day_of_the_check_back(self) -> None:
        fact = {"text": "They fly.", "source": "", "checked_on": "2024-01-05"}
        post = self.publish(self.write("Herons", paragraph("They fly."), facts=[fact]))
        self.assertEqual(post.checked_on, date(2024, 1, 5))
        checked = [{**fact, "checked_on": "2026-12-24"}]
        post = self.publish(self.change(post, facts=checked))
        self.assertEqual(post.checked_on, date(2026, 12, 24))
        post = undo_publishing(post=post, version=post.version, window="here")
        self.assertEqual(post.checked_on, date(2024, 1, 5))

    def test_undo_keeps_the_topic_when_the_one_before_is_gone(self) -> None:
        post = self.publish(self.write())
        care = make_topic("Care")
        post = self.publish(self.change(post, topic=care.pk))
        Topic.objects.exclude(pk=care.pk).delete()
        post = undo_publishing(post=post, version=post.version, window="here")
        self.assertEqual(post.topic, care)

    def test_letters_that_nobody_sees_do_not_reach_the_title(self) -> None:
        post = self.change(self.write(), title="Her\x0bons  fly", standfirst="So\x02.")
        post = self.publish(post)
        self.assertEqual((post.title, post.standfirst), ("Herons fly", "So."))

    def test_a_question_of_spaces_is_none(self) -> None:
        post = self.publish(self.change(self.write(), fact="care", question="  "))
        self.assertEqual((post.fact, post.question), ("care", ""))

    def test_a_place_beside_a_piece_says_what_it_lacks(self) -> None:
        page = make_collection("Bronze", [])
        chosen = {"kind": "collection", "id": page.pk, "is_about": True}
        named = paragraph(link("a heron", "piece", make_piece("Heron").pk))
        asked = {"fact": "care", "question": "How often?"}
        about = paragraph(link("bronze", "collection", page.pk))
        for body, values, codes in (
            (about, {"fact": "care"}, ["no_question"]),
            (about, {"fact": "care", "question": " "}, ["no_question"]),
            (about, asked, ["no_piece_chosen"]),
            (about, {"question": "How often?"}, []),
            (named, asked, ["no_page"]),
            (about, {**asked, "pages": [{**chosen, "is_on_pieces": True}]}, []),
        ):
            with self.subTest(values=values, codes=codes):
                data = story_data("Herons", body, **values)
                self.assertEqual([row.code for row in list_advice(data=data)], codes)

    def test_a_story_from_before_versions_can_go_back_to_its_text(self) -> None:
        post = self.publish(self.write())
        post.versions.all().delete()
        post = self.publish(self.change(post, title="Storks"))
        self.assertEqual(post.title, "Storks")
        post = undo_publishing(post=post, version=post.version, window="here")
        self.assertEqual(post.title, "Herons")
        self.assertIn(post, list_posts())

    def test_undo_never_hides_a_story_whose_text_before_is_gone(self) -> None:
        post = self.publish(self.write())
        first = timezone.now() - timedelta(days=90)
        Post.objects.update(published_at=first)
        post.versions.all().delete()
        for title in ("Storks", "Cranes"):
            post = self.publish(self.change(post, title=title))
        post.versions.earliest("pk").delete()
        post = undo_publishing(post=post, version=post.version, window="here")
        self.assertEqual((post.title, post.published_at), ("Storks", first))
        with self.assertRaises(NothingToUndoError):
            undo_publishing(post=post, version=post.version, window="here")

    def test_only_the_piece_that_is_shown_beside_the_title_is_named(self) -> None:
        owl, heron = make_piece("Owl"), make_piece("Heron")
        named = paragraph(link("a heron", "piece", heron.pk))
        for opening, pieces in (("piece", {owl, heron}), ("words", {heron})):
            with self.subTest(opening=opening):
                post = self.write("Owls", named, opening=opening, piece=owl.pk)
                post = self.publish(post)
                self.assertEqual(set(post.products.all()), pieces)
                self.assertEqual(get_working_copy(post=post)["piece"], owl.pk)

    def test_undo_is_for_the_first_hour(self) -> None:
        post = self.publish(self.write())
        post.versions.update(published_at=timezone.now() - timedelta(hours=2))
        with self.assertRaises(NothingToUndoError):
            undo_publishing(post=post, version=post.version, window="here")

    def test_the_hour_of_a_scheduled_story_begins_on_its_day(self) -> None:
        now = timezone.now()
        post = self.publish(self.write(), publish_at=now + timedelta(days=2))
        with patch(
            "django.utils.timezone.now", return_value=now + timedelta(days=2.01)
        ):
            post = undo_publishing(post=post, version=post.version, window="here")
        self.assertIsNone(post.published_at)

    def test_a_new_address_keeps_the_old_one_working(self) -> None:
        post = self.publish(self.write())
        post = self.publish(self.change(post, slug="grey-herons"))
        self.assertEqual(read_story_address(slug="herons").moved_to, post)
        self.assertEqual(read_story_address(slug="grey-herons").post, post)
        post = self.publish(self.change(post, slug="herons"))
        self.assertEqual(read_story_address(slug="grey-herons").moved_to, post)
        self.assertEqual(JournalRedirect.objects.count(), 1)

    def test_an_address_of_another_story_is_refused(self) -> None:
        self.publish(self.write())
        other = self.write("Herons", slug="herons")
        self.assertEqual(self.codes(other), ["address_taken"])
        other = self.publish(self.change(other, slug=""))
        self.assertEqual(other.slug, "herons-2")

    def test_an_offline_story_is_gone_or_leads_to_another(self) -> None:
        herons = self.publish(self.write())
        storks = self.publish(self.write("Storks"))
        put_offline(herons)
        self.assertTrue(read_story_address(slug="herons").is_gone)
        self.assertNotIn(herons, list_posts())
        herons.refresh_from_db()
        first = herons.published_at
        herons = self.publish(herons)
        self.assertEqual(herons.published_at, first)
        put_offline(herons, replaced_by=storks)
        self.assertEqual(read_story_address(slug="herons").moved_to, storks)

    def test_undoing_a_return_takes_the_story_offline_again(self) -> None:
        post = self.publish(self.write())
        put_offline(post)
        post.refresh_from_db()
        post = self.publish(post)
        post = undo_publishing(post=post, version=post.version, window="here")
        self.assertIsNotNone(post.offline_at)
        self.assertNotIn(post, list_posts())

    def test_undoing_a_return_leaves_nothing_of_it(self) -> None:
        herons, storks = self.publish(self.write()), self.publish(self.write("Storks"))
        herons = put_offline(herons, replaced_by=storks)
        herons = self.publish(herons, update_note="The price is right now.")
        herons = undo_publishing(post=herons, version=herons.version, window="here")
        self.assertEqual(read_story_address(slug="herons").moved_to, storks)
        self.assertEqual((herons.updated_at, herons.update_note), (None, ""))

    def test_a_return_counts_no_story_as_new(self) -> None:
        post = self.publish(self.write())
        long_ago = timezone.now() - timedelta(days=200)
        Post.objects.update(published_at=long_ago)
        post.versions.update(published_at=long_ago)
        post = self.publish(put_offline(post))
        self.assertFalse(post.versions.filter(published_at=None).exists())
        self.assertEqual(post.published_at, long_ago)

    def test_only_a_story_nobody_sees_is_deleted(self) -> None:
        post = self.publish(self.write())
        with self.assertRaises(StoryIsPublicError):
            put_away(post)
        post = put_offline(post)
        post = put_away(post)
        self.assertIsNotNone(post.deleted_at)
        self.assertIsNone(restore_story(post=post).deleted_at)
        put_away(post)
        Post.objects.update(deleted_at=timezone.now() - timedelta(days=31))
        self.assertEqual(purge_deleted_stories(), 1)
        self.assertFalse(Post.objects.exists())

    def test_a_deleted_story_cannot_go_public(self) -> None:
        post = self.write()
        deleted = put_away(post)
        for version in (post.version, deleted.version):
            with (
                self.subTest(version=version),
                self.assertRaises(StoryChangedElsewhereError),
            ):
                publish_story(post=post, version=version)
        post = restore_story(post=post)
        self.assertIsNone(post.published_at)
        self.assertIn(self.publish(post), list_posts())

    def test_the_address_of_a_deleted_story_leads_where_it_led(self) -> None:
        herons = self.publish(self.write())
        herons = self.publish(self.change(herons, slug="grey-herons"))
        storks = self.publish(self.write("Storks"))
        put_away(put_offline(herons, replaced_by=storks))
        gone = self.publish(self.write("Owls"))
        put_away(put_offline(gone))
        self.assertTrue(read_story_address(slug="owls").is_gone)
        for is_purged in (False, True):
            if is_purged:
                Post.objects.exclude(pk=storks.pk).update(
                    deleted_at=timezone.now() - timedelta(days=31)
                )
                self.assertEqual(purge_deleted_stories(), 2)
            for slug in ("herons", "grey-herons"):
                with self.subTest(is_purged=is_purged, slug=slug):
                    self.assertEqual(read_story_address(slug=slug).moved_to, storks)

    def test_an_address_outlives_the_story_in_the_middle(self) -> None:
        first, middle, last = (
            self.publish(self.write(title)) for title in ("First", "Middle", "Last")
        )
        put_offline(first, replaced_by=middle)
        put_away(put_offline(middle, replaced_by=last))
        over = timezone.now() - timedelta(days=31)
        Post.objects.filter(pk=middle.pk).update(deleted_at=over)
        self.assertEqual(purge_deleted_stories(), 1)
        for slug in ("first", "middle"):
            with self.subTest(slug=slug):
                self.assertEqual(read_story_address(slug=slug).moved_to, last)

    def test_a_story_and_the_one_in_its_place_go_in_one_night(self) -> None:
        old, new = self.publish(self.write("Old")), self.publish(self.write("New"))
        put_offline(old, replaced_by=new)
        for post in (old, put_offline(new)):
            put_away(post)
        Post.objects.update(deleted_at=timezone.now() - timedelta(days=31))
        self.assertEqual(purge_deleted_stories(), 2)
        self.assertFalse(Post.objects.exists())

    def test_the_photos_of_a_story_go_unless_another_story_names_them(self) -> None:
        names = ("cover", "inside", "shared", "older", "free")
        made = PostPhoto.objects.bulk_create(
            PostPhoto(image=f"content/{name}.webp", width=10, height=10)
            for name in names
        )
        photos = dict(zip(names, made, strict=True))

        def show(name: str) -> dict[str, Any]:
            words = [{"type": "photoTitle"}, {"type": "photoLine"}]
            attrs = {"photo": photos[name].pk, "alt": name}
            photo = {"type": "photo", "attrs": attrs, "content": words}
            return {"type": "pictures", "content": [photo]}

        post = self.write("Herons", paragraph("They fly."), show("inside"))
        older = {**get_working_copy(post=post), "photo": photos["older"].pk}
        PostVersion.objects.create(post=post, data=older)
        post = self.change(post, photo=photos["cover"].pk)
        PostVersion.objects.create(post=post, data=story_data("Herons", show("shared")))
        self.write("Storks", paragraph("They stand."), show("shared"))
        SharePicture.objects.create(
            post=post, shape="wide", image="content/share.jpg", width=10, height=10
        )
        put_away(post)
        Post.objects.filter(pk=post.pk).update(
            deleted_at=timezone.now() - timedelta(days=31)
        )
        with (
            patch("content.files.default_storage.delete") as delete,
            self.captureOnCommitCallbacks(execute=True),
        ):
            self.assertEqual(purge_deleted_stories(), 1)
        self.assertEqual(
            set(PostPhoto.objects.all()), {photos["shared"], photos["free"]}
        )
        gone = {call.args[0] for call in delete.call_args_list}
        self.assertLessEqual(
            {"content/share.jpg", "content/cover.webp", "content/inside.webp"}, gone
        )
        self.assertNotIn("content/shared.webp", gone)

    def test_a_confirmed_story_has_to_be_loaded_again_elsewhere(self) -> None:
        fact = {"text": "They fly.", "source": "", "checked_on": "2024-01-05"}
        post = self.publish(self.write("Herons", paragraph("They fly."), facts=[fact]))
        behind = post.version
        old = get_working_copy(post=post)
        self.assertEqual(
            confirm_story(post=post, version=post.version).checked_on, get_today()
        )
        with self.assertRaises(StoryChangedElsewhereError):
            save_draft(post=post, data=old, version=behind, window="there")
        post = self.change(Post.objects.get(pk=post.pk), title="Storks")
        behind = post.version
        confirm_story(post=post, version=post.version)
        with self.assertRaises(StoryChangedElsewhereError):
            save_draft(post=post, data=old, version=behind, window="here")

    def test_a_topic_opens_with_five_stories_and_closes_below_three(self) -> None:
        topic = make_topic()
        posts = [make_story(f"Story {number}", topic=topic) for number in range(4)]
        topic.refresh_from_db()
        self.assertFalse(topic.is_listed)
        posts.append(make_story("Story 5", topic=topic))
        topic.refresh_from_db()
        self.assertTrue(topic.is_listed)
        for post in posts[:2]:
            put_offline(post)
        topic.refresh_from_db()
        self.assertTrue(topic.is_listed)
        put_offline(posts[2])
        refresh_topics()
        topic.refresh_from_db()
        self.assertFalse(topic.is_listed)

    def test_a_story_from_before_is_read_from_its_sections(self) -> None:
        topic = Topic.objects.create(name="Care", slug="care")
        post = Post.objects.create(
            title="Wax", slug="wax", topic=topic, published_at=timezone.now()
        )
        PostSection.objects.create(post=post, heading="Once a year", text="Use wax.")
        data = get_working_copy(post=post)
        check_story(data=data)
        self.assertEqual(get_plain_text(document=data["body"]), "Once a year. Use wax.")


class DayTests(SimpleTestCase):
    def test_a_day_begins_at_midnight_in_bulgaria(self) -> None:
        evening = datetime(2027, 1, 13, 22, 30, tzinfo=UTC)
        self.assertEqual(read_clock(moment=evening).date(), date(2027, 1, 14))
        with patch("django.utils.timezone.now", return_value=evening):
            self.assertEqual(get_today(), date(2027, 1, 14))


@page_settings
class StoryListTests(TestCase):
    def test_a_topic_shows_the_piece_of_its_newest_story(self) -> None:
        care = make_topic("Care")
        owl, heron, bear = (make_piece(name) for name in ("Owl", "Heron", "Bear"))
        make_cutout(owl)
        make_cutout(bear, is_rough=True)
        cut = make_cutout(heron, cut="photo")
        for piece, how in ((owl, "usual"), (heron, "photo"), (bear, "usual")):
            make_story(piece.name, topic=care, opening="piece", piece=piece.pk, cut=how)
        self.assertEqual(list_topic_cutouts(), {care.pk: cut})

    def test_a_topic_without_a_piece_borrows_one_from_the_shop(self) -> None:
        care, meaning = make_topic("Care"), make_topic("Meaning")
        pages = []
        cuts = {}
        for name in ("Owl", "Heron"):
            piece = make_piece(name)
            (photo,) = ProductImage.objects.bulk_create(
                [ProductImage(product=piece, image="photo.webp")]
            )
            page = make_collection(f"{name}s", cover=photo)
            pages.append(link(page.name, "collection", page.pk))
            cuts[name] = make_cutout(piece)
        make_story("Wax", paragraph(pages[1]), topic=care)
        make_story("Signs", paragraph(*pages), topic=meaning)
        self.assertEqual(
            list_topic_cutouts(), {meaning.pk: cuts["Owl"], care.pk: cuts["Heron"]}
        )

    def test_a_finished_story_has_all_that_the_journal_asks(self) -> None:
        links = [
            link(name, "collection", make_collection(name).pk)
            for name in ("Owls", "Bronze")
        ]
        row = {"type": "pieceRow", "attrs": {"ids": [make_piece("Owl").pk]}}
        source = {"who": "A museum", "title": "", "address": "", "language": ""}
        whole = make_story("Whole", paragraph(*links), row, sources=[source])
        self.assertFalse(is_finished(post=whole))
        whole.checked_on = get_today()
        self.assertTrue(is_finished(post=whole))
        empty = {"who": " ", "title": "", "address": "", "language": "la"}
        whole.sources = [empty]
        self.assertFalse(is_finished(post=whole))
        for post in (
            make_story("No row", paragraph(*links), sources=[source]),
            make_story("One link", paragraph(links[0]), row, sources=[source]),
            make_story("No source", paragraph(*links), row),
        ):
            post.checked_on = get_today()
            with self.subTest(title=post.title):
                self.assertFalse(is_finished(post=post))


@page_settings
class PhotoTests(TestCase):
    def file(self, image: Image.Image, **options: Any) -> ContentFile:
        content = BytesIO()
        image.save(content, options.pop("format", "JPEG"), **options)
        return ContentFile(content.getvalue())

    def size(self, photo: PostPhoto) -> tuple[int, int]:
        with photo.image.open("rb") as file, Image.open(file) as image:
            return image.size

    def test_a_photo_stands_upright_and_forgets_where_it_was_taken(self) -> None:
        image = Image.new("RGB", (600, 400), "gray")
        exif = Image.Exif()
        exif[0x0112] = 6
        exif[0x010F] = "A phone"
        photo = keep_photo(file=self.file(image, exif=exif), name="IMG_1.jpg")
        self.assertEqual((photo.width, photo.height), (400, 600))
        self.assertEqual(self.size(photo), (400, 600))
        with photo.image.open("rb") as file, Image.open(file) as stored:
            self.assertFalse(stored.getexif())

    def test_a_large_photo_is_made_smaller_and_a_clear_one_gets_white(self) -> None:
        photo = keep_photo(
            file=self.file(Image.new("RGBA", (5120, 2560), (0, 0, 0, 0)), format="PNG"),
            name="scan.png",
        )
        self.assertEqual((photo.width, photo.height), (2560, 1280))
        with photo.image.open("rb") as file, Image.open(file) as stored:
            self.assertGreater(min(stored.convert("L").tobytes()), 250)

    def test_only_what_is_read_as_a_whole_has_to_be_small(self) -> None:
        image = Image.new("L", (1000, 2400), 200)
        limits = "content.services.photos"
        with (
            patch(f"{limits}.LONGEST", 600),
            patch(f"{limits}.MOST_PIXELS", 1_000_000),
        ):
            photo = keep_photo(file=self.file(image), name="a.jpg")
            self.assertEqual((photo.width, photo.height), (250, 600))
            with self.assertRaises(UnreadablePhotoError):
                keep_photo(file=self.file(image, format="PNG"), name="a.png")

    def test_a_scan_with_16_bits_keeps_its_tones(self) -> None:
        ramp = Image.linear_gradient("L").convert("I;16").point(lambda tone: tone * 257)
        photo = keep_photo(file=self.file(ramp, format="PNG"), name="scan.png")
        with photo.image.open("rb") as file, Image.open(file) as stored:
            tones = stored.convert("L").tobytes()[:: stored.width]
        for row in (0, 64, 128, 255):
            self.assertAlmostEqual(tones[row], row, delta=3)

    def test_a_see_through_colour_beside_a_profile_gets_white(self) -> None:
        image = Image.new("RGB", (300, 300), "red")
        profile = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
        file = self.file(
            image, format="PNG", transparency=(255, 0, 0), icc_profile=profile
        )
        photo = keep_photo(file=file, name="clear.png")
        with photo.image.open("rb") as stored, Image.open(stored) as picture:
            self.assertGreater(min(picture.convert("L").tobytes()), 250)

    def test_a_decoder_that_gives_up_is_a_damaged_photo(self) -> None:
        file = self.file(Image.new("RGB", (300, 300), "gray"))
        trouble = RuntimeError("Failed to decode")
        with (
            patch("content.services.photos.put_on_white", side_effect=trouble),
            self.assertRaises(UnreadablePhotoError),
        ):
            keep_photo(file=file, name="a.avif")

    def test_the_same_photo_is_kept_once(self) -> None:
        image = Image.new("RGB", (600, 400), "gray")
        first = keep_photo(file=self.file(image), name="a.jpg")
        self.assertEqual(keep_photo(file=self.file(image), name="b.jpg"), first)

    def test_what_is_no_photo_is_refused(self) -> None:
        with self.assertRaises(NotAPhotoError):
            keep_photo(file=ContentFile(b"%PDF-1.7"), name="a.pdf")
        with self.assertRaises(PhotoTooSmallError) as caught:
            keep_photo(
                file=self.file(Image.new("RGB", (200, 300), "gray")), name="small.jpg"
            )
        self.assertIn("small.jpg is 200 px wide", caught.exception.messages[0])

    def test_a_turned_photo_gets_a_new_file(self) -> None:
        photo = keep_photo(
            file=self.file(Image.new("RGB", (600, 400), "gray")), name="a.jpg"
        )
        PostPhoto.objects.update(focus_x=20, focus_y=70)
        photo.refresh_from_db()
        old = photo.image.name
        photo = turn_photo(photo=photo)
        self.assertNotEqual(photo.image.name, old)
        self.assertEqual((photo.width, photo.height), (400, 600))
        self.assertEqual((photo.focus_x, photo.focus_y), (30, 20))
        self.assertEqual(self.size(photo), (400, 600))

    def test_a_photo_is_ready_once_its_copies_are_made(self) -> None:
        photo = keep_photo(
            file=self.file(Image.new("RGB", (600, 400), "gray")), name="a.jpg"
        )
        self.assertFalse(photo.is_ready)
        self.assertEqual(photo.picture.src, photo.image.url)
        self.assertEqual(photo.picture.thumbnail, photo.image.url)
        prepare_photo(photo=photo)
        photo.refresh_from_db()
        self.assertTrue(photo.is_ready)
        self.assertIn(" 600w", photo.picture.webp)
        self.assertNotEqual(photo.picture.thumbnail, photo.image.url)

    def test_what_is_known_of_a_photo_changes_in_every_story(self) -> None:
        photo = keep_photo(
            file=self.file(Image.new("RGB", (600, 400), "gray")), name="a.jpg"
        )
        prepare_photo(photo=photo)
        with self.captureOnCommitCallbacks() as waiting:
            describe_photo(photo=photo, values={"focus_x": 20, "origin": "own"})
        self.assertEqual(waiting, [])
        with self.captureOnCommitCallbacks() as waiting:
            describe_photo(photo=photo, values={"origin": "generated"})
        self.assertEqual(len(waiting), 1)
        photo.refresh_from_db()
        self.assertEqual((photo.focus_x, photo.origin), (20, "generated"))
        with self.assertRaises(ValidationError):
            describe_photo(photo=photo, values={"focus_x": 101})

    def test_a_picture_needs_a_description_and_an_origin(self) -> None:
        photo = keep_photo(
            file=self.file(Image.new("RGB", (600, 400), "gray")), name="a.jpg"
        )
        post = start_story()
        data = story_data(
            "Herons", opening="photo", photo=photo.pk, topic=make_topic().pk
        )
        codes = [row.code for row in list_problems(data=data, post=post)]
        self.assertEqual(codes, ["no_description", "no_origin"])
        PostPhoto.objects.update(origin="museum")
        codes = [
            row.code
            for row in list_problems(data=data | {"photo_alt": "Photo"}, post=post)
        ]
        self.assertEqual(codes, ["weak_description", "no_credit"])


class BrokenFileTests(SimpleTestCase):
    """What a person reads about a file that cannot be read, in the form it came in."""

    lines = (
        "{",
        '  "format": "sculpturesly-story",',
        '  "version": 1,',
        '  "story": {',
        '    "title": "How to wax a statue",',
        '    "standfirst": "Wash it, dry it and wax it."',
        "  }",
        "}",
    )

    def reason(self, old: str = "", new: str = "") -> str:
        """Return the reason for the good file with one thing changed in it."""
        good = "\n".join(self.lines)
        self.assertIn(old, good)
        return read_reason(good.replace(old, new, 1).encode())

    def test_a_good_file_is_read(self) -> None:
        self.assertEqual(self.reason(), "")

    def test_a_missing_comma_is_named_with_the_line_that_lacks_it(self) -> None:
        reason = self.reason('wax a statue",', 'wax a statue"')
        self.assertIn('in line 5, before “"standfirst"', reason)
        self.assertIn("a comma is missing", reason)

    def test_a_quotation_mark_inside_the_words_is_named_as_a_cause(self) -> None:
        reason = self.reason("a statue", 'a "statue"')
        self.assertIn("in line 5, before “statue", reason)
        self.assertIn("a quotation mark inside the words has no backslash", reason)

    def test_curly_quotation_marks_are_named(self) -> None:
        self.assertIn("in line 5, at ““title”", self.reason('"title"', "“title”"))
        reason = self.reason('"How to wax a statue"', "“How to wax a statue”")
        self.assertIn("in line 5", reason)
        self.assertIn("straight quotation marks", reason)

    def test_a_comma_too_many_is_named(self) -> None:
        reason = self.reason('wax it."', 'wax it.",')
        self.assertEqual(reason, "in line 6, at “,”, there is a comma too many")

    def test_a_new_line_inside_the_words_is_named(self) -> None:
        reason = self.reason("dry it and", "dry it\nand")
        self.assertIn('in line 6, after “"standfirst": "Wash it, dry it”', reason)
        self.assertIn("the line ends inside the words", reason)

    def test_a_file_that_was_cut_off_says_where_it_ends(self) -> None:
        whole = "\n".join(self.lines).encode()
        end = whole.index(b'    "standfirst"')
        self.assertEqual(
            read_reason(whole[:end]), "it ends after line 5, before the story does"
        )
        self.assertIn("the file ends inside the words", read_reason(whole[:120]))

    def test_words_after_the_end_are_named(self) -> None:
        whole = "\n".join(self.lines).encode()
        self.assertIn("in line 9", read_reason(whole + b"\n" + whole))

    def test_a_name_that_stands_twice_hides_nothing(self) -> None:
        reason = self.reason('"standfirst"', '"title"')
        self.assertEqual(reason, "“title” stands twice in the same place")

    def test_a_file_from_a_word_processor_says_what_to_do_instead(self) -> None:
        advice = "Start a new story and paste the text there"
        for start in (b"PK\x03\x04", b"\xd0\xcf\x11\xe0", b"{\\rtf1", b"%PDF-1.7"):
            with self.subTest(start=start):
                reason = read_reason(start + b" more")
                self.assertIn("it comes from a word processor", reason)
                self.assertIn(advice, reason)
        self.assertIn(advice, read_reason(b"How to wax a statue\n\nWash it."))

    def test_other_letters_than_utf8_are_named_with_their_line(self) -> None:
        reason = read_reason('{\n"title": "Café"}'.encode("latin-1"))
        self.assertIn("line 2", reason)
        self.assertIn("Save it as UTF-8", reason)

    def test_the_mark_at_the_start_that_some_programs_write_is_no_fault(self) -> None:
        whole = "\n".join(self.lines)
        self.assertEqual(read_reason(whole.encode("utf-8-sig")), "")

    def test_a_file_of_something_else_is_refused(self) -> None:
        self.assertEqual(read_reason(b"  \n"), "it is empty")
        self.assertIn("it is not the file of a story", read_reason(b'{"a": 1}'))
        self.assertIn("it is not the file of a story", read_reason(b"[1]"))
        self.assertIn("“version” can only be 1", self.reason("1", "2"))
        self.assertEqual(self.reason('"story"', '"text"'), "“text” is not known")

    def test_a_file_that_would_break_the_reader_is_refused(self) -> None:
        deep = b'{"a": ' + b"[" * 100_000 + b"]" * 100_000 + b"}"
        self.assertEqual(read_reason(deep), "it is nested too deeply")
        self.assertIn("far too long", self.reason("1", "1" * 5000))
        self.assertIn("a broken letter", self.reason("Wash", "Wash\\u0000"))
        self.assertIn("a broken letter", self.reason("Wash", "Wash\\ud83d"))
        self.assertIn("over 11 MB", read_reason(b"{" + b" " * LARGEST_FILE))


class WrongFieldTests(SimpleTestCase):
    """What a person reads about a file whose fields hold something else."""

    def reason(self, *parts: Any, **fields: Any) -> str:
        return read_reason(json.dumps(draft_file(*parts, **fields)).encode())

    def photo_reason(self, **values: Any) -> str:
        given = draft_file(photos={"woodcut-1498": values})
        return read_reason(json.dumps(given).encode())

    def test_an_unknown_field_is_named_with_the_one_that_was_meant(self) -> None:
        self.assertEqual(self.reason(titel="x"), "“titel” is not known, but “title” is")
        self.assertEqual(self.reason(colour="x"), "“colour” is not known")

    def test_words_that_are_too_long_are_counted(self) -> None:
        self.assertEqual(
            self.reason(title="x" * 132), "“title” has 132 letters, and 120 fit"
        )

    def test_a_choice_names_what_it_can_be(self) -> None:
        self.assertEqual(
            self.reason(opening="picture"),
            "“opening” can only be piece, photo or words",
        )
        self.assertEqual(
            self.reason(pages=[{"address": "/collection/bronze/", "is_about": 1}]),
            "in “pages”, number 1, “is_about” can only be true or false",
        )

    def test_a_fact_and_a_source_are_named_by_their_number(self) -> None:
        self.assertEqual(
            self.reason(facts=[{}, {"text": "a", "checked_on": "24.12.2026"}]),
            "in “facts”, number 2, “checked_on” can only be a day such as 2026-12-24",
        )
        self.assertIn(
            "in “sources”, number 1, “address” can only be an address that begins "
            "with / or https://",
            self.reason(sources=[{"address": "www.metmuseum.org"}]),
        )
        self.assertIn(
            "“facts” has 201 rows, and 200 fit", self.reason(facts=[{}] * 201)
        )

    def test_a_part_of_the_text_is_named_by_its_number_and_its_words(self) -> None:
        wrong = {**paragraph("Wash a bronze"), "attrs": {"level": 2}}
        self.assertEqual(
            self.reason(paragraph("First."), wrong),
            "in part 2 of the text, “Wash a bronze”, “level” is not known",
        )
        heading = {"type": "heading", "attrs": {"level": 4}, "content": [text("Wax")]}
        self.assertEqual(
            self.reason(heading),
            "in part 1 of the text, “Wax”, “level” can only be 2 or 3",
        )

    def test_a_part_that_does_not_belong_is_named(self) -> None:
        self.assertIn("“quote” is not known", self.reason({"type": "quote"}))
        self.assertIn("“type” is missing", self.reason({"content": []}))
        self.assertIn("“text” cannot stand by itself", self.reason(text("Wax")))
        bold = {"type": "heading", "content": [text("Wax", BOLD)]}
        self.assertEqual(
            self.reason(paragraph("First."), bold),
            "in part 2 of the text, “Wax”, heading holds a mark that does not belong",
        )
        self.assertIn(
            "“underline” is not known",
            self.reason(paragraph(text("Wax", {"type": "underline"}))),
        )
        self.assertIn(
            "“pictures” has 7 parts, and 6 fit",
            self.reason({"type": "pictures", "content": [{"type": "photo"}] * 7}),
        )

    def test_a_row_and_a_link_go_by_names_and_not_by_numbers(self) -> None:
        self.assertIn(
            "in part 1 of the text, pieceRow, “ids” is not known",
            self.reason({"type": "pieceRow", "attrs": {"ids": [5]}}),
        )
        self.assertIn(
            "“skus” can only be a list of up to 8 SKUs",
            self.reason({"type": "pieceRow", "attrs": {"skus": ["A"] * 9}}),
        )
        numbered = {"type": "link", "attrs": {"kind": "piece", "id": 5}}
        self.assertIn(
            "“kind” is not known", self.reason(paragraph(text("Wax", numbered)))
        )

    def test_a_photo_is_named_with_what_is_wrong(self) -> None:
        self.assertEqual(
            self.photo_reason(data="not a photo!"),
            "in the photo “woodcut-1498”, “data” does not hold a photo",
        )
        self.assertIn(
            "“licence” can only be free, by-4.0", self.photo_reason(licence="CC0")
        )
        self.assertIn(
            "“license” is not known, but “licence” is",
            self.photo_reason(license="free"),
        )
        self.assertIn(
            "“focus_x” can only be a whole number from 0 to 100",
            self.photo_reason(focus_x=120),
        )
        self.assertIn(
            "“address” can only be an address that begins with https://",
            self.photo_reason(address="/about/"),
        )
        self.assertIn("“licence_read_on”", self.photo_reason(licence_read_on="today"))

    def test_what_is_left_out_or_null_takes_its_usual_value(self) -> None:
        given = draft_file(
            {"type": "pictures", "content": [{"type": "photo"}]},
            photos={"woodcut": {"file": "woodcut.jpg", "licence_read_on": None}},
            topic=None,
        )
        draft = read_draft_file(content=json.dumps(given).encode())
        self.assertEqual(draft.story["topic"], "")
        self.assertEqual(draft.story["opening"], "words")
        photo = draft.photos["woodcut"]
        self.assertEqual((photo.file, photo.content), ("woodcut.jpg", b""))
        self.assertIsNone(photo.values["licence_read_on"])
        self.assertEqual(photo.values["focus_x"], 50)
        [pictures] = draft.story["body"]["content"]
        [shown] = pictures["content"]
        self.assertEqual(
            [part["type"] for part in shown["content"]], ["photoTitle", "photoLine"]
        )


@page_settings
class BringInDraftTests(TestCase):
    def photo(self, content: bytes = b"", **values: Any) -> dict[str, Any]:
        return {
            "data": encoded(content or picture()),
            "file": "woodcut-1498.jpg",
            "origin": "museum",
            "holder": "Rijksmuseum",
            "licence": "free",
        } | values

    def test_a_file_becomes_a_draft_of_its_own(self) -> None:
        topic = make_topic("Care")
        post = bring_in(
            draft_file(
                topic="care",
                slug="wax-a-statue",
                facts=[{"text": "Wash it first."}],
            )
        )
        self.assertEqual(post.arrival, "new")
        self.assertIsNone(post.published_at)
        data = get_working_copy(post=post)
        check_story(data=data)
        self.assertEqual(data["title"], "How to wax a statue")
        self.assertEqual((data["topic"], data["slug"]), (topic.pk, "wax-a-statue"))
        self.assertEqual(
            data["facts"], [{"text": "Wash it first.", "source": "", "checked_on": ""}]
        )
        self.assertEqual(post.title, "How to wax a statue")

    def test_pieces_and_pages_are_found_by_their_names(self) -> None:
        horse = make_piece("Horse")
        ProductVariant.objects.filter(product=horse).update(sku="TBB-23")
        bronze = make_filter("Material", "Bronze")["bronze"]
        page = make_collection("Bronze")
        row = {
            "type": "pieceRow",
            "attrs": {"address": "/collection/bronze/", "material": "bronze"},
        }
        post = bring_in(
            draft_file(
                {"type": "pieceRow", "attrs": {"skus": ["tbb-23 ", "TBB-23"]}},
                row,
                paragraph(to_address("a horse", "/product/horse/")),
                opening="piece",
                piece="TBB-23",
                pages=[{"address": "/collection/bronze/", "is_on_pieces": True}],
            )
        )
        data = get_working_copy(post=post)
        by_hand, by_page, line = data["body"]["content"]
        self.assertEqual(by_hand["attrs"], {"ids": [horse.pk]})
        self.assertEqual(
            by_page["attrs"],
            {"page": "collection", "page_id": page.pk, "material": bronze.pk},
        )
        self.assertEqual(
            line["content"][0]["marks"][0]["attrs"],
            {"kind": "piece", "id": horse.pk, "address": ""},
        )
        self.assertEqual(data["piece"], horse.pk)
        self.assertEqual(
            data["pages"],
            [
                {
                    "kind": "collection",
                    "id": page.pk,
                    "is_about": True,
                    "is_on_pieces": True,
                }
            ],
        )

    def test_a_topic_is_found_by_its_former_address(self) -> None:
        topic = make_topic("Home & garden")
        remember_slug(row=topic, old_slug="rooms")
        post = bring_in(draft_file(topic="rooms"))
        self.assertEqual(get_working_copy(post=post)["topic"], topic.pk)
        self.assertEqual(list_gaps(post), [])

    def test_a_page_that_the_file_names_twice_stands_there_once(self) -> None:
        page = make_collection("Bronze")
        pages = [
            {"address": "/collection/bronze/", "is_on_pieces": True},
            {"address": "/collection/bronze"},
        ]
        [row] = get_working_copy(post=bring_in(draft_file(pages=pages)))["pages"]
        self.assertEqual((row["id"], row["is_on_pieces"]), (page.pk, True))

    def test_a_row_keeps_the_pieces_that_the_shop_has(self) -> None:
        horse = make_piece("Horse")
        row = {"type": "pieceRow", "attrs": {"skus": ["TS1", "horse", "TS2"]}}
        post = bring_in(draft_file(paragraph("Look."), row, paragraph("End.")))
        parts = get_working_copy(post=post)["body"]["content"]
        self.assertEqual(
            [part["type"] for part in parts],
            ["paragraph", "pieceRow", "gap", "gap", "paragraph"],
        )
        self.assertEqual(parts[1]["attrs"]["ids"], [horse.pk])
        self.assertEqual(
            list_gaps(post),
            [
                ("piece", "The shop has no piece TS1."),
                ("piece", "The shop has no piece TS2."),
            ],
        )

    def test_a_row_without_anything_left_gives_way_to_its_gaps(self) -> None:
        empty = {"type": "pieceRow", "attrs": {"skus": ["TS1"]}}
        titled = {
            "type": "pieceRow",
            "attrs": {"address": "/collection/owls/", "heading": "Owls to look at"},
        }
        post = bring_in(draft_file(empty, titled))
        parts = get_working_copy(post=post)["body"]["content"]
        self.assertEqual([part["type"] for part in parts], ["gap", "pieceRow", "gap"])
        self.assertEqual(parts[1]["attrs"]["heading"], "Owls to look at")

    def test_a_link_to_nothing_leaves_its_words_and_a_gap_after_the_part(self) -> None:
        post = bring_in(
            draft_file(
                paragraph(
                    "Wax ",
                    to_address("bronze", "/collection/bronze/"),
                    " and ",
                    to_address("iron", "/collection/bronze/"),
                    " alike.",
                ),
                paragraph("End."),
            )
        )
        first, gap, _ = get_working_copy(post=post)["body"]["content"]
        self.assertEqual(first, paragraph("Wax bronze and iron alike."))
        self.assertEqual(
            gap["attrs"],
            {"kind": "page", "text": "The shop has no page /collection/bronze/."},
        )

    def test_what_is_missing_outside_the_text_stands_at_its_end_once(self) -> None:
        make_topic("Care")
        missing = "/collection/owls/"
        post = bring_in(
            draft_file(
                paragraph(to_address("owls", missing)),
                paragraph("End."),
                {"type": "pieceRow", "attrs": {"material": "gold", "heading": "Gold"}},
                topic="metals",
                pages=[{"address": missing}, {"address": "/category/animals/"}],
                photos={"woodcut": self.photo(piece="TS9")},
            )
        )
        data = get_working_copy(post=post)
        self.assertIsNone(data["topic"])
        self.assertEqual(data["pages"], [])
        self.assertEqual(
            list_gaps(post),
            [
                ("page", "The shop has no page /collection/owls/."),
                ("piece", "The shop has no material gold."),
                ("page", "The shop has no topic metals."),
                ("page", "The shop has no page /category/animals/."),
                ("piece", "The shop has no piece TS9."),
            ],
        )

    def test_a_missing_main_picture_is_an_empty_field(self) -> None:
        make_topic("Care")
        for fields in (
            {"opening": "piece", "piece": "TS1"},
            {"opening": "photo", "photo": "woodcut", "photo_alt": "Four riders."},
        ):
            with self.subTest(fields=fields):
                given = draft_file(topic="care")
                given["story"] |= fields
                post = bring_in(given)
                data = get_working_copy(post=post)
                self.assertIsNone(data[fields["opening"]])
                self.assertEqual(list_gaps(post), [])
                codes = [row.code for row in list_problems(data=data, post=post)]
                self.assertEqual(len(codes), 1)

    def test_a_missing_photo_keeps_its_words_and_leaves_a_gap(self) -> None:
        shown = {
            "type": "photo",
            "attrs": {"photo": "woodcut", "alt": "Four riders."},
            "content": [
                {"type": "photoTitle", "content": [text("Riders")]},
                {"type": "photoLine", "content": [text("Cut in 1498.")]},
            ],
        }
        post = bring_in(draft_file({"type": "pictures", "content": [shown]}))
        pictures, gap = get_working_copy(post=post)["body"]["content"]
        [kept] = pictures["content"]
        self.assertEqual(kept["attrs"], {"photo": None, "alt": "Four riders."})
        self.assertEqual(kept["content"], shown["content"])
        self.assertEqual(
            gap["attrs"], {"kind": "picture", "text": "The shop has no photo woodcut."}
        )

    def test_a_photo_is_kept_with_what_the_file_says_of_it(self) -> None:
        horse = make_piece("Horse")
        photo = self.photo(
            maker="Albrecht Dürer",
            title="The Four Horsemen",
            year="1498",
            address="https://www.rijksmuseum.nl/en/collection/RP-P-OB-1419",
            licence_read_on="2026-12-20",
            is_changed=True,
            focus_x=30,
            alt="A woodcut of four riders.",
            piece="HORSE",
        )
        post = bring_in(
            draft_file(photos={"woodcut": photo}, opening="photo", photo="woodcut")
        )
        kept = PostPhoto.objects.get()
        self.assertEqual(get_working_copy(post=post)["photo"], kept.pk)
        self.assertEqual(
            (kept.name, kept.maker, kept.title, kept.year, kept.origin, kept.licence),
            (
                "woodcut-1498.jpg",
                "Albrecht Dürer",
                "The Four Horsemen",
                "1498",
                "museum",
                "free",
            ),
        )
        self.assertEqual(kept.licence_read_on, date(2026, 12, 20))
        self.assertEqual((kept.is_changed, kept.focus_x, kept.focus_y), (True, 30, 50))
        self.assertEqual(kept.product, horse)
        self.assertEqual((kept.width, kept.height), (800, 600))
        self.assertTrue(default_storage.exists(str(kept.image.name)))

    def test_what_the_shop_knows_of_a_photo_stays_and_the_rest_is_added(self) -> None:
        known = keep_photo(
            file=ContentFile(picture()), name="riders.jpg", origin="museum", year="1498"
        )
        post = bring_in(
            draft_file(photos={"woodcut": self.photo(year="1511", maker="Dürer")})
        )
        known.refresh_from_db()
        self.assertEqual(PostPhoto.objects.count(), 1)
        self.assertEqual((known.year, known.maker), ("1498", "Dürer"))
        self.assertEqual((known.holder, known.licence), ("Rijksmuseum", "free"))
        self.assertEqual(
            list_gaps(post),
            [
                (
                    "picture",
                    "The shop has other details of the photo riders.jpg and kept them.",
                )
            ],
        )

    def test_a_photo_that_is_only_named_is_found_when_there_is_one(self) -> None:
        known = keep_photo(file=ContentFile(picture()), name="riders.jpg")
        named = {"woodcut": {"file": "riders.jpg"}}
        given = draft_file(photos=named, opening="photo", photo="woodcut")
        self.assertEqual(get_working_copy(post=bring_in(given))["photo"], known.pk)
        given = draft_file(opening="photo", photo="riders.jpg")
        self.assertEqual(get_working_copy(post=bring_in(given))["photo"], known.pk)
        keep_photo(file=ContentFile(picture(colour="red")), name="riders.jpg")
        self.assertIsNone(get_working_copy(post=bring_in(given))["photo"])

    def test_a_file_that_fails_adds_nothing_and_leaves_no_photo_behind(self) -> None:
        known = keep_photo(file=ContentFile(picture(colour="red")), name="kept.jpg")
        folder = str(known.image.name).rpartition("/")[0]
        faults = {
            b"no photo at all": "is not a JPEG, PNG, WebP or AVIF picture",
            picture(size=(1200, 900))[:900]: "is damaged or far too large",
            picture(size=(100, 100)): "is too small to show",
        }
        for content, words in faults.items():
            with self.subTest(words=words):
                photos = {
                    "good": self.photo(),
                    "known": self.photo(picture(colour="red")),
                    "bad": self.photo(content),
                }
                with self.assertRaises(UnreadableDraftError) as caught:
                    bring_in(draft_file(photos=photos))
                self.assertIn(f"the photo “bad” {words}", str(caught.exception))
                self.assertFalse(Post.objects.exists())
                self.assertEqual(PostPhoto.objects.get(), known)
                _, files = default_storage.listdir(folder)
                self.assertEqual(files, [str(known.image.name).rpartition("/")[2]])

    def test_a_broken_file_adds_nothing(self) -> None:
        with self.assertRaises(UnreadableDraftError) as caught:
            bring_in_draft(file=ContentFile(b'{"format": '))
        self.assertIn("Nothing was added.", str(caught.exception))
        self.assertFalse(Post.objects.exists())

    def test_the_copies_of_a_photo_are_made_once_the_story_is_there(self) -> None:
        with self.captureOnCommitCallbacks() as callbacks:
            bring_in(draft_file(photos={"woodcut": self.photo()}))
        self.assertEqual(len(callbacks), 1)


class PlaceTests(TestCase):
    """Where a draft goes whose address the shop knows already."""

    def test_the_file_of_a_public_story_waits_beside_it(self) -> None:
        public = make_story("Wax a statue", slug="wax-a-statue")
        post = bring_in(draft_file(slug="wax-a-statue"))
        self.assertEqual((post, post.arrival), (public, "beside"))
        self.assertEqual(Post.objects.count(), 1)
        self.assertEqual(get_working_copy(post=post)["title"], "How to wax a statue")
        public.refresh_from_db()
        self.assertEqual(public.title, "Wax a statue")
        self.assertEqual(public.version, 3)

    def test_a_former_address_finds_the_story_and_does_not_come_back(self) -> None:
        public = make_story("Wax a statue", slug="wax-a-statue")
        remember_slug(row=public, old_slug="wax-twice")
        post = bring_in(draft_file(slug="wax-twice"))
        self.assertEqual((post, post.arrival), (public, "beside"))
        self.assertEqual(get_working_copy(post=post)["slug"], "wax-a-statue")

    def test_a_public_story_with_changes_keeps_them(self) -> None:
        public = make_story("Wax a statue", slug="wax-a-statue")
        changed = get_working_copy(post=public) | {"title": "My own change"}
        save_draft(post=public, data=changed, version=2, window="mine")
        post = bring_in(draft_file(slug="wax-a-statue"))
        self.assertNotEqual(post, public)
        self.assertEqual(post.arrival, "second")
        self.assertEqual(get_working_copy(post=post)["slug"], "")
        self.assertEqual(get_working_copy(post=public)["title"], "My own change")

    def test_a_second_file_of_the_same_draft_becomes_a_second_draft(self) -> None:
        first = bring_in(draft_file(slug="wax-a-statue"))
        second = bring_in(draft_file(slug="wax-a-statue"))
        self.assertEqual((first.arrival, second.arrival), ("new", "second"))
        self.assertNotEqual(first, second)
        self.assertEqual(get_working_copy(post=second)["slug"], "wax-a-statue")
        put_away(first)
        put_away(second)
        self.assertEqual(bring_in(draft_file(slug="wax-a-statue")).arrival, "new")

    def test_a_story_that_readers_no_longer_see_is_left_alone(self) -> None:
        public = make_story("Wax a statue", slug="wax-a-statue")
        put_offline(public)
        post = bring_in(draft_file(slug="wax-a-statue"))
        self.assertEqual(post.arrival, "second")
        self.assertEqual(get_working_copy(post=post)["slug"], "")
        self.assertEqual(get_working_copy(post=public)["title"], "Wax a statue")
        put_away(public)
        PostDraft.objects.filter(post=public).delete()
        self.assertEqual(bring_in(draft_file(slug="wax-a-statue")).arrival, "second")

    def test_a_story_that_cannot_take_the_file_says_why(self) -> None:
        public = make_story("Wax a statue", slug="wax-a-statue")
        slug = "Wax_a_statue"
        Post.objects.filter(pk=public.pk).update(slug=slug)
        for version in PostVersion.objects.filter(post=public):
            version.data["slug"] = slug
            version.save(update_fields=["data"])
        before = get_working_copy(post=public)
        with self.assertRaises(UnreadableDraftError) as raised:
            bring_in(draft_file(slug=slug))
        self.assertIn("slug", (raised.exception.params or {})["reason"])
        self.assertEqual(Post.objects.count(), 1)
        self.assertEqual(get_working_copy(post=public), before)

    def test_files_without_an_address_are_stories_of_their_own(self) -> None:
        first, second = bring_in(draft_file()), bring_in(draft_file())
        self.assertEqual((first.arrival, second.arrival), ("new", "new"))
        self.assertNotEqual(first, second)


@override_settings(SITE_URL="https://shop.example")
class ReadAddressTests(TestCase):
    """What an address in the file of a draft stands for."""

    def assertStaysAnAddress(self, address: str) -> None:
        self.assertEqual(
            read_address(address=address),
            {"kind": "address", "id": None, "address": address},
        )

    def assertLeadsTo(self, address: str, kind: str, pk: int) -> None:
        self.assertEqual(
            read_address(address=address), {"kind": kind, "id": pk, "address": ""}
        )

    def test_addresses_of_the_shop_lead_to_the_things_themselves(self) -> None:
        story = make_story("Wax", slug="wax")
        rows = {
            "/product/horse/": ("piece", make_piece("Horse").pk),
            "/category/animals/": ("category", make_category("Animals").pk),
            "/collection/bronze/": ("collection", make_collection("Bronze").pk),
            "/blog/wax/": ("story", story.pk),
        }
        for address, (kind, pk) in rows.items():
            for start in ("", "https://shop.example", "http://www.shop.example"):
                with self.subTest(address=address, start=start):
                    self.assertLeadsTo(f"{start}{address}", kind, pk)
                    self.assertLeadsTo(f"{start}{address}".rstrip("/"), kind, pk)

    def test_former_addresses_lead_to_the_thing_of_today(self) -> None:
        horse, animals = make_piece("Horse"), make_category("Animals")
        SlugRedirect.objects.create(old_slug="pony", product=horse)
        SlugRedirect.objects.create(old_slug="beasts", category=animals)
        story = make_story("Wax", slug="wax")
        remember_slug(row=story, old_slug="wax-twice")
        self.assertLeadsTo("/product/pony/", "piece", horse.pk)
        self.assertLeadsTo("/category/beasts/", "category", animals.pk)
        self.assertLeadsTo("/blog/wax-twice/", "story", story.pk)

    def test_the_address_that_a_draft_plans_leads_to_the_draft(self) -> None:
        post = start_story(title="Wax", slug="wax")
        self.assertLeadsTo("/blog/wax/", "story", post.pk)
        put_away(post)
        self.assertIsNone(read_address(address="/blog/wax/"))

    def test_other_pages_of_the_shop_keep_their_address(self) -> None:
        make_collection("Bronze")
        topic = make_topic("Care")
        remember_slug(row=topic, old_slug="upkeep")
        CollectionGroup.objects.create(name="Rooms", slug="rooms")
        for address in (
            "/delivery/",
            "/blog/",
            "/blog/rss.xml",
            "/blog/how-we-write/",
            "/blog/topic/care/",
            "/blog/topic/upkeep/",
            "/collections/rooms/",
            "/collection/bronze/?height=40",
            "/collection/bronze/#pieces",
        ):
            with self.subTest(address=address):
                self.assertStaysAnAddress(address)
                self.assertEqual(
                    read_address(address=f"https://shop.example{address}"),
                    read_address(address=address),
                )

    def test_other_sites_and_headings_are_taken_as_they_are(self) -> None:
        for address in (
            "https://www.metmuseum.org/art/collection/search/1?x=1#y",
            "https://shop.example.org/collection/bronze/",
            "https://shop.example",
            "mailto:care@shop.example",
            "tel:+431234",
            "#wax",
            "",
        ):
            with self.subTest(address=address):
                self.assertStaysAnAddress(address)

    def test_a_page_that_the_shop_does_not_have_leads_nowhere(self) -> None:
        for address in (
            "/collection/owls/",
            "/collection/owls/?height=40",
            "/collections/owls/",
            "/blog/topic/owls/",
            "/blog/owls/",
            "/product/owl/",
            "/owls/",
            "/Collection/Bronze/",
            "https://shop.example/owls/",
            "https://[::1",
        ):
            with self.subTest(address=address):
                self.assertIsNone(read_address(address=address))


@page_settings
class RoundTripTests(TestCase):
    """A story that goes out as a file and comes back is the same story."""

    def photo(self, name: str, colour: str, **values: Any) -> PostPhoto:
        file = ContentFile(picture(colour=colour))
        return keep_photo(file=file, name=name, **values)

    def make_shop(self) -> dict[str, Any]:
        """Create all that the story names but its photos; return the ids by name."""
        horse, owl = make_piece("Horse"), make_piece("Owl")
        ProductVariant.objects.create(
            product=owl, sku="OWL-LARGE", price=5, weight_grams=1, is_default=False
        )
        return {
            "horse": horse.pk,
            "owl": owl.pk,
            "bronze": make_collection("Bronze").pk,
            "animals": make_category("Animals").pk,
            "topic": make_topic("Care").pk,
            "material": make_filter("Material", "Bronze")["bronze"].pk,
            "public": make_story("Cast", slug="cast").pk,
            "planned": start_story(title="Rust", slug="rust").pk,
        }

    def make_photos(self, shop: dict[str, Any]) -> dict[str, Any]:
        """Add three photos to the shop, two of them with nearly the same name."""
        photos = [
            self.photo("Four riders.jpg", "tan", origin="museum", holder="Rijks"),
            self.photo(
                "four-riders.png", "red", origin="scene", product_id=shop["horse"]
            ),
            self.photo("IMG_0001.jpg", "blue", focus_x=0, licence_read_on=date.today()),
        ]
        return shop | {"photos": [photo.pk for photo in photos]}

    def write_story(self, shop: dict[str, Any]) -> dict[str, Any]:
        """Return a working copy that uses every part, mark and field there is."""

        def cell(*lines: Node, kind: str = "tableCell") -> Node:
            values = {"colspan": 1, "rowspan": 1, "colwidth": None}
            return {"type": kind, "attrs": values, "content": list(lines)}

        def item(*parts: Node) -> Node:
            return {"type": "listItem", "content": list(parts)}

        def shown(photo: int | None, alt: str, title: str, *line: Node) -> Node:
            words = {"content": [text(title)]} if title else {}
            return {
                "type": "photo",
                "attrs": {"photo": photo, "alt": alt},
                "content": [
                    {"type": "photoTitle", **words},
                    {"type": "photoLine", **({"content": list(line)} if line else {})},
                ],
            }

        def row(**values: Any) -> Node:
            blank = get_attrs({"type": "pieceRow"})
            return {"type": "pieceRow", "attrs": blank | values}

        first, second, third = shop["photos"]
        everywhere = {"type": "link", "attrs": {"kind": "collection"}}
        everywhere["attrs"] |= {"id": shop["bronze"], "address": ""}
        return empty_story(
            title="How to wax “everything”, from A to Ω",
            standfirst="Wash it, dry it and wax it.",
            slug="wax-everything",
            topic=shop["topic"],
            opening="photo",
            piece=shop["horse"],
            cut="pale",
            photo=third,
            photo_alt="A horse on a table.",
            photo_line="The horse, seen from the side.",
            sources=[
                {
                    "who": "Rijksmuseum",
                    "title": "Vier ruiters",
                    "address": "https://www.rijksmuseum.nl/nl?q=a&b=c",
                    "language": language,
                }
                for language in STORY["sources"]["of"]["language"]["of"]
            ],
            facts=[
                {"text": "Wash it", "source": "A book", "checked_on": "2026-12-20"},
                {"text": "Not checked", "source": "", "checked_on": ""},
            ],
            pages=[
                {
                    "kind": "category",
                    "id": shop["animals"],
                    "is_about": False,
                    "is_on_pieces": False,
                },
                {
                    "kind": "collection",
                    "id": shop["bronze"],
                    "is_about": True,
                    "is_on_pieces": True,
                },
            ],
            search_title="Wax everything",
            search_description="How to wax everything.",
            short_name="Wax",
            fact="care",
            question="Does it need wax?",
            body=body(
                {
                    "type": "heading",
                    "attrs": {"level": 2, "anchor": "begin"},
                    "content": [text("Begin")],
                },
                paragraph(
                    "Go to the ",
                    link("horse", "piece", shop["horse"]),
                    ", the ",
                    link("animals", "category", shop["animals"]),
                    ", the ",
                    text("bronze", everywhere, BOLD, ITALIC),
                    text(" ones", everywhere),
                    " or ",
                    link("how it is cast", "story", shop["public"]),
                    " and ",
                    link("rust", "story", shop["planned"]),
                    ". See ",
                    link("delivery", address="/delivery/"),
                    ", ",
                    link("a museum", address="https://www.metmuseum.org/a?b=1#c"),
                    ", ",
                    link("above", address="#begin"),
                    " or ",
                    link("write", address="mailto:care@shop.example"),
                    text(".", BOLD),
                    text(" Then ", ITALIC),
                    text("stop.", BOLD, ITALIC),
                ),
                {
                    "type": "heading",
                    "attrs": {"level": 3, "anchor": ""},
                    "content": [text("Lists")],
                },
                {
                    "type": "bulletList",
                    "content": [
                        item(paragraph("Water")),
                        item(
                            paragraph("Soap"),
                            {
                                "type": "orderedList",
                                "content": [
                                    item(
                                        paragraph(text("mild", ITALIC)),
                                        {
                                            "type": "bulletList",
                                            "content": [item(paragraph("very"))],
                                        },
                                    )
                                ],
                            },
                            {"type": "bulletList", "content": [item(paragraph("no"))]},
                        ),
                    ],
                },
                {"type": "orderedList", "content": [item(paragraph("Wait."))]},
                {
                    "type": "smallPrint",
                    "content": [
                        text("From a "),
                        link("museum", address="https://www.metmuseum.org/"),
                        text(" book.", ITALIC),
                    ],
                },
                {
                    "type": "comparison",
                    "attrs": {"caption": "Two waxes"},
                    "content": [
                        {
                            "type": "table",
                            "content": [
                                {
                                    "type": "tableRow",
                                    "content": [
                                        cell({"type": "paragraph"}, kind="tableHeader"),
                                        cell(paragraph("Soft"), kind="tableHeader"),
                                    ],
                                },
                                {
                                    "type": "tableRow",
                                    "content": [
                                        cell(paragraph("Price"), kind="tableHeader"),
                                        cell(
                                            paragraph(text("12 euros", BOLD)),
                                            paragraph("for a tin"),
                                        ),
                                    ],
                                },
                            ],
                        }
                    ],
                },
                {
                    "type": "pictures",
                    "attrs": {"layout": "wide"},
                    "content": [
                        shown(first, "Four riders.", "Riders", text("Cut in 1498.")),
                        shown(second, "A horse in a hall.", ""),
                        shown(
                            None,
                            "",
                            "",
                            text("Look at the "),
                            link("horse", "piece", shop["horse"]),
                            text(".", ITALIC),
                        ),
                    ],
                },
                {
                    "type": "pictures",
                    "attrs": {"layout": "beside"},
                    "content": [shown(first, "The same riders.", "")],
                },
                row(
                    heading="Horses",
                    line="Two of them.",
                    ids=[shop["owl"], shop["horse"]],
                    count=3,
                ),
                row(
                    page="collection",
                    page_id=shop["bronze"],
                    material=shop["material"],
                    height=40,
                    price=500,
                    count=8,
                ),
                *(
                    {"type": "gap", "attrs": {"kind": kind, "text": f"A {kind}."}}
                    for kind in NODES["gap"]["attrs"]["kind"]["of"]
                ),
                {"type": "paragraph"},
            ),
        )

    def test_the_story_of_these_tests_uses_all_there_is(self) -> None:
        data = self.write_story(self.make_photos(self.make_shop()))
        check_story(data=data)
        parts = list(walk(data["body"]))
        marks = [mark["type"] for part in parts for mark in part.get("marks", [])]
        self.assertEqual({part["type"] for part in parts}, set(NODES))
        self.assertEqual(set(marks), set(MARKS))
        blank = empty_story()
        self.assertEqual([name for name in data if data[name] == blank[name]], [])

    def test_a_link_keeps_the_letters_in_which_somebody_typed_it(self) -> None:
        for address in ("Https://www.getty.edu/x/", "HTTP://a.example", "Mailto:a@b.c"):
            with self.subTest(address=address):
                written = body(paragraph(link("there", address=address)))
                post = start_story(title="Typed", body=written)
                again = bring_in(get_draft_file(post=post))
                self.assertEqual(get_working_copy(post=again)["body"], written)

    def test_out_and_in_again_gives_the_same_story(self) -> None:
        data = self.write_story(self.make_photos(self.make_shop()))
        file = get_draft_file(post=start_story(**data))
        again = bring_in(json.loads(json.dumps(file)))
        self.assertEqual(get_working_copy(post=again), data)
        self.assertEqual(PostPhoto.objects.count(), 3)

    def test_the_file_names_everything_without_a_number(self) -> None:
        shop = self.make_photos(self.make_shop())
        file = get_draft_file(post=start_story(**self.write_story(shop)))
        self.assertEqual(list(file), ["format", "version", "story", "photos"])
        story = file["story"]
        self.assertEqual(story["topic"], "care")
        self.assertEqual((story["piece"], story["photo"]), ("horse", "img_0001"))
        self.assertEqual(
            [row["address"] for row in story["pages"]],
            ["/category/animals/", "/collection/bronze/"],
        )
        addresses = [
            mark["attrs"]["address"]
            for part in walk(story["body"])
            for mark in part.get("marks", [])
            if mark["type"] == "link"
        ]
        self.assertEqual(
            list(dict.fromkeys(addresses)),
            [
                "/product/horse/",
                "/category/animals/",
                "/collection/bronze/",
                "/blog/cast/",
                "/blog/rust/",
                "/delivery/",
                "https://www.metmuseum.org/a?b=1#c",
                "#begin",
                "mailto:care@shop.example",
                "https://www.metmuseum.org/",
            ],
        )
        by_hand, by_page = (
            part["attrs"]
            for part in story["body"]["content"]
            if part["type"] == "pieceRow"
        )
        self.assertEqual(by_hand["skus"], ["owl", "horse"])
        self.assertEqual(by_page["address"], "/collection/bronze/")
        self.assertEqual(by_page["material"], "bronze")
        self.assertEqual(
            list(file["photos"]), ["img_0001", "four-riders", "four-riders-2"]
        )
        self.assertEqual(file["photos"]["four-riders-2"]["piece"], "horse")
        self.assertEqual(
            file["photos"]["img_0001"]["licence_read_on"], date.today().isoformat()
        )

    def test_a_shop_that_numbers_things_differently_gets_the_same_story(self) -> None:
        shop = self.make_photos(self.make_shop())
        file = get_draft_file(post=start_story(**self.write_story(shop)))
        for model in (PostVersion, Post, PostPhoto, Topic, Product):
            model.objects.all().delete()
        for model in (Category, Collection, Attribute):
            model.objects.all().delete()
        other = self.make_shop()
        self.assertNotEqual(shop["horse"], other["horse"])
        again = bring_in(json.loads(json.dumps(file)))
        check_story(data=get_working_copy(post=again))
        self.assertEqual(
            list_gaps(again),
            [(kind, f"A {kind}.") for kind in NODES["gap"]["attrs"]["kind"]["of"]],
        )
        second = get_draft_file(post=again)
        for photos in (file["photos"], second["photos"]):
            for photo in photos.values():
                self.assertTrue(photo.pop("data"))
        self.assertEqual(second, file)


class TopicTests(TestCase):
    """The topics of content/seed/topics.json, in a new shop and in one from before."""

    def test_a_new_shop_gets_the_five_topics_once(self) -> None:
        self.assertEqual(len(settle_topics()), 5)
        self.assertEqual(
            list(Topic.objects.values_list("name", "slug", "colour")),
            [
                ("Buying", "buying", "green"),
                ("Home & garden", "home-garden", "blue"),
                ("Care", "care", "yellow"),
                ("Meaning", "meaning", "red"),
                ("Craft", "craft", "pink"),
            ],
        )
        self.assertEqual(settle_topics(), [])
        self.assertEqual(Topic.objects.count(), 5)

    def test_the_topics_from_before_become_the_new_ones(self) -> None:
        old = {
            name: Topic.objects.create(name=name, slug=name.lower(), text="Before.")
            for name in ("Making", "Care", "Rooms", "Stories")
        }
        said = settle_topics()
        self.assertEqual(
            said,
            [
                "The topic “Buying” is new.",
                (
                    "The topic “Rooms” is now “Home & garden”. /blog/topic/rooms/ "
                    "leads to /blog/topic/home-garden/."
                ),
                "The topic “Care” has its new texts.",
                (
                    "The topic “Stories” is now “Meaning”. /blog/topic/stories/ leads "
                    "to /blog/topic/meaning/."
                ),
                (
                    "The topic “Making” is now “Craft”. /blog/topic/making/ leads to "
                    "/blog/topic/craft/."
                ),
            ],
        )
        self.assertEqual(
            list(Topic.objects.values_list("name", "pk"))[1:],
            [
                ("Home & garden", old["Rooms"].pk),
                ("Care", old["Care"].pk),
                ("Meaning", old["Stories"].pk),
                ("Craft", old["Making"].pk),
            ],
        )
        self.assertEqual(
            find_moved(rows=Topic.objects.all(), slug="rooms"), old["Rooms"]
        )
        self.assertEqual(
            find_moved(rows=Topic.objects.all(), slug="stories"), old["Stories"]
        )
        self.assertEqual(
            find_moved(rows=Topic.objects.all(), slug="making"), old["Making"]
        )
        self.assertFalse(Topic.objects.filter(text="Before.").exists())
        self.assertEqual(settle_topics(), [])

    def test_a_topic_that_somebody_has_written_keeps_its_words(self) -> None:
        for field in ("heading", "introduction", "search_title", "search_description"):
            with self.subTest(field=field):
                Topic.objects.all().delete()
                rooms = Topic.objects.create(
                    name="Rooms", slug="rooms", colour="violet", **{field: "Our own."}
                )
                self.assertEqual(len(settle_topics()), 4)
                rooms.refresh_from_db()
                self.assertEqual((rooms.name, rooms.slug), ("Rooms", "rooms"))
                self.assertEqual(rooms.colour, "violet")
                self.assertFalse(Topic.objects.filter(slug="home-garden").exists())

    def test_an_old_topic_beside_a_new_one_stays_and_is_named(self) -> None:
        for name, slug in (("Rooms", "rooms"), ("At home", "home-garden")):
            Topic.objects.create(name=name, slug=slug)
        self.assertIn(
            "The topic “Rooms” stays, because there is one at the address "
            "/blog/topic/home-garden/ already.",
            settle_topics(),
        )
        self.assertEqual(Topic.objects.get(slug="rooms").heading, "")
        self.assertEqual(
            Topic.objects.get(slug="home-garden").heading,
            "Where to put a sculpture",
        )
        self.assertIsNone(find_moved(rows=Topic.objects.all(), slug="rooms"))

    def test_every_topic_is_whole_and_links_to_pages_that_the_shop_seeds(self) -> None:
        seeds = Path(settings.BASE_DIR) / "discovery" / "seed" / "collections.json"
        rows = json.loads(seeds.read_text(encoding="utf-8"))["collections"]
        for row in rows:
            make_collection(row["name"], slug=row["slug"])
        settle_topics()
        for topic in Topic.objects.all():
            with self.subTest(topic=topic.name):
                topic.full_clean()
                for field in ("text", "heading", "search_title", "search_description"):
                    self.assertTrue(getattr(topic, field))
                body = to_document(sections=[PostSection(text=topic.introduction)])
                links = [
                    mark["attrs"]
                    for part in walk(body)
                    for mark in part.get("marks", [])
                    if mark["type"] == "link"
                ]
                self.assertTrue(links)
                self.assertEqual({row["kind"] for row in links}, {"collection"})


@page_settings
class MoveStoriesTests(TestCase):
    """What move_posts makes of the stories from before the new Journal."""

    def photo(self, name: str, colour: str = "tan") -> str:
        """Store a photo as the old form did, and return the name of its file."""
        file = ContentFile(picture(size=(30, 40), colour=colour))
        return default_storage.save(f"content/post/{name}", file)

    def story(self, title: str, *sections: dict[str, Any], **fields: Any) -> Post:
        """Create a story in its old form, public for three days.

        Rows that are created in bulk make no copies of their photos.
        """
        values = {
            "slug": slugify(title),
            "standfirst": "From wax to metal.",
            "topic": make_topic("Making"),
            "opening": "photo",
            "published_at": timezone.now() - timedelta(days=3),
        }
        post = Post(title=title, **(values | fields))
        Post.objects.bulk_create([post])
        PostSection.objects.bulk_create(
            PostSection(post=post, sortable_order=order, **section)
            for order, section in enumerate(sections or [{"text": "Wax comes first."}])
        )
        return post

    def list_files(self) -> list[str]:
        """Return the files of the stories, without the copies of them."""
        return sorted(default_storage.listdir("content/post")[1])

    def dump(self) -> list[Any]:
        """Return all that the database holds of the Journal."""
        models = apps.get_app_config("content").get_models(include_auto_created=True)
        return [
            list(model._default_manager.order_by("pk").values()) for model in models
        ]

    def test_the_sections_become_one_text(self) -> None:
        bronze = make_collection("Bronze")
        post = self.story(
            "How a bronze is *cast.*",
            {"text": "See [bronze](/collection/bronze/).\n\nIt is *slow* and **hot**."},
            {
                "heading": "Wax",
                "text": "- Melt it\n- Pour it\n\nThen wait.\nLonger.",
                "quote": "No two are *quite* alike.",
            },
            standfirst="From *wax* to metal.",
        )
        run("move_posts")
        post.refresh_from_db()
        self.assertEqual(post.title, "How a bronze is cast.")
        self.assertEqual(post.standfirst, "From wax to metal.")
        self.assertEqual(post.slug, "how-a-bronze-is-cast")
        self.assertEqual(post.topic.slug, "craft")
        self.assertEqual(
            read_parts(post),
            [
                paragraph("See ", link("bronze", "collection", bronze.pk), "."),
                paragraph(
                    "It is ", text("slow", ITALIC), " and ", text("hot", BOLD), "."
                ),
                {
                    "type": "heading",
                    "attrs": {"anchor": "wax"},
                    "content": [text("Wax")],
                },
                {
                    "type": "bulletList",
                    "content": [
                        {"type": "listItem", "content": [paragraph("Melt it")]},
                        {"type": "listItem", "content": [paragraph("Pour it")]},
                    ],
                },
                paragraph("Then wait."),
                paragraph("Longer."),
                paragraph(text("No two are quite alike.", ITALIC)),
            ],
        )
        self.assertIn("No two are quite alike.", post.body_text)
        self.assertEqual(post.sections.count(), 2)
        self.assertEqual((post.search_title, post.search_description), ("", ""))

    def test_the_photos_get_rows_and_their_files_stay(self) -> None:
        pour, wax = self.photo("pour.webp"), self.photo("wax.webp", "red")
        post = self.story(
            "Cast",
            {
                "text": "Wax comes first.",
                "image": wax,
                "alt": "A figure in wax.",
                "caption": "Before the *fire*.",
            },
            image=pour,
            alt="Bronze runs into a mould.",
        )
        files = self.list_files()
        run("move_posts")
        self.assertEqual(self.list_files(), files)
        parts = read_parts(post)
        self.assertEqual(post.opening, "photo")
        self.assertEqual(post.photo_alt, "Bronze runs into a mould.")
        main = PostPhoto.objects.get(pk=post.photo_id)
        shown = PostPhoto.objects.exclude(pk=main.pk).get()
        self.assertEqual((main.image.name, shown.image.name), (pour, wax))
        self.assertEqual(
            parts[-1],
            {
                "type": "pictures",
                "attrs": {"layout": "wide"},
                "content": [
                    {
                        "type": "photo",
                        "attrs": {"photo": shown.pk, "alt": "A figure in wax."},
                        "content": [
                            {"type": "photoTitle"},
                            {
                                "type": "photoLine",
                                "content": [
                                    text("Before the "),
                                    text("fire", ITALIC),
                                    text("."),
                                ],
                            },
                        ],
                    }
                ],
            },
        )
        for photo, name in ((main, "cast.webp"), (shown, "cast-2.webp")):
            self.assertEqual((photo.name, photo.origin), (name, ""))
            self.assertEqual((photo.width, photo.height), (30, 40))
            self.assertTrue(photo.is_ready)
        self.assertEqual(
            keep_photo(file=ContentFile(picture(size=(30, 40))), name="again.jpg"),
            main,
        )

    def test_a_photo_beside_its_caption_comes_before_the_text_of_its_section(
        self,
    ) -> None:
        wax = {"image": self.photo("wax.webp"), "alt": "Wax.", "image_layout": "beside"}
        post = self.story(
            "Cast",
            {"heading": "Wax", "text": "One.\n\nTwo.", **wax},
            {"text": "Three.", **wax},
            {"text": "Four.", **wax, "image_layout": "wide"},
        )
        said = run("move_posts")
        self.assertIn("“Cast” moved, with 1 photo. It has no page in the shop.", said)
        self.assertEqual(
            [part["type"] for part in read_parts(post)],
            [
                *("heading", "pictures", "paragraph", "paragraph"),
                *("pictures", "paragraph"),
                *("paragraph", "pictures"),
            ],
        )

    def test_a_story_of_nothing_but_a_photo_moves_too(self) -> None:
        post = self.story("Cast", image=self.photo("pour.webp"), alt="Bronze.")
        post.sections.all().delete()
        self.assertIn("1 story moved.", run("move_posts"))
        self.assertEqual(read_parts(post), [{"type": "paragraph"}])
        self.assertEqual((post.opening, post.photo_alt), ("photo", "Bronze."))

    def test_a_photo_that_two_stories_show_has_one_row(self) -> None:
        first = self.story("Cast", image=self.photo("pour.webp"), alt="Bronze.")
        other = self.story("Pour", image=self.photo("pour-again.webp"), alt="A mould.")
        run("move_posts")
        photo = PostPhoto.objects.get()
        for post, alt in ((first, "Bronze."), (other, "A mould.")):
            post.refresh_from_db()
            self.assertEqual((post.photo, post.photo_alt), (photo, alt))

    def test_a_photo_without_a_file_to_read_is_left_out_and_named(self) -> None:
        broken = default_storage.save("content/post/x.webp", ContentFile(b"no photo"))
        post = self.story(
            "Cast",
            {"text": "Wax comes first.", "image": broken, "alt": "Wax."},
            image="content/post/gone.webp",
            alt="Bronze.",
        )
        said = run("move_posts")
        self.assertIn(
            "“Cast” moved. It has no page in the shop. 2 photos left out: no file to "
            "read.",
            said,
        )
        self.assertEqual(read_parts(post), [paragraph("Wax comes first.")])
        self.assertEqual(
            (post.opening, post.photo, post.photo_alt), ("words", None, "")
        )

    def test_marks_that_a_caption_cannot_have_are_dropped(self) -> None:
        self.story(
            "Cast",
            {
                "image": self.photo("wax.webp"),
                "alt": "Wax.",
                "caption": "Wax, **still** warm.",
            },
        )
        run("move_posts")
        [pictures] = read_parts(Post.objects.get())
        [_, line] = pictures["content"][0]["content"]
        self.assertEqual(line["content"], [text("Wax, still warm.")])

    def test_the_pieces_stand_in_rows_under_the_text(self) -> None:
        keep_in_stock()
        pieces = make_pieces(10, "Horse")
        sell_out(pieces[9])
        Product.objects.filter(pk=pieces[0].pk).update(is_published=False)
        post = self.story("Cast")
        post.products.set(pieces)
        said = run("move_posts")
        self.assertIn("“Cast” moved, with 9 pieces. It has no page in the shop.", said)
        ids = [piece.pk for piece in (*pieces[8:0:-1], pieces[9])]
        self.assertEqual(
            read_parts(post)[1:],
            [
                {
                    "type": "pieceRow",
                    "attrs": {"heading": "Seen in this story", "ids": ids[:8]},
                },
                {"type": "pieceRow", "attrs": {"heading": "", "ids": ids[8:]}},
            ],
        )
        self.assertEqual(post.products.count(), 10)

    def test_its_pages_come_from_its_links_and_from_most_of_its_pieces(self) -> None:
        material = make_filter("Material", "Bronze", "Iron")
        group = CollectionGroup.objects.create(
            name="Material", slug="material", attribute=material["iron"].attribute
        )
        bronze, iron = (
            make_collection(value.name, [value], group=group)
            for value in material.values()
        )
        owls, gifts = make_collection("Owls"), make_collection("Gifts")
        animals, figures = make_category("Animals"), make_category("Figures")
        post = self.story(
            "Cast",
            {"text": "See [owls](/collection/owls/) and [us](/about/)."},
            {"text": "See [gifts](/collection/gifts/), [owls](/collection/owls/)."},
        )
        post.products.set(
            [
                make_piece("Horse", material["bronze"], category=animals),
                make_piece("Dog", material["bronze"], category=animals),
                make_piece("Diana", material["iron"], category=figures),
            ]
        )
        said = run("move_posts")
        self.assertIn(
            "“Cast” moved, with 3 pieces. Its pages in the shop: Owls, Gifts, Animals, "
            "Bronze.",
            said,
        )
        self.assertEqual(
            [
                (row.collection or row.category, row.is_on_pieces)
                for row in post.pages.all()
            ],
            [(owls, False), (gifts, False), (animals, False), (bronze, False)],
        )
        self.assertFalse(PostPage.objects.filter(collection=iron).exists())
        rows = get_public_copy(post=post)["pages"]
        self.assertEqual([row["id"] for row in rows][:2], [owls.pk, gifts.pk])

    def test_half_of_its_pieces_are_not_most_of_them(self) -> None:
        post = self.story("Cast")
        post.products.set(
            [
                make_piece("Horse", category=make_category("Animals")),
                make_piece("Diana", category=make_category("Figures")),
            ]
        )
        run("move_posts")
        self.assertFalse(post.pages.exists())

    def test_search_engines_may_list_a_topic_with_five_stories(self) -> None:
        for number in range(5):
            self.story(f"Cast {number}")
        run("move_posts")
        self.assertEqual(Topic.objects.get(is_listed=True).name, "Craft")

    def test_a_public_story_keeps_its_days_and_gets_a_version(self) -> None:
        post = self.story("Cast", updated_at=timezone.now(), update_note="New wax.")
        days = ("published_at", "changed_at", "updated_at", "update_note")
        before = Post.objects.values(*days).get()
        run("move_posts")
        self.assertEqual(Post.objects.values(*days).get(), before)
        [version] = post.versions.all()
        self.assertEqual(version.published_at, before["published_at"])
        self.assertEqual(version.update_note, "New wax.")
        check_story(data=version.data)
        post = Post.objects.get()
        self.assertEqual(version.data["body"], post.body)
        self.assertEqual((version.data["slug"], post.version), ("cast", 1))
        self.assertFalse(PostDraft.objects.exists())
        self.assertTrue(is_public(post=post))

    def test_a_story_that_readers_do_not_see_stays_out_of_sight(self) -> None:
        tomorrow = timezone.now() + timedelta(days=1)
        draft = self.story("Cast", published_at=None)
        later = self.story("Wax", published_at=tomorrow)
        offline = self.story("Pour", offline_at=timezone.now())
        run("move_posts")
        for post in (draft, later, offline):
            post.refresh_from_db()
            self.assertFalse(is_public(post=post))
            data = get_working_copy(post=post)
            self.assertEqual((data["title"], data["slug"]), (post.title, post.slug))
            self.assertEqual(data["body"]["content"], [paragraph("Wax comes first.")])
        self.assertIsNone(draft.published_at)
        self.assertFalse(draft.versions.exists())
        self.assertEqual(later.published_at, tomorrow)
        self.assertEqual(later.versions.count(), 1)
        self.assertEqual(
            set(PostDraft.objects.values_list("post", flat=True)),
            {draft.pk, offline.pk},
        )
        self.assertIsNotNone(offline.offline_at)

    def test_what_somebody_is_changing_stays_and_is_named(self) -> None:
        post, untouched = self.story("Cast"), self.story("Wax")
        for row in (post, untouched):
            data = get_public_copy(post=row)
            PostDraft.objects.create(post=row, data=data)
        data = get_public_copy(post=post) | {"title": "Half a thought"}
        PostDraft.objects.filter(post=post).update(data=data)
        said = run("move_posts")
        self.assertIn(
            "“Cast” moved. It has no page in the shop. Somebody is changing it: those "
            "changes stay, without its photos.",
            said,
        )
        self.assertEqual(PostDraft.objects.get().data, data)
        post.refresh_from_db()
        self.assertEqual(post.title, "Cast")
        self.assertEqual(get_working_copy(post=post)["title"], "Half a thought")

    def test_a_story_in_the_new_form_is_left_alone(self) -> None:
        written = make_story("Rust", paragraph("Iron only."), topic=make_topic("Care"))
        started = start_story(title="Half")
        before = {
            row["id"]: row
            for row in Post.objects.values().filter(pk__in=[written.pk, started.pk])
        }
        self.story("Cast")
        self.assertIn("1 story moved.", run("move_posts"))
        for pk, row in before.items():
            self.assertEqual(Post.objects.values().get(pk=pk), row)
        self.assertEqual(written.versions.count(), 1)

    def test_a_dry_run_says_what_the_run_then_does_and_changes_nothing(self) -> None:
        Topic.objects.create(name="Rooms", slug="rooms")
        self.story("Cast", image=self.photo("pour.webp"), alt="Bronze.")
        self.story("Wax", published_at=None)
        before = self.dump()
        said = run("move_posts", dry_run=True)
        self.assertEqual(self.dump(), before)
        self.assertEqual(said.pop(), "This was a dry run. Nothing was changed.")
        self.assertIn("“Cast” moved, with 1 photo. It has no page in the shop.", said)
        self.assertEqual(run("move_posts"), said)
        self.assertNotEqual(self.dump(), before)

    def test_the_pieces_that_stand_on_the_pages_are_cut_out_by_a_real_run(
        self,
    ) -> None:
        self.story("Cast")
        with (
            mock.patch.object(move_posts, "prepare_crowds", return_value=3) as ends,
            mock.patch.object(move_posts, "prepare_rows", return_value=4) as rows,
        ):
            run("move_posts", dry_run=True)
            ends.assert_not_called()
            rows.assert_not_called()
            said = run("move_posts")
        self.assertEqual(said[-1], "7 pieces cut out to stand on the pages.")

    def test_photos_can_get_their_origin_with_the_move(self) -> None:
        known = make_photo(origin="")
        self.story("Cast", image=self.photo("pour.webp"), alt="Bronze.")
        said = run("move_posts", origin="generated")
        photo = Post.objects.get(title="Cast").photo
        assert photo is not None
        self.assertEqual((photo.origin, photo.is_ready), ("generated", True))
        with photo.image.open() as file:
            self.assertIn(b"trainedAlgorithmicMedia", file.read())
        known.refresh_from_db(fields=["origin"])
        self.assertEqual(known.origin, "")
        self.assertIn("1 photo has no origin yet.", " ".join(said))

    def test_a_dry_run_keeps_what_it_takes_back_out_of_the_log(self) -> None:
        Topic.objects.create(name="Rooms", slug="rooms")
        with self.assertNoLogs("common.slugs", "INFO"):
            run("move_posts", dry_run=True)
        with self.assertLogs("common.slugs", "INFO"):
            run("move_posts")

    def test_a_story_that_does_not_fit_is_named_and_the_others_move(self) -> None:
        long = self.story("Wax " * 40, slug="wax", image=self.photo("wax.webp"))
        self.story("Cast")
        said = run("move_posts")
        self.assertIn("1 story moved.", said)
        [line] = [line for line in said if "was left as it is" in line]
        self.assertTrue(line.startswith("“Wax Wax"))
        long.refresh_from_db()
        self.assertIsNone(long.body)
        self.assertFalse(PostPhoto.objects.exists())
        self.assertFalse(long.versions.exists())

    def test_a_second_run_changes_nothing(self) -> None:
        self.story("Cast", image=self.photo("pour.webp"), alt="Bronze.")
        run("move_posts")
        before = self.dump()
        self.assertEqual(
            run("move_posts"),
            [
                "No story is left to move.",
                (
                    "1 photo has no origin yet. Say at each where it comes from: only "
                    "then does a picture made with AI carry its label, and only then "
                    "can a change to its story be published."
                ),
                (
                    "1 public story has no “Question there” yet. The page of a piece "
                    "shows a story as a question that a buyer asks, so it does not "
                    "link to these until somebody writes one."
                ),
            ],
        )
        self.assertEqual(self.dump(), before)

    def test_an_address_that_no_link_can_have_stays_in_the_words(self) -> None:
        for number, address in enumerate(
            ("category/fountains/", "javascript:alert", "https://[::1/")
        ):
            with self.subTest(address=address):
                written = f"See [these]({address}) first."
                post = self.story(f"Pond {number}", {"text": written})
                self.assertIn(f"“Pond {number}” moved.", "\n".join(run("move_posts")))
                self.assertEqual(read_parts(post), [paragraph(written)])

    def test_a_text_that_is_published_meanwhile_stays(self) -> None:
        self.story("Cast")
        other = self.story("Wax")
        newer = [paragraph("Written while the move ran.")]
        move = move_posts._move_story

        def publish_other(post: Post, origin: str) -> Any:
            Post.objects.filter(pk=other.pk).update(body=body(*newer))
            return move(post, origin)

        with mock.patch.object(move_posts, "_move_story", publish_other):
            self.assertIn("1 story moved.", run("move_posts"))
        self.assertEqual(read_parts(other), newer)
        self.assertFalse(PostVersion.objects.filter(post=other).exists())

    def test_a_run_that_was_stopped_goes_on_where_it_was(self) -> None:
        first = self.story("Cast", image=self.photo("pour.webp"), alt="Bronze.")
        second = self.story("Wax", image=self.photo("wax.webp", "red"), alt="Wax.")
        move = move_posts._move_story

        def stop(post: Post, origin: str) -> Any:
            moved = move(post, origin)
            if post.pk == second.pk:
                raise KeyboardInterrupt
            return moved

        with (
            mock.patch.object(move_posts, "_move_story", stop),
            self.assertRaises(KeyboardInterrupt),
        ):
            run("move_posts")
        self.assertIsNotNone(Post.objects.get(pk=first.pk).body)
        self.assertIsNone(Post.objects.get(pk=second.pk).body)
        self.assertFalse(PostPhoto.objects.get().is_ready)
        self.assertIn("1 story moved.", run("move_posts"))
        self.assertIsNotNone(Post.objects.get(pk=second.pk).body)
        self.assertEqual(PostVersion.objects.count(), 2)
        self.assertEqual(PostPhoto.objects.filter(is_ready=True).count(), 2)

    def test_a_photo_without_copies_does_not_stop_the_others(self) -> None:
        for title, colour in (("Cast", "tan"), ("Wax", "red")):
            name = f"{title.lower()}.webp"
            self.story(title, image=self.photo(name, colour), alt="Bronze.")
        make_copies = move_posts.prepare_photo

        def fail_once(*, photo: PostPhoto) -> None:
            if photo.name == "wax.webp":
                raise OSError
            make_copies(photo=photo)

        with mock.patch.object(move_posts, "prepare_photo", fail_once):
            said = run("move_posts")
        self.assertIn("No copies could be made of the photo wax.webp.", said)
        self.assertEqual(PostPhoto.objects.get(is_ready=True).name, "cast.webp")


@page_settings
class SeedJournalTests(TestCase):
    """The sample stories, in a shop that has nothing and in one that has the pieces."""

    desk = "a-desk-needs-one-good-object"

    def run_with(self, *slugs: str) -> list[str]:
        """Run the command as if it had these samples only, which is much quicker."""
        some = {slug: STORIES[slug] for slug in slugs}
        with mock.patch.object(seed_journal, "STORIES", some):
            return run("seed_journal")

    def test_a_shop_without_anything_gets_all_of_them_once(self) -> None:
        said = run("seed_journal")
        self.assertEqual(
            list(list_posts().values_list("slug", flat=True)), list(STORIES)[::-1]
        )
        self.assertEqual(
            Topic.objects.filter(posts__isnull=False).distinct().count(), 5
        )
        self.assertFalse(PostDraft.objects.exists())
        for post in Post.objects.all():
            with self.subTest(story=post.slug):
                kinds = {part["type"] for part in read_parts(post)}
                self.assertFalse(kinds & {"gap", "pieceRow"})
                self.assertEqual(post.opening, "photo")
                age = timezone.now() - (post.published_at or timezone.now())
                self.assertEqual(age.days, STORIES[post.slug])
                [version] = post.versions.all()
                self.assertEqual(version.published_at, post.published_at)
        self.assertIn("The shop has no piece TBB-23.", said[-1])
        self.assertIn(
            "“What to put on a desk” opens with a photo in place of its piece.",
            said[-1],
        )
        with mock.patch.object(seed_journal, "prepare_crowds") as cut:
            self.assertEqual(
                run("seed_journal"), ["Every sample story is there already."]
            )
        cut.assert_not_called()
        self.assertEqual(Post.objects.count(), len(STORIES))

    def test_a_shop_with_the_pieces_shows_them(self) -> None:
        pieces = {}
        for sku in ("HL-228", "IM-10"):
            pieces[sku] = make_piece(sku.lower())
            ProductVariant.objects.filter(product=pieces[sku]).update(sku=sku)
        page = make_collection("Study & desk", slug="desk-sculptures-decor")
        said = self.run_with(self.desk)
        self.assertEqual(
            said[-1], f"Created: What to put on a desk, /blog/{self.desk}/"
        )
        post = Post.objects.get()
        self.assertEqual((post.opening, post.piece), ("piece", pieces["HL-228"]))
        parts = read_parts(post)
        rows = [get_attrs(part) for part in parts if part["type"] == "pieceRow"]
        self.assertEqual(
            [(row["page_id"], row["ids"]) for row in rows],
            [(page.pk, []), (None, [pieces["IM-10"].pk])],
        )
        self.assertEqual([row.collection for row in post.pages.all()], [page])
        self.assertEqual(set(post.products.all()), set(pieces.values()))

    def test_a_piece_that_is_not_for_sale_opens_no_story(self) -> None:
        dog = make_piece("Bulldog", is_published=False)
        ProductVariant.objects.filter(product=dog).update(sku="HL-228")
        self.run_with(self.desk)
        self.assertEqual(Post.objects.get().opening, "photo")

    def test_a_story_that_is_there_is_left_alone(self) -> None:
        make_story("Our own words on wax", slug="wax-twice-a-year")
        moved = make_story("Our own words on herons", slug="herons")
        remember_slug(row=moved, old_slug="a-heron-for-the-pond")
        start_story(title="Our own words on desks", slug=self.desk)
        self.run_with("wax-twice-a-year", "a-heron-for-the-pond", self.desk)
        for post in Post.objects.all():
            self.assertTrue(post.title.startswith("Our own words"))
        self.assertEqual(Post.objects.count(), 3)

    def test_a_sample_that_is_not_ready_stays_a_draft_and_comes_once(self) -> None:
        problem = Problem("no_photo", "A photo is still to be chosen.", "photo")
        error = StoryNotReadyError(problems=[problem])
        with mock.patch.object(seed_journal, "publish_story", side_effect=error):
            said = self.run_with("the-colour-inside-murano-glass")
        self.assertIn(
            "“How one colour of glass gets inside another” stays a draft. A photo is "
            "still to be chosen.",
            said,
        )
        self.assertFalse(list_posts().exists())
        said = self.run_with("the-colour-inside-murano-glass")
        self.assertEqual(said, ["Every sample story is there already."])
        self.assertEqual(Post.objects.count(), 1)

    def test_the_stories_that_the_shop_links_to_are_among_them(self) -> None:
        rows = [row for section in QUESTIONS for row in section["questions"]]
        named = {row["post"] for row in rows if "post" in row}
        self.assertTrue(named)
        self.assertLessEqual(named, set(STORIES))

    def test_every_file_is_a_whole_story_at_its_own_address(self) -> None:
        folder = seed_journal.SEED / "journal"
        self.assertEqual({file.stem for file in folder.glob("*.json")}, set(STORIES))
        settle_topics()
        for slug in STORIES:
            with self.subTest(story=slug):
                content = (folder / f"{slug}.json").read_bytes()
                draft = read_draft_file(content=content)
                story = draft.story
                self.assertEqual(story["slug"], slug)
                self.assertTrue(Topic.objects.filter(slug=story["topic"]).exists())
                self.assertLessEqual(len(story["search_title"] or story["title"]), 45)
                self.assertTrue(story["search_description"])
                self.assertTrue(story["short_name"])
                for photo in draft.photos.values():
                    self.assertTrue((seed_journal.SEED / photo.file).is_file())
                    self.assertTrue(photo.values["alt"])
                    self.assertEqual(photo.values["origin"], "generated")


class ColourTests(SimpleTestCase):
    folder = Path(settings.BASE_DIR) / "blog/assets/blog/css"

    def test_the_walls_have_the_colours_of_the_pages(self) -> None:
        css = (self.folder / "topics.css").read_text()
        for colour, shades in WALLS.items():
            with self.subTest(colour=colour):
                rule = re.search(rf"\.t-{colour} {{\s*--own: oklch\((.+?)\)", css)
                assert rule is not None
                self.assertEqual(tuple(map(float, rule[1].split())), shades)

    def test_the_shadow_is_as_dark_as_on_the_pages(self) -> None:
        css = (self.folder / "ledges.css").read_text()
        rule = re.search(r"var\(--wall\) (\d+)%, oklch\((.+?)\)", css)
        assert rule is not None
        self.assertEqual(int(rule[1]) / 100, WALL_IN_SHADOW)
        self.assertEqual(tuple(map(float, rule[2].split())), DUSK)

    def test_a_colour_becomes_what_a_screen_shows(self) -> None:
        wall, shadow = get_wall_colours(colour="green")
        self.assertTrue(is_close(wall, (9, 131, 86), 1))
        self.assertTrue(is_close(shadow, (35, 99, 64), 1))


class CuttingTests(SimpleTestCase):
    def cut(self, photo: Image.Image, **options: Any) -> dict[str, int]:
        """Cut a photo of the ring, and return how solid the piece is at some places.

        One that would count as rough is cut all the same.
        """
        with patch("content.cutting._is_rough", return_value=False):
            picture = cut_out(photo, longest=1100, **options).picture
        self.assertTrue(is_close((*picture.size, 0), (90, 235, 0), 2))
        alpha = picture.getchannel("A")
        places = {
            "corner": (2, 2),
            "ring": (45, 7),
            "hole": (45, 45),
            "shadow": (59, 150),
            "stem": (45, 150),
            "stripe": (51, 137),
            "line": (57, 180),
            "base": (45, 220),
        }
        return {name: look(alpha, place)[0] for name, place in places.items()}

    def test_the_ground_goes_with_its_shadow_and_the_piece_stays(self) -> None:
        photo = draw_photo()
        self.assertLess(max(look(photo, (134, 205))), 235)
        solid = self.cut(photo)
        self.assertEqual({solid[name] for name in ("corner", "hole", "shadow")}, {0})
        self.assertEqual({solid[name] for name in ("ring", "stem", "base")}, {255})

    def test_glass_stays_unless_the_gaps_are_to_be_opened(self) -> None:
        photo = draw_photo(pane=213)
        self.assertEqual(self.cut(photo)["hole"], 255)
        self.assertEqual(self.cut(photo, way=OPEN)["hole"], 0)

    def test_the_way_for_pale_pieces_keeps_what_is_nearly_as_light(self) -> None:
        photo = draw_photo(pane=236)
        self.assertEqual(self.cut(photo)["hole"], 0)
        self.assertEqual(self.cut(photo, way=PALE)["hole"], 255)

    def test_a_white_line_along_the_piece_goes_and_a_white_stripe_on_it_stays(
        self,
    ) -> None:
        photo = draw_photo().copy()
        pen = ImageDraw.Draw(photo)
        pen.rectangle((131, 215, 134, 255), fill="white")
        pen.rectangle((110, 185, 130, 199), fill="white")
        solid = self.cut(photo)
        self.assertEqual((solid["line"], solid["stripe"]), (0, 255))

    def test_what_does_not_come_out_clean_is_rough(self) -> None:
        self.assertFalse(cut_out(draw_photo(), longest=1100).is_rough)
        for name, photo, way in (
            ("a room", draw_photo(room=True), USUAL),
            ("a second view", draw_photo(second=True), PALE),
            ("a piece that the photo cuts off", draw_photo(right=90), USUAL),
        ):
            with self.subTest(name):
                found = cut_out(photo, longest=200, way=way)
                self.assertTrue(found.is_rough)
                self.assertLessEqual(max(found.picture.size), 200)

    def test_a_rough_one_looks_on_white_as_in_its_photo(self) -> None:
        photo = draw_photo(pane=213)
        with patch("content.cutting._is_rough", return_value=True):
            found = cut_out(photo, longest=1100)
        self.assertTrue(found.is_rough)
        box = photo.convert("L").point(lambda tone: 255 * (tone < 247)).getbbox()
        assert box is not None
        off = ImageChops.difference(put_on_white(found.picture), photo.crop(box))
        self.assertLess(max(off.convert("L").tobytes()), 9)
        alpha = found.picture.getchannel("A")
        left, top = box[:2]
        stem, shadow = (look(alpha, (x - left, 200 - top))[0] for x in (120, 134))
        self.assertEqual((look(alpha, (0, 0)), stem), ((0,), 255))
        self.assertIn(shadow, range(60, 200))

    def test_a_light_part_with_a_colour_is_solid_and_its_gap_stays_open(self) -> None:
        photo = Image.new("RGB", (400, 300), "white")
        pen = ImageDraw.Draw(photo)
        pen.rectangle((100, 60, 299, 249), fill=(240, 233, 214))
        pen.rectangle((100, 150, 299, 249), fill=(90, 80, 60))
        pen.rectangle((180, 100, 219, 139), fill="white")
        with patch("content.cutting._is_rough", return_value=True):
            alpha = cut_out(photo, longest=1100).picture.getchannel("A")
        found = [look(alpha, place)[0] for place in ((20, 20), (100, 60), (100, 150))]
        self.assertEqual(found, [255, 0, 255])

    def test_a_rough_one_that_is_pale_is_solid_inside_its_outline(self) -> None:
        photo = Image.new("RGB", (400, 300), "white")
        pen = ImageDraw.Draw(photo)
        pen.rectangle((100, 80, 299, 249), outline=(236, 234, 230), width=12)
        pen.rectangle((190, 80, 205, 92), fill="white")
        photo.putpixel((5, 5), (90, 90, 90))
        with patch("content.cutting._is_rough", return_value=True):
            alpha = cut_out(photo, longest=1100).picture.getchannel("A")
        self.assertEqual((alpha.size, look(alpha, (100, 85))), ((200, 170), (255,)))

    def test_a_photo_with_a_ground_of_its_own_stays_a_photo(self) -> None:
        found = cut_out(draw_photo(room=True), longest=1100)
        self.assertEqual(found.picture.size, draw_photo(room=True).size)
        self.assertEqual(found.picture.getchannel("A").getextrema(), (255, 255))

    def test_a_piece_that_the_photo_cuts_off_is_lifted_off_the_white(self) -> None:
        found = cut_out(draw_photo(right=90), longest=1100)
        self.assertTrue(found.is_rough)
        self.assertEqual(look(found.picture.getchannel("A"), (0, 0)), (0,))

    def test_a_photo_without_a_piece_is_rough_and_empty(self) -> None:
        found = cut_out(Image.new("RGB", (400, 300), "white"), longest=200)
        self.assertTrue(found.is_rough)
        self.assertEqual(found.picture.size, (200, 150))
        self.assertEqual(found.picture.getchannel("A").getextrema(), (0, 0))
        self.assertTrue(cut_out(Image.new("RGB", (1, 1), "white"), longest=9).is_rough)


@quick_cuts
@page_settings
class CutoutTests(TestCase):
    def test_a_piece_gets_its_cut_out_a_small_copy_and_its_outline(self) -> None:
        piece = make_piece("Ring")
        give_photo(piece, draw_photo().resize((1200, 1600)))
        row = cut_piece(product=piece, cut=Post.Cut.USUAL)
        assert row is not None
        self.assertFalse(row.is_rough)
        self.assertEqual((row.width, row.height), read(row.image.name).size)
        self.assertAlmostEqual(row.height, 1100, delta=15)
        self.assertEqual(read(row.small.name).height, 640)
        outline = read(row.outline.name).convert("RGBA")
        self.assertEqual(outline.height, 300)
        self.assertLess(max(look(outline.resize((1, 1)), (0, 0))[:3]), 9)
        self.assertGreater(max(outline.getchannel("A").tobytes()), 240)

    def test_it_is_known_how_full_the_upper_part_of_a_cut_out_is(self) -> None:
        photo = Image.new("RGB", SIZE, "white")
        ImageDraw.Draw(photo).polygon([(120, 40), (220, 280), (20, 280)], fill=BRONZE)
        piece = make_piece("Pyramid")
        give_photo(piece, photo)
        row = cut_piece(product=piece, cut=Post.Cut.USUAL)
        assert row is not None
        self.assertAlmostEqual(row.top_share, 0.2, delta=0.01)

    def test_the_same_photo_is_cut_once(self) -> None:
        piece = make_photographed_piece()
        with patch("content.services.cutouts.cut_out", wraps=cut_quickly) as cutter:
            first = cut_piece(product=piece, cut=Post.Cut.USUAL)
            self.assertEqual(cut_piece(product=piece, cut=Post.Cut.USUAL), first)
            cutter.assert_called_once()
            self.assertEqual(cutter.call_args.kwargs["way"], USUAL)
            self.assertNotEqual(cut_piece(product=piece, cut=Post.Cut.OPEN), first)
            self.assertEqual(cutter.call_args.kwargs["way"], OPEN)

    def test_a_photo_that_kept_its_ground_throws_no_shadow(self) -> None:
        piece = make_photographed_piece()
        whole = CutOut(Image.new("RGBA", (40, 80), BRONZE), is_rough=True)
        with patch("content.services.cutouts.cut_out", return_value=whole):
            row = cut_piece(product=piece, cut=Post.Cut.USUAL)
        assert row is not None
        outline = read(row.outline.name).convert("RGBA").getchannel("A")
        self.assertEqual(outline.getextrema(), (0, 0))
        self.assertEqual(list_cutouts(product_ids=[piece.pk]), {piece.pk: row})

    def test_a_new_first_photo_is_cut_again_into_new_files(self) -> None:
        piece = make_photographed_piece()
        first = cut_piece(product=piece, cut=Post.Cut.USUAL)
        assert first is not None
        old = [first.image.name, first.small.name, first.outline.name]
        photo = give_photo(piece, draw_photo(right=20))
        with self.captureOnCommitCallbacks(execute=True):
            row = cut_piece(product=piece, cut=Post.Cut.USUAL)
        assert row is not None
        self.assertEqual((row.pk, row.source), (first.pk, photo.image.name))
        for name in (row.image.name, row.small.name, row.outline.name):
            self.assertNotIn(name, old)
            self.assertTrue(is_stored(name))
        self.assertFalse(any(map(is_stored, old)))

    def test_a_photo_that_cannot_be_read_is_logged_and_left(self) -> None:
        piece = make_piece("Ring")
        self.assertIsNone(cut_piece(product=piece, cut=Post.Cut.USUAL))
        photo = give_photo(piece, draw_photo())
        self.assertIsNone(cut_piece(product=piece, cut=Post.Cut.PHOTO))
        name = photo.image.name or ""
        content = read_file(name=name)
        for broken in (b"no picture", content[:2000], None):
            default_storage.delete(name)
            if broken is not None:
                default_storage.save(name, ContentFile(broken))
            with self.subTest(broken=broken and broken[:10]):
                with self.assertLogs("content.services.cutouts") as log:
                    self.assertIsNone(cut_piece(product=piece, cut=Post.Cut.USUAL))
                self.assertEqual(len(log.output), 1)
        self.assertFalse(PieceCutout.objects.exists())


class ShareTestCase(TestCase):
    def draw(self, post: Post) -> dict[str, Image.Image]:
        """Make the pictures of a story, and return them by shape."""
        with self.captureOnCommitCallbacks(execute=True):
            rows = make_share_pictures(post=post)
        pictures = {row.shape: read(row.image.name) for row in rows}
        for row in rows:
            self.assertEqual(pictures[row.shape].size, (row.width, row.height))
            self.assertLessEqual(len(read_file(name=row.image.name)), MOST_BYTES)
        return pictures


@quick_cuts
@page_settings
class ShareShapeTests(ShareTestCase):
    def test_a_piece_stands_on_the_wall_of_its_topic_in_each_shape(self) -> None:
        post = make_story(
            "A story",
            topic=make_topic(colour="red"),
            opening="piece",
            piece=make_photographed_piece().pk,
        )
        wall, shadow = get_wall_colours(colour="red")
        pictures = self.draw(post)
        self.assertEqual(
            {shape: picture.size for shape, picture in pictures.items()},
            {
                "wide": (1600, 900),
                "standard": (1600, 1200),
                "square": (1200, 1200),
                "upright": (1000, 1500),
            },
        )
        for shape, picture in pictures.items():
            with self.subTest(shape=shape):
                width, height = picture.size
                self.assertTrue(is_close(look(picture, (5, 5)), wall))
                floor = [look(picture, (x, height - 9)) for x in range(width)]
                self.assertTrue(any(is_close(pixel, BRONZE, 40) for pixel in floor))
                colours = picture.getcolors(width * height) or []
                dark = sum(n for n, colour in colours if is_close(colour, shadow))
                self.assertGreater(dark, 2000)


@small_shapes
@quick_cuts
@page_settings
class SharePictureTests(ShareTestCase):
    def test_a_piece_that_does_not_come_out_clean_hangs_as_a_photo(self) -> None:
        for piece, cut in (
            (make_photographed_piece("A", room=True), "usual"),
            (make_photographed_piece("B"), "photo"),
        ):
            with self.subTest(cut=cut):
                post = make_story(
                    f"Story {piece}", opening="piece", piece=piece.pk, cut=cut
                )
                wide = self.draw(post)["wide"]
                wall, _ = get_wall_colours(colour="green")
                self.assertTrue(is_close(look(wide, (5, 5)), wall))
                upper = [look(wide, (200, y)) for y in range(50)]
                self.assertTrue(is_close(upper[0], wall))
                self.assertTrue(any(is_close(pixel, (255,) * 3) for pixel in upper))

    def test_a_photo_is_cropped_around_its_focus_point(self) -> None:
        image = Image.new("RGB", (1800, 1300), "navy")
        image.paste("orange", (0, 0, 200, 200))
        values = {"origin": "own", "focus_x": 0, "focus_y": 0}
        photo = keep_photo(file=as_file(image), name="a.jpg", **values)
        post = make_story(
            "A story", opening="photo", photo=photo.pk, photo_alt="Orange"
        )
        pictures = self.draw(post)
        self.assertEqual({k: v.size for k, v in pictures.items()}, SIZES)
        self.assertEqual({look(v, (9, 9))[2] < 40 for v in pictures.values()}, {True})
        describe_photo(photo=photo, values={"focus_x": 100, "focus_y": 100})
        self.assertGreater(look(self.draw(post)["wide"], (9, 9))[2], 90)

    def test_a_small_photo_keeps_the_shape_and_is_not_blown_up(self) -> None:
        image = Image.new("RGB", (240, 180))
        photo = keep_photo(file=as_file(image), name="a.jpg", origin="own")
        post = make_story("A story", opening="photo", photo=photo.pk, photo_alt="Dark")
        self.assertEqual(self.draw(post)["wide"].size, (300, 169))

    def test_a_title_alone_shows_the_first_piece_of_its_text(self) -> None:
        adult, hidden, shown, cover = (make_photographed_piece(n) for n in "ABCD")
        links = [link("One", "piece", piece.pk) for piece in (adult, hidden, shown)]
        post = make_story("A story", paragraph(*links))
        Product.objects.filter(pk=adult.pk).update(is_adult=True)
        Product.objects.filter(pk=hidden.pk).update(is_published=False)
        post.pages.create(
            category=make_category("Rings", cover=ProductImage.objects.last())
        )
        self.assertEqual(len(self.draw(post)), 4)
        self.assertEqual(PieceCutout.objects.get().product, shown)
        Post.objects.update(body=get_working_copy(post=make_story("Other"))["body"])
        self.assertEqual(len(self.draw(post)), 4)
        self.assertTrue(PieceCutout.objects.filter(product=cover).exists())

    def test_a_picture_that_did_not_change_keeps_its_file(self) -> None:
        topic, piece = make_topic(), make_photographed_piece()
        post = make_story("A story", topic=topic, opening="piece", piece=piece.pk)
        names = {row.shape: row.image.name for row in make_share_pictures(post=post)}
        again = {row.shape: row.image.name for row in make_share_pictures(post=post)}
        self.assertEqual(names, again)
        topic.colour = Topic.Colour.BLUE
        topic.save()
        with self.captureOnCommitCallbacks(execute=True):
            new = {row.shape: row.image.name for row in make_share_pictures(post=post)}
        self.assertFalse(set(names.values()) & set(new.values()))
        self.assertFalse(any(map(is_stored, names.values())))
        self.assertEqual(SharePicture.objects.count(), 4)

    def test_a_story_with_nothing_to_show_has_no_pictures(self) -> None:
        piece = make_photographed_piece()
        post = make_story("A story", opening="piece", piece=piece.pk)
        names = [row.image.name for row in make_share_pictures(post=post)]
        Post.objects.update(opening=Post.Opening.WORDS)
        self.assertEqual(self.draw(post), {})
        self.assertFalse(SharePicture.objects.exists())
        self.assertFalse(any(map(is_stored, names)))

    def test_a_story_that_changes_meanwhile_is_left_to_the_next_run(self) -> None:
        piece = make_photographed_piece()
        post = make_story("A story", opening="piece", piece=piece.pk)

        def change(**_: Any) -> PieceCutout | None:
            Post.objects.update(changed_at="2020-01-01T00:00Z")
            return None

        with patch("content.services.shares.cut_piece", side_effect=change):
            self.assertEqual(make_share_pictures(post=post), [])


@small_shapes
@quick_cuts
@page_settings
class UpkeepTests(ShareTestCase):
    """What the sweep of every ten minutes makes up for when a task was lost."""

    def sweep(self, post: Post) -> bool:
        """Run it while tasks get lost, and return whether a story got new pictures."""
        rows = SharePicture.objects.filter(post=post)
        before = set(rows.values_list("image", flat=True))
        with self.captureOnCommitCallbacks():
            keep_stories_ready()
        after = set(rows.values_list("image", flat=True))
        self.assertEqual(len(after), 4)
        return not before & after

    def test_the_pictures_of_a_story_follow_all_that_they_show(self) -> None:
        piece, other = make_photographed_piece("A"), make_photographed_piece("B")
        topic = make_topic()
        post = make_story("A story", topic=topic, opening="piece", piece=piece.pk)
        self.assertTrue(self.sweep(post))

        def paint() -> None:
            topic.colour = Topic.Colour.VIOLET
            topic.save()

        def choose() -> None:
            data = {**get_working_copy(post=post), "piece": other.pk}
            save_draft(post=post, data=data, version=post.version, window="test")
            publish_story(post=post, version=post.version + 1)

        for change in (
            paint,
            lambda: give_photo(piece, draw_photo(right=20)),
            choose,
        ):
            change()
            self.assertTrue(self.sweep(post))
            self.assertFalse(self.sweep(post))

    def test_a_new_focus_point_reaches_the_pictures_too(self) -> None:
        image = Image.new("RGB", (900, 900), "navy")
        image.paste("orange", (0, 0, 300, 300))
        photo = keep_photo(file=as_file(image), name="a.jpg", origin="own")
        post = make_story("A story", opening="photo", photo=photo.pk, photo_alt="Navy")
        self.assertTrue(self.sweep(post))
        self.assertFalse(self.sweep(post))
        with self.captureOnCommitCallbacks():
            describe_photo(photo=photo, values={"focus_x": 0, "focus_y": 0})
        self.sweep(post)
        (upright,) = post.share_pictures.filter(shape="upright")
        self.assertGreater(look(read(upright.image.name), (5, 5))[0], 200)

    def test_a_piece_marked_as_adult_leaves_the_picture_of_a_title_alone(self) -> None:
        words = paragraph(
            link("one", "piece", make_photographed_piece("A").pk),
            link("two", "piece", make_photographed_piece("B", right=20).pk),
        )
        post = make_story("Words alone", words)
        self.assertTrue(self.sweep(post))
        Product.objects.filter(name="A").update(is_adult=True)
        self.assertFalse(self.sweep(post))
        a_day_ago = timezone.now() - timedelta(days=1, minutes=1)
        Post.objects.update(changed_at=a_day_ago - timedelta(days=9))
        Topic.objects.update(last_updated_at=a_day_ago - timedelta(days=9))
        post.share_pictures.update(last_updated_at=a_day_ago)
        self.assertTrue(self.sweep(post))
        drawn = post.share_pictures.values_list("last_updated_at", flat=True)
        self.assertTrue(all(moment > a_day_ago for moment in drawn))

    def test_what_cannot_be_made_keeps_nothing_else_waiting(self) -> None:
        broken, changed = (make_photographed_piece(name) for name in "AB")
        for piece in (broken, changed):
            cut_piece(product=piece, cut=Post.Cut.USUAL)
        lost = give_photo(broken, draw_photo(right=30))
        default_storage.delete(lost.image.name or "")
        new = give_photo(changed, draw_photo(right=20))
        for name in (new.image.name, "gone.jpg"):
            make_photo(image=name, is_ready=False)
        PostPhoto.objects.update(created_at=timezone.now() - timedelta(hours=1))
        make_story("Words alone")
        post = make_story("A story", opening="piece", piece=changed.pk)
        with (
            patch("content.services.upkeep.AT_ONCE", 1),
            self.assertLogs("content", "WARNING") as log,
        ):
            self.assertTrue(self.sweep(post))
        self.assertEqual(len(log.output), 2)
        sources = dict(PieceCutout.objects.values_list("product", "source"))
        self.assertEqual(sources[changed.pk], new.image.name)
        self.assertNotEqual(sources[broken.pk], lost.image.name)
        ready = PostPhoto.objects.filter(is_ready=True)
        self.assertEqual(ready.get().image.name, new.image.name)


@page_settings
class PhotoFileTests(TestCase):
    def list_files(self, photo: PostPhoto) -> dict[str, bytes]:
        """Return the files of a photo, of its copies and of the stories it opens."""
        photo.refresh_from_db()
        rows = SharePicture.objects.filter(post__photo=photo)
        files = [photo.image, *list_copies(photo=photo), *(row.image for row in rows)]
        return {str(file.name): read_file(name=file.name) for file in files}

    def keep(self, **values: Any) -> PostPhoto:
        with self.captureOnCommitCallbacks(execute=True):
            photo = keep_photo(file=as_file(draw_photo()), name="a.jpg", **values)
            make_story("A story", opening="photo", photo=photo.pk, photo_alt="A ring")
        return photo

    def describe(self, photo: PostPhoto, **values: Any) -> dict[str, bytes]:
        with self.captureOnCommitCallbacks(execute=True):
            describe_photo(photo=photo, values=values)
        return self.list_files(photo)

    def test_a_picture_made_with_ai_says_so_in_every_file(self) -> None:
        files = self.list_files(self.keep(origin=PostPhoto.Origin.GENERATED))
        kinds = {name.rsplit(".", 1)[1] for name in files}
        self.assertEqual(kinds, {"jpg", "webp", "avif"})
        self.assertGreater(len(files), 7)
        for name, content in files.items():
            with self.subTest(name=name):
                self.assertIn(AI, content)
                with Image.open(BytesIO(content)) as image:
                    self.assertIn(AI, image.info["xmp"])

    def test_a_new_origin_changes_the_mark_and_every_name(self) -> None:
        photo = self.keep(origin=PostPhoto.Origin.OWN)
        plain = self.list_files(photo)
        self.assertFalse(any(b"digitalsourcetype" in file for file in plain.values()))
        scene = self.describe(photo, origin=PostPhoto.Origin.SCENE)
        self.assertTrue(all(SCENE in file for file in scene.values()))
        self.assertFalse(scene.keys() & plain.keys())
        self.assertFalse(any(map(is_stored, plain)))
        again = self.describe(photo, origin=PostPhoto.Origin.MUSEUM)
        self.assertFalse(again.keys() & scene.keys())
        self.assertEqual(sorted(again.values()), sorted(plain.values()))

    def test_what_a_photo_shows_of_a_story_follows_its_focus_and_its_turn(self) -> None:
        photo = self.keep(origin=PostPhoto.Origin.GENERATED)
        old = {row.image.name for row in SharePicture.objects.all()}
        files = self.describe(photo, title="Ring")
        self.assertTrue(old <= files.keys())
        files = self.describe(photo, focus_x=0, focus_y=0)
        self.assertIn(photo.image.name, files)
        self.assertLess(len(old & files.keys()), 4)
        with self.captureOnCommitCallbacks(execute=True):
            turn_photo(photo=photo)
        turned = self.list_files(photo)
        self.assertFalse(files.keys() & turned.keys())
        self.assertTrue(all(AI in file for file in turned.values()))

    def test_turning_leaves_nothing_of_the_file_before(self) -> None:
        photo = self.keep(origin=PostPhoto.Origin.OWN)
        files = [photo.image.name, *(copy.name for copy in list_copies(photo=photo))]
        self.assertTrue(all(map(is_stored, files)))
        with self.captureOnCommitCallbacks(execute=True):
            turn_photo(photo=photo)
        self.assertFalse(any(map(is_stored, files)))
        self.assertTrue(photo.is_ready is False and is_stored(photo.image.name))

    def test_a_photo_without_its_file_is_not_turned(self) -> None:
        photo = self.keep(origin=PostPhoto.Origin.OWN)
        photo.image.delete(save=False)
        with self.assertRaises(UnreadablePhotoError):
            turn_photo(photo=PostPhoto.objects.get(pk=photo.pk))

    def test_a_photo_that_is_turned_while_it_is_copied(self) -> None:
        with self.captureOnCommitCallbacks():
            photo = keep_photo(file=as_file(draw_photo()), name="a.jpg", origin="own")
        old = photo.image.name
        seen = PostPhoto.objects.get(pk=photo.pk)
        for is_late in (False, True):

            def turn(*, photo: PostPhoto, mark: bytes, is_late: bool = is_late) -> None:
                if is_late:
                    make_copies(photo=photo, mark=mark)
                with self.captureOnCommitCallbacks(execute=True):
                    turn_photo(photo=seen)
                if not is_late:
                    make_copies(photo=photo, mark=mark)

            with (
                self.subTest(is_late=is_late),
                patch("content.services.photos.make_copies", turn),
                patch("content.services.photos.enqueue_on_commit"),
                self.captureOnCommitCallbacks(execute=True),
            ):
                before = PostPhoto.objects.get(pk=photo.pk)
                prepare_photo(photo=PostPhoto.objects.get(pk=photo.pk))
                names = [copy.name for copy in list_copies(photo=before)]
                self.assertFalse(any(map(is_stored, [before.image.name, *names])))
                seen.refresh_from_db()
                self.assertTrue(is_stored(seen.image.name))
                self.assertFalse(seen.is_ready)
        self.assertNotEqual(seen.image.name, old)

    def test_a_photo_whose_origin_is_named_while_it_is_copied_is_ready(self) -> None:
        for origin, is_ready in (("own", True), ("generated", False)):

            def name_origin(
                *, photo: PostPhoto, mark: bytes, origin: str = origin
            ) -> None:
                make_copies(photo=photo, mark=mark)
                describe_photo(
                    photo=PostPhoto.objects.get(pk=photo.pk), values={"origin": origin}
                )

            image = as_file(draw_photo(second=is_ready))
            photo = make_photo(image=image, origin="", is_ready=False)
            with (
                self.subTest(origin=origin),
                patch("content.services.photos.make_copies", name_origin),
                self.captureOnCommitCallbacks(),
            ):
                prepare_photo(photo=PostPhoto.objects.get(pk=photo.pk))
                photo.refresh_from_db()
                self.assertEqual(photo.is_ready, is_ready)
                self.assertTrue(is_stored(photo.image.name))

    def test_a_damaged_photo_made_with_ai_gets_no_more_files(self) -> None:
        photo = make_photo(image=as_file(draw_photo()), origin="generated")
        name = photo.image.name or ""
        content = read_file(name=name)
        default_storage.delete(name)
        default_storage.save(name, ContentFile(content[:3000]))
        folder = name.rsplit("/", 1)[0]
        before = default_storage.listdir(folder)
        with self.assertRaises(OSError), self.captureOnCommitCallbacks(execute=True):
            prepare_photo(photo=photo)
        self.assertEqual(default_storage.listdir(folder), before)

    def test_the_copies_stay_while_a_story_from_before_shows_the_photo(self) -> None:
        photo = self.keep(origin=PostPhoto.Origin.OWN)
        old = [photo.image.name, *(copy.name for copy in list_copies(photo=photo))]
        Post.objects.update(image=photo.image.name)
        self.describe(photo, origin=PostPhoto.Origin.GENERATED)
        self.assertTrue(all(map(is_stored, old)))
        Post.objects.update(image="")
        now = self.list_files(photo).keys()
        self.describe(photo, origin=PostPhoto.Origin.OWN)
        self.assertFalse(any(map(is_stored, now)))

    def test_a_story_that_is_no_longer_public_is_left_alone(self) -> None:
        photo = self.keep(origin=PostPhoto.Origin.OWN)
        Post.objects.update(offline_at="2020-01-01T00:00Z")
        old = {row.image.name for row in SharePicture.objects.all()}
        self.assertTrue(old <= self.describe(photo, focus_x=0, focus_y=0).keys())

    def test_a_see_through_picture_stands_on_white(self) -> None:
        clear = Image.new("RGBA", (4, 4), (0, 0, 0, 0))
        clear.putpixel((0, 0), (10, 20, 30, 255))
        found = put_on_white(clear)
        self.assertEqual(look(found, (0, 0)), (10, 20, 30))
        self.assertEqual(look(found, (3, 3)), (255, 255, 255))
