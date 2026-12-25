import json
import re
from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import patch
from xml.etree import ElementTree as ET

from django.contrib.auth.models import Permission
from django.contrib.sessions.models import Session
from django.core.cache import cache
from django.core.files.base import ContentFile
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.serializers.json import DjangoJSONEncoder
from django.db import connection
from django.test import (
    Client,
    RequestFactory,
    SimpleTestCase,
    TestCase,
    override_settings,
)
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from accounts.models import User
from blog.answers import MOST_IDS
from blog.credits import draw_credit, read_credit
from blog.ledges import PAGE_SIZE, SMALLEST_PAGE, count_on_wall, split_pages, split_rows
from blog.letters import measure, measure_longest_word, split_title
from blog.origin import read_origin
from blog.rendering import draw_text, split_pictures
from blog.story import LANGUAGES
from blog.templatetags.blog import day
from catalog.models import Category, Collection, Product, ProductImage, ProductVariant
from catalog.selectors import list_products
from catalog.testing import (
    keep_in_stock,
    make_category,
    make_collection,
    make_filter,
    make_piece,
    make_pieces,
    sell_out,
)
from common.seo import absolute_url
from common.testing import FRAGMENT, page_settings, png
from content.days import read_clock
from content.documents import SCHEMA, Node
from content.models import (
    JournalRedirect,
    PieceCutout,
    Post,
    PostDraft,
    PostIssue,
    PostPhoto,
    PostVersion,
    SharePicture,
    Topic,
)
from content.selectors import (
    count_finished_stories,
    get_draft_file,
    get_working_copy,
    list_posts,
)
from content.services import (
    publish_story,
    report_mistake,
    save_draft,
    start_story,
)
from content.testing import (
    heading,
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
from discovery.selectors import list_piece_stories

INDEX = reverse("blog:index")


def date_story(post: Post, *, days_ago: float) -> Post:
    """Move the first day of a story, whose service takes no day that has passed."""
    moment = timezone.now() - timedelta(days=days_ago)
    Post.objects.filter(pk=post.pk).update(published_at=moment, changed_at=moment)
    post.refresh_from_db()
    return post


def make_run(count: int, *, topic: Topic | None = None) -> list[Post]:
    """Create stories that went public a day apart, the newest first."""
    return [
        date_story(make_story(f"Story {number}", topic=topic), days_ago=number + 1)
        for number in range(count)
    ]


def pictures(*photos: PostPhoto, layout: str = "wide", line: str = "") -> Node:
    """Return a part with pictures of a text."""
    words = [text(line)] if line else []
    return {
        "type": "pictures",
        "attrs": {"layout": layout},
        "content": [
            {
                "type": "photo",
                "attrs": {"photo": photo.pk, "alt": f"Photo {photo.pk}"},
                "content": [
                    {"type": "photoTitle"},
                    {"type": "photoLine", "content": words},
                ],
            }
            for photo in photos
        ],
    }


def piece_row(*products: Product, **attrs: Any) -> Node:
    """Return a row of chosen pieces, or with attrs one that a rule fills."""
    return {
        "type": "pieceRow",
        "attrs": {"ids": [product.pk for product in products], **attrs},
    }


def titles(response: Any) -> list[str]:
    """Return the titles of the stories that a page lists, in reading order."""
    found = re.findall(
        r'class="j-name">\s*<a href="/blog/(?!topic/)[^"]*"[^>]*>(.*?)</a>',
        response.content.decode(),
        re.DOTALL,
    )
    return [title.strip() for title in found]


def json_of(response: Any, start: str) -> Any:
    """Return the JSON that a script element of a page holds."""
    html = response.content.decode()
    return json.loads(html.split(start, 1)[1].split("</script>", 1)[0].split(">", 1)[1])


def make_staff(*rights: str) -> User:
    """Create a member of staff with rights on stories, such as view_post."""
    staff = User.objects.create_user("staff", "staff@example.com", is_staff=True)
    staff.user_permissions.set(Permission.objects.filter(codename__in=rights))
    return staff


LIST = reverse("admin:content_post_changelist")


SEARCH = reverse("blog:write_search")


ROW = reverse("blog:write_row")


CUTOUT = reverse("blog:write_cutout")


PHOTOS = reverse("blog:write_photos")


WINDOW = "window-a"


NOWHERE = 10**9


def make_person(name: str, *rights: str, **fields: Any) -> User:
    """Create somebody with rights on stories, such as "change"; staff unless told."""
    values: dict[str, Any] = {"email": f"{name}@example.com", "is_staff": True}
    user = User.objects.create_user(name, **values | fields)
    user.user_permissions.set(
        Permission.objects.filter(
            content_type__app_label="content",
            codename__in=[f"{right}_post" for right in rights],
        )
    )
    return user


def show(*photos: PostPhoto | None, alt: str = "What it shows") -> Node:
    """Return a part of a text with pictures."""
    return {
        "type": "pictures",
        "content": [
            {
                "type": "photo",
                "attrs": {"photo": photo.pk if photo else None, "alt": alt},
                "content": [{"type": "photoTitle"}, {"type": "photoLine"}],
            }
            for photo in photos
        ],
    }


def fill_row(**attrs: Any) -> Node:
    """Return a part of a text with a row of pieces."""
    return {"type": "pieceRow", "attrs": attrs}


def fact(words: str, checked_on: str = "") -> dict[str, str]:
    """Return a fact of a story, checked on a day or not yet."""
    return {"text": words, "source": "British Museum", "checked_on": checked_on}


class LayOutTests(SimpleTestCase):
    """The lists hold however many stories there are."""

    def test_every_story_stands_on_one_page(self) -> None:
        for total in range(1, 80):
            pages = split_pages(total=total)
            placed = [place for start, end in pages for place in range(start, end)]
            with self.subTest(total=total):
                self.assertEqual(placed, list(range(total)))

    def test_no_page_is_left_with_one_or_two_stories(self) -> None:
        for total in range(SMALLEST_PAGE, 80):
            sizes = [end - start for start, end in split_pages(total=total)]
            with self.subTest(total=total):
                self.assertGreaterEqual(min(sizes), SMALLEST_PAGE)
                self.assertLess(max(sizes), PAGE_SIZE + SMALLEST_PAGE)

    def test_a_list_without_stories_has_one_empty_page(self) -> None:
        self.assertEqual(split_pages(total=0), [(0, 0)])

    def test_no_story_is_left_alone_in_a_row(self) -> None:
        for count in range(2, 30):
            rows = split_rows(count=count)
            with self.subTest(count=count):
                self.assertEqual(sum(rows), count)
                self.assertGreaterEqual(min(rows), 2)
                self.assertLessEqual(max(rows), 4)
        self.assertEqual(split_rows(count=0), [])
        self.assertEqual(split_rows(count=1), [1])

    def test_the_wall_leaves_two_stories_or_none_below_it(self) -> None:
        left = {total: total - count_on_wall(total=total) for total in range(1, 13)}
        self.assertNotIn(1, left.values())
        self.assertEqual([left[total] for total in range(1, 8)], [0, 0, 0, 0, 0, 2, 2])

    def test_pictures_stand_together_in_even_rows(self) -> None:
        self.assertEqual(
            [split_pictures(count=count) for count in range(1, 7)], [1, 2, 3, 2, 3, 3]
        )

    def test_a_title_is_split_into_even_lines(self) -> None:
        self.assertEqual(
            split_title(title="Buying a sculpture"), ("Buying a", "sculpture")
        )
        self.assertEqual(split_title(title="Care"), ("Care", ""))

    def test_wide_letters_take_more_room_than_narrow_ones(self) -> None:
        self.assertGreater(measure(text="mmmm"), measure(text="iiii") * 2)
        self.assertEqual(
            measure_longest_word(text="a lawyer-friendly gift"),
            measure(text="friendly"),
        )
        self.assertEqual(measure_longest_word(text=""), 1.0)


@page_settings
class FrontPageTests(TestCase):
    def get(self, path: str = INDEX, **headers: Any) -> Any:
        return self.client.get(path, headers=headers or None)

    def test_the_newest_story_leads_and_the_others_follow_by_day(self) -> None:
        old = date_story(make_story("The older one"), days_ago=5)
        make_story("The newer one")
        response = self.get()
        self.assertEqual(titles(response), ["The newer one", "The older one"])
        self.assertContains(response, old.standfirst)
        self.assertContains(response, "<h1>", count=1)

    def test_a_new_story_takes_the_first_place_by_itself(self) -> None:
        make_run(6)
        self.assertEqual(titles(self.get())[0], "Story 0")
        make_story("Written today")
        self.assertEqual(titles(self.get())[0], "Written today")

    def test_what_readers_cannot_see_is_left_out(self) -> None:
        make_story("Public")
        date_story(make_story("Next week"), days_ago=-7)
        put_offline(make_story("Taken back"))
        start_story(title="A draft")
        self.assertEqual(titles(self.get()), ["Public"])

    def test_any_number_of_stories_makes_a_whole_page(self) -> None:
        for count in range(1, 9):
            make_story(f"Story {count}")
            response = self.get()
            with self.subTest(count=count):
                self.assertEqual(len(titles(response)), count)
                self.assertNotContains(response, "more stories")
                self.assertEqual("Look it up" in response.content.decode(), False)

    def test_the_index_opens_with_the_fifth_story(self) -> None:
        page = make_collection("Owls")
        make_piece("Owl")
        for number in range(1, 6):
            make_story(
                f"Story {number}",
                paragraph(link("owls", "collection", page.pk)),
                short_name=f"number {number}",
            )
            response = self.get()
            with self.subTest(count=number):
                self.assertEqual("Look it up" in response.content.decode(), number >= 5)
        self.assertContains(response, "number 5")
        self.assertContains(response, "Owls in the shop")

    def test_the_first_page_leads_to_the_next_twelve(self) -> None:
        make_run(30)
        response = self.get()
        self.assertEqual(titles(response), [f"Story {n}" for n in range(12)])
        self.assertContains(response, "Show 12 more stories")
        self.assertContains(response, f'href="{INDEX}?page=2"')
        second = self.get(f"{INDEX}?page=2")
        self.assertEqual(titles(second), [f"Story {n}" for n in range(12, 24)])
        self.assertContains(second, "The Journal, page 2")
        self.assertContains(second, "To the newest stories")
        self.assertContains(second, "Show 6 more stories")
        third = self.get(f"{INDEX}?page=3")
        self.assertEqual(titles(third), [f"Story {n}" for n in range(24, 30)])
        self.assertNotContains(third, "more stories")

    def test_each_page_names_itself_as_the_original(self) -> None:
        make_run(15)
        for path in (INDEX, f"{INDEX}?page=2"):
            with self.subTest(path=path):
                self.assertContains(
                    self.get(path),
                    f'<link rel="canonical" href="{absolute_url(path)}">',
                )

    def test_htmx_gets_the_rows_of_the_next_page_alone(self) -> None:
        make_run(15)
        response = self.get(f"{INDEX}?page=2", **FRAGMENT)
        self.assertEqual(titles(response), ["Story 12", "Story 13", "Story 14"])
        self.assertNotContains(response, "<html")
        self.assertNotContains(response, "<h1")
        self.assertContains(response, "autofocus", count=1)
        self.assertNotContains(self.get(f"{INDEX}?page=2"), "autofocus")

    def test_an_address_that_is_no_page_is_not_found(self) -> None:
        make_story("The only one")
        for number in ("0", "-1", "two", "1.5", ""):
            with self.subTest(page=number):
                response = self.get(f"{INDEX}?page={number}")
                self.assertContains(response, "Wrong room.", status_code=404)
                self.assertContains(response, "The only one", status_code=404)

    def test_a_page_that_the_list_no_longer_has_leads_to_the_first(self) -> None:
        make_story("The only one")
        for path in (INDEX, reverse("blog:topic", args=["meaning"])):
            for number in ("2", "99"):
                with self.subTest(path=path, page=number):
                    address = f"{path}?page={number}"
                    self.assertRedirects(self.get(address), path, status_code=302)
                    self.assertEqual(self.get(address, **FRAGMENT)["HX-Redirect"], path)

    def test_the_index_says_which_page_each_link_belongs_to(self) -> None:
        for name in ("Cast iron", "Garden statues"):
            page = make_collection(name, stock_count=2)
            words = paragraph(link(name, "collection", page.pk))
            for number in range(3):
                make_story(f"{name} {number}", words, short_name="in the garden")
        html = " ".join(self.client.get(INDEX).content.decode().split())
        for name in ("Cast iron", "Garden statues"):
            with self.subTest(name=name):
                said = f'in the garden<span class="sr-only">, {name}</span></a>'
                self.assertEqual(html.count(said), 3)

    def test_the_index_is_worked_out_for_the_first_page_alone(self) -> None:
        make_run(PAGE_SIZE + SMALLEST_PAGE)
        with patch("blog.listing.list_subjects", return_value=[]) as listed:
            self.client.get(INDEX, {"page": 2})
            listed.assert_not_called()
            self.client.get(INDEX)
            listed.assert_called_once()

    def test_a_piece_marked_as_adult_leaves_every_page(self) -> None:
        dancer = make_piece("Dancer")
        make_cutout(dancer, image="dancer.webp", small="dancer-small.webp")
        care, meaning = make_topic("Care"), make_topic("Meaning")
        post = make_story("Dancers", topic=care, opening="piece", piece=dancer.pk)
        other = make_story("Owls", topic=meaning)
        paths = [
            INDEX,
            reverse("blog:topic", args=["care"]),
            reverse("blog:topic", args=["meaning"]),
            reverse("blog:post", args=[post.slug]),
            reverse("blog:post", args=[other.slug]),
            reverse("blog:how"),
            "/blog/nothing-here/",
        ]
        for is_adult in (False, True):
            Product.objects.filter(pk=dancer.pk).update(is_adult=is_adult)
            for path in paths:
                with self.subTest(is_adult=is_adult, path=path):
                    html = self.client.get(path).content.decode()
                    self.assertEqual("dancer-small.webp" in html, not is_adult)

    def test_a_piece_that_did_not_come_out_clean_shows_its_photo(self) -> None:
        owl = make_piece("Owl")
        ProductImage.objects.bulk_create(
            [ProductImage(product=owl, image="photo.webp")]
        )
        cutout = make_cutout(owl, small="rough.webp")
        make_story("Owls", opening="piece", piece=owl.pk)
        for is_rough in (False, True):
            PieceCutout.objects.filter(pk=cutout.pk).update(is_rough=is_rough)
            with self.subTest(is_rough=is_rough):
                html = self.client.get(INDEX).content.decode()
                self.assertEqual("rough.webp" in html, not is_rough)

    def test_a_journal_without_stories_says_so(self) -> None:
        response = self.get()
        self.assertContains(response, "No story yet.")
        self.assertContains(response, reverse("shop:catalog"))

    def test_only_topics_with_a_story_are_shown(self) -> None:
        make_topic("Care")
        make_story("Public", topic=make_topic("Buying"))
        response = self.get()
        self.assertContains(response, "/blog/topic/buying/")
        self.assertNotContains(response, "/blog/topic/care/")

    def test_the_wall_has_the_colour_of_the_newest_story(self) -> None:
        make_story("One", topic=make_topic("Buying", colour="green"))
        self.assertContains(self.get(), "j-front t-green")
        make_story("Two", topic=make_topic("Care", colour="yellow"))
        self.assertContains(self.get(), "j-front t-yellow")

    def test_a_list_asks_no_more_of_the_database_for_more_stories(self) -> None:
        make_run(3)
        self.get()
        with self.assertNumQueries(FewerThan(30)) as few:
            self.get()
        make_run(12)
        with self.assertNumQueries(FewerThan(len(few.captured_queries) + 3)):
            self.get()


class FewerThan(int):
    """A number that every smaller number equals, for a limit on queries."""

    def __eq__(self, other: object) -> bool:
        return isinstance(other, int) and int(other) < int(self)

    __hash__ = int.__hash__


@page_settings
class TopicPageTests(TestCase):
    def setUp(self) -> None:
        self.care = make_topic(
            "Care",
            colour="yellow",
            heading="Looking after a piece",
            introduction="How to [wax bronze](/collection/bronze/).",
            search_title="Care of bronze",
            search_description="Wax, rust and rain.",
        )
        self.path = reverse("blog:topic", args=["care"])

    def test_the_page_introduces_its_topic(self) -> None:
        make_story("Wax", topic=self.care)
        response = self.client.get(self.path)
        self.assertContains(response, "<title>Care of bronze · sculpturesly</title>")
        self.assertContains(response, 'content="Wax, rust and rain."')
        self.assertContains(response, '<a href="/collection/bronze/">wax bronze</a>')
        self.assertInHTML(
            '<h1 id="topic"><span>Looking</span> <span>after a piece</span></h1>',
            response.content.decode(),
        )
        self.assertContains(response, 'aria-current="page"')

    def test_a_young_topic_is_filled_and_kept_from_search_engines(self) -> None:
        for number in range(4):
            make_story(f"Care {number}", topic=self.care)
        date_story(make_story("Older", topic=make_topic("Buying")), days_ago=9)
        make_story("Newer", topic=make_topic("Buying"))
        make_story("Meaning", topic=make_topic("Meaning"))
        response = self.client.get(self.path)
        self.assertContains(response, 'content="noindex"')
        self.assertContains(response, "From the other topics")
        self.assertEqual(titles(response)[4:], ["Meaning", "Newer"])
        make_story("The fifth", topic=self.care)
        response = self.client.get(self.path)
        self.assertNotContains(response, "noindex")
        self.assertNotContains(response, "From the other topics")

    def test_the_other_topics_are_offered_at_the_end(self) -> None:
        make_story("Wax", topic=self.care)
        make_story("Price", topic=make_topic("Buying", text="What it costs."))
        response = self.client.get(self.path)
        self.assertContains(response, "Other topics")
        self.assertContains(response, "What it costs.")

    def test_a_topic_without_stories_says_so(self) -> None:
        response = self.client.get(self.path)
        self.assertContains(response, "No story in this topic yet.")
        self.assertContains(response, 'content="noindex"')

    def test_a_former_address_leads_to_the_topic_for_good(self) -> None:
        JournalRedirect.objects.create(old_slug="looking-after", topic=self.care)
        response = self.client.get("/blog/topic/looking-after/?page=2")
        self.assertRedirects(
            response,
            f"{self.path}?page=2",
            status_code=301,
            fetch_redirect_response=False,
        )

    def test_a_topic_without_stories_names_no_feed(self) -> None:
        feed = reverse("blog:topic_feed", args=["care"])
        topic = make_topic("Care")
        path = reverse("blog:topic", args=["care"])
        self.assertNotContains(self.client.get(path), feed)
        make_story("Wax", topic=topic)
        self.assertContains(self.client.get(path), feed)

    def test_an_unknown_topic_and_no_page_are_not_found(self) -> None:
        for path in ("/blog/topic/nothing/", f"{self.path}?page=0"):
            with self.subTest(path=path):
                response = self.client.get(path)
                self.assertContains(response, "Wrong room.", status_code=404)

    def test_its_stories_do_not_name_the_topic_again(self) -> None:
        make_story("Wax", topic=self.care)
        self.assertNotContains(self.client.get(self.path), 'class="j-tag"')
        self.assertContains(self.client.get(INDEX), 'class="j-tag"')


@page_settings
class StoryPageTests(TestCase):
    def get(self, post: Post) -> Any:
        return self.client.get(reverse("blog:post", args=[post.slug]))

    def test_a_story_shows_its_title_answer_topic_and_day(self) -> None:
        post = date_story(make_story("Do owls scare birds?"), days_ago=400)
        response = self.get(post)
        self.assertContains(response, "<h1>Do owls scare birds?</h1>")
        self.assertContains(response, "Do owls scare birds? in one line.")
        assert post.published_at is not None
        day = read_clock(moment=post.published_at)
        self.assertContains(
            response, f'<time datetime="{day.date()}">{day.day} {day:%B %Y}</time>'
        )
        self.assertContains(response, 'aria-current="true"')
        self.assertContains(response, reverse("blog:how"))
        self.assertNotContains(response, "Updated")

    def test_an_update_says_what_changed(self) -> None:
        post = make_story("Prices")
        Post.objects.filter(pk=post.pk).update(
            updated_at=timezone.now(), update_note="new prices"
        )
        for note, end in (
            ("new prices", "</time>: new prices."),
            ("new prices, at last!", "</time>: new prices, at last!"),
            ("", "</time>."),
        ):
            with self.subTest(note=note):
                Post.objects.update(update_note=note)
                html = " ".join(self.get(post).content.decode().split())
                self.assertIn(end, html)
                self.assertNotIn(f"{end}.", html)

    def test_days_are_those_of_the_place_where_it_is_written(self) -> None:
        post = make_story("Night work")
        night = datetime(2026, 1, 13, 22, 30, tzinfo=UTC)
        Post.objects.update(published_at=night, changed_at=night)
        self.assertContains(self.get(post), '<time datetime="2026-01-14">14 January')
        new_year = datetime(2026, 12, 31, 22, 30, tzinfo=UTC)
        with patch("django.utils.timezone.now", return_value=new_year):
            self.assertIn(">1 January<", day(new_year))
            self.assertIn(">31 December 2026<", day(new_year - timedelta(hours=1)))

    def test_a_very_short_first_sentence_stands_apart(self) -> None:
        post = make_story("Herons")
        Post.objects.filter(pk=post.pk).update(standfirst="Not for long. Buy a net.")
        response = self.get(post)
        self.assertContains(response, '<b class="j-verdict">Not for long.</b>')
        self.assertContains(response, "Buy a net.")

    def test_spaces_do_not_garble_the_answer(self) -> None:
        post = make_story("Herons")
        for typed in ("Not  for  long. Buy a net.", "Not\u00a0for long.\n Buy a net."):
            with self.subTest(typed=typed):
                Post.objects.update(standfirst=typed)
                html = " ".join(self.get(post).content.decode().split())
                self.assertIn('<b class="j-verdict">Not for long.</b> Buy a net.', html)

    def test_a_short_form_is_no_answer(self) -> None:
        post = make_story("Saints")
        Post.objects.update(standfirst="St. George kills the dragon. He rides.")
        self.assertNotContains(self.get(post), ">St.<")

    def test_no_address_stands_twice_on_the_page_of_a_story(self) -> None:
        keep_in_stock()
        owl = make_piece("Owl")
        page = make_collection("Owls", stock_count=1)
        make_cutout(owl)
        words = [
            part
            for name in ("Story", "Contents", "Sources", "Next", "Crowd", "Story")
            for part in (heading(name), paragraph("Words."))
        ]
        source = {"who": "A museum", "title": "", "address": "", "language": ""}
        make_story("Another")
        post = make_story(
            "Names",
            paragraph(link("owls", "collection", page.pk)),
            *words,
            opening="piece",
            piece=owl.pk,
            sources=[source],
        )
        html = self.get(post).content.decode()
        found = re.findall(r'\sid="([^"]+)"', html)
        self.assertEqual([name for name in set(found) if found.count(name) > 1], [])
        for name in ("story", "contents", "sources", "next", "crowd"):
            with self.subTest(name=name):
                self.assertIn(name, found)
                self.assertIn(f"{name}-2", found)

    def test_a_long_heading_keeps_a_story_open_for_changes(self) -> None:
        long = "Do statues really keep other herons away from a small garden pond?"
        post = make_story("Ponds", heading(long), paragraph("No."))
        data = get_working_copy(post=post)
        save_draft(post=post, data=data, version=post.version, window="test")
        post.refresh_from_db()
        self.assertIn(post, list_posts())

    def test_a_story_opens_whatever_page_a_reader_says_he_comes_from(self) -> None:
        path = reverse("blog:post", args=[make_story("Owls").slug])
        for address in ("http://[x", "//[", "http://[::1", "https://example.org]/"):
            with self.subTest(address=address):
                response = self.client.get(path, headers={"Referer": address})
                self.assertEqual(response.status_code, 200)

    def test_five_sections_get_a_list_of_contents(self) -> None:
        blocks = [
            part
            for number in range(5)
            for part in (heading(f"Section {number}"), paragraph("Words."))
        ]
        response = self.get(make_story("Long", *blocks))
        self.assertContains(response, '<a href="#section-4">Section 4</a>')
        self.assertContains(response, '<h2 id="section-4">Section 4</h2>')
        response = self.get(make_story("Short", *blocks[:8]))
        self.assertNotContains(response, "Contents")

    def test_sources_name_their_language(self) -> None:
        sources = [
            {
                "who": "Legal Tribune",
                "title": "Justitia",
                "address": "https://example.org/de",
                "language": "de",
            },
            {"who": "A letter", "title": "", "address": "", "language": ""},
        ]
        response = self.get(make_story("Sourced", sources=sources))
        html = " ".join(response.content.decode().split())
        self.assertIn('lang="de">Legal Tribune: Justitia</a>, in German', html)
        self.assertIn("A letter", html)

    def test_a_source_shows_only_what_was_filled_in(self) -> None:
        def source(**values: str) -> dict[str, str]:
            return {"who": "", "title": "", "address": "", "language": "", **values}

        address = "https://example.org/book"
        rows = [
            source(),
            source(language="de"),
            source(address=address),
            source(who="Kissel", title="Die Justitia", language="de"),
        ]
        response = self.get(make_story("Sourced", sources=rows))
        html = " ".join(response.content.decode().split())
        self.assertEqual(html.count("in German"), 1)
        self.assertIn('<span lang="de">Kissel: Die Justitia</span>, in German', html)
        self.assertIn(f">{address}</a>", html)
        self.assertNotIn("<li> </li>", html)
        response = self.get(make_story("Unsourced", sources=[source()]))
        self.assertNotContains(response, 'id="sources"')

    def test_the_page_on_writing_owns_up_to_stories_without_sources(self) -> None:
        line = "Some older ones do not name theirs yet."
        address = reverse("blog:how")
        source = {"who": "Ovid", "title": "Fasti", "address": "", "language": "la"}
        make_story("Sourced", sources=[source])
        self.assertNotContains(self.client.get(address), line)
        make_story("Unsourced")
        self.assertContains(self.client.get(address), line)

    def test_every_language_that_a_source_can_have_has_a_name(self) -> None:
        codes = SCHEMA["story"]["sources"]["of"]["language"]["of"]
        self.assertEqual({"", *LANGUAGES}, set(codes))

    def test_the_piece_beside_the_title_is_for_sale(self) -> None:
        keep_in_stock()
        bronze = make_filter("Material", "Bronze")["bronze"]
        page = make_collection("Bronze", [bronze], stock_count=1)
        owl = make_piece("Owl", bronze, size_cm=30, price=120)
        make_cutout(owl)
        post = make_story(
            "Owls",
            paragraph(link("bronze", "collection", page.pk)),
            opening="piece",
            piece=owl.pk,
        )
        response = self.get(post)
        self.assertContains(response, reverse("shop:product", args=[owl.slug]))
        self.assertContains(response, 'alt="Owl, bronze, 30 cm"')
        self.assertContains(response, "120.00 EUR")
        self.assertContains(response, "Bronze: 1 in stock, from 120.00 EUR")
        self.assertContains(response, "We sell the pieces shown here")

    def test_a_sold_piece_stays_and_says_so(self) -> None:
        owl = make_piece("Owl")
        make_cutout(owl)
        post = make_story("Owls", opening="piece", piece=owl.pk)
        sell_out(owl)
        self.assertContains(self.get(post), "Sold out")

    def test_a_piece_that_left_the_shop_keeps_its_name_without_a_link(self) -> None:
        owl = make_piece("Owl")
        make_cutout(owl)
        post = make_story(
            "Owls",
            paragraph("See ", link("this owl", "piece", owl.pk), "."),
            opening="piece",
            piece=owl.pk,
        )
        Product.objects.filter(pk=owl.pk).update(is_published=False)
        response = self.get(post)
        self.assertContains(response, "No longer for sale")
        self.assertContains(response, "See this owl.")
        self.assertNotContains(response, reverse("shop:product", args=[owl.slug]))
        self.assertNotContains(response, "We sell the pieces shown here")

    def test_an_own_photo_needs_neither_a_piece_nor_a_colour(self) -> None:
        photo = make_photo(origin="own", focus_x=20, focus_y=70)
        post = make_story(
            "A foundry", opening="photo", photo=photo.pk, photo_alt="A furnace"
        )
        response = self.get(post)
        self.assertContains(response, 'alt="A furnace"')
        self.assertContains(response, "object-position: 20% 70%")
        self.assertContains(response, "Photo: sculpturesly.")
        self.assertNotContains(response, "We sell the pieces shown here")

    def test_a_photo_shows_as_sent_until_its_copies_are_made(self) -> None:
        photo = make_photo(origin="own", is_ready=False)
        post = make_story("At home", opening="photo", photo=photo.pk, photo_alt="Hall")
        address = reverse("blog:post", args=[post.slug])
        page = self.client.get(address)
        self.assertContains(page, f'src="{photo.image.url}"')
        self.assertNotContains(page, " 1000w")
        PostPhoto.objects.update(is_ready=True)
        self.assertContains(self.client.get(address), " 1000w")

    def test_a_story_needs_no_picture(self) -> None:
        response = self.get(make_story("Only words"))
        self.assertContains(response, "has-words")
        self.assertNotContains(response, "j-photo")

    def test_a_picture_made_with_ai_says_so_wherever_it_stands(self) -> None:
        photo = make_photo(origin="generated")
        post = make_story(
            "A room",
            paragraph("Words."),
            pictures(photo),
            opening="photo",
            photo=photo.pk,
            photo_alt="A room",
        )
        page = self.get(post)
        self.assertContains(page, "AI generated", count=3)
        self.assertContains(page, 'aria-label="AI generated. Open in full: ')
        self.assertContains(self.client.get(INDEX), "AI generated", count=1)

    def test_the_next_stories_and_pages_of_the_shop_follow(self) -> None:
        page = make_collection("Owls")
        post = make_story("Owls", paragraph(link("owls", "collection", page.pk)))
        make_story("Another one")
        response = self.get(post)
        self.assertContains(response, "Read next")
        self.assertContains(response, "Another one")
        self.assertNotContains(response, "See more in the shop")
        page.stock_count = 1
        page.save()
        self.assertContains(self.get(post), "See more in the shop")

    def test_the_only_story_ends_without_empty_parts(self) -> None:
        response = self.get(make_story("Alone"))
        self.assertNotContains(response, "Read next")
        self.assertNotContains(response, "See more in the shop")

    def test_search_engines_get_the_story_and_its_place(self) -> None:
        post = make_story("Prices", search_title="What a bronze costs")
        SharePicture.objects.bulk_create(
            SharePicture(
                post=post, shape=shape, image=f"{shape}.jpg", width=1600, height=900
            )
            for shape in SharePicture.Shape.values
        )
        response = self.get(post)
        self.assertContains(
            response, "<title>What a bronze costs · sculpturesly</title>"
        )
        self.assertContains(
            response, '<meta property="og:title" content="Prices">', html=True
        )
        self.assertContains(
            response, '<meta property="og:type" content="article">', html=True
        )
        self.assertContains(response, 'property="og:image"', count=2)
        story, trail = json_of(response, 'type="application/ld+json"')["@graph"]
        self.assertEqual(story["@type"], "BlogPosting")
        self.assertEqual(story["headline"], "Prices")
        self.assertEqual(story["datePublished"], story["dateModified"])
        self.assertEqual(len(story["image"]), 3)
        self.assertEqual(
            [crumb["name"] for crumb in trail["itemListElement"]][-3:],
            ["The Journal", "Meaning", "Prices"],
        )

    @override_settings(POSTHOG_ENABLED=True, POSTHOG_PROJECT_TOKEN="phc_test")
    def test_an_event_says_which_story_was_opened_and_from_where(self) -> None:
        post = make_story("Prices")
        response = self.client.get(
            reverse("blog:post", args=[post.slug]),
            headers={"Referer": absolute_url("/product/owl/")},
        )
        (event,) = response.context["analytics_events"]
        self.assertEqual(event["name"], "story_viewed")
        expected = {
            "story": post.pk,
            "name": "Prices",
            "topic": "meaning",
            "is_finished": False,
        }
        self.assertEqual(event["properties"], {**expected, "origin": "piece"})
        self.assertEqual(json_of(response, 'id="story"'), expected)

    def test_a_long_story_asks_little_of_the_database(self) -> None:
        keep_in_stock()
        subject = make_filter("Subject", "Owl", "Fox")
        pages = [
            make_collection(name, [value])
            for name, value in zip(("Owls", "Foxes"), subject.values(), strict=True)
        ]
        pieces = make_pieces(8, "Owl", subject["owl"])
        photo = make_photo(origin="supplier", product=pieces[0])

        def blocks(count: int) -> list[Node]:
            return [
                paragraph(
                    *(link("piece ", "piece", piece.pk) for piece in pieces[:count]),
                    *(link("page ", "collection", page.pk) for page in pages),
                ),
                pictures(photo),
                piece_row(*pieces[:count]),
            ]

        short, long = make_story("Short", *blocks(2)), make_story("Long", *blocks(8))
        self.get(short)
        with self.assertNumQueries(FewerThan(45)) as few:
            self.get(short)
        with self.assertNumQueries(FewerThan(len(few.captured_queries) + 1)):
            self.get(long)


class DrawTextTests(TestCase):
    def draw(self, *blocks: Node, **kwargs: Any) -> str:
        return draw_text(
            document={"type": "doc", "content": list(blocks)}, **kwargs
        ).html

    def test_words_are_escaped_and_marks_become_elements(self) -> None:
        drawn = self.draw(
            paragraph(
                "<b>5 & 6</b> ",
                text("bold", {"type": "bold"}),
                text(" both", {"type": "bold"}, {"type": "italic"}),
            )
        )
        self.assertEqual(
            drawn,
            "<p>&lt;b&gt;5 &amp; 6&lt;/b&gt; <strong>bold</strong>"
            "<strong><em> both</em></strong></p>",
        )

    def test_a_link_with_marks_inside_stays_one_link(self) -> None:
        first = link("a source", address="https://example.org/?a=1&b=2")
        second = {**first, "text": " in italics"}
        second["marks"] = [*first["marks"], {"type": "italic"}]
        self.assertEqual(
            self.draw(paragraph(first, second)),
            '<p><a href="https://example.org/?a=1&amp;b=2">a source'
            "<em> in italics</em></a></p>",
        )

    def test_a_link_follows_what_it_names(self) -> None:
        page = make_collection("Owls")
        post = make_story("Meaning of owls")
        owl = make_piece("Owl")
        drawn = self.draw(
            paragraph(
                link("page", "collection", page.pk),
                link("story", "story", post.pk),
                link("piece", "piece", owl.pk),
            )
        )
        self.assertIn(
            '<a href="/collection/owls/" data-story-link="collection">', drawn
        )
        self.assertIn(f'<a href="/blog/{post.slug}/">story</a>', drawn)
        self.assertIn('<a href="/product/owl/" data-story-link="piece">', drawn)

    def test_a_link_into_nothing_becomes_words(self) -> None:
        hidden = make_collection("Hidden", is_published=False)
        gone = make_story("Gone")
        put_offline(gone)
        drawn = self.draw(
            paragraph(
                link("page ", "collection", hidden.pk),
                link("story ", "story", gone.pk),
                link("piece", "piece", 999),
            )
        )
        self.assertEqual(drawn, "<p>page story piece</p>")

    def test_headings_with_the_same_words_get_addresses_of_their_own(self) -> None:
        drawn = self.draw(heading("Bronze"), heading("Bronze"), heading("Small", 3))
        self.assertIn('<h2 id="bronze">', drawn)
        self.assertIn('<h2 id="bronze-2">', drawn)
        self.assertIn('<h3 id="small">', drawn)

    def test_a_list_holds_a_list(self) -> None:
        inner = {
            "type": "orderedList",
            "content": [{"type": "listItem", "content": [paragraph("two")]}],
        }
        outer = {
            "type": "bulletList",
            "content": [{"type": "listItem", "content": [paragraph("one"), inner]}],
        }
        self.assertEqual(self.draw(outer), "<ul><li>one<ol><li>two</li></ol></li></ul>")

    def test_a_table_names_its_columns_and_rows(self) -> None:
        def cell(words: str, kind: str = "tableCell") -> Node:
            return {"type": kind, "content": [paragraph(words)]}

        rows = [
            [cell("", "tableHeader"), cell("Rust", "tableHeader")],
            [cell("Iron", "tableHeader"), cell("Yes")],
        ]
        table = {
            "type": "table",
            "content": [{"type": "tableRow", "content": row} for row in rows],
        }
        drawn = self.draw(
            {
                "type": "comparison",
                "attrs": {"caption": "Outdoors"},
                "content": [table],
            }
        )
        self.assertIn("<caption>Outdoors</caption>", drawn)
        self.assertInHTML('<th scope="col"><p>Rust</p></th>', drawn)
        self.assertInHTML('<th scope="row"><p>Iron</p></th>', drawn)
        self.assertInHTML("<td><p>Yes</p></td>", drawn)

    def test_a_place_to_settle_shows_in_the_preview_alone(self) -> None:
        gap = {"type": "gap", "attrs": {"text": "Ask the supplier"}}
        self.assertEqual(self.draw(paragraph("Words."), gap), "<p>Words.</p>")
        self.assertIn("Ask the supplier", self.draw(gap, is_preview=True))

    def test_empty_lines_leave_nothing_behind(self) -> None:
        self.assertEqual(self.draw({"type": "paragraph"}, paragraph(" ")), "")

    def test_a_lost_photo_leaves_no_empty_frame(self) -> None:
        photo = make_photo(origin="own")
        part = pictures(photo)
        PostPhoto.objects.all().delete()
        self.assertEqual(self.draw(part), "")

    @page_settings
    def test_a_close_up_names_its_piece_once(self) -> None:
        owl = make_piece("Owl")
        shots = [make_photo(origin="supplier", product=owl) for _ in range(2)]
        self.assertEqual(self.draw(pictures(*shots)).count("Owl"), 1)
        self.assertEqual(self.draw(pictures(*shots), shown=[owl.pk]).count("Owl"), 0)

    @page_settings
    def test_a_small_photo_stands_beside_the_text(self) -> None:
        small = make_photo(width=600, height=600)
        self.assertIn('data-layout="beside"', self.draw(pictures(small)))
        self.assertIn('data-layout="wide"', self.draw(pictures(small, make_photo())))

    @page_settings
    def test_a_rough_piece_stands_in_a_row_like_the_others(self) -> None:
        owl = make_piece("Owl")
        self.assertNotIn("is-piece", self.draw(piece_row(owl)))
        make_cutout(owl, is_rough=True)
        self.assertIn("j-piece is-piece", self.draw(piece_row(owl)))

    @page_settings
    def test_a_row_without_a_piece_in_stock_disappears(self) -> None:
        owl_value = make_filter("Subject", "Owl")["owl"]
        page = make_collection("Owls", [owl_value])
        owl = make_piece("Owl", owl_value)
        sell_out(owl)
        rule = piece_row(heading="Owls to buy", page="collection", page_id=page.pk)
        self.assertEqual(self.draw(rule), "")
        self.assertIn("Sold out", self.draw(piece_row(owl)))

    @page_settings
    def test_a_rule_never_repeats_a_piece_of_the_page(self) -> None:
        keep_in_stock()
        owl_value = make_filter("Subject", "Owl")["owl"]
        page = make_collection("Owls", [owl_value])
        first, second = make_pieces(2, "Owl", owl_value)
        rule = piece_row(page="collection", page_id=page.pk)
        page.stock_count = 2
        page.save()
        drawn = self.draw(piece_row(first), rule)
        self.assertEqual(drawn.count(first.name), 1)
        self.assertEqual(drawn.count(second.name), 1)
        self.assertEqual(drawn.count("From Owls</h3>"), 1)
        self.assertIn("Owls: all 2 in stock", " ".join(drawn.split()))


class CreditTests(TestCase):
    def credit(self, **fields: Any) -> str:
        return str(read_credit(photo=PostPhoto(**fields)))

    def test_a_free_picture_names_who_keeps_it(self) -> None:
        self.assertEqual(
            self.credit(
                origin="museum",
                maker="Albrecht Dürer",
                title="Justice",
                year="1498",
                holder="National Library",
                licence="free",
            ),
            "Albrecht Dürer, Justice, 1498. National Library.",
        )
        self.assertEqual(
            self.credit(origin="museum", title="Justice", holder="Library"),
            "Justice. Library.",
        )

    def test_an_open_licence_names_the_photographer_the_licence_and_the_cut(
        self,
    ) -> None:
        photo = PostPhoto(
            origin="museum",
            maker="A. Person",
            title="Fountain",
            holder="Wikimedia Commons",
            address="https://example.org/fountain",
            licence="by-sa-4.0",
            is_changed=True,
        )
        credit = read_credit(photo=photo)
        self.assertEqual(
            str(credit),
            f"Fountain. Photo: A. Person, {photo.get_licence_display()}, via "
            "Wikimedia Commons. Cropped.",
        )
        self.assertEqual(
            {part.words: part.address for part in credit.parts if part.address},
            {
                "Fountain": "https://example.org/fountain",
                photo.get_licence_display(): (
                    "https://creativecommons.org/licenses/by-sa/4.0/"
                ),
            },
        )

    @page_settings
    def test_the_line_is_drawn_with_its_links_and_no_space_of_its_own(self) -> None:
        address = "https://example.org/fountain"
        known = {
            "origin": "museum",
            "maker": "Smith & Sons",
            "title": "Fountain",
            "year": "1498",
            "holder": "Library",
            "address": address,
        }
        work = f'<a href="{address}"><cite>Fountain</cite></a>'
        for licence, line in (
            ("free", f"Smith &amp; Sons, {work}, 1498. Library."),
            (
                "by-4.0",
                (
                    f"{work}. Photo: Smith &amp; Sons, <a "
                    'href="https://creativecommons.org/licenses/by/4.0/" rel="license">'
                    "CC BY 4.0</a>, via Library."
                ),
            ),
        ):
            with self.subTest(licence=licence):
                credit = read_credit(photo=PostPhoto(**known, licence=licence))
                self.assertEqual(draw_credit(credit=credit), line)
        photo = make_photo(**known, licence="free")
        post = make_story("Woodcut", paragraph("Words."), pictures(photo))
        page = self.client.get(reverse("blog:post", args=[post.slug]))
        self.assertContains(
            page,
            f'<small class="j-credit">Smith &amp; Sons, {work}, 1498. Library.</small>',
        )

    def test_a_picture_without_a_title_still_names_and_links_its_keeper(self) -> None:
        address = "https://example.org/x"
        known = {"origin": "museum", "holder": "Rijksmuseum", "address": address}
        for more, words in (
            ({"licence": "free"}, "Rijksmuseum."),
            ({"licence": "free", "year": "1498"}, "1498. Rijksmuseum."),
            ({"licence": "free", "maker": "Dürer"}, "Dürer. Rijksmuseum."),
            (
                {"licence": "by-4.0", "maker": "A. Person"},
                "Photo: A. Person, CC BY 4.0, via Rijksmuseum.",
            ),
        ):
            with self.subTest(words=words):
                credit = read_credit(photo=PostPhoto(**known, **more))
                self.assertEqual(str(credit), words)
                linked = [part.words for part in credit.parts if part.address]
                self.assertIn("Rijksmuseum", linked)

    def test_a_picture_of_a_piece_names_it(self) -> None:
        owl = make_piece("Owl")
        self.assertEqual(self.credit(origin="supplier", product=owl), "Owl.")
        self.assertEqual(self.credit(origin="supplier"), "")

    def test_a_piece_in_a_made_up_room_says_which_part_is_real(self) -> None:
        words = "The piece is a real photo, the room is not."
        owl = make_piece("Owl")
        self.assertEqual(self.credit(origin="scene", product=owl), f"Owl. {words}")
        self.assertEqual(self.credit(origin="scene"), words)
        self.assertEqual(
            read_credit(photo=PostPhoto(origin="scene")).mark, "AI modified"
        )

    def test_a_photo_of_unknown_origin_has_no_credit(self) -> None:
        self.assertEqual(self.credit(), "")


@override_settings(SITE_URL="https://shop.example")
class OriginTests(SimpleTestCase):
    def origin(self, address: str) -> str:
        request = RequestFactory().get("/blog/x/", headers={"Referer": address})
        return read_origin(request)

    def test_the_page_before_is_named_by_its_kind(self) -> None:
        for path, kind in {
            "/product/owl/": "piece",
            "/collection/owls/": "list",
            "/category/sculptures/": "list",
            "/search/?q=anna": "search",
            "/blog/": "journal",
            "/": "other",
        }.items():
            with self.subTest(path=path):
                self.assertEqual(self.origin(f"https://shop.example{path}"), kind)

    def test_readers_from_outside_have_no_origin(self) -> None:
        for address in ("", "https://www.google.com/", "not an address"):
            with self.subTest(address=address):
                self.assertEqual(self.origin(address), "")


@page_settings
class StoryAddressTests(TestCase):
    def test_a_renamed_story_keeps_its_old_address(self) -> None:
        post = make_story("How to wax bronze")
        JournalRedirect.objects.create(old_slug="wax-twice-a-year", post=post)
        response = self.client.get("/blog/wax-twice-a-year/?from=pin")
        self.assertRedirects(
            response,
            f"/blog/{post.slug}/?from=pin",
            status_code=301,
            fetch_redirect_response=False,
        )
        self.assertIn("no-cache", response["Cache-Control"])

    def test_a_story_taken_offline_is_gone_and_offers_others(self) -> None:
        post = make_story("Withdrawn")
        make_story("Still here")
        put_offline(post)
        response = self.client.get(f"/blog/{post.slug}/")
        self.assertContains(response, "This story is gone.", status_code=410)
        self.assertContains(response, "Still here", status_code=410)
        self.assertContains(response, 'content="noindex"', status_code=410)
        self.assertIn("no-cache", response["Cache-Control"])

    def test_a_story_that_took_its_place_answers_instead(self) -> None:
        post, better = make_story("Old"), make_story("Better")
        put_offline(post, replaced_by=better)
        response = self.client.get(f"/blog/{post.slug}/")
        self.assertRedirects(
            response,
            f"/blog/{better.slug}/",
            status_code=301,
            fetch_redirect_response=False,
        )

    def test_an_unknown_address_shows_the_newest_stories(self) -> None:
        for number in range(4):
            make_story(f"Story {number}")
        response = self.client.get("/blog/nothing-here/")
        self.assertContains(response, "Wrong room.", status_code=404)
        self.assertEqual(titles(response), ["Story 3", "Story 2", "Story 1"])

    def test_readers_get_no_hint_of_a_story_that_waits(self) -> None:
        post = date_story(make_story("Next week"), days_ago=-7)
        response = self.client.get(f"/blog/{post.slug}/")
        self.assertContains(response, "Wrong room.", status_code=404)
        self.assertNotContains(response, "Next week", status_code=404)


@page_settings
class PreviewTests(TestCase):
    def setUp(self) -> None:
        self.post = start_story(title="A draft")
        self.path = reverse("blog:preview", args=[self.post.pk])

    def test_only_staff_with_the_right_see_a_draft(self) -> None:
        self.assertEqual(self.client.get(self.path).status_code, 302)
        self.client.force_login(User.objects.create_user("buyer", "buyer@example.com"))
        self.assertEqual(self.client.get(self.path).status_code, 302)
        self.client.force_login(make_staff())
        self.assertEqual(self.client.get(self.path).status_code, 403)

    def test_a_draft_shows_as_readers_would_see_it(self) -> None:
        gap = {"type": "gap", "attrs": {"text": "Ask the supplier"}}
        data = story_data("Half written", paragraph("Words."), gap)
        save_draft(post=self.post, data=data, version=0, window="test")
        self.client.force_login(make_staff("view_post"))
        response = self.client.get(self.path)
        self.assertContains(response, "<h1>Half written</h1>")
        self.assertContains(response, "Ask the supplier")
        self.assertContains(response, "Draft. Only signed-in staff can see this page.")
        self.assertContains(response, 'content="noindex"')
        self.assertNotContains(response, 'id="story"')
        self.assertNotContains(response, "story_viewed")
        self.assertIn("no-store", response["Cache-Control"])
        self.assertEqual(response["X-Frame-Options"], "SAMEORIGIN")
        self.post.refresh_from_db()
        self.assertEqual(self.post.standfirst, "")

    def test_an_empty_draft_opens_too(self) -> None:
        self.client.force_login(make_staff("view_post"))
        self.assertEqual(self.client.get(self.path).status_code, 200)

    def test_a_text_of_a_topic_that_is_gone_can_be_read(self) -> None:
        data = story_data("Half written", topic=999)
        save_draft(post=self.post, data=data, version=0, window="test")
        self.client.force_login(make_staff("view_post"))
        self.assertContains(self.client.get(self.path), "<h1>Half written</h1>")

    def test_a_public_story_shows_its_waiting_changes(self) -> None:
        post = make_story("Public")
        data = story_data("Public, but better", topic=post.topic_id)
        save_draft(post=post, data=data, version=post.version, window="test")
        self.client.force_login(make_staff("view_post"))
        response = self.client.get(reverse("blog:preview", args=[post.pk]))
        self.assertContains(response, "<h1>Public, but better</h1>")
        self.assertContains(response, "Preview. Readers see the version of")
        readers = self.client.get(reverse("blog:post", args=[post.slug]))
        self.assertContains(readers, "<h1>Public</h1>")

    def test_a_preview_leads_to_the_pages_that_its_own_text_names(self) -> None:
        owls, foxes = (
            make_collection(name, stock_count=2) for name in ("Owls", "Foxes")
        )
        words = paragraph(link("owls", "collection", owls.pk))
        post = make_story("Animals", words)
        data = get_working_copy(post=post)
        body = {
            "type": "doc",
            "content": [paragraph(link("f", "collection", foxes.pk))],
        }
        self.client.force_login(make_staff("view_post"))
        path = reverse("blog:preview", args=[post.pk])
        self.assertContains(self.client.get(path), "Owls: 2 in stock")
        save_draft(
            post=post, data={**data, "body": body}, version=post.version, window="test"
        )
        response = self.client.get(path)
        self.assertContains(response, "Foxes: 2 in stock")
        self.assertContains(response, "See more in the shop")
        self.assertNotContains(response, "Owls: 2 in stock")

    def test_an_older_version_can_be_read(self) -> None:
        post = make_story("Public")
        self.client.force_login(make_staff("view_post"))
        path = reverse("blog:preview", args=[post.pk])
        version = post.versions.get()
        response = self.client.get(f"{path}?version={version.pk}")
        self.assertContains(response, "<h1>Public</h1>")
        self.assertEqual(self.client.get(f"{path}?version=999").status_code, 404)

    def test_a_story_that_waits_names_its_day(self) -> None:
        post = date_story(make_story("Next week"), days_ago=-7)
        self.client.force_login(make_staff("view_post"))
        response = self.client.get(reverse("blog:post", args=[post.slug]), follow=True)
        assert post.published_at is not None
        day = read_clock(moment=post.published_at)
        self.assertContains(response, f"Goes public on {day.day} {day:%B %Y, %H:%M}")


@page_settings
class HowWeWriteTests(TestCase):
    def test_the_page_says_who_writes_and_how_ai_is_used(self) -> None:
        make_story("Newest")
        response = self.client.get(reverse("blog:how"))
        self.assertContains(response, "drafted with an AI tool")
        self.assertContains(response, "Affluent-AA")
        self.assertContains(response, f"{reverse('shop:contact')}?subject=story")
        self.assertEqual(titles(response), ["Newest"])


@page_settings
class FeedAndSitemapTests(TestCase):
    def feed(self, path: str) -> ET.Element:
        response = self.client.get(path)
        self.assertEqual(response.status_code, 200)
        channel = ET.fromstring(response.content).find("channel")
        assert channel is not None
        return channel

    def test_the_feed_holds_the_public_stories_with_their_upright_picture(self) -> None:
        post = make_story("Public & new")
        date_story(make_story("Next week"), days_ago=-7)
        upright = SharePicture.objects.create(
            post=post,
            shape=SharePicture.Shape.UPRIGHT,
            image=ContentFile(png(size=(10, 15)), "upright.png"),
        )
        (item,) = self.feed(reverse("blog:feed")).findall("item")
        self.assertEqual(item.findtext("title"), "Public & new")
        self.assertEqual(item.findtext("category"), "Meaning")
        self.assertTrue(item.findtext("link", "").endswith(f"/blog/{post.slug}/"))
        enclosure = item.find("enclosure")
        assert enclosure is not None
        self.assertEqual(enclosure.get("length"), str(upright.image.size))
        self.assertEqual(enclosure.get("type"), "image/jpeg")

    def test_a_topic_has_a_feed_of_its_own(self) -> None:
        make_story("Wax", topic=make_topic("Care"))
        make_story("Price", topic=make_topic("Buying"))
        make_topic("Making")
        channel = self.feed(reverse("blog:topic_feed", args=["care"]))
        self.assertEqual(
            [item.findtext("title") for item in channel.findall("item")], ["Wax"]
        )
        response = self.client.get(reverse("blog:topic_feed", args=["making"]))
        self.assertEqual(response.status_code, 404)

    def test_the_feed_of_a_renamed_topic_leads_to_the_present_one(self) -> None:
        topic = make_topic("Looking after")
        make_story("Wax", topic=topic)
        JournalRedirect.objects.create(old_slug="care", topic=topic)
        response = self.client.get(reverse("blog:topic_feed", args=["care"]))
        path = reverse("blog:topic_feed", args=[topic.slug])
        self.assertRedirects(response, path, status_code=301)
        response = self.client.get(reverse("blog:topic_feed", args=["nothing"]))
        self.assertEqual(response.status_code, 404)

    def test_a_missing_file_leaves_the_story_in_the_feed(self) -> None:
        post = make_story("Wax")
        SharePicture.objects.create(
            post=post, shape="upright", image="gone.jpg", width=10, height=15
        )
        (item,) = self.feed(reverse("blog:feed")).findall("item")
        self.assertEqual(item.findtext("title"), "Wax")
        self.assertIsNone(item.find("enclosure"))

    def test_a_hidden_letter_does_not_break_a_feed(self) -> None:
        post = start_story()
        data = story_data("Wa\x0bx", topic=make_topic().pk)
        save_draft(post=post, data=data, version=0, window="test")
        publish_story(post=post, version=1)
        (item,) = self.feed(reverse("blog:feed")).findall("item")
        self.assertEqual(item.findtext("title"), "Wax")
        Post.objects.update(title="Wa\x02x", standfirst="Thin.\ufffe")
        Topic.objects.update(name="Ca\x0bre", search_description="Rain\x0b and frost.")
        (item,) = self.feed(reverse("blog:feed")).findall("item")
        self.assertEqual(item.findtext("title"), "Wax")
        self.assertEqual(item.findtext("description"), "Thin.")
        self.assertEqual(item.findtext("category"), "Care")
        (topic,) = Topic.objects.all()
        channel = self.feed(reverse("blog:topic_feed", args=[topic.slug]))
        self.assertEqual(channel.findtext("title"), "Care · The Journal · sculpturesly")
        self.assertEqual(channel.findtext("description"), "Rain and frost.")

    def test_the_feed_shows_no_picture_of_a_piece_marked_as_adult(self) -> None:
        dancer = make_piece("Dancer")
        post = make_story("Dancers", opening="piece", piece=dancer.pk)
        SharePicture.objects.create(
            post=post,
            shape="upright",
            image=ContentFile(png(size=(10, 15)), "upright.png"),
        )
        path = reverse("blog:feed")
        self.assertIsNotNone(self.feed(path).find("item/enclosure"))
        Product.objects.filter(pk=dancer.pk).update(is_adult=True)
        self.assertIsNone(self.feed(path).find("item/enclosure"))
        response = self.client.get(reverse("blog:post", args=[post.slug]))
        self.assertNotContains(response, "upright")

    def test_the_sitemap_lists_public_stories_and_grown_topics(self) -> None:
        for number in range(5):
            make_story(f"Care {number}", topic=make_topic("Care"))
        make_story("Price", topic=make_topic("Buying"))
        waiting = date_story(make_story("Next week"), days_ago=-7)
        response = self.client.get("/sitemap.xml")
        self.assertContains(response, "/blog/price/")
        self.assertContains(response, "/blog/topic/care/")
        self.assertNotContains(response, "/blog/topic/buying/")
        self.assertNotContains(response, waiting.slug)


class WritingCase(TestCase):
    """Somebody who may do everything with stories, and a few things to write about."""

    @classmethod
    def setUpTestData(cls) -> None:
        cls.writer = make_person("writer", "view", "add", "change", "delete")
        cls.topic = make_topic()
        keep_in_stock()
        cls.materials = make_filter("Material", "Bronze", "Resin")
        cls.justice = make_piece(
            "Lady Justice", cls.materials["bronze"], price=704, size_cm=75
        )
        cls.page = make_collection("Bronze", [cls.materials["bronze"]], stock_count=1)

    def setUp(self) -> None:
        cache.clear()
        self.client.force_login(self.writer)

    def ask(self, address: str, /, **values: Any) -> Any:
        """Send values as the browser does, and return the answer."""
        return self.client.post(address, values, content_type="application/json")

    def start(
        self, title: str = "Wax twice a year", *blocks: Node, **values: Any
    ) -> Post:
        """Return a draft in which something is written already."""
        return start_story(
            **story_data(title, *blocks, **{"topic": self.topic.pk, **values})
        )

    def state(self, post: Post) -> dict[str, Any]:
        return self.client.get(reverse("blog:write", args=[post.pk])).json()

    def save(self, post: Post, data: dict[str, Any], **values: Any) -> Any:
        """Save a working copy from the window that has the newest version."""
        post.refresh_from_db()
        sent = {"version": post.version, "window": WINDOW, "data": data, **values}
        return self.ask(reverse("blog:write", args=[post.pk]), **sent)

    def act(self, post: Post, action: str, **values: Any) -> Any:
        """Press a button of the writing screen in the window that saved last."""
        post.refresh_from_db()
        sent = {"version": post.version, "window": WINDOW, **values}
        return self.ask(reverse("blog:write_act", args=[post.pk, action]), **sent)

    def refuses(self, response: Any, status: int, error: str) -> Any:
        """Check that an answer is a refusal of the contract, and return its body."""
        self.assertEqual(response.status_code, status, response.content)
        self.assertEqual(response.headers["Content-Type"], "application/json")
        body = response.json()
        self.assertEqual(body["error"], error)
        return body


class RightsTests(WritingCase):
    """Who gets an answer, and what everybody else gets."""

    def addresses(self) -> list[tuple[str, str, str]]:
        """Return every address with its method and the right that it asks for."""
        post = self.start()
        photo = make_photo()
        write = reverse("blog:write", args=[post.pk])
        actions = ["publish", "undo", "offline", "discard", "restore", "aside"]
        return [
            ("get", write, "view"),
            ("post", write, "change"),
            *(
                ("post", f"{write}{action}/", "change")
                for action in [*actions, "confirm"]
            ),
            ("post", f"{write}delete/", "delete"),
            ("post", f"{write}undelete/", "delete"),
            ("get", SEARCH, "view"),
            ("post", ROW, "view"),
            ("post", CUTOUT, "view"),
            ("get", PHOTOS, "view"),
            ("post", PHOTOS, "change"),
            ("post", reverse("blog:write_photo", args=[photo.pk]), "change"),
            ("post", reverse("blog:write_turn", args=[photo.pk]), "change"),
        ]

    def test_only_staff_with_the_right_get_an_answer(self) -> None:
        people = {
            "nobody": None,
            "a customer": make_person("buyer", "view", "change", is_staff=False),
            "staff without a right": make_person("packer"),
            "somebody who left": make_person("gone", "view", is_active=False),
        }
        for name, person in people.items():
            client = Client()
            if person is not None:
                client.force_login(person)
            for method, address, _ in self.addresses():
                with self.subTest(person=name, address=address, method=method):
                    response = getattr(client, method)(address)
                    body = self.refuses(response, 403, "signed_out")
                    self.assertEqual(body, {"error": "signed_out"})
                    self.assertEqual(response.headers["Cache-Control"], "no-store")

    def test_each_address_asks_for_its_own_right(self) -> None:
        others = {
            "view": ("add", "delete"),
            "change": ("view", "add", "delete"),
            "delete": ("view", "add", "change"),
        }
        people = {
            right: (
                make_person(f"no-{right}", *others[right]),
                make_person(right, right),
            )
            for right in others
        }
        for method, address, right in self.addresses():
            for person, is_let_in in zip(people[right], (False, True), strict=True):
                with self.subTest(address=address, right=right, is_let_in=is_let_in):
                    client = Client()
                    client.force_login(person)
                    response = getattr(client, method)(address)
                    self.assertEqual(response.status_code != 403, is_let_in)

    def test_who_may_change_stories_may_see_them(self) -> None:
        self.client.force_login(make_person("editor", "change"))
        for method, address, right in self.addresses():
            if right == "view":
                with self.subTest(address=address):
                    response = getattr(self.client, method)(address)
                    self.assertNotEqual(response.status_code, 403)

    def test_a_wrong_method_is_not_answered(self) -> None:
        for method, address, _ in self.addresses():
            with self.subTest(address=address, method=method):
                response = self.client.put(address)
                self.assertEqual(response.status_code, 405)
                self.assertEqual(response.headers["Cache-Control"], "no-store")
        self.assertEqual(self.client.get(ROW).status_code, 405)
        self.assertEqual(self.client.post(SEARCH).status_code, 405)

    @page_settings
    def test_a_missing_token_stays_the_answer_of_django(self) -> None:
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.writer)
        post = self.start()
        address = reverse("blog:write", args=[post.pk])
        refused = client.post(address, "{}", content_type="application/json")
        self.assertEqual(refused.status_code, 403)
        self.assertNotIn("json", refused.headers["Content-Type"])
        token = client.get(address).json()["csrf"]
        sent = json.dumps({"version": 0, "window": WINDOW, "data": story_data("Wax")})
        response = client.post(
            address,
            sent,
            content_type="application/json",
            headers={"X-CSRFToken": token},
        )
        self.assertEqual(response.status_code, 200)

    def test_what_does_not_exist_is_not_found(self) -> None:
        photo = reverse("blog:write_photo", args=[NOWHERE])
        write = reverse("blog:write", args=[NOWHERE])
        for method, address in [
            ("get", write),
            ("post", write),
            ("post", f"{write}publish/"),
            ("post", photo),
            ("post", f"{photo}turn/"),
            ("get", f"{PHOTOS}?piece={NOWHERE}"),
            ("get", f"{PHOTOS}?piece=heron"),
            ("get", f"{PHOTOS}?piece=99999999999999999999"),
        ]:
            with self.subTest(address=address):
                response = getattr(self.client, method)(address)
                self.assertEqual(
                    self.refuses(response, 404, "not_found"), {"error": "not_found"}
                )
        post = self.start()
        self.refuses(self.act(post, "frame"), 404, "not_found")
        self.refuses(self.ask(CUTOUT, piece=NOWHERE, cut="usual"), 404, "not_found")
        self.refuses(self.ask(PHOTOS, product_image=NOWHERE), 404, "not_found")


