from typing import Any

from accounts.models import User
from common.emails import normalize_email


def owns_email(*, user: Any, email: str) -> bool:
    """Return whether email is the confirmed address of a signed-in user.

    Args:
        user: request.user, signed in or anonymous.
        email: Address to compare; case and surrounding whitespace are ignored.
    """
    return (
        isinstance(user, User)
        and user.email_verified_at is not None
        and normalize_email(user.email) == normalize_email(email)
    )
