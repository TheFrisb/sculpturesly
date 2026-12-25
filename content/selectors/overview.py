"""All stories as the admin lists them, and what each of them still needs."""

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from enum import StrEnum
from functools import reduce
from operator import or_

from django.db.models import Func, Q, QuerySet, TextField
from django.db.models.fields.json import KeyTextTransform
from django.utils import timezone

from catalog.models import Category, Collection, Product, ProductImage
from content.models import (
    PieceCutout,
    Post,
    PostDraft,
    PostIssue,
    PostPhoto,
    PostVersion,
    Topic,
)
from content.selectors.stories import (
    HEAVY_FIELDS,
    is_finished,
    is_public,
    is_scheduled,
    public_condition,
)
from content.selectors.writing import list_facts

UNTITLED = "Story without a title"
FINISHED_WITHIN = timedelta(weeks=4)
BETWEEN_WORDS = re.compile(r"[\s'’‘\"“”]+")
TARGET_MODELS = {"piece": Product, "category": Category, "collection": Collection}


class StoryState(StrEnum):
    """Who can see a story."""

    DRAFT = "draft"
    SCHEDULED = "scheduled"
    PUBLIC = "public"
    OFFLINE = "offline"
    DELETED = "deleted"


@dataclass(frozen=True, slots=True)
class StoryRow:
    """A story in the list of the admin.

    A story that readers see, or will see on its day, stands there with that text, any
    other with its working copy. changed_at is when that text was last changed. shown_at
    is when readers got the story or will get it, hidden_at when it was taken offline.
    reasons say in a few words why it needs a look, the most pressing first, and since
    is when the first of them came up, if that is known. checked_on is the oldest day on
    which one of its facts was checked, or None while one of them is not.
    """

    pk: int
    title: str
    topic: Topic | None
    state: StoryState
    changed_at: datetime
    shown_at: datetime | None
    hidden_at: datetime | None
    has_changes: bool
    reasons: list[str]
    since: datetime | None
    checked_on: date | None
    piece: int | None = None
    cut: str = Post.Cut.USUAL
    photo: int | None = None

    @property
    def reason(self) -> str:
        """Return the first reason and how many more there are, or nothing."""
        if len(self.reasons) > 1:
            return f"{self.reasons[0]}, and {len(self.reasons) - 1} more"
        return "".join(self.reasons)


@dataclass(frozen=True, slots=True)
class RowPicture:
    """The small picture beside a story: a piece without its ground, or a photo.

    focus_x and focus_y say what must stay in view, in percent from the left and top.
    """

    src: str
    is_cut_out: bool
    focus_x: int = 50
    focus_y: int = 50


class _DraftWords(Func):
    """Every word of a working copy, its facts included, as one text."""

    function = "jsonb_path_query_array"
    template = "%(function)s(%(expressions)s, '$.**.text')::text"

    def __init__(self, field: str) -> None:
        super().__init__(field, output_field=TextField())


def read_state(*, post: Post) -> StoryState:
    """Return who can see a story."""
    if post.deleted_at is not None:
        return StoryState.DELETED
    if is_public(post=post):
        return StoryState.PUBLIC
    if is_scheduled(post=post):
        return StoryState.SCHEDULED
    is_offline = post.published_at is not None and post.offline_at is not None
    return StoryState.OFFLINE if is_offline else StoryState.DRAFT


def list_rows(*, query: str = "") -> list[StoryRow]:
    """Return the stories for the list of the admin, those to work on first.

    Drafts lead, the last changed on top, then what goes public next, then the public
    stories that need a look, the longest waiting on top, then all others, the newest on
    top. Deleted stories are left out, and so are those that were opened and never
    written in.

    Args:
        query: Words that must all stand in the title, the answer or the text of a
            story, in what readers see or in its working copy.
    """
    posts = list(
        _find(query)
        .filter(deleted_at__isnull=True)
        .select_related("topic")
        .defer(*HEAVY_FIELDS)
    )
    drafts = {row.post_id: row for row in PostDraft.objects.filter(post__in=posts)}
    issues: dict[int, list[PostIssue]] = {}
    for issue in PostIssue.objects.filter(post__in=posts, settled_at__isnull=True):
        issues.setdefault(issue.post_id, []).append(issue)
    names = _read_names(issue for rows in issues.values() for issue in rows)
    topics = Topic.objects.in_bulk()
    rows = [
        _make_row(post, drafts.get(post.pk), issues.get(post.pk, []), topics, names)
        for post in posts
    ]
    return sorted(rows, key=_rank)