class StateTests(WritingCase):
    """What the writing screen opens with."""

    def test_a_new_story_opens_empty(self) -> None:
        post = start_story()
        state = self.state(post)
        self.assertEqual((state["id"], state["version"]), (post.pk, 0))
        self.assertEqual(state["data"]["title"], "")
        self.assertEqual(state["state"]["kind"], "draft")
        self.assertEqual(state["state"]["path"], "")
        self.assertFalse(state["state"]["can_undo"])
        self.assertEqual(state["cards"], {})
        self.assertEqual(state["review"]["address"], "")
        self.assertEqual(
            {problem["code"] for problem in state["review"]["problems"]},
            {"no_title", "no_answer", "no_text", "no_topic"},
        )
        self.assertEqual([topic["name"] for topic in state["topics"]], ["Meaning"])
        self.assertEqual(
            [row["name"] for row in state["materials"]], ["Bronze", "Resin"]
        )

    @page_settings
    def test_opening_a_story_changes_nothing(self) -> None:
        post = make_story("Wax", paragraph(link("Bronze", "collection", self.page.pk)))
        before = Post.objects.values().get(pk=post.pk)
        for _ in range(2):
            self.state(post)
            self.client.get(reverse("admin:content_post_change", args=[post.pk]))
        self.assertEqual(Post.objects.values().get(pk=post.pk), before)
        self.assertFalse(PostDraft.objects.exists())
        self.assertEqual(PostVersion.objects.count(), 1)

    def test_the_state_says_who_sees_a_story(self) -> None:
        post = self.start()
        kinds = [self.state(post)["state"]["kind"]]
        later = timezone.now() + timedelta(days=9)
        post = publish_story(post=post, version=0, publish_at=later)
        waiting = self.state(post)["state"]
        self.assertTrue(waiting["can_undo"])
        self.assertIsNone(waiting["public_version_at"])
        self.assertEqual(waiting["path"], "/blog/wax-twice-a-year/")
        kinds.append(waiting["kind"])
        Post.objects.filter(pk=post.pk).update(published_at=timezone.now())
        PostVersion.objects.update(published_at=timezone.now() - timedelta(hours=2))
        public = self.state(post)["state"]
        self.assertFalse(public["can_undo"])
        kinds.append(public["kind"])
        post = put_offline(post)
        offline = self.state(post)["state"]
        self.assertFalse(offline["has_changes"])
        kinds.append(offline["kind"])
        put_away(post)
        kinds.append(self.state(post)["state"]["kind"])
        self.assertEqual(kinds, ["draft", "scheduled", "public", "offline", "deleted"])

    def test_everything_that_a_story_names_has_a_card(self) -> None:
        category = make_category("Garden", stock_count=7)
        other = make_story("How a bronze is cast")
        photo = make_photo(product=self.justice, origin="supplier")
        hidden = make_piece("Heron", size_cm=40)
        Product.objects.filter(pk=hidden.pk).update(is_published=False)
        closed = make_collection("Owls", is_published=False)
        sold = make_piece("Owl", size_cm=20)
        sell_out(sold)
        words = paragraph(
            link("she", "piece", self.justice.pk),
            link("bronze", "collection", self.page.pk),
            link("garden", "category", category.pk),
            link("cast", "story", other.pk),
            link("heron", "piece", hidden.pk),
            link("owls", "collection", closed.pk),
            link("an owl", "piece", sold.pk),
            link("nothing", "piece", NOWHERE),
            link("nobody", "story", NOWHERE),
        )
        post = self.start("Justice", words, show(photo))
        cards = self.state(post)["cards"]
        self.assertEqual(
            {key: card["state"] for key, card in cards.items() if key[:5] != "photo"},
            {
                f"piece:{self.justice.pk}": "",
                f"collection:{self.page.pk}": "",
                f"category:{category.pk}": "",
                f"story:{other.pk}": "",
                f"piece:{hidden.pk}": "gone",
                f"collection:{closed.pk}": "closed",
                f"piece:{sold.pk}": "sold_out",
                f"piece:{NOWHERE}": "gone",
                f"story:{NOWHERE}": "gone",
            },
        )
        card = cards[f"piece:{self.justice.pk}"]
        self.assertEqual(card["line"], "lady-justice · Bronze, 75 cm, 704.00 EUR")
        self.assertEqual((card["material"], card["height"]), ("Bronze", 75))
        self.assertEqual(cards[f"category:{category.pk}"]["line"], "7 in stock")
        self.assertEqual(cards[f"photo:{photo.pk}"]["product_name"], "Lady Justice")
        self.assertEqual(
            cards[f"photo:{photo.pk}"]["credit"], "Lady Justice, bronze, 75 cm."
        )

    def test_a_draft_and_a_waiting_story_are_told_from_a_public_one(self) -> None:
        draft = self.start("Resin")
        later = timezone.now() + timedelta(days=20)
        waiting = publish_story(post=self.start("Marble"), version=0, publish_at=later)
        Post.objects.filter(pk=waiting.pk).update(
            published_at=later.replace(2099, 1, 14, 12)
        )
        words = paragraph(
            link("resin", "story", draft.pk), link("marble", "story", waiting.pk)
        )
        post = self.start("Justice", words)
        state = self.state(post)
        lines = {
            card["name"]: (card["state"], card["line"], card["url"])
            for card in state["cards"].values()
        }
        self.assertEqual(
            lines,
            {
                "Resin": ("draft", "Draft", ""),
                "Marble": ("draft", "Goes public on 14 January 2099", ""),
            },
        )
        self.assertEqual([row["id"] for row in state["scheduled"]], [waiting.pk])
        self.assertEqual(self.state(waiting)["scheduled"], [])

    def test_the_review_says_what_the_story_will_be(self) -> None:
        make_pieces(3, "Heron", self.materials["bronze"])
        words = paragraph(link("Bronze", "collection", self.page.pk), " rings.")
        facts = [fact("Bronze rings", "2026-12-01"), fact("Resin is dull")]
        post = self.start("Bronze or resin?", words, facts=facts)
        review = self.state(post)["review"]
        self.assertEqual(review["address"], "bronze-or-resin")
        self.assertEqual(review["reach"], 0)
        self.assertEqual(
            review["pages"],
            [
                {
                    "kind": "collection",
                    "id": self.page.pk,
                    "is_about": True,
                    "is_on_pieces": False,
                    "is_linked": True,
                }
            ],
        )
        self.assertEqual(
            [(row["is_checked"], row["is_in_text"]) for row in review["facts"]],
            [(True, True), (False, False)],
        )
        self.assertEqual(review["problems"][0]["code"], "open_facts")
        self.assertEqual((review["words"], review["minutes"]), (8, 1))
        self.assertEqual(review["line"], "Bronze or resin? in one line.")

    def test_the_reach_is_the_number_of_pieces_that_can_show_the_story(self) -> None:
        make_pieces(3, "Heron", self.materials["bronze"])
        owl = make_piece("Owl", self.materials["resin"])
        resin = make_collection("Resin", [self.materials["resin"]])
        bronze = link("Bronze", "collection", self.page.pk)
        words = paragraph(bronze, link("resin", "collection", resin.pk))
        named = paragraph(bronze, link("an owl", "piece", owl.pk))
        ticked, mentioned = (
            [{**row, "is_on_pieces": is_on_pieces, "is_about": is_about}]
            for row in ({"kind": "collection", "id": self.page.pk},)
            for is_on_pieces, is_about in ((True, True), (False, True))
        )
        beside = {"opening": "piece", "piece": owl.pk}
        asked = {"fact": "material", "question": "Is it hollow?"}
        for body, values, reach in (
            (words, {**asked, "pages": ticked}, 4),
            (named, {**asked, "pages": ticked}, 5),
            (named, asked, 1),
            (words, {**asked, **beside}, 1),
            (words, {**asked, "pages": mentioned}, 0),
            (named, {**asked, "question": " ", "pages": ticked}, 0),
            (named, {**asked, "fact": "", "pages": ticked}, 0),
        ):
            with self.subTest(values=values, reach=reach):
                post = self.start("Hollow", body, **values)
                self.assertEqual(self.state(post)["review"]["reach"], reach)
                publish_story(post=post, version=post.version)
                pieces = list_products()
                shown = [bool(list_piece_stories(product=row)) for row in pieces]
                self.assertEqual(sum(shown), reach)
                put_offline(post)

    def test_a_title_without_latin_letters_gives_no_address(self) -> None:
        post = self.start("Бронза")
        self.assertEqual(self.state(post)["review"]["address"], "")

    def test_the_public_stories_that_link_here_are_counted(self) -> None:
        post = make_story("Wax")
        make_story("One", paragraph(link("wax", "story", post.pk)))
        if not Product.objects.filter(pk=post.pk).exists():
            make_piece("Heron", pk=post.pk)
        make_story("Two", paragraph(link("a heron", "piece", post.pk)))
        self.start("Three", paragraph(link("wax", "story", post.pk)))
        hidden = make_story("Four", paragraph(link("wax", "story", post.pk)))
        put_offline(hidden)
        self.assertEqual(self.state(post)["linked_from"], 1)

    def test_open_reasons_and_old_versions_are_listed(self) -> None:
        post = make_story("Wax")
        report_mistake(post=post)
        PostIssue.objects.create(
            post=post, kind="link", text="Settled.", settled_at=timezone.now()
        )
        state = self.state(post)
        self.assertEqual([issue["kind"] for issue in state["issues"]], ["report"])
        [version] = state["versions"]
        self.assertTrue(version["is_public_now"])
        put_offline(post)
        [version] = self.state(post)["versions"]
        self.assertFalse(version["is_public_now"])


