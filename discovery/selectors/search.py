from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from difflib import SequenceMatcher, get_close_matches
from enum import StrEnum

from django.contrib.postgres.search import (
    SearchQueryCombinable,
    SearchRank,
    TrigramWordSimilarity,
)
from django.db.models import F, FloatField, Q, QuerySet, Value
from django.db.models.functions import Cast
from django.urls import reverse

from catalog.models import (
    AttributeValue,
    Category,
    Collection,
    CollectionGroup,
    Product,
    ProductAttributeValue,
)
from catalog.selectors import (
    FEATURED,
    SORTS,
    get_category_branch_ids,
    list_products,
)
from common.search import search_key, search_keys, search_words, text_query
from discovery.selectors.filters import (
    CATEGORY_KEY,
    KIND_KEY,
    MATERIAL_KEY,
    STYLE_KEY,
    filter_products,
)
from discovery.selectors.help_pages import suggest_help
from discovery.selectors.measures import name_measures, read_measures
from discovery.selectors.pages import (
    ROOMS_GROUP,
    SUBJECT_KEY,
    Page,
    PageLink,
    add_filters,
    get_collection_product_ids,
    get_opened_filters,
    get_page_photo,
    get_page_url,
    list_page_products,
)
from discovery.selectors.ranges import SIZE_KEY, get_option
from discovery.selectors.vocabulary import (
    LoadedPages,
    Meaning,
    Option,
    Place,
    Vocabulary,
    load_page,
    load_pages,
    read_vocabulary,
)
from suppliers.selectors import annotate_sold_out, count_in_stock

SEARCH_DEFAULT_SORT = "relevance"
SEARCH_SORTS = {SEARCH_DEFAULT_SORT: (F("rank").desc(), *FEATURED), **SORTS}
MIN_KNOWN_LETTERS = 4
MIN_LIKENESS = 0.8
MAX_ALIKE = 5
MIN_NAME_LIKENESS = 0.4
NEAREST_PAGES = 4
NEAREST_PRODUCTS = 4
TELLING_PIECES = 24
NO_OPTION = "-"


class SearchStep(StrEnum):
    """How a search was answered."""

    PAGE = "page"
    NAMES = "names"
    PIECES = "pieces"
    SPELLING = "spelling"
    NOTHING = "nothing"


@dataclass(frozen=True, slots=True)
class SearchTarget:
    """A page and the filters a search sets on it. page is None for all pieces."""

    name: str
    page: Page | None
    selected: dict[str, list[str]]

    @property
    def url(self) -> str:
        """Return the address of the page with the filters set."""
        url = (
            reverse("shop:catalog")
            if self.page is None
            else get_page_url(page=self.page)
        )
        return add_filters(url=url, filters=self.selected)

    @property
    def link(self) -> PageLink:
        """Return the link to the page, with its photo when no filter is set."""
        page = self.page
        photo = None
        if isinstance(page, Category | Collection) and not self.selected:
            photo = get_page_photo(page=page)
        return PageLink(name=self.name, url=self.url, line="", photo=photo)


@dataclass(frozen=True, slots=True)
class SearchAnswer:
    """What a search opens.

    target is the page that answers it, or None when products are the answer. These
    are the pieces that hold every word, with those of the page. text is the search
    without the price and the size, which measures holds as filters and which products
    fit. A corrected search has the words it was read as in read_as, and the ones that
    match nothing in misspelt. also are other pages the words can mean, and nearest the
    pages to offer when nothing matches. telling holds the words that belong to a few
    pieces only, such as greyhound on Dogs. is_separable is False when text with
    measures set as filters would open other pieces than the products.
    """

    step: SearchStep
    query: str
    text: str
    measures: dict[str, list[str]]
    target: SearchTarget | None
    products: QuerySet[Product]
    also: list[PageLink]
    nearest: list[SearchTarget]
    telling: list[str]
    help: PageLink | None
    read_as: str = ""
    misspelt: str = ""
    is_separable: bool = True


@dataclass(frozen=True, slots=True)
class Phrase:
    """Words of a search that mean something together, by their search_keys."""

    meaning: Meaning
    keys: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Finding:
    """What a search finds: a page, or pieces, or neither.

    The fields are those of the SearchAnswer that it becomes. phrases are the words
    with a meaning. within are the products of the page of target, None without one.
    """

    phrases: list[Phrase]
    measures: dict[str, list[str]]
    text: str
    target: SearchTarget | None
    products: QuerySet[Product]
    step: SearchStep
    read_as: str = ""
    misspelt: str = ""
    within: QuerySet[Product] | None = None


