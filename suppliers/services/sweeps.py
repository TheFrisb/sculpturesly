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
from suppliers.selectors import get_available_quantities

logger = logging.getLogger(__name__)


def remind_stale_feeds() -> int:
    """Tell the Discord channel about each feed that is due for an import.

    A feed is due when it has stock for sale and its last successful import
    ended more than SUPPLIER_FEED_STALE_DAYS ago, or it never had one. Call it
    once a day: a feed is named again each day until it is imported.

    Returns:
        The number of feeds named.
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
    """Email everyone waiting for a variant that can be bought again.

    Each confirmed alert whose variant is published and has units for sale gets
    one email and is deleted, whatever brought the units back: a feed import, a
    change in the admin or a canceled order.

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
        units = available.get(alert.variant_id)
        if (units is None or units > 0) and send_stock_alert(alert=alert):
            sent += 1
    return sent