class SaveTests(WritingCase):
    """What happens to the words."""

    def test_a_save_keeps_the_words_and_answers_what_is_missing(self) -> None:
        post = start_story()
        words = paragraph(link("Bronze", "collection", self.page.pk))
        response = self.save(post, story_data("Wax", words))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        answer = response.json()
        self.assertEqual(answer["version"], 1)
        draft = PostDraft.objects.get(post=post)
        self.assertEqual(draft.data["title"], "Wax")
        self.assertEqual(
            answer["saved_at"], DjangoJSONEncoder().default(draft.saved_at)
        )
        codes = [problem["code"] for problem in answer["review"]["problems"]]
        self.assertEqual(codes, ["no_topic"])
        self.assertEqual(list(answer["cards"]), [f"collection:{self.page.pk}"])
        self.assertEqual(answer["state"]["kind"], "draft")

    def test_readers_keep_their_text_while_a_public_story_is_written(self) -> None:
        post = make_story("Wax", paragraph("Twice a year."))
        data = self.state(post)["data"]
        answer = self.save(post, {**data, "title": "Wax, corrected"}).json()
        self.assertEqual(answer["state"]["kind"], "public")
        self.assertTrue(answer["state"]["has_changes"])
        post.refresh_from_db()
        self.assertEqual(post.title, "Wax")
        self.assertEqual(self.state(post)["data"]["title"], "Wax, corrected")

    def test_the_second_window_is_told_and_nothing_is_lost(self) -> None:
        post = self.start("Mine")
        address = reverse("blog:write", args=[post.pk])
        mine, theirs = story_data("Mine, longer"), story_data("Theirs")
        first = self.ask(address, version=0, window="a", data=mine)
        self.assertEqual(first.status_code, 200)
        refused = self.ask(address, version=0, window="b", data=theirs)
        body = self.refuses(refused, 409, "story_changed_elsewhere")
        self.assertEqual(body["text"], "This story was changed in another window.")
        self.assertEqual(PostDraft.objects.get(post=post).data["title"], "Mine, longer")
        again = self.ask(address, version=0, window="a", data=mine)
        self.assertEqual(again.json()["version"], 2)
        chosen = self.ask(address, version=0, window="b", data=theirs, is_chosen=True)
        self.assertEqual(chosen.status_code, 200)
        self.assertEqual(PostDraft.objects.get(post=post).data["title"], "Theirs")
        self.assertEqual(post.versions.get().data["title"], "Mine, longer")

    def test_a_window_with_an_old_version_cannot_act_either(self) -> None:
        post = self.start()
        address = reverse("blog:write", args=[post.pk])
        self.ask(address, version=0, window="a", data=story_data("Wax"))
        for action in ("publish", "discard", "undo", "restore"):
            old = PostVersion.objects.create(post=post, data=story_data("Old"))
            with self.subTest(action=action):
                response = self.ask(
                    f"{address}{action}/", version=0, window="b", version_id=old.pk
                )
                self.refuses(response, 409, "story_changed_elsewhere")

    def test_a_text_in_another_form_is_refused_with_its_reason(self) -> None:
        post = self.start("Kept")
        good = story_data("Wax")
        broken: dict[str, dict[str, Any]] = {
            "fields are missing": {"title": "Wax"},
            "half an emoji": good | {"title": "Wax \ud83d"},
            "too long": good | {"title": "x" * 121},
            "a name for an id": good | {"topic": "care"},
            "no parts": good | {"body": {"type": "doc", "content": []}},
            "a strange part": good | {"body": {"type": "script"}},
        }
        for reason, data in broken.items():
            with self.subTest(reason=reason):
                body = self.refuses(self.save(post, data), 409, "broken_story")
                self.assertIn("not in the form of a story", body["text"])
        self.assertEqual(PostDraft.objects.get(post=post).data["title"], "Kept")

    def test_what_cannot_be_read_is_refused(self) -> None:
        post = self.start("Kept")
        address = reverse("blog:write", args=[post.pk])
        good = {"version": 0, "window": "a", "data": story_data("Wax")}
        for change in (
            {"version": None},
            {"version": "0"},
            {"version": True},
            {"version": -1},
            {"version": 2**70},
            {"window": ""},
            {"window": "a" * 41},
            {"window": 7},
            {"window": "a\x00"},
            {"data": None},
            {"data": []},
            {"is_chosen": "yes"},
        ):
            with self.subTest(change=str(change)[:40]):
                self.refuses(self.ask(address, **good | change), 400, "bad_request")
        for body in ("", "{", "[]", "null", '"a"', "[" * 100_000, b"\xff\xfe"):
            with self.subTest(body=body[:4]):
                response = self.client.post(
                    address, body, content_type="application/json"
                )
                self.refuses(response, 400, "bad_request")
        self.assertEqual(PostDraft.objects.get(post=post).data["title"], "Kept")

    @override_settings(DATA_UPLOAD_MAX_MEMORY_SIZE=100)
    def test_far_too_long_a_text_is_refused_in_json(self) -> None:
        post = self.start("Kept")
        self.refuses(self.save(post, story_data("Wax")), 400, "bad_request")

    def test_every_save_renews_the_sign_in(self) -> None:
        post = self.start()
        soon = timezone.now() + timedelta(minutes=5)
        Session.objects.update(expire_date=soon)
        self.state(post)
        self.assertEqual(Session.objects.get().expire_date, soon)
        self.save(post, story_data("Wax"))
        self.assertGreater(Session.objects.get().expire_date, soon + timedelta(days=1))

    def test_words_are_kept_even_when_the_story_was_deleted_meanwhile(self) -> None:
        post = self.start("Wax")
        shown = post.version
        put_away(post)
        answer = self.save(post, story_data("Wax, longer"), version=shown).json()
        self.assertEqual(answer["state"]["kind"], "deleted")
        self.assertEqual(self.state(post)["data"]["title"], "Wax, longer")


