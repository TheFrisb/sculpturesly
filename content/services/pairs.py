"""The choice between two pieces on the home page, and the pieces cut out for it."""

import logging
from uuid import UUID

from catalog.models import Product
from common.tasks import enqueue_on_commit
from content import tasks
from content.exceptions import PairClosedError
from content.models import PairVote, PieceCutout, PiecePair, Post
from content.services.cutouts import cut_piece

logger = logging.getLogger(__name__)


def record_vote(*, pair: PiecePair, choice: str, round_id: UUID) -> PairVote:
    """Store what a visitor chose of a pair, in place of an earlier choice.

    Args:
        choice: One of PairVote.Choice.
        round_id: Random number of the visit; it has one vote for each pair.

    Raises:
        PairClosedError: when the pair is no longer active.
    """
    if not pair.is_active:
        raise PairClosedError
    vote, _ = PairVote.objects.update_or_create(
        round=round_id, pair=pair, defaults={"choice": choice}
    )
    logger.info("Vote %s stored for pair %s", vote.pk, pair.pk)
    return vote


def cut_figure(*, product: Product) -> PieceCutout | None:
    """Cut a piece out for the walls of the home page.

    One that does not come out clean the usual way is also cut as a pale piece.

    Returns:
        The last cut-out made, or None for a piece without a photo that can be read.
    """
    usual = cut_piece(product=product, cut=Post.Cut.USUAL)
    if usual is None or not usual.is_rough:
        return usual
    return cut_piece(product=product, cut=Post.Cut.PALE)


def prepare_figures(*, product_ids: list[int]) -> None:
    """Queue cut_figure for each of the pieces. The sweep makes up for a lost task."""
    for product_id in product_ids:
        enqueue_on_commit(tasks.cut_figure_task, product_id=product_id)
