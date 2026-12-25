from collections.abc import Sequence
from dataclasses import dataclass

from catalog.models import AttributeValue, Product, ProductVariant
from catalog.selectors import get_default_variant, list_products
from content.models import (
    Craft,
    Hero,
    Room,
    SelectedPiece,
    Spotlight,
    Story,
)
from suppliers.selectors import annotate_sold_out

HERO_LIMIT = 5
SELECTED_LIMIT = 4


@dataclass(frozen=True, slots=True)
class HomePage:
    """What the home page shows besides the links and the picker.

    heroes are the slides of the hero, at most HERO_LIMIT. Every product is a
    list_products row with is_sold_out. When a piece is not listed, because it is
    unpublished or adult, its hero keeps showing with product_id None, spotlight is
    None and selected skips its row. spotlight_variant carries the height and weight of
    the spotlight's piece.
    """

    heroes: list[Hero]
    spotlight: Spotlight | None
    spotlight_variant: ProductVariant | None
    selected: list[SelectedPiece]


@dataclass(frozen=True, slots=True)
class RoomPhoto:
    """The photo of a room.

    product is the pictured piece as a list_products row with is_sold_out, or None when
    it is not listed.
    """

    room: Room
    product: Product | None


@dataclass(frozen=True, slots=True)
class ProductEditorial:
    """The written parts of a product page; each is None until someone writes it.

    craft has its steps loaded.
    """

    story: Story | None
    craft: Craft | None


def get_home_page() -> HomePage:
    """Collect the active heroes and spotlight and the selected pieces."""
    heroes = list(Hero.objects.filter(is_active=True)[:HERO_LIMIT])
    spotlight = Spotlight.objects.filter(is_active=True).first()
    selected = list(SelectedPiece.objects.all()[:SELECTED_LIMIT])
    rows = [row for row in (*heroes, spotlight, *selected) if row is not None]
    products = _load_products(rows)
    for hero in heroes:
        if hero.product_id not in products:
            hero.product = None
    if spotlight is not None and spotlight.product_id not in products:
        spotlight = None
    variant = None
    if spotlight is not None:
        variant = get_default_variant(product=spotlight.product)
    return HomePage(
        heroes=heroes,
        spotlight=spotlight,
        spotlight_variant=variant,
        selected=[piece for piece in selected if piece.product_id in products],
    )


def get_room_photos() -> dict[int, RoomPhoto]:
    """Return the photo of each room that has one, by the id of its collection.

    Of two photos of one room the first counts.
    """
    rooms = list(Room.objects.all())
    products = _load_products(rooms)
    return {
        room.collection_id: RoomPhoto(room=room, product=products.get(room.product_id))
        for room in reversed(rooms)
        if room.collection_id is not None
    }


def _load_products(
    rows: Sequence[Hero | Spotlight | SelectedPiece | Room],
) -> dict[int, Product]:
    """Give rows their listed products with is_sold_out, and return these by id."""
    products = {
        product.pk: product
        for product in annotate_sold_out(
            products=list_products().filter(pk__in=[row.product_id for row in rows])
        )
    }
    for row in rows:
        if row.product_id in products:
            row.product = products[row.product_id]
    return products


def get_product_editorial(
    *, product: Product, materials: Sequence[AttributeValue]
) -> ProductEditorial:
    """Return the product's story and the craft of its material.

    The craft is that of the first of materials, the product's material values, that
    has one.
    """
    story = Story.objects.filter(product=product).first()
    craft = None
    if materials:
        crafts = {
            row.material_id: row
            for row in Craft.objects.filter(material__in=materials).prefetch_related(
                "steps"
            )
        }
        craft = next(
            (crafts[value.pk] for value in materials if value.pk in crafts), None
        )
    return ProductEditorial(story=story, craft=craft)
