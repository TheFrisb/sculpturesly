import logging

from django.tasks import task

from catalog.models import Product, ProductImage
from catalog.services import (
    download_product_image,
    generate_product_image_renditions,
)
from common.tasks import error_note

logger = logging.getLogger(__name__)


@task(priority=-10)
def download_product_image_task(product_id: int, url: str, position: int = 0) -> None:
    """Run download_product_image for a product id, unless the product is deleted.

    The low priority keeps accepted items and feed imports from delaying emails and
    payments. Errors are stored on the TaskResult and logged by huey with the product
    id and url.
    """
    try:
        with error_note(product_id=product_id, url=url):
            download_product_image(
                product=Product.objects.get(pk=product_id), url=url, position=position
            )
    except Product.DoesNotExist:
        logger.info("Photo not downloaded: product %s was deleted", product_id)


@task(priority=-10)
def generate_product_image_renditions_task(image_id: int) -> None:
    """Run generate_product_image_renditions for an image id, at low priority.

    Errors, including ProductImage.DoesNotExist, are stored on the TaskResult and
    logged by huey with the image id.
    """
    with error_note(image_id=image_id):
        generate_product_image_renditions(image=ProductImage.objects.get(pk=image_id))
