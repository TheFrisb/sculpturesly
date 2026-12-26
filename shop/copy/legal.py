from datetime import date

TERMS_UPDATED = date(2026, 12, 25)
PRIVACY_UPDATED = date(2026, 12, 25)
COOKIES_UPDATED = date(2026, 12, 25)

STRIPE = "[Stripe](https://stripe.com/privacy)"
POSTMARK = "[Postmark](https://postmarkapp.com/privacy-policy)"
MXROUTE = "[MXroute](https://mxroute.com/terms)"
DIGITALOCEAN = "[DigitalOcean](https://www.digitalocean.com/legal/privacy-policy)"
CLOUDFLARE = "[Cloudflare](https://www.cloudflare.com/privacypolicy/)"
POSTHOG = "[PostHog](https://posthog.com/privacy)"
DISCORD = "[Discord](https://discord.com/privacy)"
GOOGLE_FONTS = "[Google Fonts](https://developers.google.com/fonts/faq/privacy)"
META = "[Meta](https://www.facebook.com/privacy/policy/)"
TIKTOK = "[TikTok](https://www.tiktok.com/legal/privacy-policy-eea)"
PINTEREST = "[Pinterest](https://policy.pinterest.com/en/privacy-policy)"

MOMENTS = [
    {
        "id": "order",
        "title": "You order",
        "text": "It is an offer. We reserve the piece.",
    },
    {
        "id": "order",
        "title": "We confirm",
        "text": "The contract begins with our email.",
    },
    {
        "id": "delivery",
        "title": "It travels",
        "text": "The risk is ours.",
    },
    {
        "id": "returns",
        "title": "You have it",
        "text": "14 days to change your mind.",
    },
    {
        "id": "faulty",
        "title": "For two years",
        "text": "The legal guarantee covers faults.",
    },
]

TERMS = [
    {
        "id": "seller",
        "title": "Who you buy from",
        "opener": (
            "Sculpturesly is run by Affluent-AA. These terms apply to "
            "every order placed on this site."
        ),
        "has_seller": True,
    },
    {
        "id": "order",
        "title": "Placing an order",
        "opener": (
            "Placing an order is an offer to buy the pieces in your cart. "
            "The contract begins when we send the order confirmation by "
            "email."
        ),
        "paragraphs": [
            (
                "We reserve each piece the moment you place the order. If the "
                "payment is not completed, the piece goes back on sale."
            ),
            (
                "You can correct your cart, your address and your contact details "
                "until you go on to payment. Contracts are made in English."
            ),
            (
                "If we cannot supply a piece you have paid for, we tell you and "
                "refund it in full."
            ),
        ],
    },
    {
        "id": "price",
        "title": "Prices and payment",
        "opener": (
            "Prices are in euros and include VAT. You see the delivery "
            "cost before you pay."
        ),
        "paragraphs": [
            (
                "You pay by card, Apple Pay or Google Pay on the secure page of "
                "Stripe. We never see or store your card number."
            ),
        ],
    },
    {
        "id": "delivery",
        "title": "Delivery",
        "opener": (
            "We deliver to most countries of the EU. [Prices and days for "
            "each](shop:delivery#prices)"
        ),
        "paragraphs": [
            (
                "Pieces in stock leave within 1 to 2 working days of your payment. "
                "For a piece without a delivery price in the shop, the quote we send"
                " names the price, the days and the last day it is valid."
            ),
            (
                "It is our risk until the piece is in your hands, or in the hands of"
                " someone you named."
            ),
        ],
    },
    {
        "id": "returns",
        "title": "Changing your mind",
        "opener": (
            "You have 14 days from delivery to tell us, without giving a "
            "reason, and 14 more days to send the piece back. You pay the "
            "way back."
        ),
        "paragraphs": [
            (
                "We refund the price and the standard delivery within 14 days of "
                "hearing from you. We may wait until the piece is back or you show "
                "us that you sent it. [Start a return](shop:returns#start) or [read "
                "the official wording](shop:returns#official)"
            ),
        ],
    },
    {
        "id": "faulty",
        "title": "Broken or faulty pieces",
        "opener": (
            "If a piece arrives broken, we replace it, or refund it if you"
            " prefer. It costs you nothing. [What to "
            "do](shop:returns#broken)"
        ),
        "paragraphs": [
            (
                "Every piece has a legal guarantee of two years. [What it "
                "covers](shop:returns#faulty)"
            ),
        ],
    },
    {
        "id": "pieces",
        "title": "About the pieces",
        "opener": (
            "Patina, colour and small details vary from one piece to the "
            "next, and from the photographs."
        ),
    },
    {
        "id": "account",
        "title": "Your account",
        "opener": (
            "You can order without one. If you have one, keep your "
            "password private and tell us if you think someone else has "
            "used it. You can delete it at any time from Sign-in details."
        ),
    },
    {
        "id": "law",
        "title": "Law and disputes",
        "opener": (
            "Bulgarian law governs these terms. If you live elsewhere in "
            "the EU, you keep the consumer protections of the country you "
            "live in."
        ),
        "paragraphs": [
            ("If something goes wrong, write to us first so that we can put it right."),
            (
                "If we cannot settle it, you can turn to the General Conciliation "
                "Commission of Bulgaria’s Commission for Consumer Protection "
                "([kzp.bg](https://kzp.bg/)), which settles consumer disputes out of"
                " court. You can also take a claim to the courts of the country you "
                "live in."
            ),
        ],
    },
    {
        "id": "changes",
        "title": "Changes",
        "opener": (
            "The version published on the day you place an order is the "
            "one that applies to it."
        ),
    },
]

