import time
from typing import Any

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.core.management.base import BaseCommand, CommandError, CommandParser

from ai.providers import get_upscale_provider
from ai.providers.base import UpscaleProviderError
from ai.services import upscale_product_image
from catalog.models import Product, ProductImage


class Command(BaseCommand):
    help = (
        "Enlarge product photos with the configured upscale provider, photos of "
        "published products first. Safe to stop and run again."
    )

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument(
            "--published",
            action="store_true",
            help="Only photos of published products.",
        )
        parser.add_argument(
            "--sku",
            action="append",
            default=[],
            help="Only photos of the product that has this variant SKU; repeatable.",
        )
        parser.add_argument(
            "--limit", type=int, help="Stop after enlarging this many photos."
        )
        parser.add_argument(
            "--force",
            action="store_true",
            help="Enlarge again the photos this provider already enlarged.",
        )

    def handle(self, *args: Any, **options: Any) -> None:
        try:
            provider = get_upscale_provider()
        except (ImportError, ImproperlyConfigured, OSError, RuntimeError) as exc:
            raise CommandError(
                f"Cannot load {settings.UPSCALE_PROVIDER}: {exc}"
            ) from exc
        images = ProductImage.objects.order_by("-product__is_published", "pk")
        if not options["force"]:
            images = images.exclude(upscaler=provider.name)
        if options["published"]:
            images = images.filter(product__is_published=True)
        if options["sku"]:
            products = Product.objects.filter(variants__sku__in=options["sku"])
            images = images.filter(product__in=products)
        ids = list(images.values_list("pk", flat=True))
        counts = {"upscaled": 0, "skipped": 0, "failed": 0}
        stopped = False
        try:
            for position, pk in enumerate(ids, start=1):
                if counts["upscaled"] == options["limit"]:
                    break
                outcome, note = self._upscale(pk=pk, force=options["force"])
                counts[outcome] += 1
                self.stdout.write(
                    f"[{position}/{len(ids)}] photo {pk}: {outcome} {note}".rstrip()
                )
        except KeyboardInterrupt:
            stopped = True
        self.stdout.write(
            f"{provider.name}: upscaled={counts['upscaled']} "
            f"skipped={counts['skipped']} failed={counts['failed']}"
        )
        if stopped:
            raise CommandError("Stopped; run it again to carry on.")
        if counts["failed"]:
            raise CommandError("Some photos failed; see the lines above.")

    def _upscale(self, *, pk: int, force: bool) -> tuple[str, str]:
        """Enlarge one photo read fresh from the database; return outcome and note."""
        image = ProductImage.objects.filter(pk=pk).first()
        if image is None:
            return "skipped", "(deleted meanwhile)"
        before = image.image.name
        started = time.monotonic()
        try:
            image = upscale_product_image(image=image, force=force)
        except ProductImage.NotUpdated:
            return "skipped", "(deleted meanwhile)"
        except (UpscaleProviderError, OSError) as exc:
            return "failed", f"({type(exc).__name__}: {exc})"
        if image.image.name == before:
            return "skipped", ""
        return "upscaled", f"in {time.monotonic() - started:.1f} s"
