"""The pictures of a story for search engines, link previews and Pinterest.

A piece stands on a wall in the colour of the topic and throws the long shadow that it
throws on the pages of the Journal. No words stand in a picture: the sites that show it
set the title beside it.
"""

import logging
from collections.abc import Callable
from functools import partial
from math import ceil, radians, tan

from django.db import transaction
from django.db.models.functions import Coalesce
from PIL import Image, ImageFilter, ImageOps

from catalog.models import Product, ProductImage
from content.colours import Colour, get_wall_colours
from content.documents import Node, get_attr, walk
from content.files import (
    delete_files,
    put_on_white,
    read_file,
    read_picture,
    store_file,
    write_picture,
)
from content.models import Post, PostPhoto, SharePicture
from content.services.cutouts import cut_piece
from content.services.marks import get_mark

logger = logging.getLogger(__name__)

type Size = tuple[int, int]
type Colours = tuple[Colour, Colour]
type Draw = Callable[[Size], Image.Image]

SIZES: dict[str, Size] = {
    SharePicture.Shape.WIDE: (1600, 900),
    SharePicture.Shape.STANDARD: (1600, 1200),
    SharePicture.Shape.SQUARE: (1200, 1200),
    SharePicture.Shape.UPRIGHT: (1000, 1500),
}
WIDEST = 0.84
MOST_ENLARGED = 1.25
PIECE_HIGHEST = 0.86
ROOM_ON_THE_LEFT = 0.38
SHADOW_HEIGHT = 0.6
SHADOW_LEAN = tan(radians(48))
SHADOW_BLUR = 1.5
PRINT_HIGHEST = 0.8
PRINT_BORDER = 1 / 70
PRINT_SHADOW = 178
CHOICES = 6
QUALITIES = (88, 82, 75, 68, 60)
MOST_BYTES = 250_000


def make_share_pictures(*, post: Post) -> list[SharePicture]:
    """Make the picture of a story in each shape that other sites ask for.

    A story with a photo beside its title shows that photo, cropped around its focus
    point. Any other shows a piece on the wall of its topic: the one beside its title,
    or for a title alone the first piece in its text, or one that stands for a page in
    the shop it is about. A piece without a clean cut-out hangs there as a photo.

    A picture that did not change keeps its file.

    Returns:
        A picture for each shape, or none when the story has nothing to show.

    Raises:
        OSError: when the photo beside the title is missing or damaged.
    """
    story = Post.objects.select_related("topic", "photo", "piece").get(pk=post.pk)
    photo = story.photo if story.opening == Post.Opening.PHOTO else None
    draw = _find_motif(story, photo)
    mark = get_mark(origin=photo.origin) if photo else b""
    contents = {}
    if draw is not None:
        contents = {shape: _write(draw(size), mark) for shape, size in SIZES.items()}
    rows = _keep(story, contents)
    logger.info("%s share pictures ready for story %s", len(rows), story.pk)
    return rows


def _find_motif(post: Post, photo: PostPhoto | None) -> Draw | None:
    """Return what draws the picture of a story in a size, None with nothing to show.

    A story from before Post.body waits until it is moved.

    Args:
        photo: The photo beside its title, if it has one there.
    """
    if post.body is None or post.topic is None:
        return None
    if photo is not None:
        picture = put_on_white(read_picture(name=photo.image.name))
        return partial(_crop_photo, picture, (photo.focus_x, photo.focus_y))
    colours = get_wall_colours(colour=post.topic.colour)
    piece = post.piece if post.opening == Post.Opening.PIECE else None
    if piece is not None and not piece.is_adult:
        return _stand(piece, post.cut, colours) or _hang(piece, colours)
    pieces = _list_choices(post, _list_named_pieces(post.body))
    drawn = (_stand(piece, Post.Cut.USUAL, colours) for piece in pieces)
    hung = (_hang(piece, colours) for piece in pieces)
    return next((draw for draws in (drawn, hung) for draw in draws if draw), None)


def _list_choices(post: Post, named: list[int]) -> list[Product]:
    """Return the pieces that can stand for a story, the best first.

    Those that its text names lead, and the ones that stand for its pages in the shop
    follow.
    """
    covers = (
        post.pages.annotate(
            piece=Coalesce("collection__cover__product", "category__cover__product")
        )
        .filter(piece__isnull=False)
        .values_list("piece", flat=True)
    )
    ids = dict.fromkeys([*named, *covers])
    pieces = Product.objects.filter(is_published=True, is_adult=False).in_bulk(ids)
    return [pieces[pk] for pk in ids if pk in pieces][:CHOICES]


def _list_named_pieces(document: Node) -> list[int]:
    """Return the pieces that a text links to or shows in a row, in reading order."""
    ids: list[int] = []
    for node in walk(document):
        links = [mark for mark in node.get("marks", []) if mark["type"] == "link"]
        ids += [
            get_attr(link, "id") for link in links if get_attr(link, "kind") == "piece"
        ]
        if node["type"] == "pieceRow":
            ids += get_attr(node, "ids")
    return ids


def _stand(product: Product, cut: str, colours: Colours) -> Draw | None:
    """Return what draws a piece on a wall, None when it has no clean cut-out."""
    cutout = cut_piece(product=product, cut=cut)
    if cutout is None or cutout.is_rough:
        return None
    piece = read_picture(name=cutout.image.name).convert("RGBA")
    return partial(_draw_piece, piece, colours)