PRIVACY = [
    {
        "id": "hold",
        "title": "What we hold",
        "opener": "It depends on what you do here.",
        "holdings": [
            {
                "when": "Order a piece",
                "holds": (
                    "Your name, email, phone and address, and a company’s "
                    "name and VAT number if you give them"
                ),
                "who": "The packing partner, the carrier and Stripe",
                "until": "As long as Bulgarian accounting and tax law requires",
            },
            {
                "when": "Ask for a delivery price",
                "holds": (
                    "Your email, country, postcode and the pieces, and a "
                    "company or a note if you give them"
                ),
                "who": ("Those with the link we send you, without your email and note"),
                "until": "30 days after the price ends or you close it",
            },
            {
                "when": "Open an account",
                "holds": (
                    "Your name, email, saved addresses and a password we cannot read"
                ),
                "who": "Only the companies that run the shop for us",
                "until": "Until you delete it",
            },
            {
                "when": "Sign up for news",
                "holds": "Your email",
                "who": "Postmark, which sends it",
                "until": "Until you unsubscribe; three days if you never confirm",
            },
            {
                "when": "Ask about a sold-out piece",
                "holds": "Your email and the piece",
                "who": "Postmark, which sends the answer",
                "until": "Until we have told you, a year at most",
            },
            {
                "when": "Write to us or withdraw from an order",
                "holds": (
                    "Your name, email and message, and the order or piece you name"
                ),
                "who": "MXroute, which hosts our mailbox",
                "until": "Until you ask us to delete it",
            },
            {
                "when": "Write a review",
                "holds": "Your rating, your text and the name you choose",
                "who": "Everyone who opens the piece’s page",
                "until": "Until you ask us to remove it",
            },
            {
                "when": "Choose between two pieces on the home page",
                "holds": (
                    "The piece you kept, the time and a random number for that "
                    "visit, without your name, address or account"
                ),
                "who": "Nobody else, apart from the totals the page shows",
                "until": "We keep it, because it says nothing about you",
            },
            {
                "when": "Only look around",
                "holds": "Your IP address and browser, as every website sees them",
                "who": (
                    "Cloudflare, which protects the shop, and PostHog, which "
                    "counts visits"
                ),
                "until": "The count uses a code that changes every day",
            },
        ],
    },
    {
        "id": "long",
        "title": "How long we keep it",
        "kept": [
            {
                "name": "A sign-up you didn’t confirm",
                "length": "3 days",
                "days": 3,
            },
            {
                "name": "Ad details with an order",
                "length": "7 days",
                "days": 7,
            },
            {
                "name": "An unfinished cart",
                "length": "30 days",
                "days": 30,
            },
            {
                "name": "The text of emails we sent you",
                "length": "30 days",
                "days": 30,
            },
            {
                "name": "Card type and last four digits",
                "length": "30 days",
                "days": 30,
            },
            {
                "name": "A delivery price, once it ends",
                "length": "30 days",
                "days": 30,
            },
            {
                "name": "Backups of something deleted",
                "length": "6 months",
                "days": 183,
            },
            {
                "name": "A question about a sold-out piece",
                "length": "1 year",
                "days": 365,
            },
            {
                "name": "Your account",
                "length": "Until you delete it",
                "days": 0,
            },
            {
                "name": "Your orders",
                "length": "As tax law requires",
                "days": 0,
            },
        ],
        "small": (
            "A full bar is one year. An outlined bar has no fixed end. Of "
            "our emails we keep the address, subject and date for longer."
        ),
    },
    {
        "id": "surprise",
        "title": "What you might not expect",
        "points": [
            {
                "title": "If you allow ads",
                "text": (
                    "Meta, TikTok and Pinterest learn which pages and pieces"
                    " you look at, what you search for and what you buy, "
                    "with your IP address and browser. They also get your "
                    "email, and for a purchase your phone, name and address,"
                    " as a code that only a platform which has them already "
                    "can match. If you say no, nothing goes to them."
                ),
            },
            {
                "title": "If you allow statistics while signed in",
                "text": (
                    "Your visits are linked to your customer number, never "
                    "to your name or email."
                ),
            },
            {
                "title": "Every order is counted",
                "text": (
                    "In our statistics: its number, pieces and amount, "
                    "without your name or address."
                ),
            },
            {
                "title": "Our team gets an alert",
                "text": (
                    "For each order, through Discord, with the pieces, the "
                    "total and the country, and never your name."
                ),
            },
        ],
    },
    {
        "id": "who",
        "title": "Who helps us",
        "opener": (
            "Each sees only what its job needs. We never sell or rent your data."
        ),
        "rows": [
            {
                "term": STRIPE,
                "text": (
                    "Takes your payment and sees your email and what you "
                    "order. You type your card details on its own page."
                ),
            },
            {
                "term": "Packing partner and carrier",
                "text": (
                    "Pack and deliver. They get your name, address and phone number."
                ),
            },
            {
                "term": f"{POSTMARK}, United States",
                "text": "Sends our emails and sees the address and text of each.",
            },
            {
                "term": MXROUTE,
                "text": (
                    "Hosts our mailbox, where your messages and our notice "
                    "of each order arrive."
                ),
            },
            {
                "term": f"{DIGITALOCEAN}, EU",
                "text": "Runs the shop and its database.",
            },
            {
                "term": CLOUDFLARE,
                "text": (
                    "Carries every visit and checks that a person, not a "
                    "program, sends a form."
                ),
            },
            {
                "term": f"{POSTHOG}, EU",
                "text": (
                    "Keeps our visitor statistics. It gets no name, email or"
                    " postal address from us."
                ),
            },
            {
                "term": DISCORD,
                "text": "Carries alerts to our own team.",
            },
            {
                "term": GOOGLE_FONTS,
                "text": (
                    "Supplies the fonts in our emails and sees your IP "
                    "address when your mail app loads one."
                ),
            },
            {
                "term": f"{META}, {TIKTOK}, {PINTEREST}",
                "text": "Only if you allow ads.",
            },
        ],
        "notes": [
            (
                "Where one of them handles data outside the EU, the European "
                "Commission’s standard contractual clauses or the EU–US Data Privacy"
                " Framework protect it."
            ),
        ],
    },
    {
        "id": "object",
        "title": "Your right to object",
        "opener": ("You can object at any time to what we do because a shop needs it."),
        "paragraphs": [
            (
                "That is: counting visits without a cookie (the pages you open, what"
                " you click and whether you read a story to its end), asking for a "
                "review, and reminding you of an unpaid order. Write to {mail} and "
                "we stop."
            ),
        ],
    },
    {
        "id": "rights",
        "title": "Your other rights",
        "rows": [
            {
                "term": "Get a copy, correct it or delete it",
                "text": (
                    "You can also limit what we do with your data, or take "
                    "it elsewhere. We answer within one month."
                ),
            },
            {
                "term": "Take back a yes",
                "text": (
                    "At any time: [cookies](shop:cookies) here, and news "
                    "with the link in every email. What was done before "
                    "stays lawful."
                ),
            },
            {
                "term": "Delete your account",
                "text": (
                    "Under Sign-in details. Past orders stay, and so do your"
                    " reviews and sign-ups until you ask us to remove them."
                ),
            },
            {
                "term": "Complain",
                "text": (
                    "To the authority in your country, or to ours: the "
                    "Commission for Personal Data Protection, 2 Prof. "
                    "Tsvetan Lazarov Blvd, 1592 Sofia, "
                    "[cpdp.bg](https://www.cpdp.bg/)."
                ),
            },
        ],
    },
    {
        "id": "why",
        "title": "Why the law lets us",
        "rows": [
            {
                "term": "To carry out your order",
                "text": (
                    "Order, payment, delivery and account details, and the "
                    "emails about them. Without your name, address and email"
                    " we cannot deliver."
                ),
            },
            {
                "term": "Because the law says so",
                "text": "Keeping our sales records and answering a withdrawal.",
            },
            {
                "term": "Because you said yes",
                "text": (
                    "News, the email about a sold-out piece, statistics with"
                    " a cookie, and ads."
                ),
            },
            {
                "term": "Because a shop needs it",
                "text": (
                    "Counting visits without a cookie, answering your "
                    "messages, asking for a review, reminding you of an "
                    "unpaid order, and keeping fraud out."
                ),
            },
        ],
    },
    {
        "id": "us",
        "title": "Who we are",
        "opener": "We decide what happens with your data, and we answer for it.",
        "has_seller": True,
    },
]

