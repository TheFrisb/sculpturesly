from datetime import datetime

from django.db.models import Count, F, Q
from django.utils import timezone

from notifications.discord import GREEN, ORANGE, RED, link
from notifications.services.base import admin_url, list_url, send_embed, when_on
from suppliers.models import (
    StockMovement,
    SupplierFeed,
    SupplierFeedRun,
    SupplierItem,
    SupplierStock,
)

LISTED_STOCKS = 10


@when_on
def notify_feed_run(*, run: SupplierFeedRun) -> None:
    """Tell the Discord channel how a supplier feed import ended.

    Next to the run's counts it says how long the run took, how many stocks it
    left with none to sell and how many it brought back, and how many of the
    feed's items wait for a decision. A run that succeeded turns orange when
    orders hold more of a piece than the supplier still has, and lists the first
    LISTED_STOCKS of those pieces.

    Args:
        run: A finished run, succeeded or failed.
    """
    failed = run.status == SupplierFeedRun.Status.FAILED
    short = [] if failed else _short_stocks(feed=run.feed)
    moved = StockMovement.objects.filter(
        stock__feed=run.feed,
        created_at__gte=run.created_at,
        reference=f"feed_run:{run.pk}",
        reason=StockMovement.Reason.IMPORT,
    ).aggregate(
        emptied=Count(
            "pk", filter=Q(quantity_delta__lt=0, stock__quantity_available__lte=0)
        ),
        refilled=Count(
            "pk",
            filter=Q(
                quantity_delta__gt=0,
                stock__quantity__lte=F("quantity_delta")
                + F("stock__quantity_allocated"),
            ),
        ),
    )
    undecided = SupplierItem.objects.filter(
        feed=run.feed, status=SupplierItem.Status.UNDECIDED
    ).count()
    send_embed(
        title=f"Feed import {run.status}: {run.feed}",
        color=RED if failed else ORANGE if short else GREEN,
        description=run.error
        or "\n".join(
            ["Orders hold more than the supplier has:", *short] if short else []
        ),
        fields={
            "Created": run.created_count,
            "Updated": run.updated_count,
            "Unchanged": run.unchanged_count,
            "Deactivated": run.deactivated_count,
            "Invalid": run.invalid_count,
            "Skipped": run.skipped_count,
            "Price warnings": len(run.price_warnings),
            "Sold out": moved["emptied"] or "",
            "Back in stock": moved["refilled"] or "",
            "To review": link(
                label=str(undecided),
                url=list_url(
                    "admin:suppliers_supplieritem_changelist",
                    f"status__exact={SupplierItem.Status.UNDECIDED}",
                ),
            )
            if undecided
            else "",
            "Took": f"{(run.finished_at - run.created_at).total_seconds():.0f} s"
            if run.finished_at
            else "",
            "File": run.source,
        },
        url=admin_url("admin:suppliers_supplierfeedrun_change", run.pk),
    )


@when_on
def notify_feed_stale(*, feed: SupplierFeed, imported_at: datetime | None) -> None:
    """Tell the Discord channel that a feed's stock and prices have grown old.

    The headline says how many days passed since the feed's last successful
    import and links to the feed in the admin; the message says how many stocks
    for sale hang on it.

    Args:
        feed: A feed with stock for sale.
        imported_at: When its last successful import ended; None when it never
            had one.
    """
    days = (timezone.now() - imported_at).days if imported_at else None
    send_embed(
        title=f"Feed {feed}: never imported"
        if days is None
        else f"Feed {feed}: {days} days since the last import",
        color=ORANGE,
        description="The shop sells from the stock and prices of that import. "
        "Import the supplier's current file and push it.",
        fields={
            "Last import": f"{imported_at:%A} {imported_at.day} {imported_at:%B}"
            if imported_at
            else "",
            "Stocks for sale": SupplierStock.objects.filter(
                feed=feed, is_active=True
            ).count(),
        },
        url=admin_url("admin:suppliers_supplierfeed_change", feed.pk),
    )


def _short_stocks(*, feed: SupplierFeed) -> list[str]:
    """Return a line per stock of the feed that orders hold more of than it has."""
    stocks = (
        SupplierStock.objects.filter(feed=feed, quantity_allocated__gt=0)
        .filter(Q(is_active=False) | Q(feed_quantity__lt=F("quantity_allocated")))
        .select_related("variant")
        .order_by("pk")
    )
    lines = [
        f"{stock.variant.sku}: orders hold {stock.quantity_allocated}, "
        + (
            f"the feed has {stock.feed_quantity}"
            if stock.is_active
            else "the feed no longer lists it"
        )
        for stock in stocks[:LISTED_STOCKS]
    ]
    more = stocks.count() - len(lines)
    return [*lines, f"and {more} more"] if more > 0 else lines
