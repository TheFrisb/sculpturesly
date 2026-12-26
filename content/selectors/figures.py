from collections.abc import Iterable
from dataclasses import dataclass

from django.db.models import Count, Max, Q, QuerySet

from catalog.models import Product
from catalog.selectors import list_products
from common.images import Picture
from content.models import CompanyPiece, PairVote, PieceCutout, PiecePair, Post
from suppliers.selectors import annotate_sold_out

FIGURE_CUTS = (Post.Cut.USUAL, Post.Cut.PALE)
PAIR_LIMIT = 5
PAIRS_NEEDED = 3
COMPANY_LIMIT = 7
COMPANY_NEEDED = 4
SHOWN_FROM = 30
NARROWEST = 0.36
LEAST_SPLIT = 26


@dataclass(frozen=True, slots=True)
class Figure:
    """A listed piece in stock without the ground of its photo.

    product is a list_products row. A cut-out that is rough has to blend into the wall
    behind it.
    """

    product: Product
    cutout: PieceCutout


@dataclass(frozen=True, slots=True)
class PairSide:
    """One half of a pair. choice is the value that a vote for it has.

    picture shows the piece in a room; without one the half shows its cut-out.
    """

    choice: str
    figure: Figure
    picture: Picture | None


@dataclass(frozen=True, slots=True)
class HomePair:
    """A pair of the home page with its two pieces, left first."""

    pair: PiecePair
    sides: tuple[PairSide, PairSide]


@dataclass(frozen=True, slots=True)
class PairResult:
    """How visitors chose between the two pieces of a pair.

    votes counts those for a piece; "Neither" is left out. The shares are in percent
    and add up to 100. split is the left share kept within what leaves both pieces
    room.
    """

    votes: int
    left: int
    right: int
    split: int


@dataclass(frozen=True, slots=True)
class Companion:
    """A piece of Good company. room is its share of the width of the row."""

    piece: CompanyPiece
    figure: Figure
    room: float


def list_home_pairs() -> list[HomePair]:
    """Return the first PAIR_LIMIT active pairs that can be shown.

    A pair is left out while one of its pieces is not listed, sold out or not cut out
    yet. With fewer than PAIRS_NEEDED there are none.
    """
    pairs = _pair_up(PiecePair.objects.filter(is_active=True))[:PAIR_LIMIT]
    return pairs if len(pairs) >= PAIRS_NEEDED else []


def get_home_pair(*, pair: PiecePair) -> HomePair | None:
    """Return a pair with its pieces, or None while it cannot be shown."""
    return next(iter(_pair_up([pair])), None)


def get_pair_result(*, pair: PiecePair) -> PairResult | None:
    """Return the result of a pair, or None below SHOWN_FROM votes for a piece."""
    counts = PairVote.objects.filter(pair=pair).aggregate(
        left=Count("pk", filter=Q(choice=PairVote.Choice.LEFT)),
        right=Count("pk", filter=Q(choice=PairVote.Choice.RIGHT)),
    )
    votes = counts["left"] + counts["right"]
    if votes < SHOWN_FROM:
        return None
    left = round(counts["left"] / votes * 100)
    return PairResult(
        votes=votes,
        left=left,
        right=100 - left,
        split=min(100 - LEAST_SPLIT, max(LEAST_SPLIT, left)),
    )


def annotate_pair_votes(*, pairs: QuerySet[PiecePair]) -> QuerySet[PiecePair]:
    """Add left_votes, right_votes, neither_votes and last_vote_at to pairs."""
    return pairs.annotate(
        **{
            f"{choice}_votes": Count("votes", filter=Q(votes__choice=choice))
            for choice in PairVote.Choice.values
        },
        last_vote_at=Max("votes__last_updated_at"),
    )


def list_company() -> list[Companion]:
    """Return the first COMPANY_LIMIT pieces of Good company that can be shown.

    One that is not listed, sold out or not cut out yet leaves its place to the next.
    With fewer than COMPANY_NEEDED there are none.
    """
    pieces = list(CompanyPiece.objects.all())
    figures = _load_figures(piece.product_id for piece in pieces)
    company = [
        _place(piece, figures[piece.product_id])
        for piece in pieces
        if piece.product_id in figures
    ][:COMPANY_LIMIT]
    return company if len(company) >= COMPANY_NEEDED else []


def _place(piece: CompanyPiece, figure: Figure) -> Companion:
    cutout = figure.cutout
    width = cutout.width / max(cutout.height, 1) * piece.height / 100
    return Companion(piece=piece, figure=figure, room=round(max(width, NARROWEST), 2))


def _pair_up(pairs: Iterable[PiecePair]) -> list[HomePair]:
    """Return the pairs whose pieces can both be shown."""
    pairs = list(pairs)
    figures = _load_figures(
        product_id for pair in pairs for product_id in (pair.left_id, pair.right_id)
    )
    return [
        HomePair(
            pair=pair,
            sides=(
                PairSide(
                    PairVote.Choice.LEFT.value,
                    figures[pair.left_id],
                    pair.left_picture,
                ),
                PairSide(
                    PairVote.Choice.RIGHT.value,
                    figures[pair.right_id],
                    pair.right_picture,
                ),
            ),
        )
        for pair in pairs
        if pair.left_id in figures and pair.right_id in figures
    ]


def _load_figures(product_ids: Iterable[int]) -> dict[int, Figure]:
    """Return the pieces that can be shown, by product id, each with its best cut-out.

    A clean cut-out comes before a rough one, then the usual way before the other.
    """
    ids = set(product_ids)
    cutouts: dict[int, PieceCutout] = {}
    rows = PieceCutout.objects.filter(product__in=ids, cut__in=FIGURE_CUTS)
    for row in sorted(
        rows, key=lambda row: (row.is_rough, FIGURE_CUTS.index(Post.Cut(row.cut)))
    ):
        cutouts.setdefault(row.product_id, row)
    products = annotate_sold_out(products=list_products().filter(pk__in=cutouts))
    in_stock = products.filter(is_sold_out=False)
    return {
        product.pk: Figure(product=product, cutout=cutouts[product.pk])
        for product in in_stock
    }
