import json
import logging
from collections.abc import Callable
from functools import wraps
from http.client import HTTPException
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from django.conf import settings
from django.http import HttpRequest, HttpResponse, HttpResponseForbidden

logger = logging.getLogger(__name__)

SITEVERIFY_URL = "https://challenges.cloudflare.com/turnstile/v0/siteverify"
TOKEN_FIELD = "human"
TOKEN_MAX_LENGTH = 2048
TIMEOUT_SECONDS = 5
MISSING = "missing"
SETUP_ERRORS = frozenset({"missing-input-secret", "invalid-input-secret"})
REFUSAL = (
    "We couldn't confirm that you're not a robot. This form needs JavaScript, and "
    "a content blocker must let challenges.cloudflare.com through. Go back, "
    "reload the page and try again."
)


def human_required(
    view: Callable[..., HttpResponse],
) -> Callable[..., HttpResponse]:
    """Refuse a POST that carries no Turnstile token Cloudflare accepts.

    The form that posts needs data-human, which has the browser fetch the token
    and send it as the human field. A refused post is answered 403 before the
    view runs, so it sends no email and reports no event, and is logged with the
    view's name and Cloudflare's reasons. Other methods pass, as does every post
    while TURNSTILE_SITE_KEY is empty.
    """

    @wraps(view)
    def wrapped(request: HttpRequest, *args: object, **kwargs: object) -> HttpResponse:
        if request.method == "POST" and settings.TURNSTILE_SITE_KEY:
            reasons = _refusal_reasons(token=request.POST.get(TOKEN_FIELD, ""))
            if reasons:
                match = request.resolver_match
                logger.info(
                    "Human check refused at %s: %s",
                    match.view_name if match else "",
                    ",".join(reasons),
                )
                return HttpResponseForbidden(
                    REFUSAL, content_type="text/plain; charset=utf-8"
                )
        return view(request, *args, **kwargs)

    return wrapped


def _refusal_reasons(*, token: str) -> list[str]:
    """Return why Cloudflare refuses the token, or an empty list when it passes.

    A post also passes when Cloudflare cannot be asked or rejects the secret
    key: that is logged as an error, and no customer is kept out by it.
    """
    if not token or len(token) > TOKEN_MAX_LENGTH:
        return [MISSING]
    request = Request(
        SITEVERIFY_URL,
        data=urlencode(
            {"secret": settings.TURNSTILE_SECRET_KEY, "response": token}
        ).encode(),
    )
    try:
        answer = json.loads(_answer(request))
        if answer["success"] is True:
            return []
        reasons = [str(code) for code in answer["error-codes"]]
    except (OSError, HTTPException, ValueError, KeyError, TypeError) as exc:
        logger.error("Human check skipped, no answer: %s", type(exc).__name__)
        return []
    if SETUP_ERRORS.intersection(reasons):
        logger.error("Human check skipped, Cloudflare rejects TURNSTILE_SECRET_KEY")
        return []
    return reasons or ["refused"]


def _answer(request: Request) -> bytes:
    """Return what Cloudflare answers, which comes with a 400 for a wrong secret."""
    try:
        with urlopen(request, timeout=TIMEOUT_SECONDS) as response:
            return response.read()
    except HTTPError as exc:
        return exc.read()
