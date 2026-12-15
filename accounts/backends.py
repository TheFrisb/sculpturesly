from typing import Any

from django.contrib.auth.backends import ModelBackend
from django.db.models import Q
from django.http import HttpRequest

from accounts.models import User
from common.emails import normalize_email


class EmailOrUsernameBackend(ModelBackend):
    """Authenticates with either the account's email or its username."""

    def authenticate(
        self,
        request: HttpRequest | None,
        username: str | None = None,
        password: str | None = None,
        **kwargs: Any,
    ) -> User | None:
        """Return the active user whose email or username and password match.

        Called by django.contrib.auth.authenticate with the sign-in name as
        username. An email match wins over a username match, and an unknown name
        still costs one password hash, so timing does not reveal which names exist.
        """
        if username is None or password is None:
            return None
        email = normalize_email(username)
        matches = list(User.objects.filter(Q(email=email) | Q(username=username))[:2])
        user = next((match for match in matches if match.email == email), None)
        if user is None and matches:
            user = matches[0]
        if user is None:
            User().set_password(password)
            return None
        if user.check_password(password) and self.user_can_authenticate(user):
            return user
        return None
