from django.urls import reverse

from common.search import search_key, search_words
from discovery.selectors.pages import PageLink

MIN_HELP_LETTERS = 5
HELP_PAGES = {
    word: (name, route)
    for name, route, words in (
        ("Delivery", "shop:delivery", ("delivery", "shipping", "postage", "freight")),
        ("Returns", "shop:returns", ("return", "refund", "exchange", "cancel")),
        (
            "Questions & answers",
            "shop:questions",
            ("invoice", "vat", "tax", "pay", "payment", "question", "faq")
            + ("warranty", "guarantee", "account", "password", "order", "parcel")
            + ("track", "tracking", "care", "clean", "cleaning"),
        ),
        ("Our story", "shop:our-story", ("about",)),
        (
            "Write to us",
            "shop:contact",
            ("contact", "phone", "telephone", "email", "help", "address"),
        ),
    )
    for word in words
}


def suggest_help(*, query: str) -> PageLink | None:
    """Return the help page that a word of query belongs to, or None.

    The last word may be the beginning of one from MIN_HELP_LETTERS on.
    """
    words = search_words(query)
    for typed in words:
        for word, (name, route) in HELP_PAGES.items():
            is_begun = (
                typed == words[-1]
                and len(typed) >= MIN_HELP_LETTERS
                and word.startswith(typed)
            )
            if is_begun or search_key(typed) == search_key(word):
                return PageLink(name=name, url=reverse(route), line="", photo=None)
    return None
