from typing import Any

from accounts.models import User
from common.emails import normalize_email


def owns_email(*, user: Any, email: str) -> bool:
    """Tell whether email is the confirmed address of a signed-in user.

    Args:
        user: request.user, signed in or anonymous.
        email: Address as typed; case and surrounding spaces do not matter.
    """
    return (
        isinstance(user, User)
        and user.email_verified_at is not None
        and normalize_email(user.email) == normalize_email(email)
    )
