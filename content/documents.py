"""The form of a story, as content/schema.json gives it to the server and the editor."""

import json
import re
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import date
from functools import cache
from itertools import count
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from django.utils.text import slugify

from content.exceptions import BrokenStoryError

SCHEMA = json.loads((Path(__file__).parent / "schema.json").read_text())
NODES = SCHEMA["nodes"]
MARKS = SCHEMA["marks"]
STORY = SCHEMA["story"]
MARK_ORDER = list(MARKS)
EMPTY_BODY = {"type": "doc", "content": [{"type": "paragraph"}]}
MAX_DEPTH = 12
MAX_NODES = 5000
MAX_CHARACTERS = 200_000
ADDRESS_SCHEMES = {"http", "https", "mailto", "tel"}
PAGE_KINDS = ("category", "collection")
SLUG = re.compile(r"(?:[a-z0-9]+(?:-[a-z0-9]+)*)?")
ADDRESS_LETTERS = NODES["heading"]["attrs"]["anchor"]["max"]
PAGE_IDS = frozenset(
    {
        "cart",
        "cart-button",
        "cart-title",
        "consent-about",
        "consent-ads",
        "consent-ads-about",
        "consent-choices",
        "consent-statistics",
        "consent-statistics-about",
        "consent-title",
        "content",
        "contents",
        "crowd",
        "newsletter",
        "newsletter-email",
        "newsletter-email-error",
        "newsletter-note",
        "newsletter-title",
        "next",
        "photo-line",
        "postmark-ring",
        "search-body",
        "search-results",
        "search-status",
        "site-menu",
        "sources",
        "story",
    }
)
SENTENCE_ENDS = (".", "!", "?", "…", ":")

type Node = dict[str, Any]
type PageKey = tuple[str, int]


@dataclass(slots=True)
class Mentions:
    """The ids that a story names, for loading them with one query per kind.

    rows are the attributes of its rows of pieces that go by a rule.
    """

    photos: set[int] = field(default_factory=set)
    pieces: set[int] = field(default_factory=set)
    pages: set[PageKey] = field(default_factory=set)
    stories: set[int] = field(default_factory=set)
    rows: list[Node] = field(default_factory=list)


def check_document(*, document: Any) -> None:
    """Refuse a text that is not in the form of the schema.

    Raises:
        BrokenStoryError: when a part, its place or one of its values is not allowed,
            or when the text is far longer than any story.
    """
    nodes = characters = 0

    def visit(node: Any, parent: str, depth: int) -> None:
        nonlocal nodes, characters
        nodes += 1
        if nodes > MAX_NODES or depth > MAX_DEPTH:
            raise BrokenStoryError(reason="it is too long or nested too deeply")
        name = node.get("type") if isinstance(node, dict) else None
        if not isinstance(name, str) or name not in NODES:
            raise BrokenStoryError(reason="it holds an unknown part")
        if name == "text":
            if set(node) - {"type", "text", "marks"}:
                raise BrokenStoryError(reason="a word holds something unknown")
            if not is_text(node.get("text")) or not node["text"]:
                raise BrokenStoryError(reason="it holds a broken letter")
            characters += len(node["text"])
            if characters > MAX_CHARACTERS:
                raise BrokenStoryError(reason="it is too long")
            _check_marks(parent, node.get("marks", []))
            return
        if set(node) - {"type", "attrs", "content"}:
            raise BrokenStoryError(reason=f"{name} holds something unknown")
        spec = NODES[name]
        _check_values(name, spec.get("attrs", {}), node.get("attrs", {}))
        if (
            name == "pieceRow"
            and get_attr(node, "page_id")
            and not (get_attr(node, "page"))
        ):
            raise BrokenStoryError(reason="a row of pieces names half a page")
        children = node.get("content", [])
        if not isinstance(children, list):
            raise BrokenStoryError(reason=f"{name} is not a list of parts")
        for child in children:
            visit(child, name, depth + 1)
        order = "".join(f"{child['type']};" for child in children)
        if not _order(spec.get("content", "")).fullmatch(order):
            raise BrokenStoryError(reason=f"{name} holds parts that do not belong")

    if not isinstance(document, dict) or document.get("type") != "doc":
        raise BrokenStoryError(reason="it does not begin as a text")
    visit(document, "doc", 0)


def check_story(*, data: Any) -> None:
    """Refuse a working copy that is not in the form of the schema.

    Raises:
        BrokenStoryError: when a field is missing, unknown or not allowed.
    """
    if not isinstance(data, dict) or set(data) != {*STORY, "body"}:
        raise BrokenStoryError(reason="its fields are not the expected ones")
    _check_values("story", STORY, {name: data[name] for name in STORY})
    check_document(document=data["body"])


