from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Any

from django.db.models import Count, Exists, OuterRef, QuerySet

from catalog.models import (
    AttributeValue,
    Category,
    Collection,
    CollectionGroup,
    ProductAttributeValue,
    SearchEntry,
    SearchWord,
)
from catalog.selectors import get_value_collection_ids
from common.search import search_key
from discovery.selectors.filters import (
    COLOUR_KEY,
    KIND_KEY,
    MATERIAL_KEY,
    SOLD_AS_KEY,
    STYLE_KEY,
)
from discovery.selectors.pages import SUBJECT_KEY, Page

type PageModel = type[Category | Collection | CollectionGroup]
type LoadedPages = dict[tuple[PageModel, int], Page]

LANGUAGES = (SearchWord.Language.ENGLISH,)
NAMED_FILTERS = (
    KIND_KEY,
    SUBJECT_KEY,
    MATERIAL_KEY,
    STYLE_KEY,
    COLOUR_KEY,
    SOLD_AS_KEY,
)


@dataclass(frozen=True, slots=True)
class Place:
    """A page of pieces as a search knows it, before load_page reads the rest of it.

    parent_id is the theme of a subcategory, group the slug of the group that a
    collection belongs to, and stock the number of pieces in stock as last counted. An
    index page that lists no pieces has is_index.
    """

    model: PageModel
    pk: int
    name: str
    slug: str
    parent_id: int | None = None
    group: str = ""
    stock: int = 0
    is_index: bool = False


@dataclass(frozen=True, slots=True)
class Option:
    """A value of a filter: the key of the filter, its own, and its name."""

    pk: int
    key: str
    slug: str
    name: str


@dataclass(frozen=True, slots=True)
class Meaning:
    """What a word or a name stands for: a page, filters to set, or both.

    joined is the page when other words stand beside it. A meaning with neither names
    something that the shop does not have: nearest holds the ids of the search entries
    that come closest, and home the page where its pieces would stand.
    """

    name: str
    place: Place | None = None
    joined: Place | None = None
    options: tuple[Option, ...] = ()
    size_from_cm: int | None = None
    size_below_cm: int | None = None
    nearest: tuple[int, ...] = ()
    home: Place | None = None

    @property
    def is_size(self) -> bool:
        """Return whether it sets nothing but a size, as "large" does."""
        return self.is_stocked and not self.place and not self.options

    @property
    def is_plain(self) -> bool:
        """Return whether it stands for a page alone, without a filter to set."""
        return bool(
            self.place
            and not self.options
            and not self.size_from_cm
            and not self.size_below_cm
        )

    @property
    def is_general(self) -> bool:
        """Return whether it says little about a piece: a theme, or an index page."""
        if self.place is None or not self.is_plain:
            return self.is_size
        return self.place.model is CollectionGroup or (
            self.place.model is Category and self.place.parent_id is None
        )

    @property
    def is_stocked(self) -> bool:
        """Return whether it stands for something that the shop has."""
        return bool(
            self.place or self.options or self.size_from_cm or self.size_below_cm
        )


@dataclass(frozen=True, slots=True)
class Vocabulary:
    """The words that a search knows.

    meanings holds what every search_key stands for and texts how it is written, with
    longest the number of words in the longest one. unordered holds the phrases again
    with their words in alphabetical order. entries are the search entries by id, and
    values what the filter values stand for, by theirs. option_places holds the page
    of its own that a value has, by the value's id, and opened the page that a
    collection leads to instead of its own, by the collection's id.
    """

    meanings: dict[str, Meaning]
    unordered: dict[str, Meaning]
    texts: dict[str, str]
    longest: int
    entries: dict[int, Meaning]
    values: dict[int, Meaning]
    options: dict[int, Option]
    option_places: dict[int, Place]
    opened: dict[int, Place]

    def get_meaning(self, keys: Sequence[str]) -> Meaning | None:
        """Return what the words stand for together, in their order or in any other."""
        meaning = self.meanings.get(" ".join(keys))
        if meaning is None and len(keys) > 1:
            return self.unordered.get(" ".join(sorted(keys)))
        return meaning

    def final_place(self, place: Place) -> Place:
        """Return the page that place leads to, or place itself."""
        if place.model is Collection:
            return self.opened.get(place.pk, place)
        return place

    def get_place(self, meaning: Meaning) -> Place | None:
        """Return the page of a meaning that no filter narrows, or None."""
        if meaning.is_plain:
            return meaning.place
        if meaning.place is None and len(meaning.options) == 1:
            return self.option_places.get(meaning.options[0].pk)
        return None

    def leads_elsewhere(self, place: Place | None) -> bool:
        """Return whether place is a collection that opens another page."""
        return place is not None and self.final_place(place) != place

    def own_options(self, place: Place) -> list[Option]:
        """Return the filter values that a page stands for, such as brass and copper."""
        return [
            self.options[pk] for pk, page in self.option_places.items() if page == place
        ]