def _hang(product: Product, colours: Colours) -> Draw | None:
    """Return what draws the photo of a piece on a wall, None without a photo."""
    photo = ProductImage.objects.filter(product=product).first()
    try:
        picture = read_picture(name=photo.image.name) if photo else None
    except OSError:
        return None
    return partial(_draw_print, put_on_white(picture), colours) if picture else None


def _draw_piece(piece: Image.Image, colours: Colours, size: Size) -> Image.Image:
    """Return a wall with a piece on its lower edge that throws a long shadow."""
    wall, shade = colours
    page = Image.new("RGB", size, wall)
    piece = _fit(piece, size, highest=PIECE_HIGHEST)
    left = round((page.width - piece.width) * ROOM_ON_THE_LEFT)
    shadow = _throw_shadow(piece.getchannel("A"))
    page.paste(shade, (left, page.height - shadow.height), shadow)
    page.paste(piece, (left, page.height - piece.height), piece)
    return page


def _throw_shadow(outline: Image.Image) -> Image.Image:
    """Return the outline of a piece laid over to the right, as the pages do it."""
    height = round(outline.height * SHADOW_HEIGHT)
    lean = SHADOW_LEAN * height
    shadow = outline.transform(
        (outline.width + ceil(lean), height),
        Image.Transform.AFFINE,
        (1, SHADOW_LEAN, -lean, 0, outline.height / height, 0),
        Image.Resampling.BICUBIC,
    )
    return shadow.filter(ImageFilter.GaussianBlur(SHADOW_BLUR))


def _draw_print(photo: Image.Image, colours: Colours, size: Size) -> Image.Image:
    """Return a wall on which a photo hangs as a print, with a white border."""
    wall, shade = colours
    page = Image.new("RGB", size, wall)
    photo = _fit(photo, size, highest=PRINT_HIGHEST)
    border = max(1, round(max(photo.size) * PRINT_BORDER))
    photo = ImageOps.expand(photo, border, "white")
    left, top = (page.width - photo.width) // 2, (page.height - photo.height) // 2
    shadow = Image.new("L", size)
    shadow.paste(
        Image.new("L", photo.size, PRINT_SHADOW), (left + border, top + border)
    )
    page.paste(shade, (0, 0), shadow.filter(ImageFilter.GaussianBlur(1.5 * border)))
    page.paste(photo, (left, top))
    return page


def _fit(picture: Image.Image, size: Size, *, highest: float) -> Image.Image:
    """Return a picture as large as it is shown on a wall of this size."""
    scale = min(
        size[0] * WIDEST / picture.width,
        size[1] * highest / picture.height,
        MOST_ENLARGED,
    )
    width, height = (max(1, round(length * scale)) for length in picture.size)
    return picture.resize((width, height), Image.Resampling.LANCZOS)


def _crop_photo(photo: Image.Image, focus: Size, size: Size) -> Image.Image:
    """Return a photo cropped to a shape around its focus point, in percent.

    A photo that is far too small for the size keeps the shape and stays smaller.
    """
    scale = max(size[0] / photo.width, size[1] / photo.height)
    width = min(photo.width, round(size[0] / scale))
    height = min(photo.height, round(size[1] / scale))
    left = round(photo.width * focus[0] / 100 - width / 2)
    top = round(photo.height * focus[1] / 100 - height / 2)
    left = max(0, min(left, photo.width - width))
    top = max(0, min(top, photo.height - height))
    share = min(1.0, MOST_ENLARGED / scale)
    return photo.resize(
        (round(size[0] * share), round(size[1] * share)),
        Image.Resampling.LANCZOS,
        box=(left, top, left + width, top + height),
    )


def _write(picture: Image.Image, mark: bytes) -> bytes:
    """Return a picture as a JPEG of at most MOST_BYTES, if a fair quality allows."""
    content = b""
    for quality in QUALITIES:
        content = write_picture(
            picture, "JPEG", quality=quality, optimize=True, progressive=True, xmp=mark
        )
        if len(content) <= MOST_BYTES:
            break
    return content


def _keep(post: Post, contents: dict[str, bytes]) -> list[SharePicture]:
    """Store the pictures of a story that changed and forget the ones it lost.

    last_updated_at says of each when it was drawn, also of one that did not change.
    When the story changed while they were drawn, they are left alone: whoever changed
    it has asked for new ones.
    """
    with transaction.atomic():
        stories = Post.objects.select_for_update(of=("self",)).filter(pk=post.pk)
        now = stories.select_related("topic", "photo").first()
        if now is None or _list_causes(now) != _list_causes(post):
            return list(post.share_pictures.all())
        rows = {row.shape: row for row in post.share_pictures.all()}
        old = []
        for shape, content in contents.items():
            row = rows.pop(shape, None) or SharePicture(post=post, shape=shape)
            if not _holds(row, content):
                old.append(row.image.name)
                row.image = store_file(row=row, name="story.jpg", content=content)
            row.save()
        for row in rows.values():
            old.append(row.image.name)
            row.delete()
        delete_files(names=old)
        return list(post.share_pictures.all())


def _list_causes(post: Post) -> list[object]:
    """Return what the pictures of a story are drawn from, for noticing a change."""
    causes: list[object] = [post.changed_at, post.topic and post.topic.colour]
    if post.photo is not None:
        photo = post.photo
        causes += [photo.image.name, photo.origin, photo.focus_x, photo.focus_y]
    return causes


def _holds(row: SharePicture, content: bytes) -> bool:
    """Return whether the file of a picture is there and holds this content."""
    try:
        return bool(row.image) and read_file(name=row.image.name) == content
    except OSError:
        return False