@dataclass(frozen=True, slots=True)
class _Part:
    """What one meaning brings to a page: the page itself, filters to set, or both.

    place is a category or a page that a rule fills. The page of a filter value, such
    as Horses, counts as that value.
    """

    name: str
    place: Place | None = None
    options: tuple[Option, ...] = ()


def read_search(*, query: str, is_literal: bool = False) -> SearchAnswer:
    """Find what answers a search: a page, a page with filters, or pieces.

    A search made only of names and other words the shop knows opens a page: that of
    the subject, or else the category, the style or the material, with what the other
    words say set as filters. A number with € or cm sets the price or the size. Any
    other search is answered by the pieces that hold every word. When there are none,
    the closest known word takes the place of one that is not known, and the search
    is read again, unless is_literal.
    """
    vocabulary = read_vocabulary()
    finding = look_up(query=query, vocabulary=vocabulary)
    if finding.step == SearchStep.NOTHING and not is_literal:
        finding = correct(query=query, finding=finding, vocabulary=vocabulary)
    also: list[SearchTarget] = []
    nearest: list[SearchTarget] = []
    if finding.step == SearchStep.NOTHING:
        nearest = list_nearest_targets(
            meanings=[phrase.meaning for phrase in finding.phrases],
            vocabulary=vocabulary,
        )
    elif finding.step == SearchStep.PAGE:
        others = finding.phrases[0].meaning.nearest
        also = open_targets(
            readings=([vocabulary.entries[pk]] for pk in others),
            vocabulary=vocabulary,
            limit=NEAREST_PAGES,
        )
    return SearchAnswer(
        step=SearchStep.SPELLING if finding.read_as else finding.step,
        query=query,
        text=finding.text,
        measures=finding.measures,
        target=finding.target,
        products=finding.products,
        also=[target.link for target in also],
        nearest=nearest,
        telling=_telling(finding=finding),
        help=suggest_help(query=query),
        read_as=finding.read_as,
        misspelt=finding.misspelt,
        is_separable=(finding.target is not None and not is_literal)
        or _is_separable(finding=finding, is_literal=is_literal, vocabulary=vocabulary),
    )


def holds_words(*, words: Sequence[str]) -> Q:
    """Return the condition for products with all of words in name or description."""
    return Q(search_vector=text_query(words=words, is_typing=False, weights="AD"))


