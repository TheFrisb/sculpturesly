import json
from http.client import HTTPException
from typing import Any
from urllib.error import HTTPError
from urllib.request import Request, urlopen

TIMEOUT_SECONDS = 10
REFUSAL_LENGTH = 500
TOO_MANY_REQUESTS = 429
SERVER_ERROR = 500


class OutboundError(OSError):
    """Failure to reach an outside service, or an unusable or error response from it.

    is_transient marks failures worth retrying: timeouts, broken connections, rate
    limits, server errors and non-JSON responses. Other refusals are permanent.
    """

    def __init__(self, message: str, *, is_transient: bool) -> None:
        super().__init__(message)
        self.is_transient = is_transient


def post_json(
    url: str,
    *,
    payload: dict[str, Any],
    service: str,
    headers: dict[str, str] | None = None,
    timeout: float = TIMEOUT_SECONDS,
) -> bytes:
    """Post payload as JSON to an outside service and return the response body.

    Call outside a database transaction.

    Args:
        service: Name of the service, used in error messages.
        headers: Headers in addition to Content-Type.
        timeout: Socket timeout in seconds.

    Raises:
        OutboundError: when the service cannot be reached or returns an error
            status; the message holds the status and the first REFUSAL_LENGTH
            characters of the response, never the payload.
    """
    request = Request(
        url,
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json", **(headers or {})},
    )
    try:
        with urlopen(request, timeout=timeout) as response:
            return response.read()
    except HTTPError as exc:
        refusal = _read_refusal(exc)
        raise OutboundError(
            f"{service} refused the request: {exc.code} {refusal}",
            is_transient=exc.code >= SERVER_ERROR or exc.code == TOO_MANY_REQUESTS,
        ) from exc
    except (OSError, HTTPException) as exc:
        raise OutboundError(
            f"{service} could not be reached: {type(exc).__name__} {exc}",
            is_transient=True,
        ) from exc


def _read_refusal(error: HTTPError) -> str:
    """Return the start of an error response's body, or "" when it cannot be read."""
    try:
        return error.read().decode(errors="replace")[:REFUSAL_LENGTH]
    except (OSError, HTTPException):
        return ""


def read_json(body: bytes, *, service: str) -> Any:
    """Return the parsed JSON body of an outside service's response.

    Args:
        service: Name of the service, used in error messages.

    Raises:
        OutboundError: when the body is not JSON, such as a gateway's error page;
            transient.
    """
    try:
        return json.loads(body)
    except ValueError as exc:
        raise OutboundError(
            f"{service} answered with something other than JSON", is_transient=True
        ) from exc
