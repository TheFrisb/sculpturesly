"""The draft of a story as a file, and in plain words why one cannot be read."""

import base64
import binascii
import json
import re
from collections import Counter
from collections.abc import Generator, Iterable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date
from difflib import get_close_matches
from typing import Any, NoReturn

from django.core.exceptions import ValidationError
from django.core.validators import URLValidator
from django.utils.text import Truncator

from content.documents import (
    EMPTY_BODY,
    MARKS,
    NODES,
    SLUG,
    STORY,
    Node,
    check_document,
    check_story,
    is_address,
    is_text,
)
from content.exceptions import BrokenStoryError, UnreadableDraftError
from content.models import PostPhoto

FORMAT = "sculpturesly-story"
VERSION = 1
LIMIT = re.compile(r"\{\d+,(\d+)\}")
LARGEST_FILE = 11 * 1024 * 1024
EXCERPT_LETTERS = 40
WORD_PROCESSORS = (b"PK\x03\x04", b"\xd0\xcf\x11\xe0", b"{\\rtf", b"%PDF")
JSON_FAULTS = {
    "Expecting ',' delimiter": "a comma is missing, or a quotation mark inside the "
    "words has no backslash before it",
    "Expecting ':' delimiter": "a colon is missing after a name",
    "Expecting property name": "a name does not stand in straight quotation marks",
    "Expecting value": "a value is missing, or does not stand in straight quotation "
    "marks",
    "Illegal trailing comma": "there is a comma too many",
    "Invalid control character": "the line ends inside the words. A quotation mark is "
    "missing, or \\n for a new line",
    "Invalid \\": "a backslash stands before a letter that needs none",
    "Unterminated string": "the file ends inside the words",
    "Extra data": "something follows after the end of the story",
}

NAME: Node = {"type": "text", "max": 300, "default": ""}
ADDRESS: Node = MARKS["link"]["attrs"]["address"]
_PAGE = STORY["pages"]["of"]
FIELDS: Node = {
    **STORY,
    "topic": NAME,
    "piece": NAME,
    "photo": NAME,
    "pages": {
        **STORY["pages"],
        "of": {
            "address": ADDRESS,
            "is_about": _PAGE["is_about"],
            "is_on_pieces": _PAGE["is_on_pieces"],
        },
    },
}
_ROW = NODES["pieceRow"]["attrs"]
VALUES: Node = {
    **{name: spec.get("attrs", {}) for name, spec in (NODES | MARKS).items()},
    "link": {"address": ADDRESS},
    "photo": {"photo": NAME, "alt": NODES["photo"]["attrs"]["alt"]},
    "pieceRow": {
        "heading": _ROW["heading"],
        "line": _ROW["line"],
        "skus": {"type": "names", "max": _ROW["ids"]["max"], "default": []},
        "address": ADDRESS,
        "material": NAME,
        "height": _ROW["height"],
        "price": _ROW["price"],
        "count": _ROW["count"],
    },
}
BLOCKS = [name for name, spec in NODES.items() if spec.get("group") == "block"]
ONLY_IN_FILES = {
    "photo": {"photo"},
    "pieceRow": {"skus", "address", "material"},
}


def _words(name: str) -> Node:
    field: Any = PostPhoto._meta.get_field(name)
    return {"type": "text", "max": field.max_length, "default": ""}


PHOTO: Node = {
    "file": _words("name"),
    "alt": _words("alt"),
    "origin": {"type": "choice", "of": ["", *PostPhoto.Origin.values], "default": ""},
    "piece": NAME,
    "maker": _words("maker"),
    "title": _words("title"),
    "year": _words("year"),
    "holder": _words("holder"),
    "address": {**_words("address"), "type": "web"},
    "licence": {"type": "choice", "of": ["", *PostPhoto.Licence.values], "default": ""},
    "licence_read_on": {"type": "date", "default": ""},
    "is_changed": {"type": "choice", "of": [True, False], "default": False},
    "focus_x": {"type": "number", "min": 0, "max": 100, "default": 50},
    "focus_y": {"type": "number", "min": 0, "max": 100, "default": 50},
    "data": {"type": "text", "max": LARGEST_FILE, "default": ""},
}


@dataclass(frozen=True, slots=True)
class DraftPhoto:
    """A photo that stands in the file of a draft, or is only named there.

    content is empty when it is only named. file is the name that the writer knows it
    by, sku the piece it shows, and values are fields of PostPhoto.
    """

    file: str
    content: bytes
    sku: str
    values: dict[str, Any]


@dataclass(frozen=True, slots=True)
class DraftFile:
    """What the file of a draft holds, checked as far as that goes without the shop.

    story has every field of a working copy and its body. It names pieces, pages,
    photos and materials as the file does, and photos has the photos by their name.
    """

    story: dict[str, Any]
    photos: dict[str, DraftPhoto]


