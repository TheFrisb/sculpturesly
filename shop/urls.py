from django.urls import path

from shop.views import catalog

app_name = "shop"

urlpatterns = [
    path("", catalog.home, name="home"),
    path("category/<slug:slug>/", catalog.category, name="category"),
    path("product/", catalog.product_mock, name="product-mock"),
]
