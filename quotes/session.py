from django.http import HttpRequest

from accounts.models import User
from quotes.models import Quote

SESSION_KEY = "quotes"
KEPT = 20


def get_quote_tokens(request: HttpRequest) -> list[str]:
    """Return the tokens of the quotes that were asked for in this browser."""
    return request.session.get(SESSION_KEY, [])


def get_request_user(request: HttpRequest) -> User | None:
    """Return the signed-in user, or None."""
    return request.user if isinstance(request.user, User) else None


def remember_quote(request: HttpRequest, *, quote: Quote) -> None:
    """Keep the quote as one that was asked for in this browser."""
    tokens = [token for token in get_quote_tokens(request) if token != str(quote.token)]
    request.session[SESSION_KEY] = [*tokens, str(quote.token)][-KEPT:]


def is_own_quote(request: HttpRequest, *, quote: Quote) -> bool:
    """Return whether the visitor asked for the quote, and may see its email address."""
    if quote.user_id is not None and quote.user_id == request.user.pk:
        return True
    return str(quote.token) in get_quote_tokens(request)
