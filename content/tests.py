from decimal import Decimal
from typing import Any

from django.test import TestCase

from catalog.models import Product, ProductType, ProductVariant
from content.models import Hero
from content.selectors import HERO_LIMIT, get_home_page


class HomePageHeroesTests(TestCase):
    """The slides of the home page's hero.

    Rows are made with bulk_create, which skips imagekit, so no file is written.
    """

    def setUp(self) -> None:
        self.product_type = ProductType.objects.create(name="Piece", slug="piece")

    def piece(self, name: str, *, is_published: bool = True) -> Product:
        product = Product.objects.create(
            name=name,
            slug=name.lower(),
            product_type=self.product_type,
            is_published=is_published,
        )
        ProductVariant.objects.create(
            product=product,
            sku=name.upper(),
            price=Decimal(100),
            weight_grams=1000,
            is_default=True,
        )
        return product

    def hero(self, title: str, **fields: Any) -> Hero:
        return Hero.objects.bulk_create(
            [
                Hero(
                    title=title,
                    button_label="Explore",
                    button_url="/category/",
                    image="content/hero/wide.webp",
                    mobile_image="content/hero/upright.webp",
                    **fields,
                )
            ]
        )[0]

    def titles(self) -> list[str]:
        return [hero.title for hero in get_home_page().heroes]

    def test_heroes_come_in_their_order_then_oldest_first(self) -> None:
        self.hero("Third", sortable_order=2)
        self.hero("First")
        self.hero("Second")
        self.assertEqual(self.titles(), ["First", "Second", "Third"])

    def test_inactive_heroes_are_left_out(self) -> None:
        self.hero("Shown")
        self.hero("Asleep", is_active=False)
        self.assertEqual(self.titles(), ["Shown"])

    def test_no_active_hero_gives_no_slide(self) -> None:
        self.hero("Asleep", is_active=False)
        self.assertEqual(self.titles(), [])

    def test_no_more_than_the_limit_are_shown(self) -> None:
        for order in range(HERO_LIMIT + 2):
            self.hero(f"Slide {order}", sortable_order=order)
        self.assertEqual(
            self.titles(), [f"Slide {order}" for order in range(HERO_LIMIT)]
        )

    def test_hero_shows_its_listed_piece(self) -> None:
        heron = self.piece("Heron")
        self.hero("With a piece", product=heron)
        hero = get_home_page().heroes[0]
        self.assertEqual(hero.product, heron)
        self.assertTrue(hasattr(hero.product, "is_sold_out"))

    def test_hero_keeps_showing_without_an_unlisted_piece(self) -> None:
        self.hero("Listed", product=self.piece("Heron"))
        self.hero("Unlisted", product=self.piece("Diana", is_published=False))
        self.hero("No piece")
        heroes = get_home_page().heroes
        self.assertEqual(
            [hero.title for hero in heroes], ["Listed", "Unlisted", "No piece"]
        )
        self.assertEqual([hero.product is None for hero in heroes], [False, True, True])
