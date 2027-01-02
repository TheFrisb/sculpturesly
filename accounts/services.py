import logging
import secrets
import uuid
from datetime import timedelta
from itertools import chain
from typing import Any

from django.conf import settings
from django.contrib.auth import authenticate
from django.contrib.auth.password_validation import validate_password
from django.contrib.auth.tokens import default_token_generator
from django.db import transaction
from django.db.models import ProtectedError, Q, QuerySet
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
from common.seo import absolute_url
from mailer.services import delete_emails_to, send_email, was_sent_recently

logger = logging.getLogger(__name__)

DEFAULT_FLAGS = ("is_default_shipping", "is_default_billing")
PASSWORD_RESET_TEMPLATE = "accounts/emails/password_reset"
CONFIRM_EMAIL_TEMPLATE = "accounts/emails/confirm_email"
CONFIRM_EMAIL_CHANGE_TEMPLATE = "accounts/emails/confirm_email_change"
ACCOUNT_EXISTS_TEMPLATE = "accounts/emails/account_exists"
ACCOUNT_EMAILS = "accounts/emails/"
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
        email: Sign-in address; stored trimmed and lowercased.
        password: Raw password, checked against AUTH_PASSWORD_VALIDATORS.
        username: Sign-in name; a random one is generated when omitted.

    Raises:
        EmailTakenError: when another account uses the email.
        ValidationError: when the password fails a validator.
    """
    user = User(
        username=username or uuid.uuid4().hex,
        email=normalize_email(email),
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
    """Email the owner of an address that a sign-up was attempted with it.

    Lets the create-account page respond identically for taken addresses, which
    prevents account enumeration. An unconfirmed account is sent its confirmation
    link instead. Sends nothing to an inactive or unknown account, or within
    EMAIL_LINK_COOLDOWN_MINUTES of the previous email.
    """
    user = User.objects.filter(email=normalize_email(email)).first()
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
            "url": absolute_url(reverse("accounts:sign-in")),
            "reset_url": absolute_url(reverse("accounts:password-forgot")),
        },
    )
    logger.info("User %s reminded of their account", user.pk)


def delete_unconfirmed_users() -> int:
    """Delete stale unconfirmed accounts and the email log of their addresses.

    An account is stale EMAIL_CONFIRMATION_TTL_HOURS plus UNCONFIRMED_MARGIN after
    its creation, unless a later link is valid or expired within UNCONFIRMED_MARGIN.
    Staff, superusers and accounts with orders are kept. Only account emails leave the
    log, because the address may also have guest orders or a newsletter sign-up.

    Each account is checked again under a lock on its confirmation, then on itself, the
    order confirm_email locks them in; one locked by another transaction is skipped.

    Returns:
        The number of accounts deleted.
    """
    link_cutoff = timezone.now() - UNCONFIRMED_MARGIN
    cutoff = link_cutoff - timedelta(hours=settings.EMAIL_CONFIRMATION_TTL_HOURS)
    stale = User.objects.filter(
        email_verified_at=None,
        is_staff=False,
        is_superuser=False,
        created_at__lt=cutoff,
        orders=None,
    ).exclude(email_confirmation__expires_at__gte=link_cutoff)
    deleted = 0
    for user_id in list(stale.values_list("pk", flat=True)):
        with transaction.atomic():
            EmailConfirmation.objects.select_for_update().filter(user=user_id).first()
            user = (
                stale.select_for_update(of=("self",), skip_locked=True)
                .filter(pk=user_id)
                .first()
            )
            if user is None:
                continue
            delete_user(user=user)
        deleted += 1
    if deleted:
        logger.info("Deleted %s unconfirmed account(s)", deleted)
    return deleted


def authenticate_user(*, identifier: str, password: str) -> User:
    """Return the confirmed, active user matching a sign-in name and password.

    Args:
        identifier: The account's email or username.

    Raises:
        InvalidCredentialsError: when nothing matches or the account is inactive.
        EmailNotVerifiedError: when the password is right but the email is not
            confirmed; params carry email.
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
    """Email the confirmation link to an address with a pending confirmation.

    Sends nothing to an unknown address, or within EMAIL_LINK_COOLDOWN_MINUTES of
    the previous link. An unexpired link is reused, so earlier emails stay valid.
    """
    email = normalize_email(email)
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


def confirm_email(*, token: str, password: str) -> User:
    """Set the address a confirmation link was sent to as the user's confirmed email.

    Deletes the confirmation, and notifies the previous address when it differs. The
    password proves that whoever opened the link also owns the account: anyone can
    create an account with another person's address, whose owner then gets the link.

    Raises:
        EmailConfirmationInvalidError: when no active account has the token pending.
        EmailConfirmationExpiredError: when the link has expired; params carry email.
        WrongPasswordError: when password is not the account's password.
        EmailTakenError: when another account has taken the address since.
    """
    now = timezone.now()
    with transaction.atomic():
        confirmation = (
            EmailConfirmation.objects.select_for_update(of=("self",))
            .select_related("user")
            .filter(token=token, user__is_active=True)
            .first()
        )
        if confirmation is None:
            raise EmailConfirmationInvalidError()
        if confirmation.expires_at <= now:
            raise EmailConfirmationExpiredError(email=confirmation.email)
        user = confirmation.user
        _check_password(user=user, password=password)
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
    """Store a new email as pending and send a confirmation link to it.

    The account keeps its current email until the link is confirmed.

    Args:
        email: New address; stored trimmed and lowercased.

    Raises:
        WrongPasswordError: when current_password is wrong.
        EmailUnchangedError: when the email is the user's current one.
        EmailTakenError: when an account already uses the email.
    """
    _check_password(user=user, password=current_password)
    email = normalize_email(email)
    if email == user.email:
        raise EmailUnchangedError()
    _check_email_free(email=email)
    with transaction.atomic():
        confirmation = _issue_email_confirmation(user=user, email=email)
    logger.info("User %s asked to change their email", user.pk)
    return confirmation