def read_draft_file(*, content: bytes) -> DraftFile:
    """Read the file of a draft.

    Raises:
        UnreadableDraftError: when it is not the file of a story; the reason names what
            is wrong and where it stands.
    """
    try:
        given = _load(content)
        if not isinstance(given, dict) or given.get("format") != FORMAT:
            _refuse("it is not the file of a story")
        if given.get("version") != VERSION:
            _refuse(f"“version” can only be {VERSION}")
        _check_names(given, ("format", "version", "story", "photos"))
        if "story" not in given:
            _refuse("“story” is missing")
        photos = _read_dict(given.get("photos") or {}, place="photos")
        return DraftFile(
            story=_read_story(_read_dict(given.get("story"), place="story")),
            photos={name: _read_photo(name, row) for name, row in photos.items()},
        )
    except RecursionError as error:
        raise UnreadableDraftError(reason="it is nested too deeply") from error


def join_words(nodes: Iterable[Node]) -> list[Node]:
    """Return the parts of a line without empty words.

    Neighbours with the same marks become one, as the writing screen has them.
    """
    joined: list[Node] = []
    for node in nodes:
        is_word = node["type"] == "text"
        if is_word and not node["text"]:
            continue
        before = joined[-1] if joined else None
        if (
            is_word
            and before is not None
            and before["type"] == "text"
            and before.get("marks", []) == node.get("marks", [])
        ):
            joined[-1] = {**before, "text": before["text"] + node["text"]}
        else:
            joined.append(node)
    return joined


def _refuse(reason: str) -> NoReturn:
    raise UnreadableDraftError(reason=reason)


@contextmanager
def _at(place: str) -> Generator[None]:
    """Name the place of whatever is refused inside before its reason."""
    try:
        yield
    except (BrokenStoryError, UnreadableDraftError) as error:
        reason = (error.params or {})["reason"]
        raise UnreadableDraftError(reason=f"{place}{reason}") from error


def _load(content: bytes) -> Any:
    """Return what the JSON of a file holds, or refuse it with the line of its fault."""
    if len(content) > LARGEST_FILE:
        _refuse("it is over 11 MB. Make its photos smaller")
    if content.startswith(WORD_PROCESSORS):
        _refuse(
            "it comes from a word processor. Start a new story and paste the text there"
        )
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError as error:
        line = content.count(b"\n", 0, error.start) + 1
        _refuse(f"line {line} holds a letter that is not in UTF-8. Save it as UTF-8")
    if not text.strip():
        _refuse("it is empty")
    if not text.lstrip().startswith("{"):
        _refuse(
            "it is not the file of a story. Start a new story and paste the text there"
        )
    try:
        given = json.loads(text, object_pairs_hook=_read_pairs)
    except json.JSONDecodeError as error:
        _refuse(_explain(error))
    except ValueError:
        _refuse("a number in it is far too long")
    if not all(map(is_text, _list_texts(given))):
        _refuse("it holds a broken letter")
    return given


def _read_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    """Return names with their values, unless a second value would hide the first."""
    values = dict(pairs)
    if len(values) < len(pairs):
        [(name, _)] = Counter(name for name, _ in pairs).most_common(1)
        _refuse(f"“{_shorten(name)}” stands twice in the same place")
    return values


def _explain(error: json.JSONDecodeError) -> str:
    """Return where the reading of a file stopped and why, for a person."""
    if error.pos >= len(error.doc.rstrip()):
        line = error.doc.rstrip().count("\n") + 1
        return f"it ends after line {line}, before the story does"
    what = next(
        (words for start, words in JSON_FAULTS.items() if error.msg.startswith(start)),
        "something is wrong there",
    )
    is_missing = error.msg.endswith("delimiter")
    read, rest = error.doc[: error.pos], error.doc[error.pos :]
    line = (read.rstrip() if is_missing else read).count("\n") + 1
    after = rest.partition("\n")[0].strip()
    if after:
        place = f"{'before' if is_missing else 'at'} “{_shorten(after)}”"
    else:
        before = read.rpartition("\n")[2].strip()
        start = "" if len(before) <= EXCERPT_LETTERS else "…"
        place = f"after “{start}{before[-EXCERPT_LETTERS:]}”"
    return f"in line {line}, {place}, {what}"


def _list_texts(given: Any) -> Iterator[str]:
    """Yield every string of a file, the names too."""
    if isinstance(given, str):
        yield given
    elif isinstance(given, dict):
        yield from given
        for value in given.values():
            yield from _list_texts(value)
    elif isinstance(given, list):
        for value in given:
            yield from _list_texts(value)


