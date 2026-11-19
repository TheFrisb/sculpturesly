CUSTOMER = {
    "first_name": "Ada",
    "last_name": "Lovelace",
    "email": "ada@example.com",
    "is_email_verified": True,
    "since": "July 2026",
    "order_count": 4,
}

COUNTRIES = [
    {"code": "AT", "name": "Austria"},
    {"code": "BE", "name": "Belgium"},
    {"code": "FR", "name": "France"},
    {"code": "DE", "name": "Germany"},
    {"code": "IE", "name": "Ireland"},
    {"code": "IT", "name": "Italy"},
    {"code": "NL", "name": "Netherlands"},
    {"code": "ES", "name": "Spain"},
]

ADDRESSES = [
    {
        "id": 1,
        "first_name": "Ada",
        "last_name": "Lovelace",
        "street": "Keizersgracht 214",
        "postcode": "1016 DZ",
        "city": "Amsterdam",
        "country_code": "NL",
        "country": "Netherlands",
        "phone": "+31 20 555 0142",
        "is_default_shipping": True,
        "is_default_billing": True,
    },
    {
        "id": 2,
        "first_name": "Ada",
        "last_name": "Lovelace",
        "street": "Rue du Page 31",
        "postcode": "1050",
        "city": "Brussels",
        "country_code": "BE",
        "country": "Belgium",
        "phone": "+32 2 555 0178",
        "is_default_shipping": False,
        "is_default_billing": False,
    },
    {
        "id": 3,
        "first_name": "Charles",
        "last_name": "Babbage",
        "street": "Torstraße 97",
        "postcode": "10119",
        "city": "Berlin",
        "country_code": "DE",
        "country": "Germany",
        "phone": "+49 30 555 0116",
        "is_default_shipping": False,
        "is_default_billing": False,
    },
]

HERON = {
    "title": "Standing Heron",
    "detail": "Bronze · 93 cm",
    "image": "shop/images/product/related/heron-600.avif",
}
DIANA = {
    "title": "Diana the Huntress",
    "detail": "Bronze · 62 cm",
    "image": "shop/images/product/huntress-front-600.avif",
}
GREYHOUND = {
    "title": "Running Greyhound",
    "detail": "Bronze · 48 cm",
    "image": "shop/images/product/related/greyhound-600.avif",
}
HORSE = {
    "title": "Rearing Horse",
    "detail": "Bronze · 71 cm",
    "image": "shop/images/product/related/horse-600.avif",
}
STAG = {
    "title": "Resting Stag",
    "detail": "Bronze · 39 cm",
    "image": "shop/images/product/related/stag-600.avif",
}

