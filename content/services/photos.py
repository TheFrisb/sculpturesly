import hashlib
import logging
from collections.abc import Iterable
from io import BytesIO
from typing import Any

from django.core.files.base import File
from django.db import transaction
from django.utils import timezone
from PIL import Image, ImageCms, ImageOps, UnidentifiedImageError

from common.tasks import enqueue_on_commit
from content import tasks
from content.documents import get_mentions
from content.exceptions import (
    NotAPhotoError,
    PhotoTooSmallError,
    UnreadablePhotoError,
)
from content.files import delete_files, put_on_white, read_file, store_file
from content.models import Post, PostDraft, PostPhoto, PostSection
from content.selectors import list_posts_with_photo, public_condition
from content.services.marks import get_mark, list_copies, make_copies, put_mark

logger = logging.getLogger(__name__)

FORMATS = ("JPEG", "PNG", "WEBP", "AVIF")
Image.init()
LONGEST = 2560
SMALLEST_WIDTH = 240
MOST_PIXELS = 30_000_000
QUALITY = 90
ORIGINS = ("", *PostPhoto.Origin.values)
EDGE = 48
WHITE = 244
WHITE_SHARE = 0.4


def keep_photo(*, file: File, name: str, **values: Any) -> PostPhoto:
    """Keep a photo for the stories: upright, at most LONGEST pixels long, on white.

    What a phone writes into a photo, such as the place and the time, is left out. A
    photo that was sent before is not kept twice.

    Args:
        name: The name of the file, as the writer knows it.
        **values: Fields of the photo that are known already, such as its origin.

    Raises:
        NotAPhotoError: when the file is not a picture that can be read.
        UnreadablePhotoError: when it is damaged or far too large.
        PhotoTooSmallError: when it is under SMALLEST_WIDTH pixels wide.
    """
    content = file.read()
    digest = hashlib.sha256(content).hexdigest()
    known = PostPhoto.objects.filter(digest=digest).first()
    if known is not None:
        return known
    picture = _read_picture(content, name=name)
    if picture.width < SMALLEST_WIDTH:
        raise PhotoTooSmallError(name=name, width=picture.width)
    photo = PostPhoto(
        name=name[:255],
        digest=digest,
        width=picture.width,
        height=picture.height,
        is_on_white=_is_on_white(picture),
        **values,
    )
    stored = _store(photo, picture)
    photo.image.name = stored
    with transaction.atomic():
        PostPhoto.objects.bulk_create([photo])
        enqueue_on_commit(tasks.prepare_photo_task, photo_id=photo.pk)
    logger.info("Photo %s kept", photo.pk)
    return photo


def turn_photo(*, photo: PostPhoto) -> PostPhoto:
    """Turn a photo by a quarter, clockwise, in every story that shows it.

    It gets a new file in place of the old one, so that no copy of that is shown from a
    cache, and the stories that open with it get new pictures for other sites.

    Raises:
        UnreadablePhotoError: when its file is missing or damaged.
    """
    with transaction.atomic():
        try:
            photo.refresh_from_db(
                from_queryset=PostPhoto.objects.select_for_update(no_key=True)
            )
            with photo.image.open("rb") as file, Image.open(file) as image:
                picture = put_on_white(image).transpose(Image.Transpose.ROTATE_270)
        except OSError as error:
            raise UnreadablePhotoError(name=photo.name or "The photo") from error
        old = _list_files(photo)
        PostPhoto.objects.filter(pk=photo.pk).update(
            image=_store(photo, picture),
            width=picture.width,
            height=picture.height,
            focus_x=100 - photo.focus_y,
            focus_y=photo.focus_x,
            is_ready=False,
        )
        _drop_files(old)
        enqueue_on_commit(tasks.prepare_photo_task, photo_id=photo.pk)
        _renew_share_pictures(photo)
    photo.refresh_from_db()
    logger.info("Photo %s turned", photo.pk)
    return photo