COOKIES = [
    {
        "id": "list",
        "title": "Every cookie",
        "opener": (
            "Those the shop needs are set by the shop itself and don’t "
            "wait for your yes: without them the cart, signing in and the "
            "forms stop working."
        ),
        "groups": [
            {
                "key": "need",
                "title": "What the shop needs",
                "cookies": [
                    {
                        "name": "sessionid",
                        "does": "Your cart, your sign-in, your country",
                        "lasts": "2 weeks",
                        "days": 14,
                    },
                    {
                        "name": "csrftoken",
                        "does": "Protects the forms you send",
                        "lasts": "1 year",
                        "days": 365,
                    },
                    {
                        "name": "consent",
                        "does": "Remembers your answer here",
                        "lasts": "1 year",
                        "days": 365,
                    },
                ],
            },
            {
                "key": "statistics",
                "title": "Statistics",
                "cookies": [
                    {
                        "name": "ph_…",
                        "does": (
                            "PostHog: pages, clicks and a replay of your "
                            "visit, with what you type hidden"
                        ),
                        "lasts": "1 year",
                        "days": 365,
                    },
                ],
            },
            {
                "key": "ads",
                "title": "Ads",
                "cookies": [
                    {
                        "name": "_fbp, _fbc",
                        "does": (
                            "Meta: which ad brought you, what you look at and buy"
                        ),
                        "lasts": "90 days",
                        "days": 90,
                    },
                    {
                        "name": "_ttp, ttcsid, _tt_enable_cookie, ttclid",
                        "does": (
                            "TikTok: which ad brought you, what you look at and buy"
                        ),
                        "lasts": "13 months",
                        "days": 395,
                    },
                    {
                        "name": "_pin_unauth, _epik, _derived_epik",
                        "does": (
                            "Pinterest: which ad brought you, what you look at and "
                            "buy. It may also set _pin_aem."
                        ),
                        "lasts": "1 year",
                        "days": 365,
                    },
                ],
            },
        ],
        "small": (
            "A full bar is 13 months. An outlined bar is a cookie you have not allowed."
        ),
    },
    {
        "id": "no",
        "title": "If you say no",
        "opener": ("No statistics cookie, no replay and nothing to the ad platforms."),
        "paragraphs": [
            (
                "We still count the pages you open, what you click and whether you "
                "read a story to its end. The count uses an anonymous code that "
                "changes every day, so it cannot recognise you tomorrow. Until you "
                "answer, your visit is counted the same way."
            ),
        ],
    },
    {
        "id": "yes",
        "title": "If you say yes",
        "points": [
            {
                "title": "Statistics",
                "text": (
                    "PostHog, on servers in the EU, records the pages you "
                    "open, what you click and a replay of your visit. What "
                    "you type is hidden, and so are names and addresses. If "
                    "you are signed in, your visits are linked to your "
                    "customer number."
                ),
            },
            {
                "title": "Ads",
                "text": (
                    "Meta, TikTok and Pinterest learn what you look at, "
                    "search for and buy here, and can connect it with what "
                    "they know of you."
                ),
            },
            {
                "title": "If you change your mind",
                "text": (
                    "Take your yes back and we stop, and delete their "
                    "cookies from our site. What they already have, we "
                    "cannot take back. [Who else sees your "
                    "data](shop:privacy#who)"
                ),
            },
        ],
    },
    {
        "id": "browser",
        "title": "Kept in your browser",
        "opener": (
            "Not a cookie. Your recent searches, your saved pieces and the"
            " last 12 pieces you looked at."
        ),
        "paragraphs": [
            "You can clear them in the search panel and on the Saved page.",
        ],
    },
    {
        "id": "forms",
        "title": "When you send a form",
        "opener": "Cloudflare checks that a person sent it.",
        "paragraphs": [
            (
                "If the shop is under attack, it may set a cookie named cf_clearance"
                " to let you through."
            ),
        ],
    },
]
