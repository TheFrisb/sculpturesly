from django.contrib import admin
from django.test import RequestFactory, TestCase

from accounts.models import User
from catalog.models import (
    Attribute,
    AttributeValue,
    Product,
    ProductAttributeValue,
    ProductType,
)
from catalog.services import update_search_vectors


class AttributeValueAdminTests(TestCase):
    def test_moving_a_value_to_another_attribute_refreshes_search(self) -> None:
        shown = Attribute.objects.create(name="Material", slug="m", is_filterable=True)
        hidden = Attribute.objects.create(name="Finish", slug="f", is_filterable=False)
        value = AttributeValue.objects.create(attribute=shown, name="Bronze", slug="b")
        product = Product.objects.create(
            name="Heron",
            slug="heron",
            is_published=True,
            product_type=ProductType.objects.create(name="T", slug="t"),
        )
        ProductAttributeValue.objects.create(product=product, value=value)
        update_search_vectors(products=Product.objects.all())
        model_admin = admin.site.get_model_admin(AttributeValue)
        request = RequestFactory().post("/")
        request.user = User(is_superuser=True)
        for attribute, is_found in ((hidden, False), (shown, True)):
            with self.subTest(attribute=attribute.name):
                value = AttributeValue.objects.get()
                form = model_admin.get_form(request, value)(
                    {
                        "attribute": attribute.pk,
                        "name": value.name,
                        "slug": value.slug,
                        "sortable_order": 0,
                    },
                    instance=value,
                )
                self.assertTrue(form.is_valid(), form.errors)
                model_admin.save_model(
                    request, form.save(commit=False), form, change=True
                )
                product.refresh_from_db()
                self.assertEqual("bronz" in product.search_words, is_found)
