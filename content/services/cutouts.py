"""The pieces of the shop without the ground of their photo, to stand on a wall."""

import logging

from django.db import transaction
from PIL import Image

from catalog.models import Product, ProductImage
from content.cutting import OPEN, PALE, USUAL, CutOut, cut_out
from content.files import (
    delete_files,
    put_on_white,
    read_picture,
    store_file,
    write_picture,
)
from content.models import PieceCutout, Post
from content.selectors.stories import LARGE_CUTOUT, SMALL_CUTOUT

logger = logging.getLogger(__name__)

WAYS = {Post.Cut.USUAL: USUAL, Post.Cut.OPEN: OPEN, Post.Cut.PALE: PALE}
OUTLINE = 300
UPPER_PART = 0.4


def cut_piece(*, product: Product, cut: str) -> PieceCutout | None:
    """Return a piece without the ground of its first photo.

    It is cut once for each photo. One that does not come out clean, or a photo of a
    room, is said to be rough. It can stand in a row on white, and a wall in the colour
    of a topic shows the photo in its place.

    Args:
        cut: One of Post.Cut, how boldly the ground is taken away.

    Returns:
        None for Post.Cut.PHOTO, and for a piece without a photo that can be read.
    """
    photo = ProductImage.objects.filter(product=product).first()
    if photo is None or cut not in WAYS:
        return None
    source = photo.image.name or ""
    known = PieceCutout.objects.filter(product=product, cut=cut, source=source).first()
    if known is not None:
        return known
    try:
        picture = put_on_white(read_picture(name=source))
    except OSError:
        logger.warning("Photo %s of piece %s cannot be read", photo.pk, product.pk)
        return None
    found = cut_out(picture, longest=LARGE_CUTOUT, way=WAYS[Post.Cut(cut)])
    row = _keep(product, cut, source, found)
    logger.info("Piece %s cut out, %s, rough: %s", product.pk, cut, row.is_rough)
    return row


def _keep(product: Product, cut: str, source: str, found: CutOut) -> PieceCutout:
    """Store a cut-out with its small copy and its outline, in place of an older one.

    A photo that kept its ground has an empty outline, so it throws no shadow. A rough
    one is see-through in many tones. They are stored less exactly, because its files
    would be twice as large.
    """
    picture = found.picture
    small, outline = picture.copy(), picture.copy()
    small.thumbnail((SMALL_CUTOUT, SMALL_CUTOUT), Image.Resampling.LANCZOS)
    outline.thumbnail((OUTLINE, OUTLINE), Image.Resampling.LANCZOS)
    dark = Image.new("RGBA", outline.size)
    if picture.getchannel("A").getextrema() != (255, 255):
        dark.putalpha(outline.getchannel("A"))
    quality = {"quality": 80, "alpha_quality": 60 if found.is_rough else 100}
    files = {
        "image": write_picture(picture, "WEBP", **quality),
        "small": write_picture(small, "WEBP", **quality),
        "outline": write_picture(dark, "WEBP", quality=1, alpha_quality=45),
    }
    with transaction.atomic():
        Product.objects.select_for_update(no_key=True).get(pk=product.pk)
        row = PieceCutout.objects.filter(product=product, cut=cut).first()
        row = row or PieceCutout(product=product, cut=cut)
        old = [getattr(row, field).name for field in files]
        for field, content in files.items():
            name = store_file(row=row, name=f"{field}.webp", content=content)
            setattr(row, field, name)
        row.source = source
        row.top_share = _measure_top(picture)
        row.is_rough = found.is_rough
        row.save()
        delete_files(names=old)
    return row


def _measure_top(picture: Image.Image) -> float:
    """Return how much of the upper part of its box a piece fills, from 0 to 1."""
    top = picture.getchannel("A").crop(
        (0, 0, picture.width, max(1, round(picture.height * UPPER_PART)))
    )
    tones = top.histogram()
    filled = sum(tone * number for tone, number in enumerate(tones))
    return round(filled / 255 / sum(tones), 2)
