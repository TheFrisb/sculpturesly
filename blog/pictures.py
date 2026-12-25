from dataclasses import dataclass

from common.seo import absolute_url
from content.models import Post, SharePicture
from content.selectors import list_share_pictures

SHAPES_FOR_SEARCH = (
    SharePicture.Shape.WIDE,
    SharePicture.Shape.STANDARD,
    SharePicture.Shape.SQUARE,
)


@dataclass(frozen=True, slots=True)
class SharedPicture:
    """A picture for other sites, with its size in pixels."""

    url: str
    width: int
    height: int


@dataclass(frozen=True, slots=True)
class SharedPictures:
    """The pictures of a story for search engines, link previews and Pinterest.

    links holds the wide one and the upright one; search the shapes that Google asks
    for. Both are empty until the pictures are made.
    """

    links: list[SharedPicture]
    search: list[str]


def get_shared_pictures(*, post: Post) -> SharedPictures:
    """Return the pictures of a story in the shapes that other sites ask for."""
    rows = {row.shape: row for row in list_share_pictures().filter(post=post)}
    links = [
        SharedPicture(
            url=absolute_url(row.image.url), width=row.width, height=row.height
        )
        for shape in (SharePicture.Shape.WIDE, SharePicture.Shape.UPRIGHT)
        if (row := rows.get(shape))
    ]
    search = [
        absolute_url(rows[shape].image.url)
        for shape in SHAPES_FOR_SEARCH
        if shape in rows
    ]
    return SharedPictures(links=links, search=search)
