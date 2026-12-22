import logging
from datetime import timedelta

from django.conf import settings
from django.db.models import Exists, Max, OuterRef
from django.utils import timezone

from newsletter.models import StockAlert
from newsletter.services import send_stock_alert
from notifications.services import notify_feed_stale
from suppliers.models import (
    SupplierFeed,
    SupplierFeedRun,
    SupplierStock,
)
from suppliers.selectors import get_available_quantities, is_sellable

logger = logging.getLogger(__name__)


def remind_stale_feeds() -> int:
    """Send a Discord reminder for each feed that is due for an import.

    A feed is due when it has an active stock row and its last successful import ended
    more than SUPPLIER_FEED_STALE_DAYS ago or never happened. Not deduplicated: each
    call repeats the reminder, so run it once a day.

    Returns:
        The number of feeds reminded of.
    """
    limit = timezone.now() - timedelta(days=settings.SUPPLIER_FEED_STALE_DAYS)
    for_sale = SupplierStock.objects.filter(feed=OuterRef("pk"), is_active=True)
    reminded = 0
    for feed in SupplierFeed.objects.filter(Exists(for_sale)).order_by("pk"):
        imported_at = SupplierFeedRun.objects.filter(
            feed=feed, status=SupplierFeedRun.Status.SUCCEEDED
        ).aggregate(last=Max("finished_at"))["last"]
        if imported_at is None or imported_at < limit:
            notify_feed_stale(feed=feed, imported_at=imported_at)
            reminded += 1
    if reminded:
        logger.info("Reminded of %s feed(s) due for an import", reminded)
    return reminded


def send_due_stock_alerts() -> int:
    """Email and delete confirmed stock alerts whose variant can be bought again.

    Only variants of published products are considered.

    Returns:
        The number of alerts sent.
    """
    alerts = list(
        StockAlert.objects.filter(
            confirmed_at__isnull=False, variant__product__is_published=True
        ).select_related("variant__product__product_type")
    )
    if not alerts:
        return 0
    available = get_available_quantities(
        variants={alert.variant_id: alert.variant for alert in alerts}.values()
    )
    sent = 0
    for alert in alerts:
        if not is_sellable(available.get(alert.variant_id)):
            continue
        try:
            sent += send_stock_alert(alert=alert)
        except Exception:
            logger.exception("Could not send stock alert %s", alert.pk)
    return sent
