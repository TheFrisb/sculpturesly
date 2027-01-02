import re
from collections.abc import Iterator

from django.utils.html import escape
from django.utils.safestring import SafeString, mark_safe

from content.documents import SCHEMA

BLOCK_BREAK = re.compile(r"\n\s*\n")
MARK = re.compile(
    r"\[(?P<label>[^\]\n]+)\]\((?P<address>[^)\s]+)\)"
    r"|\*\*(?=\S)(?P<bold>.+?)(?<=\S)\*\*"
    r"|\*(?=\S)(?P<italic>.+?)(?<=\S)\*"
)
STARRED = re.compile(r"\*(.+?)\*")
HIDDEN_LETTERS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]")
ADDRESS_STARTS = ("/", "#", "https://", "http://", "mailto:")
ITEM = "- "
HEADING = re.compile(r"^##[ \t]+(.+?)[ \t]*$", re.MULTILINE)
SENTENCE_BREAK = re.compile(r"(?<=[.!?…])[”’\"']?\s+(?=[\"“‘'(]?[A-Z0-9])")
SHORT_WORD = r"(?:^|[\s(“‘\"'])(?:{})\.$"
SHORT_NAME, SHORT_COUNT = (
    re.compile(SHORT_WORD.format("|".join(re.escape(word) for word in words)))
    for words in SCHEMA["abbreviations"].values()
)
INITIAL = re.compile(SHORT_WORD.format("[A-Z]"))
WORDS_PER_MINUTE = 220


def to_html(text: str) -> SafeString:
    """Render editor text as paragraphs and lists with bold, italic and links.

    An empty line starts a new block and a single line break stays a line break. A
    block whose lines all start with "- " is a list. Inside a block **bold**,
    *italic* and [label](address) are marked up; an address that does not start
    with /, #, http://, https:// or mailto: stays as typed. Everything else is
    escaped.
    """
    blocks = []
    for block in BLOCK_BREAK.split(text.replace("\r\n", "\n").strip()):
        lines = [line.strip() for line in block.split("\n") if line.strip()]
        if not lines:
            continue
        if all(line.startswith(ITEM) for line in lines):
            items = "".join(f"<li>{_inline(line[len(ITEM) :])}</li>" for line in lines)
            blocks.append(f"<ul>{items}</ul>")
        else:
            blocks.append(f"<p>{'<br>'.join(_inline(line) for line in lines)}</p>")
    return mark_safe("".join(blocks))


def split_headings(text: str) -> tuple[str, list[tuple[str, str]]]:
    """Return the text before the first heading, and each heading with its text.

    A heading is a line that starts with "## ".
    """
    opening, *rest = HEADING.split(text.replace("\r\n", "\n"))
    return opening, list(zip(rest[::2], rest[1::2], strict=True))


def to_plain(text: str) -> str:
    """Return editor text as it reads, on one line and without the marks of to_html."""
    lines = (line.strip().removeprefix(ITEM) for line in text.splitlines())
    return " ".join(_unmark(" ".join(lines)).split())


def accent(text: str) -> SafeString:
    """Escape a title and wrap each *starred* run in an em element."""
    return mark_safe(STARRED.sub(r"<em>\1</em>", escape(text)))


def reading_minutes(text: str) -> int:
    """Estimate the whole minutes it takes to read text, at least one."""
    return max(1, round(len(text.split()) / WORDS_PER_MINUTE))


def drop_hidden_letters(text: str) -> str:
    """Return text without the letters that show nothing and break a feed.

    They come along with words copied from a PDF, for example.
    """
    return HIDDEN_LETTERS.sub("", text)


def first_sentence(text: str) -> str:
    """Return the first sentence of plain text."""
    return first_sentences(text, limit=0)


def first_sentences(text: str, *, limit: int) -> str:
    """Return as many whole sentences of plain text as fit, and at least the first.

    Args:
        limit: How many letters may be shown.
    """
    text = " ".join(text.split())
    end = 0
    for stop in (*_find_ends(text), len(text)):
        if end and stop > limit:
            break
        end = stop
    return text[:end].strip()


def _find_ends(text: str) -> Iterator[int]:
    """Yield where each sentence but the last one ends.

    The stop after an initial or a short word, as in "J. Smith", "St. George" or "c.
    1900", ends none.
    """
    for match in SENTENCE_BREAK.finditer(text):
        before = text[: match.start()]
        is_count = text[match.end()].isdigit() and SHORT_COUNT.search(before)
        if not (is_count or INITIAL.search(before) or SHORT_NAME.search(before)):
            yield match.end()


def _inline(text: str) -> str:
    """Escape one line and mark up its bold, italic and links."""
    return MARK.sub(_tag, escape(text))


def _tag(match: re.Match[str]) -> str:
    """Return the element for one mark of an escaped line."""
    if match["bold"] is not None:
        return f"<strong>{MARK.sub(_tag, match['bold'])}</strong>"
    if match["italic"] is not None:
        return f"<em>{MARK.sub(_tag, match['italic'])}</em>"
    if not match["address"].startswith(ADDRESS_STARTS):
        return match[0]
    return f'<a href="{match["address"]}">{MARK.sub(_tag, match["label"])}</a>'


def _unmark(text: str) -> str:
    """Replace every mark in text by the words inside it."""
    return MARK.sub(
        lambda match: _unmark(match["label"] or match["bold"] or match["italic"]),
        text,
    )