class ActionTests(WritingCase):
    """Publishing and everything around it."""

    def test_publishing_names_everything_that_is_missing_at_once(self) -> None:
        unknown = make_photo(origin="", name="wax.jpg")
        museum = make_photo(origin="museum", name="diana.jpg")
        blocks = [
            {"type": "heading", "attrs": {"level": 2}},
            paragraph(link("a heron", "piece", NOWHERE)),
            show(unknown, museum, None, alt=""),
            fill_row(),
            {"type": "gap", "attrs": {"kind": "piece", "text": "The shop has no A1."}},
        ]
        taken = make_story("Taken")
        post = self.start(
            "Wax",
            *blocks,
            topic=None,
            opening="piece",
            slug=taken.slug,
            facts=[fact("It rings"), fact("It is dull")],
        )
        data = PostDraft.objects.get(post=post).data
        self.save(post, {**data, "title": "", "standfirst": " "})
        response = self.act(post, "publish", publish_at=None, update_note="")
        body = self.refuses(response, 409, "story_not_ready")
        self.assertEqual(body["text"], "The story is not ready for readers.")
        found = [
            (problem["code"], problem["field"], problem["block"], problem["item"])
            for problem in body["problems"]
        ]
        self.assertCountEqual(
            found,
            [
                ("no_title", "title", None, None),
                ("no_answer", "standfirst", None, None),
                ("no_topic", "topic", None, None),
                ("no_piece", "piece", None, None),
                ("no_description", "body", 2, 0),
                ("no_origin", "body", 2, 0),
                ("no_description", "body", 2, 1),
                ("no_credit", "body", 2, 1),
                ("no_photo", "body", 2, 2),
                ("empty_heading", "body", 0, None),
                ("dead_link", "body", 1, None),
                ("empty_row", "body", 3, None),
                ("gaps", "body", 4, None),
                ("address_taken", "slug", None, None),
                ("open_facts", "facts", None, 0),
            ],
        )
        self.assertTrue(all(problem["text"] for problem in body["problems"]))
        self.assertEqual(self.state(post)["state"]["kind"], "draft")

    def test_a_story_goes_public_and_comes_back_within_the_hour(self) -> None:
        post = self.start("Wax twice a year")
        state = self.act(post, "publish", publish_at=None, update_note="").json()
        self.assertEqual(state["state"]["kind"], "public")
        self.assertEqual(state["state"]["path"], "/blog/wax-twice-a-year/")
        self.assertTrue(state["state"]["can_undo"])
        self.assertIn("csrf", state)
        state = self.act(post, "undo").json()
        self.assertEqual(state["state"]["kind"], "draft")
        self.assertEqual(state["data"]["title"], "Wax twice a year")
        self.refuses(self.act(post, "undo"), 409, "nothing_to_undo")

    def test_a_story_goes_public_on_a_day(self) -> None:
        post = self.start()
        moment = "2027-01-14T07:00:00.000Z"
        with patch(
            "django.utils.timezone.now",
            return_value=parse_datetime("2026-12-25T00:00Z"),
        ):
            state = self.act(post, "publish", publish_at=moment).json()
            self.assertEqual(state["state"]["kind"], "scheduled")
            self.assertEqual(state["state"]["published_at"], "2027-01-14T07:00:00Z")
            old = self.act(post, "publish", publish_at="2026-12-24T07:00:00Z")
            body = self.refuses(old, 409, "publish_time_passed")
        self.assertEqual(
            body["text"], "This time has passed. Choose a later one, or “Now”."
        )

    def test_a_moment_without_its_offset_is_refused(self) -> None:
        post = self.start()
        for moment in ("2027-01-14T07:00:00", "2027-01-14", "soon", 5, "2027-13-01"):
            with self.subTest(moment=moment):
                response = self.act(post, "publish", publish_at=moment)
                self.refuses(response, 400, "bad_request")

    def test_a_note_for_readers_gives_a_second_date(self) -> None:
        post = make_story("Wax")
        self.save(post, story_data("Wax", paragraph("New."), topic=self.topic.pk))
        state = self.act(post, "publish", update_note=" We tried it. ").json()["state"]
        self.assertEqual(state["update_note"], "We tried it.")
        self.assertIsNotNone(state["updated_at"])
        self.assertFalse(state["has_changes"])
        self.refuses(
            self.act(post, "publish", update_note="x" * 201), 400, "bad_request"
        )

    def test_a_story_goes_offline_with_and_without_one_in_its_place(self) -> None:
        post, other = make_story("Wax"), make_story("Wax, new")
        state = self.act(post, "offline", replaced_by=other.pk).json()["state"]
        self.assertEqual(state["kind"], "offline")
        post.refresh_from_db()
        self.assertEqual(post.replaced_by, other)
        self.refuses(self.act(post, "offline"), 409, "story_not_public")
        self.act(other, "offline", replaced_by=None)
        other.refresh_from_db()
        self.assertIsNone(other.replaced_by)
        third = make_story("Wax, third")
        missing = self.act(third, "offline", replaced_by=NOWHERE)
        self.refuses(missing, 404, "not_found")
        wrong = self.act(third, "offline", replaced_by="wax")
        self.refuses(wrong, 400, "bad_request")

    def test_changes_are_dropped_and_an_old_version_comes_back(self) -> None:
        post = make_story("Wax")
        data = self.state(post)["data"]
        self.save(post, {**data, "title": "Wax, changed"})
        state = self.act(post, "discard").json()
        self.assertEqual(state["data"]["title"], "Wax")
        self.assertFalse(state["state"]["has_changes"])
        kept = next(row for row in state["versions"] if not row["published_at"])
        state = self.act(post, "restore", version_id=kept["id"]).json()
        self.assertEqual(state["data"]["title"], "Wax, changed")
        strange = make_story("Other").versions.get()
        response = self.act(post, "restore", version_id=strange.pk)
        self.refuses(response, 404, "not_found")

    def test_a_text_that_was_not_chosen_is_kept(self) -> None:
        post = self.start("Wax")
        state = self.act(post, "aside", data=story_data("The other one")).json()
        [version] = state["versions"]
        self.assertIsNone(version["published_at"])
        self.assertEqual(state["data"]["title"], "Wax")
        self.refuses(self.act(post, "aside"), 400, "bad_request")
        self.refuses(self.act(post, "aside", data={}), 409, "broken_story")

    def test_a_draft_is_deleted_and_comes_back(self) -> None:
        post = self.start("Wax")
        state = self.act(post, "delete").json()["state"]
        self.assertEqual(state["kind"], "deleted")
        self.assertIsNotNone(state["deleted_at"])
        self.refuses(self.act(post, "publish"), 409, "story_changed_elsewhere")
        state = self.act(post, "undelete").json()
        self.assertEqual(state["state"]["kind"], "draft")
        self.assertEqual(state["data"]["title"], "Wax")
        public = make_story("Public")
        body = self.refuses(self.act(public, "delete"), 409, "story_is_public")
        self.assertEqual(
            body["text"], "Readers can see this story. Take it offline first."
        )

    def test_no_action_comes_from_a_window_that_is_behind(self) -> None:
        public, draft = make_story("Public"), self.start("Draft")
        gone = put_away(self.start("Gone"))
        old = {post.pk: post.version for post in (public, draft, gone)}
        for post in (public, draft, gone):
            self.save(post, story_data("From the other window", topic=self.topic.pk))
        for post, actions in (
            (public, ("publish", "undo", "offline", "discard", "restore", "confirm")),
            (draft, ("publish", "delete")),
            (gone, ("undelete",)),
        ):
            before = self.state(post)["state"]
            for action in actions:
                with self.subTest(post=post.title, action=action):
                    more = {"version": old[post.pk]}
                    if action == "restore":
                        more["version_id"] = post.versions.get().pk
                    answer = self.act(post, action, **more)
                    self.refuses(answer, 409, "story_changed_elsewhere")
            state = self.state(post)
            self.assertEqual(state["state"], before)
            self.assertEqual(state["data"]["title"], "From the other window")

    def test_a_story_that_is_still_right_is_confirmed(self) -> None:
        post = make_story("Wax")
        report_mistake(post=post)
        self.assertEqual(self.act(post, "confirm").json()["issues"], [])
        self.refuses(self.act(self.start("New"), "confirm"), 409, "story_not_public")


