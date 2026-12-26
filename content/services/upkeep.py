import logging
from collections.abc import Callable
from datetime import timedelta

from django.db.models import (
    Count,
    Exists,
    F,
    Min,
    Model,
    OuterRef,
    Q,
    QuerySet,
    Subquery,
)
from django.utils import timezone

from catalog.models import Product, ProductImage
from content.models import (
    CompanyPiece,
    PieceCutout,
    PiecePair,
    Post,
    PostPhoto,
    SharePicture,
)
from content.selectors import public_condition
from content.services.cutouts import cut_piece
from content.services.pairs import cut_figure
from content.services.photos import prepare_photo
from content.services.shares import make_share_pictures
from content.services.topics import refresh_topics

logger = logging.getLogger(__name__)

PATIENCE = timedelta(minutes=5)
DAY = timedelta(days=1)
AT_ONCE = 10


def keep_stories_ready() -> None:
    """Do what a lost task left undone, and follow what changed in the shop.

    The topics of stories now public are opened. Made are the copies of photos, the
    cut-outs of pieces that have none or got a new photo, those of the home page
    included, and the pictures for other sites that are missing or older than what they
    show, of each kind AT_ONCE at a time.
    """
    refresh_topics()
    public = Post.objects.filter(public_condition())
    _make_up(_list_waiting_photos(), _prepare)
    _make_up(_list_uncut(public), _cut)
    _make_up(_list_uncut_figures(), _cut_figure)
    _make_up(_list_old_cutouts(), _cut_again)
    _make_up(_list_undrawn(public), _draw)


def _make_up[Row: Model](rows: QuerySet[Row], make: Callable[[Row], object]) -> None:
    """Go through rows, the first ones first, until something was made of AT_ONCE.

    A row that nothing can be made of, such as a damaged photo, does not count, so that
    it keeps no other waiting.
    """
    done = 0
    for row in rows:
        if done == AT_ONCE:
            return
        try:
            done += bool(make(row))
        except OSError:
            name = row._meta.model_name
            logger.warning("No picture could be made for %s %s", name, row.pk)


def _list_waiting_photos() -> QuerySet[PostPhoto]:
    """Return the photos whose task should have made their copies by now."""
    waiting = timezone.now() - PATIENCE
    return PostPhoto.objects.filter(is_ready=False, created_at__lt=waiting)


def _list_uncut(posts: QuerySet[Post]) -> QuerySet[Post]:
    """Return the stories that open with a piece which was never cut out."""
    cut = PieceCutout.objects.filter(product=OuterRef("piece"), cut=OuterRef("cut"))
    with_piece = posts.filter(opening=Post.Opening.PIECE, piece__isnull=False)
    uncut = with_piece.filter(~Exists(cut)).exclude(cut=Post.Cut.PHOTO)
    return uncut.select_related("piece")


def _list_uncut_figures() -> QuerySet[Product]:
    """Return the pieces of the home page's walls that still have to be cut out.

    That is those never cut the usual way, and those that did not come out clean and
    were not cut as a pale piece either.
    """
    cuts = PieceCutout.objects.filter(product=OuterRef("pk"))
    usual = cuts.filter(cut=Post.Cut.USUAL)
    pairs = PiecePair.objects.filter(is_active=True)
    on_walls = (
        Q(pk__in=pairs.values("left"))
        | Q(pk__in=pairs.values("right"))
        | Q(pk__in=CompanyPiece.objects.values("product"))
    )
    lacks_one = ~Exists(usual) | (
        Exists(usual.filter(is_rough=True)) & ~Exists(cuts.filter(cut=Post.Cut.PALE))
    )
    return Product.objects.filter(on_walls).filter(lacks_one)


def _list_old_cutouts() -> QuerySet[PieceCutout]:
    """Return the cut-outs of pieces that have another first photo since."""
    photos = ProductImage.objects.filter(product=OuterRef("product"))
    rows = PieceCutout.objects.annotate(photo=Subquery(photos.values("image")[:1]))
    old = rows.filter(photo__isnull=False).exclude(source=F("photo"))
    return old.select_related("product")


def _list_undrawn(posts: QuerySet[Post]) -> QuerySet[Post]:
    """Return the stories without up-to-date pictures for other sites, newest first.

    A picture is old when the story changed after it was drawn, or its topic, whose
    colour the wall has, or the photo or the cut-out that it shows. The piece that
    stands for a title alone comes from the text or from a page in the shop, so nothing
    tells when it was marked as adult or taken away: such a picture is old after a DAY.
    """
    cut = PieceCutout.objects.filter(product=OuterRef("piece"), cut=OuterRef("cut"))
    drawn = posts.annotate(
        shape_count=Count("share_pictures"),
        drawn_at=Min("share_pictures__last_updated_at"),
        cut_at=Subquery(cut.values("last_updated_at")),
    )
    photo_changed = Q(drawn_at__lt=F("photo__last_updated_at"))
    piece_changed = Q(drawn_at__lt=F("cut_at"))
    is_old = (
        Q(shape_count__lt=len(SharePicture.Shape))
        | Q(drawn_at__lt=F("changed_at"))
        | Q(drawn_at__lt=F("topic__last_updated_at"))
        | (Q(opening=Post.Opening.PHOTO) & photo_changed)
        | (Q(opening=Post.Opening.PIECE) & piece_changed)
        | Q(opening=Post.Opening.WORDS, drawn_at__lt=timezone.now() - DAY)
    )
    return drawn.filter(is_old).order_by("-published_at", "-pk")


def _prepare(photo: PostPhoto) -> bool:
    prepare_photo(photo=photo)
    return True


def _cut(post: Post) -> PieceCutout | None:
    return cut_piece(product=post.piece, cut=post.cut) if post.piece else None


def _cut_figure(product: Product) -> PieceCutout | None:
    return cut_figure(product=product)


def _cut_again(cutout: PieceCutout) -> PieceCutout | None:
    return cut_piece(product=cutout.product, cut=cutout.cut)


def _draw(post: Post) -> list[SharePicture]:
    return make_share_pictures(post=post)
