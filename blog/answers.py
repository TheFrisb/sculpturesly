"""How the writing screen is asked and answered: in JSON, for staff only."""

import json
from collections.abc import Callable, Container
from dataclasses import asdict
from datetime import date, datetime
from functools import wraps
from typing import Any

from django.core.exceptions import (
    RequestDataTooBig,
    ValidationError,
)
from django.http import (
    Http404,
    HttpRequest,
    HttpResponse,
    HttpResponseNotAllowed,
    JsonResponse,
    UnreadablePostError,
)
from django.utils.cache import patch_cache_control
from django.utils.dateparse import parse_date, parse_datetime

from blog.access import may
from common.exceptions import BusinessError
from content.documents import is_text
from content.exceptions import StoryNotReadyError

MOST_IDS = 500

type Values = dict[str, Any]
type View = Callable[..., HttpResponse]
type Right = str | Callable[..., str]


class BadRequestError(Exception):
    """What was sent cannot be read. text says why, for whoever built the sender."""

    def __init__(self, text: str) -> None:
        super().__init__(text)
        self.text = text


def in_json(**rights: Right) -> Callable[[View], View]:
    """Let a view answer the writing screen, whatever happens, in JSON.

    A person without the right gets 403, something that does not exist 404, what cannot
    be read 400, and what a rule refuses 409 with the code and the words of the rule.

    Args:
        **rights: The right on stories that each method needs, such as GET="view", or a
            function that reads it from the values of the address. Other methods get
            405.
    """

    def decorate(view: View) -> View:
        @wraps(view)
        def answer(request: HttpRequest, *args: Any, **kwargs: Any) -> HttpResponse:
            right = rights.get(request.method or "")
            if right is None:
                response: HttpResponse = HttpResponseNotAllowed(list(rights))
            elif not may(request, right if isinstance(right, str) else right(**kwargs)):
                response = JsonResponse({"error": "signed_out"}, status=403)
            else:
                response = _answer(view, request, *args, **kwargs)
            patch_cache_control(response, no_store=True)
            return response

        return answer

    return decorate


def read_json(request: HttpRequest) -> Values:
    """Return the fields that the browser sent as JSON.

    Raises:
        BadRequestError: when the body is not a JSON object.
    """
    try:
        values = json.loads(request.body)
    except RequestDataTooBig as error:
        raise BadRequestError("This is too long.") from error
    except (ValueError, RecursionError, UnreadablePostError) as error:
        raise BadRequestError("This is not JSON.") from error
    if not isinstance(values, dict):
        raise BadRequestError("This is not a JSON object.")
    return values


def read_number(values: Values, name: str) -> int:
    """Return a whole number that must be there.

    Raises:
        BadRequestError: when it is missing or something else.
    """
    value = values.get(name)
    if type(value) is not int or not 0 <= value < 2**63:
        raise BadRequestError(f"{name} is not a whole number.")
    return value


def read_optional_id(values: Values, name: str) -> int | None:
    """Return the id of a row, or None when it is missing or null.

    Raises:
        BadRequestError: when it is something else.
    """
    return None if values.get(name) is None else read_number(values, name)


def read_ids(values: Values, name: str) -> list[int]:
    """Return a list of ids, empty when it is missing.

    Raises:
        BadRequestError: when it is something else or longer than MOST_IDS.
    """
    rows = values.get(name, [])
    if not isinstance(rows, list) or len(rows) > MOST_IDS:
        raise BadRequestError(f"{name} is not a list of ids.")
    return [read_number({name: row}, name) for row in rows]


def read_text(values: Values, name: str, *, most: int, least: int = 0) -> str:
    """Return a text without the spaces around it, empty when it is missing.

    Raises:
        BadRequestError: when it is something else, or shorter or longer than allowed.
    """
    value = values.get(name, "")
    if not is_text(value):
        raise BadRequestError(f"{name} is not a text.")
    if not least <= len(value.strip()) <= most:
        raise BadRequestError(f"{name} has not {least} to {most} letters.")
    return value.strip()


def read_choice(values: Values, name: str, options: Container[str]) -> str:
    """Return one of the options, which must be there.

    Raises:
        BadRequestError: when it is missing or something else.
    """
    value = values.get(name)
    if not isinstance(value, str) or value not in options:
        raise BadRequestError(f"{name} is not one of the choices.")
    return value


def read_flag(values: Values, name: str) -> bool:
    """Return true or false, false when it is missing.

    Raises:
        BadRequestError: when it is something else.
    """
    value = values.get(name, False)
    if not isinstance(value, bool):
        raise BadRequestError(f"{name} is neither true nor false.")
    return value


def read_moment(values: Values, name: str) -> datetime | None:
    """Return a moment written as ISO 8601 with its offset, or None.

    Raises:
        BadRequestError: when it is something else.
    """
    value = values.get(name)
    if value is None:
        return None
    try:
        moment = parse_datetime(value) if isinstance(value, str) else None
    except ValueError:
        moment = None
    if moment is None or moment.tzinfo is None:
        raise BadRequestError(f"{name} is not a moment with its offset from UTC.")
    return moment


def read_day(values: Values, name: str) -> date | None:
    """Return a day written as ISO 8601, or None when it is missing or empty.

    Raises:
        BadRequestError: when it is something else.
    """
    value = values.get(name)
    if value in (None, ""):
        return None
    try:
        day = parse_date(value) if isinstance(value, str) else None
    except ValueError:
        day = None
    if day is None:
        raise BadRequestError(f"{name} is not a day.")
    return day


def _answer(
    view: View, request: HttpRequest, *args: Any, **kwargs: Any
) -> HttpResponse:
    try:
        return view(request, *args, **kwargs)
    except BadRequestError as error:
        return JsonResponse({"error": "bad_request", "text": error.text}, status=400)
    except Http404:
        return JsonResponse({"error": "not_found"}, status=404)
    except ValidationError as error:
        return JsonResponse(_describe(error), status=409)


def _describe(error: ValidationError) -> Values:
    """Return what a rule said, or the first field whose value does not fit."""
    if isinstance(error, BusinessError):
        refusal: Values = {"error": error.code, "text": error.messages[0]}
        if isinstance(error, StoryNotReadyError):
            refusal["problems"] = [asdict(problem) for problem in error.problems]
        return refusal
    field, messages = next(iter(error.message_dict.items()))
    return {"error": "invalid", "field": field, "text": messages[0]}
