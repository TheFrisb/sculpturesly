import re
from collections.abc import Sequence
from functools import reduce
from operator import and_

from django.contrib.postgres.search import (
    CombinedLexeme,
    Lexeme,
    SearchQuery,
    SearchQueryCombinable,
)

SEARCH_CONFIG = "english"
TYPING_CONFIG = "simple"
SEARCH_MAX_WORDS = 8
WORD = re.compile(r"[^\W_]+")


def search_words(query: str) -> list[str]:
    """Split query into its lowercase words of letters and digits, without repeats.

    Words after the first SEARCH_MAX_WORDS are left out.
    """
    return list(dict.fromkeys(WORD.findall(query.lower())))[:SEARCH_MAX_WORDS]


def text_query(*, words: Sequence[str]) -> SearchQueryCombinable:
    """Build the query that matches a SEARCH_CONFIG vector holding every word.

    Each word matches as a prefix, so results come while typing and "horses" finds
    "Horse". The last word also matches before stemming, because SEARCH_CONFIG drops
    stop words such as "her", the start of "heron".

    Args:
        words: The words of search_words; at least one.
    """
    *typed, last = words
    whole = SearchQuery(_prefixes(words=words), config=SEARCH_CONFIG)
    typing = SearchQuery(Lexeme(last, prefix=True), config=TYPING_CONFIG)
    if typed:
        typing = SearchQuery(_prefixes(words=typed), config=SEARCH_CONFIG) & typing
    return whole | typing


def _prefixes(*, words: Sequence[str]) -> Lexeme | CombinedLexeme:
    """Join the words as prefix lexemes that must all match."""
    return reduce(and_, (Lexeme(word, prefix=True) for word in words))
