from datetime import date

from django.http import HttpRequest, HttpResponse
from django.shortcuts import render

TERMS = [
    {
        "title": "Who we are",
        "paragraphs": [
            (
                "sculpturesly is run by <mark>company name</mark>, registered at "
                "<mark>registered address</mark>, company number <mark>number</mark>, "
                "VAT number <mark>number</mark>."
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
                "Payment is taken on Stripe’s secure page, by card, Apple Pay or "
                "Google Pay. We never see or store your card details."
            ),
        ],
    },
    {
        "title": "Delivery",
        "paragraphs": [
            (
                "We deliver within the European Union. Pieces in stock are dispatched "
                "within 3 to 5 working days, and we email a tracking link the moment "
                "your parcel leaves."
            ),
            (
                "Every parcel is insured and tracked. The largest pieces travel by "
                "freight carrier, who calls before delivering."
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
                "You pay the cost of sending the piece back. <mark>How quickly the "
                "refund is made.</mark>"
            ),
        ],
    },
    {
        "title": "Damaged or faulty pieces",
        "paragraphs": [
            (
                "If a piece arrives damaged, send us a photo and your order number and "
                "we replace it."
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
            "These terms are governed by the law of <mark>country</mark>.",
            (
                "If you live elsewhere in the EU, you keep the consumer protections of "
                "the country you live in."
            ),
            "If something goes wrong, write to us first so we can put it right.",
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

PRIVACY_QUESTIONS = [
    {
        "question": "Do you sell my data?",
        "answer": "No",
        "text": (
            "We never sell it or rent it. It goes to those who complete your "
            "order, and to Meta, TikTok and Pinterest only if you allow ads."
        ),
    },
    {
        "question": "Do you track me without asking?",
        "answer": "No",
        "text": (
            "We ask before we record how you use the shop or tell an ad platform "
            "which ad brought you. Without your yes we only count visits."
        ),
    },
    {
        "question": "Do you hold my card details?",
        "answer": "No",
        "text": (
            "You pay on Stripe’s secure page. Your card number never reaches our "
            "servers."
        ),
    },
    {
        "question": "Do you ask for more than an order needs?",
        "answer": "No",
        "text": (
            "A name, an address, an email and a phone number for the carrier. No "
            "date of birth, no profile."
        ),
    },
    {
        "question": "Can I see what you hold about me?",
        "answer": "Yes",
        "text": (
            "Ask us for a copy and we answer within one month. You can also have "
            "it corrected, or take it elsewhere."
        ),
    },
    {
        "question": "Can I have it deleted?",
        "answer": "Yes",
        "text": (
            "Delete your account yourself from Sign-in details, or write "
            "to us and we do it."
        ),
    },
]

PRIVACY_HABITS = [
    {
        "title": "A password used nowhere else",
        "text": (
            "Use a password here that you use nowhere else. A password manager "
            "makes that easy."
        ),
    },
    {
        "title": "We never ask for it",
        "text": (
            "We will never ask for your password or your card number by email, by "
            "phone or in a message. If someone does, it isn’t us."
        ),
    },
    {
        "title": "Only what’s needed",
        "text": (
            "Give any shop, ours included, only what it needs. If a form asks for "
            "more than seems necessary, ask why."
        ),
    },
]

PRIVACY = [
    {
        "title": "Who is responsible",
        "paragraphs": [
            (
                "<mark>company name</mark>, <mark>registered address</mark>, is "
                "responsible for the data described here."
            ),
            "For anything about privacy, write to us through the contact page.",
        ],
    },
    {
        "title": "What we collect, and why",
        "paragraphs": [
            (
                "To deliver an order: your name, your delivery and billing address, "
                "your email address, and a phone number for the carrier."
            ),
            (
                "To keep your account, if you choose to have one: your name, your "
                "email address, the addresses you save, and your password, which "
                "we store only in scrambled form and cannot read."
            ),
            (
                "To keep you informed: the emails we send about your order, your "
                "email address if you sign up for news, and your email address "
                "with the piece you are waiting for if you ask us to tell you "
                "when a sold-out piece is back."
            ),
            (
                "To ask for your review: a week after your order ships we email "
                "you once to ask how you like the pieces. Every such email has a "
                "link to never be asked again. A review you write is shown on the "
                "piece's page with the rating, the text and the name you choose, "
                "after we have read it."
            ),
            (
                "That is all. We don’t ask for your date of birth, we don’t build "
                "a profile of you, and we don’t buy data about you from anyone."
            ),
            (
                "The legal grounds are simple: we need this data to fulfil our "
                "contract with you, the law requires us to keep invoices, and news, "
                "visitor statistics and ad measurement happen only with your "
                "consent. The one review request rests on our legitimate interest "
                "in hearing from buyers, and you can refuse it at any time."
            ),
        ],
    },
    {
        "title": "Your card details",
        "paragraphs": [
            (
                "You pay on Stripe’s secure page. Your card number never reaches "
                "our servers. We receive only the confirmation that the payment "
                "went through."
            ),
        ],
    },
    {
        "title": "Who we share it with",
        "paragraphs": [
            "Only those who need it to complete your order:",
            "Stripe, to take your payment.",
            (
                "The partner who packs your piece and the carrier who delivers it. "
                "They receive your name, address and phone number."
            ),
            "<mark>email provider</mark>, to send our emails.",
            "<mark>hosting provider, and the country where the data is stored</mark>.",
            (
                "PostHog, which stores our visitor statistics on servers in the "
                "European Union. It receives no name, email address or postal "
                "address from us."
            ),
            (
                "Meta (Facebook, Instagram), TikTok and Pinterest, only if you allow "
                "ads in the cookie banner. They learn which of their ads brought you "
                "here and which pieces you looked at, added to your cart and bought. "
                "When you buy, they also receive your email address, phone number, "
                "name, city, postcode and country, scrambled so they cannot be read "
                "back, with your IP address and browser, so they can match the "
                "purchase to the ad. <mark>Name the Meta, TikTok and Pinterest "
                "companies that receive the data, and the transfer safeguards they "
                "rely on.</mark>"
            ),
            (
                "Cloudflare, which checks that a form is sent by a person and not "
                "by a program. When you use the newsletter, back-in-stock, contact, "
                "sign-in or account forms, it receives your IP address and details "
                "of your browser to make that check."
            ),
            "We never sell or rent your data.",
            (
                "<mark>The site’s fonts load from Google Fonts, which receives your "
                "IP address when a page opens. Host the fonts ourselves and delete "
                "this sentence.</mark>"
            ),
        ],
    },
    {
        "title": "Cookies",
        "paragraphs": [
            (
                "We set two cookies the site needs to work. One remembers your "
                "cart and keeps you signed in. The other protects the forms you "
                "send."
            ),
            (
                "Cookies for visitor statistics are set only if you say yes when "
                "we ask. With them we record the pages you open, what you click "
                "and a replay of your visit, in which everything you type is "
                "hidden. Without them we only count visits."
            ),
            (
                "Cookies for ads, from Meta, TikTok and Pinterest, are set only if "
                "you allow ads. Without your yes their scripts are never loaded."
            ),
            (
                "Nothing is stored in your browser for either without your yes, "
                "but your answer."
            ),
            (
                "The list of your recent searches is stored in your own browser, "
                "not on our servers."
            ),
        ],
    },
    {
        "title": "How long we keep it",
        "paragraphs": [
            (
                "We keep data only as long as we need it or the law requires, then "
                "we delete it."
            ),
            (
                "A cart left unfinished without an account is deleted after 30 days "
                "without a change. The text of the emails we send you is erased "
                "after 30 days; we keep only which email went where, and when."
            ),
            (
                "If you allowed ads, what we keep of your visit for Meta, TikTok and "
                "Pinterest is erased once they have your purchase, and after 7 days "
                "at the latest."
            ),
            (
                "A sign-up for news or for a sold-out piece that is not confirmed "
                "within 48 hours is deleted. A request to hear about a sold-out "
                "piece is deleted once we have told you it is back, and after a "
                "year at the latest."
            ),
            (
                "<mark>How long orders and invoices are kept, and when accounts are "
                "deleted.</mark>"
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
                "You can change your details and delete your account yourself, "
                "from Sign-in details."
            ),
            (
                "If you think we have got it wrong, you can complain to "
                "<mark>data protection authority</mark>."
            ),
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
        "title": "The two the shop needs",
        "paragraphs": [
            (
                "<strong>sessionid</strong> remembers your cart and keeps you "
                "signed in. It is set when you add a piece to your cart or sign "
                "in, and lasts two weeks."
            ),
            (
                "<strong>csrftoken</strong> protects the forms you send, so nobody "
                "can submit one in your name. It is set when you open the site, "
                "and lasts one year."
            ),
            "The shop cannot run without these two, so they are always set.",
        ],
    },
    {
        "title": "Statistics, if you agree",
        "paragraphs": [
            (
                "To see how the shop is used we work with PostHog, which stores "
                "the statistics on servers in the European Union. We ask you "
                "once, and you can change your answer at any time with the Cookie "
                "settings link at the foot of the page."
            ),
            (
                "If you say yes, PostHog sets a cookie whose name starts with "
                "<strong>ph_</strong> and lasts one year. With it we record the "
                "pages you open, what you click and a replay of your visit. "
                "Everything you type is hidden in the replay, and so are the "
                "names and addresses the shop shows you."
            ),
            (
                "If you say no, no cookie is set. We only count the visit, and "
                "your browser remembers your answer so we don’t ask again."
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
                "We advertise on Meta (Facebook, Instagram), TikTok and Pinterest. "
                "If you allow ads, their pixels load and tell them which of their "
                "ads brought you here, and which pieces you looked at, added to "
                "your cart and bought, so they can count what an ad achieved and "
                "show our pieces to people like you. They can connect this with "
                "what they know of you on their own sites."
            ),
            (
                "Meta sets <strong>_fbp</strong>, and <strong>_fbc</strong> when you "
                "arrive from one of its ads; TikTok sets <strong>_ttp</strong>, "
                "<strong>ttcsid</strong> and, when you arrive from one of its ads, "
                "<strong>ttclid</strong>; Pinterest sets <strong>_pin_unauth</strong>, "
                "and <strong>_epik</strong> and <strong>_derived_epik</strong> when "
                "you arrive from one of its ads. <mark>How long each lasts.</mark>"
            ),
            (
                "If you say no, their scripts are never loaded. If you take your "
                "yes back, we stop them and delete the cookies they set."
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
        ],
    },
    {
        "title": "When you pay",
        "paragraphs": [
            (
                "Payment happens on Stripe’s page. Stripe sets its own cookies "
                "there, to keep the payment secure and prevent fraud, and its own "
                "cookie policy applies."
            ),
            (
                "<mark>The site’s fonts load from Google Fonts, which receives your "
                "IP address when a page opens. Host the fonts ourselves and delete "
                "this sentence.</mark>"
            ),
        ],
    },
    {
        "title": "Clearing cookies",
        "paragraphs": [
            (
                "You can delete or block cookies in your browser’s settings. If you "
                "block ours, the cart and signing in stop working."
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


def terms(request: HttpRequest) -> HttpResponse:
    """Render the terms and conditions page.

    Used while the wording is a draft: the marked blanks wait for the company
    details, the governing law and the return costs.
    """
    return render(
        request,
        "shop/pages/legal.html",
        {
            "page": "terms",
            "title": "Terms & conditions",
            "photo": "stag-night",
            "eyebrow": "The small print",
            "lead": "Terms &",
            "tail": "conditions.",
            "intro": (
                "What you agree to when you buy from sculpturesly, and what we "
                "agree to in return."
            ),
            "updated": date(2026, 11, 18),
            "sections": TERMS,
            "help": {
                "lead": "A question about these",
                "tail": "terms?",
                "note": "Tell us which part and we’ll explain it.",
            },
        },
    )


def privacy(request: HttpRequest) -> HttpResponse:
    """Render the privacy policy page.

    Used while the wording is a draft: the marked blanks wait for the company
    details, the providers we use, the ad platforms' companies and how long data
    is kept.
    """
    return render(
        request,
        "shop/pages/privacy.html",
        {
            "updated": date(2026, 12, 13),
            "questions": PRIVACY_QUESTIONS,
            "habits": PRIVACY_HABITS,
            "sections": PRIVACY,
            "help": {
                "lead": "A question about your",
                "tail": "data?",
                "note": "Ask us what we hold about you, or ask us to delete it.",
            },
        },
    )


def cookies(request: HttpRequest) -> HttpResponse:
    """Render the cookie policy page.

    Used while the wording is a draft: the marked sentences wait for the fonts to
    be hosted on our own server and for the ad cookies' lifetimes.
    """
    return render(
        request,
        "shop/pages/legal.html",
        {
            "page": "cookies",
            "title": "Cookies",
            "photo": "heron-night",
            "eyebrow": "Cookie policy",
            "lead": "Two we need.",
            "tail": "The rest we ask for.",
            "intro": (
                "We set the two cookies the shop cannot run without. Those for "
                "visitor statistics and for ads come only if you agree, and you "
                "can choose one without the other."
            ),
            "updated": date(2026, 12, 13),
            "promises": COOKIE_PROMISES,
            "sections": COOKIES,
            "help": {
                "lead": "A question about",
                "tail": "cookies?",
                "note": "Ask us and we’ll explain what each one does.",
            },
        },
    )
