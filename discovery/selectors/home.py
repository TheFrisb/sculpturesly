from collections.abc import Mapping
from dataclasses import dataclass, replace

from django.db.models import Q
from django.utils import timezone

from catalog.models import Category, CollectionGroup
from discovery.selectors.menu import Menu
from discovery.selectors.pages import (
    PageLink,
    get_page_link,
    get_page_photo,
    list_open_collections,
)
from discovery.selectors.season import get_season


@dataclass(frozen=True, slots=True)
class HomeLinks:
    """The links from the home page to the pages of pieces.

    entries are the themes, the collections of the menu and the index pages that list
    pieces, such as Gifts, with those of the season first. season holds a few more
    pages for the time of year.
    """

    entries: list[PageLink]
    season: list[PageLink]


def get_home_links(*, menu: Menu) -> HomeLinks:
    """Return the links of the home page for today.

    Args:
        menu: What get_menu returned for the header of the same page.
    """
    season = get_season(today=timezone.localdate())
    collections = list(
        list_open_collections().filter(Q(is_in_menu=True) | Q(slug__in=season.pages))
    )
    categories = Category.objects.filter(
        slug__in=season.pages, is_active=True, is_open=True
    ).select_related("cover")
    links = {
        page.slug: get_page_link(page=page) for page in (*collections, *categories)
    }
    entries = {theme.slug: theme.link for theme in menu.themes}
    entries |= {page.slug: links[page.slug] for page in collections if page.is_in_menu}
    entries |= _listing_groups(menu=menu)
    return HomeLinks(
        entries=[
            *_pick(entries, season.entries),
            *(link for slug, link in entries.items() if slug not in season.entries),
        ],
        season=_pick(links, season.pages),
    )


def _listing_groups(*, menu: Menu) -> dict[str, PageLink]:
    """Return the index pages that list pieces, each with a photo of one of these."""
    listed = {
        group.slug: group.listed_collection
        for group in CollectionGroup.objects.filter(
            listed_collection__isnull=False
        ).select_related("listed_collection__cover")
    }
    return {
        group.slug: replace(group.link, photo=get_page_photo(page=listed[group.slug]))
        for group in menu.groups
        if group.slug in listed
    }


def _pick(links: Mapping[str, PageLink], slugs: tuple[str, ...]) -> list[PageLink]:
    """Return the links with the given slugs in that order, without the missing ones."""
    return [links[slug] for slug in slugs if slug in links]