def read_vocabulary() -> Vocabulary:
    """Load every word and name that a search knows.

    A word of a search entry goes before the name of a page, and that before the name
    of a filter value. A value without a piece is not known, and an entry for nothing
    but such values names something that the shop does not have. A collection whose
    pieces stand on an index page is known by the name of that page alone.
    """
    categories = {
        pk: Place(
            model=Category,
            pk=pk,
            name=name,
            slug=slug,
            parent_id=parent_id,
            stock=stock,
        )
        for pk, name, slug, parent_id, stock in Category.objects.filter(is_active=True)
        .order_by("pk")
        .values_list("pk", "name", "slug", "parent_id", "stock_count")
    }
    groups = {}
    listed = {}
    for pk, name, slug, listed_id in CollectionGroup.objects.order_by("pk").values_list(
        "pk", "name", "slug", "listed_collection_id"
    ):
        groups[pk] = Place(
            model=CollectionGroup,
            pk=pk,
            name=name,
            slug=slug,
            is_index=listed_id is None,
        )
        listed[listed_id] = groups[pk]
    collections = {}
    leading = {}
    for pk, name, slug, group, stock, category_id, collection_id in (
        Collection.objects.filter(is_published=True)
        .order_by("pk")
        .values_list(
            "pk",
            "name",
            "slug",
            "group__slug",
            "stock_count",
            "opens_category_id",
            "opens_collection_id",
        )
    ):
        collections[pk] = Place(
            model=Collection,
            pk=pk,
            name=name,
            slug=slug,
            group=group or "",
            stock=stock,
        )
        leading[pk] = (category_id, collection_id)
    opened = {
        pk: listed.get(pk)
        or categories.get(category_id)
        or collections.get(collection_id)
        for pk, (category_id, collection_id) in leading.items()
    }
    options = _read_options()
    homes = {
        pk: categories[home] for pk, home in _kind_homes().items() if home in categories
    }
    entries = _read_entries(
        options=options, homes=homes, places=(categories, collections, groups)
    )
    meanings: dict[str, Meaning] = {}
    texts: dict[str, str] = {}
    for key, text, entry_id in (
        SearchWord.objects.filter(language__in=LANGUAGES)
        .order_by("pk")
        .values_list("key", "text", "entry_id")
    ):
        meanings.setdefault(key, entries[entry_id])
        texts.setdefault(key, text)
    pages = (
        *categories.values(),
        *groups.values(),
        *(place for pk, place in collections.items() if pk not in listed),
    )
    named = [Meaning(name=place.name, place=place) for place in pages]
    values = {
        pk: Meaning(name=option.name, place=homes.get(pk), options=(option,))
        for pk, option in options.items()
        if option.key in NAMED_FILTERS
    }
    for meaning in (*named, *values.values()):
        key = search_key(meaning.name)
        meanings.setdefault(key, meaning)
        texts.setdefault(key, meaning.name)
    unordered: dict[str, Meaning] = {}
    for key, meaning in meanings.items():
        if " " in key:
            unordered.setdefault(" ".join(sorted(key.split())), meaning)
    return Vocabulary(
        meanings=meanings,
        unordered=unordered,
        texts=texts,
        longest=max((key.count(" ") + 1 for key in meanings), default=0),
        entries=entries,
        values=values,
        options=options,
        option_places={
            value_id: collections[page_id]
            for value_id, page_id in get_value_collection_ids(value_ids=options).items()
        },
        opened={pk: place for pk, place in opened.items() if place is not None},
    )


