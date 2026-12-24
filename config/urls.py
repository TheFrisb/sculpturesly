from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.contrib.sitemaps.views import sitemap
from django.urls import include, path

from blog.sitemaps import PostSitemap, TopicSitemap
from shop.sitemaps import (
    CategorySitemap,
    CollectionGroupSitemap,
    CollectionSitemap,
    PageSitemap,
    ProductSitemap,
)

SITEMAPS = {
    "pages": PageSitemap,
    "categories": CategorySitemap,
    "collections": CollectionSitemap,
    "collection-groups": CollectionGroupSitemap,
    "products": ProductSitemap,
    "journal": PostSitemap,
    "topics": TopicSitemap,
}

urlpatterns = [
    path("admin/", admin.site.urls),
    path(
        "sitemap.xml",
        sitemap,
        {"sitemaps": SITEMAPS},
        name="django.contrib.sitemaps.views.sitemap",
    ),
    path("", include("shop.urls")),
    path("", include("checkout.urls")),
    path("", include("accounts.urls")),
    path("", include("payments.urls")),
    path("", include("mailer.urls")),
    path("", include("transfer.urls")),
    path("", include("blog.urls")),
    path("", include("analytics.urls")),
]

if settings.DEBUG:
    urlpatterns = urlpatterns + static(
        settings.MEDIA_URL, document_root=settings.MEDIA_ROOT
    )

if settings.DEBUG_TOOLBAR_ENABLED:
    from debug_toolbar.toolbar import debug_toolbar_urls

    urlpatterns = urlpatterns + debug_toolbar_urls()
