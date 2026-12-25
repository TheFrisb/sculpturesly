"""The pictures of the Journal in storage: reading, writing and deleting their files."""

from collections.abc import Iterable
from io import BytesIO

from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.db import models, transaction
from PIL import Image

from common.models import image_upload_to


def store_file(*, row: models.Model, name: str, content: bytes) -> str:
    """Store a file under a name of its own, in the folder of a row's model.

    Args:
        name: Any name with the suffix that the file gets.

    Returns:
        The name that the row has to keep.
    """
    return default_storage.save(image_upload_to(row, name), ContentFile(content))


def read_file(*, name: str | None) -> bytes:
    """Return what is in a stored file.

    Raises:
        OSError: when it is missing, or when no name is known.
    """
    if not name:
        raise FileNotFoundError("No file is named")
    with default_storage.open(name, "rb") as file:
        return file.read()


def delete_files(*, names: Iterable[str | None]) -> None:
    """Delete stored files once the transaction that forgets their names is through."""
    gone = [name for name in names if name]

    def delete() -> None:
        for name in gone:
            default_storage.delete(name)

    if gone:
        transaction.on_commit(delete, robust=True)


def read_picture(*, name: str | None) -> Image.Image:
    """Return a stored picture.

    Raises:
        OSError: when its file is missing, damaged or no picture.
    """
    content = read_file(name=name)
    try:
        with Image.open(BytesIO(content)) as image:
            image.load()
            return image
    except (SyntaxError, ValueError, EOFError, Image.DecompressionBombError) as error:
        raise OSError(f"{name} cannot be read") from error


def write_picture(picture: Image.Image, kind: str, **options: object) -> bytes:
    """Return a picture as the content of a file of this kind, such as "WEBP"."""
    buffer = BytesIO()
    picture.save(buffer, kind, **options)
    return buffer.getvalue()


def put_on_white(image: Image.Image) -> Image.Image:
    """Return a picture in RGB. Its see-through parts, if it has any, turn white."""
    if image.mode not in {"RGBA", "LA", "PA"} and "transparency" not in image.info:
        return image.convert("RGB")
    layer = image.convert("RGBA")
    ground = Image.new("RGB", layer.size, "white")
    ground.paste(layer, mask=layer.getchannel("A"))
    return ground
