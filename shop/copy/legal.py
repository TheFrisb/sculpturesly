from datetime import date

TERMS_UPDATED = date(2026, 12, 23)
PRIVACY_UPDATED = date(2026, 12, 25)
COOKIES_UPDATED = date(2026, 12, 25)


def _link(label: str, href: str) -> str:
    return f'<a href="{href}" target="_blank" rel="noopener">{label}</a>'


STRIPE = _link("Stripe", "https://stripe.com/privacy")
POSTMARK = _link("Postmark", "https://postmarkapp.com/privacy-policy")
MXROUTE = _link("MXroute", "https://mxroute.com/terms")
DIGITALOCEAN = _link(
    "DigitalOcean", "https://www.digitalocean.com/legal/privacy-policy"
)
CLOUDFLARE = _link("Cloudflare", "https://www.cloudflare.com/privacypolicy/")
POSTHOG = _link("PostHog", "https://posthog.com/privacy")
DISCORD = _link("Discord", "https://discord.com/privacy")
GOOGLE_FONTS = _link("Google Fonts", "https://developers.google.com/fonts/faq/privacy")
META = _link("Meta", "https://www.facebook.com/privacy/policy/")
TIKTOK = _link("TikTok", "https://www.tiktok.com/legal/privacy-policy-eea")
PINTEREST = _link("Pinterest", "https://policy.pinterest.com/en/privacy-policy")
STRIPE_COOKIES = _link("cookie policy", "https://stripe.com/cookie-settings")
KZP = _link("kzp.bg", "https://kzp.bg/")

TERMS = [
    {
        "title": "Who we are",
        "paragraphs": [
            (
                "Sculpturesly is run by Affluent-AA, registered at Knyaz Boris 15, "
                "2850 Petrich, Blagoevgrad Province, Bulgaria, company number (UIC) "
                "208099602, VAT number BG208099602."
            ),
            (
                "These terms apply to every order placed on this site. To reach us, "
                "write to us through the contact page."
            ),
        ],
    },
    {
        "title": "Placing an order",
        "paragraphs": [
            (
                "Placing an order is an offer to buy the pieces in your cart. The "
                "contract between us begins when we send the order confirmation by "
                "email."
            ),
            (
                "We reserve each piece for you the moment you place the order. If the "
                "payment is not completed, the reservation ends and the piece goes "
                "back on sale."
            ),
            (
                "If we cannot supply a piece you have paid for, we tell you and refund "
                "it in full."
            ),
        ],
    },
    {
        "title": "Prices and payment",
        "paragraphs": [
            (
                "Prices are shown in euros and include VAT. The delivery cost is shown "
                "at checkout before you pay."
            ),
            (
                "Payment is taken by Stripe, in its card form on our checkout "
                "page, by card, Apple Pay or Google Pay. We never see or store "
                "your card number."
            ),
        ],
    },
    {
        "title": "Delivery",
        "paragraphs": [
            (
                "We deliver to most countries of the European Union; the delivery "
                "page lists them. Pieces in stock are dispatched within 1 to 2 "
                "working days, and we email a tracking link the moment your parcel "
                "leaves."
            ),
            (
                "Every parcel is insured and tracked. A piece that is too heavy for "
                "a parcel, or whose weight we still have to check, has no delivery "
                "price in the shop. Ask for one and we email it to you. Asking is "
                "free and orders nothing."
            ),
            (
                "A price we send you, for the pieces and their delivery, is fixed "
                "until the last day it names. The pieces are not reserved until you "
                "order. The quote also says how long delivery takes and, for a heavy "
                "piece, what a return at your expense costs."
            ),
            (
                "The piece is our responsibility until it is delivered to the address "
                "you gave."
            ),
        ],
    },
    {
        "title": "Returns",
        "paragraphs": [
            (
                "You have 14 days from delivery to change your mind, without giving a "
                "reason. Write to us with your order number and we arrange the return."
            ),
            (
                "Send the piece back in its original packaging and we refund the full "
                "price to the payment method you used."
            ),
            (
                "You pay the cost of sending the piece back. We refund you the moment "
                "the piece is back with us, and your bank takes 5 to 10 working days "
                "to show it on your account."
            ),
        ],
    },
    {
        "title": "Damaged or faulty pieces",
        "paragraphs": [
            (
                "If a piece arrives damaged, send us a photo and your order number and "
                "we replace it, or refund it if you prefer."
            ),
            (
                "Nothing in these terms limits the rights the law gives you if a piece "
                "is faulty or not as described."
            ),
        ],
    },
    {
        "title": "About the pieces",
        "paragraphs": [
            (
                "Each piece is cast and finished by hand. Patina, colour and small "
                "details vary from one piece to the next, and from the photographs."
            ),
            (
                "Sizes and weights on the site are measured by hand and may differ "
                "slightly."
            ),
        ],
    },
    {
        "title": "Your account",
        "paragraphs": [
            (
                "You can order without an account. If you create one, keep your "
                "password private and tell us if you think someone else has used it."
            ),
            "You can delete your account at any time from Sign-in details.",
        ],
    },
    {
        "title": "Law and disputes",
        "paragraphs": [
            "These terms are governed by Bulgarian law.",
            (
                "If you live elsewhere in the EU, you keep the consumer protections of "
                "the country you live in."
            ),
            "If something goes wrong, write to us first so we can put it right.",
            (
                "If we cannot settle it between us, you can turn to the General "
                "Conciliation Commission of Bulgaria’s Commission for Consumer "
                f"Protection ({KZP}), which settles consumer disputes out of court. "
                "You can also take a claim to the courts of the country you live in."
            ),
        ],
    },
    {
        "title": "Changes to these terms",
        "paragraphs": [
            (
                "We may update these terms. The version published on the day you place "
                "an order is the one that applies to it."
            ),
        ],
    },
]