def empty_story(**values: Any) -> dict[str, Any]:
    """Return the working copy of a story in which nothing is written yet.

    Args:
        **values: Fields that differ from their default.
    """
    data = {name: _default(rule) for name, rule in STORY.items()}
    return {**data, "body": EMPTY_BODY, **values}


def is_text(value: Any) -> bool:
    """Return whether value is a string that a database and a page can hold."""
    if not isinstance(value, str) or "\x00" in value:
        return False
    try:
        value.encode()
    except UnicodeEncodeError:
        return False
    return True


def is_address(*, value: str) -> bool:
    """Return whether a link can lead to value."""
    return value != "" and _is_allowed(MARKS["link"]["attrs"]["address"], value)


def walk(node: Node) -> Iterator[Node]:
    """Yield a part and everything inside it, in reading order."""
    yield node
    for child in node.get("content", []):
        yield from walk(child)


def get_attr(node: Node, name: str) -> Any:
    """Return a value of a part or a mark, or the default that the schema gives it."""
    spec = NODES.get(node["type"]) or MARKS[node["type"]]
    return node.get("attrs", {}).get(name, spec["attrs"][name]["default"])


def get_attrs(node: Node) -> dict[str, Any]:
    """Return every value of a part, with the defaults of the schema filled in."""
    rules = NODES[node["type"]].get("attrs", {})
    return {name: get_attr(node, name) for name in rules}


def get_words(node: Node) -> str:
    """Return the words of one part without a break."""
    return "".join(part["text"] for part in walk(node) if part["type"] == "text")


def to_address(*, words: str) -> str:
    """Return words as part of an address, "" when none of them has Latin letters."""
    return slugify(words.replace("_", " "))[:ADDRESS_LETTERS].strip("-")


def get_anchors(*, document: Node) -> list[str]:
    """Return the id of each heading in order: its own, or one made from its words.

    None is an id that the page of a story has already, or stands there twice. Of two
    headings with the same id of their own the first keeps it, and no other heading
    takes the id that one has, because readers may have linked to it.
    """
    headings = [node for node in document["content"] if node["type"] == "heading"]
    taken = set(PAGE_IDS)
    kept = []
    for node in headings:
        own = get_attr(node, "anchor")
        kept.append("" if own in taken else own)
        taken.add(own)
    numbers: dict[str, Iterator[int]] = {}
    anchors = []
    for node, own in zip(headings, kept, strict=True):
        anchor = own
        if not anchor:
            words = get_attr(node, "anchor") or to_address(words=get_words(node))
            base = words or "part"
            names = (_number(base, at) for at in numbers.setdefault(base, count(1)))
            anchor = next(name for name in names if name not in taken)
            taken.add(anchor)
        anchors.append(anchor)
    return anchors


def keep_anchors(*, document: Node) -> Node:
    """Return the text with the id of each heading written into it.

    A heading keeps the address that readers have linked to when its words change.
    """
    anchors = iter(get_anchors(document=document))
    return {
        **document,
        "content": [
            {**node, "attrs": {**node.get("attrs", {}), "anchor": next(anchors)}}
            if node["type"] == "heading"
            else node
            for node in document["content"]
        ],
    }


def list_lines(*, document: Node) -> list[str]:
    """Return the words of a text, one line for each paragraph, heading and caption."""
    lines = []
    for node in walk(document):
        if any(child["type"] == "text" for child in node.get("content", [])):
            lines.append(get_words(node))
        for name in ("caption", "heading", "line"):
            if name in NODES[node["type"]].get("attrs", {}):
                lines.append(get_attr(node, name))
    return [line.strip() for line in lines if line.strip()]


def get_plain_text(*, document: Node) -> str:
    """Return the words of a text on one line, each part closed as a sentence.

    This is what search matches and quotes, and what the reading time is counted from.
    """
    lines = list_lines(document=document)
    return " ".join(
        line if line.endswith(SENTENCE_ENDS) else f"{line}." for line in lines
    )


def list_links(*, document: Node) -> list[tuple[str, int]]:
    """Return the kind and id of each page, piece and story that the text links to.

    They stand in reading order, each once. A row of pieces counts as a link to the
    page that it is filled from.
    """
    links = {}
    for node in walk(document):
        for mark in node.get("marks", []):
            if mark["type"] == "link" and get_attr(mark, "id"):
                links[get_attr(mark, "kind"), get_attr(mark, "id")] = None
        if node["type"] == "pieceRow" and get_attr(node, "page_id"):
            links[get_attr(node, "page"), get_attr(node, "page_id")] = None
    return [link for link in links if link[0] not in {"", "address"}]


