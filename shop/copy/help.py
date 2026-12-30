from typing import Any

HELP_PAGES = [
    {
        "page": "delivery",
        "title": "Delivery",
        "search_title": "Delivery costs & times in the EU, by country",
        "line": "What it costs and when it arrives",
        "description": (
            "What delivery costs to each country of the EU we serve, and the day "
            "your piece arrives."
        ),
    },
    {
        "page": "returns",
        "title": "Returns",
        "line": "Changed your mind, broken or faulty",
        "description": (
            "How to send a piece back within 14 days, and what we do when one "
            "arrives broken or has a fault."
        ),
    },
    {
        "page": "questions",
        "title": "Questions",
        "line": "The pieces, paying, your account",
        "description": (
            "Answers about the pieces, ordering and paying, delivery and your account."
        ),
    },
    {
        "page": "terms",
        "title": "Terms",
        "line": "What applies when you order",
        "description": "What applies at each moment of an order from Sculpturesly.",
    },
    {
        "page": "privacy",
        "title": "Privacy",
        "line": "What we hold and for how long",
        "description": (
            "What we hold about you, who else sees it, how long we keep it and how "
            "to have it deleted."
        ),
    },
    {
        "page": "cookies",
        "title": "Cookies",
        "line": "Switch them on or off",
        "description": (
            "Every cookie the shop sets, and the switches for statistics and ads."
        ),
    },
]

CONTACT = {
    "page": "contact",
    "title": "Contact",
    "description": (
        "Write to us about a piece, an order or a delivery. We answer within 24 hours."
    ),
}

QUESTIONS: list[dict[str, Any]] = [
    {
        "id": "pieces",
        "title": "The pieces",
        "questions": [
            {
                "question": "Can it stay outside?",
                "answer": (
                    "The piece’s own page says so, under **Outdoors**: "
                    "“All year” or “Only under a roof”. As a rule, bronze "
                    "of 60 cm or more without a marble or wooden base can "
                    "stay out all year. Smaller bronze belongs under a "
                    "roof. Outdoors, bronze slowly turns green, which some"
                    " people prefer. If the page says nothing, ask us "
                    "before you put it out."
                ),
            },
            {
                "question": "Will mine look like the photo?",
                "answer": (
                    "Close, but not identical. Patina, colour and small "
                    "details vary from one piece to the next."
                ),
            },
            {
                "question": "Are the sizes exact?",
                "answer": (
                    "They may differ slightly. If a few millimetres matter"
                    " for your niche or plinth, ask us first."
                ),
            },
            {
                "question": "How do I look after bronze?",
                "answer": (
                    "Dust it with a soft dry cloth. Once or twice a year, "
                    "a thin coat of clear wax keeps the patina deep. No "
                    "metal polish and no abrasives: they strip the colour."
                ),
                "post": "wax-twice-a-year",
            },
        ],
    },
    {
        "id": "ordering",
        "title": "Ordering and paying",
        "questions": [
            {
                "question": "Do I need an account to order?",
                "answer": (
                    "No. An account lets you follow your orders and keeps "
                    "your delivery details for next time."
                ),
            },
            {
                "question": "How can I pay?",
                "answer": (
                    "By card, Apple Pay or Google Pay, on Stripe’s secure "
                    "page. Your card number goes straight to Stripe. We "
                    "never see or store it."
                ),
            },
            {
                "question": "Do prices include VAT?",
                "answer": "Yes, every price on the site does, delivery too.",
            },
            {
                "question": "Can I order for a company?",
                "answer": (
                    "Yes. Tick **Order for a company** at checkout and "
                    "give its name and VAT number. Both go on your order. "
                    "The price stays the same, VAT included."
                ),
            },
            {
                "question": "How many pieces fit in one order?",
                "answer": (
                    "Nine in stock at a time: three parcels of up to three"
                    " pieces. For more, ask for a price from the cart."
                ),
            },
            {
                "question": "Is the piece held for me while I pay?",
                "answer": (
                    "Yes, from the moment you place the order. If the "
                    "payment is not completed, the piece goes back on "
                    "sale."
                ),
            },
        ],
    },
    {
        "id": "delivery",
        "title": "Delivery and returns",
        "questions": [
            {
                "question": "What does delivery cost, and when does it arrive?",
                "answer": (
                    "{rates} [See the price and the day for your country on "
                    "Delivery](shop:delivery)"
                ),
            },
            {
                "question": "Where is my order?",
                "answer": (
                    "The tracking link is in the email we send when it "
                    "leaves. [If you can’t find it](shop:delivery#follow)"
                ),
            },
            {
                "question": "Can I send a piece back?",
                "answer": (
                    "Yes. You have 14 days from delivery to tell us, and "
                    "you pay the way back. [Start on "
                    "Returns](shop:returns)"
                ),
            },
            {
                "question": "What if it arrives broken?",
                "answer": (
                    "It costs you nothing. Keep the packaging and send us "
                    "a photo. [What to do](shop:returns#broken)"
                ),
            },
        ],
    },
    {
        "id": "account",
        "title": "Your account and data",
        "questions": [
            {
                "question": "What do you do with my data?",
                "answer": (
                    "We collect what an order needs and share it only with"
                    " those who help us run the shop. [Look up what we "
                    "hold on Privacy](shop:privacy)"
                ),
            },
            {
                "question": "I forgot my password.",
                "answer": (
                    "[Ask for a reset link](accounts:password-forgot) and "
                    "we email one to you."
                ),
            },
            {
                "question": "Can I delete my account?",
                "answer": (
                    "Yes, at any time, under [Sign-in details (sign "
                    "in)](accounts:details). Your past orders stay, as our"
                    " sales records."
                ),
            },
        ],
    },
]
