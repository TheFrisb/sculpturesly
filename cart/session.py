from django.http import HttpRequest

from cart.models import Cart
from cart.services import merge_carts

SESSION_KEY = "cart_token"


def get_request_cart(request: HttpRequest) -> Cart | None:
    """Return the cart of the request's visitor: the user's, else the session's.

    Args:
        request: Request with session and auth middleware applied.

    Returns:
        The cart, or None when the visitor has none yet.
    """
    if request.user.is_authenticated:
        return Cart.objects.filter(user=request.user).first()
    return _guest_cart(token=request.session.get(SESSION_KEY))


def get_or_create_request_cart(request: HttpRequest) -> Cart:
    """Return the visitor's cart, creating it on first use.

    Args:
        request: Request with session and auth middleware applied.
    """
    if request.user.is_authenticated:
        return Cart.objects.get_or_create(user=request.user)[0]
    cart = _guest_cart(token=request.session.get(SESSION_KEY))
    if cart is None:
        cart = Cart.objects.create()
        request.session[SESSION_KEY] = str(cart.token)
    return cart


def merge_guest_cart(request: HttpRequest) -> None:
    """Fold the session's guest cart into the signed-in user's cart.

    Args:
        request: Request whose user is authenticated.
    """
    guest = _guest_cart(token=request.session.pop(SESSION_KEY, None))
    if guest is None:
        return
    target, _ = Cart.objects.get_or_create(user=request.user)
    merge_carts(source=guest, target=target)


def adopt_guest_cart(request: HttpRequest, *, cart: Cart) -> None:
    """Make an ownerless cart the visitor's cart and keep its token in the session.

    A signed-in visitor's cart is their account's, so the ownerless cart is folded
    into that one instead, with its addresses when that one has none.

    Args:
        request: Request with session and auth middleware applied.
        cart: Ownerless cart to adopt.
    """
    if request.user.is_authenticated:
        target, _ = Cart.objects.get_or_create(user=request.user)
        merge_carts(source=cart, target=target, keep_addresses=True)
        return
    previous = _guest_cart(token=request.session.get(SESSION_KEY))
    if previous is not None:
        merge_carts(source=previous, target=cart)
    request.session[SESSION_KEY] = str(cart.token)


def _guest_cart(*, token: str | None) -> Cart | None:
    """Return the ownerless cart with that token, if any."""
    if not token:
        return None
    return Cart.objects.filter(token=token, user=None).first()
