from django.tasks import task

from catalog.models import Product, ProductImage
from catalog.services import (
    download_product_image,
    generate_product_image_renditions,
)


@task(priority=-10)
def download_product_image_task(product_id: int, url: str, position: int = 0) -> None:
    """Load the Product and call download_product_image for url at position.

    Enqueue through enqueue_on_commit; arguments must be JSON-serializable. Its low
    priority lets every other queued task run first, so a feed import never delays
    emails or payments. A product that is gone by now, as after an accepted item
    was undone, needs no photo and nothing happens. Errors are stored on the
    TaskResult, not raised, and logged by huey with a note naming the product id
    and url.
    """
    product = Product.objects.filter(pk=product_id).first()
    if product is None:
        return
    try:
        download_product_image(product=product, url=url, position=position)
    except Exception as exc:
        exc.add_note(f"product_id={product_id} url={url}")
        raise


@task(priority=-10)
def generate_product_image_renditions_task(image_id: int) -> None:
    """Load the ProductImage and call generate_product_image_renditions.

    Its low priority matches the image download. Errors, including
    ProductImage.DoesNotExist, are stored on the TaskResult, not raised, and
    logged by huey with a note naming the image id.
    """
    try:
        generate_product_image_renditions(image=ProductImage.objects.get(pk=image_id))
    except Exception as exc:
        exc.add_note(f"image_id={image_id}")
        raise
