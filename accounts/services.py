import logging
import secrets
import uuid
from datetime import timedelta
from typing import Any

from django.conf import settings
from django.contrib.auth import authenticate
from django.contrib.auth.password_validation import validate_password
from django.contrib.auth.tokens import default_token_generator
from django.db import transaction
from django.forms.models import model_to_dict
from django.urls import reverse
from django.utils import timezone
from django.utils.encoding import force_bytes
from django.utils.http import urlsafe_base64_decode, urlsafe_base64_encode

from accounts.exceptions import (
    EmailConfirmationExpiredError,
    EmailConfirmationInvalidError,
    EmailNotVerifiedError,
    EmailTakenError,
    EmailUnchangedError,
    InvalidCredentialsError,
    PasswordResetLinkInvalidError,
    WrongPasswordError,
)
from accounts.models import Address, EmailConfirmation, User
from common.emails import normalize_email
from mailer.services import delete_emails_to, send_email, was_sent_recently

logger = logging.getLogger(__name__)

DEFAULT_FLAGS = ("is_default_shipping", "is_default_billing")
PASSWORD_RESET_TEMPLATE = "accounts/emails/password_reset"
CONFIRM_EMAIL_TEMPLATE = "accounts/emails/confirm_email"
CONFIRM_EMAIL_CHANGE_TEMPLATE = "accounts/emails/confirm_email_change"
ACCOUNT_EXISTS_TEMPLATE = "accounts/emails/account_exists"
UNCONFIRMED_MARGIN = timedelta(hours=24)


def register_user(
    *,
    email: str,
    password: str,
    first_name: str = "",
    last_name: str = "",
    username: str | None = None,
) -> User:
    """Create an unconfirmed account and email its confirmation link.

    Args:
        email: Address to sign in with; stored lowercased.
        password: Raw password, checked against AUTH_PASSWORD_VALIDATORS.
        first_name: Given name.
        last_name: Family name.
        username: Sign-in name; a random one is generated when omitted.

    Returns:
        The saved user, with email_verified_at still empty.

    Raises:
        EmailTakenError: when another account uses the email.
        ValidationError: when the password fails a validator.
    """
    user = User(
        username=username or uuid.uuid4().hex,
        email=_normalize_email(email=email),
        first_name=first_name,
        last_name=last_name,
    )
    validate_password(password, user)
    user.set_password(password)
    _check_email_free(email=user.email)
    with transaction.atomic():
        user.save()
        _issue_email_confirmation(user=user, email=user.email)
    logger.info("User %s registered", user.pk)
    return user


def remind_account_owner(*, email: str) -> None:
    """Tell the owner of an address that someone tried to open an account with it.

    The create-account page answers the same whether or not the address has an
    account, so it gives none away; this email is how the owner learns what
    happened. An account that awaits confirmation gets its link again instead.
    Nothing is sent to an inactive account, or when this email went to the
    address in the last EMAIL_LINK_COOLDOWN_MINUTES.

    Args:
        email: Address the visitor entered.
    """
    user = User.objects.filter(email=_normalize_email(email=email)).first()
    if user is None or not user.is_active:
        return
    if user.email_verified_at is None:
        resend_email_confirmation(email=user.email)
        return
    if _link_sent_recently(email=user.email, templates=(ACCOUNT_EXISTS_TEMPLATE,)):
        return
    send_email(
        to=user.email,
        template=ACCOUNT_EXISTS_TEMPLATE,
        context={
            "user": user,
            "url": _absolute_url("accounts:sign-in"),
            "reset_url": _absolute_url("accounts:password-forgot"),
        },
    )
    logger.info("User %s reminded of their account", user.pk)


def delete_unconfirmed_users() -> int:
    """Delete the accounts whose confirmation link went unopened for too long.

    An account goes once it is UNCONFIRMED_MARGIN older than its link's life, with
    the emails sent to its address. Staff accounts, which are made without a link,
    and an account that has an order are kept.

    Returns:
        The number of accounts deleted.
    """
    cutoff = timezone.now() - (
        timedelta(hours=settings.EMAIL_CONFIRMATION_TTL_HOURS) + UNCONFIRMED_MARGIN
    )
    stale = User.objects.filter(
        email_verified_at=None,
        is_staff=False,
        is_superuser=False,
        created_at__lt=cutoff,
        orders=None,
    )
    deleted = 0
    for user in stale:
        with transaction.atomic():
            address = user.email
            user.delete()
            delete_emails_to(address=address)
        deleted += 1
    if deleted:
        logger.info("Deleted %s unconfirmed account(s)", deleted)
    return deleted


