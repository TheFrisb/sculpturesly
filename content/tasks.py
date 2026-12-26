import logging

from django.tasks import task
from huey import crontab
from huey.contrib.djhuey import db_periodic_task

from catalog.models import Product
from common.tasks import error_note
from content import services
from content.models import Post, PostPhoto

logger = logging.getLogger(__name__)


@task(priority=-5)
def prepare_photo_task(photo_id: int) -> None:
    """Run prepare_photo for a photo id, unless the photo is gone."""
    photo = PostPhoto.objects.filter(pk=photo_id).first()
    if photo is None:
        return
    with error_note(photo_id=photo_id):
        services.prepare_photo(photo=photo)


@task(priority=-5)
def cut_piece_task(product_id: int, cut: str) -> None:
    """Run cut_piece for a product id, unless the piece is gone."""
    product = Product.objects.filter(pk=product_id).first()
    if product is None:
        return
    with error_note(product_id=product_id, cut=cut):
        services.cut_piece(product=product, cut=cut)


@task(priority=-5)
def cut_figure_task(product_id: int) -> None:
    """Run cut_figure for a product id, unless the piece is gone."""
    product = Product.objects.filter(pk=product_id).first()
    if product is None:
        return
    with error_note(product_id=product_id):
        services.cut_figure(product=product)


@task(priority=-10)
def make_share_pictures_task(post_id: int) -> None:
    """Run make_share_pictures for a story id, unless the story is gone."""
    post = Post.objects.filter(pk=post_id).first()
    if post is None:
        return
    with error_note(post_id=post_id):
        services.make_share_pictures(post=post)


@db_periodic_task(crontab(minute="*/10"))
def keep_stories_ready_task() -> None:
    """Call keep_stories_ready every ten minutes."""
    services.keep_stories_ready()


@db_periodic_task(crontab(hour="4", minute="20"))
def clear_stories_task() -> None:
    """Every night at 04:20 UTC, delete what nobody needs any more.

    That is the drafts nothing was written in and the stories deleted a month ago.
    """
    services.delete_unwritten_stories()
    services.purge_deleted_stories()
