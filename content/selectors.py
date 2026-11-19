from collections.abc import Sequence
from dataclasses import dataclass

from catalog.models import AttributeValue, Product, ProductVariant
from catalog.selectors import list_products
from content.models import Craft, Hero, Room, SelectedPiece, Spotlight, Story
from suppliers.selectors import annotate_sold_out

SELECTED_LIMIT = 4


@dataclass(frozen=True, slots=True)
class HomePage:
    """What the home page shows besides the category tiles.

    Every product is a list_products row with is_sold_out. The hero keeps showing
    with product None when its piece is unpublished; spotlight is None and selected
    and rooms skip their row in that case. spotlight_variant carries the height and
    weight of the spotlight's piece.
    """

    hero: Hero | None
    spotlight: Spotlight | None
    spotlight_variant: ProductVariant | None
    selected: list[SelectedPiece]
    rooms: list[Room]


@dataclass(frozen=True, slots=True)
class ProductEditorial:
    """The written parts of a product page; each is None until someone writes it.

    craft has its steps loaded.
    """

    story: Story | None
    craft: Craft | None


def get_home_page() -> HomePage:
    """Collect the active hero and spotlight, the selected pieces and the rooms.

    Use in the home view; eight queries however many rows there are.
    """
    hero = Hero.objects.filter(is_active=True).first()
    spotlight = Spotlight.objects.filter(is_active=True).first()
    selected = list(SelectedPiece.objects.all()[:SELECTED_LIMIT])
    rooms = list(Room.objects.select_related("category"))
    rows = [row for row in (hero, spotlight, *selected, *rooms) if row is not None]
    products = {
        product.pk: product
        for product in annotate_sold_out(
            products=list_products().filter(pk__in=[row.product_id for row in rows])
        )
    }
    for row in rows:
        row.product = products.get(row.product_id)
    if spotlight is not None and spotlight.product is None:
        spotlight = None
    variant = None
    if spotlight is not None:
        variant = (
            ProductVariant.objects.filter(product=spotlight.product)
            .order_by("-is_default", "sortable_order", "pk")
            .first()
        )
    return HomePage(
        hero=hero,
        spotlight=spotlight,
        spotlight_variant=variant,
        selected=[piece for piece in selected if piece.product is not None],
        rooms=[room for room in rooms if room.product is not None],
    )


def get_product_editorial(
    *, product: Product, materials: Sequence[AttributeValue]
) -> ProductEditorial:
    """Return the product's story and the craft of its material.

    Use in the product view; one query for the story and two for the craft, which
    are skipped for a product without a material.

    Args:
        product: Product whose page is shown.
        materials: The product's material values; the first one that has a craft
            decides.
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