def _read_story(given: Node) -> dict[str, Any]:
    """Return every field of a story and its text, checked."""
    fields = {name: value for name, value in given.items() if name != "body"}
    story = _read_values(fields, FIELDS)
    story["body"] = _read_body(given.get("body"))
    unnamed: Node = {"topic": None, "piece": None, "photo": None, "pages": []}
    with _at(""):
        check_story(data=story | unnamed | {"body": _without_names(story["body"])})
    return story


def _read_body(given: Any) -> Node:
    """Return the text of a story, or refuse it with the part that is wrong."""
    if given is None:
        return EMPTY_BODY
    if not isinstance(given, dict) or given.get("type") != "doc":
        _refuse("“body” is not a text")
    parts = []
    for number, node in enumerate(_read_list(given.get("content"), place="body"), 1):
        with _at(f"in part {number} of the text, {_quote(node)}"):
            part = _read_part(node)
            if part["type"] not in BLOCKS:
                _refuse(f"“{part['type']}” cannot stand by itself")
            check_document(document={"type": "doc", "content": [_without_names(part)]})
        parts.append(part)
    return {**given, "content": parts} if parts else EMPTY_BODY


def _read_part(node: Any) -> Node:
    """Return a part with everything inside it, its values checked."""
    given = _read_dict(node)
    name = _read_type(given, NODES)
    _check_names(given, ("type", "attrs", "text", "marks", "content"))
    part = dict(given)
    if name == "text" and not isinstance(given.get("text"), str):
        _refuse("“text” can only be words in quotation marks")
    if "attrs" in given:
        part["attrs"] = _read_attrs(given["attrs"], name)
    if "marks" in given:
        marks = _read_list(given["marks"], place="marks")
        part["marks"] = [_read_mark(mark) for mark in marks]
    if "content" in given or name == "photo":
        children = _read_list(given.get("content", []), place="content")
        part["content"] = join_words([_read_part(child) for child in children])
        limit = LIMIT.search(NODES[name].get("content", ""))
        if limit and len(children) > int(limit[1]):
            _refuse(f"“{name}” has {len(children)} parts, and {limit[1]} fit")
    if name == "photo":
        part["content"] = _fill_captions(part["content"])
    return part


def _fill_captions(children: list[Node]) -> list[Node]:
    """Return the title and the line of a photo, an empty one where one is missing."""
    empty = {"photoTitle": {"type": "photoTitle"}, "photoLine": {"type": "photoLine"}}
    given = {child["type"]: child for child in children}
    return list((empty | given).values()) if len(given) == len(children) else children


def _read_mark(mark: Any) -> Node:
    given = _read_dict(mark, place="marks")
    name = _read_type(given, MARKS)
    if "attrs" not in given:
        return given
    return {**given, "attrs": _read_attrs(given["attrs"], name)}


def _read_attrs(given: Any, name: str) -> dict[str, Any]:
    """Return the values that a part gives, and none that it leaves out."""
    values = _read_values(_read_dict(given, place="attrs"), VALUES[name])
    return {key: values[key] for key in given}


def _read_type(given: Node, known: Iterable[str]) -> str:
    name = given.get("type")
    if name is None:
        _refuse("“type” is missing")
    if not isinstance(name, str) or name not in known:
        _refuse(f"“{_shorten(name)}” is not known{_suggest(name, known)}")
    return name


def _read_photo(name: str, given: Any) -> DraftPhoto:
    """Return a photo with what the file says of it, or refuse it by its name."""
    with _at(f"in the photo “{_shorten(name)}”, "):
        values = _read_values(_read_dict(given), PHOTO)
        content = _read_data(values.pop("data"))
    day = values["licence_read_on"]
    values["licence_read_on"] = date.fromisoformat(day) if day else None
    return DraftPhoto(
        file=values.pop("file") or name,
        content=content,
        sku=values.pop("piece"),
        values=values,
    )


def _read_data(data: str) -> bytes:
    if data.startswith("data:"):
        data = data.partition(",")[2]
    try:
        return base64.b64decode("".join(data.split()), validate=True)
    except (binascii.Error, ValueError):
        _refuse("“data” does not hold a photo")


def _read_values(given: Node, rules: Node) -> dict[str, Any]:
    """Return a value for each rule: the given one, checked, or the default."""
    _check_names(given, tuple(rules))
    values: dict[str, Any] = {}
    for name, rule in rules.items():
        value = given.get(name)
        if value is None:
            default = rule["default"]
            value = list(default) if isinstance(default, list) else default
        elif rule["type"] == "rows":
            value = _read_rows(name, value, rule)
        elif fault := _find_fault(value, rule):
            _refuse(f"“{name}” {fault}")
        values[name] = value
    return values


