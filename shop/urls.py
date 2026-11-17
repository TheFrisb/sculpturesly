from django.urls import path

from shop.views import catalog, category_mock

app_name = "shop"

urlpatterns = [
    path("", catalog.home, name="home"),
    path("category/", category_mock.category_mock, name="category-mock"),
    path("category/<slug:slug>/", catalog.category, name="category"),
    path("product/", catalog.product_mock, name="product-mock"),
]
