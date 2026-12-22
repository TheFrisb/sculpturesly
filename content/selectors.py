from collections.abc import Sequence
from dataclasses import dataclass

from django.contrib.postgres.search import SearchHeadline, SearchRank
from django.db.models import F, QuerySet
from django.utils import timezone

from catalog.models import AttributeValue, Product, ProductVariant
from catalog.selectors import list_products
from common.search import SEARCH_CONFIG, search_words, text_query
from content.models import (
    Craft,
    Hero,
    Post,
    Room,
    SelectedPiece,
    Spotlight,
    Story,
    Topic,
)
from suppliers.selectors import annotate_sold_out

HERO_LIMIT = 5
SELECTED_LIMIT = 4
MARK_START = "\ue000"
MARK_END = "\ue001"
EXCERPT_MIN_WORDS = 18
EXCERPT_MAX_WORDS = 34


@dataclass(frozen=True, slots=True)
class HomePage:
    """What the home page shows besides the category tiles.

    heroes are the slides of the hero, at most HERO_LIMIT. Every product is a
    list_products row with is_sold_out. A hero keeps showing with product None when
    its piece is unpublished; spotlight is None and selected and rooms skip their
    row in that case. spotlight_variant carries the height and weight of the
    spotlight's piece.
    """

    heroes: list[Hero]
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
    """Collect the active heroes and spotlight, the selected pieces and the rooms."""
    heroes = list(Hero.objects.filter(is_active=True)[:HERO_LIMIT])
    spotlight = Spotlight.objects.filter(is_active=True).first()
    selected = list(SelectedPiece.objects.all()[:SELECTED_LIMIT])
    rooms = list(Room.objects.select_related("category"))
    rows = [row for row in (*heroes, spotlight, *selected, *rooms) if row is not None]
    products = {
        product.pk: product
        for product in annotate_sold_out(
            products=list_products().filter(pk__in=[row.product_id for row in rows])
        )
    }
    for row in rows:
        if row.product_id in products:
            row.product = products[row.product_id]
    for hero in heroes:
        if hero.product_id not in products:
            hero.product = None
    if spotlight is not None and spotlight.product_id not in products:
        spotlight = None
    variant = None
    if spotlight is not None:
        variant = (
            ProductVariant.objects.filter(product=spotlight.product)
            .order_by("-is_default", "sortable_order", "pk")
            .first()
        )
    return HomePage(
        heroes=heroes,
        spotlight=spotlight,
        spotlight_variant=variant,
        selected=[piece for piece in selected if piece.product_id in products],
        rooms=[room for room in rooms if room.product_id in products],
    )


def get_product_editorial(
    *, product: Product, materials: Sequence[AttributeValue]
) -> ProductEditorial:
    """Return the product's story and the craft of its material.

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


def list_posts(*, topic: Topic | None = None) -> QuerySet[Post]:
    """Return the published posts for story cards as an unevaluated queryset.

    Args:
        topic: Limit to this topic.

    Returns:
        The posts whose publish date has passed, newest first, with their topic
        loaded and body_text and search_vector left unloaded.
    """
    posts = Post.objects.filter(published_at__lte=timezone.now())
    if topic is not None:
        posts = posts.filter(topic=topic)
    return posts.select_related("topic").defer("body_text", "search_vector")


def search_posts(*, query: str, topic: Topic | None = None) -> QuerySet[Post]:
    """Find the published posts that match query, best match first.

    Every word must start a word of a post's title, standfirst or section text; the
    last one, still being typed, may also start a stop word.

    Args:
        query: What the visitor typed.
        topic: Limit to this topic.

    Returns:
        list_posts rows with marked_title, the title, and excerpt, the passage of
        body_text around the first match; in both every match sits between
        MARK_START and MARK_END, and neither is escaped. Empty when query has no
        words.
    """
    posts = list_posts(topic=topic)
    words = search_words(query)
    if not words:
        return posts.none()
    matching = text_query(words=words)
    return (
        posts.filter(search_vector=matching)
        .annotate(
            rank=SearchRank(F("search_vector"), matching),
            marked_title=SearchHeadline(
                "title",
                matching,
                config=SEARCH_CONFIG,
                start_sel=MARK_START,
                stop_sel=MARK_END,
                highlight_all=True,
            ),
            excerpt=SearchHeadline(
                "body_text",
                matching,
                config=SEARCH_CONFIG,
                start_sel=MARK_START,
                stop_sel=MARK_END,
                min_words=EXCERPT_MIN_WORDS,
                max_words=EXCERPT_MAX_WORDS,
            ),
        )
        .order_by("-rank", "-published_at", "-pk")
    )