class SearchTests(WritingCase):
    """What words can link to."""

    def search(self, query: str, **values: Any) -> Any:
        return self.client.get(SEARCH, {"q": query, **values}).json()

    def test_a_page_is_found_by_part_of_its_name(self) -> None:
        make_story("Bronze or resin?")
        found = self.search("bron")
        self.assertEqual(
            [group["kind"] for group in found["groups"]], ["page", "story"]
        )
        [card] = found["groups"][0]["cards"]
        self.assertEqual(
            (card["kind"], card["id"], card["name"], card["line"], card["count"]),
            ("collection", self.page.pk, "Bronze", "1 in stock", 1),
        )
        self.assertIn("/collection/bronze/", card["url"])
        [card] = found["groups"][1]["cards"]
        self.assertTrue(card["line"].startswith("Public since "))

    def test_pieces_of_one_name_are_told_apart(self) -> None:
        for number, size, price in ((1, 30, 90), (2, 60, 400)):
            make_piece(
                "Lady Justice",
                self.materials["resin"],
                slug=f"ts-100{number}",
                size_cm=size,
                price=price,
            )
        [group] = self.search("justice lady", kinds="piece")["groups"]
        self.assertEqual(group["count"], 3)
        self.assertCountEqual(
            [card["line"] for card in group["cards"]],
            [
                "lady-justice · Bronze, 75 cm, 704.00 EUR",
                "ts-1001 · Resin, 30 cm, 90.00 EUR",
                "ts-1002 · Resin, 60 cm, 400.00 EUR",
            ],
        )

    def test_a_piece_is_found_and_named_by_the_sku_of_any_variant(self) -> None:
        ProductVariant.objects.create(
            product=self.justice, sku="TBE-88-L", price=900, weight_grams=1
        )
        [group] = self.search("tbe-88", kinds="piece")["groups"]
        self.assertEqual(group["cards"][0]["sku"], "TBE-88-L")
        [group] = self.search("justice", kinds="piece")["groups"]
        self.assertEqual(group["cards"][0]["sku"], "lady-justice")

    def test_more_are_shown_when_asked(self) -> None:
        make_pieces(12, "Heron")
        [group] = self.search("heron", kinds="piece")["groups"]
        self.assertEqual((len(group["cards"]), group["count"]), (8, 12))
        [group] = self.search("heron", kinds="piece", limit=50)["groups"]
        self.assertEqual(len(group["cards"]), 12)
        [group] = self.search("heron", kinds="piece", limit=-3)["groups"]
        self.assertEqual(len(group["cards"]), 1)

    def test_a_story_is_no_target_for_itself(self) -> None:
        wax, other = make_story("Wax twice a year"), make_story("Wax or oil")
        [group] = self.search("wax", kinds="story", without=wax.pk)["groups"]
        self.assertEqual([card["id"] for card in group["cards"]], [other.pk])
        self.assertEqual(group["count"], 1)

    def test_nothing_is_found_without_an_error(self) -> None:
        nothing = {"groups": [], "hidden": ""}
        self.assertEqual(self.search("zebra"), nothing)
        self.assertEqual(self.search(""), nothing)
        self.assertEqual(self.search("zebra", kinds="page"), nothing)
        Product.objects.filter(pk=self.justice.pk).update(is_published=False)
        self.assertEqual(self.search("justice")["hidden"], "Lady Justice")

    def test_an_unknown_kind_is_refused(self) -> None:
        for kinds in ("photo", "page,photo", ""):
            response = self.client.get(SEARCH, {"q": "a", "kinds": kinds})
            self.refuses(response, 400, "bad_request")