def list_nearest_products(*, targets: Sequence[SearchTarget]) -> list[Product]:
    """Return a few pieces in stock from the pages nearest to a search."""
    chosen: dict[int, Product] = {}
    share = -(-NEAREST_PRODUCTS // max(len(targets), 1))
    for target in targets:
        products = annotate_sold_out(products=list_target_products(target=target))
        fresh = products.filter(is_sold_out=False).exclude(pk__in=chosen)
        chosen.update({row.pk: row for row in fresh.order_by(*FEATURED)[:share]})
    return list(chosen.values())[:NEAREST_PRODUCTS]


def list_nearest_targets(
    *, meanings: Iterable[Meaning], vocabulary: Vocabulary
) -> list[SearchTarget]:
    """Return the open pages that come closest to a search without a match.

    They are those that the search entries for something the shop does not have name,
    then the pages of the other meanings.
    """
    nearest, others = [], []
    for meaning in meanings:
        if meaning.is_stocked:
            others.extend([] if meaning.is_size else [meaning])
            continue
        nearest += [vocabulary.entries[pk] for pk in meaning.nearest]
        if meaning.home is not None:
            nearest.append(Meaning(name=meaning.home.name, place=meaning.home))
    return open_targets(
        readings=([meaning] for meaning in (*nearest, *others)),
        vocabulary=vocabulary,
        limit=NEAREST_PAGES,
    )


def look_up(*, query: str, vocabulary: Vocabulary) -> Finding:
    """Read a search as it is typed, and find its page or its pieces.

    A name goes before the numbers in it: "Gifts €50 to €100" is a page. The words that
    mean nothing in the shop are looked for among the pieces of the page that the
    others stand for, and all of them together in every piece. A page without a piece in
    stock within the numbers does not answer the search.
    """
    measures, text = read_measures(query=query)
    if text != query and vocabulary.get_meaning(search_keys(query)):
        measures, text = {}, query
    phrases, unknown = read_phrases(text=text, vocabulary=vocabulary)
    known = _without_groups(
        meanings=[row.meaning for row in phrases if row.meaning.is_stocked]
    )
    left = {key for row in phrases if not row.meaning.is_stocked for key in row.keys}
    left.update(unknown)
    target = combine(meanings=known, measures=measures, vocabulary=vocabulary)
    if target is not None and len(known) == 1:
        target = _add_limits(target=target, meaning=known[0], vocabulary=vocabulary)
    within = list_target_products(target=target) if target else None
    if within is not None and not (
        count_in_stock(products=within) if measures else within.exists()
    ):
        target = within = None
    absent = _list_absent(text=text, phrases=phrases, vocabulary=vocabulary)
    products = _find_products(text=text, within=within, left=left, absent=absent)
    if target is not None and not left:
        is_page = len(phrases) == 1 and not measures
        step = SearchStep.PAGE if is_page else SearchStep.NAMES
    else:
        target = None
        step = SearchStep.PIECES if products.exists() else SearchStep.NOTHING
    if measures:
        products = filter_products(products=products, selected=measures)
    return Finding(
        phrases=phrases,
        measures=measures,
        text=text,
        target=target,
        products=products,
        step=step,
        within=within if target is not None else None,
    )


def _is_separable(
    *, finding: Finding, is_literal: bool, vocabulary: Vocabulary
) -> bool:
    """Return whether the price and the size can be filters beside the other words.

    They cannot when the other words alone open a list without the pieces that the
    search finds. Bowl under €50 finds the baskets and bird baths with a bowl, and the
    page that bowl opens holds dearer ones only.
    """
    if not finding.measures or not finding.text:
        return True
    alone = look_up(query=finding.text, vocabulary=vocabulary)
    if alone.target is None or is_literal:
        opened = filter_products(products=alone.products, selected=finding.measures)
    else:
        selected = {**alone.target.selected, **finding.measures}
        opened = list_target_products(target=replace(alone.target, selected=selected))
    return count_in_stock(products=opened) == count_in_stock(products=finding.products)


def correct(*, query: str, finding: Finding, vocabulary: Vocabulary) -> Finding:
    """Return what a search finds with its spelling corrected.

    A word is misspelt when no name and no other word holds it, and neither does a
    piece or a help page. The known words that it joins take its place, as in tablelamp,
    or else the closest known one. When that finds nothing either, the finding stays,
    with the phrases of the corrected words, so that chandeleir leads to the same
    nearest pages as chandelier.
    """
    known: dict[str, str] = {}
    joined: dict[str, str] = {}
    for text in vocabulary.texts.values():
        words = search_words(text)
        joined.setdefault(search_key("".join(words)), " ".join(words))
        for word in words:
            known.setdefault(search_key(word), word)
    read, misspelt = [], []
    for word in query.split():
        key = search_key(word)
        if (
            len(key) >= MIN_KNOWN_LETTERS
            and key.isalpha()
            and key not in known
            and suggest_help(query=word) is None
            and not _is_held(word=word)
            and (closest := joined.get(key) or _closest(word=word.lower(), known=known))
        ):
            misspelt.append(word)
            word = closest
        read.append(word)
    if not misspelt:
        return finding
    read_as = " ".join(read)
    second = look_up(query=read_as, vocabulary=vocabulary)
    if second.step == SearchStep.NOTHING:
        return replace(finding, phrases=second.phrases)
    return replace(second, read_as=read_as, misspelt=" ".join(misspelt))


def combine(
    *,
    meanings: Sequence[Meaning],
    measures: Mapping[str, list[str]],
    vocabulary: Vocabulary,
    loaded: LoadedPages | None = None,
) -> SearchTarget | None:
    """Return the page that meanings open together, or None when there is none.

    A page that a rule fills, such as Living room, can only be the page itself, and
    Gifts gives way to another one: a garden gift opens Garden & terrace. Such a page
    gives way in turn when it holds nothing of the rest, and a room to every kind
    of piece: a bathroom mirror opens Mirrors, and a study clock Clocks. Then come the
    subject, the category, the style and the material; what does not become the page is
    set as a filter. Unrelated categories have no page together.

    Args:
        loaded: Pages that are at hand, which are then not read again.
    """
    if len(meanings) > 1 or measures:
        meanings = [row for row in meanings if not (row.place and row.place.is_index)]
    parts = _read_parts(meanings=meanings, vocabulary=vocabulary)
    chosen = {**_read_chosen(meanings=meanings, parts=parts), **measures}
    parts += [_Part(name=name) for name in name_measures(measures=measures)]
    places = {part.place for part in parts if part.place is not None}
    groups = {place for place in places if place.model is CollectionGroup}
    ruled = {place for place in places if place.model is Collection} or groups
    if len(ruled) > 1:
        return None
    if ruled:
        place = ruled.pop()
        parts = [part for part in parts if part.place not in groups - {place}]
        target = _on_page(parts=parts, place=place, chosen=chosen, loaded=loaded)
        others = [replace(row, joined=None) for row in meanings if row.place != place]
        is_kind = place.group == ROOMS_GROUP and KIND_KEY in chosen
        if others and (is_kind or not list_target_products(target=target).exists()):
            other = combine(meanings=others, measures=measures, vocabulary=vocabulary)
            return other or target
        return target
    for key in (SUBJECT_KEY, CATEGORY_KEY, STYLE_KEY, MATERIAL_KEY):
        if key == CATEGORY_KEY and places:
            return _on_category(parts=parts, chosen=chosen, loaded=loaded)
        opened = _option_place(key=key, parts=parts, vocabulary=vocabulary)
        if opened is None:
            continue
        place = vocabulary.final_place(opened)
        if place.model is Category and places:
            continue
        own = {*vocabulary.own_options(opened), *vocabulary.own_options(place)}
        rest = [
            slug for slug in chosen[key] if slug not in {option.slug for option in own}
        ]
        chosen = _without(chosen, key) | ({key: rest} if rest else {})
        parts = [
            part
            for part in parts
            if part.place or not part.options or not own.issuperset(part.options)
        ]
        if key == SUBJECT_KEY and place.model is Collection:
            chosen = _set_kinds(parts=parts, place=place, chosen=chosen)
        elif place.model is not Category:
            return _on_page(parts=parts, place=place, chosen=chosen, loaded=loaded)
        return _open(parts=parts, place=place, chosen=chosen, loaded=loaded)
    if not chosen:
        return None
    name = ", ".join(part.name for part in parts)
    return SearchTarget(
        name=name if meanings else f"All pieces: {name}", page=None, selected=chosen
    )


def open_targets(
    *,
    readings: Iterable[Sequence[Meaning]],
    vocabulary: Vocabulary,
    limit: int,
    loaded: LoadedPages | None = None,
) -> list[SearchTarget]:
    """Return the first open pages with a piece that readings lead to, each once.

    Args:
        readings: What each of the pages has to stand for: one meaning, or several
            together. The pages of the first ones are loaded at once.
        loaded: As for combine.
    """
    targets: dict[str, SearchTarget] = {}
    readings = list(readings)
    loaded = dict(loaded or {})
    first = [
        vocabulary.final_place(place)
        for meanings in readings[:limit]
        if len(meanings) == 1 and (place := vocabulary.get_place(meanings[0]))
    ]
    loaded |= load_pages(
        places=[row for row in first if (row.model, row.pk) not in loaded]
    )
    for meanings in readings:
        if len(targets) >= limit:
            break
        target = combine(
            meanings=meanings, measures={}, vocabulary=vocabulary, loaded=loaded
        )
        if target is None or target.url in targets:
            continue
        page = target.page
        if isinstance(page, Category | Collection) and not page.is_open:
            continue
        if len(meanings) == 1:
            targets[target.url] = _add_limits(
                target=target, meaning=meanings[0], vocabulary=vocabulary
            )
        elif list_target_products(target=target).exists():
            targets[target.url] = target
    return list(targets.values())


def read_phrases(
    *, text: str, vocabulary: Vocabulary
) -> tuple[list[Phrase], list[str]]:
    """Return the phrases that a search is made of, and the keys of its other words.

    The longest phrases are read first, and in any order of their words: a statue for
    the garden is a garden statue.
    """
    keys = search_keys(text)
    places: list[Phrase | None] = [None] * len(keys)
    is_read = [False] * len(keys)
    for length in range(min(vocabulary.longest, len(keys)), 0, -1):
        for start in range(len(keys) - length + 1):
            span = slice(start, start + length)
            meaning = vocabulary.get_meaning(keys[span])
            if meaning is not None and not any(is_read[span]):
                places[start] = Phrase(meaning=meaning, keys=tuple(keys[span]))
                is_read[span] = [True] * length
    return (
        [phrase for phrase in places if phrase is not None],
        [key for key, read in zip(keys, is_read, strict=True) if not read],
    )


def _without_groups(*, meanings: Sequence[Meaning]) -> list[Meaning]:
    """Return meanings without the group that one of the others belongs to.

    A horse gift for my wife is one of Gifts with horses, and Gifts says no more.
    """
    named = {row.place.group for row in meanings if row.place is not None}
    return [
        row
        for row in meanings
        if row.place is None
        or row.place.model is not CollectionGroup
        or row.place.slug not in named
    ]


def _list_absent(
    *, text: str, phrases: Sequence[Phrase], vocabulary: Vocabulary
) -> list[str]:
    """Return the words of text for something that the shop does not have.

    One that goes on is not among them: "mar" can become marble as well as Mars.
    """
    absent = {key for row in phrases if not row.meaning.is_stocked for key in row.keys}
    return [
        word
        for word in search_words(text)
        if search_key(word) in absent
        and vocabulary.texts.get(search_key(word), "").lower() != f"{word}s"
    ]


def _add_limits(
    *, target: SearchTarget, meaning: Meaning, vocabulary: Vocabulary
) -> SearchTarget:
    """Return a target with the filters that a collection sets on the page it opens.

    "Gifts with horses" opens Horses up to €200, as its link does. What the search
    itself sets goes before that.
    """
    place = meaning.place
    if place is None or not vocabulary.leads_elsewhere(place):
        return target
    limits = get_opened_filters(page=load_page(place=place))
    if not limits:
        return target
    title = target.page.name if target.page is not None else ""
    return replace(
        target,
        name=f"{meaning.name}{target.name.removeprefix(title)}",
        selected={**limits, **target.selected},
    )


def _read_parts(*, meanings: Sequence[Meaning], vocabulary: Vocabulary) -> list[_Part]:
    """Return what each of meanings brings to the page that they open together.

    One that stands for a page alone goes by the name of the page.
    """
    is_joined = sum(not meaning.is_size for meaning in meanings) > 1
    parts = []
    for meaning in meanings:
        name, options = meaning.name, meaning.options
        place = (meaning.joined if is_joined else None) or meaning.place
        if place is not None:
            place = vocabulary.final_place(place)
            if meaning.is_plain:
                name = place.name
            if own := vocabulary.own_options(place):
                place, options = None, (*options, *own)
        parts.append(_Part(name=name, place=place, options=options))
    return parts


def _read_chosen(
    *, meanings: Sequence[Meaning], parts: Sequence[_Part]
) -> dict[str, list[str]]:
    """Return the filters that meanings set, before one of them becomes the page."""
    chosen: dict[str, list[str]] = {}
    for option in dict.fromkeys(row for part in parts for row in part.options):
        chosen.setdefault(option.key, []).append(option.slug)
    for meaning in meanings:
        if meaning.size_from_cm or meaning.size_below_cm:
            option = get_option(low=meaning.size_from_cm, high=meaning.size_below_cm)
            chosen[SIZE_KEY] = [option]
    return chosen


def _find_products(
    *,
    text: str,
    within: QuerySet[Product] | None,
    left: set[str],
    absent: Sequence[str],
) -> QuerySet[Product]:
    """Return the listed products that hold every word of text, and those of within.

    The words are looked for in the name, the kind of piece, the values of the filters
    that have pages, and the description. They match as whole words, or the last one
    by its beginning when nothing holds them all.

    Args:
        within: The products of the page that the known words stand for, or None.
        left: The search_key of each word without a meaning. A product of within
            counts when it holds these.
        absent: The words for something that the shop does not have. A product counts
            only when it holds them as they are written, which the index cannot tell:
            painted is no painting, and marble is not Mars.

    Returns:
        A list_products queryset with rank as an alias, so that SEARCH_SORTS can order
        by it while counts do not compute it.
    """
    words = search_words(text)
    if not words:
        products = list_products().none() if within is None else within
        return products.alias(rank=Cast(Value(0), FloatField()))
    query = text_query(words=words, is_typing=False)
    holding = Q(search_vector=query)
    if within is not None:
        if others := [word for word in words if search_key(word) in left]:
            within = within.filter(
                search_vector=text_query(words=others, is_typing=False)
            )
        holding |= Q(pk__in=within.order_by().values("pk"))
    written = Q()
    for word in absent:
        pattern = rf"\y{word.removesuffix('s')}s?\y"
        written &= Q(name__iregex=pattern) | Q(description__iregex=pattern)
    found = _ranked(holding=holding & written, query=query)
    if (within is not None and not left) or found.exists():
        return found
    query = text_query(words=words)
    return _ranked(holding=Q(search_vector=query) & written, query=query)


def _ranked(*, holding: Q, query: SearchQueryCombinable) -> QuerySet[Product]:
    """Return the listed products that fit a condition, with their rank for query."""
    return (
        list_products()
        .filter(holding)
        .alias(rank=SearchRank(F("search_vector"), query))
    )


def list_target_products(*, target: SearchTarget) -> QuerySet[Product]:
    """Return the listed products of a page with its filters set."""
    products = list_page_products(page=target.page)
    if not target.selected:
        return products
    return filter_products(products=products, selected=target.selected)


def _option_place(
    *, key: str, parts: Iterable[_Part], vocabulary: Vocabulary
) -> Place | None:
    """Return the page that one of parts opens through its values of a filter.

    The values of one part are alternatives: farm animals are cows, pigs or roosters.
    They have a page only when they share one. Of several subjects the first is the
    page; several styles or materials have none.
    """
    places: list[Place] = []
    for part in parts:
        found = {
            vocabulary.option_places.get(option.pk)
            for option in part.options
            if option.key == key
        }
        if len(found) == 1:
            places.extend(place for place in found if place is not None)
    if key != SUBJECT_KEY and len(set(places)) > 1:
        return None
    return places[0] if places else None


def _on_category(
    *,
    parts: Sequence[_Part],
    chosen: Mapping[str, list[str]],
    loaded: LoadedPages | None = None,
) -> SearchTarget | None:
    """Return the deepest category of parts as the page, or None for unrelated ones."""
    places = dict.fromkeys(part.place for part in parts if part.place is not None)
    parents = {place.parent_id for place in places}
    over = {place for place in places if place.pk in parents}
    if len(places) - len(over) != 1:
        return _showing_group(parts=parts, chosen=chosen)
    return _open(
        parts=[part for part in parts if part.place not in over],
        place=next(place for place in places if place not in over),
        chosen=chosen,
        loaded=loaded,
    )


def _showing_group(
    *, parts: Sequence[_Part], chosen: Mapping[str, list[str]]
) -> SearchTarget | None:
    """Return a category with the subjects of another one set on it.

    Animals and Birds are categories of sculptures, and groups of the subjects that a
    fountain can show too: an animal fountain opens Fountains with every animal there.
    None unless one of parts, and only one, is such a category.
    """
    groups = AttributeValue.objects.filter(attribute__slug=SUBJECT_KEY).values("group")
    names = set(
        Category.objects.filter(
            pk__in=[part.place.pk for part in parts if part.place is not None],
            name__in=groups,
        ).values_list("name", flat=True)
    )
    if len(names) != 1:
        return None
    name = names.pop()
    target = _on_category(
        parts=[
            _Part(name=name) if part.place and part.place.name == name else part
            for part in parts
        ],
        chosen=chosen,
    )
    if target is None:
        return None
    subjects = (
        ProductAttributeValue.objects.filter(
            value__attribute__slug=SUBJECT_KEY,
            value__group=name,
            product__in=list_target_products(target=target).values("pk"),
        )
        .order_by()
        .values_list("value__slug", flat=True)
        .distinct()
    )
    selected = {**target.selected, SUBJECT_KEY: sorted(subjects)}
    return replace(target, selected=selected) if subjects else None


def _on_page(
    *,
    parts: Sequence[_Part],
    place: Place,
    chosen: Mapping[str, list[str]],
    loaded: LoadedPages | None = None,
) -> SearchTarget:
    """Return a page that mixes themes, with categories set as its filter Category."""
    chosen = _without(chosen, KIND_KEY)
    slugs = dict.fromkeys(
        part.place.slug
        for part in parts
        if part.place is not None and part.place.model is Category
    )
    if slugs:
        chosen[CATEGORY_KEY] = list(slugs)
    return _open(parts=parts, place=place, chosen=chosen, loaded=loaded)


def _set_kinds(
    *, parts: Sequence[_Part], place: Place, chosen: dict[str, list[str]]
) -> dict[str, list[str]]:
    """Return chosen for the page of a subject, with categories set as their kinds.

    A category without a piece of the subject sets NO_OPTION, which leaves none.
    """
    named = [
        part.place.pk for part in parts if part.place is not None and not part.options
    ]
    if not named:
        return chosen
    subject = Collection.objects.get(pk=place.pk)
    kinds = (
        ProductAttributeValue.objects.filter(
            value__attribute__slug=KIND_KEY,
            product__in=get_collection_product_ids(collection=subject),
            product__category_id__in=get_category_branch_ids(category_ids=named),
        )
        .order_by()
        .values_list("value__slug", flat=True)
        .distinct()
    )
    found = sorted({*chosen.get(KIND_KEY, ()), *kinds})
    return {**chosen, KIND_KEY: found or [NO_OPTION]}


def _open(
    *,
    parts: Sequence[_Part],
    place: Place,
    chosen: Mapping[str, list[str]],
    loaded: LoadedPages | None = None,
) -> SearchTarget:
    """Return the page of place, named with what is set on it: "Horses: Bronze".

    A part that stands for the page and sets a filter gives the name: "Vases: Blue".
    """
    page = (loaded or {}).get((place.model, place.pk)) or load_page(place=place)
    names = dict.fromkeys(part.name for part in parts)
    own = {part.name for part in parts if part.place == place}
    title = own.pop() if len(own) == 1 else page.name
    others = [name for name in names if name not in (title, page.name)]
    return SearchTarget(
        name=f"{title}: {', '.join(others)}" if others else title,
        page=page,
        selected=dict(chosen),
    )


def _telling(*, finding: Finding) -> list[str]:
    """Return the words of a search that not every piece of its page answers to.

    They are those that the names of the page and of its filters leave out, and those
    of a name that joins several things: a donkey is not every piece of Pigs, goats &
    donkeys. The words for a whole theme, an index page or a size tell nothing about a
    piece, and neither do words that more than TELLING_PIECES pieces hold.
    """
    if finding.target is None:
        return []
    meanings = [phrase.meaning for phrase in finding.phrases]
    names = [meaning.name for meaning in meanings]
    names += [option.name for meaning in meanings for option in meaning.options]
    if finding.target.page is not None:
        names.append(finding.target.page.name)
    said = {key for name in names for key in search_keys(name)}
    plain = {key for name in names if "&" not in name for key in search_keys(name)}
    told = {
        key
        for phrase in finding.phrases
        if not phrase.meaning.is_general
        for key in phrase.keys
    }
    typed = search_words(finding.text)
    for left in (told - plain, told - said):
        if words := [word for word in typed if search_key(word) in left]:
            held = list_products().filter(holds_words(words=words)).count()
            if 0 < held <= TELLING_PIECES:
                return words
    return []


def _is_held(*, word: str) -> bool:
    """Return whether a piece holds word, or a word that begins with it."""
    query = text_query(words=search_words(word))
    return list_products().filter(search_vector=query).exists()


def _closest(*, word: str, known: Mapping[str, str]) -> str:
    """Return the known word, or the word of a piece's name, that word stands for.

    That is one that word begins, or else one with the same letters in another order,
    as in hores, or else the one spelled most alike, a known word before one that only
    a piece has. It has the same first letter: a visitor who types order does not mean
    border. Empty when none is close.

    Args:
        known: Words by their search_key.
    """
    key = search_key(word)
    names = (
        list_products()
        .order_by()
        .annotate(likeness=TrigramWordSimilarity(key, "name"))
        .filter(likeness__gte=MIN_NAME_LIKENESS)
        .order_by("-likeness", "pk")
        .values_list("name", flat=True)[:20]
    )
    words = {other: text for other, text in known.items() if other[:1] == key[:1]}
    for name in names:
        for held in search_words(name):
            if search_key(held)[:1] == key[:1]:
                words.setdefault(search_key(held), held)
    matches = [other for other in words if other.startswith(key)]
    for letters in (sorted(word), sorted(key)):
        matches += [other for other in words if sorted(other) == letters]
    alike = get_close_matches(key, words, n=MAX_ALIKE, cutoff=MIN_LIKENESS)
    matches += sorted(
        alike,
        key=lambda other: (
            -SequenceMatcher(None, other, key).ratio(),
            other not in known,
        ),
    )
    return words[matches[0]] if matches else ""


def _without(chosen: Mapping[str, list[str]], key: str) -> dict[str, list[str]]:
    """Return chosen without the filter key."""
    return {name: values for name, values in chosen.items() if name != key}
