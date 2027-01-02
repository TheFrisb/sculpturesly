from collections.abc import Sequence
from dataclasses import dataclass

from django.db.models import Count, QuerySet

from catalog.models import Collection, Product, ProductAttributeValue
from common.search import search_keys, search_words
from discovery.selectors.filters import KIND_KEY
from discovery.selectors.help_pages import suggest_help
from discovery.selectors.pages import PageLink, is_subject_page
from discovery.selectors.search import (
    SEARCH_DEFAULT_SORT,
    SEARCH_SORTS,
    Finding,
    SearchStep,
    SearchTarget,
    combine,
    correct,
    list_nearest_products,
    list_nearest_targets,
    list_target_products,
    look_up,
    open_targets,
    read_phrases,
)
from discovery.selectors.vocabulary import (
    NAMED_FILTERS,
    Meaning,
    Vocabulary,
    read_vocabulary,
)
from suppliers.selectors import annotate_sold_out, count_in_stock

SUGGESTED_PAGES = 3
SUGGESTED_PRODUCTS = 5
MIN_OPTION_PRODUCTS = 3


@dataclass(frozen=True, slots=True)
class Suggestions:
    """What the search panel offers for a search in progress.

    products are the first pieces that the search finds, and total counts those in
    stock. When nothing matches, is_nearest is True, and the pages and products are what
    comes closest, if anything does.
    read_as and misspelt are those of a SearchAnswer.
    """

    pages: list[PageLink]
    products: list[Product]
    total: int
    help: PageLink | None
    is_nearest: bool = False
    read_as: str = ""
    misspelt: str = ""


def suggest(*, query: str) -> Suggestions:
    """Return the pages, the pieces and the help page for a search in progress.

    The last word may be the beginning of one. The pieces are those that the page of
    results lists, the ones in stock first. The spelling is corrected only when
    nothing goes on from what is typed.
    """
    vocabulary = read_vocabulary()
    finding = look_up(query=query, vocabulary=vocabulary)
    targets = _suggest_targets(query=query, finding=finding, vocabulary=vocabulary)
    help_page = suggest_help(query=query)
    if finding.step == SearchStep.NOTHING and not targets:
        finding = correct(query=query, finding=finding, vocabulary=vocabulary)
        if finding.step == SearchStep.NOTHING:
            nearest = list_nearest_targets(
                meanings=[phrase.meaning for phrase in finding.phrases],
                vocabulary=vocabulary,
            )
            return Suggestions(
                pages=[target.link for target in nearest],
                products=list_nearest_products(targets=nearest),
                total=0,
                help=help_page,
                is_nearest=True,
            )
        targets = _suggest_targets(
            query=finding.read_as, finding=finding, vocabulary=vocabulary
        )
    products = annotate_sold_out(products=finding.products)
    first = list(
        products.order_by("is_sold_out", *SEARCH_SORTS[SEARCH_DEFAULT_SORT])[
            :SUGGESTED_PRODUCTS
        ]
    )
    if not targets and not first:
        return Suggestions(
            pages=[], products=[], total=0, help=help_page, is_nearest=True
        )
    return Suggestions(
        pages=[target.link for target in targets],
        products=first,
        total=count_in_stock(products=finding.products),
        help=help_page,
        read_as=finding.read_as,
        misspelt=finding.misspelt,
    )


def _suggest_targets(
    *, query: str, finding: Finding, vocabulary: Vocabulary
) -> list[SearchTarget]:
    """Return the pages that a search in progress can mean, the best first.

    The one that it opens comes first when several names or a filter lead to it. While
    few names and other words go on from it, the last word is also read as the
    beginning of one more: "horse v" leads to "Horses: Vases". Without either, the
    pages of the words that are known are left. A single page leaves room for its
    kinds of piece.
    """
    found = []
    if finding.target is not None and (
        finding.step == SearchStep.NAMES or finding.target.selected
    ):
        found.append(finding.target)
    page = finding.target.page if finding.target is not None else None
    found += open_targets(
        readings=([row] for row in _begin(query=query, vocabulary=vocabulary)),
        vocabulary=vocabulary,
        limit=SUGGESTED_PAGES,
        loaded={(type(page), page.pk): page} if page is not None else None,
    )
    if len(found) < SUGGESTED_PAGES and finding.step != SearchStep.NAMES:
        found += _join(query=query, vocabulary=vocabulary)
    if not found and finding.step == SearchStep.PIECES:
        found = list_nearest_targets(
            meanings=[
                phrase.meaning
                for phrase in finding.phrases
                if phrase.meaning.is_stocked
            ],
            vocabulary=vocabulary,
        )
    targets = list({target.url: target for target in found}.values())
    if len(targets) == 1:
        own = finding.target
        is_own = own is not None and own.url == targets[0].url
        targets += _suggest_kinds(
            target=targets[0],
            vocabulary=vocabulary,
            within=finding.within if is_own else None,
        )
    return targets[:SUGGESTED_PAGES]