ORDERS = [
    {
        "number": 1042,
        "placed": "12 November 2026",
        "status": {"label": "Partly shipped", "tone": "accent"},
        "summary": "Standing Heron and 2 more",
        "has_shipped": True,
        "contents": "Three pieces in two parcels",
        "photo": "heron-night",
        "is_open": True,
        "news": (
            "Your Standing Heron left the workshop on 13 November. Diana and the "
            "Greyhound follow within three working days."
        ),
        "steps": [
            {"label": "Placed", "note": "12 Nov", "is_done": True},
            {"label": "Paid", "note": "12 Nov", "is_done": True},
            {"label": "Shipped", "note": "1 of 3 pieces", "is_done": True},
            {"label": "Delivered", "note": "Not yet", "is_done": False},
        ],
        "payment": "Paid by card on 12 November 2026",
        "shipments": [
            {
                "status": {"label": "Shipped", "tone": "success"},
                "note": "Left the workshop on 13 November",
                "carrier": "DHL",
                "tracking_number": "JVGL 0612 3456 7890",
                "is_in_transit": True,
                "lines": [{**HERON, "quantity": 1, "total": "415.00 EUR"}],
            },
            {
                "status": {"label": "Being prepared", "tone": "accent"},
                "note": "Usually leaves within 3 working days",
                "lines": [
                    {**DIANA, "quantity": 1, "total": "489.00 EUR"},
                    {**GREYHOUND, "quantity": 1, "total": "365.00 EUR"},
                ],
            },
        ],
        "subtotal": "1269.00 EUR",
        "discount": {"code": "WELCOME10", "amount": "−126.90 EUR"},
        "delivery": "24.00 EUR",
        "total": "1166.10 EUR",
        "shipping_address": ADDRESSES[0],
        "events": [
            {"date": "13 Nov, 09:12", "text": "Standing Heron shipped with DHL"},
            {"date": "12 Nov, 16:41", "text": "Payment received"},
            {"date": "12 Nov, 16:38", "text": "Order placed"},
        ],
    },
    {
        "number": 1038,
        "placed": "16 November 2026",
        "status": {"label": "Awaiting payment", "tone": "warning"},
        "summary": "Rearing Horse",
        "contents": "One piece",
        "photo": "horse-night",
        "is_open": True,
        "is_awaiting_payment": True,
        "steps": [
            {"label": "Placed", "note": "16 Nov", "is_done": True},
            {"label": "Paid", "note": "Not yet", "is_done": False},
            {"label": "Shipped", "note": "Not yet", "is_done": False},
            {"label": "Delivered", "note": "Not yet", "is_done": False},
        ],
        "held_until": "19 November, 14:05",
        "payment": "Not paid yet",
        "shipments": [{"lines": [{**HORSE, "quantity": 1, "total": "540.00 EUR"}]}],
        "subtotal": "540.00 EUR",
        "delivery": "12.00 EUR",
        "total": "552.00 EUR",
        "shipping_address": ADDRESSES[0],
        "events": [{"date": "16 Nov, 14:05", "text": "Order placed"}],
    },
    {
        "number": 1017,
        "placed": "24 September 2026",
        "status": {"label": "Delivered", "tone": "success"},
        "summary": "Resting Stag × 2",
        "has_shipped": True,
        "contents": "Two pieces in one parcel",
        "photo": "stag-night",
        "steps": [
            {"label": "Placed", "note": "24 Sep", "is_done": True},
            {"label": "Paid", "note": "24 Sep", "is_done": True},
            {"label": "Shipped", "note": "28 Sep", "is_done": True},
            {"label": "Delivered", "note": "2 Oct", "is_done": True},
        ],
        "payment": "Paid by card on 24 September 2026",
        "shipments": [
            {
                "status": {"label": "Delivered", "tone": "success"},
                "note": "Delivered on 2 October",
                "carrier": "PostNL",
                "tracking_number": "3SABCD 0123 4567",
                "lines": [{**STAG, "quantity": 2, "total": "596.00 EUR"}],
            }
        ],
        "subtotal": "596.00 EUR",
        "delivery": "12.00 EUR",
        "total": "608.00 EUR",
        "shipping_address": ADDRESSES[0],
        "events": [
            {"date": "2 Oct, 11:30", "text": "Delivered"},
            {"date": "28 Sep, 08:47", "text": "Resting Stag × 2 shipped with PostNL"},
            {"date": "24 Sep, 20:15", "text": "Payment received"},
            {"date": "24 Sep, 20:13", "text": "Order placed"},
        ],
    },
    {
        "number": 987,
        "placed": "3 July 2026",
        "status": {"label": "Cancelled", "tone": "muted"},
        "summary": "Standing Heron",
        "contents": "One piece",
        "photo": "heron-night",
        "payment": "Refunded to your card on 4 July 2026",
        "shipments": [{"lines": [{**HERON, "quantity": 1, "total": "415.00 EUR"}]}],
        "subtotal": "415.00 EUR",
        "delivery": "18.00 EUR",
        "total": "433.00 EUR",
        "shipping_address": ADDRESSES[1],
        "events": [
            {"date": "4 Jul, 10:02", "text": "Order cancelled and refunded"},
            {"date": "3 Jul, 18:26", "text": "Payment received"},
            {"date": "3 Jul, 18:24", "text": "Order placed"},
        ],
    },
]

SUGGESTIONS = [
    {"slug": "bull", "name": "Murano Bull", "detail": "Glass · 48 cm"},
    {"slug": "bulldog", "name": "Bulldog in Sunglasses", "detail": "Resin · 60 cm"},
    {"slug": "lamp", "name": "Tiffany Table Lamp", "detail": "Stained glass · 63 cm"},
    {"slug": "vase", "name": "Peony Cameo Vase", "detail": "Cameo glass · 33 cm"},
]
