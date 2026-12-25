from typing import Any

DELIVERY_STAGES = [
    {
        "label": "Paid",
        "lead": "The piece is yours",
        "text": (
            "We reserve each piece the moment you place the order. The "
            "confirmation email follows your payment."
        ),
    },
    {
        "label": "Packed",
        "lead": "1 to 2 working days",
        "text": "Pieces in stock are packed and dispatched within 1 to 2 working days.",
    },
    {
        "label": "Shipped",
        "lead": "A tracking link by email",
        "text": (
            "We email a tracking link the moment your parcel leaves, and your "
            "order page shows the same."
        ),
    },
    {
        "label": "Delivered",
        "lead": "Insured to your door",
        "text": (
            "The piece is our responsibility until it is delivered to the address "
            "you gave."
        ),
    },
]

DELIVERY_ANSWERS = [
    {
        "title": "What delivery costs",
        "short": "Shown before you pay",
        "paragraphs": [
            (
                "The price depends on the country and on the weight of the parcel. "
                "It shows at checkout as soon as you choose a country, before you "
                "pay, and it includes VAT."
            ),
            "Pieces marked free delivery travel at our cost.",
        ],
    },
    {
        "title": "More than one piece",
        "short": "Sometimes in separate parcels",
        "paragraphs": [
            (
                "Several pieces in one order can travel in more than one parcel. "
                "Each parcel gets its own tracking link, and your order page shows "
                "which piece is in which."
            ),
        ],
    },
    {
        "title": "Large pieces",
        "short": "The carrier calls first",
        "paragraphs": [
            (
                "The largest pieces travel by freight carrier, who calls before "
                "delivering. Their page asks for your postcode, and we email you the "
                "delivery price."
            ),
        ],
    },
    {
        "title": "If it arrives damaged",
        "short": "We replace it",
        "paragraphs": [
            (
                "Send us a photo and your order number and we replace the piece, or "
                "refund it if you prefer."
            ),
        ],
    },
    {
        "title": "If you change your mind",
        "short": "14 days from delivery",
        "paragraphs": [
            (
                "You have 14 days from delivery to change your mind. Send the piece "
                "back in its original packaging and we refund the full price."
            ),
        ],
        "link": {"label": "How returns work", "name": "shop:returns"},
    },
    {
        "title": "Outside the EU",
        "short": "Not yet",
        "paragraphs": [
            (
                "We deliver within the European Union. If your country is not in "
                "the list, write to us and we tell you what is possible."
            ),
        ],
    },
]

RETURN_STAGES = [
    {
        "label": "Write to us",
        "lead": "Within 14 days of delivery",
        "text": (
            "Send us your order number and tell us which piece is coming back. "
            "You don’t have to give a reason."
        ),
    },
    {
        "label": "We arrange it",
        "lead": "A reply by email",
        "text": "We arrange the return and tell you how the piece travels back.",
    },
    {
        "label": "You pack it",
        "lead": "In its original packaging",
        "text": "Send the piece back in the packaging it arrived in.",
    },
    {
        "label": "We refund you",
        "lead": "The full price",
        "text": "We refund the full price to the payment method you used.",
    },
]

RETURN_SECTIONS = [
    {
        "title": "If you change your mind",
        "paragraphs": [
            (
                "You have 14 days from delivery to change your mind, without giving "
                "a reason. Write to us with your order number and we arrange the "
                "return."
            ),
            (
                "Send the piece back in its original packaging and we refund the "
                "full price to the payment method you used."
            ),
        ],
    },
    {
        "title": "If it arrives damaged",
        "paragraphs": [
            (
                "Send us a photo and your order number and we replace the piece, or "
                "refund it if you prefer."
            ),
            (
                "The piece is our responsibility until it is delivered to the "
                "address you gave, so damage on the way is ours to put right."
            ),
        ],
    },
    {
        "title": "If something is wrong with it",
        "paragraphs": [
            (
                "Nothing on this page limits the rights the law gives you if a "
                "piece is faulty or not as described. Write to us and we put it "
                "right."
            ),
        ],
    },
]

RETURN_ANSWERS = [
    {
        "title": "How long you have",
        "short": "14 days",
        "paragraphs": [
            (
                "The 14 days start on the day the piece is delivered, not on the day "
                "you ordered it."
            ),
        ],
    },
    {
        "title": "The packaging",
        "short": "Keep the box",
        "paragraphs": [
            (
                "Keep the original packaging until you are sure. The piece travels "
                "back in it."
            ),
        ],
    },
    {
        "title": "The cost of sending it back",
        "short": "Yours to pay",
        "paragraphs": [
            (
                "You pay for the journey back. We refund the full price of the "
                "piece once it has arrived."
            ),
        ],
    },
    {
        "title": "When the refund arrives",
        "short": "5 to 10 working days",
        "paragraphs": [
            (
                "We refund you the moment the piece is back with us. Your bank then "
                "takes 5 to 10 working days to show it on your account."
            ),
        ],
    },
    {
        "title": "Your order number",
        "short": "Where to find it",
        "paragraphs": [
            (
                "It is in your order confirmation email and, if you have an account, "
                "on your order page."
            ),
        ],
        "link": {"label": "Your orders", "name": "accounts:orders"},
    },
]