class RowTests(WritingCase):
    """What a rule for a row of pieces finds."""

    def test_a_row_goes_by_its_rule(self) -> None:
        small = make_piece("Small", self.materials["bronze"], size_cm=20, price=80)
        resin = make_piece("Resin", self.materials["resin"], size_cm=20, price=20)
        rule = {"page": "collection", "page_id": self.page.pk, "count": 4}
        found = self.ask(ROW, **rule).json()
        self.assertEqual(found["total"], 2)
        self.assertCountEqual(
            [card["id"] for card in found["cards"]], [small.pk, self.justice.pk]
        )
        self.assertEqual(found["page"]["name"], "Bronze")
        found = self.ask(ROW, **rule, shown=[self.justice.pk]).json()
        self.assertEqual([card["id"] for card in found["cards"]], [small.pk])
        found = self.ask(ROW, **rule, height=30, price=100).json()
        self.assertEqual([card["id"] for card in found["cards"]], [small.pk])
        found = self.ask(ROW, **rule, material=self.materials["resin"].pk).json()
        self.assertEqual((found["total"], found["cards"]), (0, []))
        self.assertNotIn(resin.pk, [card["id"] for card in found["cards"]])

    def test_chosen_pieces_keep_their_order(self) -> None:
        heron = make_piece("Heron")
        found = self.ask(ROW, ids=[heron.pk, self.justice.pk]).json()
        self.assertEqual(
            [card["name"] for card in found["cards"]], ["Heron", "Lady Justice"]
        )
        self.assertIsNone(found["page"])

    def test_a_closed_page_fills_nothing(self) -> None:
        Collection.objects.filter(pk=self.page.pk).update(is_published=False)
        found = self.ask(ROW, page="collection", page_id=self.page.pk).json()
        self.assertEqual(found, {"total": 0, "cards": [], "page": None})

    def test_values_that_no_row_can_have_are_refused(self) -> None:
        for values in ({"count": 99}, {"page": "piece"}, {"price": 0}, {"size": 3}):
            with self.subTest(values=values):
                self.refuses(self.ask(ROW, **values), 409, "broken_story")
        for shown in ("all", [1, "2"], [0] * (MOST_IDS + 1)):
            with self.subTest(shown=str(shown)[:20]):
                self.refuses(self.ask(ROW, shown=shown), 400, "bad_request")


