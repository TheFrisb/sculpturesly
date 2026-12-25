"""What the front page of the Journal and the pages of its topics show."""

from dataclasses import dataclass
from itertools import chain
from typing import Any

from django.db.models import QuerySet
from django.http import Http404, HttpRequest
from django.urls import reverse
from django.utils.http import urlencode

from blog.copy import FRONT_DESCRIPTION, FRONT_TITLE, LINE, NAME
from blog.ledges import (
    Stand,
    count_on_wall,
    set_ledge,
    set_ledges,
    split_pages,
)
from blog.letters import TITLE_TIGHTENED, measure, split_title
from common.htmx import wants_fragment
from common.seo import absolute_url
from content.models import PieceCutout, Post, Topic
from content.selectors import list_posts, list_topic_cutouts, list_topics
from discovery.selectors import (
    list_crowd,
    list_page_keys,
    list_story_cards,
    list_subjects,
)

NEWEST = 3
INDEX_FROM = 5
FILLED_BELOW = 5


class PageGoneError(Exception):
    """A list has fewer pages than ?page= asks for, perhaps because it had more once."""


@dataclass(frozen=True, slots=True)
class ListPage:
    """One page of a list of stories.

    total is how many the whole list has. wall holds the newest ones, which only the
    first page has, and rows the others. next_count is how many stories the next page
    adds, 0 on the last one.
    """

    number: int
    total: int
    wall: list[Stand]
    rows: list[list[Stand]]
    next_count: int
    next_url: str

    @property
    def posts(self) -> list[Post]:
        """Return the stories that stand on this page, in their order."""
        return [stand.card.post for stand in chain(self.wall, *self.rows)]


@dataclass(frozen=True, slots=True)
class Door:
    """The way to another topic, with the piece of its newest story."""

    topic: Topic
    cutout: PieceCutout | None


@dataclass(frozen=True, slots=True)
class WallTitle:
    """The title of a topic in two lines, which fill the width of its page.

    text is the whole of it. longest and whole are the width of the longer line and of
    both together, in em.
    """

    text: str
    first: str
    second: str
    longest: float
    whole: float


def get_list_page(
    *, request: HttpRequest, posts: QuerySet[Post], path: str
) -> ListPage:
    """Return the page of a list that ?page= asks for.

    Raises:
        Http404: when ?page= is not the number of a page.
        PageGoneError: when the list ends before that page.
    """
    total = posts.count()
    pages = split_pages(total=total)
    try:
        number = int(request.GET.get("page", 1))
    except ValueError as error:
        raise Http404 from error
    if number < 1:
        raise Http404
    if number > len(pages):
        raise PageGoneError
    start, end = pages[number - 1]
    cards = list_story_cards(posts=posts[start:end])
    standing = count_on_wall(total=len(cards)) if number == 1 else 0
    after = pages[number] if number < len(pages) else None
    return ListPage(
        number=number,
        total=total,
        wall=set_ledge(cards=cards[:standing], has_lead=True),
        rows=set_ledges(cards=cards[standing:]),
        next_count=after[1] - after[0] if after else 0,
        next_url=get_page_url(path=path, number=number + 1) if after else "",
    )


def get_page_url(*, path: str, number: int) -> str:
    """Return the address of a page of a list; the first has none of its own."""
    return f"{path}?{urlencode({'page': number})}" if number > 1 else path


def get_front_context(*, request: HttpRequest) -> dict[str, Any]:
    """Return what the front page shows, or with ?page= one of the pages after it.

    Raises:
        Http404: when ?page= is not the number of a page.
        PageGoneError: when the list ends before that page.
    """
    path = reverse("blog:index")
    page = get_list_page(request=request, posts=list_posts(), path=path)
    is_first = page.number == 1
    return {
        "head_title": _number_page(FRONT_TITLE if is_first else NAME, page),
        "head_description": FRONT_DESCRIPTION,
        "line": LINE,
        "is_fragment": wants_fragment(request),
        "page": page,
        "path": path,
        "canonical": absolute_url(get_page_url(path=path, number=page.number)),
        "is_indexed": page.total > 0,
        "topics": list_topics(),
        "crowd": list_crowd(keys=list_page_keys(posts=page.posts)) if is_first else [],
        "subjects": list_subjects() if is_first and page.total >= INDEX_FROM else [],
    }


def get_topic_context(*, request: HttpRequest, topic: Topic) -> dict[str, Any]:
    """Return what the page of a topic shows.

    With fewer stories than FILLED_BELOW it also shows the newest of each other topic.

    Raises:
        Http404: when ?page= is not the number of a page.
        PageGoneError: when the list ends before that page.
    """
    path = reverse("blog:topic", args=[topic.slug])
    page = get_list_page(request=request, posts=list_posts(topic=topic), path=path)
    topics = list(list_topics())
    others = [other for other in topics if other != topic]
    is_first = page.number == 1
    cutouts = list_topic_cutouts() if is_first else {}
    fill: list[Post] = []
    if is_first and page.total < FILLED_BELOW:
        fill = _list_newest_of(others)
    heading = topic.heading or topic.name
    return {
        "head_title": _number_page(topic.search_title or heading, page),
        "head_description": topic.search_description or FRONT_DESCRIPTION,
        "is_fragment": wants_fragment(request),
        "topic": topic,
        "feed_topic": topic if page.total else None,
        "page": page,
        "path": path,
        "canonical": absolute_url(get_page_url(path=path, number=page.number)),
        "is_indexed": topic.is_listed,
        "title": lay_out_title(title=heading),
        "topics": topics,
        "others": set_ledges(cards=list_story_cards(posts=fill)),
        "crowd": list_crowd(keys=list_page_keys(posts=page.posts), more=fill)
        if is_first
        else [],
        "doors": [Door(topic=other, cutout=cutouts.get(other.pk)) for other in others]
        if is_first
        else [],
    }


def get_newest_context(*, topic: Topic | None = None) -> dict[str, Any]:
    """Return the newest stories for a page that says that something is not there."""
    posts = list(list_posts(topic=topic)[:NEWEST])
    return {
        "topic": topic if posts else None,
        "newest": set_ledge(
            cards=list_story_cards(posts=posts or list_posts()[:NEWEST])
        ),
        "topics": list_topics(),
    }


def lay_out_title(*, title: str) -> WallTitle:
    """Return the title of a topic in the two lines that a phone shows."""
    first, second = split_title(title=title)
    lines = [measure(text=line, tightened=TITLE_TIGHTENED) for line in (first, second)]
    whole = measure(text=title, tightened=TITLE_TIGHTENED)
    return WallTitle(title, first, second, round(max(lines), 3), round(whole, 3))


def _number_page(title: str, page: ListPage) -> str:
    return f"{title}, page {page.number}" if page.number > 1 else title


def _list_newest_of(topics: list[Topic]) -> list[Post]:
    """Return the newest story of each topic, the newest of all first."""
    newest = list_posts().order_by("topic_id", "-published_at", "-pk")
    return list(
        list_posts().filter(
            pk__in=newest.filter(topic__in=topics)
            .distinct("topic_id")
            .values_list("pk", flat=True)
        )
    )