def describe_photo(*, photo: PostPhoto, values: dict[str, Any]) -> PostPhoto:
    """Change what is known of a photo, in every story that shows it.

    A new origin can put the mark of pictures made with AI into its file and its copies,
    or take it out of them, so they are made again. A new focus point gives the stories
    that open with it new pictures for other sites.

    Args:
        values: The fields that change, such as origin, licence or focus_x.

    Raises:
        ValidationError: when a value does not fit its field.
    """
    mark = get_mark(origin=photo.origin)
    focus = (photo.focus_x, photo.focus_y)
    for name, value in values.items():
        setattr(photo, name, value)
    photo.full_clean(exclude=["image"])
    changes = {name: getattr(photo, name) for name in values}
    is_marked = get_mark(origin=photo.origin) == mark
    if not is_marked:
        photo.is_ready = changes["is_ready"] = False
    with transaction.atomic():
        PostPhoto.objects.filter(pk=photo.pk).update(**changes)
        if not is_marked:
            enqueue_on_commit(tasks.prepare_photo_task, photo_id=photo.pk)
        elif (photo.focus_x, photo.focus_y) != focus:
            _renew_share_pictures(photo)
    logger.info("Photo %s described", photo.pk)
    return photo


def prepare_photo(*, photo: PostPhoto) -> None:
    """Make the copies of a photo that the pages show, and mark it as ready.

    A photo made with AI says so in its file and in each copy. When its file says
    something else, it gets a new one, so that no copy of the old is shown from a cache,
    and the stories that open with it get new pictures for other sites. A photo that was
    turned or deleted meanwhile is left to whoever did that.

    Raises:
        OSError: when its file is missing or is not an image.
    """
    mark = get_mark(origin=photo.origin)
    old = photo.image.name or ""
    files = {old: _list_files(photo)}
    content = read_file(name=old)
    marked = put_mark(content=content, mark=mark)
    if marked != content:
        photo.image = store_file(row=photo, name="photo.jpg", content=marked)
    new = photo.image.name or ""
    files[new] = _list_files(photo)
    rows = PostPhoto.objects.filter(pk=photo.pk, image=old)
    try:
        make_copies(photo=photo, mark=mark)
    except (OSError, ValueError) as error:
        _drop_replaced_files(photo, files)
        if rows.exists():
            raise OSError(f"Photo {photo.pk} cannot be copied") from error
        return
    alike = [name for name in ORIGINS if get_mark(origin=name) == mark]
    with transaction.atomic():
        is_kept = rows.filter(origin__in=alike).update(image=new, is_ready=True)
        _drop_replaced_files(photo, files)
        if is_kept and new != old:
            _renew_share_pictures(photo)
    logger.info("Photo %s ready", photo.pk)


def list_named_photos(*, post: Post) -> set[int]:
    """Return the ids of the photos in a story, in its working copy or a version."""
    texts = [
        *post.versions.values_list("data", flat=True),
        *PostDraft.objects.filter(post=post).values_list("data", flat=True),
    ]
    named: set[int | None] = {post.photo_id, *(data["photo"] for data in texts)}
    for body in (post.body, *(data["body"] for data in texts)):
        if body:
            named |= get_mentions(document=body).photos
    return {pk for pk in named if pk is not None}


def delete_unused_photos(*, ids: Iterable[int]) -> None:
    """Delete those photos, with their files, that no story names in any version."""
    for photo in PostPhoto.objects.filter(pk__in=ids):
        if list_posts_with_photo(photo=photo, with_versions=True).exists():
            continue
        names = _list_files(photo)
        photo.delete()
        _drop_files(names)


def _list_files(photo: PostPhoto) -> list[str | None]:
    """Return the names of the file of a photo and of its copies, made or not."""
    return [photo.image.name, *(copy.name for copy in list_copies(photo=photo))]


def _drop_replaced_files(photo: PostPhoto, files: dict[str, list[str | None]]) -> None:
    """Delete the files of a photo that its row does not name, or no longer.

    Args:
        files: The names of each file that it had, with those of its copies, by the
            name of the file.
    """
    rows = PostPhoto.objects.filter(pk=photo.pk)
    named = rows.values_list("image", flat=True).first()
    for name, names in files.items():
        if name != named:
            _drop_files(names)


