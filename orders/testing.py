from orders.models import Order


def make_order(**fields: object) -> Order:
    """Create an unpaid order of 10 EUR; fields override its values."""
    values = {
        "email": "anna@example.com",
        "currency": "EUR",
        "subtotal": 10,
        "shipping_price": 0,
        "total": 10,
    }
    return Order.objects.create(**{**values, **fields})
