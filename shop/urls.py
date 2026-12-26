from django.urls import path

from shop.views import (
    cart,
    catalog,
    help,
    legal,
    listing,
    newsletter,
    pages,
    pairs,
    reviews,
    saved,
)

app_name = "shop"

urlpatterns = [
    path("", catalog.home, name="home"),
    path("home/choose/", pairs.choose, name="choose"),
    path("category/", listing.category, name="catalog"),
    path("category/<slug:slug>/", listing.category, name="category"),
    path("product/<slug:slug>/", catalog.product, name="product"),
    path(
        "product/<slug:slug>/delivery/",
        catalog.delivery_country,
        name="delivery-country",
    ),
    path("search/", listing.search, name="search"),
    path("saved/", saved.saved, name="saved"),
    path(
        "search/suggestions/",
        listing.search_suggestions,
        name="search-suggestions",
    ),
    path("robots.txt", pages.robots, name="robots"),
    path("llms.txt", pages.llms, name="llms"),
    path("our-story/", pages.our_story, name="our-story"),
    path("contact/", pages.contact, name="contact"),
    path("newsletter/", newsletter.newsletter, name="newsletter"),
    path(
        "newsletter/confirm/<str:token>/",
        newsletter.newsletter_confirm,
        name="newsletter-confirm",
    ),
    path("collection/<slug:slug>/", listing.collection, name="collection"),
    path("collections/<slug:slug>/", listing.collection_group, name="collection-group"),
    path("review/<str:token>/", reviews.review, name="review"),
    path("review/<str:token>/stop/", reviews.review_stop, name="review-stop"),
    path("stock-alert/", newsletter.stock_alert, name="stock-alert"),
    path(
        "stock-alert/confirm/<str:token>/",
        newsletter.stock_alert_confirm,
        name="stock-alert-confirm",
    ),
    path(
        "newsletter/unsubscribe/<str:token>/",
        newsletter.newsletter_unsubscribe,
        name="newsletter-unsubscribe",
    ),
    path("delivery/", help.delivery, name="delivery"),
    path("returns/", help.returns, name="returns"),
    path("questions/", help.questions, name="questions"),
    path("terms/", legal.terms, name="terms"),
    path("privacy/", legal.privacy, name="privacy"),
    path("cookies/", legal.cookies, name="cookies"),
    path("cart/", cart.cart_drawer, name="cart"),
    path("cart/add/", cart.cart_add, name="cart-add"),
    path("cart/line/<int:pk>/", cart.cart_line_update, name="cart-line"),
    path("cart/restore/", cart.cart_restore, name="cart-restore"),
    path("cart/country/", cart.cart_country, name="cart-country"),
    path("cart/continue/", cart.cart_continue, name="cart-continue"),
]