def load_pages(*, places: Iterable[Place]) -> LoadedPages:
    """Load the pages of several places as load_page does, in one query per model."""
    places = list(places)
    found: LoadedPages = {}
    for model in (Category, Collection, CollectionGroup):
        ids = {place.pk for place in places if place.model is model}
        if ids:
            rows = _list_pages(model).in_bulk(ids)
            found |= {(model, pk): row for pk, row in rows.items()}
    return found


def _list_pages(model: PageModel) -> QuerySet[Any]:
    """Return the pages of a model with what their link and their address read."""
    if model is Category:
        return Category.objects.select_related("cover", "parent")
    if model is Collection:
        return Collection.objects.select_related(
            "cover", "group__attribute", "opens_category", "opens_collection"
        )
    return CollectionGroup.objects.select_related("listed_collection")


def load_page(*, place: Place) -> Page:
    """Load the page of a place, with what its link and its address read."""
    return _list_pages(place.model).get(pk=place.pk)


def _read_options() -> dict[int, Option]:
    """Return the filter values that a listed product has, by id."""
    held = ProductAttributeValue.objects.filter(
        value=OuterRef("pk"), product__is_published=True, product__is_adult=False
    )
    rows = AttributeValue.objects.filter(Exists(held), attribute__is_filterable=True)
    return {
        pk: Option(pk=pk, key=key, slug=slug, name=name)
        for pk, key, slug, name in rows.order_by("pk").values_list(
            "pk", "attribute__slug", "slug", "name"
        )
    }


def _read_entries(
    *,
    options: dict[int, Option],
    homes: dict[int, Place],
    places: tuple[dict[int, Place], ...],
) -> dict[int, Meaning]:
    """Return what every search entry means, by its id.

    An entry for kinds of piece without a page opens the category that holds them: all
    pieces have no filter for the kind.

    Args:
        homes: The category that holds most pieces of each kind, by value id.
        places: The pages by id: of categories, of collections and of groups.
    """
    categories, collections, groups = places
    named: dict[int, list[int]] = defaultdict(list)
    for entry_id, value_id in SearchEntry.values.through.objects.order_by(
        "pk"
    ).values_list("searchentry_id", "attributevalue_id"):
        named[entry_id].append(value_id)
    nearest: dict[int, list[int]] = defaultdict(list)
    for entry_id, other_id in SearchEntry.nearest.through.objects.order_by(
        "pk"
    ).values_list("from_searchentry_id", "to_searchentry_id"):
        nearest[entry_id].append(other_id)
    entries = {}
    for (
        pk,
        name,
        category_id,
        collection_id,
        group_id,
        *sizes,
    ) in SearchEntry.objects.order_by("pk").values_list(
        "pk",
        "name",
        "category_id",
        "collection_id",
        "group_id",
        "size_from_cm",
        "size_below_cm",
    ):
        joined = collections.get(collection_id)
        place = categories.get(category_id) or joined or groups.get(group_id)
        held = tuple(options[value] for value in named[pk] if value in options)
        if place is None and held and all(row.key == KIND_KEY for row in held):
            place = homes.get(held[0].pk)
        is_gone = bool(named[pk]) and not held
        is_page = place is not None and not named[pk] and not any(sizes)
        entries[pk] = Meaning(
            name=place.name if is_page else name,
            place=None if is_gone else place,
            joined=None if is_gone else joined,
            options=held,
            size_from_cm=None if is_gone else sizes[0],
            size_below_cm=None if is_gone else sizes[1],
            nearest=tuple(nearest[pk]),
            home=place if is_gone else None,
        )
    return entries


def _kind_homes() -> dict[int, int]:
    """Return the id of the category that holds most pieces of each kind, by value."""
    rows = (
        ProductAttributeValue.objects.filter(
            value__attribute__slug=KIND_KEY, product__category__is_active=True
        )
        .values_list("value_id", "product__category_id")
        .annotate(held=Count("pk"))
        .order_by("-held")
    )
    homes: dict[int, int] = {}
    for value_id, category_id, _ in rows:
        homes.setdefault(value_id, category_id)
    return homes