def _read_rows(name: str, given: Any, rule: Node) -> list[dict[str, Any]]:
    """Return the rows of a field, such as its facts, or refuse one by its number."""
    given = _read_list(given, place=name)
    if len(given) > rule["max"]:
        _refuse(f"“{name}” has {len(given)} rows, and {rule['max']} fit")
    rows = []
    for number, row in enumerate(given, 1):
        with _at(f"in “{name}”, number {number}, "):
            rows.append(_read_values(_read_dict(row), rule["of"]))
    return rows


def _find_fault(value: Any, rule: Node) -> str:
    """Return why a value does not fit its rule, or nothing when it does."""
    kind = rule["type"]
    if kind == "choice":
        options = rule["of"]
        if any(value == one and type(value) is type(one) for one in options):
            return ""
        return f"can only be {_name_options(options)}"
    if kind == "number":
        least = rule.get("min", 1)
        if type(value) is int and least <= value <= rule["max"]:
            return ""
        return f"can only be a whole number from {least} to {rule['max']}"
    if kind == "names":
        if (
            isinstance(value, list)
            and len(value) <= rule["max"]
            and all(isinstance(name, str) for name in value)
        ):
            return ""
        return f"can only be a list of up to {rule['max']} SKUs"
    if not isinstance(value, str):
        return "can only be words in quotation marks"
    if kind == "date":
        return "" if _is_day(value) else "can only be a day such as 2026-12-24"
    if len(value) > rule["max"]:
        return f"has {len(value)} letters, and {rule['max']} fit"
    if kind == "slug" and not SLUG.fullmatch(value):
        return "can only hold small letters, numbers and hyphens"
    if kind == "address" and value and not is_address(value=value):
        return "can only be an address that begins with / or https://"
    if kind == "web" and not _is_web_address(value):
        return "can only be an address that begins with https://"
    return ""


def _is_day(value: str) -> bool:
    try:
        return not value or date.fromisoformat(value).isoformat() == value
    except ValueError:
        return False


def _is_web_address(value: str) -> bool:
    try:
        URLValidator(schemes=["http", "https"])(value or "https://example.com")
    except ValidationError:
        return False
    return True


def _name_options(options: Iterable[Any]) -> str:
    """Return the options of a choice as a sentence lists them."""
    names = [json.dumps(one).strip('"') for one in options if one != ""]
    return " or ".join([", ".join(names[:-1]), names[-1]]) if names[1:] else names[0]


def _check_names(given: Node, known: Sequence[str]) -> None:
    """Refuse a name that means nothing here, with the one that was meant."""
    for name in given:
        if name not in known:
            _refuse(f"“{_shorten(name)}” is not known{_suggest(name, known)}")


def _suggest(name: Any, known: Iterable[str]) -> str:
    close = get_close_matches(str(name), known, n=1)
    return f", but “{close[0]}” is" if close else ""


def _shorten(name: Any) -> str:
    return Truncator(str(name)).chars(EXCERPT_LETTERS)


def _read_dict(given: Any, *, place: str = "") -> Node:
    if not isinstance(given, dict):
        start = f"in “{place}” " if place else ""
        _refuse(f"{start}there are no names with values in curly brackets")
    return given


def _read_list(given: Any, *, place: str) -> list[Any]:
    if not isinstance(given, list):
        _refuse(f"in “{place}” there is no list in square brackets")
    return given


def _quote(node: Any) -> str:
    """Return the first words of a part, to find it by, or its type without words."""
    words = " ".join("".join(_list_words(node)).split())
    if words:
        return f"“{_shorten(words)}”, "
    name = node.get("type") if isinstance(node, dict) else None
    return f"{name}, " if name in BLOCKS else ""


def _list_words(node: Any) -> Iterator[str]:
    """Yield the words of a part as its reader meets them, however broken it is."""
    if isinstance(node, dict):
        for name, value in node.items():
            if name == "text" and isinstance(value, str):
                yield value
            elif name in {"heading", "caption"} and isinstance(value, str):
                yield f"{value} "
            else:
                yield from _list_words(value)
    elif isinstance(node, list):
        for value in node:
            yield from _list_words(value)
        yield " "


def _without_names(node: Node) -> Node:
    """Return a part as the schema has it, without the names that only files hold."""
    plain = dict(node)
    names = ONLY_IN_FILES.get(node["type"])
    if names and "attrs" in node:
        plain["attrs"] = {
            name: value for name, value in node["attrs"].items() if name not in names
        }
    if "content" in node:
        plain["content"] = [_without_names(child) for child in node["content"]]
    return plain
