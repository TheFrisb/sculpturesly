from collections.abc import Iterator
from dataclasses import dataclass
from decimal import Decimal
from typing import BinaryIO, Protocol


@dataclass(frozen=True, slots=True)
class FeedProduct:
    """One parsed feed row, skipped by the importer without a sku or positive cost."""

    sku: str
    name: str
    cost_price: Decimal
    quantity: int
    weight_grams: int | None
    height_mm: int | None
    width_mm: int | None
    depth_mm: int | None
    pieces_per_carton: int | None
    image_urls: tuple[str, ...]


class FeedParser(Protocol):
    """Feed parser contract; get_feed_parser instantiates it with no arguments."""

    def parse(self, source: BinaryIO) -> Iterator[FeedProduct]:
        """Parse an open binary feed file lazily.

        Yields:
            One FeedProduct per row in file order.

        Raises:
            BusinessError: on malformed input, which may be found mid-iteration.
        """
        ...