def authenticate_user(*, identifier: str, password: str) -> User:
    """Return the confirmed, active user matching a sign-in name and password.

    Args:
        identifier: The account's email or username.
        password: Raw password.

    Raises:
        InvalidCredentialsError: when nothing matches or the account is inactive.
        EmailNotVerifiedError: when the password is right but the email is not
            confirmed yet; params carry email.
    """
    user = authenticate(username=identifier, password=password)
    if not isinstance(user, User):
        logger.info("Sign-in failed: wrong credentials or inactive account")
        raise InvalidCredentialsError()
    if user.email_verified_at is None:
        logger.info("Sign-in refused for user %s: email not confirmed", user.pk)
        raise EmailNotVerifiedError(email=user.email)
    logger.info("User %s signed in", user.pk)
    return user


def resend_email_confirmation(*, email: str) -> None:
    """Email the confirmation link again to an address that awaits confirmation.

    Nothing is sent when a confirmation link went to the address in the last
    EMAIL_LINK_COOLDOWN_MINUTES. A link that has not expired is sent again
    as it is, so an earlier email still works.

    Args:
        email: Address the link was, or should have been, sent to.
    """
    email = _normalize_email(email=email)
    if _link_sent_recently(
        email=email, templates=(CONFIRM_EMAIL_TEMPLATE, CONFIRM_EMAIL_CHANGE_TEMPLATE)
    ):
        logger.info("Confirmation link not sent again: one went out recently")
        return
    pending = (
        EmailConfirmation.objects.filter(email=email).select_related("user").first()
    )
    user = (
        pending.user
        if pending is not None
        else User.objects.filter(
            email=email, email_verified_at=None, is_active=True
        ).first()
    )
    if user is not None:
        _issue_email_confirmation(user=user, email=email)


def confirm_email(*, token: str) -> User:
    """Confirm the address a confirmation link was sent to and make it the email.

    Args:
        token: Token from the link.

    Returns:
        The user, with the confirmed email and email_verified_at set.

    Raises:
        EmailConfirmationInvalidError: when no pending confirmation has the token.
        EmailConfirmationExpiredError: when the link is too old; params carry email.
        EmailTakenError: when another account took the address in the meantime.
    """
    now = timezone.now()
    with transaction.atomic():
        confirmation = (
            EmailConfirmation.objects.select_for_update(of=("self",))
            .select_related("user")
            .filter(token=token)
            .first()
        )
        if confirmation is None:
            raise EmailConfirmationInvalidError()
        if confirmation.expires_at <= now:
            raise EmailConfirmationExpiredError(email=confirmation.email)
        user = confirmation.user
        previous_email = user.email
        _check_email_free(email=confirmation.email, user=user)
        user.email = confirmation.email
        user.email_verified_at = now
        user.save(update_fields=["email", "email_verified_at", "last_updated_at"])
        confirmation.delete()
        if previous_email != user.email:
            send_email(
                to=previous_email,
                template="accounts/emails/email_changed",
                context={"user": user, "email": user.email},
            )
    logger.info(
        "User %s confirmed %s",
        user.pk,
        "a new email" if previous_email != user.email else "their email",
    )
    return user


def request_email_change(
    *, user: User, email: str, current_password: str
) -> EmailConfirmation:
    """Store a new email as pending and send its confirmation link to it.

    Args:
        user: Signed-in user asking for the change.
        email: New address; stored lowercased.
        current_password: Raw current password, proving who is asking.

    Returns:
        The pending confirmation.

    Raises:
        WrongPasswordError: when current_password is wrong.
        EmailUnchangedError: when the email is the user's current one.
        EmailTakenError: when an account already uses the email.
    """
    _check_password(user=user, password=current_password)
    email = _normalize_email(email=email)
    if email == user.email:
        raise EmailUnchangedError()
    _check_email_free(email=email)
    with transaction.atomic():
        confirmation = _issue_email_confirmation(user=user, email=email)
    logger.info("User %s asked to change their email", user.pk)
    return confirmation