PRIVACY_PROMISES = {
    "lead": "The short",
    "tail": "version.",
    "lines": [
        "We never sell your data",
        "We never see your card number",
        "No statistics or ad cookie without your yes",
        "You can see, correct or delete your data",
    ],
}

PRIVACY = [
    {
        "title": "Who we are",
        "paragraphs": [
            (
                "Sculpturesly is run by Affluent-AA, Knyaz Boris 15, 2850 Petrich, "
                "Blagoevgrad Province, Bulgaria, company number (UIC) 208099602. "
                "We decide what happens with your data, and we answer for it."
            ),
            "For anything about your data, write to us through the contact page.",
        ],
    },
    {
        "title": "What we collect",
        "paragraphs": ["Only what each thing needs."],
        "rows": [
            {
                "term": "When you order",
                "text": (
                    "Your name, your email address, your delivery address and a "
                    "phone number for the carrier. A billing address if it "
                    "differs, a company name and VAT number if you order for a "
                    "company, and a note if you leave one."
                ),
            },
            {
                "term": "If you ask for a delivery price",
                "text": (
                    "Your email address, your country and postcode, the pieces, and "
                    "a company name, a VAT number and a note if you give them. "
                    "Anyone you give the link to can see the pieces, the prices, "
                    "the postcode and the company, but not your email address or "
                    "your note."
                ),
            },
            {
                "term": "If you open an account",
                "text": (
                    "Your name, your email address, the addresses you save and a "
                    "password. We store the password encrypted and cannot read it."
                ),
            },
            {
                "term": "If you sign up for news",
                "text": "Your email address.",
            },
            {
                "term": "If you ask about a sold-out piece",
                "text": "Your email address and the piece you are waiting for.",
            },
            {
                "term": "If you write to us",
                "text": (
                    "Your name, your email address, your message, and the order "
                    "number or the piece you ask about."
                ),
            },
            {
                "term": "If you write a review",
                "text": (
                    "Your rating, your text and the name you choose. Once we have "
                    "read it, it is shown on the piece’s page as from a verified "
                    "buyer, with the piece you bought and the month."
                ),
            },
            {
                "term": "When you choose between two pieces",
                "text": (
                    "On the home page: the piece you kept, the time and a random "
                    "number for that visit, without your name, address or account. "
                    "We keep it, because it says nothing about you."
                ),
            },
            {
                "term": "When you visit",
                "text": (
                    "Your IP address and your browser, as every website sees "
                    "them. More only with your yes: see Cookies and statistics, "
                    "and Ads, below."
                ),
            },
        ],
        "notes": [
            (
                "We don’t ask for your date of birth, and we don’t buy data about "
                "you from anyone."
            ),
        ],
    },
    {
        "title": "Emails we send",
        "paragraphs": [
            (
                "About your order: a confirmation, a note when each parcel leaves, "
                "and a reminder if an order was placed but not paid."
            ),
            (
                "About a delivery price you asked for: that we have your request, "
                "the price, a note if it takes longer, and one reminder before the "
                "price ends."
            ),
            (
                "About your account: a link to confirm your email address or to "
                "set a new password."
            ),
            (
                "One request for a review per order, a week after its last parcel "
                "leaves. Every such email has a link to never be asked again."
            ),
            (
                "News, only if you signed up and confirmed your address, and one "
                "email when a sold-out piece you asked about is back."
            ),
        ],
    },
    {
        "title": "Paying",
        "paragraphs": [
            (
                f"You pay in {STRIPE}’s card form on our checkout page. Your card "
                "number goes straight to Stripe and never reaches our servers."
            ),
            (
                "Stripe tells us whether the payment went through, or why it was "
                "refused. Its notices can include your card type and its last "
                "four digits. We erase them after 30 days."
            ),
            (
                "To take the payment, Stripe receives your name, email address, "
                "phone number, address and order number. To stop fraud, it also "
                "looks at the device and connection you pay from, such as your IP "
                "address, and sets two cookies of its own on the checkout page."
            ),
            (
                "If a payment is refused five times within an hour, we pause new "
                "attempts for a while."
            ),
        ],
    },
    {
        "title": "Who else sees it",
        "paragraphs": [
            "Only those who help us run the shop, and each only what its job needs.",
        ],
        "rows": [
            {
                "term": STRIPE,
                "text": "Takes your payment. See Paying, above.",
            },
            {
                "term": "Our packing partner and the carrier",
                "text": (
                    "Pack your piece and deliver it. They receive your name, "
                    "address and phone number."
                ),
            },
            {
                "term": POSTMARK,
                "text": (
                    "Sends our emails, from servers in the United States. It sees "
                    "the address and the text of each one."
                ),
            },
            {
                "term": MXROUTE,
                "text": (
                    "Hosts our mailbox. Your messages to us arrive there, and so "
                    "does our own notice of each new order."
                ),
            },
            {
                "term": DIGITALOCEAN,
                "text": (
                    "Runs the shop and its database and keeps our nightly "
                    "backups, on servers in the European Union."
                ),
            },
            {
                "term": CLOUDFLARE,
                "text": (
                    "Every visit passes through it, to keep the shop fast and "
                    "protect it from attacks, so it sees your IP address and "
                    "browser. It also checks that a form is sent by a person and "
                    "not by a program."
                ),
            },
            {
                "term": POSTHOG,
                "text": (
                    "Keeps our visitor statistics, on servers in the European "
                    "Union. It gets no name, email address or postal address "
                    "from us."
                ),
            },
            {
                "term": DISCORD,
                "text": (
                    "Carries alerts to our own team: an order’s number, pieces, "
                    "total and country. Never a name, an email address or a "
                    "postal address."
                ),
            },
            {
                "term": GOOGLE_FONTS,
                "text": (
                    "Supplies the fonts in our emails. When your mail app loads "
                    "one, Google sees your IP address."
                ),
            },
            {
                "term": f"{META}, {TIKTOK} and {PINTEREST}",
                "text": "Only if you allow ads. See Ads, below.",
            },
        ],
        "notes": [
            (
                "Where one of them handles your data outside the European Union, "
                "it is protected by the European Commission’s standard "
                "contractual clauses or, in the United States, by the EU–US Data "
                "Privacy Framework."
            ),
            "We never sell or rent your data.",
        ],
    },
    {
        "title": "Cookies and statistics",
        "paragraphs": [
            (
                "The shop sets three cookies it cannot run without: one for your "
                "cart and sign-in, one that protects the forms you send, and one "
                "that remembers your answer about cookies. Stripe adds two on the "
                "checkout page. The Cookies page lists every one."
            ),
            (
                f"For visitor statistics we work with {POSTHOG}, and we ask you "
                "when you first open the shop. Until you answer, your visit is "
                "counted the way it is after a no: without a cookie and without "
                "a replay."
            ),
            (
                "If you say yes, PostHog sets a cookie and records the pages you "
                "open, what you click and a replay of your visit. Everything you "
                "type is hidden in the replay, and so are the names and addresses "
                "the shop shows you. If you are signed in, your visits are linked "
                "to your customer number, never to your name or email address."
            ),
            (
                "If you say no, there is no cookie and no replay. We still count "
                "the pages you open, what you click and whether you read a story "
                "to its end, under an anonymous code that changes every day, so it "
                "cannot recognise you from one day to the next."
            ),
            (
                "Every order is counted in the statistics, whatever you answered: "
                "its number, pieces and amount, with no name, email address or "
                "postal address."
            ),
            (
                "Pages you reach through a personal link, such as an order "
                "confirmation or a password reset, are never recorded."
            ),
            (
                "Your recent searches, your saved pieces and the pieces you last "
                "looked at are kept in your own browser, not on our servers."
            ),
        ],
    },
    {
        "title": "Ads",
        "paragraphs": [
            (
                f"We advertise on {META} (Facebook, Instagram), {TIKTOK} and "
                f"{PINTEREST}. Nothing goes to them unless you allow ads when we "
                "ask."
            ),
            (
                "If you allow ads, they learn which of their ads brought you "
                "here, the pages you open, what you search for, the pieces you "
                "look at and add to your cart, when you start checkout and what "
                "you buy. With each of these they get your IP address, your "
                "browser and the numbers in their own cookies."
            ),
            (
                "They also get your email address in hashed form when you buy, "
                "sign up for news, write to us or create an account, and on every "
                "page while you are signed in. When you buy, your phone number "
                "goes too, and to Meta and Pinterest your name, city, postcode "
                "and country, all hashed the same way."
            ),
            (
                "Hashed means turned into a code that cannot be read back. A "
                "platform that already has your email address can still recognise "
                "the code, and that is how it matches a purchase to an ad."
            ),
            (
                "From there, each platform handles it under its own privacy "
                "policy, linked above, which names the company responsible for "
                "your data and where it is kept."
            ),
            (
                "If you take your yes back, we stop sending and delete their "
                "cookies from our site. We cannot take back what they already "
                "have, or delete cookies on their own sites."
            ),
            (
                "Pages you reach through a personal link are never shown to them. "
                "The purchase itself is sent from our server."
            ),
        ],
    },
    {
        "title": "How long we keep it",
        "paragraphs": ["As long as we need it or the law requires, and no longer."],
        "rows": [
            {
                "term": "Your orders",
                "text": (
                    "Kept as our sales records for as long as Bulgarian "
                    "accounting and tax law requires. If you ask us to delete "
                    "them sooner, we remove everything that law does not make "
                    "us keep."
                ),
            },
            {
                "term": "Your account",
                "text": "Until you delete it.",
            },
            {
                "term": "An unfinished cart",
                "text": "30 days after its last change, if you have no account.",
            },
            {
                "term": "A delivery price you asked for",
                "text": (
                    "Deleted 30 days after it ended or you closed it. If you ordered, "
                    "the order stays."
                ),
            },
            {
                "term": "Emails we sent you",
                "text": (
                    "The text is erased after 30 days. We keep which email went "
                    "to which address, with its subject and date."
                ),
            },
            {
                "term": "A sign-up you didn’t confirm",
                "text": "Deleted within three days.",
            },
            {
                "term": "A request about a sold-out piece",
                "text": (
                    "Deleted once we have told you the piece is back, and after "
                    "a year at the latest."
                ),
            },
            {
                "term": "Ad details with an order",
                "text": (
                    "If you allowed ads, your IP address, your browser and the "
                    "numbers in the ad cookies are erased once the platforms "
                    "have your purchase, and after 7 days at the latest."
                ),
            },
            {
                "term": "A review",
                "text": "Until you ask us to remove it.",
            },
            {
                "term": "Backups",
                "text": (
                    "Something we deleted can stay in our backups for up to six months."
                ),
            },
        ],
    },
    {
        "title": "Deleting your account",
        "paragraphs": [
            (
                "You can delete your account yourself from Sign-in details, with "
                "your password, or write to us and we do it."
            ),
            (
                "That removes your account, your saved addresses, your cart and "
                "our record of the emails we sent you."
            ),
            (
                "Your past orders stay, as our sales records. Your reviews, your "
                "sign-up for news and your requests about sold-out pieces stay "
                "too, until you unsubscribe or ask us to remove them."
            ),
        ],
    },
    {
        "title": "Your rights",
        "paragraphs": [
            (
                "You can ask us for a copy of your data, have it corrected or "
                "deleted, ask us to stop using it, or take it elsewhere. Write to "
                "us and we answer within one month."
            ),
            (
                "You can change your name, email address and password yourself in "
                "Sign-in details, and your addresses in Addresses."
            ),
            (
                "You can change your answer about cookies at any time with the "
                "Cookie settings link at the foot of the page."
            ),
            "You can also complain to your country’s data protection authority.",
        ],
    },
    {
        "title": "Why we may use it",
        "paragraphs": ["The law allows it for four reasons."],
        "rows": [
            {
                "term": "To carry out your order",
                "text": (
                    "Your order, payment, delivery and account details, and the "
                    "emails about them."
                ),
            },
            {
                "term": "Because the law says so",
                "text": "Keeping our sales records.",
            },
            {
                "term": "Because you said yes",
                "text": (
                    "News, the email about a sold-out piece, statistics with a "
                    "cookie, and ads. You can take your yes back at any time."
                ),
            },
            {
                "term": "Because a shop needs it",
                "text": (
                    "Counting visits without a cookie, the request for a review, "
                    "the reminder about an unpaid order, and keeping fraud and "
                    "attacks out. You can object to any of these: write to us."
                ),
            },
        ],
    },
    {
        "title": "Changes to this page",
        "paragraphs": [
            (
                "If we change how we handle your data, we update this page and the "
                "date at the top."
            ),
        ],
    },
]

