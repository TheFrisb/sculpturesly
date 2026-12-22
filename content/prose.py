import re

from django.utils.html import escape
from django.utils.safestring import SafeString, mark_safe

BLOCK_BREAK = re.compile(r"\n\s*\n")
MARK = re.compile(
    r"\[(?P<label>[^\]\n]+)\]\((?P<address>[^)\s]+)\)"
    r"|\*\*(?=\S)(?P<bold>.+?)(?<=\S)\*\*"
    r"|\*(?=\S)(?P<italic>.+?)(?<=\S)\*"
)
STARRED = re.compile(r"\*(.+?)\*")
ADDRESS_STARTS = ("/", "#", "https://", "http://", "mailto:")
ITEM = "- "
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