def change_password(*, user: User, current_password: str, new_password: str) -> User:
    """Replace the password of a signed-in user.

    Args:
         user: Signed-in user.
         current_password: Raw current password.
         new_password: Raw new password, checked against AUTH_PASSWORD_VALIDATORS.

     Raises:
         WrongPasswordError: when current_password is wrong.
         ValidationError: when new_password fails a validator.
    """
    _check_password(user=user, password=current_password)
    validate_password(new_password, user)
    user.set_password(new_password)
    with transaction.atomic():
        user.save(update_fields=["password", "last_updated_at"])
        EmailConfirmation.objects.filter(user=user).delete()
    logger.info("User %s changed their password", user.pk)
    return user


def request_password_reset(*, email: str) -> None:
    """Email a password reset link to the active account with that address.

    Nothing is sent when a reset link went to the address in the last
    EMAIL_LINK_COOLDOWN_MINUTES.

    Args:
         email: Address the visitor entered.
    """
    user = User.objects.filter(
        email=_normalize_email(email=email), is_active=True
    ).first()
    if user is None:
        return
    if _link_sent_recently(email=user.email, templates=(PASSWORD_RESET_TEMPLATE,)):
        logger.info(
            "Password reset link for user %s not sent: one went out recently", user.pk
        )
        return
    uidb64 = urlsafe_base64_encode(force_bytes(user.pk))
    token = default_token_generator.make_token(user)
    send_email(
        to=user.email,
        template=PASSWORD_RESET_TEMPLATE,
        context={
            "user": user,
            "url": _absolute_url("accounts:password-reset", uidb64, token),
        },
        is_sensitive=True,
    )
    logger.info("Password reset link sent to user %s", user.pk)


def get_password_reset_user(*, uidb64: str, token: str) -> User:
    """Return the user a password reset link belongs to.

    Args:
         uidb64: Encoded user id from the link.
         token: Token from the link.

     Raises:
         PasswordResetLinkInvalidError: when the link is malformed, expired or used.
    """
    try:
        user_id = int(urlsafe_base64_decode(uidb64))
    except (ValueError, OverflowError):
        raise PasswordResetLinkInvalidError() from None
    user = User.objects.filter(pk=user_id, is_active=True).first()
    if user is None or not default_token_generator.check_token(user, token):
        raise PasswordResetLinkInvalidError()
    return user


def reset_password(*, uidb64: str, token: str, password: str) -> User:
    """Set a new password through a password reset link.

    Args:
         uidb64: Encoded user id from the link.
         token: Token from the link.
         password: Raw new password, checked against AUTH_PASSWORD_VALIDATORS.

     Raises:
         PasswordResetLinkInvalidError: when the link is malformed, expired or used.
         ValidationError: when the password fails a validator.
    """
    user = get_password_reset_user(uidb64=uidb64, token=token)
    validate_password(password, user)
    user.set_password(password)
    user.email_verified_at = user.email_verified_at or timezone.now()
    with transaction.atomic():
        user.save(update_fields=["password", "email_verified_at", "last_updated_at"])
        EmailConfirmation.objects.filter(user=user).delete()
    logger.info("User %s reset their password by link", user.pk)
    return user


def delete_account(*, user: User, current_password: str) -> None:
    """Delete the user with their addresses, cart, confirmation and email log.

    The log of emails sent to the account's address, and to an address it was
    confirming, goes too.

    Args:
        user: User to delete.
        current_password: Raw current password, proving who is asking.

    Raises:
        WrongPasswordError: when current_password is wrong.
        ProtectedError: when an order points at one of the user's saved addresses
            instead of a copy from copy_address.
    """
    _check_password(user=user, password=current_password)
    user_id = user.pk
    with transaction.atomic():
        addresses = {user.email}
        pending = EmailConfirmation.objects.filter(user=user).first()
        if pending is not None:
            addresses.add(pending.email)
        user.delete()
        for address in addresses:
            delete_emails_to(address=address)
    logger.info("User %s deleted their account", user_id)


def save_address(*, address: Address) -> Address:
    """Save a new or edited address and keep the owner's defaults consistent.

    Args:
         address: Address to save; its user decides whose defaults are touched.
    """
    with transaction.atomic():
        if address.user_id is not None:
            _lock_user(user_id=address.user_id)
            others = Address.objects.filter(user_id=address.user_id).exclude(
                pk=address.pk
            )
            if not others.exists():
                address.is_default_shipping = address.is_default_billing = True
            for flag in DEFAULT_FLAGS:
                if getattr(address, flag):
                    others.filter(**{flag: True}).update(**{flag: False})
        address.save()
    return address