QUESTIONS: list[dict[str, Any]] = [
    {
        "title": "Ordering and paying",
        "questions": [
            {
                "question": "Do I need an account to order?",
                "paragraphs": [
                    (
                        "No. You can order without one. An account lets you follow "
                        "your orders and keeps your delivery details for next time."
                    ),
                ],
            },
            {
                "question": "How can I pay?",
                "paragraphs": [
                    (
                        "By card, Apple Pay or Google Pay. Every purchase is paid "
                        "securely through Stripe, over an encrypted connection. Your "
                        "card number goes straight to Stripe, and we never see or "
                        "store it."
                    ),
                ],
            },
            {
                "question": "Do prices include VAT?",
                "paragraphs": [
                    (
                        "Yes. Every price on the site includes VAT, and so does the "
                        "delivery price you see at checkout."
                    ),
                ],
            },
            {
                "question": "Can I order for a company?",
                "paragraphs": [
                    (
                        "Yes. Tick “Order for a company” at checkout and give "
                        "its name and VAT number. Both go on your order. The price "
                        "stays the same: it includes VAT."
                    ),
                ],
            },
            {
                "question": "Is the piece held for me while I pay?",
                "paragraphs": [
                    (
                        "Yes. We reserve each piece the moment you place the order. If "
                        "the payment is not completed, the reservation ends and the "
                        "piece goes back on sale."
                    ),
                ],
            },
            {
                "question": "When is my order confirmed?",
                "paragraphs": [
                    (
                        "When our confirmation email arrives, which follows your "
                        "payment. If we cannot supply a piece you have paid for, we "
                        "tell you and refund it in full."
                    ),
                ],
            },
        ],
    },
    {
        "title": "Delivery",
        "questions": [
            {
                "question": "Where do you deliver?",
                "paragraphs": ["Within the European Union."],
                "link": {"label": "How delivery works", "name": "shop:delivery"},
            },
            {
                "question": "How long does it take?",
                "paragraphs": [
                    (
                        "We pack and dispatch your order within 1 to 2 working days "
                        "of you placing it. How long the journey takes after that "
                        "depends on the country."
                    ),
                ],
            },
            {
                "question": "What does delivery cost?",
                "paragraphs": [
                    (
                        "It depends on the country and on the weight of the parcel. "
                        "The price shows at checkout as soon as you choose a country, "
                        "before you pay. Pieces marked free delivery travel at our "
                        "cost."
                    ),
                ],
            },
            {
                "question": "Where is my order?",
                "paragraphs": [
                    (
                        "We email a tracking link the moment your parcel leaves, and "
                        "your order page shows the same."
                    ),
                ],
                "link": {"label": "Your orders", "name": "accounts:orders"},
            },
            {
                "question": "Will my pieces arrive together?",
                "paragraphs": [
                    (
                        "Not always. Several pieces in one order can travel in more "
                        "than one parcel, each with its own tracking link."
                    ),
                ],
            },
            {
                "question": "How are large pieces delivered?",
                "paragraphs": [
                    (
                        "The largest pieces travel by freight carrier, who calls "
                        "before delivering. Choose “Ask for a delivery price” on the "
                        "piece’s page and give your postcode: we email you the price "
                        "and the days it takes. Asking is free, and you order from "
                        "the link in that email."
                    ),
                ],
            },
        ],
    },
    {
        "title": "Returns",
        "questions": [
            {
                "question": "Can I send a piece back?",
                "paragraphs": [
                    (
                        "Yes, within 14 days of delivery and without giving a reason. "
                        "Write to us with your order number and we arrange the return."
                    ),
                ],
                "link": {"label": "How returns work", "name": "shop:returns"},
            },
            {
                "question": "What if it arrives damaged?",
                "paragraphs": [
                    (
                        "Send us a photo and your order number and we replace the "
                        "piece, or refund it if you prefer."
                    ),
                ],
            },
            {
                "question": "How do I get my money back?",
                "paragraphs": [
                    "We refund the full price to the payment method you used.",
                ],
            },
        ],
    },
    {
        "title": "The pieces",
        "questions": [
            {
                "question": "Will mine look exactly like the photo?",
                "paragraphs": [
                    (
                        "Close, never identical. Each piece is cast and finished by "
                        "hand, so patina, colour and small details vary from one piece "
                        "to the next, and from the photographs."
                    ),
                ],
            },
            {
                "question": "Are the sizes exact?",
                "paragraphs": [
                    "Sizes and weights are measured by hand and may differ slightly.",
                ],
            },
            {
                "question": "How do I look after bronze?",
                "paragraphs": [
                    (
                        "Dust it with a soft dry cloth. Once or twice a year, a thin "
                        "coat of clear wax polish keeps the patina deep."
                    ),
                    "No metal polish and no abrasives: they strip the colour.",
                ],
                "post": "wax-twice-a-year",
            },
            {
                "question": "Can bronze live outdoors?",
                "paragraphs": [
                    (
                        "Yes. Outdoors the bronze will slowly turn green, which some "
                        "people prefer."
                    ),
                ],
            },
        ],
    },
    {
        "title": "Your account and your data",
        "questions": [
            {
                "question": "What do you do with my data?",
                "paragraphs": [
                    (
                        "We collect what an order needs and share it only with "
                        "those who help us run the shop. Cookies for visitor "
                        "statistics and for ads are set only if you allow them in "
                        "the cookie banner."
                    ),
                ],
                "link": {"label": "Read the privacy policy", "name": "shop:privacy"},
            },
            {
                "question": "I forgot my password.",
                "paragraphs": [
                    "Ask for a reset link and we email one to you.",
                ],
                "link": {
                    "label": "Reset your password",
                    "name": "accounts:password-forgot",
                },
            },
            {
                "question": "Can I delete my account?",
                "paragraphs": ["Yes, at any time from Sign-in details."],
                "link": {"label": "Sign-in details", "name": "accounts:details"},
            },
        ],
    },
]
