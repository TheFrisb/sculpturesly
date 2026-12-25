import re
import unicodedata
from collections.abc import Sequence
from functools import reduce
from operator import and_, or_

from django.contrib.postgres.search import (
    Lexeme,
    SearchQuery,
    SearchQueryCombinable,
)

SEARCH_CONFIG = "english"
TYPING_CONFIG = "simple"
SEARCH_MAX_WORDS = 8
WORD = re.compile(r"[^\W_]+")
POSSESSIVE = re.compile(r"['’]s?\b")
FILLERS = frozenset(
    ("a", "an", "and", "at", "by", "for", "from", "in", "my", "of", "on", "the", "to")
    + ("with",)
)
IRREGULAR_PLURALS = {
    "buses": "bus",
    "children": "child",
    "feet": "foot",
    "geese": "goose",
    "men": "man",
    "mice": "mouse",
    "oxen": "ox",
    "putti": "putto",
    "teeth": "tooth",
    "women": "woman",
}
SAME_WORDS = {
    "lying": "reclining",
    "reclining": "lying",
    "seated": "sitting",
    "sitting": "seated",
}
PLAIN_ENDINGS = ("ss", "us", "is")
ES_ENDINGS = ("sses", "shes", "ches", "xes", "zes")
SAME_ENDINGS = (("lf", "lve"), ("rf", "rve"), ("eaf", "eave"), ("ife", "ive"))


def search_key(text: str) -> str:
    """Return the form of text under which other spellings of it are found.

    Case, accents, possessives, punctuation and words such as "of" make no difference,
    and neither does singular or plural: "Ship's wheels" and "ship wheel" have one key.
    The key is for comparing, never for showing.
    """
    return " ".join(search_keys(text))


def search_keys(text: str) -> list[str]:
    """Return the search_key of each word of text, up to SEARCH_MAX_WORDS.

    Words such as "of" are left out, unless text holds nothing else.
    """
    plain = unicodedata.normalize("NFD", text.lower())
    plain = "".join(letter for letter in plain if not unicodedata.combining(letter))
    words = WORD.findall(POSSESSIVE.sub("", plain))
    telling = [word for word in words if word not in FILLERS] or words
    return [_singular(word) for word in telling[:SEARCH_MAX_WORDS]]


def _singular(word: str) -> str:
    """Return one form for the singular and the plural of an English word.

    The form need not be a word: "butterfly" and "butterflies" both give
    "butterflie", and "wolf" and "wolves" both give "wolve".
    """
    word = IRREGULAR_PLURALS.get(word, word)
    if len(word) > 3 and word.endswith("s") and not word.endswith(PLAIN_ENDINGS):
        word = word[:-2] if word.endswith(ES_ENDINGS) else word[:-1]
    if len(word) > 3 and word.endswith("oe"):
        return word[:-1]
    if len(word) > 2 and word.endswith("y") and word[-2] not in "aeiou":
        return f"{word[:-1]}ie"
    for ending, shared in SAME_ENDINGS:
        if word.endswith(ending):
            return word.removesuffix(ending) + shared
    return word


def search_words(query: str) -> list[str]:
    """Split query into its lowercase words of letters and digits, without repeats.

    Words after the first SEARCH_MAX_WORDS are left out.
    """
    return list(dict.fromkeys(WORD.findall(query.lower())))[:SEARCH_MAX_WORDS]


def text_query(
    *, words: Sequence[str], is_typing: bool = True, weights: str = ""
) -> SearchQueryCombinable:
    """Build the query that matches a SEARCH_CONFIG vector holding every word.

    While the last word is being typed it matches by its beginning, also before
    stemming, because SEARCH_CONFIG drops stop words such as "her", the start of
    "heron".

    Args:
        words: The words of search_words; at least one.
        is_typing: False when the search is finished, so that every word matches as a
            whole: "bull" finds "bulls", not "bulldog".
        weights: Match only the parts of the vector with one of these weights. A word
            that is still being typed matches in every part.
    """
    if not is_typing:
        return _whole(words=words, weights=weights)
    *typed, last = words
    typing = SearchQuery(Lexeme(last, prefix=True), config=TYPING_CONFIG)
    begun = SearchQuery(Lexeme(last, prefix=True), config=SEARCH_CONFIG)
    if typed:
        return _whole(words=typed, weights=weights) & (begun | typing)
    return begun | typing


def _whole(*, words: Sequence[str], weights: str) -> SearchQueryCombinable:
    """Return the query for words that must all match, each as a whole.

    A word of SAME_WORDS also matches as the other one: a sitting cat is a seated one.
    """
    return reduce(
        and_,
        (
            reduce(
                or_,
                (
                    SearchQuery(Lexeme(same, weight=weight), config=SEARCH_CONFIG)
                    for same in filter(None, (word, SAME_WORDS.get(word)))
                    for weight in weights or (None,)
                ),
            )
            for word in words
        ),
    )