def delete_address(*, address: Address) -> None:
    """Delete a saved address; another one takes over the defaults it held.

    The owner's most recently changed remaining address becomes the default in its
    place.

    Args:
        address: Address to delete.

    Raises:
        ProtectedError: when an order points at the address instead of a copy
            from copy_address.
    """
    with transaction.atomic():
        user_id = address.user_id
        if user_id is not None:
            _lock_user(user_id=user_id)
        flags = [flag for flag in DEFAULT_FLAGS if getattr(address, flag)]
        address.delete()
        if user_id is None or not flags:
            return
        heir = (
            Address.objects.filter(user_id=user_id)
            .order_by("-last_updated_at", "-pk")
            .first()
        )
        if heir is not None:
            Address.objects.filter(pk=heir.pk).update(
                **dict.fromkeys(flags, True), last_updated_at=timezone.now()
            )


def copy_address(*, address: Address) -> Address:
    """Save an ownerless copy of an address that is the default for nothing.

    Args:
         address: Address to copy; left untouched.
    """
    return Address.objects.create(**_address_fields(address=address))


def save_first_address(*, user: User, address: Address) -> Address | None:
    """Save a copy of an address as the user's default when they have none saved.

    Args:
        user: User whose address book may receive the copy.
        address: Address to copy; left untouched.

    Returns:
        The saved copy, default for delivery and billing, or None when the user
        already has a saved address.
    """
    with transaction.atomic():
        _lock_user(user_id=user.pk)
        if Address.objects.filter(user=user).exists():
            return None
        return save_address(
            address=Address(user=user, **_address_fields(address=address))
        )


def _address_fields(*, address: Address) -> dict[str, Any]:
    """Return the address's own field values, without id, owner and default flags."""
    return model_to_dict(address, exclude=["id", "user", *DEFAULT_FLAGS])


def _issue_email_confirmation(*, user: User, email: str) -> EmailConfirmation:
    """Email the link of the user's pending confirmation for email.

    A pending confirmation for the same address that has not expired keeps its
    token, so an earlier email still works; otherwise a new token replaces it.
    """
    confirmation = EmailConfirmation.objects.filter(
        user=user, email=email, expires_at__gt=timezone.now()
    ).first()
    if confirmation is None:
        confirmation, _ = EmailConfirmation.objects.update_or_create(
            user=user,
            defaults={
                "email": email,
                "token": secrets.token_urlsafe(32),
                "expires_at": timezone.now()
                + timedelta(hours=settings.EMAIL_CONFIRMATION_TTL_HOURS),
            },
        )
    template = (
        CONFIRM_EMAIL_TEMPLATE if email == user.email else CONFIRM_EMAIL_CHANGE_TEMPLATE
    )
    send_email(
        to=email,
        template=template,
        context={
            "user": user,
            "email": email,
            "url": _absolute_url("accounts:email-verify", confirmation.token),
            "expires_at": confirmation.expires_at,
        },
        is_sensitive=True,
    )
    return confirmation


def _link_sent_recently(*, email: str, templates: tuple[str, ...]) -> bool:
    """Tell whether an email from one of templates went to email within the cooldown."""
    return any(
        was_sent_recently(
            to=email,
            template=template,
            minutes=settings.EMAIL_LINK_COOLDOWN_MINUTES,
        )
        for template in templates
    )


def _check_email_free(*, email: str, user: User | None = None) -> None:
    """Raise EmailTakenError when an account other than user has the email."""
    taken = User.objects.filter(email=email)
    if user is not None:
        taken = taken.exclude(pk=user.pk)
    if taken.exists():
        raise EmailTakenError()


def _check_password(*, user: User, password: str) -> None:
    """Raise WrongPasswordError when password is not the user's password."""
    if not user.check_password(password):
        raise WrongPasswordError()


def _lock_user(*, user_id: int) -> None:
    """Row-lock the user until commit by bumping its last_updated_at."""
    User.objects.filter(pk=user_id).update(last_updated_at=timezone.now())


def _normalize_email(*, email: str) -> str:
    """Return the email trimmed and lowercased, the form it is stored in."""
    return normalize_email(email)


def _absolute_url(name: str, *args: str) -> str:
    """Return the full URL of a named route, for links that leave the site."""
    return f"{settings.SITE_URL}{reverse(name, args=args)}"
