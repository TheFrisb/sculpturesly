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
    """An outside service could not be reached, or refused what it was sent.

    is_transient says whether sending the same thing again may work: a timeout,
    a broken connection, a rate limit or a server error may pass; any other
    refusal will not.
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
    """Post payload as JSON to an outside service and return the answer's body.

    Call it outside a database transaction.

    Args:
        url: Address to post to.
        payload: Body; must be JSON-serializable.
        service: Name of the service, for the error's message.
        headers: Headers beside Content-Type.
        timeout: Seconds to wait for the service.

    Raises:
        OutboundError: when the service cannot be reached or answers with an
            error status; the message carries the status and the start of the
            answer, never the payload.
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
        refusal = exc.read().decode(errors="replace")[:REFUSAL_LENGTH]
        raise OutboundError(
            f"{service} refused the request: {exc.code} {refusal}",
            is_transient=exc.code >= SERVER_ERROR or exc.code == TOO_MANY_REQUESTS,
        ) from exc
    except (OSError, HTTPException) as exc:
        raise OutboundError(
            f"{service} could not be reached: {type(exc).__name__} {exc}",
            is_transient=True,
        ) from exc


def read_json(body: bytes, *, service: str) -> Any:
    """Return the JSON an outside service answered with.

    Args:
        body: The answer's body, from post_json.
        service: Name of the service, for the error's message.

    Raises:
        OutboundError: when the body is not JSON, as a gateway's error page is;
            sending again may work.
    """
    try:
        return json.loads(body)
    except ValueError as exc:
        raise OutboundError(
            f"{service} answered with something other than JSON", is_transient=True
        ) from exc
