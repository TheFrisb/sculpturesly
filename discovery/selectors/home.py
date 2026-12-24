from collections.abc import Mapping
from dataclasses import dataclass, replace

from django.db.models import Q
from django.utils import timezone

from catalog.models import Category, CollectionGroup
from discovery.selectors.menu import Menu
from discovery.selectors.pages import (
    ROOMS_GROUP,
    SUBJECTS_GROUP,
    PageLink,
    get_page_link,
    get_page_photo,
    list_open_collections,
)
from discovery.selectors.season import get_season

HOME_SUBJECTS = 8


@dataclass(frozen=True, slots=True)
class HomeLinks:
    """The links from the home page to the pages of pieces.

    entries are the themes, the collections of the menu and the index pages that list
    pieces, such as Gifts, with those of the season first. season holds a few more
    pages for the time of year. subjects are the first by their place on the home page;
    all_subjects and all_rooms open the index pages, or are None while these are empty.
    """

    entries: list[PageLink]
    season: list[PageLink]
    subjects: list[PageLink]
    all_subjects: PageLink | None
    all_rooms: PageLink | None


def get_home_links(*, menu: Menu) -> HomeLinks:
    """Return the links of the home page for today.

    Args:
        menu: What get_menu returned for the header of the same page.
    """
    season = get_season(today=timezone.localdate())
    collections = list(
        list_open_collections().filter(
            Q(is_in_menu=True) | Q(home_order__isnull=False) | Q(slug__in=season.pages)
        )
    )
    categories = Category.objects.filter(
        slug__in=season.pages, is_active=True, is_open=True
    ).select_related("cover")
    links = {
        page.slug: get_page_link(page=page) for page in (*collections, *categories)
    }
    subjects = sorted(
        (page for page in collections if page.home_order is not None),
        key=lambda page: page.home_order or 0,
    )
    entries = {theme.slug: theme.link for theme in menu.themes}
    entries |= {page.slug: links[page.slug] for page in collections if page.is_in_menu}
    entries |= _listing_groups(menu=menu)
    groups = {
        group.slug: replace(group.link, name=group.all_label) for group in menu.groups
    }
    return HomeLinks(
        entries=[
            *_pick(entries, season.entries),
            *(link for slug, link in entries.items() if slug not in season.entries),
        ],
        season=_pick(links, season.pages),
        subjects=[links[page.slug] for page in subjects[:HOME_SUBJECTS]],
        all_subjects=groups.get(SUBJECTS_GROUP),
        all_rooms=groups.get(ROOMS_GROUP),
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
