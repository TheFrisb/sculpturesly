"""Who may see and write stories that are not public."""

from django.http import HttpRequest

from accounts.models import User


def may(request: HttpRequest, action: str) -> bool:
    """Return whether the signed-in person may do something with stories.

    Args:
        action: view, add, change or delete, as in the rights of the admin. Who may
            change stories may also see them.
    """
    user = request.user
    rights = (action, "change") if action == "view" else (action,)
    return (
        isinstance(user, User)
        and user.is_active
        and user.is_staff
        and any(user.has_perm(f"content.{right}_post") for right in rights)
    )
