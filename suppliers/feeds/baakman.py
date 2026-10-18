from collections.abc import Iterator
from decimal import Decimal, InvalidOperation
from typing import BinaryIO
from xml.etree import ElementTree as ET

from django.core.exceptions import ValidationError

from suppliers.feeds.base import FeedProduct

STOCK_QUANTITIES = {
    "Large stock": 100,
    "Limited stock": 5,
    "NO STOCK": 0,
    "TO BE EXPECTED": 0,
}


class BaakmanParser:
    """Parser for the Baakman dropship XML feed (one <product> element per row)."""

    def parse(self, source: BinaryIO) -> Iterator[FeedProduct]:
        """Stream <product> elements with iterparse, clearing each after use.

        Yields:
            One FeedProduct per <product> element, in file order.

        Raises:
            xml.etree.ElementTree.ParseError: on malformed XML, during iteration.
            ValidationError: unknown_stock_status for a Stock word missing from
                STOCK_QUANTITIES, during iteration.
        """
        for _, element in ET.iterparse(source, events=("end",)):
            if element.tag == "product":
                yield _product(element)
                element.clear()


def _product(element: ET.Element) -> FeedProduct:
    """Parse one <product> element into a FeedProduct, not a catalog Product.

    Returns:
        A row with quantity from STOCK_QUANTITIES, net else gross weight, width and
        depth falling back to Diameter, and a capitalized name.
    """

    def text(tag: str) -> str:
        """Return the stripped text of the child tag, or "" when it is absent."""
        return element.findtext(tag, "").strip()

    weight = _decimal(text("Net_weight")) or _decimal(text("Gross_weight"))
    diameter = _millimetres(text("Diameter"))
    image = text("image")
    return FeedProduct(
        sku=text("productcode"),
        name=text("description").capitalize(),
        cost_price=_decimal(text("productprice")),
        quantity=_quantity(text("Stock")),
        weight_grams=_grams(weight),
        height_mm=_millimetres(text("Height")),
        width_mm=_millimetres(text("Width")) or diameter,
        depth_mm=_millimetres(text("Length")) or diameter,
        image_urls=(image,) if image else (),
    )


def _quantity(stock: str) -> int:
    """Map a Stock word to its quantity; unmapped words raise unknown_stock_status."""
    try:
        return STOCK_QUANTITIES[stock]
    except KeyError:
        raise ValidationError(
            "Unknown stock status %(stock)r.",
            code="unknown_stock_status",
            params={"stock": stock},
        ) from None


def _decimal(text: str) -> Decimal | None:
    """Parse a decimal with comma or dot point; None if unparsable or not positive."""
    try:
        value = Decimal(text.replace(",", "."))
        return value if value > 0 else None
    except InvalidOperation:
        return None


def _grams(kilograms: Decimal | None) -> int | None:
    """Convert kilograms to whole grams, passing None through."""
    return None if kilograms is None else round(kilograms * 1000)


def _millimetres(text: str) -> int | None:
    """Parse centimetres to whole millimetres; None if unparsable or not positive."""
    centimetres = _decimal(text)
    return None if centimetres is None else round(centimetres * 10)