def list_deleted_stories(*, query: str = "") -> QuerySet[Post]:
    """Return the deleted stories that hold the words of query, the last one first."""
    posts = _find(query).filter(deleted_at__isnull=False)
    return posts.defer(*HEAVY_FIELDS).order_by("-deleted_at", "-pk")


def get_row_pictures(*, rows: Iterable[StoryRow]) -> dict[int, RowPicture]:
    """Return the small picture of each story that shows one, by the id of the story."""
    rows = list(rows)
    pieces = {row.piece for row in rows if row.piece}
    cutouts = {
        (cutout.product_id, cutout.cut): cutout
        for cutout in PieceCutout.objects.filter(product__in=pieces, is_rough=False)
    }
    images = {
        image.product_id: image
        for image in ProductImage.objects.filter(product__in=pieces)
        .order_by("product_id", "sortable_order", "pk")
        .distinct("product_id")
    }
    photos = PostPhoto.objects.in_bulk({row.photo for row in rows if row.photo})
    pictures = {}
    for row in rows:
        cutout = cutouts.get((row.piece, row.cut))
        image = images.get(row.piece)
        photo = photos.get(row.photo)
        if cutout is not None:
            pictures[row.pk] = RowPicture(cutout.small.url, is_cut_out=True)
        elif image is not None:
            pictures[row.pk] = RowPicture(image.picture.thumbnail, is_cut_out=False)
        elif photo is not None:
            pictures[row.pk] = RowPicture(
                photo.picture.thumbnail,
                is_cut_out=False,
                focus_x=photo.focus_x,
                focus_y=photo.focus_y,
            )
    return pictures


def count_finished_stories() -> int:
    """Return how many public stories became finished within FINISHED_WITHIN.

    A story is finished from the first day on which readers got a text of it with
    everything that is_finished asks for. A later version does not count again.
    """
    now = timezone.now()
    shown = PostVersion.objects.filter(
        post__in=Post.objects.filter(public_condition()), published_at__lte=now
    )
    recent = shown.filter(published_at__gt=now - FINISHED_WITHIN).values("post")
    first: dict[int, PostVersion] = {}
    for version in shown.filter(post__in=recent).order_by("published_at", "pk"):
        if version.post_id not in first and _was_finished(version):
            first[version.post_id] = version
    begins = now - FINISHED_WITHIN
    return sum(
        version.published_at is not None and version.published_at > begins
        for version in first.values()
    )


def has_written_stories() -> bool:
    """Return whether anybody has written or brought in a draft yet.

    Stories from before the writing screen do not count. move_posts gave each of them
    version 1, and the drafts among them a working copy that names no window.
    """
    brought_in = Q(version=0, draft__isnull=False)
    written = Q(version__gt=1) | Q(draft__window__gt="")
    return Post.objects.filter(brought_in | written).exists()


def _find(query: str) -> QuerySet[Post]:
    """Return the stories that hold every word of query, in any of their texts."""
    unwritten = Q(title="", published_at__isnull=True, draft__isnull=True)
    posts = Post.objects.exclude(unwritten).alias(
        draft_title=KeyTextTransform("title", "draft__data"),
        draft_answer=KeyTextTransform("standfirst", "draft__data"),
        draft_words=_DraftWords("draft__data"),
    )
    places = ("title", "standfirst", "body_text")
    places += ("draft_title", "draft_answer", "draft_words")
    for word in filter(None, BETWEEN_WORDS.split(query)):
        held = (Q(**{f"{place}__icontains": word}) for place in places)
        posts = posts.filter(reduce(or_, held))
    return posts