def list_linked_words(node: Node) -> list[tuple[Node, str]]:
    """Return each link of a part with the words that it stands on, in reading order.

    Words with the same link that follow each other count as one link, whatever other
    marks some of them carry.
    """
    links: list[tuple[Node, str]] = []
    for part in walk(node):
        before: Node | None = None
        for child in part.get("content", []):
            found = [mark for mark in child.get("marks", []) if mark["type"] == "link"]
            link = found[0] if found else None
            if link is not None and link == before:
                links[-1] = (link, links[-1][1] + child["text"])
            elif link is not None:
                links.append((link, child["text"]))
            before = link
    return links


def get_mentions(*, document: Node) -> Mentions:
    """Collect every photo, piece, page and story that a text names."""
    mentions = Mentions()
    for kind, pk in list_links(document=document):
        if kind in PAGE_KINDS:
            mentions.pages.add((kind, pk))
        elif kind == "piece":
            mentions.pieces.add(pk)
        else:
            mentions.stories.add(pk)
    for node in walk(document):
        if node["type"] == "photo" and get_attr(node, "photo"):
            mentions.photos.add(get_attr(node, "photo"))
        elif node["type"] == "pieceRow":
            ids = get_attr(node, "ids")
            mentions.pieces.update(ids)
            if not ids:
                mentions.rows.append(get_attrs(node))
    return mentions


def _number(address: str, number: int) -> str:
    """Return an address with its number, unless it is the first, in the same length."""
    end = f"-{number}" if number > 1 else ""
    return address[: ADDRESS_LETTERS - len(end)].strip("-") + end


@cache
def _order(expression: str) -> re.Pattern[str]:
    """Return the pattern of the names of the parts that an expression allows."""

    def to_group(match: re.Match[str]) -> str:
        names = [
            name
            for name, spec in NODES.items()
            if name == match[0] or match[0] in spec.get("group", "").split()
        ]
        return "(?:" + "|".join(f"{name};" for name in names) + ")"

    return re.compile(re.sub(r"[A-Za-z]+", to_group, expression).replace(" ", ""))


def _default(rule: Node) -> Any:
    value = rule["default"]
    return list(value) if isinstance(value, list) else value


def _is_id(value: Any) -> bool:
    return type(value) is int and 0 < value < 2**63


def _is_address(value: str) -> bool:
    """Return whether value is empty, a path, a heading or an address of the web."""
    if value == "":
        return True
    if any(ord(letter) <= 32 for letter in value):
        return False
    try:
        parts = urlsplit(value)
    except ValueError:
        return False
    if parts.scheme:
        return parts.scheme in ADDRESS_SCHEMES
    return value.startswith("#") or (
        value.startswith("/") and not value.startswith("//")
    )


def _is_date(value: str) -> bool:
    if value == "":
        return True
    try:
        return date.fromisoformat(value).isoformat() == value
    except ValueError:
        return False


def _is_allowed(rule: Node, value: Any) -> bool:
    """Return whether value fits its rule in the schema."""
    match rule["type"]:
        case "choice":
            return any(
                value == option and type(value) is type(option) for option in rule["of"]
            )
        case "id":
            return value is None or _is_id(value)
        case "ids":
            return (
                isinstance(value, list)
                and len(value) <= rule["max"]
                and all(map(_is_id, value))
            )
        case "number":
            return value is None or (type(value) is int and 0 < value <= rule["max"])
        case "rows":
            return (
                isinstance(value, list)
                and len(value) <= rule["max"]
                and all(
                    isinstance(row, dict)
                    and set(row) == set(rule["of"])
                    and all(_is_allowed(rule["of"][name], row[name]) for name in row)
                    for row in value
                )
            )
    if not is_text(value) or len(value) > rule.get("max", 10):
        return False
    match rule["type"]:
        case "slug":
            return SLUG.fullmatch(value) is not None
        case "address":
            return _is_address(value)
        case "date":
            return _is_date(value)
    return True


def _check_values(owner: str, rules: Node, values: Any) -> None:
    if not isinstance(values, dict) or set(values) - set(rules):
        raise BrokenStoryError(reason=f"{owner} holds an unknown value")
    for name, value in values.items():
        if not _is_allowed(rules[name], value):
            raise BrokenStoryError(reason=f"{name} of {owner} is not allowed")


def _check_marks(parent: str, marks: Any) -> None:
    if not isinstance(marks, list):
        raise BrokenStoryError(reason="the marks of a word are not a list")
    allowed = NODES[parent].get("marks", [])
    seen = set()
    for mark in marks:
        if not isinstance(mark, dict) or set(mark) - {"type", "attrs"}:
            raise BrokenStoryError(reason="a mark holds something unknown")
        name = mark.get("type")
        if name not in allowed or name in seen:
            raise BrokenStoryError(reason=f"{parent} holds a mark that does not belong")
        seen.add(name)
        _check_values(name, MARKS[name].get("attrs", {}), mark.get("attrs", {}))