COOKIE_PROMISES = {
    "lead": "What we",
    "tail": "promise.",
    "lines": [
        "No statistics cookie without your yes",
        "No ad cookie without your yes",
        "Your answer can change at any time",
        "We never sell your data",
    ],
}

COOKIES = [
    {
        "title": "What a cookie is",
        "paragraphs": [
            (
                "A cookie is a small text file a site stores in your browser, so "
                "the site can recognise you from one page to the next."
            ),
        ],
    },
    {
        "title": "The ones the shop needs",
        "paragraphs": ["Three, set by the shop itself."],
        "rows": [
            {
                "term": "sessionid",
                "text": (
                    "Remembers your cart, keeps you signed in and holds your "
                    "checkout: the country you deliver to and the order you are "
                    "paying. It is set when you add a piece to your cart, sign in "
                    "or open the checkout, and lasts two weeks from its last "
                    "change. If you allow statistics or ads, it also remembers "
                    "which site or campaign brought you here."
                ),
            },
            {
                "term": "csrftoken",
                "text": (
                    "Protects the forms you send, so nobody can submit one in "
                    "your name. It is set when you open the site, and lasts one "
                    "year from your last visit."
                ),
            },
            {
                "term": "consent",
                "text": (
                    "Remembers your answer to our cookie question, so we don’t "
                    "ask again. It is set when you answer, and lasts one year."
                ),
            },
        ],
        "notes": [
            "The shop cannot run without these, so they don’t wait for your yes.",
        ],
    },
    {
        "title": "Statistics, if you agree",
        "paragraphs": [
            (
                f"To see how the shop is used we work with {POSTHOG}, which stores "
                "the statistics on servers in the European Union. We ask you "
                "once, and you can change your answer at any time with the Cookie "
                "settings link at the foot of the page."
            ),
            (
                "The question offers Accept all and Manage cookies. Under Manage "
                "cookies the choices for statistics and for ads come already "
                "ticked: untick what you don’t allow and save, or choose Decline "
                "all."
            ),
            (
                "Until you answer, your visit is counted the way it is after a "
                "no, described below: without a cookie and without a replay."
            ),
            (
                "If you say yes, PostHog sets a cookie whose name starts with "
                "<strong>ph_</strong> and lasts one year, and keeps the rest of "
                "what it needs in your browser’s storage. With it we record the "
                "pages you open, what you click and a replay of your visit. "
                "Everything you type is hidden in the replay, and so are the "
                "names and addresses the shop shows you. If you are signed in, "
                "your visits are linked to your customer number, never to your "
                "name or email address."
            ),
            (
                "If you say no, PostHog sets no cookie and keeps nothing in your "
                "browser but your answer. It still counts your visit, the pages you "
                "open, what you click and whether you read a story to its end, "
                "without a replay, under an anonymous code that changes every day, "
                "so it cannot recognise you from one day to the next."
            ),
            (
                "Either way PostHog sees your IP address, as any site you open "
                "does. After a no it is used only to make that day’s anonymous "
                "code. After a yes it can also tell us roughly where you are "
                "visiting from."
            ),
            (
                "Every order is counted in the statistics, whatever you answered: "
                "its number, pieces and amount, with no name, email address or "
                "postal address."
            ),
            (
                "Pages you reach through a personal link, such as an order "
                "confirmation or a password reset, are never recorded."
            ),
        ],
    },
    {
        "title": "Ads, if you agree",
        "paragraphs": [
            (
                f"We advertise on {META} (Facebook, Instagram), {TIKTOK} and "
                f"{PINTEREST}. "
                "If you allow ads, their pixels load and tell them which of their "
                "ads brought you here, the pages you open, what you search for, "
                "the pieces you look at and add to your cart, when you start "
                "checkout, sign up for news or create an account, and what you "
                "buy. That lets them count what an ad achieved and show our "
                "pieces to people like you. They can connect this with what they "
                "know of you on their own sites."
            ),
            "These are the cookies they set on our site:",
        ],
        "rows": [
            {
                "term": META,
                "text": (
                    "<strong>_fbp</strong>, and <strong>_fbc</strong> when you "
                    "arrive from one of its ads, each for 90 days."
                ),
            },
            {
                "term": TIKTOK,
                "text": (
                    "<strong>_ttp</strong>, <strong>ttcsid</strong> (also as "
                    "ttcsid_ followed by a code), "
                    "<strong>_tt_enable_cookie</strong> and, when you arrive from "
                    "one of its ads, <strong>ttclid</strong>, each for up to 13 "
                    "months from its last use."
                ),
            },
            {
                "term": PINTEREST,
                "text": (
                    "<strong>_pin_unauth</strong>, <strong>_epik</strong> when "
                    "you arrive from one of its ads, and "
                    "<strong>_derived_epik</strong> when it matches your visit to "
                    "a Pinterest account, each for one year. It may also set "
                    "<strong>_pin_aem</strong>."
                ),
            },
        ],
        "notes": [
            (
                "If you say no, their scripts are never loaded. If you take your "
                "yes back, we stop them and delete the cookies they set on our "
                "site."
            ),
            (
                "These platforms also use cookies on their own sites. Those we "
                "cannot see or delete."
            ),
            (
                "Pages you reach through a personal link, such as an order "
                "confirmation or a password reset, are never reported."
            ),
        ],
    },
    {
        "title": "Kept in your browser",
        "paragraphs": [
            (
                "The list of your recent searches is kept in your browser’s own "
                "storage, not in a cookie and not on our servers. You can clear it "
                "from the search panel."
            ),
            (
                "So are the pieces you save and the last 12 you looked at, as "
                "product numbers only, for the Saved pieces page. Remove a saved "
                "piece or clear the recently viewed ones there."
            ),
            (
                "To show that page, your browser sends us those numbers. We "
                "don’t store them."
            ),
        ],
    },
    {
        "title": "When you pay",
        "paragraphs": [
            (
                "You pay in Stripe’s card form on our checkout page. To keep the "
                "payment secure and prevent fraud, Stripe sets two cookies of its "
                "own there:"
            ),
        ],
        "rows": [
            {
                "term": "__stripe_mid",
                "text": "Lasts one year.",
            },
            {
                "term": "__stripe_sid",
                "text": "Lasts 30 minutes.",
            },
        ],
        "notes": [
            (
                "They are set only on the checkout page, and they don’t wait for "
                "your yes, because the payment needs them. Stripe also uses a "
                f"cookie on its own site, and its own {STRIPE_COOKIES} applies."
            ),
        ],
    },
    {
        "title": "When you send a form",
        "paragraphs": [
            (
                "The newsletter, back-in-stock, contact, sign-in, create-account, "
                "forgotten-password and email-confirmation forms are checked by "
                f"{CLOUDFLARE}, to make sure a person sent them and not a program."
            ),
            (
                "The check starts when you go to one of these forms and runs in "
                "Cloudflare’s own frame on the page. It normally sets no cookie "
                "on our site. If the shop is under attack, Cloudflare may set one "
                "named <strong>cf_clearance</strong> to let you through."
            ),
        ],
    },
    {
        "title": "Clearing cookies",
        "paragraphs": [
            (
                "You can delete or block cookies in your browser’s settings. If you "
                "block ours, the cart, signing in and the forms stop working."
            ),
            (
                "Clearing cookies now and then is a good habit, here and on every "
                "other site."
            ),
        ],
    },
    {
        "title": "Changes to this page",
        "paragraphs": [
            (
                "If we ever add a cookie, we list it here first and update the date "
                "at the top."
            ),
        ],
    },
]
