from dataclasses import dataclass, replace

from django.db.models import Q
from django.utils import timezone

from catalog.models import Category, Collection, CollectionGroup, Product
from discovery.selectors.menu import Menu
from discovery.selectors.pages import (
    PageLink,
    get_all_label,
    get_page_link,
    get_page_photo,
    list_open_collections,
)
from discovery.selectors.season import get_season
from suppliers.selectors import count_in_stock

WALL_THEMES = ("mirrors-wall-decor",)


@dataclass(frozen=True, slots=True)
class HomeTheme:
    """A theme on the home page.

    cutout is the address of its photo cropped to the piece when that photo is a
    cut-out, or else "", and hangs says whether the pieces of the theme hang on a wall.
    """

    link: PageLink
    cutout: str
    hangs: bool


@dataclass(frozen=True, slots=True)
class HomeLinks:
    """The links from the home page to the pages of pieces.

    entries are the themes, the collections of the menu and the index pages that list
    pieces, such as Gifts, with those of the season first. themes are the themes among
    them, and others the rest under the label of the whole page, such as All gifts.
    season holds a few more pages for the time of year, which season_lead introduces.
    total is the number of pieces in stock.
    """

    entries: list[PageLink]
    themes: list[HomeTheme]
    others: list[PageLink]
    season: list[PageLink]
    season_lead: str
    total: int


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
    pages = {page.slug: page for page in (*collections, *categories)}
    links = {slug: get_page_link(page=page) for slug, page in pages.items()}
    entries = {theme.slug: theme.link for theme in menu.themes}
    entries |= {page.slug: links[page.slug] for page in collections if page.is_in_menu}
    groups = _listing_groups(menu=menu)
    entries |= groups
    order = [slug for slug in season.entries if slug in entries]
    order += [slug for slug in entries if slug not in season.entries]
    themes = {theme.slug for theme in menu.themes}
    cutouts = _read_cutouts(menu=menu)
    labels = {group.slug: group.all_label for group in menu.groups}
    return HomeLinks(
        entries=[entries[slug] for slug in order],
        themes=[
            HomeTheme(
                link=entries[slug],
                cutout=cutouts.get(slug, ""),
                hangs=slug in WALL_THEMES,
            )
            for slug in order
            if slug in themes
        ],
        others=[
            *(replace(link, name=labels[slug]) for slug, link in groups.items()),
            *(
                replace(links[page.slug], name=get_all_label(page=page))
                for page in collections
                if page.is_in_menu
            ),
        ],
        season=_name_season([pages[slug] for slug in season.pages if slug in pages]),
        season_lead=season.lead,
        total=count_in_stock(
            products=Product.objects.filter(is_published=True, is_adult=False)
        ),
    )


def _name_season(pages: list[Category | Collection]) -> list[PageLink]:
    """Return the links of the season, under short names when one group holds all."""
    groups = {getattr(page, "group_id", None) for page in pages}
    is_short = len(groups) == 1 and None not in groups
    return [
        get_page_link(
            page=page, name=getattr(page, "short_name", "") if is_short else ""
        )
        for page in pages
    ]


def _read_cutouts(*, menu: Menu) -> dict[str, str]:
    """Return the trimmed photo of each theme whose photo is a cut-out, by slug."""
    plain = [
        theme.slug
        for theme in menu.themes
        if theme.link.photo and not theme.link.photo.is_styled
    ]
    themes = Category.objects.filter(slug__in=plain, cover__isnull=False)
    return {
        theme.slug: theme.cover.trimmed.url for theme in themes.select_related("cover")
    }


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