def _begin(*, query: str, vocabulary: Vocabulary) -> list[Meaning]:
    """Return what the names and other words that query begins stand for, best first.

    An exact match comes first, then the pages whose own name holds the words, so that
    a visitor sees why a link is there, those with the most pieces in stock before the
    others. Other words count from their beginning only: monkey does not lead to three
    wise monkeys.
    """
    typed, words = search_keys(query), search_words(query)
    if not typed:
        return []
    ranked = []
    for key, meaning in vocabulary.meanings.items():
        known = key.split()
        place = _find_start(words=known, typed=typed, begun=words[-1])
        if place is None or not meaning.is_stocked or meaning.is_size:
            continue
        named = _find_start(
            words=search_keys(meaning.name), typed=typed, begun=words[-1]
        )
        if named is None and place and known[0] not in typed:
            continue
        page = vocabulary.get_place(meaning)
        rank = (
            key != " ".join(typed),
            named is None,
            vocabulary.leads_elsewhere(page),
            place if named is None else named,
            -page.stock if page else 0,
            len(key),
            meaning.name,
        )
        ranked.append((rank, len(ranked), meaning))
    return [meaning for *_, meaning in sorted(ranked, key=lambda row: row[:2])]


def _find_start(
    *, words: Sequence[str], typed: Sequence[str], begun: str
) -> int | None:
    """Return the place among words of the one that begun begins, or None.

    None also when one of the finished words of typed is missing.
    """
    *finished, last = typed
    if not all(word in words for word in finished):
        return None
    starts = (
        place
        for place, word in enumerate(words)
        if word not in finished and (word == last or word.startswith(begun))
    )
    return next(starts, None)


def _join(*, query: str, vocabulary: Vocabulary) -> list[SearchTarget]:
    """Return the page of the finished words with a filter that the last word begins.

    The values come in the order of _list_values. One of the same name as the page adds
    nothing to it.
    """
    *finished, begun = search_words(query) or [""]
    if not finished:
        return []
    phrases, unknown = read_phrases(text=" ".join(finished), vocabulary=vocabulary)
    known = [phrase.meaning for phrase in phrases]
    if unknown or not all(meaning.is_stocked for meaning in known):
        return []
    target = combine(meanings=known, measures={}, vocabulary=vocabulary)
    if target is None:
        return []
    return open_targets(
        readings=(
            [*known, meaning]
            for meaning in _list_values(target=target, vocabulary=vocabulary)
            if meaning.name != target.name
            and any(word.startswith(begun) for word in search_words(meaning.name))
        ),
        vocabulary=vocabulary,
        limit=SUGGESTED_PAGES,
    )


def _suggest_kinds(
    *,
    target: SearchTarget,
    vocabulary: Vocabulary,
    within: QuerySet[Product] | None = None,
) -> list[SearchTarget]:
    """Return the page of a subject with each of its kinds of piece, most used first.

    The first kind, which most pieces are, is left out.
    """
    page = target.page
    if target.selected or not isinstance(page, Collection):
        return []
    if not is_subject_page(page=page):
        return []
    kinds = [
        meaning
        for meaning in _list_values(target=target, vocabulary=vocabulary, within=within)
        if meaning.options[0].key == KIND_KEY
    ]
    return [
        SearchTarget(
            name=f"{page.name}: {kind.name}",
            page=page,
            selected={KIND_KEY: [kind.options[0].slug]},
        )
        for kind in kinds[1:SUGGESTED_PAGES]
    ]


def _list_values(
    *,
    target: SearchTarget,
    vocabulary: Vocabulary,
    within: QuerySet[Product] | None = None,
) -> list[Meaning]:
    """Return the filter values that the pieces in stock on a page have.

    They come in the order of NAMED_FILTERS, and within a filter by number of pieces.

    Args:
        within: The products of the page when they are at hand; None to list them here.
    """
    products = annotate_sold_out(
        products=list_target_products(target=target) if within is None else within
    )
    in_stock = products.filter(is_sold_out=False).values_list("pk", flat=True)
    rows = (
        ProductAttributeValue.objects.filter(product__in=list(in_stock))
        .order_by()
        .values_list("value_id")
        .annotate(held=Count("pk"))
        .filter(held__gte=MIN_OPTION_PRODUCTS)
        .order_by("-held", "value_id")
    )
    meanings = [vocabulary.values[pk] for pk, _ in rows if pk in vocabulary.values]
    return sorted(
        meanings, key=lambda meaning: NAMED_FILTERS.index(meaning.options[0].key)
    )
