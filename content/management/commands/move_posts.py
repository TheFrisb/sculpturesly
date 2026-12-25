import hashlib
import logging
from collections import Counter
from collections.abc import Generator
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass
from io import BytesIO
from itertools import batched
from pathlib import PurePath
from typing import Any

from django.core.management.base import BaseCommand, CommandParser
from django.db import transaction
from django.db.models import Exists, OuterRef, Q
from django.db.models.fields.files import ImageFieldFile
from PIL import Image

from catalog.models import Category, Collection, Product
from catalog.selectors import SORTS, get_value_collection_ids, list_products
from content.conversion import to_document
from content.documents import (
    EMPTY_BODY,
    NODES,
    PAGE_KINDS,
    Node,
    PageKey,
    check_story,
    keep_anchors,
    list_links,
)
from content.draft_file import join_words
from content.exceptions import BrokenStoryError
from content.management.commands._topics import settle_topics
from content.models import (
    Post,
    PostDraft,
    PostPage,
    PostPhoto,
    PostSection,
    PostVersion,
)
from content.prose import to_plain
from content.selectors import get_public_copy, list_posts
from content.services import fill_post, prepare_photo
from discovery.services import prepare_crowds, prepare_rows
from suppliers.selectors import annotate_sold_out

ROW_HEADING = "Seen in this story"
ROW_SIZE = NODES["pieceRow"]["attrs"]["ids"]["max"]
NAME_LETTERS = 255
WRITTEN = (
    "title",
    "standfirst",
    "opening",
    "photo",
    "photo_alt",
    "body",
    "body_text",
    "reading_minutes",
    "version",
    "last_updated_at",
)


@dataclass(frozen=True, slots=True)
class Moved:
    """A story in its new form, with what the report says of it.

    lost counts its photos whose file is missing or damaged. is_being_changed tells
    that somebody had begun to change the story, and that this text was left alone.
    """

    title: str
    photos: int
    lost: int
    pieces: int
    pages: list[str]
    is_being_changed: bool


class Command(BaseCommand):
    help = (
        "Give the stories from before the new Journal their new form: the topics of "
        "content/seed/topics.json, one text in place of the sections, a row of its own "
        "for each photo, a version to go back to and the pages in the shop that they "
        "belong to. Words, dates, addresses and photo files stay as they are. Run it "
        "once after the deploy. Stories that have the new form are left alone, so it "
        "can be stopped and run again. Cutting out the pieces that stand on the pages "
        "can take some minutes."
    )

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Say what would happen and change nothing.",
        )
        parser.add_argument(
            "--origin",
            choices=PostPhoto.Origin.values,
            default="",
            help=(
                "Where the photos of these stories come from, when all come from one "
                "place. Without it somebody has to say so at each photo."
            ),
        )

    def handle(self, *args: Any, **options: Any) -> None:
        is_trial = options["dry_run"]
        with _trial() if is_trial else nullcontext():
            for line in settle_topics():
                self.stdout.write(line)
            self._sum_up(self._move_all(options["origin"]))
        if is_trial:
            self.stdout.write("This was a dry run. Nothing was changed.")
        else:
            self._make_copies()
            count = prepare_rows() + prepare_crowds()
            if count:
                self.stdout.write(f"{count} pieces cut out to stand on the pages.")

    def _move_all(self, origin: str) -> int:
        """Move the stories that wait for it, each in a transaction of its own."""
        sections = PostSection.objects.filter(post=OuterRef("pk"))
        waiting = Post.objects.filter(
            Exists(sections) | ~Q(image=""), body__isnull=True
        )
        count = 0
        for pk, title in waiting.order_by("pk").values_list("pk", "title"):
            try:
                with transaction.atomic():
                    post = _lock_waiting(pk)
                    if post is None:
                        continue
                    story = _move_story(post, origin)
            except BrokenStoryError as error:
                name = to_plain(title)
                self._warn(f"“{name}” was left as it is. {error.messages[0]}")
                continue
            count += 1
            self.stdout.write(_describe(story))
        return count

    def _sum_up(self, moved: int) -> None:
        self.stdout.write(
            self.style.SUCCESS(f"{_count(moved, 'story', 'stories')} moved.")
            if moved
            else "No story is left to move."
        )
        photos = PostPhoto.objects.filter(origin="").count()
        if photos:
            self.stdout.write(
                f"{_count(photos, 'photo has', 'photos have')} no origin yet. Say at "
                "each where it comes from: only then does a picture made with AI carry "
                "its label, and only then can a change to its story be published."
            )
        silent = list_posts().filter(question="").count()
        if silent:
            self.stdout.write(
                f"{_count(silent, 'public story has', 'public stories have')} no "
                "“Question there” yet. The page of a piece shows a story as a question "
                "that a buyer asks, so it does not link to these until somebody writes "
                "one."
            )

    def _make_copies(self) -> None:
        """Make the copies of photos that are missing. Most are there already."""
        for photo in PostPhoto.objects.filter(is_ready=False):
            try:
                prepare_photo(photo=photo)
            except OSError:
                self._warn(f"No copies could be made of the photo {photo.name}.")

    def _warn(self, line: str) -> None:
        self.stdout.write(self.style.WARNING(line))