def _drop_files(names: list[str | None]) -> None:
    """Delete the file of a photo and its copies.

    All of them stay while a story from before shows the file, because the previous
    release, which has to run if this one is taken back, shows its copies.
    """
    if not any(
        model.objects.filter(image__in=names).exists() for model in (Post, PostSection)
    ):
        delete_files(names=names)


def _renew_share_pictures(photo: PostPhoto) -> None:
    """Have the pictures for other sites made again for the stories a photo opens.

    keep_stories_ready finds them by the time of the change when a task is lost.
    """
    PostPhoto.objects.filter(pk=photo.pk).update(last_updated_at=timezone.now())
    posts = Post.objects.filter(
        public_condition(), opening=Post.Opening.PHOTO, photo=photo
    )
    for pk in posts.values_list("pk", flat=True):
        enqueue_on_commit(tasks.make_share_pictures_task, post_id=pk)


def _read_picture(content: bytes, *, name: str) -> Image.Image:
    """Return the picture in a file as readers may see it: upright, sRGB, on white.

    A large JPEG is read at a half, a quarter or an eighth of its size. Any other format
    is read as a whole, at up to 20 bytes a pixel, so its size is limited.
    """
    try:
        with Image.open(BytesIO(content), formats=FORMATS) as image:
            scale = max(1, max(image.size) / LONGEST)
            wanted = int(image.width / scale) or 1, int(image.height / scale) or 1
            image.draft("RGB", wanted)
            if image.width * image.height > MOST_PIXELS:
                raise UnreadablePhotoError(name=name)
            profile = image.info.get("icc_profile")
            picture = _to_eight_bits(ImageOps.exif_transpose(image))
            picture = put_on_white(_to_srgb(picture, profile))
    except UnidentifiedImageError as error:
        raise NotAPhotoError(name=name) from error
    except (
        OSError,
        RuntimeError,
        SyntaxError,
        ValueError,
        Image.DecompressionBombError,
    ) as error:
        raise UnreadablePhotoError(name=name) from error
    picture.thumbnail((LONGEST, LONGEST), Image.Resampling.LANCZOS)
    return picture


def _is_on_white(picture: Image.Image) -> bool:
    """Return whether a picture shows its subject on white, whole or close by.

    A close-up is cut by the piece on some sides, so WHITE_SHARE of the edge is enough:
    a photo of a room has next to none. The lower edge is left out, because a piece may
    stand on it.
    """
    small = picture.resize((EDGE, EDGE), Image.Resampling.BOX).convert("L").tobytes()
    edge = small[:EDGE] + small[::EDGE] + small[EDGE - 1 :: EDGE]
    return sum(light >= WHITE for light in edge) >= len(edge) * WHITE_SHARE


def _to_eight_bits(image: Image.Image) -> Image.Image:
    """Return image in a mode that keeps its tones and what is see-through in it."""
    if image.mode == "I;16":
        return image.point(lambda tone: tone / 256).convert("L")
    return image.convert("RGBA") if "transparency" in image.info else image


def _to_srgb(image: Image.Image, profile: bytes | None) -> Image.Image:
    """Return image in the colours of a screen, whatever its own profile says."""
    if not profile or image.mode not in {"RGB", "RGBA", "CMYK", "L"}:
        return image
    try:
        converted = ImageCms.profileToProfile(
            image,
            ImageCms.ImageCmsProfile(BytesIO(profile)),
            ImageCms.createProfile("sRGB"),
            outputMode="RGBA" if image.mode == "RGBA" else "RGB",
        )
    except (ImageCms.PyCMSError, OSError):
        return image
    return converted or image


def _store(photo: PostPhoto, picture: Image.Image) -> str:
    """Store a picture and return the name of its file.

    Nothing is written into it but the mark of a picture that was made with AI.
    """
    buffer = BytesIO()
    picture.info.clear()
    mark = get_mark(origin=photo.origin)
    picture.save(buffer, "JPEG", quality=QUALITY, optimize=True, xmp=mark)
    return store_file(row=photo, name="photo.jpg", content=buffer.getvalue())