def _make_row(
    post: Post,
    draft: PostDraft | None,
    issues: list[PostIssue],
    topics: Mapping[int, Topic],
    names: Mapping[str, str],
) -> StoryRow:
    state = read_state(post=post)
    is_shown = state in {StoryState.PUBLIC, StoryState.SCHEDULED}
    if is_shown or draft is None:
        return StoryRow(
            pk=post.pk,
            title=post.title or UNTITLED,
            topic=post.topic,
            state=state,
            changed_at=post.last_updated_at,
            shown_at=post.published_at,
            hidden_at=post.offline_at,
            has_changes=is_shown and draft is not None,
            reasons=_list_reasons(state, draft, issues, names),
            since=min((issue.created_at for issue in issues), default=None)
            if state == StoryState.PUBLIC
            else None,
            checked_on=post.checked_on,
            piece=post.piece_id if post.opening == Post.Opening.PIECE else None,
            cut=post.cut,
            photo=post.photo_id if post.opening == Post.Opening.PHOTO else None,
        )
    data = draft.data
    facts = list_facts(data=data)
    checked = [fact.checked_on for fact in facts if fact.checked_on and fact.is_checked]
    is_open = len(checked) < len(facts)
    return StoryRow(
        pk=post.pk,
        title=" ".join(data["title"].split()) or UNTITLED,
        topic=topics.get(data["topic"]),
        state=state,
        changed_at=draft.saved_at,
        shown_at=post.published_at,
        hidden_at=post.offline_at,
        has_changes=False,
        reasons=[f"{len(checked)} of {len(facts)} facts checked"] if is_open else [],
        since=None,
        checked_on=None if is_open else min(checked, default=None),
        piece=data["piece"] if data["opening"] == Post.Opening.PIECE else None,
        cut=data["cut"],
        photo=data["photo"] if data["opening"] == Post.Opening.PHOTO else None,
    )


def _list_reasons(
    state: StoryState,
    draft: PostDraft | None,
    issues: list[PostIssue],
    names: Mapping[str, str],
) -> list[str]:
    """Return why a story that readers see, or will see, needs a look."""
    if state == StoryState.SCHEDULED:
        return ["Changes wait beside the scheduled story"] if draft else []
    if state != StoryState.PUBLIC:
        return []
    first_reports = sorted(issues, key=lambda issue: issue.kind != issue.Kind.REPORT)
    return [_name_issue(issue, names) for issue in first_reports]


def _name_issue(issue: PostIssue, names: Mapping[str, str]) -> str:
    """Return in a few words what went wrong."""
    name = names.get(issue.target)
    if name and issue.kind == PostIssue.Kind.SOLD_OUT:
        return f"{name} is sold out"
    if name and issue.kind == PostIssue.Kind.PAGE:
        return f"{name} was closed"
    if issue.kind == PostIssue.Kind.FACTS:
        return "Facts checked over a year ago"
    if issue.kind == PostIssue.Kind.PICTURE and "no_description" in issue.target:
        return "A picture has no description"
    return issue.get_kind_display()


def _read_names(issues: Iterable[PostIssue]) -> dict[str, str]:
    """Return the names of the pieces and pages that sold out or closed, by target."""
    ids: dict[str, set[int]] = {}
    for issue in issues:
        kind, _, pk = issue.target.partition(":")
        if kind in TARGET_MODELS and pk.isdecimal():
            ids.setdefault(kind, set()).add(int(pk))
    return {
        f"{kind}:{pk}": name
        for kind, pks in ids.items()
        for pk, name in TARGET_MODELS[kind]
        .objects.filter(pk__in=pks)
        .values_list("pk", "name")
    }


def _rank(row: StoryRow) -> tuple[int, float, int]:
    """Return the place of a story in the list, the smallest first."""
    shown = (row.shown_at or row.changed_at).timestamp()
    if row.state in {StoryState.DRAFT, StoryState.OFFLINE}:
        return 0, -row.changed_at.timestamp(), -row.pk
    if row.state == StoryState.SCHEDULED:
        return 1, shown, row.pk
    if row.since is not None:
        return 2, row.since.timestamp(), row.pk
    return 3, -shown, -row.pk


def _was_finished(version: PostVersion) -> bool:
    data = version.data
    checked = [fact.checked_on for fact in list_facts(data=data) if fact.checked_on]
    story = Post(
        checked_on=min(checked, default=None),
        sources=data["sources"],
        body=data["body"],
    )
    return is_finished(post=story)