@contextmanager
def _trial() -> Generator[None]:
    """Take back at the end what was done, and keep it out of the log."""
    level = logging.root.manager.disable
    logging.disable(logging.INFO)
    try:
        with transaction.atomic():
            yield
            transaction.set_rollback(True)
    finally:
        logging.disable(level)


def _lock_waiting(pk: int) -> Post | None:
    """Return a story and hold it, or None when it has its new form by now."""
    posts = Post.objects.select_for_update(of=("self",))
    return posts.filter(pk=pk, body__isnull=True).first()


def _move_story(post: Post, origin: str) -> Moved:
    """Write a story from before in the new form."""
    sections = list(post.sections.all())
    before = get_public_copy(post=post)
    photos, lost = _keep_photos(post, sections, origin)
    pieces = _list_pieces(post)
    content = [
        *_write_sections(sections, {name: row.pk for name, row in photos.items()}),
        *_make_rows(pieces),
    ]
    text = {"type": "doc", "content": content} if content else EMPTY_BODY
    body = keep_anchors(document=text)
    pages = _list_pages(body, pieces)
    main = photos.get(post.image.name or "")
    data = before | {
        "title": to_plain(post.title),
        "standfirst": to_plain(post.standfirst),
        "slug": post.slug,
        "opening": "photo" if main else "words",
        "photo": main.pk if main else None,
        "photo_alt": post.alt if main else "",
        "body": body,
        "pages": [
            {"kind": kind, "id": page, "is_about": True, "is_on_pieces": False}
            for kind, page in pages
        ],
    }
    check_story(data=data)
    fill_post(post=post, data=data)
    post.version += 1
    post.save(update_fields=WRITTEN)
    if post.published_at is not None:
        PostVersion.objects.create(
            post=post,
            data=data,
            published_at=post.published_at,
            updated_at=post.updated_at,
            update_note=post.update_note,
        )
        PostPage.objects.bulk_create(
            PostPage(post=post, sortable_order=order, **{f"{kind}_id": page})
            for order, (kind, page) in enumerate(pages)
        )
    return Moved(
        title=post.title,
        photos=len(set(photos.values())),
        lost=lost,
        pieces=len(pieces),
        pages=_name_pages(pages),
        is_being_changed=not _renew_draft(post, before, data),
    )


def _renew_draft(post: Post, before: dict[str, Any], data: dict[str, Any]) -> bool:
    """Bring the working copy of a story up to its new form.

    A story that readers see, or will on its day, has none unless somebody changes it.

    Returns:
        False when somebody has begun to change the story, so that this was left alone.
    """
    draft = PostDraft.objects.filter(post=post).first()
    if draft is not None and draft.data != before:
        return False
    if post.published_at is None or post.offline_at is not None:
        PostDraft.objects.update_or_create(
            post=post, defaults={"data": data, "window": ""}
        )
    elif draft is not None:
        draft.delete()
    return True


def _keep_photos(
    post: Post, sections: list[PostSection], origin: str
) -> tuple[dict[str, PostPhoto], int]:
    """Give each photo of a story a row of its own.

    Returns:
        The rows by the name of their file, and how many files could not be read.
    """
    files: list[str] = []
    kept: dict[str, PostPhoto] = {}
    for row in (post, *sections):
        file = row.image.name or ""
        if not file or file in files:
            continue
        files.append(file)
        number = f"-{len(files)}" if len(files) > 1 else ""
        name = f"{post.slug}{number}{PurePath(file).suffix}"
        photo = _keep_photo(
            row.image, name=name[-NAME_LETTERS:], alt=row.alt, origin=origin
        )
        if photo is not None:
            kept[file] = photo
    return kept, len(files) - len(kept)