class CutoutTests(WritingCase):
    """A piece without the ground of its photo."""

    def test_a_cut_out_that_exists_is_answered_at_once(self) -> None:
        make_cutout(self.justice, top_share=0.3)
        with patch("blog.views.writing.cut_piece") as cut:
            body = self.ask(CUTOUT, piece=self.justice.pk, cut="usual").json()
        cut.assert_not_called()
        self.assertEqual(
            body["cutout"]["image"],
            {"src": "/media/cut.webp", "width": 500, "height": 1000},
        )
        self.assertEqual(
            (body["cutout"]["outline"], body["cutout"]["aspect"]),
            ("/media/outline.webp", 0.5),
        )

    def test_a_missing_one_is_made_for_whoever_may_change_stories(self) -> None:
        sent = {"piece": self.justice.pk, "cut": "open"}
        made = make_cutout(self.justice, cut="open")
        made.delete()
        with patch("blog.views.writing.cut_piece", return_value=made) as cut:
            self.assertIsNotNone(self.ask(CUTOUT, **sent).json()["cutout"])
            cut.assert_called_once_with(product=self.justice, cut="open")
            self.client.force_login(make_person("reader", "view"))
            self.assertIsNone(self.ask(CUTOUT, **sent).json()["cutout"])
            cut.assert_called_once()

    def test_a_piece_that_came_out_badly_is_known_as_rough(self) -> None:
        make_cutout(self.justice, is_rough=True)
        with patch("blog.views.writing.cut_piece") as cut:
            body = self.ask(CUTOUT, piece=self.justice.pk, cut="usual").json()
        cut.assert_not_called()
        self.assertTrue(body["cutout"]["is_rough"])
        card = self.ask(ROW, ids=[self.justice.pk]).json()["cards"][0]
        self.assertEqual(card["cutout"], body["cutout"])

    def test_the_photo_as_it_is_needs_none(self) -> None:
        with patch("blog.views.writing.cut_piece") as cut:
            body = self.ask(CUTOUT, piece=self.justice.pk, cut="photo").json()
        cut.assert_not_called()
        self.assertEqual(body, {"cutout": None})
        for values in ({"cut": "usual"}, {"piece": self.justice.pk, "cut": "round"}):
            self.refuses(self.ask(CUTOUT, **values), 400, "bad_request")


@page_settings
class PhotoTests(WritingCase):
    """Photos: sent, taken over from a piece, listed, described and turned."""

    def send(self, name: str, content: bytes) -> Any:
        return self.client.post(PHOTOS, {"image": ContentFile(content, name=name)})

    def test_a_photo_that_was_sent_twice_is_kept_once(self) -> None:
        response = self.send("IMG_1.jpg", png(size=(600, 800)))
        self.assertEqual(response.status_code, 201)
        card = response.json()["card"]
        self.assertEqual(
            (card["name"], card["width"], card["height"]), ("IMG_1.jpg", 600, 800)
        )
        self.assertFalse(card["is_ready"])
        self.assertEqual(response.json()["stories"], [])
        photo = PostPhoto.objects.get()
        self.assertEqual(card["image"]["src"], photo.image.url)
        post = self.start("Wax", show(photo))
        again = self.send("other.jpg", png(size=(600, 800)))
        self.assertEqual(again.status_code, 201)
        self.assertEqual(again.json()["card"]["id"], photo.pk)
        self.assertEqual(again.json()["stories"], [{"id": post.pk, "title": "Wax"}])
        self.assertEqual(PostPhoto.objects.count(), 1)

    def test_what_is_no_photo_or_too_small_is_refused_by_name(self) -> None:
        body = self.refuses(self.send("notes.txt", b"hello"), 409, "not_a_photo")
        self.assertEqual(
            body["text"],
            "notes.txt is not a photo. Choose a JPEG, PNG, WebP or AVIF file.",
        )
        body = self.refuses(self.send("tiny.png", png()), 409, "photo_too_small")
        self.assertIn("tiny.png is 8 px wide", body["text"])
        broken = png(size=(600, 800))[:200]
        body = self.refuses(self.send("half.png", broken), 409, "unreadable_photo")
        self.assertIn("half.png cannot be opened", body["text"])
        self.refuses(self.client.post(PHOTOS), 400, "bad_request")
        self.refuses(
            self.client.post(PHOTOS, {"product_image": "first"}), 400, "bad_request"
        )
        self.assertFalse(PostPhoto.objects.exists())

    def test_the_photo_of_a_piece_brings_what_the_shop_knows(self) -> None:
        image = ProductImage.objects.create(
            product=self.justice,
            image=SimpleUploadedFile("justice.png", png(size=(600, 800))),
            alt="A bronze with scales",
        )
        shown = self.client.get(PHOTOS, {"piece": self.justice.pk}).json()["photos"]
        self.assertEqual(
            [(row["product_image"], row["alt"]) for row in shown],
            [(image.pk, "A bronze with scales")],
        )
        response = self.ask(PHOTOS, product_image=image.pk)
        self.assertEqual(response.status_code, 201)
        card = response.json()["card"]
        self.assertEqual(
            (card["origin"], card["product"], card["alt"], card["credit"]),
            (
                "supplier",
                self.justice.pk,
                "A bronze with scales",
                "Lady Justice, bronze, 75 cm.",
            ),
        )
        form = self.client.post(PHOTOS, {"product_image": image.pk})
        self.assertEqual(form.json()["card"]["id"], card["id"])

    def test_a_piece_photo_that_was_sent_before_keeps_what_was_written(self) -> None:
        content = png(size=(600, 800))
        pk = self.send("mine.png", content).json()["card"]["id"]
        PostPhoto.objects.filter(pk=pk).update(alt="My words", origin="own")
        image = ProductImage.objects.create(
            product=self.justice,
            image=SimpleUploadedFile("j.png", content),
            alt="Theirs",
        )
        card = self.ask(PHOTOS, product_image=image.pk).json()["card"]
        self.assertEqual((card["id"], card["alt"]), (pk, "My words"))
        self.assertEqual((card["origin"], card["product"]), ("own", self.justice.pk))

    def test_a_piece_photo_whose_file_is_gone_is_refused(self) -> None:
        image = ProductImage(product=self.justice, image="gone.png")
        [image] = ProductImage.objects.bulk_create([image])
        response = self.ask(PHOTOS, product_image=image.pk)
        self.refuses(response, 409, "unreadable_photo")

    def test_photos_used_before_come_newest_first_in_pages(self) -> None:
        photos = [make_photo(name=f"{number}.jpg") for number in range(26)]
        first = self.client.get(PHOTOS).json()
        self.assertEqual(first["photos"][0]["id"], photos[-1].pk)
        self.assertEqual((len(first["photos"]), first["next"]), (24, 2))
        second = self.client.get(PHOTOS, {"page": 2}).json()
        self.assertEqual((len(second["photos"]), second["next"]), (2, None))

    def test_what_is_known_of_a_photo_changes_everywhere(self) -> None:
        photo = make_photo(origin="")
        address = reverse("blog:write_photo", args=[photo.pk])
        card = self.ask(
            address,
            alt=" A woodcut ",
            origin="museum",
            holder="Rijksmuseum",
            licence="free",
            licence_read_on="2026-12-24",
            product=self.justice.pk,
            focus_x=30,
            is_changed=True,
        ).json()["card"]
        self.assertEqual(
            (card["alt"], card["focus_x"], card["licence_read_on"], card["product"]),
            ("A woodcut", 30, "2026-12-24", self.justice.pk),
        )
        self.assertIn("Rijksmuseum", card["credit"])
        card = self.ask(address, product=None, licence_read_on="").json()["card"]
        self.assertIsNone(card["product"])
        self.assertIsNone(card["licence_read_on"])
        self.assertEqual(self.client.get(address).json()["card"], card)

    def test_a_value_that_does_not_fit_names_its_field(self) -> None:
        photo = make_photo(alt="Kept")
        address = reverse("blog:write_photo", args=[photo.pk])
        for field, value in (
            ("address", "rijksmuseum"),
            ("origin", "found"),
            ("licence", "mine"),
            ("focus_x", 101),
            ("alt", "x" * 301),
        ):
            with self.subTest(field=field):
                response = self.ask(address, **{"maker": "Dürer", field: value})
                body = self.refuses(response, 409, "invalid")
                self.assertEqual(body["field"], field)
                self.assertTrue(body["text"])
        for wrong in ({"image": "x"}, {"focus_x": "30"}, {"is_changed": 1}):
            with self.subTest(wrong=wrong):
                self.refuses(self.ask(address, **wrong), 400, "bad_request")
        self.refuses(self.ask(address, licence_read_on="soon"), 400, "bad_request")
        self.refuses(self.ask(address, product=NOWHERE), 404, "not_found")
        self.assertEqual(
            PostPhoto.objects.values_list("alt", "maker").get(pk=photo.pk), ("Kept", "")
        )

    def test_a_photo_is_turned_by_a_quarter(self) -> None:
        pk = self.send("IMG_1.jpg", png(size=(600, 800))).json()["card"]["id"]
        before = PostPhoto.objects.get(pk=pk).image.name
        card = self.ask(reverse("blog:write_turn", args=[pk])).json()["card"]
        self.assertEqual((card["width"], card["height"]), (800, 600))
        self.assertNotEqual(PostPhoto.objects.get(pk=pk).image.name, before)


class SpeedTests(WritingCase):
    """The number of queries does not follow the length of a story."""

    def write(self, count: int) -> dict[str, Any]:
        """Return a story that names count pieces, pages, stories and photos."""
        pieces = make_pieces(count, f"Heron {count}", self.materials["bronze"])
        pages: list[Collection | Category] = [
            *(
                make_collection(f"Page {count} {n}", [self.materials["bronze"]])
                for n in range(count)
            ),
            *(make_category(f"Theme {count} {n}") for n in range(count)),
        ]
        blocks = [
            paragraph(link("it", type(page).__name__.lower(), page.pk))
            for page in pages
        ]
        blocks += [paragraph(link("it", "piece", piece.pk)) for piece in pieces]
        blocks += [
            paragraph(link("it", "story", make_story(f"Story {count} {n}").pk))
            for n in range(count)
        ]
        blocks += [
            show(make_photo(product=piece, origin="supplier")) for piece in pieces
        ]
        blocks += [
            fill_row(page="collection", page_id=page.pk, heading=f"{page}")
            for page in pages[:count]
        ]
        return story_data(f"Story of {count}", *blocks, topic=self.topic.pk)

    def count(self, ask: Any) -> int:
        """Return the queries of a second answer, once a process knows the pages."""
        self.assertEqual(ask().status_code, 200)
        with CaptureQueriesContext(
            connection,
        ) as queries:
            self.assertEqual(ask().status_code, 200)
        return len(queries)

    def test_the_state_and_a_save_take_the_same_queries_however_long(self) -> None:
        opened, saved, first = set(), set(), set()
        for number in (2, 9):
            data = self.write(number)
            post = start_story(**data)
            address = reverse("blog:write", args=[post.pk])
            opened.add(self.count(lambda url=address: self.client.get(url)))
            saved.add(self.count(lambda post=post, data=data: self.save(post, data)))
            cache.clear()
            with CaptureQueriesContext(connection) as queries:
                self.client.get(address)
            first.add(len(queries))
        self.assertEqual((len(opened), len(saved), len(first)), (1, 1, 1), first)
        self.assertLessEqual(max(opened), 35)
        self.assertLessEqual(max(saved), 42)
        self.assertLessEqual(max(first), 60)