def change_password(*, user: User, current_password: str, new_password: str) -> User:
    """Replace the user's password and delete their pending email confirmation.

    Args:
        new_password: Raw password, checked against AUTH_PASSWORD_VALIDATORS.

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

    Sends nothing to an unknown address, or within EMAIL_LINK_COOLDOWN_MINUTES of
    the previous link.
    """
    user = User.objects.filter(email=normalize_email(email), is_active=True).first()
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
            "url": absolute_url(
                reverse("accounts:password-reset", args=[uidb64, token])
            ),
        },
        is_sensitive=True,
    )
    logger.info("Password reset link sent to user %s", user.pk)


def get_password_reset_user(*, uidb64: str, token: str) -> User:
    """Return the active user a password reset link belongs to.

    Args:
        uidb64: Base64-encoded user id from the link.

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

    Also confirms the account's email, since the link proves access to it, and
    deletes any pending email confirmation.

    Args:
        uidb64: Base64-encoded user id from the link.
        password: Raw password, checked against AUTH_PASSWORD_VALIDATORS.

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
    """Delete the account of a user who asks for it, as delete_user does.

    Raises:
        WrongPasswordError: when current_password is wrong.
    """
    _check_password(user=user, password=current_password)
    user_id = user.pk
    delete_user(user=user)
    logger.info("User %s deleted their account", user_id)


def delete_user(*, user: User) -> None:
    """Delete the user with their addresses, cart, confirmation and email log.

    The addresses are the saved ones and those typed at checkout; one that an order
    refers to stays with the order. An email address nobody confirmed may be someone
    else's, so only the emails about this account leave its log.

    Locks the user's orders, then their cart, as reopen_checkout does, so that a
    checkout in another tab cannot add an address meanwhile.
    """
    with transaction.atomic():
        pending = EmailConfirmation.objects.filter(user=user).first()
        list(user.orders.select_for_update())
        typed = user.carts.select_for_update().values_list(
            "shipping_address", "billing_address"
        )
        _drop_addresses(
            addresses=Address.objects.filter(
                Q(user=user) | Q(user=None, pk__in=[*chain.from_iterable(typed)])
            )
        )
        user.delete()
        if pending is not None:
            delete_emails_to(
                address=pending.email, template_prefix=CONFIRM_EMAIL_CHANGE_TEMPLATE
            )
        delete_emails_to(
            address=user.email,
            template_prefix="" if user.email_verified_at else ACCOUNT_EMAILS,
        )


def save_address(*, address: Address) -> Address:
    """Save an address and keep at most one default of each kind per user.

    A user's only address becomes the default for both delivery and billing. Locks
    the user row to serialize changes to the defaults.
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
    """Delete a saved address and reassign the defaults it held.

    They move to the user's most recently updated remaining address. An address that
    an order refers to stays with the order. Locks the user row to serialize changes to
    the defaults.
    """
    with transaction.atomic():
        user_id = address.user_id
        if user_id is not None:
            _lock_user(user_id=user_id)
        flags = [flag for flag in DEFAULT_FLAGS if getattr(address, flag)]
        _drop_address(address=address)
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


def _drop_addresses(*, addresses: QuerySet[Address]) -> None:
    """Do what _drop_address does for several, at once when no order refers to one."""
    rows = list(addresses)
    try:
        Address.objects.filter(pk__in=[address.pk for address in rows]).delete()
    except ProtectedError:
        for address in rows:
            _drop_address(address=address)


def _drop_address(*, address: Address) -> None:
    """Delete an address, or only take it from its owner when an order refers to it."""
    try:
        address.delete()
    except ProtectedError:
        Address.objects.filter(pk=address.pk).update(
            user=None,
            **dict.fromkeys(DEFAULT_FLAGS, False),
            last_updated_at=timezone.now(),
        )


def copy_address(*, address: Address) -> Address:
    """Save a copy of an address with no owner and no default flags."""
    return Address.objects.create(**_address_fields(address=address))


def save_first_address(*, user: User, address: Address) -> Address | None:
    """Save a copy of an address as the user's default if they have none saved.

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
    """Return the address's field values without id, owner and default flags."""
    return model_to_dict(address, exclude=["id", "user", *DEFAULT_FLAGS])


def _issue_email_confirmation(*, user: User, email: str) -> EmailConfirmation:
    """Email a confirmation link, reusing the user's unexpired token for that email."""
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
            "url": absolute_url(
                reverse("accounts:email-verify", args=[confirmation.token])
            ),
            "expires_at": confirmation.expires_at,
        },
        is_sensitive=True,
    )
    return confirmation


def _link_sent_recently(*, email: str, templates: tuple[str, ...]) -> bool:
    """Return whether any of templates was emailed to email within the cooldown."""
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