def _keep_photo(
    image: ImageFieldFile, *, name: str, alt: str, origin: str
) -> PostPhoto | None:
    """Return the row of a photo. Its file stays where it is and is not written again.

    Stories that show the same photo share its row. Without a file that can be read
    there is none.
    """
    try:
        with image.open("rb") as file:
            content = file.read()
        with Image.open(BytesIO(content)) as picture:
            width, height = picture.size
    except OSError:
        return None
    digest = hashlib.sha256(content).hexdigest()
    known = PostPhoto.objects.filter(digest=digest).first()
    if known is not None:
        return known
    photo = PostPhoto(
        image=image.name,
        width=width,
        height=height,
        name=name,
        digest=digest,
        alt=alt,
        origin=origin,
    )
    PostPhoto.objects.bulk_create([photo])
    return photo


def _write_sections(sections: list[PostSection], photos: dict[str, int]) -> list[Node]:
    """Return the parts of a text that hold what stood in the sections.

    A photo that stood beside its caption comes before the text of its section, because
    that text now runs beside the photo.

    Args:
        photos: The ids of the rows of the photos, by the name of their file.
    """
    content: list[Node] = []
    for section in sections:
        text = to_document(sections=[section], photos=photos)
        if text == EMPTY_BODY:
            continue
        parts = [_tidy(part) for part in text["content"]]
        is_beside = section.image_layout == PostSection.Layout.BESIDE
        if is_beside and parts[-1]["type"] == "pictures":
            parts.insert(1 if section.heading else 0, parts.pop())
        content += parts
    return content


def _list_pieces(post: Post) -> list[Product]:
    """Return the pieces that stood under a story, in the order they stood in."""
    pieces = list_products().filter(pk__in=post.products.values("pk"))
    return list(
        annotate_sold_out(products=pieces).order_by("is_sold_out", *SORTS["newest"])
    )


def _make_rows(pieces: list[Product]) -> list[Node]:
    """Return pieces as rows of the text, under the heading they had before."""
    return [
        {
            "type": "pieceRow",
            "attrs": {
                "heading": "" if number else ROW_HEADING,
                "ids": [piece.pk for piece in some],
            },
        }
        for number, some in enumerate(batched(pieces, ROW_SIZE, strict=False))
    ]


def _list_pages(body: Node, pieces: list[Any]) -> list[PageKey]:
    """Return the pages in the shop that a story belongs to.

    First come those that its text links to, then the themes and materials that most of
    its pieces share.

    Args:
        pieces: list_products rows.
    """
    collections = get_value_collection_ids(
        value_ids=[value.pk for piece in pieces for value in piece.materials]
    )
    shared: Counter[PageKey] = Counter()
    for piece in pieces:
        own = {collections.get(value.pk) for value in piece.materials}
        if piece.category_id is not None:
            shared["category", piece.category_id] += 1
        shared.update(("collection", pk) for pk in own if pk is not None)
    linked = [link for link in list_links(document=body) if link[0] in PAGE_KINDS]
    most = [key for key, count in shared.most_common() if count * 2 > len(pieces)]
    return list(dict.fromkeys([*linked, *most]))


def _name_pages(pages: list[PageKey]) -> list[str]:
    names = {
        (kind, page.pk): page.name
        for kind, model in (("category", Category), ("collection", Collection))
        for page in model.objects.filter(
            pk__in=[pk for name, pk in pages if name == kind]
        )
    }
    return [names[key] for key in pages if key in names]


def _tidy(node: Node) -> Node:
    """Return a part without the marks that it cannot have, such as bold in a caption.

    Words that have the same marks are joined.
    """
    known = NODES[node["type"]].get("marks", [])
    children = []
    for child in node.get("content", []):
        marks = [mark for mark in child.get("marks", []) if mark["type"] in known]
        plain = {name: value for name, value in child.items() if name != "marks"}
        children.append(_tidy({**plain, "marks": marks} if marks else plain))
    return {**node, "content": join_words(children)} if children else node


def _describe(story: Moved) -> str:
    """Return what became of a story as a line of the report."""
    held = [_count(story.photos, "photo", "photos")] if story.photos else []
    if story.pieces:
        held.append(_count(story.pieces, "piece", "pieces"))
    line = f"“{story.title}” moved{f', with {" and ".join(held)}' if held else ''}."
    if story.pages:
        line += f" Its pages in the shop: {', '.join(story.pages)}."
    else:
        line += " It has no page in the shop."
    if story.lost:
        line += f" {_count(story.lost, 'photo', 'photos')} left out: no file to read."
    if story.is_being_changed:
        line += " Somebody is changing it: those changes stay, without its photos."
    return line


def _count(number: int, one: str, many: str) -> str:
    return f"{number} {one if number == 1 else many}"