@page_settings
class ListTests(WritingCase):
    """The list of all stories in the admin."""

    def titles(self, **values: Any) -> list[str]:
        """Return the titles in the list, from top to bottom."""
        response = self.client.get(LIST, values)
        self.assertEqual(response.status_code, 200)
        return [row.title for row, _ in response.context["rows"]]

    def schedule(self, title: str, *, days: int) -> Post:
        later = timezone.now() + timedelta(days=days)
        return publish_story(post=self.start(title), version=0, publish_at=later)

    def test_the_stories_to_work_on_come_first(self) -> None:
        make_story("Public, old")
        late, early = make_story("Looked for later"), make_story("Looked for first")
        make_story("Public, new")
        for post, days in ((late, 2), (early, 9)):
            issue = report_mistake(post=post)
            since = timezone.now() - timedelta(days=days)
            PostIssue.objects.filter(pk=issue.pk).update(created_at=since)
        self.schedule("In March", days=80)
        self.schedule("In January", days=20)
        self.start("Draft, old")
        self.start("Draft, new")
        start_story()
        put_away(self.start("Deleted"))
        self.assertEqual(
            self.titles(),
            [
                "Draft, new",
                "Draft, old",
                "In January",
                "In March",
                "Looked for first",
                "Looked for later",
                "Public, new",
                "Public, old",
            ],
        )

    def test_each_filter_shows_its_stories(self) -> None:
        self.start("Draft")
        self.start("With facts to check", facts=[fact("It depends"), fact("No")])
        put_offline(make_story("Offline"))
        self.schedule("Scheduled", days=3)
        waiting = self.schedule("Changed since", days=4)
        self.save(waiting, story_data("Changed since, longer"))
        make_story("Public", facts=[fact("It depends", "2026-12-01")])
        report_mistake(post=make_story("Reported"))
        self.assertCountEqual(
            self.titles(state="drafts"), ["Draft", "With facts to check", "Offline"]
        )
        self.assertEqual(self.titles(state="scheduled"), ["Scheduled", "Changed since"])
        self.assertEqual(self.titles(state="public"), ["Reported", "Public"])
        self.assertEqual(self.titles(state="look"), ["Changed since", "Reported"])
        self.assertEqual(len(self.titles(state="nonsense")), 7)
        response = self.client.get(LIST)
        self.assertContains(response, "Needs a look, 2")
        self.assertContains(response, "7 stories")
        self.assertContains(response, "0 of 2 facts checked")
        self.assertContains(response, "Changes wait beside the scheduled story")
        self.assertContains(response, "Draft, offline since")
        self.assertContains(response, "1 December")

    def test_a_public_story_with_changes_says_so_and_shows_its_public_title(self):
        post = make_story("Wax")
        self.save(post, story_data("Wax, corrected"))
        response = self.client.get(LIST)
        self.assertContains(response, "Public, with changes waiting")
        self.assertNotContains(response, "Wax, corrected")
        self.assertEqual(self.titles(state="drafts"), [])

    def test_the_reasons_are_named_in_a_few_words(self) -> None:
        reasons = {
            "report:": "A reader reported a mistake",
            f"sold_out:piece:{self.justice.pk}": "Lady Justice is sold out",
            f"page:collection:{self.page.pk}": "Bronze was closed",
            f"page:collection:{NOWHERE}": "A page in the shop was closed",
            "link:story:4": "A link leads nowhere",
            "row:row:3": "No piece in stock fits a row",
            "picture:2:0:no_description": "A picture has no description",
            "picture:2:0:no_credit": "A picture lacks something",
            "facts:": "Facts checked over a year ago",
        }
        for name in reasons:
            kind, _, target = name.partition(":")
            PostIssue.objects.create(
                post=make_story(name), kind=kind, target=target, text="…"
            )
        response = self.client.get(LIST, {"state": "look"})
        rows = {row.title: row.reason for row, _ in response.context["rows"]}
        self.assertEqual(rows, reasons)
        post = Post.objects.get(title="row:row:3")
        PostIssue.objects.create(post=post, kind="link", target="piece:9", text="…")
        report_mistake(post=post)
        self.assertContains(
            self.client.get(LIST), "A reader reported a mistake, and 2 more"
        )
        PostIssue.objects.update(settled_at=timezone.now())
        self.assertEqual(self.titles(state="look"), [])

    def test_words_are_found_in_titles_answers_and_texts(self) -> None:
        make_story("Wax", paragraph("Rub it with a soft cloth."))
        changed = make_story("Polish")
        self.save(changed, story_data("Polish", paragraph("Never use vinegar.")))
        self.start("Heron", paragraph("It doesn’t scare", " them away."))
        put_away(self.start("Given up", paragraph("About vinegar.")))
        for query, titles in {
            "cloth": ["Wax"],
            "SOFT rub": ["Wax"],
            "wax in one line": ["Wax"],
            "vinegar": ["Polish"],
            "doesn't scare": ["Heron"],
            "“heron”": ["Heron"],
            "paragraph": [],
            "cloth vinegar": [],
            "100%": [],
            "one line": ["Heron", "Polish", "Wax"],
        }.items():
            with self.subTest(query=query):
                self.assertEqual(self.titles(q=query), titles)
        response = self.client.get(LIST, {"q": "vinegar"})
        self.assertContains(response, "1 story")
        self.assertContains(response, "Given up")
        self.assertNotContains(self.client.get(LIST, {"q": "cloth"}), "Given up")

    def test_an_empty_list_says_why_and_offers_all_stories(self) -> None:
        self.assertContains(self.client.get(LIST), "No stories yet.")
        self.assertNotContains(self.client.get(LIST), "Show all stories")
        make_story("Wax")
        for values, words in (
            ({"q": "<b>zebra"}, "No story matches “&lt;b&gt;zebra”."),
            ({"state": "drafts"}, "No drafts."),
            ({"state": "scheduled"}, "Nothing is scheduled."),
            ({"state": "look"}, "No story needs a look."),
        ):
            with self.subTest(values=values):
                response = self.client.get(LIST, values)
                self.assertContains(response, words)
                self.assertContains(response, "Show all stories")

    def test_the_first_lines_leave_with_the_first_draft(self) -> None:
        line = "Open a draft that was written elsewhere, with its sources."
        make_story("Public from before")
        old = put_offline(make_story("Offline from before"))
        Post.objects.update(version=0)
        PostDraft.objects.all().delete()
        self.assertContains(self.client.get(LIST), line)
        Post.objects.update(version=1)
        PostDraft.objects.create(post=old, data=old.versions.get().data)
        new = start_story()
        self.assertContains(self.client.get(LIST), line)
        self.save(new, story_data("Written here"))
        self.assertNotContains(self.client.get(LIST), line)
        new.delete()
        brought_in = self.start("Brought in")
        self.assertNotContains(self.client.get(LIST), line)
        brought_in.delete()
        self.assertContains(self.client.get(LIST), line)
        self.save(old, story_data("Offline from before, corrected"))
        self.assertNotContains(self.client.get(LIST), line)

    def test_only_a_copy_of_the_shop_says_that_it_is_one(self) -> None:
        line = "This is a copy of the shop."
        self.assertNotContains(self.client.get(LIST), line)
        with override_settings(DEBUG=True):
            self.assertContains(self.client.get(LIST), line)

    def test_times_are_in_utc_until_a_script_rewrites_them(self) -> None:
        post = self.start("Wax")
        moment = timezone.now().replace(2025, 3, 5, 9, 7, 0, 0)
        PostDraft.objects.filter(post=post).update(saved_at=moment)
        self.assertContains(
            self.client.get(LIST),
            '<time datetime="2025-03-05T09:07:00+00:00" data-moment="time">'
            "5 March 2025, 09:07 UTC</time>",
            html=True,
        )
        self.assertRegex(
            self.client.get(LIST).text, r'<script nonce="[^"]+">\s+for \(const node of'
        )

    def test_a_new_story_begins_with_a_press_and_not_with_a_link(self) -> None:
        add = reverse("admin:content_post_add")
        self.assertRedirects(self.client.get(add), LIST)
        self.assertFalse(Post.objects.exists())
        response = self.client.post(add)
        post = Post.objects.get()
        self.assertRedirects(
            response, reverse("admin:content_post_change", args=[post.pk])
        )
        self.assertNotContains(self.client.get(reverse("admin:index")), add)

    def test_a_deleted_story_stands_at_the_foot_and_comes_back(self) -> None:
        post = put_away(self.start("Given up"))
        Post.objects.filter(pk=post.pk).update(
            deleted_at=timezone.now().replace(2025, 3, 1, 12)
        )
        response = self.client.get(LIST)
        self.assertContains(response, "Gone for good on")
        self.assertContains(response, "31 March 2025")
        self.assertNotContains(self.client.get(LIST, {"state": "drafts"}), "Given up")
        restore = reverse("admin:content_post_restore", args=[post.pk])
        self.assertEqual(self.client.get(restore).status_code, 405)
        response = self.client.post(restore, follow=True)
        self.assertContains(response, "The story is a draft again.")
        self.assertEqual(self.titles(state="drafts"), ["Given up"])

    def test_the_rights_of_the_admin_hold(self) -> None:
        post = put_away(self.start("Given up"))
        restore = reverse("admin:content_post_restore", args=[post.pk])
        pages = [
            LIST,
            reverse("admin:content_post_change", args=[post.pk]),
            reverse("admin:content_post_file", args=[post.pk]),
        ]
        begin = [
            reverse("admin:content_post_add"),
            reverse("admin:content_post_bring_in"),
        ]
        for name, person in {
            "nobody": None,
            "a customer": make_person("buyer", "view", "add", is_staff=False),
        }.items():
            client = Client()
            if person is not None:
                client.force_login(person)
            for address in [*pages, *begin, restore]:
                with self.subTest(person=name, address=address):
                    response = client.post(address)
                    self.assertEqual(response.status_code, 302)
                    self.assertIn("/admin/login/", response["Location"])
        self.client.force_login(make_person("packer"))
        for address in pages:
            self.assertEqual(self.client.get(address).status_code, 403)
        self.client.force_login(make_person("reader", "view"))
        for address in pages:
            self.assertEqual(self.client.get(address).status_code, 200)
        for address in [*begin, restore]:
            self.assertEqual(self.client.post(address).status_code, 403)
        response = self.client.get(LIST)
        for words in ("New story", "Bring in a draft", "Restore"):
            self.assertNotContains(response, words)
        post.refresh_from_db()
        self.assertIsNotNone(post.deleted_at)

    def test_many_stories_stand_on_pages_and_take_the_same_queries(self) -> None:
        def count() -> int:
            with CaptureQueriesContext(connection) as queries:
                self.client.get(LIST)
            return len(queries)

        for number in range(3):
            self.start(f"Draft {number}", opening="piece", piece=self.justice.pk)
        make_cutout(self.justice)
        report_mistake(post=make_story("Public 0"))
        few = count()
        with patch("content.admin.STORIES_ON_PAGE", 4):
            for number in range(3, 6):
                self.start(f"Draft {number}", opening="photo", photo=make_photo().pk)
            report_mistake(post=make_story("Public 1"))
            self.assertLessEqual(count(), few + 1)
            self.assertEqual(
                self.titles(p=2), ["Draft 1", "Draft 0", "Public 0", "Public 1"]
            )
            self.assertContains(self.client.get(LIST, {"p": 2}), "Page 2 of 2")
            self.assertContains(
                self.client.get(LIST, {"q": "draft"}), "?q=draft&amp;p=2"
            )

    def test_finished_stories_count_from_their_first_finished_day(self) -> None:
        source = {"who": "", "title": "Bronze", "address": "", "language": ""}
        whole: dict[str, Any] = {
            "facts": [fact("It depends", "2026-12-01")],
            "sources": [source],
        }
        blocks = [
            paragraph("It depends. ", link("Bronze", "collection", self.page.pk)),
            fill_row(ids=[self.justice.pk]),
            paragraph(link("She", "piece", self.justice.pk)),
        ]
        make_story("Finished", *blocks, **whole)
        make_story("Without a row", blocks[0], blocks[2], **whole)
        self.schedule("Not public yet", days=3)
        self.assertEqual(count_finished_stories(), 1)
        self.assertContains(self.client.get(LIST), "1 finished in the last four weeks")
        long_ago = timezone.now() - timedelta(days=40)
        post = Post.objects.get(title="Finished")
        post.versions.update(published_at=long_ago)
        Post.objects.filter(pk=post.pk).update(published_at=long_ago)
        self.save(post, {**post.versions.get().data, "short_name": "wax"})
        self.act(post, "publish")
        self.assertEqual(count_finished_stories(), 0)


@page_settings
class PageTests(WritingCase):
    """The page for writing, the one after signing in, and drafts as files."""

    def test_the_page_for_writing_holds_almost_nothing(self) -> None:
        post = make_story("Wax & <b>polish</b>")
        response = self.client.get(reverse("admin:content_post_change", args=[post.pk]))
        self.assertContains(response, f'data-state="/blog/draft/{post.pk}/"')
        self.assertContains(
            response, "Wax &amp; &lt;b&gt;polish&lt;/b&gt;, draft · Journal stories"
        )
        self.assertContains(response, "content/editor/write.js")
        policy = response.headers["Content-Security-Policy-Report-Only"]
        self.assertIn("frame-src 'self';", policy)
        self.assertRegex(policy, "img-src [^;]*blob:")
        self.assertNotContains(response, "data-note")
        missing = reverse("admin:content_post_change", args=[NOWHERE])
        self.assertEqual(self.client.get(missing).status_code, 404)

    def test_the_way_back_after_signing_in(self) -> None:
        post = self.start()
        address = self.state(post)["urls"]["sign_in"]
        self.client.logout()
        self.assertContains(self.client.get(address), "username")
        self.client.force_login(self.writer)
        response = self.client.get(address, follow=True)
        self.assertContains(response, "You are signed in. Close this tab.")

    def bring(self, content: bytes, name: str = "wax.json") -> Any:
        address = reverse("admin:content_post_bring_in")
        return self.client.post(address, {"file": SimpleUploadedFile(name, content)})

    def note(self, response: Any) -> str:
        """Return the words over the story that a file became, and see them leave."""
        self.assertEqual(response.status_code, 302, response.content)
        address = response["Location"]
        note = self.client.get(address).context["note"]
        self.assertNotContains(self.client.get(address), "data-note")
        return note

    def test_a_draft_goes_out_as_a_file_and_comes_in_again(self) -> None:
        gaps = [
            {"type": "gap", "attrs": {"kind": kind, "text": "…"}}
            for kind in ("piece", "photo", "photo")
        ]
        words = paragraph("It rings. ", link("Bronze", "collection", self.page.pk))
        post = self.start("Wax", words, *gaps, facts=[fact("It rings")])
        response = self.client.get(reverse("admin:content_post_file", args=[post.pk]))
        self.assertEqual(
            response["Content-Disposition"], 'attachment; filename="wax.json"'
        )
        self.assertEqual(
            response.json(), json.loads(json.dumps(get_draft_file(post=post)))
        )
        arrived = self.bring(response.content)
        new = Post.objects.latest("pk")
        self.assertNotEqual(new, post)
        drafts = PostDraft.objects.filter(post__in=[post, new])
        self.assertEqual(*drafts.values_list("data", flat=True))
        self.assertEqual(
            self.note(arrived),
            "The draft is here. 1 fact to check, 1 place to settle, 2 places for your "
            "own photos.",
        )

    def test_a_draft_of_a_public_story_waits_beside_it(self) -> None:
        post = make_story("Wax")
        file = json.dumps(get_draft_file(post=post)).encode()
        self.assertEqual(
            self.note(self.bring(file)),
            "This draft is for “Wax”, which is public. It waits there as changes until "
            "you publish them.",
        )
        self.assertEqual(Post.objects.count(), 1)
        self.assertEqual(
            self.note(self.bring(file)),
            "You have already worked on a draft of this story, so this file became a "
            "second one.",
        )
        self.assertEqual(Post.objects.count(), 2)

    def test_a_file_that_cannot_be_read_adds_nothing(self) -> None:
        response = self.bring(b'{"format": "sculpturesly-story", ')
        self.assertContains(response, "This file cannot be read")
        self.assertContains(response, "Correct the file, or choose another.")
        self.assertContains(response, 'aria-describedby="file-error"')
        self.assertNotContains(response, 'form="new-story"')
        for content, name in ((b"PK\x03\x04", "a.docx"), (b"Bronze rings.", "a.txt")):
            with self.subTest(name=name):
                response = self.bring(content, name)
                self.assertContains(response, "paste the text there")
                self.assertContains(response, 'form="new-story"')
                self.assertNotContains(response, "Correct the file")
        address = reverse("admin:content_post_bring_in")
        self.assertContains(self.client.post(address), "No file was chosen.")
        self.assertContains(
            self.client.get(address), "Choose the file of a finished draft."
        )
        self.assertFalse(Post.objects.exists())


@page_settings
class TopicTests(TestCase):
    """The topics in the admin."""

    def setUp(self) -> None:
        self.client.force_login(
            User.objects.create_superuser("staff", "staff@example.com")
        )
        self.topic = make_topic("Rooms", text="Where it stands.")

    def change(self, **values: Any) -> Any:
        address = reverse("admin:content_topic_change", args=[self.topic.pk])
        form = self.client.get(address).context["adminform"].form
        sent = {name: form[name].value() for name in form.fields}
        return self.client.post(address, {**sent, **values})

    def test_a_changed_address_leads_to_the_new_one(self) -> None:
        response = self.change(name="Home & garden", slug="home-and-garden")
        self.assertRedirects(response, reverse("admin:content_topic_changelist"))
        self.assertRedirects(
            self.client.get("/blog/topic/rooms/"),
            "/blog/topic/home-and-garden/",
            status_code=301,
            fetch_redirect_response=False,
        )
        self.assertEqual(
            list(JournalRedirect.objects.values_list("old_slug", "topic")),
            [("rooms", self.topic.pk)],
        )
        self.change(slug="rooms")
        self.assertEqual(
            list(JournalRedirect.objects.values_list("old_slug", flat=True)),
            ["home-and-garden"],
        )
        self.change(heading="Where to put it")
        self.assertEqual(JournalRedirect.objects.count(), 1)

    def test_its_new_fields_are_kept(self) -> None:
        values = {
            "colour": "blue",
            "heading": "Where to put a sculpture",
            "introduction": "In the garden.",
            "search_title": "Sculpture at home",
            "search_description": "Where a piece looks well.",
        }
        self.change(**values)
        self.assertEqual(
            Topic.objects.filter(pk=self.topic.pk).values(*values).get(), values
        )

    def delete(self) -> bool:
        """Try to delete the topic in both ways, and return whether it is gone."""
        address = reverse("admin:content_topic_delete", args=[self.topic.pk])
        many = {
            "action": "delete_selected",
            "_selected_action": [self.topic.pk],
            "post": "yes",
        }
        self.client.post(reverse("admin:content_topic_changelist"), many)
        self.client.post(address, {"post": "yes"})
        return not Topic.objects.filter(pk=self.topic.pk).exists()

    def test_a_topic_with_stories_stays(self) -> None:
        public = make_story("Public in it", topic=self.topic)
        draft = start_story(**story_data("Draft in it", topic=self.topic.pk))
        moving = make_story("Moves to it", topic=make_topic("Care"))
        for post in (public, moving):
            save_draft(
                post=post,
                data=story_data(post.title, topic=self.topic.pk),
                version=post.version,
                window=WINDOW,
            )
        page = self.client.get(
            reverse("admin:content_topic_delete", args=[self.topic.pk])
        )
        self.assertContains(page, "Cannot delete topic")
        for title in ("Public in it", "Draft in it", "Moves to it"):
            self.assertContains(page, title, count=1)
        for post in (public, draft, moving):
            self.assertFalse(self.delete())
            post.delete()
        self.assertTrue(self.delete())
