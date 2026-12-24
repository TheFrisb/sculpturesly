from collections import defaultdict
from dataclasses import dataclass, replace
from typing import Any

from django.db.models import OuterRef, Subquery
from django.urls import reverse

from catalog.models import Category, Collection, CollectionGroup, CollectionLine
from discovery.selectors.pages import (
    LinkSection,
    PageLink,
    add_filters,
    get_all_label,
    get_line_filters,
    get_page_link,
    get_page_url,
    list_open_collections,
    read_theme_links,
)

MENU_COLLECTIONS = 10


@dataclass(frozen=True, slots=True)
class MenuTheme:
    """A theme of the menu with its subcategories and the collections that share it.

    description is the sentence under its headline, and all_label names the link to all
    of its pieces.
    """

    slug: str
    link: PageLink
    description: str
    all_label: str
    subcategories: list[PageLink]
    collections: list[PageLink]


@dataclass(frozen=True, slots=True)
class MenuGroup:
    """An index page of the menu with the links that stand on it, without photos.

    all_label names the link to the index page.
    """

    slug: str
    link: PageLink
    all_label: str
    sections: list[LinkSection]


@dataclass(frozen=True, slots=True)
class Menu:
    """The entries of the menus.

    collections are those that stand in the menu by themselves, such as Bronze, and
    groups the index pages, such as By subject. Pages with too few pieces in stock are
    left out.
    """

    themes: list[MenuTheme]
    collections: list[PageLink]
    groups: list[MenuGroup]


@dataclass(frozen=True, slots=True)
class _Entry:
    """An open collection as the menu names it.

    short is its link under the name that the group leaves it, such as Under €50.
    """

    pk: int
    link: PageLink
    short: PageLink
    group_id: int | None
    section: str
    is_in_menu: bool


def get_menu() -> Menu:
    """Return the themes, collections and index pages that the menus list.

    Every page shows the menu, so only what has a photo there is loaded whole.
    """
    categories = list(
        Category.objects.filter(is_active=True, is_open=True).select_related("cover")
    )
    among_subcategories = list(
        list_open_collections()
        .filter(theme__isnull=False)
        .prefetch_related("lines__categories")
    )
    entries = _read_entries()
    named_by = defaultdict(set)
    for category_id, collection_id in Collection.listed_in.through.objects.values_list(
        "category_id", "collection_id"
    ):
        named_by[category_id].add(collection_id)
    return Menu(
        themes=[
            MenuTheme(
                slug=theme.slug,
                link=get_page_link(page=theme),
                description=theme.description,
                all_label=get_all_label(page=theme),
                subcategories=read_theme_links(
                    theme=theme,
                    subcategories=categories,
                    collections=among_subcategories,
                ),
                collections=[
                    entry.link for entry in entries if entry.pk in named_by[theme.pk]
                ][:MENU_COLLECTIONS],
            )
            for theme in categories
            if theme.parent_id is None
        ],
        collections=[entry.link for entry in entries if entry.is_in_menu],
        groups=_read_groups(entries),
    )


def _read_groups(entries: list[_Entry]) -> list[MenuGroup]:
    """Return the groups that have an entry, each with its entries by section."""
    sections = defaultdict(lambda: defaultdict(list))
    for entry in entries:
        sections[entry.group_id][entry.section].append(entry.short)
    return [
        MenuGroup(
            slug=group.slug,
            link=PageLink(
                name=group.name,
                url=get_page_url(page=group),
                line=group.menu_line,
                photo=None,
            ),
            all_label=get_all_label(page=group),
            sections=[
                LinkSection(name=name, links=links)
                for name, links in sections[group.pk].items()
            ],
        )
        for group in CollectionGroup.objects.all()
        if group.pk in sections
    ]


def _read_entries() -> list[_Entry]:
    """Return the open collections in their order, as plain rows of the database.

    One whose pieces stand on an index page is left out: that page is its link.
    """
    line = CollectionLine.objects.filter(collection=OuterRef("pk"))
    listed = CollectionGroup.objects.filter(listed_collection__isnull=False)
    rows = (
        Collection.objects.filter(is_published=True, is_open=True)
        .exclude(pk__in=listed.values("listed_collection"))
        .annotate(
            price_below=Subquery(line.values("price_below")[:1]),
            is_in_stock=Subquery(line.values("is_in_stock")[:1]),
        )
        .values_list(
            "pk",
            "name",
            "short_name",
            "slug",
            "menu_line",
            "group_id",
            "section",
            "is_in_menu",
            "opens_category__slug",
            "opens_category__is_active",
            "opens_collection__slug",
            "opens_collection__is_published",
            "price_below",
            "is_in_stock",
            named=True,
        )
    )
    entries = []
    for row in rows:
        link = PageLink(
            name=row.name, url=_get_url(row), line=row.menu_line, photo=None
        )
        entries.append(
            _Entry(
                pk=row.pk,
                link=link,
                short=replace(link, name=row.short_name or row.name),
                group_id=row.group_id,
                section=row.section,
                is_in_menu=row.is_in_menu,
            )
        )
    return entries


def _get_url(row: Any) -> str:
    """Return the address of a row of _read_entries, as get_page_url gives it."""
    if row.opens_category__is_active:
        url = reverse("shop:category", args=[row.opens_category__slug])
    elif row.opens_collection__is_published:
        url = reverse("shop:collection", args=[row.opens_collection__slug])
    else:
        return reverse("shop:collection", args=[row.slug])
    filters = get_line_filters(price_below=row.price_below, is_in_stock=row.is_in_stock)
    return add_filters(url=url, filters=filters)
